"""Atomic exact task claim contract for the durable dispatcher. Synthetic DB only."""
import tempfile
import unittest
from pathlib import Path
from agenthq import core, mission


class ExactClaim(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.db = core.connect(str(Path(temporary.name) / 'hq.db'))
        self.addCleanup(self.db.close)
        pid = self.db.execute("INSERT INTO projects(slug,name) VALUES('sample','Sample')").lastrowid
        self.db.commit()
        self.mid = mission.create_mission(self.db, pid, 'Synthetic exact claim')['id']
        self.first = mission.add_task(self.db, self.mid, 'First', priority=0)['id']
        self.second = mission.add_task(self.db, self.mid, 'Second', priority=2)['id']

    def test_exact_task_does_not_fall_back_to_other_ready_task(self):
        job = mission.claim_next(self.db,self.mid,'worker',task_id=self.second,expected_previous_attempt=None)
        self.assertEqual(self.second,job['task_id'])
        self.assertIsNone(mission.claim_next(self.db,self.mid,'other',task_id=self.second,expected_previous_attempt=None))
        self.assertEqual('queued',mission.get_task(self.db,self.first)['status'])

    def test_mismatch_prior_attempt_fails_closed(self):
        self.assertIsNone(mission.claim_next(self.db,self.mid,'worker',task_id=self.second,expected_previous_attempt=9999))
        self.assertEqual('queued',mission.get_task(self.db,self.second)['status'])

    def test_internal_binding_rejection_rolls_back_mission_and_binding(self):
        self.db.execute('CREATE TABLE fixture_binding (attempt_id INTEGER UNIQUE)')
        self.db.commit()
        def rejected(c, job):
            c.execute('INSERT INTO fixture_binding VALUES (?)',(job['attempt_id'],))
            raise ValueError('Synthetic binding rejection')
        with self.assertRaisesRegex(ValueError,'Synthetic binding rejection'):
            mission.claim_next(self.db,self.mid,'worker',task_id=self.second,expected_previous_attempt=None,claim_hook=rejected)
        self.assertEqual('queued',mission.get_task(self.db,self.second)['status'])
        self.assertEqual(0,self.db.execute('SELECT COUNT(*) FROM fixture_binding').fetchone()[0])
        def bound(c, job):
            self.assertTrue(c.in_transaction)
            c.execute('INSERT INTO fixture_binding VALUES (?)',(job['attempt_id'],))
        job=mission.claim_next(self.db,self.mid,'worker',task_id=self.second,expected_previous_attempt=None,claim_hook=bound)
        self.assertEqual(job['attempt_id'],self.db.execute('SELECT attempt_id FROM fixture_binding').fetchone()[0])

    def test_legacy_claim_cannot_steal_a_durable_queued_attempt(self):
        from agenthq import durable_jobs as q
        pid=mission.get_mission(self.db,self.mid)['project_id']
        scope=self.db.execute('SELECT scope_token FROM projects WHERE id=?',(pid,)).fetchone()[0]
        mission.pin_base(self.db,self.mid,'a'*40)
        spec=q.build_spec(self.db,pid,scope,self.mid,self.first)
        digest=q.spec_digest(spec)
        queued=q.submit(self.db,spec,digest,'ownership-fixture',scope_token=scope,allow_submit=True)
        found=mission.claim_next(self.db,self.mid,'legacy')
        self.assertEqual(self.second,found['task_id'])
        self.assertEqual('queued',mission.get_task(self.db,self.first)['status'])
        self.assertIsNone(mission.claim_next(self.db,self.mid,'legacy',task_id=self.first,expected_previous_attempt=None))
        d=q.claim(self.db,pid,scope,'dispatcher',job_id=queued['id'],allow_claim=True)
        args=(d['id'],pid,scope,digest,'dispatcher',d['generation'],d['lease_token'])
        found=mission.claim_next(self.db,self.mid,'dispatcher',task_id=self.first,expected_previous_attempt=None,
            claim_hook=lambda c, t:q.dispatch_and_bind_in_transaction(c,*args,t['attempt_id'],allow_execute=True))
        self.assertEqual(self.first,found['task_id'])
        mission.finish_attempt(self.db,self.first,found['lease_token'],'interrupted')
        with self.assertRaisesRegex(ValueError,'Durable job owns'):
            mission.requeue(self.db,self.first)
        q.finish(self.db,*args)
        self.assertEqual('queued',mission.requeue(self.db,self.first)['status'])

    def test_hook_requires_exact_predecessor(self):
        with self.assertRaises(ValueError):
            mission.claim_next(self.db,self.mid,'worker',claim_hook=lambda *_:None)
        with self.assertRaises(ValueError):
            mission.claim_next(self.db,self.mid,'worker',task_id=self.second,claim_hook=lambda *_:None)


if __name__ == '__main__':
    unittest.main()
