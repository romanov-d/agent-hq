"""Explicit, separate TLS-loopback mobile UI and owner pairing service.

No existing private/legacy dispatch; signed local actions separately opt in. No public
listener, provider credential, generic command, or network-to-runner path.
"""
import argparse
import json
import re
import secrets
import sqlite3
import ssl
import sys
import threading
from http.server import ThreadingHTTPServer

from agenthq import mobile_actions as actions, mobile_action_ui, mobile_pairing as mobile, private_access as auth
from agenthq.private_server import PrivateHandler, PrivateServer, RateLimit, tls_context
from agenthq.mobile_http_assets import ASSETS, PREFIX, OWNER, DEVICE

OWNER_COOKIE='__Secure-HQMobileOwner'
DEVICE_COOKIE='__Secure-HQMobileSession'
_DEVICE_VALUE=re.compile(r'([1-9][0-9]{0,18})\.([a-f0-9]{32})\.([A-Za-z0-9_-]{43})\Z')


class MobileServer(PrivateServer):
    """Reuse only TLS/deadline/socket primitives, never instantiate PrivateHandler."""
    def __init__(self,access,context,port=7791,*,allow_mobile=False,allow_actions=False,request_limit=240,login_limit=12,request_timeout=10):
        if (allow_mobile is not True or not isinstance(access,auth.Access) or not isinstance(context,ssl.SSLContext)
                or context.protocol!=ssl.PROTOCOL_TLS_SERVER or context.minimum_version<ssl.TLSVersion.TLSv1_2):
            raise ValueError('Explicit local mobile service and TLS required')
        if type(port) is not int or not 0<=port<=65535 or type(request_timeout) is not int or not 1<=request_timeout<=30:
            raise ValueError('Invalid local TLS port/deadline')
        if type(allow_actions) is not bool:raise ValueError("Invalid action mode")
        self.action_key=secrets.token_bytes(32) if allow_actions else None
        access.check_workspace()
        self.access,self.context,self.request_timeout=access,context,request_timeout
        self.request_limit,self.login_limit=RateLimit(request_limit),RateLimit(login_limit)
        self.slots=threading.BoundedSemaphore(16)
        ThreadingHTTPServer.__init__(self,('127.0.0.1',port),MobileHandler)
        self.host='127.0.0.1:%d'%self.server_address[1];self.origin='https://'+self.host


def _cookie(name,value,path,max_age):
    return '%s=%s; Path=%s; Secure; HttpOnly; SameSite=Strict; Max-Age=%d'%(name,value,path,max_age)


def _self_logout(access,pid,did,session):
    """Exact authenticated device may revoke its own discarded credential/session."""
    with mobile._transaction(access) as (p,c,cfg,pd,_,now):
        mobile._session(c,p,cfg,pd,pid,did,session,now)
        mobile._revoke(c,pid,did,now)


