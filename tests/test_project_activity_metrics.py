"""Actual scoped SQLite and owned synthetic subprocesses; no provider/network."""
import contextlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from agenthq import core, mission, run_monitor, project_activity_metrics as metrics
from agenthq.workbench import Conflict

BASE = 1767225600  # deliberately explicit synthetic UTC clock


class ProjectActivityMetrics(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(prefix='agenthq-activity-fixture-'); self.addCleanup(temp.cleanup)
        self.root=Path(temp.name).resolve(); self.db=str(self.root/'fixture.db')
        self.conn=core.connect(self.db);self.addCleanup(self.conn.close)
        self.a=self.project('repo-alpha');self.b=self.project('repo-beta')
        self.pid,self.token=self.a['id'],self.a['scope_token']
        with patch.object(time,'time',return_value=BASE-100):
            self.mid=mission.create_mission(self.conn,self.pid,'Synthetic scoped mission')['id']

    def project(self,name):
        path=self.root/name;path.mkdir();return core.register(self.conn,str(path))

    def task(self,name,mid=None):
        with patch.object(time,'time',return_value=BASE-50):
            return mission.add_task(self.conn,mid or self.mid,name,body='PRIVATE-PROMPT-FIXTURE',checks=[{'argv':['private-fixture-command']}])['id']

    def claim(self,tid,when=0,owner='same-label',lease=120,mid=None):
        with patch.object(time,'time',return_value=BASE+when):
            return mission.claim_next(self.conn,mid or self.mid,owner,task_id=tid,lease_seconds=lease)

    def observed(self,job,start=0):
        with patch.object(time,'time',return_value=BASE+start):
            o=run_monitor.Observation(self.conn,job);o.start();return o

    def ping(self,o,when):
        with patch.object(time,'time',return_value=BASE+when):o.ping()

    def stop(self,o,when,finish=None):
        with patch.object(time,'time',return_value=BASE+when):
            o.stopped(0 if finish!='failed' else 1)
            if finish:mission.finish_attempt(self.conn,o.job['task_id'],o.job['lease_token'],finish)

    def report(self,start=-10,end=100,now=100,project=None):
        p=project or self.a
        return metrics.report(self.conn,p['id'],p['scope_token'],start_utc=BASE+start,end_utc=BASE+end,now=BASE+now)

    def test_exact_period_overlap_retry_and_unknown_end(self):
        ta,tb,tc=[self.task(x) for x in ('A','B','adjacent')]
        a=self.observed(self.claim(ta),0)
        b=self.observed(self.claim(tb,10),10)
        self.ping(a,15);self.stop(a,20,'failed');self.ping(b,25);self.stop(b,30,'failed')
        c=self.observed(self.claim(tc,30),30);self.stop(c,31,'failed')
        with patch.object(time,'time',return_value=BASE+31):mission.requeue(self.conn,ta)
        retry=self.observed(self.claim(ta,31),31);self.ping(retry,35)
        out=self.report(start=5,end=25,now=40);tim=out['time']
        self.assertEqual((tim['completed_agent_seconds'],tim['completed_wall_seconds'],tim['completed_peak_concurrency'],tim['completed_mean_concurrency']), (30,20,2,1.5))
        self.assertEqual(tim['completed_intervals_in_window'],2)
        self.assertEqual(tim['claims_in_window'],1);self.assertEqual(tim['retry_claims_in_window'],0)
        self.assertEqual(tim['completed_coverage'],{'completed_runtime_attempts':3,'open_runtime_attempts':1,'unobserved_runtime_attempts':0,'invalid_runtime_attempts':0,'denominator_all_scope_attempts':4,'claims_in_window_with_confirmed_runtime_end':1,'claims_in_window_without_confirmed_runtime_end':0})
        adjacent=self.report(start=20,end=31,now=40)['time'];self.assertEqual((adjacent['completed_agent_seconds'],adjacent['completed_wall_seconds'],adjacent['completed_peak_concurrency']),(11,11,1))
        follow=self.report(start=31,end=60,now=40);self.assertTrue(follow['window']['future_end_clipped']);self.assertEqual(follow['window']['duration_seconds'],9)
        tim=follow['time'];self.assertIsNone(tim['completed_agent_seconds']);self.assertIsNone(tim['completed_peak_concurrency']);self.assertEqual(tim['open_observed_lower_bound']['agent_seconds'],4)
        self.assertEqual((tim['claims_in_window'],tim['retry_claims_in_window'],tim['observed_retry_runtime_starts_in_window']),(1,1,1))
        self.assertFalse(follow['coverage']['time_complete_for_all_attempts'])
        # Stock state is the same at actual observation time, irrespective of period.
        self.assertEqual(follow['live']['attempt_state_counts'],out['live']['attempt_state_counts'])

    def test_duplicate_labels_current_claim_liveness_cancel_expired_unknown(self):
        tasks={name:self.task(name) for name in ('active','stopping','manual','stale','expired','ended','invalid','unknown')}
        claims={name:self.claim(tid,lease=5 if name=='expired' else 120) for name,tid in tasks.items()}
        obs={name:self.observed(claims[name]) for name in ('active','stopping','stale','expired','ended','invalid')}
        for name in ('active','stopping','expired'):self.ping(obs[name],9)
        self.stop(obs['ended'],2)
        with patch.object(time,'time',return_value=BASE+9):run_monitor.request_cancel(self.conn,tasks['stopping'],claims['stopping']['attempt_id'])
        self.conn.execute('UPDATE mission_runtime SET last_ping_at=? WHERE attempt_id=?',(BASE+20,claims['invalid']['attempt_id']))
        self.conn.execute('UPDATE mission_attempts SET lease_digest=NULL,lease_expires_at=NULL WHERE id=?',(claims['unknown']['attempt_id'],));self.conn.commit()
        report=self.report(now=10,end=10);live=report['live'];by={r['task_id']:r for r in live['attempts']}
        expected={'active':'active','stopping':'stopping','manual':'unobserved','stale':'stale','expired':'expired-recent',
                  'ended':'ended','invalid':'invalid-observation','unknown':'lease-unknown-unobserved'}
        for name,state in expected.items():self.assertEqual(by[tasks[name]]['state'],state,name)
        self.assertEqual(live['active_managed_attempts'],2);self.assertEqual(live['valid_claims'],6)
        self.assertEqual(by[tasks['active']]['owner_label'],by[tasks['stopping']]['owner_label'])
        self.assertNotEqual(by[tasks['active']]['attempt_key'],by[tasks['stopping']]['attempt_key']);self.assertIsNone(live['unique_human_or_agent_count'])
        self.assertEqual(report['time']['completed_coverage']['invalid_runtime_attempts'],1)
        text=json.dumps(report)
        for secret in (self.token,'PRIVATE-PROMPT-FIXTURE','private-fixture-command',claims['active']['lease_token'],obs['active'].handle,str(self.root)):
            self.assertNotIn(secret,text)

    def test_unpaired_exit_metadata_not_confirmed_runtime(self):
        jobs=[self.claim(self.task(name)) for name in ('missing-exit','missing-end','valid-zero')]
        observations=[self.observed(job) for job in jobs]
        with self.conn:
            self.conn.execute('UPDATE mission_runtime SET ended_at=? WHERE attempt_id=?',(BASE+10,jobs[0]['attempt_id']))
            self.conn.execute('UPDATE mission_runtime SET exit_code=0 WHERE attempt_id=?',(jobs[1]['attempt_id'],))
        # An actual zero-length completed interval remains known zero.
        self.stop(observations[2],0)
        data=self.report(now=11,end=11)
        by={r['attempt_id']:r['state'] for r in data['live']['attempts']}
        self.assertEqual(by[jobs[0]['attempt_id']],'invalid-observation')
        self.assertEqual(by[jobs[1]['attempt_id']],'invalid-observation')
        self.assertEqual(data['time']['completed_agent_seconds'],0)
        self.assertEqual(data['time']['completed_intervals_in_window'],1)
        self.assertEqual(data['time']['completed_coverage']['invalid_runtime_attempts'],2)

    def test_real_owned_children_concurrent_then_confirmed_exit(self):
        tasks=[self.task('child '+str(i)) for i in range(2)]
        children=[];observations=[]
        try:
            for tid in tasks:
                job=mission.claim_next(self.conn,self.mid,'same-local-label',task_id=tid,lease_seconds=60)
                child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(20)'],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                children.append(child);o=run_monitor.Observation(self.conn,job);o.start();observations.append(o)
            for child,o in zip(children,observations):
                with self.assertRaises(subprocess.TimeoutExpired):child.wait(timeout=.03)
                o.ping()
            active=metrics.report(self.conn,self.pid,self.token)
            self.assertEqual(active['live']['active_managed_attempts'],2);self.assertIsNone(active['time']['completed_agent_seconds'])
            for child,o in zip(children,observations):
                child.terminate();code=child.wait(timeout=5);o.stopped(code)
                mission.finish_attempt(self.conn,o.job['task_id'],o.job['lease_token'],'failed')
            finished=metrics.report(self.conn,self.pid,self.token)
            t=finished['time'];self.assertEqual(finished['live']['active_managed_attempts'],0)
            self.assertEqual(t['completed_intervals_in_window'],2);self.assertEqual(t['completed_peak_concurrency'],2)
            self.assertGreater(t['completed_agent_seconds'],t['completed_wall_seconds']);self.assertTrue(finished['coverage']['time_complete_for_all_attempts'])
        finally:
            for child in children:
                if child.poll() is None:child.kill();child.wait(timeout=5)

    def test_historical_runtime_orphan_not_hidden_by_retry(self):
        tid=self.task('Retry')
        old=self.observed(self.claim(tid,lease=5),0);self.ping(old,8)
        # Current lifecycle must refuse retries while cleanup is uncertain.
        with patch.object(time,'time',return_value=BASE+8):
            self.assertIsNone(mission.claim_next(self.conn,self.mid,'replacement',task_id=tid))
            with self.assertRaisesRegex(ValueError, 'cleanup unconfirmed'):
                mission.requeue(self.conn,tid)
        # Historical stores from before the cleanup fence may already contain
        # both attempts. Build that legacy *fixture only*, then restore the real
        # fence before reporting; metrics must not hide the recorded orphan.
        with patch.object(mission,'_cleanup_uncertain',return_value=False):
            with patch.object(time,'time',return_value=BASE+8):
                mission.requeue(self.conn,tid)
            new=self.observed(self.claim(tid,9),9)
        self.ping(new,10)
        live=self.report(now=10,end=10)['live'];self.assertEqual(live['active_managed_attempts'],1)
        self.assertEqual(live['attempt_state_counts']['orphan-recent'],1);self.assertEqual(live['current_attempts'],1)
        self.assertEqual(len(live['attempts']),2);self.assertEqual(len({r['attempt_key'] for r in live['attempts']}),2)

    def test_scope_readonly_rebind_and_legacy_never_inferred(self):
        task=self.task('Scoped');o=self.observed(self.claim(task));self.ping(o,1)
        with patch.object(time,'time',return_value=BASE-60):mid=mission.create_mission(self.conn,self.b['id'],'Other project')['id']
        other=self.task('Other',mid);self.observed(self.claim(other,mid=mid))
        # Historical legacy row deliberately lacks immutable creation binding.
        legacy=self.conn.execute('INSERT INTO missions(project_id,title,created_at) VALUES(?,?,?)',(self.pid,'Legacy unknown registration',BASE-80)).lastrowid;self.conn.commit()
        self.observed(self.claim(self.task('Legacy',legacy),mid=legacy))
        before=self.conn.total_changes;out=self.report(now=2,end=2);self.assertEqual(self.conn.total_changes,before);self.assertFalse(self.conn.in_transaction)
        self.assertEqual(out['coverage']['scope_attempts'],1);self.assertEqual(out['coverage']['bound_missions'],1)
        self.assertEqual(self.report(project=self.b,now=2,end=2)['coverage']['scope_attempts'],1)
        with self.assertRaises(Conflict):metrics.report(self.conn,self.pid,self.b['scope_token'])
        self.conn.execute('BEGIN');metrics.report(self.conn,self.pid,self.token);self.assertTrue(self.conn.in_transaction);self.conn.rollback()
        path=self.root/'rebound';path.mkdir();self.conn.execute('UPDATE projects SET path=? WHERE id=?',(str(path),self.pid));self.conn.commit()
        new=self.conn.execute('SELECT scope_token FROM projects WHERE id=?',(self.pid,)).fetchone()[0]
        self.assertNotEqual(new,self.token)
        with self.assertRaises(Conflict):self.report(now=2,end=2)
        fresh=metrics.report(self.conn,self.pid,new);self.assertEqual(fresh['coverage']['scope_attempts'],0);self.assertEqual(fresh['live']['active_managed_attempts'],0)
        self.assertIsNone(fresh['time']['completed_agent_seconds'])

    def test_remote_enrollment_contacts_reservation_not_process(self):
        # Reuse actual reviewed snapshot/approval/queue fixture, all local.
        from test_remote_worker import RemoteWorkerTests
        f=RemoteWorkerTests('test_exact_verified_snapshot_and_signed_delivery_no_effect_authority');f.setUp();self.addCleanup(f.doCleanups)
        worker=f.enroll();pending=f.issue('pending-worker')
        def report(now=None):return metrics.report(f.conn,f.pid,f.scope,now=now)
        initial=report();self.assertEqual(initial['live']['remote_workers']['state_counts']['unobserved'],2)
        self.assertEqual(initial['live']['active_managed_attempts'],0)
        from agenthq import remote_worker as rw
        rw.heartbeat_worker(f.conn,worker['worker_id'],worker['credential']);idle=report();self.assertEqual(idle['live']['remote_workers']['state_counts']['idle'],1)
        f.offer(worker);delivery=f.pull(worker);waiting=report();remote=waiting['live']['remote_workers'];queue=waiting['live']['durable_jobs']
        self.assertEqual(remote['state_counts']['waiting'],1);self.assertIsNone(remote['active_processes']);self.assertFalse(remote['external_execution_observed'])
        self.assertEqual(queue['state_counts']['leased'],1);self.assertEqual(queue['valid_reservations'],1)
        self.assertEqual(waiting['live']['active_managed_attempts'],0);self.assertEqual(waiting['coverage']['scope_attempts'],0)
        text=json.dumps(waiting)
        for secret in (worker['credential'],pending['enrollment_token'],delivery['signature'],f.scope,str(f.root)):
            self.assertNotIn(secret,text)
        stale=report(now=time.time()+metrics.REMOTE_CONTACT_FRESH_SECONDS+1)
        self.assertEqual(stale['live']['remote_workers']['state_counts']['stale'],1)
        rw.revoke(f.conn,f.pid,f.scope,worker['worker_id'],actor='fixture-owner',allow_revoke=True)
        self.assertEqual(report()['live']['remote_workers']['state_counts']['offline'],1)

    def test_durable_exact_bound_attempt_not_double_counted_and_fence_lost(self):
        from test_durable_jobs import DurableJobs
        f=DurableJobs('test_atomic_native_binding_rollback_and_terminal_receipt');f.setUp();self.addCleanup(f.doCleanups)
        j=f.claim(job_id=f.submit()['id']);job=f.bind(j)
        child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(20)'],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        try:
            o=run_monitor.Observation(f.conn,job);o.start()
            with self.assertRaises(subprocess.TimeoutExpired):child.wait(timeout=.03)
            o.ping()
            good=metrics.report(f.conn,f.pid,f.scope)
            self.assertEqual(good['live']['active_managed_attempts'],1)
            self.assertEqual(good['live']['durable_jobs']['valid_reservations'],1)
            self.assertTrue(good['live']['attempts'][0]['durable_fence_current'])
            f.conn.execute('UPDATE durable_jobs SET lease_expires_at=? WHERE id=?',(time.time()-1,j['id']));f.conn.commit()
            lost=metrics.report(f.conn,f.pid,f.scope)
            self.assertEqual(lost['live']['active_managed_attempts'],0);self.assertEqual(lost['live']['valid_claims'],1)
            self.assertEqual(lost['live']['attempts'][0]['state'],'fence-lost-recent')
            self.assertEqual(lost['live']['durable_jobs']['valid_reservations'],0)
            # An inconsistent cross-task/attempt link is never emitted as
            # another project/attempt identity (synthetic corruption fixture).
            f.conn.execute('UPDATE durable_jobs SET attempt_id=? WHERE id=?',(job['attempt_id']+1000,j['id']));f.conn.commit()
            with self.assertRaisesRegex(metrics.ActivityMetricsError,'durable_job_scope_link_invalid'):
                metrics.report(f.conn,f.pid,f.scope)
        finally:
            if child.poll() is None:child.kill();child.wait(timeout=5)

    def test_local_timezone_dst_and_invalid_periods(self):
        try:metrics.local_date_window('2025-03-09','2025-03-10','America/New_York')
        except metrics.ActivityMetricsError as exc:
            if str(exc)=='timezone_unavailable_on_host':self.skipTest('Host IANA zone data unavailable')
            raise
        a=metrics.local_date_window('2025-03-09','2025-03-10','America/New_York')
        b=metrics.local_date_window('2025-11-02','2025-11-03','America/New_York')
        self.assertEqual(a['end_utc']-a['start_utc'],23*3600);self.assertEqual(b['end_utc']-b['start_utc'],25*3600)
        out=metrics.report(self.conn,self.pid,self.token,**a,now=BASE)
        self.assertEqual(out['window']['duration_seconds'],23*3600);self.assertTrue(out['window']['start_local'].endswith('-05:00'));self.assertTrue(out['window']['end_local'].endswith('-04:00'))
        for args in ({'timezone_name':'../../private'}, {'start_utc':True}, {'start_utc':BASE+1,'now':BASE}, {'end_utc':BASE-1,'start_utc':BASE}):
            with self.assertRaises(metrics.ActivityMetricsError):metrics.report(self.conn,self.pid,self.token,**args)

    def test_detail_cap_never_truncates_counts(self):
        for n in range(metrics.MAX_DETAILS+5):self.claim(self.task('Manual '+str(n)))
        out=self.report(now=1,end=1);live=out['live']
        self.assertEqual(live['valid_claims'],metrics.MAX_DETAILS+5);self.assertEqual(live['attempt_state_counts']['unobserved'],metrics.MAX_DETAILS+5)
        self.assertEqual(len(live['attempts']),metrics.MAX_DETAILS);self.assertTrue(live['details_truncated'])
        self.assertEqual(out['time']['completed_coverage']['unobserved_runtime_attempts'],metrics.MAX_DETAILS+5)
        self.assertIsNone(out['time']['completed_agent_seconds'])

if __name__=='__main__':unittest.main()
