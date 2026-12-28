"""Separate opt-in TLS loopback owner API. No legacy server fallback or proxy.

Single trusted owner; not a public/team/worker endpoint. No arbitrary commands,
project paths, reports, broad state or user-controlled HTML. Metadata-only by default; optional owner-bound local draft stores. Never logs request bodies,
credentials, headers or URLs.
"""
import argparse
import json
import re
import socket
import socketserver
import sqlite3
import ssl
import sys
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from agenthq.private_access import Access, AccessError, InvalidSession, Forbidden, MissingProject, TOKEN, private_file


COOKIE = '__Host-HQSession'
PREFIX = '/api/private'
MAX_BODY = 512


class RateLimit:
    """One fixed bounded bucket per server, not spoofable forwarded address."""
    def __init__(self, capacity, window=60, clock=time.monotonic):
        if type(capacity) is not int or not 1 <= capacity <= 1024 or not 1 <= window <= 300:
            raise ValueError('Invalid rate limit')
        self.capacity, self.window, self.clock = capacity, window, clock
        self.events = deque()
        self.lock = threading.Lock()

    def allow(self):
        with self.lock:
            now = self.clock()
            while self.events and self.events[0] <= now - self.window:
                self.events.popleft()
            if len(self.events) >= self.capacity:
                return False
            self.events.append(now)
            return True


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate JSON member')
        result[key] = value
    return result


def _reject_constant(value):
    raise ValueError('Invalid JSON constant')


def tls_context(cert, key):
    # Private key and its directory must not be shared. Certificate may be public.
    key, _ = private_file(key)
    from pathlib import Path
    cert = Path(cert)
    if not cert.is_absolute() or cert.is_symlink() or not cert.is_file():
        raise ValueError('Specify an explicit regular TLS certificate file')
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(str(cert), str(key), password=lambda: '')
    return context


class LoopbackTLSServer(ThreadingHTTPServer):
    """Shared bounded transport only; each API supplies its own handler and authority."""
    daemon_threads = True
    allow_reuse_address = False
    request_queue_size = 16

    def __init__(self, context, handler, port, *, request_limit=120, login_limit=6, request_timeout=10):
        if type(request_timeout) is not int or not 1 <= request_timeout <= 30:
            raise ValueError('Invalid request timeout')
        if type(port) is not int or not 0 <= port <= 65535:
            raise ValueError('Invalid TLS port')
        if (not isinstance(context, ssl.SSLContext) or context.protocol != ssl.PROTOCOL_TLS_SERVER
                or context.minimum_version < ssl.TLSVersion.TLSv1_2):
            raise ValueError('TLS required')
        self.request_timeout = request_timeout
        self.context = context
        self.request_limit, self.login_limit = RateLimit(request_limit), RateLimit(login_limit)
        self.slots = threading.BoundedSemaphore(16)
        super().__init__(('127.0.0.1', port), handler)
        self.host = '127.0.0.1:%d' % self.server_address[1]
        self.origin = 'https://' + self.host

    def server_bind(self):
        # The TLS origin is always numeric IPv4 loopback. HTTPServer's
        # reverse DNS lookup can block startup on hosts without a resolver.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address

    def process_request(self, request, client_address):
        # A stalled handshake/read gets a deadline and occupies only a bounded slot.
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        wrapped = None
        deadline = None
        try:
            request.settimeout(min(4, self.request_timeout))
            wrapped = self.context.wrap_socket(request, server_side=True)
            # Socket timeout alone can be extended by a slow byte trickle. Force
            # a total post-handshake deadline without creating unbounded threads.
            deadline = threading.Timer(self.request_timeout, self._stop_connection, args=(wrapped,))
            deadline.daemon = True
            deadline.start()
            super().process_request_thread(wrapped, client_address)
        except (OSError, ssl.SSLError, ValueError):
            # TLS failure is not an HTTP endpoint; no plaintext fallback or log.
            self.shutdown_request(wrapped or request)
        finally:
            if deadline is not None:
                deadline.cancel()
            self.slots.release()

    @staticmethod
    def _stop_connection(sock):
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def handle_error(self, request, client_address):
        # Default traceback can include unredacted input. No request logs here.
        pass


class PrivateServer(LoopbackTLSServer):
    def __init__(self, access, context, port=7789, *, request_limit=120, login_limit=6, request_timeout=10, dashboard=False, chat_stores=None):
        if type(dashboard) is not bool:
            raise ValueError("Explicit dashboard setting required")
        self.dashboard = dashboard
        self.chat = None
        if chat_stores is not None:
            if not dashboard:
                raise ValueError("Chat requires an explicitly enabled private dashboard")
            from agenthq.private_chat import ChatBindings
            self.chat = ChatBindings(chat_stores)
        if not isinstance(access, Access):
            raise ValueError('Explicit private owner access required')
        access.check_workspace()
        self.access = access
        super().__init__(context, PrivateHandler, port, request_limit=request_limit,
                         login_limit=login_limit, request_timeout=request_timeout)


