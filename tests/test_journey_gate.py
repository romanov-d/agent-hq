"""Actual local Git/SQLite review policy and opt-in real browser gate tests."""
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

import test_proof as fixture
from agenthq import (journey_gate, mission, proof, qa_cli, qa_receipts, review_packet,
                     review_queue, release_graph, release_readiness, proof_attestation)
from agenthq.review_reports import canonical,digest

HTML='''<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Fixture status</title></head>
<body><p role="status" aria-label="Current status">Available</p><button id="save">Save status</button>
<script src="status.js"></script></body></html>'''
GREEN="document.getElementById('save').addEventListener('click',()=>{document.querySelector('[role=status]').textContent='Focus'});"
RED="document.getElementById('save').addEventListener('click',()=>{});"
JOURNEY={"schema":"agenthq.journey/1","scenario_id":"status-save","entry":"status.html","files":["status.html","status.js"],
    "matrix":[{"browser":"chromium","width":1280,"height":900,"theme":"light"}],
    "steps":[{"id":"initial","action":"expect","target":{"role":"status","name":"Current status"},"assertion":"text","value":"Available"},
             {"id":"save","action":"click","target":{"role":"button","name":"Save status"}},
             {"id":"saved","action":"expect","target":{"role":"status","name":"Current status"},"assertion":"text","value":"Focus"}]}


