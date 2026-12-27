"""Local synthetic Git fixtures only. No actual user projects/network/PTY."""
import contextlib
import json
import os
import sqlite3
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from agenthq import core, mission, proof, terminal_session as t, selfhost_backup

OWNER={'kind':'owner','id':'a'*64,'key_id':None}
OTHER_OWNER={'kind':'owner','id':'b'*64,'key_id':None}
WORKER={'kind':'worker','id':'fixture-worker','key_id':'c'*64}
OTHER_WORKER={'kind':'worker','id':'fixture-worker','key_id':'d'*64}
SENSITIVE_FILENAME='synthetic-secret-filename-not-real.txt'
SENSITIVE_VALUE='fixture-content-not-a-real-secret'


@unittest.skipUnless(proof._GIT,'local Git required')
class TerminalSessionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='agenthq-terminal-tests-')
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve(); self.repo=self.root/'repo'; self.repo.mkdir()
        self.db=self.root/'workspace.sqlite'; self.conn=core.connect(str(self.db)); self.addCleanup(self.conn.close)
        self.git(self.repo,'init','-q')
        (self.repo/'existing.txt').write_text('base\n')
        self.git(self.repo,'add','existing.txt'); self.git(self.repo,'commit','-qm','base')
        self.base=self.git(self.repo,'rev-parse','HEAD').decode().strip()
        self.pid=self.conn.execute('INSERT INTO projects(slug,name,path) VALUES(?,?,?)',('fixture','Fixture',str(self.repo))).lastrowid
        self.other=self.conn.execute('INSERT INTO projects(slug,name) VALUES(?,?)',('other','Other')).lastrowid
        self.conn.commit()
        self.scope=self.conn.execute('SELECT scope_token FROM projects WHERE id=?',(self.pid,)).fetchone()[0]
        self.other_scope=self.conn.execute('SELECT scope_token FROM projects WHERE id=?',(self.other,)).fetchone()[0]
        self.mid=mission.create_mission(self.conn,self.pid,'Fixture')['id']
        mission.pin_base(self.conn,self.mid,self.base)
        self.tid=mission.add_task(self.conn,self.mid,'Inspect synthetic checkpoint')['id']
        run=mission.claim_next(self.conn,self.mid,'fixture-owner',lease_seconds=600)
        self.aid=run['attempt_id']; self.token=run['lease_token']
        self.name='m%d-t%d-a%d'%(self.mid,self.tid,self.aid); self.tree=self.root/self.name
        self.git(self.repo,'worktree','add','-qb','agent-hq/'+self.name,str(self.tree),self.base)
        (self.tree/'existing.txt').write_text('checkpoint\n')
        (self.tree/SENSITIVE_FILENAME).write_text(SENSITIVE_VALUE)
        self.git(self.tree,'add','--','existing.txt',SENSITIVE_FILENAME)
        self.git(self.tree,'commit','-qm','checkpoint')
        self.commit=self.git(self.tree,'rev-parse','HEAD').decode().strip()
        mission.checkpoint(self.conn,self.tid,self.token,self.commit,str(self.tree))
        mission.finish_attempt(self.conn,self.tid,self.token,'review')
        self.admin=self.repo/'.git'/'worktrees'/self.name
        self.config=self.repo/'.git'/'config'
        self.clock=mock.patch.object(t.time,'time',return_value=1000); self.now=self.clock.start(); self.addCleanup(self.clock.stop)

    def git(self,path,*args):
        env=proof._env(str(self.root))
        cp=subprocess.run([proof._GIT,'-c','user.name=Fixture','-c','user.email=fixture@example.invalid',*args],cwd=str(path),env=env,
                          stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=10)
        self.assertEqual(cp.returncode,0,cp.stderr.decode('utf-8','replace'))
        return cp.stdout

    def session_options(self,**kw):
        opts=dict(project_id=self.pid,scope_token=self.scope,attempt_id=self.aid,owner=OWNER,subject=WORKER,ttl=120)
        opts.update(kw); return opts

    def session(self,**kw):
        opts=self.session_options(**kw)
        review=t.review_session(self.conn,**opts)
        self.assertEqual(review['actions'],['checkpoint-diff','index-status'])
        self.assertNotIn(str(self.tree),json.dumps(review))
        return t.open_session(self.conn,reviewed_digest=review['review_digest'],allow_owner=True,**opts)

    def action_options(self,session,action='checkpoint-diff',**kw):
        opts=dict(session_id=session,project_id=self.pid,scope_token=self.scope,subject=WORKER,action=action,ttl=30)
        opts.update(kw); return opts

    def grant(self,session,action='checkpoint-diff',**kw):
        opts=self.action_options(session,action,**kw)
        review=t.review_action(self.conn,**opts)
        return t.approve_action(self.conn,owner=OWNER,reviewed_digest=review,allow_owner=True,**opts)

    def execute(self,session,grant,action='checkpoint-diff',conn=None,**kw):
        opts=dict(session_id=session,grant_id=grant,project_id=self.pid,scope_token=self.scope,subject=WORKER,action=action)
        opts.update(kw); return t.execute_action(conn or self.conn,**opts)

    def state(self,grant):
        return self.conn.execute('SELECT state FROM terminal_grants WHERE grant_id=?',(grant,)).fetchone()[0]

    def test_exact_owned_checkpoint_counts_no_raw_paths_or_mutation(self):
        (self.tree/'existing.txt').write_text('stage\n'); (self.tree/'staged-new.txt').write_text('stage addition\n')
        self.git(self.tree,'add','existing.txt','staged-new.txt')
        (self.tree/'existing.txt').write_text('unstaged\n'); (self.tree/'untracked.txt').write_text('never read\n')
        index=self.admin/'index'; before=index.read_bytes(); stamp=index.stat().st_mtime_ns
        session=self.session(); first=self.grant(session); second=self.grant(session,'index-status')
        diff=self.execute(session,first); staged=self.execute(session,second,'index-status')
        self.assertEqual(diff['source'],'committed-base-versus-checkpoint')
        self.assertEqual(staged['source'],'cached-index-versus-checkpoint')
        for receipt in (diff,staged):
            self.assertEqual((receipt['changes'],receipt['counts']['added'],receipt['counts']['modified']),(2,1,1))
            self.assertFalse(receipt['working_tree_included']); self.assertFalse(receipt['untracked_included'])
            self.assertNotIn(SENSITIVE_FILENAME,json.dumps(receipt)); self.assertNotIn(SENSITIVE_VALUE,json.dumps(receipt))
            self.assertNotIn(str(self.tree),json.dumps(receipt))
        self.assertEqual(index.read_bytes(),before); self.assertEqual(index.stat().st_mtime_ns,stamp)
        self.assertEqual((self.tree/'existing.txt').read_text(),'unstaged\n')
        self.assertEqual(self.state(first),'consumed'); self.assertEqual(self.state(second),'consumed')
        with self.assertRaisesRegex(t.TerminalError,'terminal_grant_not_authorized'): self.execute(session,first)
        for p in self.root.glob('workspace.sqlite*'):
            self.assertNotIn(SENSITIVE_FILENAME.encode(),p.read_bytes()); self.assertNotIn(SENSITIVE_VALUE.encode(),p.read_bytes())

    def test_owner_review_required_and_exact_subject(self):
        opts=self.session_options(); review=t.review_session(self.conn,**opts)['review_digest']
        with self.assertRaisesRegex(t.TerminalError,'terminal_owner_approval_required'):
            t.open_session(self.conn,reviewed_digest=review,allow_owner=False,**opts)
        with self.assertRaisesRegex(t.TerminalError,'terminal_session_review_changed'):
            t.open_session(self.conn,reviewed_digest=review,allow_owner=True,**self.session_options(subject=OTHER_WORKER))
        session=self.session(); opts=self.action_options(session); approve=t.review_action(self.conn,**opts)
        with self.assertRaisesRegex(t.TerminalError,'terminal_owner_approval_required'):
            t.approve_action(self.conn,owner=OWNER,reviewed_digest=approve,allow_owner=False,**opts)
        with self.assertRaisesRegex(t.TerminalError,'terminal_owner_mismatch'):
            t.approve_action(self.conn,owner=OTHER_OWNER,reviewed_digest=approve,allow_owner=True,**opts)
        with self.assertRaisesRegex(t.TerminalError,'terminal_action_review_changed'):
            t.approve_action(self.conn,owner=OWNER,reviewed_digest=approve,allow_owner=True,**self.action_options(session,'index-status'))
        owner_session=self.session(subject=OWNER)
        grant=self.grant(owner_session,subject=OWNER)
        self.assertEqual(self.execute(owner_session,grant,subject=OWNER)['changes'],2)

    def test_denies_injection_mismatched_worker_scope_action(self):
        session=self.session(); grant=self.grant(session)
        for action in ('status; touch owned','--exec=/bin/sh','../../etc/passwd','git push','cat .env','sh', ['git','status']):
            with self.assertRaisesRegex(t.TerminalError,'terminal_action_not_allowed'): self.execute(session,grant,action)
        with self.assertRaisesRegex(t.TerminalError,'terminal_session_not_authorized'):
            self.execute(session,grant,subject=OTHER_WORKER)
        with self.assertRaisesRegex(t.TerminalError,'terminal_session_not_authorized'):
            self.execute(session,grant,project_id=self.other,scope_token=self.other_scope)
        with self.assertRaisesRegex(t.TerminalError,'terminal_grant_not_authorized'): self.execute(session,grant,'index-status')
        self.assertEqual(self.state(grant),'issued')
        self.assertEqual(self.execute(session,grant)['changes'],2)

    def test_grant_expiry_session_expiry_and_rollback(self):
        session=self.session(); grant=self.grant(session)
        self.now.return_value=1030
        with self.assertRaisesRegex(t.TerminalError,'terminal_grant_expired'): self.execute(session,grant)
        self.now.return_value=1001
        with self.assertRaisesRegex(t.TerminalError,'terminal_clock_rollback'): self.execute(session,grant)
        self.assertTrue(t.revoke_grant(self.conn,grant,owner=OWNER,allow_owner=True))
        self.now.return_value=1110
        with self.assertRaisesRegex(t.TerminalError,'terminal_grant_exceeds_session'): self.grant(session)
        self.now.return_value=1120
        with self.assertRaisesRegex(t.TerminalError,'terminal_session_expired'): self.grant(session)

    def test_revocation_session_and_grant_denied(self):
        session=self.session(); one=self.grant(session); two=self.grant(session)
        with self.assertRaisesRegex(t.TerminalError,'terminal_owner_mismatch'):
            t.revoke_grant(self.conn,one,owner=OTHER_OWNER,allow_owner=True)
        self.assertTrue(t.revoke_grant(self.conn,one,owner=OWNER,allow_owner=True))
        with self.assertRaisesRegex(t.TerminalError,'terminal_grant_not_authorized'): self.execute(session,one)
        self.assertTrue(t.revoke_session(self.conn,session,owner=OWNER,allow_owner=True))
        with self.assertRaisesRegex(t.TerminalError,'terminal_session_not_authorized'): self.execute(session,two)
        self.assertEqual(self.state(two),'revoked')

    def test_revocation_gap_linearized_before_git(self):
        session=self.session(); grant=self.grant(session); original=t._write; calls=0
        @contextlib.contextmanager
        def fence(conn):
            nonlocal calls
            calls+=1; step=calls
            with original(conn): yield
            if step==2:
                with contextlib.closing(core.connect(str(self.db))) as second:
                    t.revoke_session(second,session,owner=OWNER,allow_owner=True)
        with mock.patch.object(t,'_write',side_effect=fence),mock.patch.object(t,'_git',side_effect=AssertionError('Git never called')):
            with self.assertRaisesRegex(t.TerminalError,'terminal_session_not_authorized'): self.execute(session,grant)
        self.assertEqual(self.state(grant),'revoked')

    def test_path_symlink_and_other_repo_deny_before_git(self):
        # Forge DB checkpoint pointing at a symlink with correct name.
        real=self.root/'renamed'; self.tree.rename(real); self.tree.symlink_to(real,target_is_directory=True)
        with mock.patch.object(t,'_git',side_effect=AssertionError('Git never called')):
            with self.assertRaisesRegex(t.TerminalError,'terminal_directory_invalid'): t.review_session(self.conn,**self.session_options())
        self.tree.unlink(); real.rename(self.tree)
        # Corrupt worktree .git pointer; no Git discovery into arbitrary repo.
        pointer=self.tree/'.git'; saved=pointer.read_bytes(); pointer.write_bytes(b'gitdir: /tmp/another-repo/.git\n')
        with mock.patch.object(t,'_git',side_effect=AssertionError('Git never called')):
            with self.assertRaisesRegex(t.TerminalError,'terminal_worktree_not_owned'): t.review_session(self.conn,**self.session_options())
        pointer.write_bytes(saved)
        # Symlink .git/index or alternates is refused before command.
        index=self.admin/'index'; actual=self.root/'old-index'; index.rename(actual); index.symlink_to(actual)
        with mock.patch.object(t,'_git',side_effect=AssertionError('Git never called')):
            with self.assertRaisesRegex(t.TerminalError,'terminal_git_metadata_unsafe'): t.review_session(self.conn,**self.session_options())
        index.unlink(); actual.rename(index)
        alt=self.repo/'.git'/'objects'/'info'/'alternates'; alt.write_text('/tmp/some-other-object-store\n')
        with mock.patch.object(t,'_git',side_effect=AssertionError('Git never called')):
            with self.assertRaisesRegex(t.TerminalError,'terminal_git_metadata_unsafe'): t.review_session(self.conn,**self.session_options())

    def test_unsafe_git_configs_no_commands_or_includes(self):
        original=self.config.read_bytes()
        attacks=(b'\n[include]\n path=/tmp/outside\n',b'\n[core]\n fsmonitor=/tmp/sentinel\n',
                 b'\n[diff]\n external=/tmp/sentinel\n',b'\n[filter "test"]\n clean=evil\n',
                 b'\n[remote "origin"]\n promisor=true\n',b'\n[core]\n worktree=/tmp/outside\n',
                 b'\n[extensions]\n worktreeConfig=true\n',b'\n[core]\n filemode=true\\\n[include]\n')
        for attack in attacks:
            self.config.write_bytes(original+attack)
            with mock.patch.object(t,'_git',side_effect=AssertionError('Git never called')):
                with self.assertRaisesRegex(t.TerminalError,'terminal_git_config_unsupported'):
                    t.review_session(self.conn,**self.session_options())
        self.config.write_bytes(original)

    def test_stale_head_config_project_and_checkpoint(self):
        session=self.session(); grant=self.grant(session)
        saved=self.config.read_bytes(); self.config.write_bytes(saved+b'\n[user]\n name=Safe changed name\n')
        with self.assertRaisesRegex(t.TerminalError,'terminal_context_changed'): self.execute(session,grant)
        self.assertEqual(self.state(grant),'consumed')
        self.config.write_bytes(saved); session=self.session(); grant=self.grant(session)
        self.git(self.tree,'commit','--allow-empty','-qm','new head')
        with self.assertRaisesRegex(t.TerminalError,'terminal_checkpoint_changed'): self.execute(session,grant)
        self.assertEqual(self.state(grant),'consumed')
        self.git(self.tree,'reset','--hard',self.commit)
        session=self.session(); grant=self.grant(session)
        self.conn.execute('UPDATE projects SET path=? WHERE id=?',(str(self.root),self.pid)); self.conn.commit()
        with self.assertRaisesRegex(t.TerminalError,'terminal_scope_changed'): self.execute(session,grant)
        self.assertEqual(self.state(grant),'issued')

    def test_concurrent_one_grant_one_observation(self):
        session=self.session(); grant=self.grant(session)
        barrier=threading.Barrier(2); results=[]
        def run():
            with contextlib.closing(core.connect(str(self.db))) as conn:
                barrier.wait(timeout=5)
                try: results.append(self.execute(session,grant,conn=conn)['changes'])
                except t.TerminalError as exc: results.append(str(exc))
        threads=[threading.Thread(target=run) for _ in range(2)]
        for thread in threads: thread.start()
        for thread in threads: thread.join(15)
        self.assertEqual(results.count(2),1); self.assertEqual(results.count('terminal_grant_not_authorized'),1)

    def test_output_limits_and_error_sanitization(self):
        session=self.session(); grant=self.grant(session)
        # Cap actual Git output below a commit SHA; fails closed and never reports partial counts.
        with mock.patch.object(t,'MAX_OUTPUT',8):
            with self.assertRaisesRegex(t.TerminalError,'terminal_git_read_failed_or_limited') as exc:
                self.execute(session,grant)
        self.assertNotIn(str(self.tree),str(exc.exception)); self.assertEqual(self.state(grant),'consumed')
        self.assertEqual(t._parse_changes(b''),dict(added=0,deleted=0,modified=0,type_changed=0,unmerged=0,unknown=0,broken=0))
        with self.assertRaisesRegex(t.TerminalError,'terminal_git_output_invalid'): t._parse_changes(b'fake\0')

    def test_fixed_environment_and_timeout_no_raw_output(self):
        session=self.session(); grant=self.grant(session)
        actual=proof._run
        seen=[]
        def inspect(argv,cwd,env,*args,**kw):
            self.assertEqual(argv[0],proof._GIT)
            self.assertEqual(str(cwd),str(self.tree))
            self.assertNotIn('AMBIENT_FIXTURE_SECRET',env)
            self.assertNotIn('GIT_DIR',env)
            self.assertNotIn('GIT_EXTERNAL_DIFF',env)
            self.assertEqual(env['GIT_ALLOW_PROTOCOL'],'')
            self.assertEqual(env['GIT_OPTIONAL_LOCKS'],'0')
            self.assertEqual(env['GIT_NO_LAZY_FETCH'],'1')
            self.assertEqual(env['GIT_TERMINAL_PROMPT'],'0')
            seen.append(True)
            return actual(argv,cwd,env,*args,**kw)
        with mock.patch.dict(os.environ, {'AMBIENT_FIXTURE_SECRET':SENSITIVE_VALUE,'GIT_DIR':'/tmp/unrelated',
                                          'GIT_EXTERNAL_DIFF':'/tmp/evil','GIT_ALLOW_PROTOCOL':'https'}), mock.patch.object(proof,'_run',side_effect=inspect):
            self.assertEqual(self.execute(session,grant)['changes'],2)
        self.assertGreater(len(seen),0)
        grant=self.grant(session)
        with mock.patch.object(t,'OP_SECONDS',0.000001):
            with self.assertRaises(t.TerminalError): self.execute(session,grant)
        self.assertEqual(self.state(grant),'consumed')

    def test_copy_and_restore_deny_old_sessions(self):
        session=self.session(); grant=self.grant(session)
        archive=self.root/'archive'; restored=self.root/'restored'
        selfhost_backup.create_backup(self.db,archive)
        copied=self.root/'copied.sqlite'
        with contextlib.closing(sqlite3.connect(str(copied))) as copy: self.conn.backup(copy)
        with contextlib.closing(core.connect(str(copied))) as copy:
            with self.assertRaisesRegex(t.TerminalError,'terminal_session_not_authorized'):
                self.execute(session,grant,conn=copy)
        selfhost_backup.restore_backup(archive,restored,revoke=t.quarantine_after_restore_in_transaction)
        with contextlib.closing(core.connect(str(restored/selfhost_backup.DATABASE))) as copy:
            self.assertEqual(copy.execute('SELECT state FROM terminal_sessions').fetchone()[0],'revoked')
            self.assertEqual(copy.execute('SELECT state FROM terminal_grants').fetchone()[0],'revoked')
            with self.assertRaisesRegex(t.TerminalError,'terminal_session_not_authorized'): self.execute(session,grant,conn=copy)
        self.assertEqual(self.state(grant),'issued')
        self.assertEqual(self.execute(session,grant)['changes'],2)

    def test_restore_transaction_and_partial_marker_fail_closed(self):
        session=self.session(); grant=self.grant(session)
        with self.assertRaisesRegex(t.TerminalError,'terminal_restore_transaction_required'):
            t.quarantine_after_restore_in_transaction(self.conn)
        self.conn.execute('BEGIN IMMEDIATE')
        self.assertEqual(t.quarantine_after_restore_in_transaction(self.conn),2)
        self.assertTrue(self.conn.in_transaction); self.conn.rollback()
        self.assertEqual(self.state(grant),'issued')
        self.conn.execute('DELETE FROM meta WHERE key=?',(t.MARKER,)); self.conn.commit()
        with self.assertRaisesRegex(t.TerminalError,'terminal_schema_invalid'): t.migrate(self.conn)


if __name__=='__main__': unittest.main()
