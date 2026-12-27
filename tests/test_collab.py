"""Actual local Git, SQLite, test proof, issue fixtures and read adapter contracts."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock
import test_proof as fixture
from agenthq import core, mission, review_packet, review_queue as review, issue_bridge as issues, doc_index, server

class Review(unittest.TestCase):
    setUp=fixture.Proof.setUp
    git=fixture.Proof.git
    prepare=fixture.Proof.prepare
    verify=fixture.Proof.verify

    def init(self):
        mission.pin_base(self.conn,self.mid,self.git(self.repo,"rev-parse","HEAD"))
        self.prepare()
        review_packet.declare(self.conn,self.aid,[])
        self.verify()
        self.token=self.conn.execute("SELECT scope_token FROM projects WHERE id=?",(self.project["id"],)).fetchone()[0]
        self.pid=self.project["id"]

    def decide(self,role,actor,decision="accept",approved=True):
        row=review.inspect(self.conn,self.pid,self.token,self.aid)
        return review.decide(self.conn,self.pid,self.token,self.aid,role,actor,decision,"reviewed synthetic checkpoint",
                             row["packet_sha256"],row["state_digest"],approved)

    def test_exact_gate_requires_separate_roles_and_green_proof(self):
        self.init()
        self.assertEqual(review.queue(self.conn,self.pid,self.token)["items"][0]["acceptance"],"unknown")
        with self.assertRaises(ValueError):self.decide("reviewer","fixture")
        with self.assertRaises(ValueError):self.decide("human","operator")
        with self.assertRaises(ValueError):self.decide("reviewer","independent",approved=False)
        self.decide("reviewer","Independent")
        with self.assertRaises(ValueError):self.decide("human","independent")
        result=self.decide("human","operator")
        self.assertEqual(result["acceptance"],"accepted")
        self.assertFalse(result["merge_performed"])
        self.assertEqual(review.acceptance(self.conn,self.aid),"accepted")
        with self.assertRaises(ValueError):self.decide("human","another")

    def test_repair_uses_prior_checkpoint_and_never_accepts_new_attempt(self):
        self.init();self.decide("reviewer","reviewer","changes")
        with self.assertRaises(ValueError):self.decide("human","operator","accept")
        row=self.decide("human","operator","changes")
        result=review.repair(self.conn,self.pid,self.token,self.aid,row["state_digest"],True)
        self.assertEqual(result["status"],"queued")
        self.assertEqual(mission.get_task(self.conn,self.tid)["proof_current"],False)
        self.assertEqual(review.acceptance(self.conn,self.aid),"unknown")
        job=mission.claim_next(self.conn,self.mid,"new-worker",lease_seconds=10)
        self.assertEqual(job["previous_checkpoint"]["sha"],self.sha)
        self.assertNotEqual(job["attempt_id"],self.aid)
        self.assertEqual(mission.snapshot(self.conn,self.mid)["evidence"][0]["sha"],self.sha)

    def test_repair_rejects_started_dependent(self):
        self.init();mission.add_task(self.conn,self.mid,"Dependent",depends_on=[self.tid])
        self.assertIsNotNone(mission.claim_next(self.conn,self.mid,"dependent"))
        self.decide("reviewer","independent","changes")
        row=self.decide("human","operator","changes")
        with self.assertRaisesRegex(ValueError,"dependent"):
            review.repair(self.conn,self.pid,self.token,self.aid,row["state_digest"],True)

    def test_old_packet_and_cross_project_denied(self):
        self.init()
        row=review.inspect(self.conn,self.pid,self.token,self.aid)
        with self.assertRaisesRegex(ValueError,"packet changed"):
            review.decide(self.conn,self.pid,self.token,self.aid,"reviewer","independent","accept","review",
                          "0"*64,row["state_digest"],True)
        with self.assertRaises(ValueError):review.inspect(self.conn,self.pid,"0"*32,self.aid)
        with self.assertRaises(ValueError):
            server._apply_action(self.conn,{"action":"collab_fixture","project_id":self.pid,
                     "project_token":self.token,"network":True})


class Provider(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup)
        self.conn=core.connect(str(Path(t.name)/"db"));self.addCleanup(self.conn.close)
        self.conn.execute("INSERT INTO projects(id,name,slug) VALUES(1,'Fixture','fixture')")
        self.conn.commit();self.token=self.conn.execute("SELECT scope_token FROM projects").fetchone()[0]

    def test_offline_three_providers_reviewed_import_and_dedupe(self):
        cases=[("github","owner/repo",7,{"number":7,"title":"Fixture GH","body":"UNTRUSTED_BODY","state":"open"}),
               ("gitlab","group/sub/repo",8,{"iid":8,"title":"Fixture GL","description":"UNTRUSTED_BODY","state":"opened"}),
               ("linear","","ABC-9",{"data":{"issue":{"identifier":"ABC-9","title":"Fixture Linear","description":"UNTRUSTED_BODY","state":{"name":"Todo"}}}})]
        for provider,repo,n,raw in cases:
            item=issues.normalize(provider,repo,n,"issue",raw)
            p=issues.stage(self.conn,1,self.token,"fixture",item,True)
            with self.assertRaises(ValueError):issues.apply_issue(self.conn,1,self.token,p["id"],"0"*64,True)
            with self.assertRaises(ValueError):issues.apply_issue(self.conn,1,self.token,p["id"],p["sha256"],False)
            result=issues.apply_issue(self.conn,1,self.token,p["id"],p["sha256"],True)
            self.assertNotIn("UNTRUSTED_BODY",core.get_task(self.conn,result["task_id"])["body"])
            self.assertTrue(issues.apply_issue(self.conn,1,self.token,p["id"],p["sha256"],True)["duplicate"])
            item["body"]+=" updated"
            p2=issues.stage(self.conn,1,self.token,"fixture",item,True)
            self.assertEqual(issues.apply_issue(self.conn,1,self.token,p2["id"],p2["sha256"],True)["task_id"],result["task_id"])
        self.assertEqual(self.conn.execute("SELECT count(*) FROM tasks").fetchone()[0],3)

    def test_pr_draft_ci_observation_not_proof(self):
        sha="a"*40
        p=issues.normalize("github","owner/repo",6,"pull",{"number":6,"title":"Fixture PR","state":"open",
                    "head":{"sha":sha},"draft":True})
        self.assertEqual(p["revision"],sha)
        self.assertEqual(p["checks"],"not fetched")
        summary=issues.check_summary({"total_count":2,"check_runs":[{"head_sha":sha,"status":"completed","conclusion":"success"}]},sha)
        self.assertFalse(summary["complete_page"])
        self.assertEqual(summary["counts"],{"success":1})
        with self.assertRaises(ValueError):issues.check_summary({"total_count":1,"check_runs":[{"head_sha":"b"*40}]},sha)
        draft=issues.draft("owner/repo","github","main","fixture",sha,"Draft","Proposed only")
        self.assertFalse(draft["external_write"])
        staged=issues.stage(self.conn,1,self.token,"operator-draft",draft,True)
        with self.assertRaises(ValueError):issues.apply_issue(self.conn,1,self.token,staged["id"],staged["sha256"],True)
        self.assertTrue(issues.ci_event(self.conn,1,self.token,"github","event-one",sha,"passed",True)["stored"])
        self.assertFalse(issues.ci_event(self.conn,1,self.token,"github","event-one",sha,"passed",True)["stored"])
        with self.assertRaises(ValueError):issues.ci_event(self.conn,1,self.token,"github","event-one","b"*40,"passed",True)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM mission_evidence").fetchone()[0],0)

    def test_explicit_read_adapter_contract_without_network(self):
        with patch("agenthq.issue_bridge.http.client.HTTPSConnection", side_effect=AssertionError("network forbidden")):
            with self.assertRaises(ValueError):issues.request("github","owner/repo",1,"issue",False)
            with self.assertRaises(ValueError):issues.request("github","outside.test/../repo",1,"issue",True)
        for provider,repo,n,raw,expected_path,method in [
            ("github","owner/repo",7,{"number":7,"title":"x","state":"open"},"/repos/owner/repo/issues/7","GET"),
            ("gitlab","group/repo",8,{"iid":8,"title":"x","state":"opened"},"/api/v4/projects/group%2Frepo/issues/8","GET"),
            ("linear","","ABC-9",{"data":{"issue":{"identifier":"ABC-9","title":"x","state":{"name":"Todo"}}}},"/graphql","POST")]:
            client=Mock();response=Mock(status=200)
            response.getheader.return_value="application/json";response.read.return_value=json.dumps(raw).encode()
            client.getresponse.return_value=response
            with patch.dict(os.environ,{"AGENTHQ_"+provider.upper()+"_TOKEN":"fixture-not-credential"}),patch(
                    "agenthq.issue_bridge.http.client.HTTPSConnection",return_value=client) as factory:
                result=issues.request(provider,repo,n,"issue",True)
                self.assertEqual(client.request.call_args.args[:2],(method,expected_path))
                self.assertEqual(factory.call_args.args[0],issues.PROVIDERS[provider])
                self.assertNotIn("fixture-not-credential",json.dumps(result))
                if provider=="linear":self.assertIn("query HQIssue",client.request.call_args.kwargs["body"].decode())

class Docs(unittest.TestCase):
    setUp=fixture.Proof.setUp
    git=fixture.Proof.git

    def test_exact_committed_symbols_and_signature_drift(self):
        (self.repo/"api.py").write_text("def calculate(total):\n    return total\n")
        (self.repo/"guide.md").write_text("Calculate: agenthq:symbol api.py::calculate\n")
        self.git(self.repo,"add",".");self.git(self.repo,"commit","-qm","documented API")
        before=self.git(self.repo,"rev-parse","HEAD")
        (self.repo/"api.py").write_text("def calculate(total, fee):\n    return total-fee\n")
        self.git(self.repo,"add",".");self.git(self.repo,"commit","-qm","changed signature")
        after=self.git(self.repo,"rev-parse","HEAD")
        (self.repo/"api.py").write_text("def untracked_only(): pass\n")
        pid=self.project["id"];token=self.conn.execute("SELECT scope_token FROM projects WHERE id=?",(pid,)).fetchone()[0]
        result=doc_index.scoped(self.conn,pid,token,before,after)
        self.assertEqual(result["drift"]["status"],"review")
        self.assertIn("signature changed",result["drift"]["drift"][0]["reason"])
        self.assertIn("api.py::calculate",result["index"]["symbols"])
        self.assertNotIn("api.py::untracked_only",result["index"]["symbols"])
        wiki=doc_index.markdown(result["index"])
        self.assertIn(after,wiki);self.assertIn("api.py#L1",wiki)
        with self.assertRaises(ValueError):doc_index.scoped(self.conn,pid,"0"*32,before,after)
