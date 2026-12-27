"""Synthetic owner-only store, real verified TLS loopback requests; no model/network services."""
import contextlib
import http.client
import io
import json
import os
import shutil
import socket
import sqlite3
import ssl
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from agenthq import core, mission, private_access as auth, private_server as api


SECRET_MARKER = 'synthetic-secret-never-return'


class Clock:
    def __init__(self):
        self.now = 1800000000

    def __call__(self):
        return self.now


class TestPrivateAccess(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tls_tmp = tempfile.TemporaryDirectory(prefix='hq-private-tls-')
        cls.addClassCleanup(cls.tls_tmp.cleanup)
        folder = Path(cls.tls_tmp.name).resolve()
        cls.cert, cls.key = folder/'cert.pem', folder/'key.pem'
        cfg = folder/'openssl.cnf'
        cfg.write_text('''[req]
prompt=no
distinguished_name=dn
x509_extensions=v3
[dn]
CN=Agent HQ synthetic test
[v3]
subjectAltName=IP:127.0.0.1
basicConstraints=critical,CA:TRUE
keyUsage=critical,digitalSignature,keyEncipherment,keyCertSign
extendedKeyUsage=serverAuth
''')
        openssl = shutil.which('openssl')
        if not openssl:
            raise RuntimeError('OpenSSL is required for actual TLS regression tests')
        subprocess.run([openssl, 'req','-x509','-newkey','rsa:2048','-nodes','-days','1',
                        '-config',str(cfg),'-keyout',str(cls.key),'-out',str(cls.cert)],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
        cls.key.chmod(0o600)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='hq-private-fixture-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.workspace = self.root/'workspace.db'
        self.workspace.touch(mode=0o600)
        with contextlib.closing(core.connect(str(self.workspace))) as conn:
            with conn:
                self.one = conn.execute('INSERT INTO projects(slug,name,path,summary) VALUES(?,?,?,?)',
                    ('allowed',SECRET_MARKER,'/private/fixture/allowed',SECRET_MARKER)).lastrowid
                self.two = conn.execute('INSERT INTO projects(slug,name,path,summary) VALUES(?,?,?,?)',
                    ('other',SECRET_MARKER,'/private/fixture/other',SECRET_MARKER)).lastrowid
                self.scope = conn.execute('SELECT scope_token FROM projects WHERE id=?',(self.one,)).fetchone()[0]
            core.add_task(conn, SECRET_MARKER, self.one, body=SECRET_MARKER)
            core.add_task(conn, SECRET_MARKER, self.two, body=SECRET_MARKER, status='done')
            core.log(conn, SECRET_MARKER, project_id=self.one)
            core.add_deal(conn, SECRET_MARKER, 123, project_id=self.one)
            a = mission.create_mission(conn, self.one, SECRET_MARKER)
            b = mission.create_mission(conn, self.two, SECRET_MARKER)
            mission.add_task(conn, a['id'], SECRET_MARKER, body=SECRET_MARKER)
            mission.add_task(conn, b['id'], SECRET_MARKER, body=SECRET_MARKER)
        self.auth_path = self.root/'auth.db'
        self.credential_file = self.root/'credential.json'
        self.clock = Clock()
        self.access = auth.Access.provision(self.auth_path,self.workspace,[self.one],self.credential_file,
                                            clock=self.clock)
        self.credential = json.loads(self.credential_file.read_text())['credential']
        self.server = None

    def start(self, **kw):
        if self.server is not None:
            self.fail('Duplicate test server startup')
        self.server = api.PrivateServer(self.access, api.tls_context(self.cert,self.key), 0, **kw)
        server = self.server
        t = threading.Thread(target=server.serve_forever, kwargs={'poll_interval':0.02}, daemon=True)
        t.start()
        def stop():
            server.shutdown(); server.server_close(); t.join(timeout=3)
        self.addCleanup(stop)
        self.port = server.server_address[1]
        self.origin = 'https://127.0.0.1:%d' % self.port
        self.context = ssl.create_default_context(cafile=str(self.cert))
        self.assertEqual('127.0.0.1', server.server_address[0])

    def request(self, method, path, *, value=None, body=None, headers=None, context=None, hostname='127.0.0.1'):
        hdr = dict(headers or {})
        if value is not None:
            body = json.dumps(value).encode()
            hdr.setdefault('Content-Type','application/json')
        with contextlib.closing(http.client.HTTPSConnection(hostname,self.port,timeout=4,
                                                    context=context or self.context)) as conn:
            conn.request(method, path, body=body, headers=hdr)
            response = conn.getresponse()
            data = response.read()
            return response.status, json.loads(data), dict(response.getheaders())

    def login(self, credential=None, **kw):
        header = {'Origin':self.origin}
        header.update(kw.pop('headers', {}))
        return self.request('POST','/api/private/login',value={'credential': credential or self.credential},
                            headers=header, **kw)

    def session(self):
        status, reply, headers = self.login()
        self.assertEqual(200,status)
        cookie = headers['Set-Cookie'].split(';')[0]
        return cookie, reply['csrf'], headers

    def seed_jobs(self):
        from agenthq import durable_jobs as q
        with contextlib.closing(core.connect(str(self.workspace))) as c:
            ids=[]
            for i,pid in enumerate((self.one,self.two)):
                mid=c.execute('SELECT id FROM missions WHERE project_id=?',(pid,)).fetchone()[0]
                tid=c.execute('SELECT id FROM mission_tasks WHERE mission_id=?',(mid,)).fetchone()[0]
                scope=c.execute('SELECT scope_token FROM projects WHERE id=?',(pid,)).fetchone()[0]
                mission.pin_base(c,mid,('a' if i==0 else 'b')*40)
                spec=q.build_spec(c,pid,scope,mid,tid)
                job=q.submit(c,spec,q.spec_digest(spec),'private-synthetic-job-'+str(i),scope_token=scope,allow_submit=True)
                ids.append(job['id'])
            return ids

    def test_dashboard_job_metadata_exact_scope_capability_and_revocation(self):
        own,other=self.seed_jobs();self.start(dashboard=True)
        ownpath='/api/private/projects/%d/jobs'%self.one
        foreign='/api/private/projects/%d/jobs'%self.two
        self.assertEqual(self.request('GET',ownpath)[0],401)
        cookie,csrf,_=self.session();h={'Cookie':cookie}
        code,out,headers=self.request('GET',ownpath,headers=h)
        self.assertEqual((code,out),(200,{'project_id':self.one,'jobs':[{'id':own,'state':'queued','cancel_requested':False}],'more':False}))
        self.assertEqual(headers['Cache-Control'],'no-store')
        self.assertNotIn(SECRET_MARKER,json.dumps(out))
        self.assertEqual(self.request('GET',foreign,headers=h)[:2],self.request('GET','/api/private/projects/99999/jobs',headers=h)[:2])
        self.assertEqual(self.request('GET',ownpath+'?project_id='+str(self.two),headers=h)[0],404)
        self.assertEqual(self.request('GET',ownpath,headers={**h,'Origin':'https://foreign.invalid'})[0],403)
        self.assertEqual(self.request('POST',ownpath,headers={**h,'Origin':self.origin,'X-HQ-CSRF':csrf})[0],404)
        with contextlib.closing(core.connect(str(self.workspace))) as c,c:
            c.execute('UPDATE projects SET path=? WHERE id=?',('/synthetic/replaced',self.one))
        self.assertEqual(self.request('GET',ownpath,headers=h)[0],404)
        self.access.revoke()
        self.assertEqual(self.request('GET',ownpath,headers=h)[0],401)

    def test_dashboard_job_ledger_bounded_and_old_registration_not_returned(self):
        from agenthq import durable_jobs as q
        own,_=self.seed_jobs()
        with contextlib.closing(core.connect(str(self.workspace))) as c:
            mid=c.execute('SELECT id FROM missions WHERE project_id=?',(self.one,)).fetchone()[0]
            scope=c.execute('SELECT scope_token FROM projects WHERE id=?',(self.one,)).fetchone()[0]
            for i in range(25):
                tid=mission.add_task(c,mid,SECRET_MARKER)['id']
                spec=q.build_spec(c,self.one,scope,mid,tid)
                q.submit(c,spec,q.spec_digest(spec),'synthetic-bounded-job-%d'%i,scope_token=scope,allow_submit=True)
            # Retained history from a prior registration must not be shown.
            with c:c.execute('UPDATE durable_jobs SET scope_digest=? WHERE id=?',('a'*64,own))
        self.start(dashboard=True);cookie,_,_=self.session()
        path='/api/private/projects/%d/jobs'%self.one
        code,out,_=self.request('GET',path,headers={'Cookie':cookie})
        self.assertEqual(code,200);self.assertEqual(len(out['jobs']),25);self.assertFalse(out['more'])
        self.assertNotIn(own,[j['id'] for j in out['jobs']])
        with contextlib.closing(core.connect(str(self.workspace))) as c:
            tid=mission.add_task(c,mid,SECRET_MARKER)['id']
            spec=q.build_spec(c,self.one,scope,mid,tid)
            q.submit(c,spec,q.spec_digest(spec),'one-more-job',scope_token=scope,allow_submit=True)
        code,out,_=self.request('GET',path,headers={'Cookie':cookie})
        self.assertEqual(code,200);self.assertEqual(len(out['jobs']),25);self.assertTrue(out['more'])

    def test_optional_private_ui_static_no_data_and_scoped_csrf_refresh(self):
        self.start(dashboard=True)
        with contextlib.closing(http.client.HTTPSConnection('127.0.0.1',self.port,timeout=4,context=self.context)) as c:
            c.request('GET','/api/private/ui')
            resp=c.getresponse();html=resp.read().decode();headers=dict(resp.getheaders())
        self.assertEqual(200,resp.status)
        self.assertIn('Private workspace',html)
        self.assertNotIn(SECRET_MARKER,html)
        self.assertIn("script-src 'self'",headers['Content-Security-Policy'])
        self.assertEqual('no-store',headers['Cache-Control'])
        self.assertEqual(401,self.request('GET','/api/private/projects')[0])
        self.assertEqual(404,self.request('GET','/')[0])
        cookie,csrf,_=self.session()
        h={'Origin':self.origin,'Cookie':cookie}
        self.assertEqual(403,self.request('POST','/api/private/session',headers=h)[0])
        self.assertEqual(403,self.request('POST','/api/private/session',headers={**h,'Origin':'https://elsewhere.invalid','X-HQ-UI':'1'})[0])
        code,rotated,_=self.request('POST','/api/private/session',headers={**h,'X-HQ-UI':'1'})
        self.assertEqual(200,code)
        self.assertNotEqual(csrf,rotated['csrf'])
        self.assertEqual(403,self.request('POST','/api/private/logout',headers={**h,'X-HQ-CSRF':csrf})[0])
        self.assertEqual(200,self.request('POST','/api/private/logout',headers={**h,'X-HQ-CSRF':rotated['csrf']})[0])
        self.assertEqual(401,self.request('GET','/api/private/projects',headers={'Cookie':cookie})[0])

    @unittest.skipUnless(os.environ.get('AGENTHQ_TEST_PRIVATE_UI'), 'explicit Playwright local TLS UI test')
    def test_real_private_ui_browser_sign_in_reload_scope_and_logout(self):
        import base64,hashlib
        job,foreign_job=self.seed_jobs()
        self.start(dashboard=True)
        public=subprocess.check_output(['openssl','x509','-in',str(self.cert),'-pubkey','-noout'],timeout=10)
        der=subprocess.check_output(['openssl','pkey','-pubin','-outform','DER'],input=public,timeout=10)
        pin=base64.b64encode(hashlib.sha256(der).digest()).decode('ascii')
        fixture={'origin':self.origin,'pin':pin,'credential':self.credential,'allowed':self.one,'forbidden':self.two,'job':job,'foreign_job':foreign_job,'output':os.environ.get('AGENTHQ_PRIVATE_UI_SCREENS')}
        script=Path(__file__).with_name('private_dashboard_browser.cjs')
        proc=subprocess.run(['node',str(script)],input=json.dumps(fixture),text=True,capture_output=True,timeout=70)
        self.assertEqual(0,proc.returncode,proc.stdout+proc.stderr)
        self.assertNotIn(self.credential,proc.stdout+proc.stderr)

    def scoped_chat_fixture(self, *, grant_both=False):
        from agenthq import local_chat
        roots=[];ids=[];stores={};tokens={}
        for name in ('chat-one','chat-two'):
            folder=self.root/name;folder.mkdir()
            roots.append(folder)
            subprocess.run(['git','init','-q',str(folder)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                           env={'PATH':os.defpath,'HOME':str(self.root),'GIT_CONFIG_NOSYSTEM':'1','GIT_CONFIG_GLOBAL':os.devnull})
            with contextlib.closing(core.connect(str(self.workspace))) as conn:
                row=core.register(conn,str(folder))
            pid=row['id'];ids.append(pid);tokens[pid]=row['scope_token']
            chatdb=self.root/(name+'.sqlite');local_chat.initialize(str(self.workspace),str(chatdb),folder,allow_create=True)
            stores[pid]=chatdb
        self.access=auth.Access.provision(self.root/'chat-auth.sqlite',self.workspace,ids if grant_both else ids[:1],
                                         self.root/'chat-credential.json',clock=self.clock)
        self.credential=json.loads((self.root/'chat-credential.json').read_text())['credential']
        return ids,tokens,stores,roots

    def chat_request(self, cookie, csrf, value, **extra):
        headers={'Origin':self.origin,'Cookie':cookie,'X-HQ-CSRF':csrf,'X-HQ-UI':'1'}
        headers.update(extra)
        return self.request('POST','/api/private/chat',value=value,headers=headers)

    def test_private_chat_disabled_without_explicit_stores(self):
        self.start(dashboard=True)
        cookie,csrf,_=self.session()
        status,_,_=self.chat_request(cookie,csrf,{'action':'scope','project_id':self.one})
        self.assertEqual(status,404)
        _,data,_=self.request('GET','/api/private/projects',headers={'Cookie':cookie})
        self.assertNotIn('chat_projects',data)

    def test_private_chat_auth_scope_lifecycle_and_concurrent_revision(self):
        from concurrent.futures import ThreadPoolExecutor
        ids,tokens,stores,_=self.scoped_chat_fixture()
        self.start(dashboard=True,chat_stores=stores)
        p,q=ids;cookie,csrf,_=self.session()
        def request(action,expected=200,**fields):
            value={'action':action,'project_id':p,**({} if action=='scope' else {'project_token':tokens[p]}),**fields}
            code,out,headers=self.chat_request(cookie,csrf,value)
            self.assertEqual(code,expected,out);self.assertEqual(headers['Cache-Control'],'no-store')
            return out
        self.assertEqual(401,self.chat_request('not-a-session',csrf,{'action':'scope','project_id':p})[0])
        self.assertEqual(403,self.chat_request(cookie,'x'*43,{'action':'scope','project_id':p})[0])
        self.assertEqual(403,self.chat_request(cookie,csrf,{'action':'scope','project_id':p},Origin='https://other.invalid')[0])
        self.assertEqual(403,self.chat_request(cookie,csrf,{'action':'scope','project_id':p},**{'X-HQ-UI':'0'})[0])
        _,listing,_=self.request('GET','/api/private/projects',headers={'Cookie':cookie})
        self.assertEqual(listing['chat_projects'],[p]);self.assertNotIn(tokens[p],json.dumps(listing))
        request('scope',404,project_id=q)
        request('list',404,project_token='é'*32)
        request('list',404,project_token=tokens[q])
        request('list',400,workspace_db='forbidden')
        self.assertEqual(request('scope')['result']['conversations'],[])
        request('new',403,provider='codex',title='Local chat',allow_record=False)
        request('new',400,provider='fixture',title='Synthetic checksum',allow_record=True)
        created=request('new',provider='codex',title='Local chat',allow_record=True)['result'];cid=created['id']
        request('show',403,conversation_id=cid,include_messages=False)
        request('send',403,conversation_id=cid,message='Not approved',expected_revision=1,allow_record=False)
        values=[{'action':'send','project_id':p,'project_token':tokens[p],'conversation_id':cid,
                 'message':m,'expected_revision':1,'allow_record':True} for m in ['First synthetic draft','Second synthetic draft']]
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes=list(pool.map(lambda value:self.chat_request(cookie,csrf,value),values))
        self.assertEqual(sorted(x[0] for x in outcomes),[200,409])
        success=next(out['result'] for code,out,_ in outcomes if code==200)
        self.assertFalse(success['provider_dispatched'])
        self.assertEqual(success['revision'],2)
        listed=request('list');self.assertNotIn('synthetic draft',json.dumps(listed))
        shown=request('show',conversation_id=cid,include_messages=True)['result'];self.assertEqual(len(shown['turns']),1)
        self.assertIn(shown['turns'][0]['message'],[v['message'] for v in values])
        self.assertEqual(shown['turns'][0]['state'],'draft');self.assertFalse(shown['live_model_execution_enabled'])
        tid=shown['turns'][0]['id']
        request('run',400,conversation_id=cid,turn_id=tid)
        request('cancel',409,conversation_id=cid,turn_id=tid,expected_revision=1,allow_cancel=True)
        request('cancel',403,conversation_id=cid,turn_id=tid,expected_revision=2,allow_cancel=False)
        cancelled=request('cancel',conversation_id=cid,turn_id=tid,expected_revision=2,allow_cancel=True)['result']
        self.assertEqual(cancelled['turn']['state'],'cancelled');self.assertFalse(cancelled['process_stop_claimed'])
        # Test credential-pattern protection with a synthetic string, not an actual credential.
        request('send',400,conversation_id=cid,message='sk-'+'a'*45,expected_revision=3,allow_record=True)
        self.assertEqual(self.chat_request(cookie,csrf,{'action':'show','project_id':p,'project_token':tokens[p],
                         'conversation_id':'a'*32,'include_messages':True})[0],404)
        with contextlib.closing(core.connect(str(self.workspace))) as conn,conn:
            conn.execute('UPDATE projects SET scope_token=? WHERE id=?',('a'*32,p))
        request('scope',404);request('show',404,conversation_id=cid,include_messages=True)

    def test_private_chat_separate_files_and_replacement_refusal(self):
        ids,tokens,stores,_=self.scoped_chat_fixture(grant_both=True);p,q=ids
        self.start(dashboard=True,chat_stores=stores);cookie,csrf,_=self.session()
        def call(pid,action,**kw):
            return self.chat_request(cookie,csrf,{'action':action,'project_id':pid,
                **({} if action=='scope' else {'project_token':tokens[pid]}),**kw})
        code,out,_=call(p,'new',provider='acp',title='Scoped record',allow_record=True)
        self.assertEqual(code,200);cid=out['result']['id']
        self.assertEqual(call(q,'show',conversation_id=cid,include_messages=True)[0],404)
        self.assertEqual(call(q,'scope')[1]['result']['conversations'],[])
        # Replacing a configured file must fail closed even if it is another valid owner file.
        stores[p].rename(self.root/'held-chat.sqlite');stores[q].rename(stores[p])
        self.assertEqual(call(p,'scope')[0],404)
        self.access.revoke()
        self.assertEqual(call(q,'scope')[0],401)

    @unittest.skipUnless(os.environ.get('AGENTHQ_TEST_PRIVATE_UI'), 'explicit Playwright local TLS UI test')
    def test_private_chat_real_browser(self):
        import base64,hashlib
        ids,_,stores,_=self.scoped_chat_fixture()
        self.start(dashboard=True,chat_stores=stores,request_limit=512)
        public=subprocess.check_output(['openssl','x509','-in',str(self.cert),'-pubkey','-noout'],timeout=10)
        der=subprocess.check_output(['openssl','pkey','-pubin','-outform','DER'],input=public,timeout=10)
        pin=base64.b64encode(hashlib.sha256(der).digest()).decode('ascii')
        for index,(engine,width) in enumerate((('chromium',390),('chromium',1440),('webkit',390),('webkit',1440))):
            with self.subTest(engine=engine,width=width):
                if index:
                    file=self.root/('browser-credential-%d.json'%index)
                    self.access.issue(file);self.credential=json.loads(file.read_text())['credential']
                fixture={'origin':self.origin,'pin':pin,'credential':self.credential,'allowed':ids[0],'forbidden':ids[1],
                         'engine':engine,'width':width,'output':os.environ.get('AGENTHQ_CHAT_SCREENS')}
                script=Path(__file__).with_name('private_chat_browser.cjs')
                proc=subprocess.run(['node',str(script)],input=json.dumps(fixture),text=True,capture_output=True,timeout=55)
                self.assertEqual(0,proc.returncode,proc.stdout+proc.stderr)
                self.assertNotIn(self.credential,proc.stdout+proc.stderr)
                print(proc.stdout.strip())

    def test_actual_tls_scope_headers_privacy_and_cookie(self):
        self.start()
        captured = io.StringIO()
        with contextlib.redirect_stdout(captured), contextlib.redirect_stderr(captured):
            cookie, csrf, headers = self.session()
            self.assertEqual('no-store', headers['Cache-Control'])
            for attr in ('Path=/','Secure','HttpOnly','SameSite=Strict','Max-Age=1800'):
                self.assertIn(attr,headers['Set-Cookie'])
            status, data, _ = self.request('GET','/api/private/projects',headers={'Cookie':cookie})
            self.assertEqual(200,status)
            self.assertEqual([self.one],[x['project_id'] for x in data['projects']])
            project = data['projects'][0]
            self.assertEqual(1,project['tasks']['todo'])
            self.assertEqual(0,project['tasks']['done'])
            self.assertEqual(1,project['missions'])
            self.assertEqual(1,project['mission_tasks']['queued'])
            self.assertEqual(project,self.request('GET','/api/private/projects/%d' % self.one,
                                                  headers={'Cookie':cookie})[1])
        serialized = json.dumps(data)
        for forbidden in ('/private/fixture',SECRET_MARKER,self.scope,self.credential,cookie.split('=',1)[1],csrf):
            self.assertNotIn(forbidden,serialized)
            self.assertNotIn(forbidden,captured.getvalue())
        # Scope nonce is a registration fence deliberately stored in the protected
        # policy, never a secret; only actual credential material must be absent.
        for secret in (self.credential,cookie.split('=',1)[1],csrf,SECRET_MARKER):
            self.assertFalse(secret.encode() in self.auth_path.read_bytes(), 'Plaintext secret stored')
        self.assertEqual(0o600,stat.S_IMODE(self.auth_path.stat().st_mode))
        self.assertEqual(0o600,stat.S_IMODE(self.credential_file.stat().st_mode))
        with contextlib.closing(sqlite3.connect(str(self.workspace))) as conn, conn:
            self.assertEqual(2,conn.execute('SELECT COUNT(*) FROM projects').fetchone()[0])
            self.assertNotIn('owner_sessions',[r[0] for r in conn.execute('SELECT name FROM sqlite_master')])

    def test_unknown_legacy_and_unauthenticated_routes(self):
        self.start()
        for path in ('/','/api/state','/api/action','/api/handoff/1/1','/review/1','/assets/shell.js','/api/private/projects/%d/jobs'%self.one):
            self.assertEqual(404,self.request('GET',path)[0])
        for path in ('/api/private/projects','/api/private/projects/%d'%self.one):
            self.assertEqual(401,self.request('GET',path,headers={'X-AgentHQ':'1'})[0])
        self.assertEqual(403,self.request('POST','/api/action',value={})[0])

    def test_one_time_login_simultaneous_replay(self):
        self.start(login_limit=20)
        barrier = threading.Barrier(6)
        def try_login(_):
            barrier.wait(timeout=3)
            return self.login()[0]
        with ThreadPoolExecutor(max_workers=6) as pool:
            results=list(pool.map(try_login,range(6)))
        self.assertEqual([200]+[401]*5,sorted(results))
        self.assertEqual(401,self.login()[0])
        with contextlib.closing(sqlite3.connect(str(self.auth_path))) as conn, conn:
            self.assertEqual(1,conn.execute('SELECT COUNT(*) FROM owner_sessions').fetchone()[0])
            self.assertEqual(0,conn.execute('SELECT COUNT(*) FROM pending_credential').fetchone()[0])

    def test_wrong_trust_host_and_plaintext(self):
        self.start()
        with self.assertRaises(ssl.SSLCertVerificationError):
            self.request('GET','/api/private/projects',context=ssl.create_default_context())
        with self.assertRaises(ssl.SSLCertVerificationError):
            self.request('GET','/api/private/projects',hostname='localhost')
        with contextlib.closing(http.client.HTTPConnection('127.0.0.1',self.port,timeout=3)) as conn:
            with self.assertRaises((OSError,http.client.HTTPException)):
                conn.request('GET','/api/private/projects'); conn.getresponse()
        self.assertEqual(403,self.request('GET','/api/private/projects',headers={'Host':'evil.example'})[0])
        self.assertEqual(403,self.request('GET','/api/private/projects',headers={'Host':'localhost:%d'%self.port})[0])

    def test_cross_origin_and_forged_forwarded_header_fail(self):
        self.start(login_limit=20)
        for origin in ('https://evil.example','null','http://127.0.0.1:%d'%self.port):
            self.assertEqual(403,self.login(headers={'Origin':origin})[0])
        self.assertEqual(403,self.request('POST','/api/private/login',value={'credential':self.credential})[0])
        self.assertEqual(403,self.login(headers={'X-Forwarded-Host':'localhost'})[0])
        self.assertEqual(403,self.login(headers={'Forwarded':'for=127.0.0.1'})[0])
        self.assertEqual(403,self.login(headers={'Sec-Fetch-Site':'cross-site'})[0])
        cookie,_,_=self.session()
        self.assertEqual(403,self.request('GET','/api/private/projects',headers={'Cookie':cookie,'Origin':'https://evil.example'})[0])
        self.assertEqual(403,self.request('GET','/api/private/projects',headers={'Cookie':cookie,'Sec-Fetch-Site':'cross-site'})[0])

    def test_duplicate_headers_and_malformed_credentials(self):
        self.start(login_limit=20)
        with contextlib.closing(http.client.HTTPSConnection('127.0.0.1',self.port,context=self.context,timeout=3)) as conn:
            conn.putrequest('GET','/api/private/projects',skip_host=True)
            conn.putheader('Host',self.server.host);conn.putheader('Host',self.server.host)
            conn.endheaders();response=conn.getresponse();self.assertEqual(400,response.status);response.read()
        h={'Origin':self.origin,'Content-Type':'application/json'}
        bads=(b'{"credential":"x","credential":"y"}', b'NaN',b'{',b'{}',b'{"credential":null}',b' '*513)
        for body in bads:
            self.assertIn(self.request('POST','/api/private/login',body=body,headers=h)[0],(400,401))
        cookie,_,_=self.session()
        self.assertEqual(401,self.request('GET','/api/private/projects',headers={'Cookie':cookie+'; '+cookie})[0])
        self.assertEqual(401,self.request('GET','/api/private/projects',headers={'Cookie':api.COOKIE+'='+'x'*43})[0])

    def test_other_project_and_forged_requests_look_not_found(self):
        self.start()
        cookie,_,_=self.session()
        def project(p, headers=None):
            return self.request('GET','/api/private/projects/%d'%p,headers={'Cookie':cookie,**(headers or {})})[:2]
        self.assertEqual(project(999999),project(self.two))
        self.assertEqual((404,{'error':'Not found'}),project(self.two,{'X-Project-Scope':self.scope}))
        path='/api/private/projects/%d?project_token=%s'%(self.one,self.scope)
        self.assertEqual(404,self.request('GET',path,headers={'Cookie':cookie})[0])
        self.assertEqual(404,self.request('POST','/api/private/project_import',value={'path':'/etc'},
                                            headers={'Cookie':cookie,'Origin':self.origin})[0])

    def test_scope_identity_rebind_and_reused_id(self):
        self.start()
        cookie,_,_=self.session()
        with contextlib.closing(sqlite3.connect(str(self.workspace))) as conn, conn:
            conn.execute('UPDATE projects SET path=? WHERE id=?',('/private/fixture/rebound',self.one))
            self.assertNotEqual(self.scope,conn.execute('SELECT scope_token FROM projects WHERE id=?',(self.one,)).fetchone()[0])
        self.assertEqual(404,self.request('GET','/api/private/projects/%d'%self.one,headers={'Cookie':cookie})[0])
        self.assertEqual({'projects':[]},self.request('GET','/api/private/projects',headers={'Cookie':cookie})[1])
        with contextlib.closing(sqlite3.connect(str(self.workspace))) as conn, conn:
            conn.execute('DELETE FROM projects WHERE id=?',(self.one,))
            conn.execute('INSERT INTO projects(id,slug,name,path) VALUES(?,?,?,?)',
                         (self.one,'allowed',SECRET_MARKER,'/private/fixture/allowed'))
        self.assertEqual(404,self.request('GET','/api/private/projects/%d'%self.one,headers={'Cookie':cookie})[0])

    def test_logout_requires_csrf_origin_and_revokes(self):
        self.start()
        cookie,csrf,_=self.session()
        path='/api/private/logout'
        def logout(**headers):
            return self.request('POST',path,headers={'Cookie':cookie,**headers})
        self.assertEqual(403,logout(Origin=self.origin)[0])
        self.assertEqual(403,logout(Origin=self.origin,**{'X-HQ-CSRF':'z'*43})[0])
        self.assertEqual(403,logout(Origin='https://evil.example',**{'X-HQ-CSRF':csrf})[0])
        self.assertEqual(200,self.request('GET','/api/private/projects',headers={'Cookie':cookie})[0])
        result=logout(Origin=self.origin,**{'X-HQ-CSRF':csrf})
        self.assertEqual(200,result[0]);self.assertIn('Max-Age=0',result[2]['Set-Cookie'])
        self.assertEqual(401,logout(Origin=self.origin,**{'X-HQ-CSRF':csrf})[0])
        self.assertEqual(401,self.request('GET','/api/private/projects',headers={'Cookie':cookie})[0])

    def test_session_and_credential_expiry_clock_rollback(self):
        self.start(login_limit=20)
        self.clock.now+=301
        self.assertEqual(401,self.login()[0])
        self.clock.now-=302
        self.assertEqual(401,self.login()[0])
        self.clock.now+=1000
        next_file=self.root/'next.json'
        self.access.issue(next_file)
        credential=json.loads(next_file.read_text())['credential']
        cookie=self.login(credential)[2]['Set-Cookie'].split(';')[0]
        self.clock.now-=1
        self.assertEqual(401,self.request('GET','/api/private/projects',headers={'Cookie':cookie})[0])
        self.clock.now+=1801
        self.assertEqual(401,self.request('GET','/api/private/projects',headers={'Cookie':cookie})[0])

    def test_rotate_and_revoke_with_separate_store_access(self):
        self.start()
        cookie,_,_=self.session()
        other=auth.Access(self.auth_path,clock=self.clock)
        next_file=self.root/'next.json';other.issue(next_file)
        self.assertEqual(401,self.request('GET','/api/private/projects',headers={'Cookie':cookie})[0])
        self.assertEqual(401,self.login()[0])
        new=json.loads(next_file.read_text())['credential']
        second=self.login(new)[2]['Set-Cookie'].split(';')[0]
        other.revoke();other.revoke()
        self.assertEqual(401,self.request('GET','/api/private/projects',headers={'Cookie':second})[0])
        another=self.root/'another.json';other.issue(another);other.revoke()
        self.assertEqual(401,self.login(json.loads(another.read_text())['credential'])[0])

    def test_explicit_multiple_projects_other_private_store_session_rejected(self):
        alternate=self.root/'alternate-auth.db'; tokenfile=self.root/'alternate.json'
        other=auth.Access.provision(alternate,self.workspace,[self.one,self.two],tokenfile,clock=self.clock)
        second,_,_=other.login(json.loads(tokenfile.read_text())['credential'])
        self.assertEqual([self.one,self.two],[x['project_id'] for x in other.projects(second)['projects']])
        with self.assertRaises(auth.InvalidSession):self.access.projects(second)
        self.start();cookie,_,_=self.session()
        self.assertEqual(401,self.request('GET','/api/private/projects',headers={'Cookie':api.COOKIE+'='+second})[0])
        self.assertEqual(404,self.request('GET','/api/private/projects/%d'%self.two,headers={'Cookie':cookie})[0])

    def test_workspace_file_replacement_cannot_reuse_grants(self):
        self.start()
        cookie,_,_=self.session()
        prior=self.root/'prior.db';self.workspace.rename(prior)
        shutil.copyfile(prior,self.workspace);self.workspace.chmod(0o600)
        self.assertEqual(503,self.request('GET','/api/private/projects',headers={'Cookie':cookie})[0])
        # Revocation must be possible even when the pinned workspace no longer exists.
        auth.Access(self.auth_path).revoke()
        self.assertEqual(401,self.request('GET','/api/private/projects',headers={'Cookie':cookie})[0])

    def test_rate_limit_actual_http_and_window_unblocks(self):
        self.start(login_limit=3,request_limit=8)
        for _ in range(3):self.assertEqual(401,self.login('z'*43)[0])
        self.assertEqual(429,self.login()[0])
        for _ in range(4):self.assertEqual(401,self.request('GET','/api/private/projects')[0])
        self.assertEqual(429,self.request('GET','/api/private/projects')[0])
        limiter=api.RateLimit(2,window=5,clock=self.clock)
        self.assertTrue(limiter.allow());self.assertTrue(limiter.allow());self.assertFalse(limiter.allow())
        self.clock.now+=5;self.assertTrue(limiter.allow())

    def test_slow_trickle_connection_deadline(self):
        self.start(request_timeout=1)
        with socket.create_connection(('127.0.0.1',self.port),timeout=3) as raw:
            with self.context.wrap_socket(raw,server_hostname='127.0.0.1') as tls:
                tls.settimeout(2)
                tls.sendall(b'GET /api/private/projects HTTP/1.1\r\n')
                started=time.monotonic()
                # Feed bytes sooner than the per-read socket timeout, but beyond
                # the total deadline. The server must close rather than idle forever.
                closed=False
                for _ in range(10):
                    try: tls.sendall(b'H')
                    except OSError:
                        closed=True;break
                    time.sleep(.15)
                if not closed:
                    try: closed=(tls.recv(1)==b'')
                    except OSError: closed=True
                self.assertTrue(closed)
                self.assertLess(time.monotonic()-started,3.5)
        self.assertEqual(401,self.request('GET','/api/private/projects')[0])

    def test_exclusive_paths_no_implicit_store_and_permission_checks(self):
        self.assertRaises(ValueError,auth.Access,'relative.db')
        uncreated=self.root/'missing.db'
        self.assertRaises(OSError,auth.Access,uncreated);self.assertFalse(uncreated.exists())
        link=self.root/'link.db';link.symlink_to(self.auth_path)
        self.assertRaises(ValueError,auth.Access,link)
        self.auth_path.chmod(0o644)
        self.assertRaises(ValueError,auth.Access,self.auth_path)
        self.auth_path.chmod(0o600)
        self.assertRaises(FileExistsError,self.access.issue,self.credential_file)
        # Collision in credential output must not leave a half-created auth store.
        output=self.root/'unused-auth.db'
        self.assertRaises(FileExistsError,auth.Access.provision,output,self.workspace,[self.one],self.credential_file)
        self.assertFalse(output.exists())
        self.assertRaises(ValueError,auth.Access.provision,output,self.workspace,[999999],self.root/'unused-credential')
        self.assertFalse(output.exists())
        # Previous pending credential is still usable: failed rotation did not mutate auth.
        session,_,_=self.access.login(self.credential)
        self.assertEqual(self.one,self.access.projects(session)['projects'][0]['project_id'])

    def test_cli_explicit_provision_revoke_no_secrets_in_output(self):
        new_auth=self.root/'cli-auth.db';new_credential=self.root/'cli-token.json'
        root=Path(__file__).resolve().parents[1]
        def cli(*args):
            return subprocess.run([sys.executable,'-m','agenthq.private_access',*map(str,args)], cwd=str(root),
                                  capture_output=True,text=True,timeout=15,env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1'})
        result=cli('provision','--auth-db',new_auth,'--workspace-db',self.workspace,
                   '--project-id',self.one,'--credential-out',new_credential)
        self.assertEqual(0,result.returncode,result.stderr)
        credential=json.loads(new_credential.read_text())['credential']
        self.assertNotIn(credential,result.stdout+result.stderr)
        access=auth.Access(new_auth);session,csrf,_=access.login(credential)
        self.assertEqual(self.one,access.projects(session)['projects'][0]['project_id'])
        revoked=cli('revoke','--auth-db',new_auth)
        self.assertEqual(0,revoked.returncode,revoked.stderr)
        self.assertNotIn(session,revoked.stdout+revoked.stderr);self.assertNotIn(csrf,revoked.stdout+revoked.stderr)
        with self.assertRaises(auth.InvalidSession):access.projects(session)


if __name__ == '__main__':
    unittest.main()