class PrivateHandler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.0'
    server_version = 'AgentHQ-private'
    prefix = PREFIX
    sys_version = ''

    def log_message(self, *args):
        pass

    def _send(self, status, value, cookie=None):
        data = json.dumps(value, separators=(',', ':'), allow_nan=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Pragma', 'no-cache')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Content-Security-Policy', "default-src 'none'; frame-ancestors 'none'; base-uri 'none'")
        self.send_header('Strict-Transport-Security', 'max-age=300')
        self.send_header('Connection', 'close')
        if cookie is not None:
            self.send_header('Set-Cookie', cookie)
        self.end_headers()
        self.wfile.write(data)
        self.close_connection = True

    def _send_static(self, content_type, value):
        data=value.encode('utf-8')
        self.send_response(200)
        self.send_header('Content-Type',content_type)
        self.send_header('Content-Length',str(len(data)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('X-Frame-Options','DENY')
        self.send_header('Content-Security-Policy',"default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; form-action 'none'; frame-ancestors 'none'; base-uri 'none'")
        self.send_header('Strict-Transport-Security','max-age=300')
        self.send_header('Connection','close')
        self.end_headers();self.wfile.write(data);self.close_connection=True

    def send_error(self, code, message=None, explain=None):
        # Parser errors/unsupported verbs also consume the bounded request rate.
        if not self.server.request_limit.allow():
            self._send(429, {'error': 'Rate limited'})
        else:
            self._send(code, {'error': 'Request not accepted'})

    def _one(self, name):
        values = self.headers.get_all(name) or []
        if len(values) > 1:
            raise ValueError('Duplicate header')
        return values[0] if values else None

    def _guard(self, post=False, login=False):
        if not self.server.request_limit.allow() or (login and not self.server.login_limit.allow()):
            self._send(429, {'error': 'Rate limited'})
            return False
        # All TLS requests target the one canonical origin. No intermediary is trusted.
        if (not isinstance(self.connection, ssl.SSLSocket)
                or self._one('Host') != self.server.host
                or any(k.lower() in ('forwarded','x-real-ip','x-original-url','x-rewrite-url')
                       or k.lower().startswith('x-forwarded-') for k in self.headers.keys())):
            self._send(403, {'error': 'Forbidden request'})
            return False
        origin = self._one('Origin')
        site = self._one('Sec-Fetch-Site')
        if ((origin is not None or post) and origin != self.server.origin) or site in ('cross-site','same-site'):
            self._send(403, {'error': 'Forbidden origin'})
            return False
        if self._one('Transfer-Encoding') is not None:
            raise ValueError('Transfer encoding not accepted')
        # No absolute URLs, query strings, percent-encoded paths or client scope inputs.
        if not self.path.startswith(self.prefix + '/') or '?' in self.path or '%' in self.path or '#' in self.path:
            self._send(404, {'error': 'Not found'})
            return False
        return True

    def _body(self, *, empty=False, max_bytes=MAX_BODY):
        size = self._one('Content-Length')
        if size is None:
            size = '0'
        # Larger opt-in typed payloads retain their explicit per-route limit.
        length_pattern = r'[0-9]{1,7}' if max_bytes > 999999 else r'[0-9]{1,6}'
        if not re.fullmatch(length_pattern, size):
            raise ValueError('Invalid content length')
        n = int(size)
        if n > max_bytes:
            raise ValueError('Request too large')
        if empty:
            if n:
                raise ValueError('Unexpected body')
            return None
        if not n or self._one('Content-Type') not in ('application/json','application/json; charset=utf-8'):
            raise ValueError('Expected JSON content')
        raw = self.rfile.read(n)
        if len(raw) != n:
            raise ValueError('Incomplete body')
        return json.loads(raw.decode('utf-8'), object_pairs_hook=_unique_object,
                          parse_constant=_reject_constant)

    def _session_cookie(self):
        raw = self._one('Cookie') or ''
        if len(raw) > 1024:
            raise InvalidSession('Invalid cookie')
        values = []
        for part in raw.split(';'):
            name, sep, value = part.strip().partition('=')
            if name == COOKIE and sep:
                values.append(value)
        if len(values) != 1 or not TOKEN.fullmatch(values[0]):
            raise InvalidSession('Invalid cookie')
        return values[0]

    def _errors(self, fn):
        try:
            fn()
        except InvalidSession:
            self._send(401, {'error':'Unauthorized'})
        except Forbidden:
            self._send(403, {'error':'Forbidden'})
        except MissingProject:
            # Identical response for nonexistent/stale/foreign projects.
            self._send(404, {'error':'Not found'})
        except ValueError:
            self._send(400, {'error':'Malformed request'})
        except (AccessError, sqlite3.Error, OSError):
            self._send(503, {'error':'Private store unavailable'})

    def do_GET(self):
        def perform():
            if not self._guard():
                return
            self._body(empty=True)
            if self.server.dashboard:
                from agenthq.private_dashboard import ASSETS
                if self.path in ASSETS:
                    self._send_static(*ASSETS[self.path]);return
            if self.path == PREFIX + '/projects':
                data = self.server.access.projects(self._session_cookie())
                if self.server.chat is not None:
                    data['chat_projects'] = self.server.chat.ids(data['projects'])
                self._send(200, data)
                return
            if self.server.dashboard:
                jobs = re.fullmatch(re.escape(PREFIX) + r'/projects/([1-9][0-9]{0,18})/jobs', self.path)
                if jobs and int(jobs.group(1)) < 2**63:
                    self._send(200,self.server.access.jobs(self._session_cookie(),int(jobs.group(1))))
                    return
            match = re.fullmatch(re.escape(PREFIX) + r'/projects/([1-9][0-9]{0,18})', self.path)
            if match and int(match.group(1)) < 2**63:
                self._send(200, self.server.access.projects(self._session_cookie(), int(match.group(1))))
                return
            self._send(404, {'error':'Not found'})
        self._errors(perform)

    def do_POST(self):
        def perform():
            login = self.path == PREFIX + '/login'
            if not self._guard(post=True, login=login):
                return
            if login:
                value = self._body()
                if type(value) is not dict or set(value) != {'credential'}:
                    raise ValueError('Unexpected login fields')
                session, csrf, ttl = self.server.access.login(value['credential'])
                cookie = '%s=%s; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age=%d' % (COOKIE, session, ttl)
                self._send(200, {'csrf': csrf, 'expires_in': ttl}, cookie)
                return
            if self.path==PREFIX+'/session' and self.server.dashboard:
                self._body(empty=True)
                if self._one('X-HQ-UI')!='1':raise Forbidden('Dashboard session refresh requires explicit same-origin client')
                self._send(200,{'csrf':self.server.access.refresh_csrf(self._session_cookie())});return
            if self.path == PREFIX + '/chat' and self.server.chat is not None:
                if self._one('X-HQ-UI') != '1':
                    raise Forbidden('Explicit private dashboard required')
                from agenthq.private_chat import Conflict
                try:
                    data = self.server.chat.dispatch(self.server.access, self._session_cookie(),
                                                     self._one('X-HQ-CSRF'), self._body(max_bytes=60000))
                except Conflict:
                    self._send(409, {'error':'Conversation changed. Refresh and retry.'});return
                self._send(200, data);return
            if self.path == PREFIX + '/logout':
                self._body(empty=True)
                self.server.access.logout(self._session_cookie(), self._one('X-HQ-CSRF'))
                self._send(200, {'ok':True}, COOKIE + '=; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age=0')
                return
            self._send(404, {'error':'Not found'})
        self._errors(perform)


def main(argv=None):
    ap = argparse.ArgumentParser(description='Explicit single-owner TLS metadata API, IPv4 loopback only')
    ap.add_argument('--auth-db', required=True)
    ap.add_argument('--cert', required=True)
    ap.add_argument('--key', required=True)
    ap.add_argument('--port', type=int, default=7789)
    ap.add_argument('--session-ttl', type=int, default=1800)
    ap.add_argument('--dashboard', action='store_true',help='optional static private read-only UI at /api/private/ui')
    ap.add_argument('--chat-store', action='append', metavar='PROJECT_ID=/ABSOLUTE/CHAT.sqlite',
                    help='opt in to a pre-initialized owner-private project chat file; no model dispatch')
    args = ap.parse_args(argv)
    try:
        chat_stores = None
        if args.chat_store:
            chat_stores = {}
            for entry in args.chat_store:
                pid, sep, path = entry.partition('=')
                if not sep or not re.fullmatch(r'[1-9][0-9]{0,18}',pid) or int(pid) in chat_stores:
                    raise ValueError("Expected distinct project and chat store")
                chat_stores[int(pid)] = path
        access = Access(args.auth_db, session_ttl=args.session_ttl)
        with PrivateServer(access, tls_context(args.cert,args.key), args.port,dashboard=args.dashboard,chat_stores=chat_stores) as server:
            print('Private owner metadata API listening on ' + server.origin + ' (loopback only)', flush=True)
            server.serve_forever()
        return 0
    except KeyboardInterrupt:
        return 0
    except (AccessError, OSError, ValueError, sqlite3.Error, ssl.SSLError):
        print('Private access server unavailable; no legacy or plaintext fallback.', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
