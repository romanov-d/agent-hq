"""Ordinary local two-organization provisioning/sign-in/read/revoke workflows.

Uses a real TLS server, verified fixture certificate, and disposable workspace.
No external endpoints, model calls, credentials or user workspace.
"""
from contextlib import closing, redirect_stderr, redirect_stdout
import http.client
import io
import json
import os
from pathlib import Path
import shutil
import ssl
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from agenthq import audit_ledger, core, team_access, team_admin, mission, team_portal, team_portal_server as api, team_provision


class TeamPortal(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(prefix='hq-team-tls-')
        cls.addClassCleanup(tmp.cleanup)
        folder = Path(tmp.name).resolve()
        cls.cert, cls.key = folder/'cert.pem', folder/'key.pem'
        cfg = folder/'openssl.cnf'
        cfg.write_text('''[req]
prompt=no
distinguished_name=dn
x509_extensions=v3
[dn]
CN=Agent HQ synthetic team
[v3]
subjectAltName=IP:127.0.0.1
basicConstraints=critical,CA:TRUE
keyUsage=critical,digitalSignature,keyEncipherment,keyCertSign
extendedKeyUsage=serverAuth
''')
        openssl = shutil.which('openssl')
        if not openssl:
            raise RuntimeError('OpenSSL required for verified local TLS')
        subprocess.run([openssl, 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1',
                        '-config', str(cfg), '-keyout', str(cls.key), '-out', str(cls.cert)],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
        cls.key.chmod(0o600)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='hq-team-portal-synthetic-')
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.db = self.root/'workspace.sqlite'
        self.db.touch(mode=0o600)
        self.c = core.connect(str(self.db))
        self.addCleanup(self.c.close)
        self.orgs = {}
        for org in ('alpha','beta'):
            with self.c:
                pid = self.c.execute('INSERT INTO projects(slug,name,path) VALUES(?,?,?)',
                                     (org, org.title()+' project', '/fixture/private/'+org)).lastrowid
                scope = self.c.execute('SELECT scope_token FROM projects WHERE id=?',(pid,)).fetchone()[0]
            # Public CLI entrypoint produces a new private credential, not stdout secret.
            filename = self.root/(org+'-owner.json')
            args = ['--db',str(self.db),'--org',org]
            out = self.provision(*args,'bootstrap','--owner-authorized','--out',str(filename))
            credential = json.loads(filename.read_text())['credential']
            self.assertEqual(stat.S_IMODE(filename.stat().st_mode),0o600)
            self.assertNotIn(credential,json.dumps(out))
            self.provision(*args,'admit','--owner-authorized','--project',str(pid),prompts=[credential,scope])
            self.orgs[org] = dict(credential=credential,member=out['member_id'],pid=pid,scope=scope)
        with self.c:
            self.c.execute('INSERT INTO projects(slug,name,path) VALUES(?,?,?)',
                           ('solo','Owner-only workspace','/fixture/private/solo'))

    def start(self, *, dashboard=False):
        self.portal = team_portal.PortalAccess(self.db)
        self.server = api.TeamServer(self.portal, api.tls_context(self.cert,self.key), 0, dashboard=dashboard)
        self.thread = threading.Thread(target=self.server.serve_forever,kwargs={'poll_interval':0.02},daemon=True)
        self.thread.start()
        self.addCleanup(self.stop)
        self.port = self.server.server_address[1]
        self.origin = 'https://127.0.0.1:%s'%self.port
        self.context = ssl.create_default_context(cafile=str(self.cert))
        self.assertEqual(self.server.server_address[0],'127.0.0.1')

    def stop(self):
        self.server.shutdown(); self.server.server_close(); self.thread.join(timeout=3)

    def provision(self,*args,prompts=()):
        out,err=io.StringIO(),io.StringIO()
        with redirect_stdout(out),redirect_stderr(err),patch.object(team_provision,'_secret',side_effect=prompts):
            rc=team_provision.main(args)
        self.assertEqual(rc,0,err.getvalue())
        for secret in prompts:
            self.assertNotIn(secret,out.getvalue()+err.getvalue())
        return json.loads(out.getvalue())

    def request(self,verb,route,value=None,*,session=None,csrf=False,expected=200,extra=None):
        headers=dict(extra or {})
        if verb=='POST': headers['Origin']=self.origin
        if session is not None:
            headers['Cookie']=session['cookie']
            if csrf: headers['X-HQ-CSRF']=session['csrf']
        raw=None if value is None else json.dumps(value).encode()
        if raw is not None: headers['Content-Type']='application/json'
        with closing(http.client.HTTPSConnection('127.0.0.1',self.port,context=self.context,timeout=5)) as client:
            client.request(verb,route,body=raw,headers=headers)
            result=client.getresponse(); data=json.loads(result.read()); meta=dict(result.getheaders())
            self.assertEqual(result.status,expected,data)
            self.assertEqual(meta['Cache-Control'],'no-store')
        return data,meta

    def signin(self,org,credential,*,activate=False):
        data,meta=self.request('POST','/api/team/'+('activate' if activate else 'login'),
                               {'org_id':org,'credential':credential})
        self.assertEqual(data['expires_in'],1800)
        cookie=meta['Set-Cookie']
        self.assertTrue(cookie.startswith(api.COOKIE+'='))
        for attr in ('Secure','HttpOnly','SameSite=Strict','Path=/','Max-Age=1800'):
            self.assertIn(attr,cookie)
        self.assertNotIn(credential,json.dumps(data)+cookie)
        return {'cookie':cookie.split(';')[0],'csrf':data['csrf']}

    def invite(self,org,role):
        owner=self.orgs[org]
        # Ordinary existing domain invitation; invite is then consumed by real TLS client.
        return team_access.invite(self.c,owner['credential'],org,role,project_grants=[
            dict(project_id=owner['pid'],scope_token=owner['scope'],role=role)])

    def projects(self,session,expected=200):
        return self.request('GET','/api/team/projects',session=session,expected=expected)[0]

    def test_existing_admin_signin_two_orgs_and_logout_retains_terminal_access(self):
        self.start()
        sessions={org:self.signin(org,owner['credential']) for org,owner in self.orgs.items()}
        for org,session in sessions.items():
            owner=self.orgs[org]
            info=self.request('POST','/api/team/session',session=session,extra={'X-HQ-Team-UI':'1'})[0]
            self.assertEqual((info['org_id'],info['member_id'],info['org_role']),(org,owner['member'],'admin'))
            self.assertEqual(self.projects(session)['projects'],[]) # owner admission alone is not a grant
            team_access.change_project_role(self.c,owner['credential'],org,owner['pid'],owner['scope'],owner['member'],'admin')
            rows=self.projects(session)['projects']
            self.assertEqual([(x['project_id'],x['name']) for x in rows],[(owner['pid'],org.title()+' project')])
            self.assertNotIn(owner['scope'],json.dumps(rows))
            self.assertNotIn('/fixture/private',json.dumps(rows))
            self.assertNotIn('Owner-only workspace',json.dumps(rows))
        owner=self.orgs['alpha']
        team_access.change_project_role(self.c,owner['credential'],'alpha',owner['pid'],owner['scope'],owner['member'],None)
        self.assertEqual(self.projects(sessions['alpha'])['projects'],[])
        team_access.change_project_role(self.c,owner['credential'],'alpha',owner['pid'],owner['scope'],owner['member'],'viewer')
        self.assertEqual(self.projects(sessions['alpha'])['projects'][0]['role'],'viewer')
        _,headers=self.request('POST','/api/team/logout',session=sessions['alpha'],csrf=True)
        self.assertIn('Max-Age=0',headers['Set-Cookie'])
        self.projects(sessions['alpha'],expected=401)
        self.assertEqual(self.projects(sessions['beta'])['org_id'],'beta')
        # Logout did not revoke the existing admin's legitimate terminal credential.
        team_access.authorize(self.c,self.orgs['alpha']['credential'],'alpha','org.read')
        self.assertEqual(len(self.projects(self.signin('alpha',self.orgs['alpha']['credential']))['projects']),1)

    def test_invite_activation_scoped_report_and_normal_admin_revocation(self):
        self.start()
        invite=self.invite('alpha','viewer')
        member=self.signin('alpha',invite['invitation'],activate=True)
        row=self.projects(member)['projects'][0]
        self.assertEqual((row['project_id'],row['role']),(self.orgs['alpha']['pid'],'viewer'))
        report=self.request('POST','/api/team/report',{'project_refs':[{
                    'project_id':row['project_id'],'registration_digest':row['registration_digest']}]},
                    session=member,csrf=True)[0]
        self.assertEqual(report['total']['project_count'],1)
        self.assertEqual(report['selected_project_ids'],[row['project_id']])
        self.assertTrue(report['coverage']['browser_session_supported'])
        self.assertFalse(report['coverage']['remote_identity_verified'])
        owner=self.orgs['alpha']
        old=team_admin.inspect(self.c,owner['credential'],'alpha',invite['member_id'])['member']
        team_admin.change(self.c,owner['credential'],'alpha',invite['member_id'],'revoke-member',old['revision'],apply=True)
        self.projects(member,expected=401)
        self.assertTrue(audit_ledger.verify(self.c,dict(org_id='alpha',project_id=None,scope_token=None))['valid'])

    def test_invited_user_logout_ends_issued_access_and_member_can_use_terminal_activation(self):
        self.start()
        invite=self.invite('beta','operator')
        session=self.signin('beta',invite['invitation'],activate=True)
        self.assertEqual(self.projects(session)['projects'][0]['role'],'operator')
        self.request('POST','/api/team/logout',session=session,csrf=True)
        self.projects(session,expected=401)
        credentials=self.c.execute('SELECT revoked_at FROM team_access_credentials WHERE member_id=?',(invite['member_id'],)).fetchall()
        self.assertEqual(len(credentials),1)
        self.assertIsNotNone(credentials[0][0])
        self.assertTrue(audit_ledger.verify(self.c,dict(org_id='beta',project_id=None,scope_token=None))['valid'])
        # Repeated login path is terminal activation, using an ordinary existing credential.
        invite=self.invite('beta','reviewer')
        durable=team_access.activate(self.c,'beta',invite['invitation'])
        s=self.signin('beta',durable['credential'])
        self.request('POST','/api/team/logout',session=s,csrf=True)
        self.assertEqual(self.projects(self.signin('beta',durable['credential']))['projects'][0]['role'],'reviewer')

    def test_server_module_entrypoint_real_tls_and_no_legacy_owner_routes(self):
        # Only the subprocess serves this test. Trust the fixture certificate
        # and verify its address before sending a credential.
        self.context = ssl.create_default_context(cafile=str(self.cert))
        cmd = [sys.executable, '-B', '-u', '-m', 'agenthq.team_portal_server',
               '--enable-local-team', '--db', str(self.db), '--cert', str(self.cert),
               '--key', str(self.key), '--port', '0', '--dashboard']
        import select
        with tempfile.TemporaryFile(mode='w+t') as diagnostics:
            process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=diagnostics, text=True)
            try:
                self.assertTrue(select.select([process.stdout], [], [], 30)[0],
                                'TLS entrypoint did not publish its loopback origin within 30s')
                line = process.stdout.readline().strip()
                self.assertRegex(line, r'^Local team API listening on https://127\.0\.0\.1:[0-9]+ \(loopback only\)$')
                self.port = int(line.rsplit(':', 1)[1].split()[0])
                self.origin = 'https://127.0.0.1:%d' % self.port
                self.assertEqual(self._ui_asset('/api/team/ui')[0], 200)
                member = self.signin('alpha', self.orgs['alpha']['credential'])
                self.assertEqual(self.projects(member)['org_id'], 'alpha')
                self.request('GET', '/api/private/projects', session=member, expected=404)
            finally:
                process.terminate()
                stdout, _ = process.communicate(timeout=5)
                diagnostics.seek(0)
                self.assertNotIn(self.orgs['alpha']['credential'], stdout + diagnostics.read())

    def test_loopback_tls_bind_does_not_require_dns(self):
        with patch('socket.getfqdn', side_effect=AssertionError('unexpected DNS lookup')):
            self.start()
        self.assertEqual(self.server.server_name, '127.0.0.1')
        self.assertEqual(self.server.server_port, self.port)

    def _ui_asset(self, route):
        with closing(http.client.HTTPSConnection('127.0.0.1',self.port,context=self.context,timeout=5)) as client:
            client.request('GET',route)
            result=client.getresponse();return result.status,result.read().decode(),dict(result.getheaders())

    def test_static_ui_disabled_by_default(self):
        self.start()
        for path in ('/api/team/ui','/api/team/ui.css','/api/team/ui.js'):
            self.assertEqual(self._ui_asset(path)[0],404)

    def test_explicit_static_ui_contains_no_workspace_data_and_uses_existing_transport(self):
        self.start(dashboard=True)
        for suffix,expected in (('','text/html'),('.css','text/css'),('.js','application/javascript')):
            code,body,headers=self._ui_asset('/api/team/ui'+suffix)
            self.assertEqual(code,200)
            self.assertTrue(headers['Content-Type'].startswith(expected))
            self.assertIn("script-src 'self'",headers['Content-Security-Policy'])
            self.assertEqual(headers['Cache-Control'],'no-store')
            for owner in self.orgs.values():
                self.assertNotIn(owner['credential'],body)
                self.assertNotIn(owner['scope'],body)
            self.assertNotIn('Owner-only workspace',body)
        self.assertEqual(self._ui_asset('/')[0],404)
        self.assertEqual(self._ui_asset('/api/private/ui')[0],404)
        self.request('GET','/api/team/projects',expected=401)

    def _browser_case(self, engine, width):
        import base64, hashlib, select
        for org,n in (('alpha',2),('beta',3)):
            owner=self.orgs[org]
            mid=mission.create_mission(self.c,owner['pid'],'Private synthetic mission title',expected_scope_token=owner['scope'])['id']
            for i in range(n):mission.add_task(self.c,mid,'Private synthetic task '+str(i))
        alpha=self.orgs['alpha'];beta=self.orgs['beta']
        team_access.change_project_role(self.c,alpha['credential'],'alpha',alpha['pid'],alpha['scope'],alpha['member'],'admin')
        invitation=self.invite('beta','reviewer')
        self.start(dashboard=True)
        public=subprocess.check_output(['openssl','x509','-in',str(self.cert),'-pubkey','-noout'],timeout=10)
        der=subprocess.check_output(['openssl','pkey','-pubin','-outform','DER'],input=public,timeout=10)
        pin=base64.b64encode(hashlib.sha256(der).digest()).decode('ascii')
        fixture={'origin':self.origin,'pin':pin,'alpha_credential':alpha['credential'],'beta_invitation':invitation['invitation'],
                 'engine':engine,'width':width,'output':os.environ.get('AGENTHQ_TEAM_UI_SCREENS')}
        script=Path(__file__).with_name('team_dashboard_browser.cjs')
        proc=subprocess.Popen(['node',str(script)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        def expect(marker):
            self.assertTrue(select.select([proc.stdout],[],[],45)[0],'Browser workflow did not reach '+marker)
            got=proc.stdout.readline().strip()
            if got!=marker and proc.poll() is not None:
                _,err=proc.communicate(timeout=3)
                self.fail('Browser workflow did not reach '+marker+': '+err)
            self.assertEqual(got,marker,'Browser workflow did not reach '+marker)
        try:
            proc.stdin.write(json.dumps(fixture)+'\n');proc.stdin.flush()
            expect('ROLE_READY')
            team_access.change_project_role(self.c,alpha['credential'],'alpha',alpha['pid'],alpha['scope'],alpha['member'],None)
            proc.stdin.write('ROLE_REVOKED\n');proc.stdin.flush()
            expect('MEMBER_READY')
            old=team_admin.inspect(self.c,beta['credential'],'beta',invitation['member_id'])['member']
            team_admin.change(self.c,beta['credential'],'beta',invitation['member_id'],'revoke-member',old['revision'],apply=True)
            proc.stdin.write('MEMBER_REVOKED\n');proc.stdin.flush()
            out,err=proc.communicate(timeout=45)
            self.assertEqual(proc.returncode,0,err)
            self.assertIn('TEAM_UI_PASS',out)
            for secret in (alpha['credential'],beta['credential'],invitation['invitation'],alpha['scope'],beta['scope']):
                self.assertNotIn(secret,out+err)
            team_access.authorize(self.c,alpha['credential'],'alpha','org.read')
            self.assertTrue(audit_ledger.verify(self.c,dict(org_id='beta',project_id=None,scope_token=None))['valid'])
            print('TEAM_UI_PASS '+engine+' '+str(width)+' sign-in, actual scoped reports, project grant revoke, logout, invite, member revoke, no browser storage or external traffic')
        finally:
            if proc.poll() is None:proc.kill();proc.communicate(timeout=5)

    @unittest.skipUnless(os.environ.get('AGENTHQ_TEST_PRIVATE_UI'), 'explicit Playwright local team TLS UI test')
    def test_team_dashboard_chromium_desktop(self):self._browser_case('chromium',1440)

    @unittest.skipUnless(os.environ.get('AGENTHQ_TEST_PRIVATE_UI'), 'explicit Playwright local team TLS UI test')
    def test_team_dashboard_chromium_mobile(self):self._browser_case('chromium',390)

    @unittest.skipUnless(os.environ.get('AGENTHQ_TEST_PRIVATE_UI'), 'explicit Playwright local team TLS UI test')
    def test_team_dashboard_webkit_desktop(self):self._browser_case('webkit',1440)

    @unittest.skipUnless(os.environ.get('AGENTHQ_TEST_PRIVATE_UI'), 'explicit Playwright local team TLS UI test')
    def test_team_dashboard_webkit_mobile(self):self._browser_case('webkit',390)

    @unittest.skipUnless(os.name=='posix','requires local POSIX terminal')
    def test_owner_provisioning_real_terminal_module_entrypoint(self):
        import errno
        import pty
        import select
        import signal
        import time
        filename=self.root/'gamma-owner.json'
        prefix=[sys.executable,'-B','-m','agenthq.team_provision','--db',str(self.db),'--org','gamma']
        run=subprocess.run(prefix+['bootstrap','--owner-authorized','--out',str(filename)],
                           capture_output=True,text=True,timeout=10)
        self.assertEqual(run.returncode,0,run.stderr)
        meta=json.loads(run.stdout);credential=json.loads(filename.read_text())['credential']
        self.assertEqual(stat.S_IMODE(filename.stat().st_mode),0o600)
        self.assertNotIn(credential,run.stdout+run.stderr)
        with self.c:
            pid=self.c.execute('INSERT INTO projects(slug,name,path) VALUES(?,?,?)',
                              ('gamma','Gamma project','/fixture/private/gamma')).lastrowid
            scope=self.c.execute('SELECT scope_token FROM projects WHERE id=?',(pid,)).fetchone()[0]
        argv=prefix+['admit','--owner-authorized','--project',str(pid)]
        worker,fd=pty.fork()
        if worker==0:
            try:os.execv(argv[0],argv)
            except BaseException:os._exit(127)
        data=bytearray();deadline=time.monotonic()+8
        def read():
            remaining=deadline-time.monotonic()
            self.assertGreater(remaining,0,'terminal deadline')
            self.assertTrue(select.select([fd],[],[],remaining)[0],'terminal action timed out')
            try:return os.read(fd,8192)
            except OSError as e:
                if e.errno==errno.EIO:return b''
                raise
        try:
            for marker,value in ((b'Organization administrator credential:',credential),
                                 (b'Exact project registration token:',scope)):
                while marker not in data:
                    chunk=read();self.assertTrue(chunk,'closed before prompt');data.extend(chunk)
                os.write(fd,(value+'\n').encode())
            while True:
                chunk=read()
                if not chunk:break
                data.extend(chunk)
            _,status=os.waitpid(worker,0);worker=None
            self.assertEqual((os.WEXITSTATUS(status) if os.WIFEXITED(status) else -os.WTERMSIG(status)),0)
            self.assertNotIn(credential.encode(),data)
            self.assertNotIn(scope.encode(),data)
            result=json.loads(data[data.index(b'{'):].decode())
            self.assertEqual(result,{'changed':True,'project_id':pid})
            self.start()
            session=self.signin('gamma',credential)
            self.assertEqual(self.projects(session)['projects'],[])
            team_access.change_project_role(self.c,credential,'gamma',pid,scope,meta['member_id'],'admin')
            self.assertEqual(self.projects(session)['projects'][0]['name'],'Gamma project')
        finally:
            os.close(fd)
            if worker:
                os.kill(worker,signal.SIGKILL);os.waitpid(worker,0)

    def test_normal_admin_invitation_roster_project_role_and_member_revocation_over_tls(self):
        """Ordinary administrator flow from current granted inventory, two organizations."""
        self.start()
        alpha,beta=self.orgs['alpha'],self.orgs['beta']
        # Trusted terminal owner admission grants the admin its own explicit data view.
        team_access.change_project_role(self.c,alpha['credential'],'alpha',alpha['pid'],alpha['scope'],alpha['member'],'admin')
        a=self.signin('alpha',alpha['credential']);b=self.signin('beta',beta['credential'])
        p=self.projects(a)['projects'][0]
        ref={key:p[key] for key in ('project_id','registration_digest')}
        def members(session,action,expected=200,**fields):
            return self.request('POST','/api/team/members',{'action':action,**fields},
                                session=session,csrf=True,expected=expected)[0]
        self.request('POST','/api/team/members',{'action':'invite','role':'viewer','apply':True},session=a,expected=403)
        self.assertEqual(len(members(a,'list')['items']),1)
        inv=members(a,'invite',role='viewer',project_grants=[dict(ref,role='viewer')],ttl_seconds=1200,apply=True)
        mid=inv['member_id'];secret=inv['invitation']
        self.assertEqual(inv['delivery'],'copy_once');self.assertTrue(secret.startswith('hqi_'))
        self.assertNotIn(alpha['credential'],json.dumps(inv));self.assertNotIn(alpha['scope'],json.dumps(inv))
        owner_roster=members(a,'list',project_ref=ref)
        invited=next(row for row in owner_roster['items'] if row['member_id']==mid)
        self.assertEqual((invited['state'],invited['project_role'],invited['effective_project_role']),('invited','viewer',None))
        self.assertEqual(invited['invitation']['status'],'pending')
        self.assertEqual(invited['invitation']['expires_at'],inv['expires_at'])
        self.assertNotIn(secret,json.dumps(owner_roster));self.assertNotIn('token_digest',json.dumps(owner_roster))
        self.assertNotIn(mid,json.dumps(members(b,'list')))
        child=self.signin('alpha',secret,activate=True)
        self.assertEqual(self.projects(child)['projects'][0]['role'],'viewer')
        # Viewer is legitimately authenticated, but not an organization admin.
        members(child,'list',expected=403)
        self.assertEqual(self.projects(child)['org_id'],'alpha')
        info=members(a,'inspect',member_id=mid)['member']
        self.assertEqual(info['invitation']['status'],'consumed')
        changed=members(a,'set-org-role',member_id=mid,revision=info['revision'],role='reviewer',apply=True)['member']
        self.assertEqual(changed['org_role'],'reviewer')
        members(a,'set-org-role',member_id=mid,revision=info['revision'],role='operator',apply=True,expected=409)
        current=self.request('POST','/api/team/session',session=child,extra={'X-HQ-Team-UI':'1'})[0]
        self.assertEqual(current['org_role'],'reviewer')
        self.assertEqual(self.projects(child)['projects'][0]['role'],'viewer') # separate role dimension
        project_row=members(a,'inspect',member_id=mid,project_ref=ref)['member']
        project_row=members(a,'set-project-role',member_id=mid,project_ref=ref,role='operator',
                            revision=project_row['revision'],apply=True)['member']
        self.assertEqual(project_row['effective_project_role'],'operator')
        self.assertEqual(self.projects(child)['projects'][0]['role'],'operator')
        removed=members(a,'remove-project-role',member_id=mid,project_ref=ref,revision=project_row['revision'],apply=True)['member']
        self.assertIsNone(removed['project_role']);self.assertEqual(self.projects(child)['projects'],[])
        restored=members(a,'set-project-role',member_id=mid,project_ref=ref,role='reviewer',
                         revision=removed['revision'],apply=True)['member']
        self.assertEqual(restored['effective_project_role'],'reviewer')
        self.assertEqual(self.projects(child)['projects'][0]['role'],'reviewer')
        old=members(a,'inspect',member_id=mid)['member']
        revoked=members(a,'revoke-member',member_id=mid,revision=old['revision'],apply=True)['member']
        self.assertEqual(revoked['state'],'revoked');self.projects(child,expected=401)
        # A separately issued, still-pending invitation is revoked by the same domain flow.
        pending=members(a,'invite',role='viewer',apply=True)
        before=members(a,'inspect',member_id=pending['member_id'])['member']
        revoked=members(a,'revoke-member',member_id=pending['member_id'],revision=before['revision'],apply=True)['member']
        self.assertEqual(revoked['invitation']['status'],'revoked')
        self.assertNotIn(pending['invitation'],json.dumps(members(a,'list')))
        self.assertNotIn(alpha['scope'],json.dumps(members(a,'list',project_ref=ref)))
        self.assertNotIn('Owner-only workspace',json.dumps(members(a,'list')))
        self.assertEqual(self.projects(b)['org_id'],'beta')
        self.request('POST','/api/team/logout',session=a,csrf=True)
        members(a,'invite',role='viewer',apply=True,expected=401)
        for scope in (dict(org_id='alpha',project_id=None,scope_token=None),
                      dict(org_id='alpha',project_id=alpha['pid'],scope_token=alpha['scope']),
                      dict(org_id='beta',project_id=None,scope_token=None)):
            self.assertTrue(audit_ledger.verify(self.c,scope)['valid'])

    def test_normal_admin_brand_preview_apply_view_revision_and_large_png_over_tls(self):
        import random
        import zlib
        from test_team_branding import raster, theme, brand
        from agenthq import team_branding
        self.start()
        a=self.signin('alpha',self.orgs['alpha']['credential']);b=self.signin('beta',self.orgs['beta']['credential'])
        invite=self.request('POST','/api/team/members',{'action':'invite','role':'viewer','apply':True},session=a,csrf=True)[0]
        viewer=self.signin('alpha',invite['invitation'],activate=True)
        def request(session,action,expected=200,**fields):
            return self.request('POST','/api/team/brand',{'action':action,**fields},
                                session=session,csrf=True,expected=expected)[0]
        self.assertEqual(request(viewer,'view')['revision'],0)
        # Valid canonical high-entropy fixture banner exercises a real >1 MB
        # body while remaining below the domain's decoded PNG/size limits.
        rng=random.Random(31);w,h=960,320
        raw=b''.join(b'\x00'+bytes(rng.randrange(256) for _ in range(w*4)) for _ in range(h))
        cfg=brand(' Alpha Team ',logo=raster(8,8),banner=raster(w,h,payload=zlib.compress(raw)))
        self.assertGreater(len(cfg['banner']),1_000_000)
        look=theme()
        value={'expected_revision':0,'theme':look,'brand':cfg}
        preview=request(a,'preview',**value)
        self.assertEqual(preview['proposal']['brand']['title'],'Alpha Team')
        self.assertFalse(preview['changed']);self.assertEqual(request(viewer,'view')['revision'],0)
        self.assertEqual(preview['reviewed_digest'],team_branding.review_digest('alpha',0,look,cfg))
        # Non-admin can view actual shared defaults but cannot review/edit them.
        request(viewer,'preview',expected=403,expected_revision=0,theme=None,brand=None)
        applied=request(a,'apply',**value,reviewed_digest=preview['reviewed_digest'],apply=True)
        self.assertEqual(applied['revision'],1);self.assertFalse(applied['policy_changed'])
        self.assertTrue(applied['local_shared_defaults_available'])
        seen=request(viewer,'view');self.assertEqual(seen['brand'],applied['brand']);self.assertEqual(seen['theme'],look)
        self.assertIsNone(request(b,'view')['brand']);self.assertEqual(request(b,'view')['revision'],0)
        # Ordinary stale editor must inspect and review again, never overwrite.
        request(a,'apply',**value,reviewed_digest=preview['reviewed_digest'],apply=True,expected=409)
        reset={'expected_revision':1,'theme':None,'brand':None}
        reviewed=request(a,'preview',**reset)
        reset_row=request(a,'apply',**reset,reviewed_digest=reviewed['reviewed_digest'],apply=True)
        self.assertEqual(reset_row['revision'],2);self.assertIsNone(request(viewer,'view')['brand'])
        self.assertTrue(audit_ledger.verify(self.c,dict(org_id='alpha',project_id=None,scope_token=None))['valid'])
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM team_branding_revisions WHERE org_id='alpha'").fetchone()[0],2)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM team_branding_revisions WHERE org_id='beta'").fetchone()[0],0)
