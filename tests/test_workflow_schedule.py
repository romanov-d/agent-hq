"""UTC scheduler state tests. Planner adapter is mocked only in this isolated F2 lane."""
from unittest.mock import patch
import unittest
from agenthq import core, workflow_schedule as w


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.db=core.connect(":memory:")
        self.addCleanup(self.db.close)
        self.plan={"digest":"a"*64,"id":1}
        self.patcher=patch.object(w,"inspect_dag",side_effect=lambda c,s:self.confirm(s))
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        self.spec={"schema":1,"key":"morning","plan_id":1,"plan_digest":"a"*64,"cron":"*/5 * * * *",
          "start_at":1200,"grace_seconds":300,"max_attempts":2}
        self.digest=w.spec_digest(self.spec)
        self.sid=w.register(self.db,self.spec,self.digest)

    def confirm(self,spec):
        if self.plan["digest"]!=spec["plan_digest"]:
            raise ValueError("changed plan")
        return self.plan

    def test_disabled_default_dry_run_and_idempotent_ticks(self):
        p=w.preview(self.db,self.sid,2100)
        self.assertFalse(p["enabled"])
        self.assertEqual(p["due_preview"],[1800,2100])
        self.assertEqual(p["missed_preview"],{"first_at":1200,"last_at":1500,"count":2})
        self.assertEqual(w.history(self.db,self.sid)["due"],[])
        with self.assertRaisesRegex(ValueError,"disabled"):
            w.tick(self.db,self.sid,self.digest,2100)
        w.toggle(self.db,self.sid,True,self.digest)
        self.assertEqual(w.tick(self.db,self.sid,self.digest,2100)["recorded_due"],[1800,2100])
        self.assertEqual(w.tick(self.db,self.sid,self.digest,2100)["recorded_due"],[])
        self.assertEqual(w.history(self.db,self.sid)["missed"][0]["slots"],2)
        self.assertEqual(w.register(self.db,self.spec,self.digest),self.sid)

    def test_attempt_cas_limit_disabled_and_stale_plan(self):
        w.toggle(self.db,self.sid,True,self.digest)
        w.tick(self.db,self.sid,self.digest,1500)
        self.assertEqual(w.reserve(self.db,self.sid,1500,0,self.digest,1500)["attempt_intent"],1)
        with self.assertRaisesRegex(ValueError,"attempt changed"):
            w.reserve(self.db,self.sid,1500,0,self.digest,1500)
        w.reserve(self.db,self.sid,1500,1,self.digest,1501)
        with self.assertRaisesRegex(ValueError,"maximum"):
            w.reserve(self.db,self.sid,1500,2,self.digest,1502)
        w.toggle(self.db,self.sid,False,self.digest)
        with self.assertRaisesRegex(ValueError,"disabled"):
            w.reserve(self.db,self.sid,1200,0,self.digest,1500)
        self.plan["digest"]="b"*64
        with self.assertRaisesRegex(ValueError,"changed"):
            w.preview(self.db,self.sid,1600)

    def test_wrong_digest_backlog_daily_and_invalid_cron(self):
        with self.assertRaisesRegex(ValueError,"changed"):
            w.register(self.db,self.spec,"0"*64)
        self.assertEqual(w.cadence("15 7 * * *"),(86400,26100))
        for invalid in ["*/7 * * * *","* * * * MON","60 0 * * *","0 24 * * *"]:
            with self.assertRaises(ValueError):
                w.cadence(invalid)
        p=w.preview(self.db,self.sid,4102444800)
        self.assertLessEqual(len(p["due_preview"]),2)
        self.assertGreater(p["missed_preview"]["count"],100000)
