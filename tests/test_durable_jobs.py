"""Local durable dispatch with real independent SQLite connections and killed workers."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from agenthq import core, durable_jobs as q, mission, planner, run_monitor, runner


class DurableJobs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.db = str(self.root / 'queue.sqlite')
        self.repo = self.root / 'app'
        self.repo.mkdir()
        self.git('init','-q')
        (self.repo / 'sample').write_text('Synthetic data')
        (self.repo / 'test_sample.py').write_text("import unittest\nfrom pathlib import Path\nclass Sample(unittest.TestCase):\n def test_sample(self): self.assertEqual(Path('sample').read_text(),'Synthetic data')\n")
        self.git('add','.')
        self.git('-c','user.name=Fixture','-c','user.email=fixture@localhost','-c','commit.gpgSign=false','commit','-qm','Fixture')
        self.sha = self.git('rev-parse','HEAD')
        self.conn = core.connect(self.db)
        self.addCleanup(self.conn.close)
        p = core.register(self.conn, str(self.repo))
        self.pid,self.scope = p['id'],p['scope_token']
        self.mid = mission.create_mission(self.conn,self.pid,'Synthetic mission')['id']
        mission.pin_base(self.conn,self.mid,self.sha)
        self.tid = mission.add_task(self.conn,self.mid,'Synthetic task',body='private-prompt-fixture',
            checks=[dict(argv=['python3','-m','unittest','discover','-p','test_sample.py'])])['id']
        self.spec = q.build_spec(self.conn,self.pid,self.scope,self.mid,self.tid)
        self.digest = q.spec_digest(self.spec)

    def git(self,*args):
        return subprocess.check_output(['git','-C',str(self.repo),*args],env=runner._git_env(),text=True).strip()

    def submit(self, key='submit-1'):
        return q.submit(self.conn,self.spec,self.digest,key,scope_token=self.scope,allow_submit=True)

    def claim(self, **kw):
        return q.claim(self.conn,self.pid,self.scope,'worker-1',allow_claim=True,**kw)

    def leaseargs(self,j):
        return (j['id'],self.pid,self.scope,j['reviewed_digest'],j['worker_id'],j['generation'],j['lease_token'])

    def get(self,j):
        return q.get_job(self.conn,self.pid,self.scope,j['id'])

    def bind(self,j, hook=None):
        def bind(conn,job):
            q.dispatch_and_bind_in_transaction(conn,*self.leaseargs(j),job['attempt_id'],allow_execute=True)
            if hook:
                hook()
        return mission.claim_next(self.conn,self.mid,j['worker_id'],task_id=self.tid,
            expected_previous_attempt=j['expected_previous_attempt_id'],lease_seconds=10,claim_hook=bind)

    def test_submit_idempotence_and_scoped_read(self):
        j = self.submit()
        self.assertEqual(self.submit(),j)
        with self.assertRaises(ValueError):
            self.submit('different-key')
        with self.assertRaises(ValueError):
            q.submit(self.conn,self.spec,'a'*64,'submit-1',scope_token=self.scope,allow_submit=True)
        with self.assertRaises(ValueError):
            q.submit(self.conn,self.spec,self.digest,'submit-1',scope_token='0'*32,allow_submit=True)
        p = core.register(self.conn,str(self.root/'foreign'))
        with self.assertRaises(ValueError):
            q.get_job(self.conn,p['id'],p['scope_token'],j['id'])
        self.assertEqual(q.list_jobs(self.conn,p['id'],p['scope_token']),[])
        text = json.dumps([self.spec,j,q.events(self.conn,self.pid,self.scope,j['id'])])
        for secret in ('private-prompt-fixture',self.scope,'submit-1'):
            self.assertNotIn(secret,text)
        self.assertTrue(q.blocks_native_claim(self.conn,self.tid))

    def test_concurrent_claim_and_stale_worker_fence(self):
        self.submit()
        barrier = threading.Barrier(6)
        def claim(i):
            with closing(core.connect(self.db)) as conn:
                barrier.wait(timeout=10)
                return q.claim(conn,self.pid,self.scope,'worker-%d'%i,lease_seconds=60,allow_claim=True)
        with ThreadPoolExecutor(max_workers=6) as pool:
            found = [j for j in pool.map(claim,range(6)) if j]
        j, = found
        self.assertEqual(j['generation'],1)
        args = list(self.leaseargs(j));args[4]='foreign-worker'
        with self.assertRaises(ValueError):q.heartbeat(self.conn,*args)
        args = list(self.leaseargs(j));args[6]='forged'
        with self.assertRaises(ValueError):q.begin_effect(self.conn,*args,allow_execute=True)
        args = list(self.leaseargs(j));args[5]=0
        with self.assertRaises(ValueError):q.finish(self.conn,*args)
        self.assertNotIn(j['lease_token'],json.dumps(q.list_jobs(self.conn,self.pid,self.scope)))
        self.assertNotIn(j['lease_token'],json.dumps(q.events(self.conn,self.pid,self.scope,j['id'])))

    def test_atomic_native_binding_rollback_and_terminal_receipt(self):
        self.submit();j=self.claim()
        def fail():raise RuntimeError('fixture rollback after bind')
        with self.assertRaises(RuntimeError):self.bind(j,fail)
        self.assertIsNone(mission.get_task(self.conn,self.tid)['current_attempt_id'])
        self.assertEqual(self.get(j)['state'],'leased')
        a = self.bind(j)
        self.assertEqual(self.get(j)['attempt_id'],a['attempt_id'])
        self.assertEqual(self.get(j)['state'],'dispatched')
        obs = run_monitor.Observation(self.conn,a);obs.start()
        child = subprocess.run([sys.executable,'-c','print("synthetic")'],capture_output=True,check=True)
        mission.checkpoint(self.conn,self.tid,a['lease_token'],self.sha,str(self.repo))
        # Completing the native attempt before the stop receipt is itself
        # refused; exercise both the native and durable boundary in that order.
        with self.assertRaisesRegex(ValueError,'cleanup unconfirmed'):
            mission.finish_attempt(self.conn,self.tid,a['lease_token'],'review')
        with self.assertRaisesRegex(ValueError,'Runtime exit unconfirmed'):
            q.finish(self.conn,*self.leaseargs(j))
        obs.stopped(child.returncode)
        mission.finish_attempt(self.conn,self.tid,a['lease_token'],'review')
        result = q.finish(self.conn,*self.leaseargs(j))
        self.assertEqual((result['state'],result['mission_attempt_status'],result['checkpoint_sha']),('completed','review',self.sha))
        self.assertFalse(mission.get_task(self.conn,self.tid)['proof_current'])
        with self.assertRaises(ValueError):q.finish(self.conn,*self.leaseargs(j))
        self.assertFalse(q.blocks_native_claim(self.conn,self.tid))
        self.assertEqual([x['kind'] for x in reversed(q.events(self.conn,self.pid,self.scope,j['id']))],
                         ['submitted','claimed','dispatch_fenced','attempt_bound','attempt_finished'])

    def test_cancel_before_effect_and_explicit_reopen(self):
        self.submit();j=self.claim()
        with self.assertRaises(ValueError):q.request_cancel(self.conn,j['id'],self.pid,self.scope,self.digest,0,allow_cancel=True)
        cancel = q.request_cancel(self.conn,j['id'],self.pid,self.scope,self.digest,j['generation'],allow_cancel=True)
        self.assertEqual(cancel['state'],'cancelled')
        self.assertTrue(q.blocks_native_claim(self.conn,self.tid))
        with self.assertRaises(ValueError):q.begin_effect(self.conn,*self.leaseargs(j),allow_execute=True)
        self.assertIsNone(self.claim())
        reopened=q.reopen_cancelled(self.conn,j['id'],self.pid,self.scope,self.digest,j['generation'],allow_reopen=True)
        self.assertEqual(reopened['state'],'queued')
        self.assertGreater(self.claim()['generation'],j['generation'])

    def test_dispatched_cancel_is_mailbox_not_stop(self):
        self.submit();j=self.claim();a=self.bind(j)
        requested=q.request_cancel(self.conn,j['id'],self.pid,self.scope,self.digest,j['generation'],allow_cancel=True)
        self.assertEqual(requested['state'],'dispatched')
        self.assertTrue(q.heartbeat(self.conn,*self.leaseargs(j))['cancel_requested'])
        self.assertEqual(mission.get_task(self.conn,self.tid)['status'],'running')
        mission.finish_attempt(self.conn,self.tid,a['lease_token'],'interrupted')
        self.assertEqual(q.finish(self.conn,*self.leaseargs(j))['state'],'interrupted')

    def test_changed_review_blocks_dispatch_and_project_rebind(self):
        j=self.submit()
        with self.conn:self.conn.execute('UPDATE mission_tasks SET body=? WHERE id=?',('changed',self.tid))
        self.assertIsNone(self.claim())
        self.assertEqual(self.get(j)['state'],'blocked')
        with self.conn:self.conn.execute('UPDATE projects SET path=? WHERE id=?',(str(self.root/'rebound'),self.pid))
        with self.assertRaises(ValueError):self.get(j)
        new=self.conn.execute('SELECT scope_token FROM projects WHERE id=?',(self.pid,)).fetchone()[0]
        self.assertEqual(q.list_jobs(self.conn,self.pid,new),[])

    def test_plan_manifest_identity_and_recovery_anchor(self):
        spec=dict(schema=1,objective='One reviewed plan',repositories=[dict(key='app',project_id=self.pid,
            scope_token=self.scope,base_sha=self.sha)],tasks=[dict(key='a',repository='app',title='Plan exact task',checks=[dict(argv=['git','diff','--check'])])])
        p=planner.apply_plan(self.conn,spec,allow_create=True)
        node,=p['nodes'];mid,tid=node['mission_id'],node['task_id']
        s=q.build_spec(self.conn,self.pid,self.scope,mid,tid)
        self.assertEqual((s['plan_id'],s['plan_digest']),(p['id'],p['digest']))
        a=mission.claim_next(self.conn,mid,'fixture-worker')
        mission.checkpoint(self.conn,tid,a['lease_token'],self.sha,str(self.repo))
        mission.finish_attempt(self.conn,tid,a['lease_token'],'failed')
        mission.requeue(self.conn,tid,expected_attempt=a['attempt_id'])
        retry=q.build_spec(self.conn,self.pid,self.scope,mid,tid)
        self.assertEqual(retry['expected_previous_attempt_id'],a['attempt_id'])
        self.assertNotEqual(retry['task_digest'],s['task_digest'])

    def test_clock_rollback_rejects_renewal(self):
        self.submit();j=self.claim()
        with mock.patch.object(q.time,'time',return_value=time.time()-60):
            with self.assertRaisesRegex(ValueError,'clock moved backwards'):q.heartbeat(self.conn,*self.leaseargs(j))
        self.assertEqual(q.heartbeat(self.conn,*self.leaseargs(j))['cancel_requested'],False)

    def test_restore_quarantines_all_pending_states_and_fences_old_claim(self):
        self.submit();j=self.claim();self.bind(j)
        with mission._write(self.conn):
            self.assertEqual(q.quarantine_after_restore_in_transaction(self.conn),1)
        r=self.get(j)
        self.assertEqual(r['state'],'uncertain')
        self.assertGreater(r['generation'],j['generation'])
        with self.assertRaises(ValueError):q.heartbeat(self.conn,*self.leaseargs(j))
        self.assertIsNone(self.claim())

    def child(self, stage):
        """Real OS process: leave committed queue/mission at requested crash boundary."""
        ready=self.root/('ready-'+stage)
        effect=self.root/'effects'
        data=dict(db=self.db,pid=self.pid,scope=self.scope,mid=self.mid,tid=self.tid,
                  sha=self.sha,repo=str(self.repo),ready=str(ready),effect=str(effect),stage=stage)
        script='''import json,sys,time
from pathlib import Path
from agenthq import core,durable_jobs as q,mission,proof,runner
x=json.loads(sys.argv[1]);c=core.connect(x['db'])
seconds=4 if x['stage']=='proof' else 2
j=q.claim(c,x['pid'],x['scope'],'child-worker',lease_seconds=seconds,allow_claim=True)
assert j
args=(j['id'],x['pid'],x['scope'],j['reviewed_digest'],j['worker_id'],j['generation'],j['lease_token'])
if x['stage']=='effect':
 q.begin_effect(c,*args,allow_execute=True)
 with open(x['effect'],'a') as f:f.write('once\\n')
if x['stage'] in ('checkpoint','proof'):
 def hook(c,a):q.dispatch_and_bind_in_transaction(c,*args,a['attempt_id'],allow_execute=True)
 a=mission.claim_next(c,x['mid'],j['worker_id'],task_id=x['tid'],expected_previous_attempt=None,lease_seconds=seconds,claim_hook=hook)
 tree=x['repo']
 if x['stage']=='proof':
  name=runner._name(x['mid'],x['tid'],a['attempt_id']);tree=str(Path(x['ready']).parent/name)
  runner._git(x['repo'],'worktree','add','-b','agent-hq/'+name,tree,x['sha'],capture=False)
 mission.checkpoint(c,x['tid'],a['lease_token'],x['sha'],tree)
 if x['stage']=='proof':
  mission.finish_attempt(c,x['tid'],a['lease_token'],'review');proof.verify_task(c,x['tid'],allow_execute=True)
 with open(x['effect'],'a') as f:f.write('once\\n')
Path(x['ready']).touch()
time.sleep(30)
'''
        env=dict(os.environ,PYTHONPATH=str(Path(__file__).resolve().parents[1]),PYTHONDONTWRITEBYTECODE='1')
        p=subprocess.Popen([sys.executable,'-c',script,json.dumps(data)],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
        try:
            deadline=time.monotonic()+8
            while not ready.exists() and p.poll() is None and time.monotonic()<deadline:time.sleep(.02)
            self.assertTrue(ready.exists(),p.stderr.read().decode() if p.poll() is not None else 'fixture timeout')
            job=q.list_jobs(self.conn,self.pid,self.scope)[0]
            self.assertIn(job['state'],('leased','dispatched'))
        finally:
            if p.poll() is None:p.kill()
            p.wait(timeout=5)
            p.stderr.close()
        time.sleep(max(0,job['lease_expires_at']-time.time())+.15)
        return job,effect

    def test_retry_after_explicit_no_effect_reconciliation(self):
        self.submit();j=self.claim(lease_seconds=2)
        q.begin_effect(self.conn,*self.leaseargs(j),allow_execute=True)
        with self.assertRaises(ValueError):q.begin_effect(self.conn,*self.leaseargs(j),allow_execute=True)
        with mock.patch.object(q.time,'time',return_value=time.time()+3):
            q.recover(self.conn,self.pid,self.scope)
            self.assertIsNone(self.claim())
            r=q.reconcile(self.conn,j['id'],self.pid,self.scope,self.digest,j['generation'],
                'retry_no_effect','3'*64,allow_reconcile=True)
            self.assertEqual(r['state'],'queued')
            self.assertGreater(self.claim()['generation'],j['generation'])

    @unittest.skipUnless(os.name=='posix','real process kill')
    def test_kill_before_effect_reclaims_once(self):
        self.submit();old,effect=self.child('claim')
        self.assertFalse(effect.exists())
        with closing(core.connect(self.db)) as restarted:
            self.assertEqual(q.recover(restarted,self.pid,self.scope),1)
            fresh=q.claim(restarted,self.pid,self.scope,'replacement',allow_claim=True)
            self.assertEqual(fresh['id'],old['id'])
            self.assertGreater(fresh['generation'],old['generation'])
            self.assertIsNone(q.claim(restarted,self.pid,self.scope,'extra-worker',allow_claim=True))
            with self.assertRaises(ValueError):
                q.request_cancel(restarted,old['id'],self.pid,self.scope,self.digest,old['generation'],allow_cancel=True)

    @unittest.skipUnless(os.name=='posix','real process kill')
    def test_kill_after_external_effect_never_automatically_replays(self):
        self.submit();old,effect=self.child('effect')
        self.assertEqual(effect.read_text(),'once\n')
        with closing(core.connect(self.db)) as restarted:
            self.assertEqual(q.recover(restarted,self.pid,self.scope),1)
            self.assertIsNone(q.claim(restarted,self.pid,self.scope,'replacement',allow_claim=True))
            self.assertEqual(q.get_job(restarted,self.pid,self.scope,old['id'])['state'],'uncertain')
            with self.assertRaises(ValueError):
                q.reconcile(restarted,old['id'],self.pid,self.scope,self.digest,old['generation'],'retry_no_effect','1'*64)
            closed=q.reconcile(restarted,old['id'],self.pid,self.scope,self.digest,old['generation'],
                               'close_unbound_effect','1'*64,allow_reconcile=True)
            self.assertEqual(closed['state'],'interrupted')
            self.assertTrue(q.blocks_native_claim(restarted,self.tid))
            self.assertIsNone(q.claim(restarted,self.pid,self.scope,'replacement',allow_claim=True))
        self.assertEqual(effect.read_text(),'once\n')

    @unittest.skipUnless(os.name=='posix','real process kill')
    def test_kill_after_checkpoint_preserves_exact_bound_attempt(self):
        self.submit();old,effect=self.child('checkpoint')
        with closing(core.connect(self.db)) as restarted:
            q.recover(restarted,self.pid,self.scope)
            self.assertEqual(q.get_job(restarted,self.pid,self.scope,old['id'])['state'],'uncertain')
            self.assertIsNone(q.claim(restarted,self.pid,self.scope,'replacement',allow_claim=True))
            with self.assertRaises(ValueError):q.reconcile(restarted,old['id'],self.pid,self.scope,self.digest,old['generation'],
                'retry_no_effect','2'*64,allow_reconcile=True)
            mission.expire_leases(restarted,self.mid)
            closed=q.reconcile(restarted,old['id'],self.pid,self.scope,self.digest,old['generation'],
                'close_terminal_attempt','2'*64,allow_reconcile=True)
            self.assertEqual((closed['state'],closed['attempt_id'],closed['checkpoint_sha']),('interrupted',old['attempt_id'],self.sha))
            self.assertFalse(mission.get_task(restarted,self.tid)['proof_current'])
        self.assertEqual(effect.read_text(),'once\n')

    @unittest.skipUnless(os.name=='posix','real process kill after actual proof')
    def test_kill_after_real_proof_before_queue_finish(self):
        self.submit();old,effect=self.child('proof')
        with closing(core.connect(self.db)) as restarted:
            self.assertTrue(mission.get_task(restarted,self.tid)['proof_current'])
            q.recover(restarted,self.pid,self.scope)
            self.assertEqual(q.get_job(restarted,self.pid,self.scope,old['id'])['state'],'uncertain')
            self.assertIsNone(q.claim(restarted,self.pid,self.scope,'replacement',allow_claim=True))
            closed=q.reconcile(restarted,old['id'],self.pid,self.scope,self.digest,old['generation'],
                'close_terminal_attempt','4'*64,allow_reconcile=True)
            self.assertEqual((closed['state'],closed['mission_attempt_status'],closed['checkpoint_sha']),
                             ('completed','verified',self.sha))
            self.assertTrue(mission.get_task(restarted,self.tid)['proof_current'])
        self.assertEqual(effect.read_text(),'once\n')


if __name__=='__main__':
    unittest.main()
