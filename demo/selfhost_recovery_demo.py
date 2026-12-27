#!/usr/bin/env python3
"""One real local service recovery drill, synthetic data only. No provider/remote execution."""
import argparse
import base64
from contextlib import contextmanager, closing
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import socket
import sqlite3
import ssl
import subprocess
import sys
import tempfile
import time

SOURCE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOURCE))
from agenthq import core, mission, selfhost_backup, team_access  # noqa: E402

TASK = 'Verify restored service'
NOTE = 'Synthetic journal: ready for recovery'
PROJECT = 'Recovery fixture'


def require(value, message):
    if not value:
        raise RuntimeError(message)


def digest(file):
    return hashlib.sha256(file.read_bytes()).hexdigest()


def command(args, env, *, cwd=SOURCE, input=None, timeout=40):
    p = subprocess.run([str(x) for x in args], cwd=cwd, env=env, input=input,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
    label=Path(str(args[0])).name
    if p.returncode!=0 and label=='node':
        match=re.fullmatch(rb'Local browser recovery view failed: [a-z-]+\n?',p.stderr)
        if match:raise RuntimeError('Local browser failure: '+match.group().decode().strip())
    require(p.returncode == 0, 'Local command failed: '+label)
    return p.stdout


class Drill:
    def __init__(self, work, output, args, source_sha):
        self.work, self.output, self.args = work, output, args
        self.home, self.tmp = work/'home', work/'tmp'
        self.home.mkdir(mode=0o700); self.tmp.mkdir(mode=0o700)
        self.env = {'HOME':str(self.home),'TMPDIR':str(self.tmp),'PATH':os.environ.get('PATH',os.defpath),
                    'LANG':'C','PYTHONDONTWRITEBYTECODE':'1','GIT_CONFIG_NOSYSTEM':'1','GIT_CONFIG_GLOBAL':os.devnull,
                    'GIT_TERMINAL_PROMPT':'0','AGENTHQ_DB':str(self.home/'default-must-not-exist.sqlite'),
                    'CODEX_HOME':str(self.home/'codex')}
        self.python=sys.executable; self.cli=[self.python,'-B','-u',SOURCE/'bin/agent-hq']
        self.report={'schema':'agenthq.selfhost-recovery-demo/1','source_sha':source_sha,'scope':'disposable_local_fixture',
                     'authority':'local_only','steps':{},'services':[], 'external_backup_verified':False,
                     'physical_mobile_verified':False,'docker_runtime_verified':False,'remote_deployment_verified':False,
                     'model_calls':0,'agent_execution_verified':False}
        self.cert, self.key=work/'fixture-cert.pem',work/'fixture-key.pem'
        self.counter=0

    def run(self, args, **kw):return command(args,self.env,**kw)
    def read_cli(self,*args):return json.loads(self.run(self.cli+list(args)))

    @contextmanager
    def service(self, name, args, pattern, *, db=None):
        self.counter+=1
        env=dict(self.env)
        if db is not None:env['AGENTHQ_DB']=str(db)
        log=self.work/('service-%d.log'%self.counter)
        with log.open('wb') as fh:
            proc=subprocess.Popen([str(x) for x in args],cwd=SOURCE,env=env,stdin=subprocess.DEVNULL,stdout=fh,stderr=fh)
            observed=None; began=time.monotonic()
            try:
                while time.monotonic()-began<12:
                    require(proc.poll() is None,'Owned local service exited before readiness: '+name)
                    match=re.search(pattern,log.read_text(errors='replace'))
                    if match:
                        observed=int(match.group(1));break
                    time.sleep(.05)
                require(observed and 0<observed<65536,'Owned local service readiness timed out: '+name)
                record={'name':name,'binding':'127.0.0.1','port':observed,'launch_seconds':round(time.monotonic()-began,3),'stopped':False}
                self.report['services'].append(record)
                yield observed
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    try:proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:proc.kill();proc.wait(timeout=5)
                if observed:
                    record['stopped']=proc.poll() is not None;record['exit_code']=proc.returncode

    def solo(self,db):
        # CLI's existing serve() reports the requested port rather than the
        # resolved ephemeral port. Select one locally; require our owned process
        # actually printed the startup line, never adopt an unrelated service.
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        return self.service('solo',self.cli+['ui','--port',str(port),'--no-open'],r'Agent HQ dashboard: http://localhost:(\d+) ',db=db)

    def local_tls(self, auth, mobile=False):
        module='agenthq.mobile_http' if mobile else 'agenthq.private_server'
        options=['--allow-mobile'] if mobile else ['--dashboard']
        title='Local owner pairing: ' if mobile else 'Private owner metadata API listening on '
        return self.service('mobile' if mobile else 'private',[self.python,'-B','-u','-m',module,'--auth-db',auth,
                            '--cert',self.cert,'--key',self.key,'--port','0']+options,re.escape(title)+r'https://127\.0\.0\.1:(\d+)')

    def request(self,port,path,*,value=None,method='GET',tls=False,headers=None,expect=200,raw=False):
        if tls:
            ctx=ssl.create_default_context(cafile=str(self.cert))
            c=http.client.HTTPSConnection('127.0.0.1',port,context=ctx,timeout=8)
        else:c=http.client.HTTPConnection('127.0.0.1',port,timeout=8)
        hdr=dict(headers or {})
        if method=='POST':hdr['Origin']=('https' if tls else 'http')+'://127.0.0.1:'+str(port)
        data=None
        if value is not None:hdr['Content-Type']='application/json';data=json.dumps(value,separators=(',',':'))
        with closing(c):
            c.request(method,path,body=data,headers=hdr);r=c.getresponse();body=r.read();meta=dict(r.getheaders())
            require(r.status==expect,'Expected local route status %d, got %d: %s'%(expect,r.status,path))
        return (body if raw else json.loads(body),meta)

    def post(self,port,path,value=None,*,tls=False,headers=None,expect=200):
        return self.request(port,path,value=value,method='POST',tls=tls,headers=headers,expect=expect)

    def action(self,port,value):return self.post(port,'/api/action',value,headers={'X-AgentHQ':'1'})[0]

    def download_state(self,port,pid,task,entry):
        state=self.request(port,'/api/state')[0]
        require(any(x['id']==pid and x['name']==PROJECT for x in state['projects']),'Registered fixture not present')
        require(any(x['id']==task and x['title']==TASK and x['project_id']==pid for x in state['tasks']),'Task state did not persist')
        require(any(x['id']==entry and x['text']==NOTE and x['project_id']==pid for x in state['entries']),'Journal state did not persist')
        return {'project_id':pid,'task_id':task,'journal_id':entry,'verified_through':'actual_get_api_state'}

    def cert_setup(self):
        cfg=self.work/'fixture-tls.cnf'
        cfg.write_text('''[req]\nprompt=no\ndistinguished_name=dn\nx509_extensions=v3\n[dn]\nCN=Agent HQ synthetic recovery\n[v3]\nsubjectAltName=IP:127.0.0.1\nbasicConstraints=critical,CA:TRUE\nkeyUsage=critical,digitalSignature,keyEncipherment,keyCertSign\nextendedKeyUsage=serverAuth\n''')
        self.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-days','1','-config',cfg,'-keyout',self.key,'-out',self.cert])
        self.key.chmod(0o600)
        pub=self.run(['openssl','x509','-in',self.cert,'-pubkey','-noout']);der=self.run(['openssl','pkey','-pubin','-outform','DER'],input=pub)
        self.pin=base64.b64encode(hashlib.sha256(der).digest()).decode('ascii')

    def provision(self,db,auth,credential,pid):
        self.run([self.python,'-B','-m','agenthq.private_access','provision','--auth-db',auth,'--workspace-db',db,
                  '--project-id',str(pid),'--credential-out',credential])
        require((auth.stat().st_mode&0o777)==0o600 and (credential.stat().st_mode&0o777)==0o600,'Private provisioning modes invalid')
        return json.loads(credential.read_text())['credential']

    def issue(self,auth,credential):
        self.run([self.python,'-B','-m','agenthq.private_access','issue','--auth-db',auth,'--credential-out',credential])
        return json.loads(credential.read_text())['credential']

    def login(self,port,prefix,credential,mobile=False):
        headers={'X-HQ-Mobile':'1'} if mobile else {}
        data,meta=self.post(port,prefix+'login',{'credential':credential},tls=True,headers=headers)
        require('Secure; HttpOnly; SameSite=Strict' in meta['Set-Cookie'],'TLS session cookie not scoped')
        return dict(headers,Cookie=meta['Set-Cookie'].split(';')[0],**{'X-HQ-CSRF':data['csrf']})

    def check_private(self,port,headers,pid):
        data,_=self.request(port,'/api/private/projects',tls=True,headers=headers)
        require([x['project_id'] for x in data['projects']]==[pid],'Private grant inventory mismatch')
        return {'project_id':pid,'project_count':len(data['projects']),'private_tls_verified':True}

    def browser(self,mode,port,**fields):
        if not self.args.playwright_module:return None
        env=dict(self.env,PLAYWRIGHT_MODULE=self.args.playwright_module)
        if self.args.browser_cache:env['PLAYWRIGHT_BROWSERS_PATH']=self.args.browser_cache
        payload=dict(fields,mode=mode,origin=('http' if mode=='solo' else 'https')+'://127.0.0.1:'+str(port),
                     pin=self.pin,output=str(self.output/'screens'))
        raw=command(['node',SOURCE/'demo/selfhost_recovery_browser.cjs'],env,input=json.dumps(payload).encode(),timeout=60)
        return json.loads(raw)

    def execute(self):
        self.cert_setup();steps=self.report['steps']
        fixture=self.work/'fixture';fixture.mkdir(mode=0o700)
        self.run(['git','init','-q',fixture]);(fixture/'README.md').write_text('# Disposable recovery fixture\n')
        self.run(['git','-C',fixture,'add','README.md']);self.run(['git','-C',fixture,'-c','user.name=Agent HQ fixture','-c','user.email=fixture@example.invalid','commit','-qm','Initial fixture'])
        fixture_sha=self.run(['git','-C',fixture,'rev-parse','HEAD']).decode().strip()
        db=self.work/'source.sqlite';db.touch(mode=0o600)
        with closing(core.connect(str(db))) as conn:
            project=core.register(conn,str(fixture),name=PROJECT);pid=project['id'];scope=project['scope_token']
        readiness=self.read_cli('selfhost','readiness','--db',db,'--mode','solo');require(readiness['local_ready'],'Source readiness failed')
        steps['source_readiness']={'local_ready':readiness['local_ready'],'runtime_claim_from_preflight':readiness['mode_runtime_ready']}
        with self.solo(db) as port:
            self.request(port,'/',raw=True)
            state=self.request(port,'/api/state')[0];require([p['id'] for p in state['projects']]==[pid],'Unexpected workspace contents')
            task=self.action(port,dict(action='task_add',project_id=pid,project_token=scope,title=TASK))['id']
            entry=self.action(port,dict(action='log',project_id=pid,task_id=task,text=NOTE))['id']
            mid=self.action(port,dict(action='mission_create',project_id=pid,project_token=scope,title='Recovery mission'))['id']
            tid=self.action(port,dict(action='mission_task_add',project_id=pid,project_token=scope,mission_id=mid,title='Interrupted checkpoint',body='Fixture lease only',git_whitespace_check=False))['id']
            steps['initial_dashboard']=self.download_state(port,pid,task,entry)
        with self.solo(db) as port:
            steps['restart_dashboard']=self.download_state(port,pid,task,entry)
            browser=self.browser('solo',port,project=PROJECT,label='restart-dashboard')
            if browser:steps['restart_dashboard']['browser']=browser
        with closing(core.connect(str(db))) as conn:
            lease=mission.claim_next(conn,mid,'fixture-lease-not-process',lease_seconds=600)
            require(lease and lease['task_id']==tid,'Synthetic lease could not be claimed')
            mission.checkpoint(conn,tid,lease['lease_token'],fixture_sha,str(fixture))
            admin=team_access.bootstrap(conn,'recovery-demo',owner_authorized=True)
            team_access.register_project(conn,admin['credential'],'recovery-demo',pid,scope,owner_authorized=True)
            team_access.change_project_role(conn,admin['credential'],'recovery-demo',pid,scope,admin['member_id'],'admin')
        auth=self.work/'source-auth.sqlite';credential=self.provision(db,auth,self.work/'source-credential.json',pid)
        with self.local_tls(auth) as port:
            self.request(port,'/api/private/ui',tls=True,raw=True)
            headers=self.login(port,'/api/private/',credential);steps['initial_private']=self.check_private(port,headers,pid)
        with self.local_tls(auth) as port:
            steps['restarted_private']=self.check_private(port,headers,pid)
            self.post(port,'/api/private/logout',tls=True,headers=headers)
        mobile_credential=self.issue(auth,self.work/'mobile-credential.json')
        with self.local_tls(auth,mobile=True) as port:
            prefix='/api/mobile/v1/'
            self.request(port,prefix+'owner/ui',tls=True,raw=True);self.request(port,prefix+'device/ui',tls=True,raw=True)
            mobile_owner=self.login(port,prefix+'owner/',mobile_credential,mobile=True)
            pair=self.post(port,prefix+'owner/pairing',{'project_id':pid,'confirm':True},tls=True,headers=mobile_owner)[0]
            # Pairing payload is used once locally and never written in receipts.
            result,meta=self.post(port,prefix+'device/redeem',pair['qr_payload'],tls=True,headers={'X-HQ-Mobile':'1'})
            mobile_device={'Cookie':meta['Set-Cookie'].split(';')[0]}
            data,_=self.request(port,prefix+'device/status',tls=True,headers=mobile_device)
            require(result['project_id']==pid and data['project_id']==pid,'Mobile pairing scope mismatch')
            mode=self.request(port,prefix+'device/action-mode',tls=True)[0];require(mode=={'enabled':False},'Mobile mutation mode must be off')
            steps['mobile_pairing']={'project_id':pid,'read_status':True,'owner_and_device_cookies_separate':mobile_owner['Cookie'].split('=')[0]!=mobile_device['Cookie'].split('=')[0], 'action_mode_enabled':False,'transport':'verified_tls_loopback_http'}
            # A second independent browser pair can be revoked normally, leaving
            # an active synthetic API-paired device to demonstrate restore fencing.
            browser_credential=self.issue(auth,self.work/'mobile-browser-credential.json') if self.args.playwright_module else None
            browser=self.browser('mobile',port,credential=browser_credential,pid=pid,label='mobile-status')
            if browser:steps['mobile_pairing']['browser']=browser
        bundle=self.work/'backup';restored_dir=self.work/'restored'
        t=time.monotonic();backup=self.read_cli('selfhost','backup','--db',db,'--out',bundle);backup_seconds=time.monotonic()-t
        verified=self.read_cli('selfhost','verify','--bundle',bundle)
        require(backup==verified and backup['database']['sha256']==digest(bundle/selfhost_backup.DATABASE),'Archive integrity mismatch')
        archive_sha=backup['database']['sha256'];source_digest=digest(db)
        t=time.monotonic();restored=self.read_cli('selfhost','restore','--bundle',bundle,'--out',restored_dir,'--allow-restore');restore_seconds=time.monotonic()-t
        dest=restored_dir/selfhost_backup.DATABASE
        require(restored['restore_state']=='operator-review-required' and digest(dest)==restored['sha256'],'Restore state/hash mismatch')
        require(digest(db)==source_digest and digest(bundle/selfhost_backup.DATABASE)==archive_sha,'Source or archive changed during restore')
        def snapshots(path):
            with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as c:
                c.row_factory=sqlite3.Row
                attempt=c.execute('SELECT status,lease_digest,lease_expires_at,checkpoint_sha FROM mission_attempts WHERE id=?',(lease['attempt_id'],)).fetchone()
                return {'task':c.execute('SELECT status FROM mission_tasks WHERE id=?',(tid,)).fetchone()[0],
                        'attempt':attempt['status'],'lease_active':attempt['lease_digest'] is not None and attempt['lease_expires_at'] is not None,
                        'checkpoint_sha':attempt['checkpoint_sha'],
                        'mobile_active':c.execute('SELECT count(*) FROM mobile_devices WHERE revoked_at IS NULL').fetchone()[0],
                        'team_active':c.execute('SELECT count(*) FROM team_access_credentials WHERE revoked_at IS NULL').fetchone()[0],
                        'team_roles':c.execute('SELECT count(*) FROM team_access_grants WHERE active=1').fetchone()[0],
                        'journal_preserved':c.execute('SELECT text FROM entries WHERE id=?',(entry,)).fetchone()[0]==NOTE}
        src=snapshots(db);dst=snapshots(dest)
        require(src['task']=='running' and src['lease_active'] and src['mobile_active']>=1 and src['team_active']>=1 and src['team_roles']>=1,'Source authority setup incomplete')
        require(dst['task']=='interrupted' and dst['attempt']=='interrupted' and not dst['lease_active'] and dst['checkpoint_sha']==fixture_sha and dst['mobile_active']==0 and dst['team_active']==0 and dst['journal_preserved'],'Restore authority quarantine failed')
        steps['archive']={'manifest_sha256':digest(bundle/selfhost_backup.MANIFEST),'database_sha256':archive_sha,'bytes':backup['database']['bytes'],
                          'integrity_verified':True,'backup_seconds':round(backup_seconds,3),'restore_seconds':round(restore_seconds,3),'source_and_archive_unchanged':True}
        steps['restore']={'metadata':{k:v for k,v in restored.items() if k!='database'},'source_authority':src,'restored_authority':dst,'new_directory':True}
        # The semantic restore's new identity is still an explicit operator review
        # barrier; a local metadata read is not activation or runtime approval.
        ready=self.read_cli('selfhost','readiness','--db',dest,'--mode','private','--bundle',bundle)
        require(ready['checks']['restore_state']=='review-required' and ready['mode_runtime_ready'] is False,'Restored readiness must remain gated')
        steps['restored_readiness']={'restore_state':ready['checks']['restore_state'],'mode_runtime_ready':False,'backup':ready['checks']['backup']}
        # Fresh owner policy, new credential, no copy of prior auth DB.
        new_auth=self.work/'restored-auth.sqlite';fresh=self.provision(dest,new_auth,self.work/'restored-credential.json',pid)
        with self.local_tls(new_auth) as port:
            headers=self.login(port,'/api/private/',fresh);steps['restored_private']=self.check_private(port,headers,pid)
            self.post(port,'/api/private/logout',tls=True,headers=headers)
            if self.args.playwright_module:
                browser_token=self.issue(new_auth,self.work/'restored-browser-credential.json')
                steps['restored_private']['browser']=self.browser('private',port,credential=browser_token,pid=pid,label='restored-private')
        with self.solo(dest) as port:
            steps['restored_dashboard']=self.download_state(port,pid,task,entry)
            browser=self.browser('solo',port,project=PROJECT,label='restored-dashboard')
            if browser:steps['restored_dashboard']['browser']=browser
        require(not Path(self.env['AGENTHQ_DB']).exists(),'Implicit default DB was created')
        self.report['fixture_sha']=fixture_sha;self.report['default_workspace_created']=False
        self.report['all_owned_services_stopped']=all(s['stopped'] for s in self.report['services'])
        require(self.report['all_owned_services_stopped'],'Owned service cleanup incomplete')
        self.report['external_tools_available']={x:shutil.which(x,path=self.env['PATH']) is not None for x in ('restic','litestream')}
        self.report['screenshots']={x.name:digest(x) for x in sorted((self.output/'screens').glob('*.png'))}
        self.report['status']='pass'
        return self.report


def main(argv=None):
    p=argparse.ArgumentParser(description='Disposable, local self-host recovery proof only')
    p.add_argument('--out',required=True,type=Path);p.add_argument('--allow-local-fixture',required=True,action='store_true')
    p.add_argument('--playwright-module');p.add_argument('--browser-cache');a=p.parse_args(argv)
    root=a.out.expanduser();require(root.is_absolute() and not root.exists() and not root.is_symlink(),'New absolute output directory required')
    root=root.parent.resolve(strict=True)/root.name
    require(SOURCE!=root and SOURCE not in root.parents,'Output must be outside source checkout')
    for value in (a.playwright_module,a.browser_cache):
        if value is not None:require(Path(value).is_absolute() and Path(value).is_dir(),'Existing absolute local browser tool directory required')
    os.umask(0o077)
    env={'PATH':os.environ.get('PATH',os.defpath),'LANG':'C','GIT_CONFIG_NOSYSTEM':'1','GIT_CONFIG_GLOBAL':os.devnull,'GIT_TERMINAL_PROMPT':'0'}
    sha=command(['git','-C',SOURCE,'rev-parse','HEAD'],env).decode().strip()
    require(not command(['git','-C',SOURCE,'status','--porcelain'],env).strip(),'Clean reviewed source checkout required')
    root.mkdir(mode=0o700);(root/'screens').mkdir(mode=0o700)
    with tempfile.TemporaryDirectory(prefix='.fixture-',dir=root) as work:
        drill=Drill(Path(work),root,a,sha)
        os.environ.clear();os.environ.update(drill.env)
        report=drill.execute()
    (root/'receipt.json').write_text(json.dumps(report,indent=2,sort_keys=True)+'\n')
    print(json.dumps(report,indent=2,sort_keys=True))

if __name__=='__main__':main()
