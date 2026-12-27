"""Synthetic local ledger and queue transaction tests. No credentials/model calls."""
import os
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor

from agenthq import core, runtime_budget as b


class BudgetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = os.path.join(self.temp.name, 'hq.db')
        self.db = core.connect(self.path)
        self.addCleanup(self.db.close)
        self.s = self.project('one')
        self.s2 = self.project('two', worker='worker-2')
        self.s3 = self.project('three', org='other')
        b.bind_project(self.db, self.s)
        b.bind_project(self.db, self.s2)
        b.bind_project(self.db, self.s3)

    def project(self, slug, worker='worker-1', org='local'):
        pid = self.db.execute('INSERT INTO projects(slug,name) VALUES(?,?)', (slug,slug)).lastrowid
        self.db.commit()
        token = self.db.execute('SELECT scope_token FROM projects WHERE id=?',(pid,)).fetchone()[0]
        return {'org_id':org,'project_id':pid,'scope_token':token,'worker_id':worker}

    @staticmethod
    def req(job=1, generation=1, duration=20, mode='local_no_api', cost=None, **extra):
        return dict({'job_id':job,'lease_generation':generation,'reviewed_digest':'a'*64,
                     'duration_seconds':duration,'billing_mode':mode,'estimated_cost_usd_micros':cost}, **extra)

    @staticmethod
    def receipt(char='b', cost=20, source='provider_reported', provider='openai'):
        return {'provider':provider,'receipt_sha256':char*64,'source':source,'cost_usd_micros':cost}

    def reserve(self, rid='res-1', request=None, scope=None, now=100):
        return b.reserve(self.db,scope or self.s,rid,self.req() if request is None else request,now=now)

    def start(self,rid='res-1',scope=None,now=101,digest='a'*64):
        return b.mark_started(self.db,scope or self.s,rid,digest,now=now)

    def settle(self,rid='res-1',scope=None,now=105,outcome='completed',receipt=None):
        return b.settle(self.db,scope or self.s,rid,outcome,receipt=receipt,now=now)

    def total(self, level='org', scope=None):
        return b.summary(self.db,scope or self.s)['levels'][level]

    def test_exact_dispatch_fence_replay_and_unknown_cost(self):
        first=self.reserve()
        self.assertEqual(first['deadline'],120)
        self.assertFalse(first['replayed'])
        self.assertTrue(self.reserve()['replayed'])
        self.assertEqual(self.total()['active_reservations'],1)
        self.assertIsNone(self.total()['observed_cost_usd_micros'])
        with self.assertRaisesRegex(b.BudgetDenied,'already bound'):
            self.reserve(request=self.req(duration=21))
        with self.assertRaisesRegex(b.BudgetDenied,'already has'):
            self.reserve('another-id')
        with self.assertRaisesRegex(b.BudgetDenied,'reviewed action'):
            self.start(digest='b'*64)
        self.assertTrue(self.start()['dispatch_permitted'])
        self.assertEqual(self.start(now=102)['remaining_seconds'],18)
        self.assertFalse(self.start(now=102)['dispatch_permitted'])
        result=self.settle()
        self.assertEqual(result['state'],'settled')
        self.assertIsNone(result['actual_cost_usd_micros'])
        self.assertFalse(result['authenticated_billing'])
        self.assertTrue(self.settle(now=106)['replayed'])
        self.assertEqual(self.total()['active_reservations'],0)
        self.assertEqual(self.reserve()['state'],'settled')  # durable tombstone
        self.assertFalse(self.start(now=107)['dispatch_permitted'])

    def test_org_project_worker_caps_and_other_org(self):
        b.configure(self.db,self.s,'org',{'max_concurrent':2})
        b.configure(self.db,self.s,'project',{'max_concurrent':1})
        self.reserve()
        same_project_worker=dict(self.s,worker_id='different')
        with self.assertRaisesRegex(b.BudgetDenied,'project concurrency'):
            self.reserve('rp',self.req(job=2),same_project_worker)
        same_worker_project=dict(self.s2,worker_id=self.s['worker_id'])
        with self.assertRaisesRegex(b.BudgetDenied,'worker concurrency'):
            self.reserve('rw',self.req(job=3),same_worker_project)
        self.reserve('other-project',self.req(job=2),self.s2)
        with self.assertRaisesRegex(b.BudgetDenied,'org concurrency'):
            self.reserve('too-many',self.req(job=4),same_project_worker)
        self.reserve('other-org',self.req(job=1),self.s3)
        self.assertEqual(self.total()['active_reservations'],2)
        self.assertEqual(self.total(scope=self.s3)['active_reservations'],1)
        self.assertEqual(self.total('project')['active_reservations'],1)
        self.assertEqual(self.total('worker')['active_reservations'],1)

    def test_expired_unstarted_and_started_remain_until_observed_stop(self):
        b.configure(self.db,self.s,'org',{'max_concurrent':1})
        self.reserve(request=self.req(duration=5))
        with self.assertRaisesRegex(b.BudgetDenied,'deadline'):
            self.start(now=105)
        self.assertEqual(b.expire(self.db,now=105),[])
        self.assertEqual(b.status(self.db,self.s,'res-1',now=105)['state'],'expired_unstarted')
        self.reserve('res-2',self.req(job=2,duration=5),now=105)
        self.start('res-2',now=106)
        self.assertEqual(b.expire(self.db,now=111)[0]['reservation_id'],'res-2')
        self.assertTrue(b.status(self.db,self.s,'res-2',now=111)['stop_required'])
        with self.assertRaisesRegex(b.BudgetDenied,'org concurrency'):
            self.reserve('res-3',self.req(job=3),self.s2,now=111)
        cancelled=b.cancel(self.db,self.s,'res-2',now=112)
        self.assertEqual(cancelled['state'],'stopping')
        self.assertTrue(cancelled['stop_required'])
        # Connection close/reopen is not proof of process stop.
        reopened=core.connect(self.path)
        self.addCleanup(reopened.close)
        self.assertTrue(b.expire(reopened,now=113)[0]['stop_required'])
        with self.assertRaisesRegex(b.BudgetDenied,'org concurrency'):
            b.reserve(reopened,self.s2,'res-3',self.req(job=3),now=113)
        b.settle(reopened,self.s,'res-2','timed_out',now=114)
        b.reserve(reopened,self.s2,'res-3',self.req(job=3),now=115)
        self.assertEqual(self.total()['active_reservations'],1)

    def test_unstarted_cancel_is_terminal_no_late_dispatch(self):
        self.reserve()
        result=b.cancel(self.db,self.s,'res-1',now=101)
        self.assertEqual(result['state'],'cancelled_unstarted')
        self.assertEqual(result['outcome'],'cancelled')
        self.assertEqual(self.total()['active_reservations'],0)
        self.assertFalse(self.start(now=102)['dispatch_permitted'])
        with self.assertRaisesRegex(b.BudgetDenied,'dispatched'):
            self.settle()
        self.assertEqual(self.reserve()['state'],'cancelled_unstarted')

    def test_time_cap_change_before_dispatch_and_clock_regression(self):
        self.reserve()
        b.configure(self.db,self.s,'org',{'max_duration_seconds':10})
        with self.assertRaisesRegex(b.BudgetDenied,'time cap'):
            self.start()
        b.configure(self.db,self.s,'org',{'max_duration_seconds':20})
        with self.assertRaisesRegex(b.BudgetDenied,'clock regressed'):
            self.start(now=99)
        self.assertTrue(self.start()['dispatch_permitted'])
        self.assertTrue(b.status(self.db,self.s,'res-1',now=100)['stop_required'])
        self.assertTrue(b.expire(self.db,now=100)[0]['stop_required'])

    def test_metered_known_cost_receipt_late_and_conservative_unknown(self):
        b.configure(self.db,self.s,'org',{'max_cost_usd_micros':100})
        for mode in ('metered_api','subscription','unknown'):
            with self.assertRaisesRegex(b.BudgetDenied,'unknown cost'):
                self.reserve('unknown',self.req(mode=mode))
        self.reserve(request=self.req(mode='metered_api',cost=70))
        self.start()
        with self.assertRaisesRegex(b.BudgetDenied,'budget exposure'):
            self.reserve('res-2',self.req(job=2,mode='metered_api',cost=31),self.s2)
        self.assertEqual(self.total()['estimated_exposure_usd_micros'],70)
        self.assertIsNone(self.total()['observed_cost_usd_micros'])
        self.settle()
        self.assertEqual(self.total()['unknown_cost_reservations'],1)
        self.assertEqual(self.total()['estimated_exposure_usd_micros'],70)
        self.assertIsNone(self.total()['remaining_admission_usd_micros'])
        with self.assertRaisesRegex(b.BudgetDenied,'unknown cost'):
            self.reserve('res-2',self.req(job=2,mode='metered_api',cost=30),self.s2,now=106)
        receipt=self.receipt(cost=60)
        self.assertFalse(self.settle(now=107,receipt=receipt)['replayed'])
        self.assertTrue(self.settle(now=108,receipt=receipt)['replayed'])
        total=self.total()
        self.assertEqual((total['observed_cost_usd_micros'],total['estimated_exposure_usd_micros'],
                         total['unknown_cost_reservations'],total['remaining_admission_usd_micros']), (60,0,0,40))
        self.assertEqual(total['provider_reported_observations'],1)
        self.assertEqual(total['operator_imported_observations'],0)
        self.reserve('res-2',self.req(job=2,mode='metered_api',cost=40),self.s2,now=109)
        self.start('res-2',self.s2,now=110)
        with self.assertRaisesRegex(b.BudgetDenied,'another reservation'):
            self.settle('res-2',self.s2,now=111,receipt=receipt)
        self.settle('res-2',self.s2,now=112,receipt=self.receipt('c',50,'operator_imported'))
        total=self.total()
        self.assertEqual(total['observed_cost_usd_micros'],110)
        self.assertEqual(total['remaining_admission_usd_micros'],-10)
        self.assertEqual(total['operator_imported_observations'],1)
        self.assertEqual(total['provider_reported_cost_usd_micros'],60)
        self.assertEqual(total['operator_imported_cost_usd_micros'],50)
        self.assertFalse(b.summary(self.db,self.s)['provider_hard_spend_enforced'])
        with self.assertRaisesRegex(b.BudgetDenied,'budget exposure'):
            self.reserve('res-3',self.req(job=3,mode='metered_api',cost=1),now=113)

    def test_receipt_replay_changed_source_and_amount_rejected_known_zero(self):
        self.reserve(request=self.req(mode='metered_api',cost=1))
        self.start()
        receipt=self.receipt(cost=0)
        self.settle(receipt=receipt)
        self.assertEqual(self.total()['observed_cost_usd_micros'],0)
        self.assertEqual(self.total()['observations'],1)
        for changed in (dict(receipt,cost_usd_micros=1),dict(receipt,source='operator_imported'),
                        dict(receipt,receipt_sha256='c'*64)):
            with self.assertRaisesRegex(b.BudgetDenied,'receipt already fixed'):
                self.settle(now=106,receipt=changed)
        with self.assertRaisesRegex(b.BudgetDenied,'outcome already fixed'):
            self.settle(now=106,outcome='failed')
        self.assertEqual(self.total()['observed_cost_usd_micros'],0)

    def test_scoped_receipts_and_prior_generation_fence(self):
        self.reserve()
        self.start()
        for spoof in (dict(self.s,worker_id='worker-2'),dict(self.s,org_id='other'),self.s2):
            with self.assertRaises((ValueError,RuntimeError)):
                self.settle(scope=spoof)
        new_worker=dict(self.s,worker_id='worker-2')
        with self.assertRaisesRegex(b.BudgetDenied,'previous job generation'):
            self.reserve('retry',self.req(generation=2),new_worker,now=121)
        self.settle(now=122,outcome='timed_out')
        self.reserve('retry',self.req(generation=2),new_worker,now=123)
        b.cancel(self.db,new_worker,'retry',now=124)
        with self.assertRaisesRegex(b.BudgetDenied,'already has a reservation'):
            self.reserve('older',self.req(job=1,generation=1),new_worker,now=125)
        self.reserve('new-job-first-gen2',self.req(job=8,generation=2),new_worker,now=126)
        b.cancel(self.db,new_worker,'new-job-first-gen2',now=127)
        with self.assertRaisesRegex(b.BudgetDenied,'stale job lease'):
            self.reserve('new-job-stale-gen1',self.req(job=8,generation=1),new_worker,now=128)
        # The same immutable registration may not be rebound into a different org.
        with self.assertRaisesRegex(b.BudgetDenied,'another organization'):
            b.bind_project(self.db,dict(self.s,org_id='other'))

    def test_project_id_reuse_does_not_unlock_old_worker_or_receipt(self):
        self.reserve(request=self.req(mode='metered_api',cost=12))
        self.start()
        old_id=self.s['project_id']
        self.db.execute('DELETE FROM projects WHERE id=?',(old_id,))
        self.db.execute('INSERT INTO projects(id,slug,name) VALUES(?,?,?)',(old_id,'replacement','Replacement'))
        replacement=dict(self.s,scope_token=self.db.execute('SELECT scope_token FROM projects WHERE id=?',(old_id,)).fetchone()[0])
        self.db.commit()
        b.bind_project(self.db,replacement)
        with self.assertRaisesRegex(b.BudgetDenied,'outside exact scope'):
            self.settle(scope=replacement)
        with self.assertRaisesRegex(b.BudgetDenied,'worker concurrency'):
            self.reserve('new-registration',self.req(job=2),replacement)
        self.settle(receipt=self.receipt(cost=18))  # trusted old executor may settle exact history
        self.reserve('new-registration',self.req(job=2),replacement,now=106)
        self.assertEqual(self.total(scope=replacement)['observed_cost_usd_micros'],18)
        self.assertIsNone(self.total('project',replacement)['observed_cost_usd_micros'])
        self.assertEqual(self.total(scope=replacement)['active_reservations'],1)

    def test_config_preserves_caps_and_unknown_costs_before_new_cap(self):
        b.configure(self.db,self.s,'worker',{'max_concurrent':0})
        b.configure(self.db,self.s,'worker',{'max_cost_usd_micros':100})
        self.assertEqual(self.total('worker')['limits']['max_concurrent'],0)
        with self.assertRaisesRegex(b.BudgetDenied,'worker concurrency'):
            self.reserve()
        b.configure(self.db,self.s,'worker',{'max_concurrent':1,'max_cost_usd_micros':None})
        self.reserve(request=self.req(mode='unknown'))
        self.start()
        self.settle()
        self.assertEqual(self.total()['unknown_cost_reservations'],1)
        self.assertIsNone(self.total()['observed_cost_usd_micros'])
        b.configure(self.db,self.s,'org',{'max_cost_usd_micros':100})
        with self.assertRaisesRegex(b.BudgetDenied,'unknown cost'):
            self.reserve('next',self.req(job=2,mode='metered_api',cost=1),now=106)
        # Late explicit known zero is not inferred zero from missing usage.
        self.settle(now=107,receipt=self.receipt(cost=0))
        self.reserve('next',self.req(job=2,mode='metered_api',cost=1),now=108)

    def test_receipt_malformed_overflow_no_deduction(self):
        self.reserve(request=self.req(mode='metered_api',cost=10))
        self.start()
        for invalid in (dict(self.receipt(),cost_usd_micros=True),dict(self.receipt(),cost_usd_micros=10**12+1),
                        dict(self.receipt(),provider='OPENAI'),dict(self.receipt(),source='derived_estimate')):
            with self.assertRaisesRegex(b.BudgetDenied,'exact cost receipt'):
                self.settle(receipt=invalid)
        self.assertEqual(self.total()['active_reservations'],1)
        self.assertIsNone(self.total()['observed_cost_usd_micros'])
        self.settle(receipt=self.receipt(cost=7))
        self.assertEqual(self.total()['observed_cost_usd_micros'],7)

    def test_overflow_and_advisory_resources_rejected_hard_limits(self):
        for amount in (True,0,-1,2**63,10**12+1,0.5):
            with self.assertRaises(b.BudgetDenied):
                self.reserve(request=self.req(mode='metered_api',cost=amount))
        for invalid in (True,0,86401,float('inf')):
            with self.assertRaises(b.BudgetDenied):
                self.reserve(request=self.req(duration=invalid))
        for resource in ('max_cpu_millis','max_memory_bytes'):
            with self.assertRaisesRegex(b.BudgetDenied,'hard CPU/memory'):
                b.configure(self.db,self.s,'worker',{resource:1})
        with self.assertRaises(b.BudgetDenied):
            self.reserve(request=self.req(memory_bytes=2**63))
        result=self.reserve(request=self.req(cpu_millis=1000,memory_bytes=2**20))
        self.assertFalse(result['hard_cpu_memory_enforced'])

    def test_queue_transaction_rollback_and_prior_reservation_not_committed(self):
        self.db.execute('BEGIN IMMEDIATE')
        b.reserve_in_transaction(self.db,self.s,'res-1',self.req(),now=100)
        b.mark_started_in_transaction(self.db,self.s,'res-1','a'*64,now=101)
        self.db.rollback()
        self.assertEqual(self.total()['active_reservations'],0)
        self.reserve()
        self.db.execute('BEGIN IMMEDIATE')
        self.assertTrue(b.mark_started_in_transaction(self.db,self.s,'res-1','a'*64,now=101)['dispatch_permitted'])
        with self.assertRaisesRegex(b.BudgetDenied,'caller-managed'):
            self.start()
        self.db.rollback()
        self.assertTrue(self.start()['dispatch_permitted'])
        self.assertFalse(self.start()['dispatch_permitted'])
        self.db.execute('BEGIN IMMEDIATE')
        b.settle_in_transaction(self.db,self.s,'res-1','completed',now=105)
        self.db.rollback()
        self.assertEqual(self.total()['active_reservations'],1)
        self.settle()

    def test_independent_connections_race_single_org_slot_and_cost(self):
        b.configure(self.db,self.s,'org',{'max_concurrent':1,'max_cost_usd_micros':100})
        barrier=threading.Barrier(2)
        def contend(i, scope):
            db=core.connect(self.path)
            try:
                barrier.wait(timeout=5)
                b.reserve(db,scope,'race-%s'%i,self.req(job=i,mode='metered_api',cost=70),now=100)
                return 'admitted'
            except b.BudgetDenied:
                return 'denied'
            finally:
                db.close()
        with ThreadPoolExecutor(max_workers=2) as pool:
            fa=pool.submit(contend,1,self.s)
            fb=pool.submit(contend,2,self.s2)
            self.assertCountEqual([fa.result(timeout=10),fb.result(timeout=10)],['admitted','denied'])
        self.assertEqual(self.total()['active_reservations'],1)
        self.assertEqual(self.total()['estimated_exposure_usd_micros'],70)

    def test_monetary_cap_race_and_settlement_receipt_race(self):
        b.configure(self.db,self.s,'org',{'max_cost_usd_micros':100})
        barrier=threading.Barrier(2)
        def reserve(i, scope):
            db=core.connect(self.path)
            try:
                barrier.wait(timeout=5)
                b.reserve(db,scope,'race-%s'%i,self.req(job=i,mode='metered_api',cost=60),now=100)
                return 'race-%s'%i,scope
            except b.BudgetDenied:
                return None
            finally:
                db.close()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=[pool.submit(reserve,1,self.s),pool.submit(reserve,2,self.s2)]
            admitted=[r for r in (f.result(timeout=10) for f in results) if r]
        self.assertEqual(len(admitted),1)
        rid,scope=admitted[0]
        self.start(rid,scope)
        barrier=threading.Barrier(2)
        def settle():
            db=core.connect(self.path)
            try:
                barrier.wait(timeout=5)
                return b.settle(db,scope,rid,'completed',receipt=self.receipt(cost=7),now=105)['replayed']
            finally:
                db.close()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=[pool.submit(settle),pool.submit(settle)]
            self.assertCountEqual([r.result(timeout=10) for r in results],[True,False])
        self.assertEqual(self.total()['observed_cost_usd_micros'],7)
        self.assertEqual(self.total()['observations'],1)


if __name__ == '__main__':
    unittest.main()
