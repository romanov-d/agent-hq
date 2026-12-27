"""Explicit synthetic provider-export receipts and real mission ledger state."""
import unittest
from unittest.mock import patch
from agenthq import core, mission, run_monitor, usage_ledger as u


class UsageTests(unittest.TestCase):
    def setUp(self):
        self.db=core.connect(":memory:")
        self.addCleanup(self.db.close)
        self.pid=self.db.execute("INSERT INTO projects(slug,name) VALUES('sample','Sample')").lastrowid
        self.other=self.db.execute("INSERT INTO projects(slug,name) VALUES('other','Other')").lastrowid
        self.db.commit()
        self.token=self.db.execute("SELECT scope_token FROM projects WHERE id=?",(self.pid,)).fetchone()[0]
        self.mid=mission.create_mission(self.db,self.pid,"Fixture")["id"]
        self.tid=mission.add_task(self.db,self.mid,"Task",checks=[{"argv":["python3","-m","unittest"],"timeout":5}])["id"]
        self.a=mission.claim_next(self.db,self.mid,"fixture")
        self.bundle={"schema":1,"source":"normalized_provider_export","project_id":self.pid,
          "project_token":self.token,"records":[
            {"receipt_sha256":"a"*64,"provider":"openai","attempt_id":self.a["attempt_id"],
             "reported_at":100,"input_tokens":10,"output_tokens":5,"cached_input_tokens":3,
             "cost_usd_micros":None}]}

    def report(self):
        return u.report(self.db,self.pid,self.token)

    def test_unknown_not_zero_and_observed_retry_runtime(self):
        result=self.report()
        self.assertIsNone(result["reported"]["input_tokens"]["reported_subset_sum"])
        self.assertIsNone(result["total_cost_usd_micros"])
        self.assertEqual(result["attempts_without_reported_usage"],1)
        self.assertIsNone(result["observed_runtime_seconds"])
        obs=run_monitor.Observation(self.db,self.a)
        obs.start()
        obs.stopped(1)
        mission.finish_attempt(self.db,self.tid,self.a["lease_token"],"failed")
        mission.requeue(self.db,self.tid)
        mission.claim_next(self.db,self.mid,"fixture")
        result=self.report()
        self.assertEqual(result["attempts"],2)
        self.assertEqual(result["retry_attempts"],1)
        self.assertEqual(result["attempts_with_completed_runtime"],1)
        self.assertIsNotNone(result["observed_runtime_seconds"])
        self.assertEqual(result["retry_task_fraction"],1)

    def test_attach_idempotent_cross_scope_and_no_double_count(self):
        h=u.digest(self.bundle)
        self.assertEqual(u.attach(self.db,self.bundle,h)["added"],1)
        self.assertEqual(u.attach(self.db,self.bundle,h)["skipped"],1)
        result=self.report()
        self.assertEqual(result["reported"]["input_tokens"]["reported_subset_sum"],10)
        self.assertIsNone(result["reported"]["cost_usd_micros"]["reported_subset_sum"])
        self.assertIsNone(result["saved_hours"])
        self.bundle["records"][0]["input_tokens"]=100
        with self.assertRaisesRegex(ValueError,"already recorded"):
            u.attach(self.db,self.bundle,u.digest(self.bundle))
        self.bundle["project_id"]=self.other
        self.bundle["project_token"]=self.db.execute("SELECT scope_token FROM projects WHERE id=?",(self.other,)).fetchone()[0]
        with self.assertRaisesRegex(ValueError,"outside"):
            u.attach(self.db,self.bundle,u.digest(self.bundle))
        self.assertEqual(self.report()["usage_receipts"],1)

    def test_verified_not_human_accepted(self):
        sha="1"*40
        mission.pin_base(self.db,self.mid,sha)
        mission.checkpoint(self.db,self.tid,self.a["lease_token"],sha,"/tmp/fixture")
        mission.finish_attempt(self.db,self.tid,self.a["lease_token"],"review")
        mission.record_verification(self.db,self.tid,self.a["attempt_id"],sha,True,
            [{"argv":["python3","-m","unittest"],"exit_code":0}])
        self.assertEqual(self.report()["current_verified_tasks"],1)
        with patch.object(u,"_human_acceptance",return_value="unknown"):
            result=self.report()
        self.assertEqual(result["human_accepted_current_tasks"],0)
        self.assertEqual(result["human_decision_unknown_current_verified_tasks"],1)
        with patch.object(u,"_human_acceptance",return_value="accepted"):
            self.assertEqual(self.report()["human_accepted_current_tasks"],1)
        self.assertIsNone(self.report()["merged_changes"])