class JourneyGate(unittest.TestCase):
    setUp=fixture.Proof.setUp
    git=fixture.Proof.git
    prepare=fixture.Proof.prepare
    verify=fixture.Proof.verify

    def init(self):
        (self.repo/"status.html").write_text(HTML)
        (self.repo/"status.js").write_text(GREEN)
        self.git(self.repo,"add",".");self.git(self.repo,"commit","-qm","working browser baseline")
        self.base=self.git(self.repo,"rev-parse","HEAD")
        mission.pin_base(self.conn,self.mid,self.base)
        self.pid=self.project["id"]
        self.token=self.conn.execute("SELECT scope_token FROM projects WHERE id=?",(self.pid,)).fetchone()[0]

    def manifest(self,aid=None,*,inner=None,override=None,name="journey"):
        c=qa_receipts.context(self.conn,aid or self.aid)
        outer=dict(schema="agenthq.qa.journey-run/1",base=c["base"],head=c["head"],
                   project_id=c["qa_scope"]["project_id"],registration_digest=c["qa_scope"]["registration_digest"],
                   journey=inner or JOURNEY)
        outer.update(override or {})
        raw=canonical(outer);path=self.root/(name+".json");path.write_bytes(raw)
        return path,digest(raw)

    def declare(self,m):
        review_packet.declare(self.conn,self.aid,["journey"],journey_manifest=m[0],journey_sha256=m[1])

    def packet(self,aid=None):
        return review_packet.packet(self.conn,aid or self.aid)

    def collect(self,m,name,*,bind=True):
        return qa_cli.collect(self.conn,self.aid,"journey",m[0],m[1],self.root/name,allow_execute=True,bind=bind)

    def pin(self,aid=None,tid=None,sha=None):
        return release_graph.pin_proof(self.conn,self.pid,self.token,tid or self.tid,aid or self.aid,sha or self.sha,
                                      require_human_acceptance=False)

    def decision(self,role,actor,decision,aid=None):
        aid=aid or self.aid
        info=review_queue.inspect(self.conn,self.pid,self.token,aid)
        return review_queue.decide(self.conn,self.pid,self.token,aid,role,actor,decision,"fixture decision",
                                    info["packet_sha256"],info["state_digest"],True)

    def test_digest_registration_preflight_and_native_green_alone_not_enough(self):
        self.init();self.prepare(files={"status.js":RED})
        exact=self.manifest()
        for bad in (self.manifest(override={"registration_digest":"0"*64},name="wrong-reg"),
                    self.manifest(override={"head":self.base},name="wrong-head"),(exact[0],"0"*64)):
            with self.assertRaises(ValueError):self.declare(bad)
        with self.assertRaises(ValueError):review_packet.declare(self.conn,self.aid,["journey"])
        self.declare(exact);self.declare(exact)
        with self.assertRaises(ValueError):review_packet.declare(self.conn,self.aid,[])
        c=qa_receipts.context(self.conn,self.aid)
        with self.assertRaises(ValueError):
            review_packet.bind(self.conn,c,"journey",{"observed":"pass"},"local_runner")
        from agenthq import qa_journey
        with patch.object(qa_journey,"run",side_effect=AssertionError("must not execute mismatched policy")):
            wrong=self.manifest(inner=dict(JOURNEY,scenario_id="other-scenario"),name="wrong-scenario")
            with self.assertRaises(ValueError):self.collect(wrong,"refused")
        self.assertFalse((self.root/"refused").exists())
        self.assertEqual(self.verify()["status"],"verified")  # Native is real, but insufficient.
        p=self.packet();self.assertEqual((p["tests"]["status"],p["verdict"]),("pass","incomplete"))
        self.assertEqual(p["required"],["journey"]);self.assertEqual(p["journey_gate"]["status"],"incomplete")
        with self.assertRaises(ValueError):self.pin()
        self.decision("reviewer","fixture-reviewer","accept")
        with self.assertRaises(ValueError):self.decision("human","fixture-human","accept")
        self.assertEqual(review_queue.acceptance(self.conn,self.aid),"unknown")
        signed=proof_attestation.inspect_evidence(self.conn,self.pid,self.token,self.aid)
        self.assertFalse(proof_attestation._passing(signed))
        self.assertEqual(signed["verdict"],"incomplete")

    def test_retry_cannot_drop_or_change_scenario(self):
        self.init();self.prepare(files={"status.js":RED},test="self.fail('native red fixture')")
        first=self.manifest();self.declare(first)
        self.assertEqual(self.verify()["status"],"failed")
        initial=self.aid;tid=self.tid
        mission.requeue(self.conn,tid)
        job=mission.claim_next(self.conn,self.mid,"retry-author",task_id=tid)
        self.aid=job["attempt_id"]
        name="m%d-t%d-a%d"%(self.mid,tid,self.aid)
        self.tree=self.root/name
        self.git(self.repo,"worktree","add","-qb","agent-hq/"+name,str(self.tree),self.base)
        (self.tree/"tests").mkdir()
        (self.tree/"tests/test_sample.py").write_text("import unittest\nclass Test(unittest.TestCase):\n def test_green(self): self.assertTrue(True)\n")
        self.git(self.tree,"add",".");self.git(self.tree,"commit","-qm","retry")
        self.sha=self.git(self.tree,"rev-parse","HEAD")
        mission.checkpoint(self.conn,tid,job["lease_token"],self.sha,str(self.tree));mission.finish_attempt(self.conn,tid,job["lease_token"],"review")
        self.assertEqual(self.packet()["journey_gate"]["status"],"incomplete")
        with self.assertRaises(ValueError):review_packet.declare(self.conn,self.aid,[])
        wrong=self.manifest(inner=dict(JOURNEY,scenario_id="other-scenario"),name="retry-wrong")
        with self.assertRaises(ValueError):self.declare(wrong)
        self.declare(self.manifest(name="retry-exact"))
        self.assertEqual(self.packet()["required"],["journey"])
        self.assertTrue(self.packet(initial)["historical"])

    @unittest.skipUnless(os.environ.get("AGENTHQ_TEST_JOURNEY_GATE")=="1","explicit opt-in for real local browser")
    def test_real_native_green_browser_red_then_green_and_release_omission(self):
        self.init()
        self.prepare(files={"status.js":RED});red_manifest=self.manifest(name="red")
        self.declare(red_manifest);self.assertEqual(self.verify()["status"],"verified")
        with self.assertRaises(ValueError):self.pin()
        red=self.collect(red_manifest,"red-output")
        self.assertEqual(red["result"]["status"],"fail")
        red_case=red["result"]["candidate"]["cases"][0]
        self.assertEqual(red_case["steps"][-1]["failure_class"],"assertion_mismatch")
        self.assertIs(red_case["steps"][-1]["matched"],False)
        p=self.packet();self.assertEqual(p["verdict"],"fail");self.assertEqual(p["artifacts"]["journey"]["receipt_sha256"],red["receipt_sha256"])
        with self.assertRaises(ValueError):self.collect(red_manifest,"cannot-overwrite")
        self.assertFalse((self.root/"cannot-overwrite").exists())
        with self.assertRaises(ValueError):self.pin()

        self.prepare(files={"status.js":GREEN});green_manifest=self.manifest(name="green")
        self.declare(green_manifest);self.assertEqual(self.verify()["status"],"verified")
        optional=self.collect(green_manifest,"green-optional",bind=False)
        self.assertEqual(optional["result"]["status"],"pass")
        self.assertEqual(self.packet()["verdict"],"incomplete")  # supplemental does not bind
        with self.assertRaises(ValueError):self.pin()
        green=self.collect(green_manifest,"green-bound")
        self.assertEqual(green["result"]["status"],"pass")
        self.assertEqual(green["result"]["scenario_sha256"],red["result"]["scenario_sha256"])
        p=self.packet();self.assertEqual(p["verdict"],"pass")
        attachment=p["artifacts"]["journey"]
        self.assertEqual(attachment["receipt_sha256"],green["receipt_sha256"])
        self.assertEqual(qa_receipts.lookup(self.conn,self.aid,attachment["receipt_id"]),green)
        self.assertEqual(journey_gate.validate_receipt(self.conn,qa_receipts.lookup_digest(self.conn,self.aid,green["receipt_sha256"])),green)
        _,ready=release_readiness.report(self.conn,self.aid)
        self.assertEqual(ready["evidence_state"],"pass");self.assertFalse(ready["release_authorized"])
        self.assertEqual(sum(r["reference"]==green["receipt_sha256"] for r in ready["checks"]),1)
        self.assertTrue(any(r["required"] and r["name"]=="journey" for r in ready["checks"]))
        self.assertIn(b"Typed browser journey",__import__("agenthq.review_ui",fromlist=["page"]).page(p).encode())
        reports=qa_receipts.project_reports(self.conn,self.pid,self.token,self.sha,"journey")
        self.assertTrue(any(r["receipt_sha256"]==green["receipt_sha256"] for r in reports["current"]))
        self.decision("reviewer","fixture-reviewer","accept");self.decision("human","fixture-human","accept")
        self.assertEqual(review_queue.acceptance(self.conn,self.aid),"accepted")
        pin=self.pin();aid,tid,sha=self.aid,self.tid,self.sha

        # A separate native-only green task at the same exact source cannot be
        # substituted for the explicitly declared mandatory journey task.
        other=mission.add_task(self.conn,self.mid,"Native only",checks=[{"argv":fixture.PYUNIT,"timeout":15}])["id"]
        job=mission.claim_next(self.conn,self.mid,"other-author",task_id=other)
        branch="m%d-t%d-a%d"%(self.mid,other,job["attempt_id"]);tree=self.root/branch
        self.git(self.repo,"worktree","add","-qb","agent-hq/"+branch,str(tree),sha)
        mission.checkpoint(self.conn,other,job["lease_token"],sha,str(tree));mission.finish_attempt(self.conn,other,job["lease_token"],"review")
        self.assertEqual(proof.verify_task(self.conn,other,allow_execute=True)["status"],"verified")
        alt=self.pin(job["attempt_id"],other,sha)
        ref=lambda task,attempt,ev:dict(task_id=task,attempt_id=attempt,evidence_digest=ev["evidence_digest"],require_human_acceptance=False)
        node=dict(key="fixture",project_id=self.pid,scope_token=self.token,candidate_sha=sha,rollback_sha=self.base,
                  depends_on=[],proofs=[ref(other,job["attempt_id"],alt)])
        scopes=[dict(project_id=self.pid,scope_token=self.token)]
        manifest=dict(schema=1,release_key="fixture-release",nodes=[node])
        rd=release_graph.release_digest(manifest);release_graph.record_release(self.conn,manifest,rd,allow_record=True)
        blocked=release_graph.inspect_release(self.conn,rd,scopes);self.assertFalse(blocked["ready_for_review"])
        self.assertIn("required_journey_target_missing",blocked["nodes"][0]["reasons"])
        node["proofs"].append(ref(tid,aid,pin))
        good=release_graph.release_digest(manifest);release_graph.record_release(self.conn,manifest,good,allow_record=True)
        self.assertTrue(release_graph.inspect_release(self.conn,good,scopes)["ready_for_review"])

        # Keep the exact bound receipt valid outside the 20-row display window.
        c=qa_receipts.context(self.conn,aid)
        for _ in range(21):qa_receipts.record(self.conn,c,"api","a"*64,{"status":"observed"})
        self.assertEqual(self.packet(aid)["verdict"],"pass")
        self.assertEqual(journey_gate.for_attempt(self.conn,aid)["status"],"pass")
        # Removal cannot leave current acceptance or reviewed release proof green.
        self.conn.execute("DELETE FROM qa_receipts WHERE id=?",(attachment["receipt_id"],));self.conn.commit()
        self.assertEqual(self.packet(aid)["verdict"],"incomplete")
        self.assertEqual(review_queue.acceptance(self.conn,aid),"unknown")
        with self.assertRaises(ValueError):self.pin(aid,tid,sha)
        self.assertFalse(release_graph.inspect_release(self.conn,good,scopes)["ready_for_review"])
