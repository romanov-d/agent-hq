"""Actual CLI, SQLite, Git and synthetic executable integration. No model calls."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from agenthq import core,durable_jobs,durable_dispatch,mission,runner,runtime_budget,proof


@unittest.skipUnless(os.name=='posix','local POSIX worker')
class IntegratedDispatch(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory();self.addCleanup(d.cleanup)
        self.base=Path(d.name).resolve();self.repo=self.base/'repo';self.repo.mkdir()
        self.env={**os.environ,'HOME':str(self.base),'AGENTHQ_DB':str(self.base/'state.db')}
        self.db=self.env['AGENTHQ_DB'];self.trees=self.base/'trees';self.fake=self.base/'fixture-cli'
        self.git('init','-q')
        (self.repo/'test_result.py').write_text("import unittest\nfrom pathlib import Path\nclass TestResult(unittest.TestCase):\n def test_result(self): self.assertEqual(Path('result.txt').read_text(),'done')\n")
        self.git('add','test_result.py');self.git('-c','user.name=Synthetic','-c','user.email=fixture@localhost','-c','commit.gpgSign=false','commit','-qm','Initial fixture')
        self.sha=self.git('rev-parse','HEAD')
        with closing(core.connect(self.db)) as c:
            p=core.register(c,str(self.repo));self.pid,self.scope=p['id'],p['scope_token']
            self.mid=mission.create_mission(c,self.pid,'Synthetic durable mission')['id']
            self.tid=mission.add_task(c,self.mid,'Synthetic task',checks=[{'argv':['python3','-m','unittest','discover'],'timeout':15}])['id']
        self.cli=str(Path(__file__).resolve().parents[1]/'bin'/'agent-hq')
        self.write_fake("Path('result.txt').write_text('done')")

    def git(self,*a):
        return subprocess.check_output(['git','-C',str(self.repo),*a],env=runner._git_env(),text=True).strip()

    def write_fake(self,script):
        self.fake.write_text('#!'+sys.executable+'\nimport sys,time\nfrom pathlib import Path\nassert sys.argv[1:]==["exec","--sandbox","workspace-write","--ephemeral","--json","-"]\nsys.stdin.read()\n'+script+'\nprint(\'{"type":"turn.completed"}\')\n');self.fake.chmod(0o700)

    def cmd(self,*args):
        p=subprocess.run([self.cli,'durable','--project-id',str(self.pid),'--scope-token',self.scope,*map(str,args)],env=self.env,text=True,capture_output=True,timeout=40)
        if p.returncode:raise AssertionError(p.stderr+' '+p.stdout[:300])
        return json.loads(p.stdout)

    def prepare(self):
        self.cmd('pin-base',self.mid,self.sha,'--allow-pin')
        review=self.cmd('plan',self.mid,self.tid);self.digest=review['reviewed_digest']
        job=self.cmd('submit',self.mid,self.tid,'--reviewed-digest',self.digest,'--idempotency-key','synthetic-submit-1','--allow-submit')
        self.jid=job['id'];return job

    def invoke(self,timeout=15,lease_seconds=10):
        return durable_dispatch.run_job(self.db,self.pid,self.scope,self.jid,self.digest,'worker-1',
            worktree_root=self.trees,codex_bin=str(self.fake),timeout=timeout,lease_seconds=lease_seconds,allow_execute=True)

    def generic_cmd(self,*args):
        p=subprocess.run([self.cli,*map(str,args)],env=self.env,text=True,capture_output=True,timeout=40)
        if p.returncode:raise AssertionError(p.stderr+' '+p.stdout[:300])
        return json.loads(p.stdout)

    def test_real_snapshot_and_fresh_backup_restore_through_cli(self):
        archive=self.base/'snapshot.zip';out=self.base/'materialized'
        manifest=self.generic_cmd('snapshot','--scope-token',self.scope,'--commit',self.sha,'create','--project-id',self.pid,'--out',archive)
        digest=manifest['manifest_digest']
        check=self.generic_cmd('snapshot','--scope-token',self.scope,'--commit',self.sha,'verify','--archive',archive,'--expected-digest',digest)
        self.assertEqual(digest,check['manifest_digest'])
        receipt=self.generic_cmd('snapshot','--scope-token',self.scope,'--commit',self.sha,'materialize','--archive',archive,'--expected-digest',digest,'--out',out,'--allow-materialize')
        self.assertTrue(receipt['source_tree_verified'])
        self.assertFalse(receipt['environment_reproduced'])
        self.assertTrue((out/'test_result.py').is_file())
        self.prepare()
        bundle=self.base/'backup';restored=self.base/'restored'
        self.generic_cmd('selfhost','backup','--db',self.db,'--out',bundle)
        self.generic_cmd('selfhost','verify','--bundle',bundle)
        self.generic_cmd('selfhost','restore','--bundle',bundle,'--out',restored,'--allow-restore')
        with closing(core.connect(str(restored/'workspace.sqlite3'))) as c:
            self.assertEqual(durable_jobs.get_job(c,self.pid,self.scope,self.jid)['state'],'cancelled')
        with closing(core.connect(self.db)) as c:
            self.assertEqual(durable_jobs.get_job(c,self.pid,self.scope,self.jid)['state'],'queued')

    def signed(self,cap=8192,ttl=120):
        import secrets
        from agenthq import workspace_snapshot,runtime_manifest,signed_dispatch
        self.trees.mkdir(mode=0o700)
        archive=self.base/'signed.zip'
        with closing(core.connect(self.db)) as c:
            snapshot=workspace_snapshot.create_snapshot(c,self.pid,self.scope,self.sha,archive)
            authority=runtime_manifest.LocalAuthority(secrets.token_bytes(32))
            guard=signed_dispatch.prepare_guard(c,project_id=self.pid,scope_token=self.scope,
                mission_id=self.mid,task_id=self.tid,snapshot_archive=archive,expected_snapshot_digest=snapshot['manifest_digest'],
                executable=self.fake,worktree_root=self.trees,worker_id='worker-1',authority=authority,
                timeout_seconds=30,max_output_bytes=cap)
            envelope=guard.approve(c,guard.plan_digest,actor='synthetic-local-owner',allow_approve=True,ttl_seconds=ttl)
        return guard,envelope

    def signed_invoke(self,guard,envelope,cap=8192):
        return durable_dispatch.run_job(self.db,self.pid,self.scope,self.jid,self.digest,'worker-1',
            worktree_root=self.trees,codex_bin=str(self.fake),timeout=30,lease_seconds=30,
            allow_execute=True,signed_guard=guard,signed_envelope=envelope,max_output_bytes=cap)

    def test_signed_native_dispatch_exact_snapshot_argv_and_real_no_model_process(self):
        self.prepare();guard,envelope=self.signed()
        result=self.signed_invoke(guard,envelope)
        self.assertEqual('completed',result['job']['state'])
        self.assertEqual('review',result['runner']['status'])
        self.assertTrue(result['policy']['source_tree_verified'])
        self.assertFalse(result['policy']['os_sandbox'])
        with closing(core.connect(self.db)) as c:
            from agenthq import runtime_manifest
            self.assertEqual(runtime_manifest.status(c,envelope['nonce'])['state'],'consumed')
            self.assertEqual(len(mission.snapshot(c,self.mid)['attempts']),1)

    def test_signed_confirmed_group_absence_finishes_after_real_worker_exit(self):
        # Portable positive counterpart to the genuine host group test above:
        # only fixture group absence is simulated. The direct child, binary
        # approval, stdout, exit observation, SQLite and checkpoint are real.
        from unittest.mock import patch
        self.prepare()
        guard,envelope=self.signed()
        with patch.object(os,'killpg',side_effect=ProcessLookupError()) as stop, \
             patch.object(os,'kill',side_effect=AssertionError('no direct PID fallback')):
            result=self.signed_invoke(guard,envelope)
            self.assertEqual(stop.call_count,1)
        self.assertEqual(result['job']['state'],'completed')
        self.assertEqual(result['runner']['status'],'review')
        self.assertEqual(result['budget']['state'],'settled')
        with closing(core.connect(self.db)) as c:
            attempt=mission.snapshot(c,self.mid)['attempts'][0]
            self.assertEqual(attempt['runtime']['exit_code'],0)
            self.assertIsNotNone(attempt['runtime']['ended_at'])
            self.assertNotEqual(attempt['checkpoint_sha'],self.sha)

    def test_signed_group_denial_fences_reconciliation_after_both_leases_expire(self):
        # Real finite worker/DB/approval, simulated denial: do not send or
        # retry a host signal. Direct exit is not proof of owned-group cleanup.
        from unittest.mock import patch
        from agenthq import runtime_manifest
        self.prepare()
        guard,envelope=self.signed()
        with patch.object(os,'killpg',side_effect=PermissionError()) as stop, \
             patch.object(os,'kill',side_effect=AssertionError('no direct PID fallback')):
            with self.assertRaisesRegex(runner.CleanupUncertain,'group_signal_denied'):
                self.signed_invoke(guard,envelope)
            self.assertEqual(stop.call_count,1)
        with closing(core.connect(self.db)) as c:
            job=durable_jobs.get_job(c,self.pid,self.scope,self.jid)
            aid=job['attempt_id']
            self.assertEqual(job['state'],'dispatched')
            reservation='durable-%s-%s'%(self.jid,job['generation'])
            scope=dict(org_id='local',project_id=self.pid,scope_token=self.scope,worker_id='worker-1')
            self.assertEqual(runtime_budget.status(c,scope,reservation)['state'],'started')
            self.assertEqual(runtime_manifest.status(c,envelope['nonce'])['state'],'consumed')
            snap=mission.snapshot(c,self.mid)
            self.assertEqual(len(snap['attempts']),1)
            self.assertEqual(snap['attempts'][0]['checkpoint_sha'],self.sha)
            kinds=[e['kind'] for e in snap['events']]
            self.assertEqual(kinds.count('runtime_cleanup_uncertain'),1)
            self.assertNotIn('runtime_stopped',kinds)
            self.assertIsNone(c.execute('SELECT ended_at FROM mission_runtime WHERE attempt_id=?',(aid,)).fetchone()[0])
            # An expired lease and an operator-provided evidence hash cannot
            # manufacture a missing runtime-exit receipt.
            c.execute('UPDATE durable_jobs SET lease_expires_at=0 WHERE id=?',(self.jid,))
            c.execute('UPDATE mission_attempts SET lease_expires_at=0 WHERE id=?',(aid,))
            c.commit()
            self.assertEqual(durable_jobs.recover(c,self.pid,self.scope),1)
            self.assertEqual(mission.expire_leases(c,self.mid),1)
            with self.assertRaisesRegex(ValueError,'Runtime exit unconfirmed'):
                durable_jobs.reconcile(c,self.jid,self.pid,self.scope,self.digest,job['generation'],
                    'close_terminal_attempt','a'*64,allow_reconcile=True)
            self.assertEqual(durable_jobs.get_job(c,self.pid,self.scope,self.jid)['state'],'uncertain')
            self.assertIsNone(durable_jobs.claim(c,self.pid,self.scope,'worker-2',allow_claim=True))
            with self.assertRaisesRegex(ValueError,'cleanup unconfirmed'):mission.requeue(c,self.tid)

    def test_signed_stdout_cap_stops_actual_owned_process(self):
        self.prepare();self.write_fake("print('x'*65536,flush=True)\ntime.sleep(30)\nPath('late').write_text('no')")
        guard,envelope=self.signed(cap=1024)
        result=self.signed_invoke(guard,envelope,cap=1024)
        self.assertEqual('blocked',result['job']['state'])
        self.assertEqual('settled',result['budget']['state'])
        with closing(core.connect(self.db)) as c:
            attempt=mission.get_attempt(c,result['job']['attempt_id'])
            self.assertFalse((Path(attempt['worktree'])/'late').exists())
            self.assertIsNotNone(c.execute('SELECT ended_at FROM mission_runtime WHERE attempt_id=?',(attempt['id'],)).fetchone()[0])

    def test_actual_signed_ttl_stops_owned_process_before_late_effect(self):
        self.prepare()
        # Exact script is reviewed before its envelope is issued. The
        # late marker is necessarily after the signed TTL, irrespective of
        # the time taken by the real claim/snapshot/executable preflight.
        self.write_fake("import signal\nsignal.signal(signal.SIGTERM,signal.SIG_IGN)\nPath('began').write_text('started')\ntime.sleep(6.15)\nPath('post-expiry').write_text('no')")
        guard,envelope=self.signed(ttl=6)
        result=self.signed_invoke(guard,envelope)
        self.assertEqual('interrupted',result['job']['state'],result)
        self.assertEqual('settled',result['budget']['state'])
        with closing(core.connect(self.db)) as c:
            a=mission.get_attempt(c,result['job']['attempt_id'])
            self.assertTrue((Path(a['worktree'])/'began').exists(),'approved synthetic process did not start')
            self.assertFalse((Path(a['worktree'])/'post-expiry').exists(),'owned process ran after signed TTL')
            observation=c.execute('SELECT ended_at,exit_code FROM mission_runtime WHERE attempt_id=?',(a['id'],)).fetchone()
            self.assertIsNotNone(observation[0]);self.assertEqual(observation[1],-9)
            self.assertLessEqual(observation[0],envelope['expires_at']+1.0)

    def test_bad_signed_envelope_never_claims_native_attempt_or_launches(self):
        self.prepare();guard,envelope=self.signed();envelope=dict(envelope,signature='0'*64)
        with self.assertRaises((ValueError,runner.RunnerError)):
            self.signed_invoke(guard,envelope)
        with closing(core.connect(self.db)) as c:
            self.assertEqual([],mission.snapshot(c,self.mid)['attempts'])
            self.assertEqual('queued',mission.get_task(c,self.tid)['status'])
        self.assertEqual([],list(self.trees.iterdir()))

    def test_audit_and_opt_in_notification_commit_with_actual_dispatch(self):
        from agenthq import audit_ledger as a, notification_outbox as n
        self.prepare()
        with closing(core.connect(self.db)) as c:
            spec=n.build_spec(c,self.pid,self.scope,'http://127.0.0.1:12345/agenthq-test-webhook',['job_finished'],n.signing_key_digest(bytes(range(32))))
            dig=n.spec_digest(spec);sub=n.register(c,spec,dig,scope_token=self.scope,allow_register=True)
            n.set_enabled(c,self.pid,self.scope,sub['id'],dig,sub['generation'],True,allow_change=True)
        self.invoke()
        with closing(core.connect(self.db)) as c:
            scope=dict(org_id='local',project_id=self.pid,scope_token=self.scope)
            page=a.export_page(c,scope)
            self.assertEqual({'job.claim','budget.reserve','job.dispatch','budget.start','job.settle','budget.settle'},
                             {e['event']['action'] for e in page['events']})
            deliveries=n.deliveries(c,self.pid,self.scope,sub['id'])
            self.assertEqual(1,len(deliveries))
            self.assertEqual('queued',deliveries[0]['state'])
            self.assertNotIn(self.scope,json.dumps(page))

    def test_scoped_p2_read_model_no_secret_or_data_from_other_projects(self):
        from agenthq import p2_status,remote_worker,server
        self.prepare();self.invoke()
        with closing(core.connect(self.db)) as c:
            other=core.register(c,str(self.base/'other'))
            token=other['scope_token']
            issued=remote_worker.issue_enrollment(c,self.pid,self.scope,'worker-monitor-fixture',runtime_id='local-fixture',toolchain_id='a'*64,capabilities=['snapshot.read'],allow_enroll=True)
            remote_worker.enroll(c,'worker-monitor-fixture',issued['enrollment_token'],runtime_id='local-fixture',toolchain_id='a'*64,capabilities=['snapshot.read'])
            response=server._apply_action(c,{'action':'p2_inspect','project_id':self.pid,'project_token':self.scope})
            self.assertEqual('completed',response['jobs'][0]['state'])
            self.assertEqual(1,response['workers']['active'])
            self.assertEqual(1,response['budget']['settled'])
            self.assertFalse(response['remote_execution_verified'])
            self.assertGreater(response['audit_recorded'],0)
            self.assertNotIn(self.scope,json.dumps(response));self.assertNotIn(issued['enrollment_token'],json.dumps(response))
            self.assertEqual([],p2_status.inspect(c,other['id'],token)['jobs'])
            with self.assertRaises(ValueError):p2_status.inspect(c,other['id'],self.scope)

    def test_explicit_cli_complete_requires_separate_proof_no_duplicate(self):
        self.prepare()
        actual=self.cmd('run',self.jid,'--reviewed-digest',self.digest,'--worker','worker-1','--worktree-root',self.trees,'--codex-bin',self.fake,'--timeout',15,'--allow-execute')
        self.assertEqual(actual['job']['state'],'completed')
        self.assertEqual(actual['runner']['status'],'review')
        self.assertEqual(actual['budget']['state'],'settled')
        self.assertIsNone(actual['budget']['actual_cost_usd_micros'])
        self.assertNotIn('lease_token',json.dumps(actual))
        again=self.invoke();self.assertIsNone(again['runner'])
        with closing(core.connect(self.db)) as c:
            self.assertEqual(len(mission.snapshot(c,self.mid)['attempts']),1)
            result=proof.verify_task(c,self.tid,allow_execute=True);self.assertEqual(result['status'],'verified')
        self.assertEqual(self.git('rev-parse','HEAD'),self.sha)
        self.assertFalse((self.repo/'result.txt').exists())

    def test_cancelled_unbound_job_is_not_launched_by_legacy_worker(self):
        initial=self.prepare()
        with closing(core.connect(self.db)) as c:
            j=durable_jobs.request_cancel(c,self.jid,self.pid,self.scope,self.digest,initial['generation'],allow_cancel=True)
            self.assertEqual('cancelled',j['state'])
            self.assertIsNone(mission.claim_next(c,self.mid,'legacy'))
            self.assertEqual('queued',mission.get_task(c,self.tid)['status'])
            self.assertEqual([],mission.snapshot(c,self.mid)['attempts'])

    def test_unknown_cost_under_cap_rolls_back_claim_and_does_not_run(self):
        self.prepare()
        scope=dict(org_id='local',project_id=self.pid,scope_token=self.scope,worker_id='worker-1')
        with closing(core.connect(self.db)) as c:
            runtime_budget.bind_project(c,scope)
            runtime_budget.configure(c,scope,'project',{'max_cost_usd_micros':1000})
        with self.assertRaises(ValueError):self.invoke()
        with closing(core.connect(self.db)) as c:
            self.assertEqual(durable_jobs.get_job(c,self.pid,self.scope,self.jid)['state'],'queued')
            self.assertEqual(mission.get_task(c,self.tid)['status'],'queued')
            self.assertEqual(mission.snapshot(c,self.mid)['attempts'],[])
        self.assertFalse(self.trees.exists())

    def test_actual_owned_process_cancellation_and_budget_release(self):
        self.prepare();self.write_fake("Path('partial').write_text('started')\ntime.sleep(30)\nPath('late').write_text('no')")
        with ThreadPoolExecutor(1) as pool:
            future=pool.submit(self.invoke,20,4)
            start=time.monotonic()
            while time.monotonic()-start<10:
                with closing(core.connect(self.db)) as c:
                    j=durable_jobs.get_job(c,self.pid,self.scope,self.jid)
                    if j['attempt_id'] and c.execute('SELECT 1 FROM mission_runtime WHERE attempt_id=?',(j['attempt_id'],)).fetchone():
                        durable_jobs.request_cancel(c,self.jid,self.pid,self.scope,self.digest,j['generation'],allow_cancel=True);break
                time.sleep(.05)
            else:self.fail('never observed synthetic worker')
            result=future.result(timeout=12)
        self.assertEqual(result['job']['state'],'interrupted')
        self.assertEqual(result['budget']['state'],'settled')
        with closing(core.connect(self.db)) as c:
            a=mission.get_attempt(c,result['job']['attempt_id'])
            self.assertFalse((Path(a['worktree'])/'late').exists())
            self.assertIsNotNone(c.execute('SELECT ended_at FROM mission_runtime WHERE attempt_id=?',(a['id'],)).fetchone()[0])

if __name__=='__main__':unittest.main()
