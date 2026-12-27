"""Synthetic offline evaluation rules, oracle boundary and replay evidence."""
import copy
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from agenthq import comparative_evals as e
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"demo"))
import eval_garden as g


class ComparativeEvalsTests(unittest.TestCase):
    def setUp(self):
        self.corpus,self.dev,self.hold=g.fixtures()

    def plan(self,split="development",**kw):
        oracle=self.dev if split=="development" else self.hold
        args=dict(split=split,oracle_sha256=e.oracle_commitment(oracle),baseline=g.BASELINE,
                  candidate=g.CANDIDATE,budget=g.STANDARD)
        return e.prepare(self.corpus,**dict(args,**kw))

    def run_eval(self,plan=None,oracle=None,**kw):
        plan=plan or self.plan();oracle=oracle or self.dev
        return e.run(plan,self.corpus,oracle,e.plan_digest(plan),**dict(dict(allow_evaluate=True),**kw))

    def reject(self,reason,call,*a,**kw):
        with self.assertRaisesRegex(e.EvalError,"^"+reason+"$"):call(*a,**kw)

    def test_same_corpus_budget_no_model_and_real_counterexamples(self):
        plan=self.plan();report=self.run_eval(plan)
        a,b=report["variants"]
        self.assertEqual(a["accuracy"],dict(correct=3,total=6));self.assertEqual(b["accuracy"],dict(correct=6,total=6))
        self.assertEqual(a["counts"]["fail"],3);self.assertEqual(b["counts"]["fail"],0)
        self.assertEqual([x["id"] for x in a["cases"]],[x["id"] for x in b["cases"]])
        self.assertEqual(report["budget"],plan["budget"])
        self.assertEqual(report["usage"]["model_calls"],0)
        self.assertIsNone(report["usage"]["provider_cost_usd_micros"]);self.assertIsNone(report["usage"]["total_cost_usd_micros"])
        self.assertTrue(all(v["observed_wall_ns"]>0 for v in report["variants"]))
        self.assertEqual(len(plan["source"]["module_sha256"]),2)
        replay=e.verify(report,plan,self.corpus,self.dev,allow_replay=True)
        self.assertTrue(replay["deterministic_replay_match"]);self.assertFalse(replay["historical_timing_verified"])
        self.assertFalse(replay["historical_execution_attested"])

    def test_hidden_oracle_not_passed_to_variants_and_wrong_split_denied_before_run(self):
        plan=self.plan("holdout");original=e._run_variant;seen=[]
        def spy(cases,variant,budget):
            seen.append([x["id"] for x in cases]);raw=e.canonical(cases)
            self.assertNotIn(b'expected',raw);self.assertNotIn(self.hold["salt"].encode(),raw)
            self.assertTrue(all(c["split"]=="holdout" for c in cases))
            return original(cases,variant,budget)
        with patch.object(e,"_run_variant",side_effect=spy) as mock:
            self.reject("oracle_case_scope_mismatch",self.run_eval,plan,self.dev)
            mock.assert_not_called()
            report=self.run_eval(plan,self.hold)
            self.assertEqual(mock.call_count,2);self.assertEqual(seen[0],seen[1])
        raw=e.canonical(report)
        self.assertNotIn(self.hold["salt"].encode(),raw);self.assertNotIn(b'"expected"',raw)
        self.assertNotIn(b'"output":',raw);self.assertEqual(report["variants"][1]["accuracy"],dict(correct=9,total=9))

    def test_duplicated_input_cross_split_and_permuted_ledger_denied(self):
        c=copy.deepcopy(self.corpus);new=copy.deepcopy(c["cases"][0]);new["id"]="renamed-holdout";new["split"]="holdout"
        c["cases"].append(new);self.reject("duplicate_or_leaked_eval_input",e.validate_corpus,c)
        new["input"]["entries"].reverse();self.reject("duplicate_or_leaked_eval_input",e.validate_corpus,c)
        c=copy.deepcopy(self.corpus);c["cases"][0]["input"]["expected"]={"decision":"allow"}
        self.reject("invalid_eval_fields",e.validate_corpus,c)

    def test_strict_oracle_commitment_and_review_source_model(self):
        plan=self.plan();tampered=copy.deepcopy(self.dev);tampered["answers"][0]["expected"]["total_cents"]=1
        self.reject("oracle_commitment_or_split_changed",self.run_eval,plan,tampered)
        self.reject("explicit_eval_required",self.run_eval,plan,self.dev,allow_evaluate=False)
        self.reject("eval_review_changed",e.run,plan,self.corpus,self.dev,"0"*64,allow_evaluate=True)
        self.reject("model_execution_not_supported",self.plan,model_config={"provider":"external"})
        bad=copy.deepcopy(plan);bad["source"]["module_sha256"]["agenthq/comparative_evals.py"]="f"*64
        self.reject("eval_plan_or_source_changed",self.run_eval,bad,self.dev)
        changed=copy.deepcopy(self.corpus);changed["cases"][0]["input"]["entries"][0]["cents"]+=1
        self.reject("eval_plan_or_source_changed",e.run,plan,changed,self.dev,e.plan_digest(plan),allow_evaluate=True)

    def test_budgets_skips_and_errors_in_complete_denominator(self):
        plan=self.plan(budget=dict(g.STANDARD,max_cases=2,max_steps=1));r=self.run_eval(plan)
        for v in r["variants"]:
            self.assertEqual(v["accuracy"],{"correct":0,"total":6});self.assertEqual(v["counts"]["budget_exceeded"],2)
            self.assertEqual(v["counts"]["skipped_budget"],4);self.assertEqual(sum(v["counts"].values()),6)
        plan=self.plan()
        with patch.object(e,"_decide",side_effect=RuntimeError("fixture-internal-not-to-export")):
            r=self.run_eval(plan)
        self.assertEqual(r["variants"][0]["counts"]["error"],6)
        self.assertNotIn(b"fixture-internal",e.canonical(r))

    def test_recomputed_forged_report_and_cost_claim_denied_by_replay(self):
        plan=self.plan();report=self.run_eval(plan)
        for change in (lambda r:r["variants"][0]["accuracy"].update(correct=6),
                       lambda r:r["usage"].update(provider_cost_usd_micros=0,total_cost_usd_micros=0),
                       lambda r:r["variants"][0]["cases"].pop(),
                       lambda r:r["variants"][0]["cases"][0].update(output_commitment="0"*64)):
            forged=copy.deepcopy(report);change(forged);forged.pop("report_digest");forged["report_digest"]=e.digest(forged)
            self.reject("eval_report_replay_mismatch",e.verify,forged,plan,self.corpus,self.dev,allow_replay=True)
        # A digest is not a signature. Rehashed historical timing remains
        # explicitly unverified even if deterministic case replay matches.
        changed=copy.deepcopy(report);changed["variants"][0]["observed_wall_ns"]=0;changed.pop("report_digest");changed["report_digest"]=e.digest(changed)
        result=e.verify(changed,plan,self.corpus,self.dev,allow_replay=True)
        self.assertFalse(result["historical_timing_verified"])

    def test_strict_json_and_bad_budget_no_runner(self):
        for raw in (b'{"a":1,"a":2}',b'{"x":NaN}',b'{"x":1.0}',b'\xff'):
            with self.assertRaises(e.EvalError):e.load(raw)
        with self.assertRaises(e.EvalError):self.plan(budget=dict(g.STANDARD,max_steps=True))
        with self.assertRaises(e.EvalError):self.plan(baseline={"id":"a","harness":"arbitrary-shell"})
