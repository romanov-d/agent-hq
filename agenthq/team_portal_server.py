"""Separate TLS loopback team API and optional static dashboard.

No legacy owner dispatch. Team API never accepts arbitrary database,
route, actor, role, project scope token or filesystem path from a request.
"""
import sqlite3
import ssl
import sys

from . import private_access as private, team_access, team_workspace, team_branding, team_portal_management
from .private_server import LoopbackTLSServer, PrivateHandler, tls_context
from .team_portal import PortalAccess, MAX_SESSION_TTL

PREFIX = '/api/team'
COOKIE = '__Host-HQTeamSession'


class TeamHandler(PrivateHandler):
    prefix = PREFIX
    server_version = 'AgentHQ-team'

    def _session_cookie(self):
        raw = self._one('Cookie') or ''
        if len(raw) > 1024:
            raise private.InvalidSession('Invalid team cookie')
        values = [value for part in raw.split(';') for name, sep, value in (part.strip().partition('='),)
                  if name == COOKIE and sep]
        if len(values) != 1 or not private.TOKEN.fullmatch(values[0]):
            raise private.InvalidSession('Invalid team cookie')
        return values[0]

    def _errors(self, fn):
        try:
            fn()
        except team_portal_management.Conflict:
            self._send(409, {'error': 'Team record changed. Inspect and review again.'})
        except private.InvalidSession:
            self._send(401, {'error': 'Unauthorized'})
        except (private.Forbidden, team_workspace.WorkspaceDenied):
            self._send(403, {'error': 'Forbidden'})
        except team_access.AccessDenied:
            self._send(401, {'error': 'Unauthorized'})
        except (private.AccessError, team_workspace.WorkspaceUnavailable, sqlite3.Error, OSError):
            self._send(503, {'error': 'Team workspace unavailable'})
        except ValueError:
            self._send(400, {'error': 'Malformed request'})

    def do_GET(self):
        def perform():
            if not self._guard():
                return
            self._body(empty=True)
            if self.server.dashboard:
                from .team_dashboard import ASSETS
                if self.path in ASSETS:
                    self._send_static(*ASSETS[self.path])
                    return
            if self.path == PREFIX + '/projects':
                self._send(200, self.server.access.projects(self._session_cookie()))
            else:
                self._send(404, {'error': 'Not found'})
        self._errors(perform)

    def do_POST(self):
        def perform():
            login = self.path in (PREFIX + '/login', PREFIX + '/activate')
            if not self._guard(post=True, login=login):
                return
            if login:
                value = self._body()
                if type(value) is not dict or set(value) != {'org_id', 'credential'}:
                    raise ValueError('Unexpected login fields')
                handle, csrf, ttl = self.server.access.login(value['org_id'], value['credential'],
                                                             invitation=self.path.endswith('/activate'))
                cookie = '%s=%s; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age=%d' % (COOKIE, handle, ttl)
                self._send(200, {'csrf': csrf, 'expires_in': ttl}, cookie)
                return
            if self.path == PREFIX + '/session':
                self._body(empty=True)
                if self._one('X-HQ-Team-UI') != '1':
                    raise private.Forbidden('Explicit team client required')
                self._send(200, self.server.access.session_info(self._session_cookie()))
                return
            if self.path == PREFIX + '/report':
                value = self._body(max_bytes=32768)
                if (type(value) is not dict or 'project_refs' not in value or
                        not set(value) <= {'project_refs', 'start_utc', 'end_utc'}):
                    raise ValueError('Unexpected report fields')
                self._send(200, self.server.access.report(self._session_cookie(), self._one('X-HQ-CSRF'),
                           value['project_refs'], start_utc=value.get('start_utc'), end_utc=value.get('end_utc')))
                return
            if self.path == PREFIX + '/members':
                self._send(200,self.server.access.members(self._session_cookie(),self._one('X-HQ-CSRF'),
                           self._body(max_bytes=32768)))
                return
            if self.path == PREFIX + '/brand':
                self._send(200,self.server.access.brand(self._session_cookie(),self._one('X-HQ-CSRF'),
                           self._body(max_bytes=team_branding.MAX_BODY_BYTES+4096)))
                return
            if self.path == PREFIX + '/logout':
                self._body(empty=True)
                result = self.server.access.logout(self._session_cookie(), self._one('X-HQ-CSRF'))
                self._send(200, result, COOKIE + '=; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age=0')
                return
            self._send(404, {'error': 'Not found'})
        self._errors(perform)


class TeamServer(LoopbackTLSServer):
    def __init__(self, access, context, port=7790, *, request_limit=120, login_limit=6, request_timeout=10, dashboard=False):
        if type(dashboard) is not bool:
            raise ValueError('Explicit dashboard setting required')
        self.dashboard = dashboard
        if not isinstance(access, PortalAccess):
            raise ValueError('Explicit local team access required')
        access.check_workspace()
        self.access = access
        super().__init__(context, TeamHandler, port, request_limit=request_limit,
                         login_limit=login_limit, request_timeout=request_timeout)

    def server_close(self):
        try:
            super().server_close()
        finally:
            self.access.close()


def main(argv=None):
    from .team_cli import Usage
    ap = Usage(description='Opt-in local team API; verified TLS, IPv4 loopback only', allow_abbrev=False)
    ap.add_argument('--db', required=True, help='Existing provisioned private workspace')
    ap.add_argument('--cert', required=True)
    ap.add_argument('--key', required=True)
    ap.add_argument('--port', type=int, default=7790)
    ap.add_argument('--session-ttl', type=int, default=MAX_SESSION_TTL)
    ap.add_argument('--enable-local-team', required=True, action='store_true')
    ap.add_argument('--dashboard', action='store_true', help='Optional scoped read-only team UI at /api/team/ui')
    args = ap.parse_args(argv)
    try:
        access = PortalAccess(args.db, session_ttl=args.session_ttl)
        with TeamServer(access, tls_context(args.cert, args.key), args.port, dashboard=args.dashboard) as server:
            print('Local team API listening on ' + server.origin + ' (loopback only)', flush=True)
            if args.dashboard:
                print('Team workspace: ' + server.origin + PREFIX + '/ui', flush=True)
            server.serve_forever()
        return 0
    except KeyboardInterrupt:
        return 0
    except (private.AccessError, ValueError, sqlite3.Error, OSError, ssl.SSLError):
        print('Team API unavailable; no owner, plaintext or public fallback.', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
