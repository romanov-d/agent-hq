"""Real private CLI and native RBAC/SQLite integration; synthetic tenants only."""
from contextlib import closing,redirect_stdout,redirect_stderr
from concurrent.futures import ThreadPoolExecutor
import io
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from agenthq import audit_ledger, core, selfhost_backup, team_access as t, team_admin as cli


class Admin(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(prefix='hq-team-admin-synthetic-')
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve();self.root.chmod(0o700)
        self.db=self.root/'workspace.sqlite';self.db.touch(mode=0o600)
        self.c=core.connect(str(self.db));self.addCleanup(self.c.close)
        self.users={};self.projects={}
        for org in ('alpha','beta'):
            key=t.bootstrap(self.c,org,owner_authorized=True)
            pid=self.c.execute('INSERT INTO projects(slug,name,path) VALUES(?,?,?)',(org,'hidden project '+org,'/sensitive/path/'+org)).lastrowid
            self.c.commit()
            scope=self.c.execute('SELECT scope_token FROM projects WHERE id=?',(pid,)).fetchone()[0]
            t.register_project(self.c,key['credential'],org,pid,scope,owner_authorized=True)
            self.users[org]=key;self.projects[org]=(pid,scope)
        self.admin=self.users['alpha'];self.foreign=self.users['beta'];self.pid,self.scope=self.projects['alpha']
        self.viewer=self.member('alpha','viewer','viewer')
        self.operator=self.member('alpha','viewer','operator')
        self.project_admin=self.member('alpha','viewer','admin')

    def member(self,org,role,project_role):
        pid,scope=self.projects[org]
        result=t.invite(self.c,self.users[org]['credential'],org,role,
                        project_grants=[dict(project_id=pid,scope_token=scope,role=project_role)])
        return t.activate(self.c,org,result['invitation'])

    def invoke(self,user,*cmd,org='alpha',project=False,token=None,expected=0,db=None):
        prefix=['--db',str(db or self.db),'--org',org]
        prompts=[user['credential'] if isinstance(user,dict) else user]
        if project:
            prefix+=['--project',str(self.pid if project is True else project)]
            prompts.append(token or self.scope)
        out,err=io.StringIO(),io.StringIO()
        with redirect_stdout(out),redirect_stderr(err),patch.object(cli,'_secret',side_effect=prompts):
            status=cli.main(prefix+list(map(str,cmd)))
        self.assertEqual(status,expected,err.getvalue())
        for secret in prompts:self.assertNotIn(secret,out.getvalue()+err.getvalue())
        if expected:
            self.assertFalse(out.getvalue());return None
        return json.loads(out.getvalue())

    def inspect(self,member,project=False):
        return self.invoke(self.admin,'inspect',member['member_id'],project=project)['member']

    def role(self,user,perm,project=False,allowed=True):
        target=dict(project_id=self.pid,scope_token=self.scope) if project else {}
        if allowed:return t.authorize(self.c,user['credential'],'alpha',perm,**target)
        with self.assertRaises(t.AccessDenied):t.authorize(self.c,user['credential'],'alpha',perm,**target)

    def test_scoped_roster_pagination_and_no_admin_implicit_project_access(self):
        page=self.invoke(self.admin,'members','--limit',2,project=True)
        members=page['items']+self.invoke(self.admin,'members','--after',page['next_after'],project=True)['items']
        self.assertEqual({x['member_id'] for x in members},{x['member_id'] for x in (self.admin,self.viewer,self.operator,self.project_admin)})
        self.assertEqual(page['actor_id'],self.admin['member_id'])
        self.assertEqual(next(x for x in members if x['member_id']==self.admin['member_id'])['project_role'],None)
        self.role(self.admin,'project.read',True,False)
        self.assertNotIn('hidden project',json.dumps(page));self.assertNotIn('/sensitive/path',json.dumps(page))
        self.assertNotIn(self.foreign['member_id'],json.dumps(page))
        self.invoke(self.admin,'inspect',self.foreign['member_id'],expected=1)
        self.invoke(self.foreign,'members',expected=1)
        self.invoke(self.admin,'members',org='beta',expected=1)
        self.invoke(self.admin,'members',project=self.projects['beta'][0],token=self.projects['beta'][1],expected=1)
        self.invoke(self.admin,'members',project=True,token='0'*32,expected=1)
        for user in (self.viewer,self.operator,self.project_admin):
            self.invoke(user,'members',project=True,expected=1)

    def test_project_gate_changes_permissions_and_rejects_stale_same_second_aba(self):
        member=self.viewer['member_id'];old=self.inspect(self.viewer,True)
        target=('set-project-role',member)
        setrole=lambda role,revision,expected=0:self.invoke(self.admin,*target,role,'--revision',revision,'--apply',project=True,expected=expected)
        self.role(self.viewer,'job.enqueue',True,False)
        changed=setrole('operator',old['revision'])['member']
        self.assertEqual(changed['project_role'],'operator');self.role(self.viewer,'job.enqueue',True)
        setrole('viewer',changed['revision'])
        setrole('admin',old['revision'],expected=1)
        self.role(self.viewer,'job.enqueue',True,False)
        fresh=self.inspect(self.viewer,True)
        removed=self.invoke(self.admin,'remove-project-role',member,'--revision',fresh['revision'],'--apply',project=True)
        self.assertIsNone(removed['member']['project_role']);self.role(self.viewer,'project.read',True,False)
        self.assertTrue(audit_ledger.verify(self.c,dict(org_id='alpha',project_id=self.pid,scope_token=self.scope))['valid'])

    def test_last_admin_revocation_and_org_role_independent_of_project_role(self):
        old=self.inspect(self.admin)
        self.invoke(self.admin,'set-org-role',self.admin['member_id'],'viewer','--revision',old['revision'],'--apply',expected=1)
        self.invoke(self.admin,'revoke-member',self.admin['member_id'],'--revision',old['revision'],'--apply',expected=1)
        target=self.viewer['member_id'];before=self.inspect(self.viewer)
        self.invoke(self.project_admin,'set-org-role',target,'admin','--revision',before['revision'],'--apply',expected=1)
        self.invoke(self.admin,'set-org-role',target,'operator','--revision',before['revision'],'--apply')
        self.assertEqual(self.inspect(self.viewer,True)['project_role'],'viewer')
        before=self.inspect(self.operator)
        self.invoke(self.admin,'revoke-member',self.operator['member_id'],'--revision',before['revision'],'--apply')
        self.role(self.operator,'project.read',True,False)
        self.invoke(self.operator,'members',expected=1)
        self.assertEqual(self.inspect(self.operator,True)['state'],'revoked')
        self.assertIsNone(self.inspect(self.operator,True)['effective_project_role'])

    def test_invitation_file_single_use_and_native_activation_no_secret_stdout(self):
        inv=self.root/'invite.json'
        args=('invite','--role','viewer','--project-role','reviewer','--out',inv,'--apply')
        meta=self.invoke(self.admin,*args,project=True)
        self.assertTrue(meta['secret_file_written']);self.assertNotIn('hqi_',json.dumps(meta))
        raw=json.loads(inv.read_text())['credential'];self.assertTrue(raw.startswith('hqi_'))
        self.assertEqual(stat.S_IMODE(inv.stat().st_mode),0o600)
        self.invoke(self.admin,*args,project=True,expected=1)
        self.assertEqual(json.loads(inv.read_text())['credential'],raw)
        cred=self.root/'member.json'
        self.invoke(raw,'activate','--out',cred,'--apply',org='beta',expected=1)
        self.assertFalse(cred.exists())
        result=self.invoke(raw,'activate','--out',cred,'--apply')
        self.assertEqual(meta['member_id'],result['member_id']);self.assertNotIn('hqa_',json.dumps(result))
        new={'credential':json.loads(cred.read_text())['credential']}
        self.assertEqual(stat.S_IMODE(cred.stat().st_mode),0o600)
        self.role(new,'review.read',True);self.role(new,'job.enqueue',True,False)
        retry=self.root/'retry.json';self.invoke(raw,'activate','--out',retry,'--apply',expected=1);self.assertFalse(retry.exists())
        with patch.object(cli.private,'_write_credential',side_effect=OSError('fixture')):
            lost=self.root/'rolled-back.json'
            count=self.c.execute('SELECT count(*) FROM team_access_members').fetchone()[0]
            self.invoke(self.admin,'invite','--role','viewer','--out',lost,'--apply',expected=1)
            self.assertFalse(lost.exists())
            self.assertEqual(self.c.execute('SELECT count(*) FROM team_access_members').fetchone()[0],count)

    def test_expired_revoked_rebound_and_restored_authority_cannot_mutate(self):
        now=int(time.time());exp=t.invite(self.c,self.admin['credential'],'alpha','admin',ttl_seconds=1,now=now)
        with patch.object(t.time,'time',return_value=now+2):
            self.invoke(exp['invitation'],'activate','--out',self.root/'expired','--apply',expected=1)
        before=self.inspect(self.viewer,True)
        # Explicitly restored copy must preserve role evidence but quarantine all credentials and invitations.
        bundle=self.root/'bundle';restore=self.root/'restored'
        selfhost_backup.create_backup(self.db,bundle);selfhost_backup.restore_backup(bundle,restore)
        db=restore/selfhost_backup.DATABASE
        self.invoke(self.admin,'members',db=db,expected=1)
        self.invoke(self.admin,'set-project-role',self.viewer['member_id'],'admin','--revision',before['revision'],'--apply',project=True,db=db,expected=1)
        self.assertEqual(self.inspect(self.viewer,True)['revision'],before['revision'])
        with self.c:self.c.execute("UPDATE projects SET path=? WHERE id=?",('/fixture/replaced',self.pid))
        self.invoke(self.admin,'inspect',self.viewer['member_id'],project=True,expected=1)

    def test_missing_apply_bad_scope_and_non_tty_fail_without_writes(self):
        prefix=['--db',str(self.db),'--org','alpha']
        for args in (['set-org-role',self.viewer['member_id'],'admin','--revision','bad'],
                     ['set-project-role',self.viewer['member_id'],'admin','--revision','bad','--apply'],
                     ['members','--actor',self.admin['member_id']]):
            with patch.object(cli,'_secret',side_effect=AssertionError),redirect_stderr(io.StringIO()),self.assertRaises(SystemExit):
                cli.main(prefix+args)
        cp=subprocess.run([os.sys.executable,'-B','-m','agenthq.team_admin',*prefix,'members'],
                          text=True,input='pasted-fixture-token\n',capture_output=True,timeout=8)
        self.assertEqual(cp.returncode,1);self.assertNotIn('pasted-fixture-token',cp.stderr+cp.stdout)
        self.assertEqual(cp.stdout,'')

    def test_concurrent_same_revision_cannot_apply_two_different_roles(self):
        member=self.viewer['member_id'];before=self.inspect(self.viewer)
        def change(role):
            with closing(sqlite3.connect(str(self.db),timeout=8)) as c:
                c.row_factory=sqlite3.Row;c.execute('PRAGMA foreign_keys=ON')
                try:cli.change(c,self.admin['credential'],'alpha',member,'set-org-role',before['revision'],role=role,apply=True);return True
                except t.AccessDenied:return False
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(change,['reviewer','operator']))
        self.assertEqual(sum(results),1)
        self.assertIn(self.inspect(self.viewer)['org_role'],('reviewer','operator'))

    @unittest.skipUnless(os.name=='posix','requires local POSIX terminal')
    def test_real_terminal_role_change_hidden_credentials(self):
        import errno
        import pty
        import select
        import signal
        before=self.inspect(self.viewer,True)
        argv=[os.sys.executable,'-B','-m','agenthq.team_admin','--db',str(self.db),'--org','alpha',
              '--project',str(self.pid),'set-project-role',self.viewer['member_id'],'reviewer',
              '--revision',before['revision'],'--apply']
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
            for marker,value in ((b'Team access credential:',self.admin['credential']),
                                 (b'Project registration token:',self.scope)):
                while marker not in data:
                    chunk=read();self.assertTrue(chunk,'closed before prompt');data.extend(chunk)
                os.write(fd,(value+'\n').encode())
            while True:
                chunk=read()
                if not chunk:break
                data.extend(chunk)
            _,status=os.waitpid(worker,0);worker=None
            self.assertEqual((os.WEXITSTATUS(status) if os.WIFEXITED(status) else -os.WTERMSIG(status)),0)
            self.assertNotIn(self.admin['credential'].encode(),data)
            self.assertNotIn(self.scope.encode(),data)
            result=json.loads(data[data.index(b'{'):].decode())
            self.assertEqual(result['member']['project_role'],'reviewer')
            self.assertEqual(result['actor_id'],self.admin['member_id'])
            self.role(self.viewer,'review.read',True)
        finally:
            os.close(fd)
            if worker:
                os.kill(worker,signal.SIGKILL);os.waitpid(worker,0)
