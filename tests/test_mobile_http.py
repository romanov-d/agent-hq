"""Actual TLS loopback mobile read-only routes; optional ephemeral SPKI-pinned browser."""
import base64
from contextlib import closing
import hashlib
import http.client
import json
import os
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
import tempfile
import threading
import unittest

from agenthq import core,durable_jobs as q,mission,mobile_http as mobile_api,private_access as auth
from agenthq.mobile_http_assets import OWNER,DEVICE

SECRET='synthetic-private-marker-do-not-export'


class MobileHTTP(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp=tempfile.TemporaryDirectory(prefix='hq-mobile-tls-');cls.addClassCleanup(tmp.cleanup)
        folder=Path(tmp.name).resolve();cls.cert,cls.key=folder/'cert.pem',folder/'key.pem'
        cfg=folder/'openssl.cnf'
        cfg.write_text('''[req]
prompt=no
distinguished_name=dn
x509_extensions=v3
[dn]
CN=Agent HQ synthetic mobile test
[v3]
subjectAltName=IP:127.0.0.1
basicConstraints=critical,CA:TRUE
keyUsage=critical,digitalSignature,keyEncipherment,keyCertSign
extendedKeyUsage=serverAuth
''')
        subprocess.run([shutil.which('openssl'),'req','-x509','-newkey','rsa:2048','-nodes','-days','1','-config',str(cfg),
                        '-keyout',str(cls.key),'-out',str(cls.cert)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=30)
        cls.key.chmod(0o600)

    def setUp(self):
        tmp=tempfile.TemporaryDirectory(prefix='hq-mobile-http-fixture-');self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve();self.db=self.root/'workspace.sqlite';self.db.touch(mode=0o600)
        with closing(core.connect(str(self.db))) as c:
            with c:
                self.one=c.execute('INSERT INTO projects(slug,name,path,summary) VALUES (?,?,?,?)',('allowed',SECRET,'/fixture/one',SECRET)).lastrowid
                self.two=c.execute('INSERT INTO projects(slug,name,path,summary) VALUES (?,?,?,?)',('foreign',SECRET,'/fixture/two',SECRET)).lastrowid
                self.scope=c.execute('SELECT scope_token FROM projects WHERE id=?',(self.one,)).fetchone()[0]
            for i,pid in enumerate((self.one,self.two)):
                mid=mission.create_mission(c,pid,SECRET)['id'];mission.pin_base(c,mid,('a' if i==0 else 'b')*40)
                tid=mission.add_task(c,mid,SECRET,body=SECRET)['id']
                scope=c.execute('SELECT scope_token FROM projects WHERE id=?',(pid,)).fetchone()[0]
                spec=q.build_spec(c,pid,scope,mid,tid);job=q.submit(c,spec,q.spec_digest(spec),'synthetic-'+str(i),scope_token=scope,allow_submit=True)
                if i==0:self.job=job['id']
        self.access=auth.Access.provision(self.root/'owner.sqlite',self.db,[self.one],self.root/'credential.json')
        self.credential=json.loads((self.root/'credential.json').read_text())['credential'];self.server=None

    def start(self,**kw):
        self.server=mobile_api.MobileServer(self.access,mobile_api.tls_context(self.cert,self.key),0,allow_mobile=True,**kw)
        self.server_thread=threading.Thread(target=self.server.serve_forever,kwargs={'poll_interval':.02},daemon=True);self.server_thread.start()
        def stop():self.server.shutdown();self.server.server_close();self.server_thread.join(3)
        self.addCleanup(stop);self.port=self.server.server_address[1];self.origin=self.server.origin
        self.context=ssl.create_default_context(cafile=str(self.cert))
        self.assertEqual(self.server.server_address[0],'127.0.0.1')

    def request(self,method,path,*,value=None,cookie=None,csrf=None,headers=None,raw=False):
        hdr=dict(headers or {});body=None
        if method=='POST':hdr.setdefault('Origin',self.origin);hdr.setdefault('X-HQ-Mobile','1')
        if value is not None:body=json.dumps(value).encode();hdr.setdefault('Content-Type','application/json')
        if cookie is not None:hdr['Cookie']=cookie
        if csrf is not None:hdr['X-HQ-CSRF']=csrf
        with closing(http.client.HTTPSConnection('127.0.0.1',self.port,context=self.context,timeout=4)) as c:
            c.request(method,path,body=body,headers=hdr);resp=c.getresponse();data=resp.read()
            return resp.status,(data if raw else json.loads(data)),dict(resp.getheaders())

    def owner(self):
        code,value,h=self.request('POST',OWNER+'login',value={'credential':self.credential});self.assertEqual(code,200)
        self.assertEqual(set(value),{'csrf','expires_in'})
        cookie=h['Set-Cookie'];self.assertIn('Path='+OWNER,cookie);self.assertIn('HttpOnly',cookie);self.assertIn('Secure',cookie);self.assertIn('SameSite=Strict',cookie)
        self.assertTrue(cookie.startswith(mobile_api.OWNER_COOKIE+'='));self.assertNotIn('Domain=',cookie)
        return cookie.split(';')[0],value['csrf']

    def pair(self,owner,csrf):
        code,value,_=self.request('POST',OWNER+'pairing',cookie=owner,csrf=csrf,value={'project_id':self.one,'confirm':True})
        self.assertEqual(code,200);qr=value['qr_payload'];self.assertEqual(set(qr),{'schema','kind','code'})
        return qr

    def redeem(self,qr):
        code,value,h=self.request('POST',DEVICE+'redeem',value=qr);self.assertEqual(code,200)
        self.assertEqual(set(value),{'project_id','expires_in'});self.assertEqual(value['project_id'],self.one)
        cookie=h['Set-Cookie'];self.assertTrue(cookie.startswith(mobile_api.DEVICE_COOKIE+'='));self.assertIn('Path='+DEVICE,cookie)
        self.assertIn('Secure',cookie);self.assertIn('HttpOnly',cookie);self.assertIn('SameSite=Strict',cookie);self.assertNotIn('Domain=',cookie)
        return cookie.split(';')[0]

    def test_explicit_opt_in_tls_and_no_legacy(self):
        with self.assertRaises(ValueError):mobile_api.MobileServer(self.access,mobile_api.tls_context(self.cert,self.key),0)
        self.start()
        for path in ('/','/api/state','/api/private/projects','/api/private/ui',DEVICE+'status?project_id=2'):
            self.assertEqual(self.request('GET',path)[0],404)
        # Plain HTTP has no fallback; exact TLS server rejects handshake.
        with socket.create_connection(('127.0.0.1',self.port),timeout=2) as s:
            s.sendall(b'GET / HTTP/1.0\r\n\r\n');s.settimeout(2)
            try:data=s.recv(100)
            except OSError:data=b''
            self.assertNotIn(b'HTTP/1.',data)

    def test_owner_and_mobile_cookie_separation_scoped_status_replay_revoke(self):
        self.start();owner,csrf=self.owner()
        self.assertEqual(self.request('GET',DEVICE+'status',cookie=owner)[0],401)
        self.assertEqual(self.request('GET',OWNER+'projects',cookie='__Host-HQSession='+owner.split('=',1)[1])[0],401)
        qr=self.pair(owner,csrf);device=self.redeem(qr)
        self.assertEqual(self.request('POST',DEVICE+'redeem',value=qr)[0],403)
        self.assertEqual(self.request('GET',OWNER+'projects',cookie=device)[0],401)
        self.assertEqual(self.request('GET',DEVICE+'status',cookie=device+'; '+device)[0],401)
        code,p,h=self.request('GET',DEVICE+'status',cookie=device)
        self.assertEqual(code,200);self.assertEqual(p['project_id'],self.one);self.assertEqual([x['id'] for x in p['jobs']],[self.job])
        for private in (SECRET,self.scope,self.credential,qr['code'],csrf,device.split('=',1)[1],owner.split('=',1)[1]):self.assertNotIn(private,json.dumps(p))
        self.assertEqual(h['Cache-Control'],'no-store');self.assertEqual(h['Cross-Origin-Resource-Policy'],'same-origin')
        self.assertEqual(self.request('POST',OWNER+'revoke-all',cookie=owner,csrf=csrf,value={'project_id':self.one,'confirm':True})[0],200)
        self.assertEqual(self.request('GET',DEVICE+'status',cookie=device)[0],403)

    def test_origin_host_csrf_and_project_scope(self):
        self.start();owner,csrf=self.owner();data={'project_id':self.one,'confirm':True}
        self.assertEqual(self.request('POST',OWNER+'pairing',cookie=owner,csrf=csrf,value=data,headers={'Origin':'https://elsewhere.invalid'})[0],403)
        self.assertEqual(self.request('POST',OWNER+'pairing',cookie=owner,csrf=csrf,value=data,headers={'Host':'127.0.0.1:42'})[0],403)
        self.assertEqual(self.request('POST',OWNER+'pairing',cookie=owner,csrf=csrf,value=data,headers={'X-Forwarded-For':'127.0.0.1'})[0],403)
        self.assertEqual(self.request('POST',OWNER+'pairing',cookie=owner,csrf=csrf,value=data,headers={'X-HQ-Mobile':'0'})[0],403)
        self.assertEqual(self.request('POST',OWNER+'pairing',cookie=owner,csrf='x'*43,value=data)[0],403)
        self.assertEqual(self.request('POST',OWNER+'pairing',cookie=owner,csrf=csrf,value={'project_id':self.two,'confirm':True})[0],403)
        self.assertEqual(self.request('POST',OWNER+'pairing',cookie=owner,csrf=csrf,value={'project_id':self.one,'confirm':False})[0],400)
        self.assertEqual(self.request('POST',OWNER+'pairing',cookie=owner,csrf=csrf,value={**data,'actor':'owner'})[0],400)
        self.assertEqual(self.request('POST',DEVICE+'cancel',cookie=owner,value=data)[0],404)

    def test_self_disconnect_fences_session_and_owner_refresh(self):
        self.start();owner,csrf=self.owner();device=self.redeem(self.pair(owner,csrf))
        code,rotated,_=self.request('POST',OWNER+'session',cookie=owner);self.assertEqual(code,200);self.assertNotEqual(csrf,rotated['csrf'])
        self.assertEqual(self.request('POST',OWNER+'logout',cookie=owner,csrf=csrf)[0],403)
        code,_,h=self.request('POST',DEVICE+'logout',cookie=device);self.assertEqual(code,200);self.assertIn('Max-Age=0',h['Set-Cookie'])
        self.assertEqual(self.request('GET',DEVICE+'status',cookie=device)[0],403)
        self.assertEqual(self.request('POST',OWNER+'logout',cookie=owner,csrf=rotated['csrf'])[0],200)
        self.assertEqual(self.request('GET',OWNER+'projects',cookie=owner)[0],401)

    def test_static_only_shell_manifest_csp(self):
        self.start()
        for path in (OWNER+'ui',OWNER+'style.css',OWNER+'app.js',DEVICE+'ui',DEVICE+'style.css',DEVICE+'app.js',DEVICE+'manifest.webmanifest',DEVICE+'icon.svg',DEVICE+'sw.js'):
            code,data,h=self.request('GET',path,raw=True);self.assertEqual(code,200);self.assertEqual(h['Cache-Control'],'no-store')
            self.assertNotIn(SECRET.encode(),data);self.assertNotIn(self.credential.encode(),data);self.assertNotIn('Set-Cookie',h)
            self.assertIn("default-src 'none'",h['Content-Security-Policy'])
        _,manifest,_=self.request('GET',DEVICE+'manifest.webmanifest');self.assertEqual(manifest['scope'],DEVICE)
        _,worker,_=self.request('GET',DEVICE+'sw.js',raw=True)
        self.assertNotIn((DEVICE+'status').encode(),worker);self.assertNotIn((OWNER+'ui').encode(),worker)
        self.assertIn(b"credentials:'omit'",worker)

    @unittest.skipUnless(os.environ.get('AGENTHQ_TEST_MOBILE_UI'),'explicit Playwright TLS PWA test')
    def test_actual_tls_browser_pairing_scoped_offline_static_and_revoke(self):
        self.run_browser(actions=False)

    def run_browser(self,*,actions):
        self.start(allow_actions=actions);public=subprocess.check_output(['openssl','x509','-in',str(self.cert),'-pubkey','-noout'],timeout=10)
        der=subprocess.check_output(['openssl','pkey','-pubin','-outform','DER'],input=public,timeout=10)
        pin=base64.b64encode(hashlib.sha256(der).digest()).decode('ascii')
        fixture=dict(origin=self.origin,pin=pin,actions=actions,credential=self.credential,allowed=self.one,job=self.job,
                     output=os.environ.get('AGENTHQ_MOBILE_UI_SCREENS'),marker=SECRET)
        script=Path(__file__).with_name('mobile_http_browser.cjs')
        p=subprocess.run(['node',str(script)],input=json.dumps(fixture),text=True,capture_output=True,timeout=90)
        self.assertEqual(p.returncode,0,p.stdout+p.stderr);self.assertNotIn(self.credential,p.stdout+p.stderr)


if __name__=='__main__':unittest.main()
