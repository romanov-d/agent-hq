"""Controlled typed projections for incident state unit tests.

These tests do NOT claim real browser execution. The combined umbrella demo
separately supplies actual QA receipts from the published runner contract.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
from pathlib import Path
from unittest import mock
import subprocess
import sys
import tempfile
import threading
import types
import unittest

import agenthq
from agenthq import core, immune, qa_receipts, workspace_records

ROOT = Path(__file__).resolve().parents[1]
CASE = "chromium-1280x900-light"
STEP = "expect-focus-after-save"
SCENARIO = "focus-status-save"


class ImmuneRecords(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.db = self.root / "workspace.sqlite"
        self.conn = core.connect(str(self.db));self.addCleanup(self.conn.close)
        self.repo = self.root / "fixture";self.repo.mkdir()
        self.env = dict(PATH=os.environ.get("PATH", os.defpath),HOME=str(self.root),
                        GIT_CONFIG_GLOBAL=os.devnull,GIT_CONFIG_NOSYSTEM="1",
                        AGENTHQ_DB=str(self.db),CODEX_HOME=str(self.root/"codex"),PYTHONDONTWRITEBYTECODE="1")
        self.git("init","-q")
        self.shas = {}
        for tag,text in (("B","Working"),("X","Broken"),("F","Working"),("R","Broken")):
            (self.repo/"example.txt").write_text(text)
            self.git("add","example.txt");self.git("commit","-qm",tag)
            self.shas[tag]=self.git("rev-parse","HEAD").strip()
        self.p=core.register(self.conn,str(self.repo))
        self.pid=self.p["id"];self.token=self.p["scope_token"]
        self.scope=qa_receipts.registration(self.conn,self.pid,self.token)
        self.refs={name:dict(attempt=i,receipt_id=i,receipt_sha256=immune.hashed(["controlled-unit-only",name]))
                   for i,name in enumerate(("X","F","R","R2","X2"),1)}
        self.rows={}
        for name,ref in self.refs.items():
            src=name[0]
            self.rows[ref["receipt_id"]]=dict(ref,base=self.shas["B"],head=self.shas[src],
                scenario_id=SCENARIO,scenario_sha256=immune.hashed(["controlled-unit-recipe"]),
                manifest_sha256=immune.hashed(["controlled-unit-manifest",name]),case_id=CASE,step_id=STEP,
                assertion="text",outcome="pass" if src=="F" else "fail",
                failure_class=None if src=="F" else "assertion_mismatch",
                report_sha256=immune.hashed(["controlled-unit-report",name]))

    def git(self,*args):
        return subprocess.check_output(["git","-C",str(self.repo),"-c","user.name=Fixture","-c","user.email=fixture@localhost",
                                        *args],env=self.env,text=True)

    def controlled_observation(self,conn,scope,ref,case,step,outcome):
        # Unit seam only. These rows have real Git SHAs, but no real browser
        # measurement; a production receipt cannot be injected by this seam.
        immune.need(scope==self.scope,"Controlled fixture scope")
        row=self.rows[ref["receipt_id"]]
        immune.need(all(row[k]==v for k,v in ref.items()) and case==row["case_id"] and step==row["step_id"]
                    and outcome==row["outcome"],"Controlled fixture mismatch")
        return dict(row)

    def record(self,name,conn=None):
        c=conn or self.conn
        ref=self.refs[name]
        plan=immune.preview_record(c,self.pid,self.token,ref,CASE,STEP)
        return plan,immune.record(c,self.pid,self.token,ref,CASE,STEP,reviewed_digest=plan["review_digest"],allow_owner=True)

    def review(self,fp):
        ref=self.refs["F"]
        plan=immune.preview_review(self.conn,self.pid,self.token,fp,ref,CASE,STEP)
        return immune.review(self.conn,self.pid,self.token,fp,ref,CASE,STEP,reviewed_digest=plan["review_digest"],allow_owner=True)

    def test_candidate_review_recurrence_retirement_duplicate_and_no_rule_activation(self):
        with mock.patch.object(immune,"observe",side_effect=self.controlled_observation):
            plan=immune.preview_record(self.conn,self.pid,self.token,self.refs["X"],CASE,STEP)
            self.assertFalse(immune.ready(self.conn))
            self.assertEqual(immune.listing(self.conn,self.pid,self.token)["incidents"],[])
            with self.assertRaises(ValueError):
                immune.record(self.conn,self.pid,self.token,self.refs["X"],CASE,STEP,reviewed_digest=plan["review_digest"])
            first=immune.record(self.conn,self.pid,self.token,self.refs["X"],CASE,STEP,reviewed_digest=plan["review_digest"],allow_owner=True)
            fp=first["incident"]["fingerprint"]
            self.assertEqual(first["incident"]["state"],"candidate")
            _,repeat=self.record("X")
            self.assertFalse(repeat["changed"])
            reviewed=self.review(fp)
            self.assertEqual(reviewed["incident"]["state"],"reviewed")
            self.assertEqual(reviewed["incident"]["repaired_sha"],self.shas["F"])
            self.assertEqual(reviewed["incident"]["journey_evidence"],"recorded_reference_only")
            self.assertEqual(reviewed["incident"]["journey_gate_requirement"],"separate_attempt_review")
            self.assertEqual(immune.listing(self.conn,self.pid,self.token,fp=fp)["events"][-1]["data"]["journey_evidence"],"recorded_reference_only")
            self.assertEqual(reviewed["incident"]["recurrence_revisions_since_review"],0)
            _,recurrence=self.record("R")
            self.assertEqual(recurrence["incident"]["fingerprint"],fp)
            self.assertEqual(recurrence["incident"]["state"],"reviewed")
            self.assertEqual(recurrence["incident"]["recurrence_revisions_since_review"],1)
            self.assertEqual(recurrence["incident"]["distinct_failed_revisions"],2)
            _,again=self.record("R")
            self.assertFalse(again["changed"])
            _,repeat_run=self.record("R2")
            self.assertEqual(repeat_run["incident"]["observation_count"],3)
            self.assertEqual(repeat_run["incident"]["distinct_failed_revisions"],2)
            self.assertEqual(repeat_run["incident"]["recurrence_revisions_since_review"],1)
            retire=immune.preview_retire(self.conn,self.pid,self.token,fp,"obsolete")
            retired=immune.retire(self.conn,self.pid,self.token,fp,"obsolete",reviewed_digest=retire["review_digest"],allow_owner=True)
            self.assertEqual(retired["incident"]["state"],"retired")
            _,after=self.record("X2")
            self.assertEqual(after["incident"]["state"],"retired")
            self.assertFalse(after["rule_activation_performed"])
            self.assertEqual(len(immune.listing(self.conn,self.pid,self.token)["incidents"]),1)
            events=immune.listing(self.conn,self.pid,self.token,fp=fp)["events"]
            self.assertEqual([x["kind"] for x in events],["observation","review","observation","observation","retire","observation"])
            self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM workspace_nodes").fetchone()[0],6)
            self.assertEqual(workspace_records.graph(self.conn,self.pid,self.token)["total_nodes"],0)
            self.assertEqual(workspace_records.search(self.conn,self.pid,self.token,"Agent Immune")["nodes"],[])
            unrelated=self.root/"unrelated";unrelated.mkdir()
            subprocess.run(["git","init","-q",str(unrelated)],env=self.env,check=True)
            other=core.register(self.conn,str(unrelated))
            self.assertEqual(immune.listing(self.conn,other["id"],other["scope_token"])["incidents"],[])
            self.assertEqual(self.git("status","--porcelain"),"")
            self.assertFalse(self.conn.execute("SELECT 1 FROM sqlite_master WHERE name='rule_library_drafts'").fetchone())
            # Real CLI projection from the persisted typed nodes, not a mock.
            result=subprocess.check_output([sys.executable,str(ROOT/"bin"/"agent-hq"),"immune","show","--fingerprint",fp],
                                           cwd=self.repo,env=self.env,text=True,timeout=10)
            self.assertEqual(json.loads(result)["incident"]["state"],"retired")

    def test_competing_review_digest_and_generic_knowledge_note_not_incident(self):
        # Generic decision cannot create a typed incident even if its body is JSON.
        workspace_records.create_node(self.conn,self.pid,self.token,"decision","Ordinary note",'{"schema":"agenthq.immune.event/1","state":"reviewed"}')
        with mock.patch.object(immune,"observe",side_effect=self.controlled_observation):
            plan=immune.preview_record(self.conn,self.pid,self.token,self.refs["X"],CASE,STEP)
            fp=plan["fingerprint"]
            gate=threading.Barrier(2)
            def attempt(_):
                with closing(core.connect(str(self.db))) as conn:
                    gate.wait(5)
                    try:
                        immune.record(conn,self.pid,self.token,self.refs["X"],CASE,STEP,reviewed_digest=plan["review_digest"],allow_owner=True)
                        return True
                    except ValueError:
                        return False
            with ThreadPoolExecutor(max_workers=2) as pool:
                self.assertEqual(sum(pool.map(attempt,range(2))),1)
            self.assertEqual(len(immune.listing(self.conn,self.pid,self.token)["incidents"]),1)
            older=immune.preview_review(self.conn,self.pid,self.token,fp,self.refs["F"],CASE,STEP)
            # Another actual recorded observation changes the reviewed revision.
            self.record("X2")
            with self.assertRaises(ValueError):
                immune.review(self.conn,self.pid,self.token,fp,self.refs["F"],CASE,STEP,reviewed_digest=older["review_digest"],allow_owner=True)
            self.assertEqual(immune.listing(self.conn,self.pid,self.token,fp=fp)["incident"]["state"],"candidate")
            self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM workspace_nodes WHERE immune_fingerprint IS NULL").fetchone()[0],1)
            self.assertEqual(workspace_records.graph(self.conn,self.pid,self.token)["total_nodes"],1)
            self.assertEqual(len(workspace_records.search(self.conn,self.pid,self.token,"Ordinary note")["nodes"]),1)

    def test_actual_receipt_adapter_shape_only(self):
        raw={"schema":qa_receipts.SCHEMA,"kind":"journey","registration":self.scope,
             "attempt":1,"base":self.shas["B"],"head":self.shas["X"],
             "manifest_sha256":self.rows[1]["manifest_sha256"],"receipt_sha256":self.refs["X"]["receipt_sha256"],
             "result":{"schema":"agenthq.journey.result/1","source":"committed_static_journey_bundle","status":"fail",
             "scenario_id":SCENARIO,"scenario_sha256":self.rows[1]["scenario_sha256"],
             "candidate":{"commit":self.shas["X"],"cases":[{"case_id":CASE,"status":"fail","report_sha256":self.rows[1]["report_sha256"],
             "steps":[{"id":STEP,"action":"expect","assertion":"text","status":"fail","matched":False,"failure_class":"assertion_mismatch"}]}]}}}
        # Only the contract shape is being exercised; actual B validator and
        # execution integration use real E2E receipts, not this test double.
        gate=types.SimpleNamespace(validate_receipt=mock.Mock(return_value=raw))
        with mock.patch.dict(sys.modules,{"agenthq.journey_gate":gate}),mock.patch.object(agenthq,"journey_gate",gate,create=True),mock.patch.object(qa_receipts,"lookup",create=True,return_value=raw):
            obs=immune.observe(self.conn,self.scope,self.refs["X"],CASE,STEP,"fail")
            self.assertEqual(obs["failure_class"],"assertion_mismatch")
            gate.validate_receipt.assert_called_once_with(self.conn,raw,require_current=False)
            raw["result"]["candidate"]["cases"][0]["steps"][0]["failure_class"]="runtime_incomplete"
            with self.assertRaises(ValueError):
                immune.observe(self.conn,self.scope,self.refs["X"],CASE,STEP,"fail")

    def test_existing_legacy_review_label_keeps_original_event_digest(self):
        # Controlled previous-version metadata fixture: no browser receipt is
        # simulated or introduced to the QA store by this compatibility check.
        with mock.patch.object(immune,"observe",side_effect=self.controlled_observation):
            _,first=self.record("X")
            fp=first["incident"]["fingerprint"]
            def legacy_preview():
                plan=immune.preview_review(self.conn,self.pid,self.token,fp,self.refs["F"],CASE,STEP)
                data=dict(plan["data"],journey_evidence="supplemental")
                prior=immune._chain(self.conn,self.pid,self.token,self.scope,fp)
                return immune._plan(self.scope,fp,prior,"review",plan["event_key"],data,"reviewed")
            plan=legacy_preview()
            result=immune._apply(self.conn,self.pid,self.token,legacy_preview,
                                 reviewed_digest=plan["review_digest"],allow_owner=True)
            nid=result["node_id"]
            before=self.conn.execute("SELECT body,immune_digest FROM workspace_nodes WHERE id=?",(nid,)).fetchone()
            view=immune.listing(self.conn,self.pid,self.token,fp=fp)
            after=self.conn.execute("SELECT body,immune_digest FROM workspace_nodes WHERE id=?",(nid,)).fetchone()
            self.assertEqual(tuple(before),tuple(after))
            self.assertEqual(view["events"][-1]["data"]["journey_evidence"],"supplemental")
            self.assertEqual(view["events"][-1]["event_digest"],result["event_digest"])
            self.assertEqual(view["incident"]["journey_evidence"],"recorded_reference_only")
            self.assertEqual(view["incident"]["journey_gate_requirement"],"separate_attempt_review")
            self.assertIn("separate attempt review",view["boundary"])
