"""Frozen optimization campaign, independent held-out repetition and garden."""
import copy
import sys
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from agenthq import comparative_evals as e, optimization_lab as o
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"demo"))
import eval_garden as g


class OptimizationTests(unittest.TestCase):
    def setUp(self):
        self.c,self.d,self.h=g.fixtures()
        self.kw=dict(oracle_commitments={"development":e.oracle_commitment(self.d),"holdout":e.oracle_commitment(self.h)},
                     baseline=g.BASELINE,candidate=g.CANDIDATE,budget=g.STANDARD,repetitions=2)

    def lab(self,**kw):return o.OptimizationLab(self.c,**dict(self.kw,**kw))
    def reject(self,reason,call,*a,**kw):
        with self.assertRaisesRegex(e.EvalError,"^"+reason+"$"):call(*a,**kw)

    def test_development_freeze_and_repeated_holdout_exact_replay(self):
        lab=self.lab();self.reject("development_review_required",lab.validate_holdout,self.h,"0"*64,allow_holdout=True)
        d=lab.run_development(self.d,lab.plan_digest,allow_evaluate=True)
        self.assertEqual(lab.state,"development_complete");self.assertEqual(d["split"],"development")
        freeze=lab.freeze_digest();r=lab.validate_holdout(self.h,freeze,allow_holdout=True)
        self.assertEqual(lab.state,"holdout_used");s=r["holdout_summary"]
        self.assertEqual(s["repeats"],2);self.assertEqual(s["correct_gain_each_repeat"],[5,5]);self.assertTrue(s["all_repeated_deterministic_equal"])
        self.assertTrue(all(x["split"]=="holdout" and x["model_config"]==d["model_config"] and x["budget"]==d["budget"] for x in r["holdout_reports"]))
        result=o.verify(r,lab.plan,self.c,self.d,self.h,allow_replay=True)
        self.assertTrue(result["deterministic_replay_match"]);self.assertEqual(result["replayed_reports"],3)
        self.assertFalse(result["historical_timing_verified"])
        self.reject("frozen_holdout_already_used",lab.validate_holdout,self.h,freeze,allow_holdout=True)
        self.reject("optimization_development_already_observed",lab.run_development,self.d,lab.plan_digest,allow_evaluate=True)

    def test_wrong_split_and_freeze_no_holdout_and_no_plan_mutation(self):
        lab=self.lab()
        with patch.object(e,"_run_variant",side_effect=AssertionError("no held-out execution")):
            self.reject("oracle_case_scope_mismatch",lab.run_development,self.h,lab.plan_digest,allow_evaluate=True)
        exposed=lab.plan;exposed["holdout_plan"]["candidate"]["harness"]="direct-v1"
        self.assertEqual(lab.plan["holdout_plan"]["candidate"]["harness"],"guarded-v1")
        lab.run_development(self.d,lab.plan_digest,allow_evaluate=True);f=lab.freeze_digest()
        self.reject("explicit_holdout_review_required",lab.validate_holdout,self.h,f)
        self.reject("optimization_freeze_changed",lab.validate_holdout,self.h,"0"*64,allow_holdout=True)
        self.reject("oracle_commitment_or_split_changed",lab.validate_holdout,self.d,f,allow_holdout=True)
        self.assertEqual(lab.state,"development_complete")

    def test_concurrent_holdout_single_campaign_admission(self):
        lab=self.lab();lab.run_development(self.d,lab.plan_digest,allow_evaluate=True);f=lab.freeze_digest()
        gate=threading.Barrier(2);out=[]
        def run():
            gate.wait(timeout=10)
            try:r=lab.validate_holdout(self.h,f,allow_holdout=True);out.append(r["kind"])
            except e.EvalError as exc:out.append(str(exc))
        threads=[threading.Thread(target=run) for _ in range(2)]
        for t in threads:t.start()
        for t in threads:t.join(timeout=20)
        self.assertFalse(any(t.is_alive() for t in threads))
        self.assertCountEqual(out,["offline_optimization_report","frozen_holdout_already_used"])

    def test_forged_summary_and_changed_holdout_rejected(self):
        lab=self.lab();lab.run_development(self.d,lab.plan_digest,allow_evaluate=True)
        r=lab.validate_holdout(self.h,lab.freeze_digest(),allow_holdout=True)
        forged=copy.deepcopy(r);forged["holdout_summary"]["correct_gain_each_repeat"]=[99,99]
        forged.pop("report_digest");forged["report_digest"]=e.digest(forged)
        self.reject("optimization_report_claim_mismatch",o.verify,forged,lab.plan,self.c,self.d,self.h,allow_replay=True)
        plan=lab.plan;plan["holdout_plan"]["budget"]["max_steps"]=1
        self.reject("optimization_plan_or_source_changed",o.verify,r,plan,self.c,self.d,self.h,allow_replay=True)

    def test_garden_presets_and_new_report_destination_no_model(self):
        r=g.garden(preset="tight-budget",repetitions=2)
        self.assertEqual(r["kind"],"offline_eval_garden")
        self.assertTrue(r["replay"]["deterministic_replay_match"])
        self.assertEqual(r["report"]["holdout_reports"][0]["usage"]["model_calls"],0)
        self.assertGreater(r["report"]["holdout_reports"][0]["variants"][0]["counts"]["skipped_budget"],0)
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/"report.json"
            self.assertEqual(g.main(["--preset","tight-budget","--repetitions","2","--out",str(p)]),0)
            original=p.read_bytes()
            self.assertEqual(g.main(["--preset","tight-budget","--repetitions","2","--out",str(p)]),2)
            self.assertEqual(p.read_bytes(),original)
            self.assertNotIn(self.h["salt"].encode(),original)