class MobileHandler(PrivateHandler):
    server_version='AgentHQ-mobile-local'

    def _response(self,status,content_type,data,*,cookie=None,static=False):
        self.send_response(status)
        self.send_header('Content-Type',content_type)
        self.send_header('Content-Length',str(len(data)))
        self.send_header('Cache-Control','no-store')
        self.send_header('Pragma','no-cache')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('X-Frame-Options','DENY')
        self.send_header('Cross-Origin-Resource-Policy','same-origin')
        self.send_header('Permissions-Policy','camera=(), microphone=(), geolocation=()')
        csp="default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
        if static:csp+="; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; worker-src 'self'; manifest-src 'self'"
        self.send_header('Content-Security-Policy',csp)
        self.send_header('Strict-Transport-Security','max-age=300')
        self.send_header('Connection','close')
        if cookie is not None:self.send_header('Set-Cookie',cookie)
        self.end_headers();self.wfile.write(data);self.close_connection=True

    def _send(self,status,value,cookie=None):
        self._response(status,'application/json; charset=utf-8',json.dumps(value,separators=(',',':'),allow_nan=False).encode(),cookie=cookie)

    def _guard(self,post=False,login=False):
        if not self.server.request_limit.allow() or (login and not self.server.login_limit.allow()):
            self._send(429,{'error':'Rate limited'});return False
        if (not isinstance(self.connection,ssl.SSLSocket) or self._one('Host')!=self.server.host or
                any(k.lower() in ('forwarded','x-real-ip','x-original-url','x-rewrite-url') or k.lower().startswith('x-forwarded-') for k in self.headers.keys())):
            self._send(403,{'error':'Forbidden request'});return False
        origin,site=self._one('Origin'),self._one('Sec-Fetch-Site')
        if (((origin is not None or post) and origin!=self.server.origin) or site in ('cross-site','same-site') or
                (post and self._one('X-HQ-Mobile')!='1')):
            self._send(403,{'error':'Forbidden origin'});return False
        if self._one('Transfer-Encoding') is not None:raise ValueError('Transfer encoding not accepted')
        if not self.path.startswith(PREFIX+'/') or any(ch in self.path for ch in ('?','%','#')):
            self._send(404,{'error':'Not found'});return False
        return True

    def _cookie_value(self,name):
        raw=self._one('Cookie') or ''
        if len(raw)>1024:raise auth.InvalidSession('Invalid cookie')
        found=[]
        for part in raw.split(';'):
            key,sep,value=part.strip().partition('=')
            if key==name and sep:found.append(value)
        if len(found)!=1:raise auth.InvalidSession('Invalid cookie')
        return found[0]

    def _owner(self):
        s=self._cookie_value(OWNER_COOKIE)
        if not auth.TOKEN.fullmatch(s):raise auth.InvalidSession('Invalid owner cookie')
        return s

    def _device(self):
        m=_DEVICE_VALUE.fullmatch(self._cookie_value(DEVICE_COOKIE))
        if not m or int(m[1])>=2**63:raise auth.InvalidSession('Invalid mobile cookie')
        return int(m[1]),m[2],m[3]

    def _owner_project(self):
        v=self._body()
        if type(v) is not dict or set(v)!={'project_id','confirm'} or type(v['project_id']) is not int or v['confirm'] is not True:
            raise ValueError('Exact explicit owner project confirmation required')
        return v['project_id']

    def _errors(self,fn):
        try:fn()
        except auth.InvalidSession:self._send(401,{'error':'Unauthorized'})
        except (auth.Forbidden,mobile.MobileError):self._send(403,{'error':'Forbidden'})
        except auth.MissingProject:self._send(404,{'error':'Not found'})
        except (ValueError,RecursionError):self._send(400,{'error':'Malformed request'})
        except (auth.AccessError,sqlite3.Error,OSError):self._send(503,{'error':'Private store unavailable'})

    def do_GET(self):
        def perform():
            if not self._guard():return
            self._body(empty=True)
            if self.path in (OWNER+'action-mode',DEVICE+'action-mode'):
                self._send(200,{'enabled':self.server.action_key is not None});return
            if self.server.action_key is not None and self.path in mobile_action_ui.ASSETS:
                content_type,data=mobile_action_ui.ASSETS[self.path]
                self._response(200,content_type,data,static=True);return
            if self.path in ASSETS:
                content_type,data=ASSETS[self.path]
                self._response(200,content_type,data,static=True);return
            if self.path==OWNER+'projects':
                self._send(200,self.server.access.projects(self._owner()));return
            if self.path==DEVICE+'status':
                self._send(200,mobile.read_status(self.server.access,*self._device()));return
            self._send(404,{'error':'Not found'})
        self._errors(perform)

    def do_POST(self):
        def perform():
            if not self._guard(post=True,login=self.path in (OWNER+'login',DEVICE+'redeem')):return
            a=self.server.access
            if self.server.action_key is not None and self.path in (OWNER+'action-options',OWNER+'action-review',OWNER+'action-grant'):
                owner=self._owner();csrf=self._one('X-HQ-CSRF');v=self._body(max_bytes=4096)
                fields={'project_id'}
                if self.path!=OWNER+'action-options':fields.update(('action','subject','device'))
                if self.path==OWNER+'action-grant':fields.update(('confirm','reviewed'))
                if type(v) is not dict or set(v)!=fields:raise ValueError('Unexpected action fields')
                args=(a,owner,csrf,v['project_id'])
                if self.path==OWNER+'action-options':value=actions.choices(*args)
                elif self.path==OWNER+'action-review':value=actions.inspect(*args,v['device'],v['action'],v['subject'])
                else:value=actions.grant(*args,v['device'],v['action'],v['subject'],v['reviewed'],self.server.action_key,confirm=v['confirm'])
                self._send(200,value);return
            if self.server.action_key is not None and self.path==DEVICE+'action-consume':
                dev=self._device();v=self._body(max_bytes=4096)
                if type(v) is not dict or set(v)!={'confirm','envelope'}:raise ValueError('Unexpected action fields')
                self._send(200,actions.consume(a,*dev,v['envelope'],self.server.action_key,confirm=v['confirm']));return
            if self.path==OWNER+'login':
                v=self._body()
                if type(v) is not dict or set(v)!={'credential'}:raise ValueError('Unexpected owner login fields')
                token,csrf,ttl=a.login(v['credential'])
                self._send(200,{'csrf':csrf,'expires_in':ttl},_cookie(OWNER_COOKIE,token,OWNER,ttl));return
            if self.path==OWNER+'session':
                self._body(empty=True);self._send(200,{'csrf':a.refresh_csrf(self._owner())});return
            if self.path==OWNER+'pairing':
                pid=self._owner_project();value=mobile.create_pairing(a,self._owner(),self._one('X-HQ-CSRF'),pid,allow_pair=True)
                self._send(200,value);return
            if self.path==OWNER+'revoke-all':
                pid=self._owner_project();count=mobile.revoke_all(a,self._owner(),self._one('X-HQ-CSRF'),pid,allow_revoke=True)
                self._send(200,{'project_id':pid,'revoked_devices':count});return
            if self.path==OWNER+'logout':
                self._body(empty=True);a.logout(self._owner(),self._one('X-HQ-CSRF'))
                self._send(200,{'ok':True},_cookie(OWNER_COOKIE,'',OWNER,0));return
            if self.path==DEVICE+'redeem':
                paired=mobile.redeem_pairing(a,self._body())
                logged=mobile.login_device(a,paired['project_id'],paired['device_id'],paired['device_credential'])
                # Discard both raw device credentials. No JS response/URL/storage;
                # after expiration the browser must pair again. Only session cookie.
                value='%d.%s.%s'%(logged['project_id'],logged['device_id'],logged['mobile_session'])
                ttl=max(1,min(900,int(logged['session_expires_at']-a.clock())))
                self._send(200,{'project_id':logged['project_id'],'expires_in':ttl},_cookie(DEVICE_COOKIE,value,DEVICE,ttl));return
            if self.path==DEVICE+'logout':
                self._body(empty=True);_self_logout(a,*self._device())
                self._send(200,{'ok':True},_cookie(DEVICE_COOKIE,'',DEVICE,0));return
            # No other action endpoints, shell, or raw execution.
            self._send(404,{'error':'Not found'})
        self._errors(perform)


def main(argv=None):
    parser=argparse.ArgumentParser(description='Explicit local TLS-only Agent HQ mobile status service')
    parser.add_argument('--auth-db',required=True);parser.add_argument('--cert',required=True);parser.add_argument('--key',required=True)
    parser.add_argument('--port',type=int,default=7791);parser.add_argument('--allow-mobile',action='store_true')
    parser.add_argument('--allow-actions',action='store_true',help='also enable short-lived owner-signed local actions')
    args=parser.parse_args(argv)
    try:
        access=auth.Access(args.auth_db)
        with MobileServer(access,tls_context(args.cert,args.key),args.port,allow_mobile=args.allow_mobile,allow_actions=args.allow_actions) as server:
            print('Local owner pairing: '+server.origin+OWNER+'ui',flush=True)
            print('Local mobile status: '+server.origin+DEVICE+'ui',flush=True)
            server.serve_forever()
    except KeyboardInterrupt:return 0
    except (ValueError,auth.AccessError,OSError,sqlite3.Error):
        print('Mobile service could not start',file=sys.stderr);return 1
    return 0


if __name__=='__main__':raise SystemExit(main())
