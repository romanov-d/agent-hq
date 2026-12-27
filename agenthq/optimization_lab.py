"""Frozen offline development -> blind-label holdout validation campaign.

No model execution or prompt/skill loading. The changed harness is an actual
built-in deterministic rule pack, not a measured LLM prompt optimization.
One in-memory campaign permits one frozen holdout evaluation with predeclared
repeats; true secrecy across independent users/processes needs external oracle
custody and a new holdout. This API never exposes labels or raw predictions.
"""
import copy
import hashlib
import hmac
import threading
from pathlib import Path

from . import comparative_evals as e

_LOADED_SOURCE=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
SCHEMA=1


def _check_source(ident):
    e.need(ident["module_sha256"].get("agenthq/optimization_lab.py")==_LOADED_SOURCE,"loaded_optimization_source_changed")


def create_plan(corpus,*,oracle_commitments,baseline,candidate,budget,repetitions=3,require_committed=False):
    """One fixed candidate, one exact held-out split; no hidden label access."""
    e.fields(oracle_commitments,"development holdout")
    e.hexadecimal(oracle_commitments["development"]);e.hexadecimal(oracle_commitments["holdout"])
    e.need(oracle_commitments["development"]!=oracle_commitments["holdout"],"distinct_oracle_splits_required")
    repeats=e.integer(repetitions,2,5)
    args=dict(baseline=baseline,candidate=candidate,budget=budget,require_committed=require_committed)
    development=e.prepare(corpus,split="development",oracle_sha256=oracle_commitments["development"],**args)
    holdout=e.prepare(corpus,split="holdout",oracle_sha256=oracle_commitments["holdout"],**args)
    e.need(e.canonical(development["source"])==e.canonical(holdout["source"]),"eval_source_changed")
    _check_source(development["source"])
    return dict(schema=SCHEMA,kind="frozen_offline_optimization",development_plan=development,holdout_plan=holdout,
                change={"kind":"offline_rule_pack_change","baseline":development["baseline"]["harness"],
                        "candidate":development["candidate"]["harness"],"real_prompt_or_skill_model_test":False},
                repetitions=repeats)


def plan_digest(plan):return e.digest(["agenthq-optimization-plan/1",plan])


def _fresh(plan,corpus):
    e.fields(plan,"schema kind development_plan holdout_plan change repetitions")
    d=plan["development_plan"];h=plan["holdout_plan"]
    e.need(type(d) is dict and type(h) is dict,"invalid_optimization_plan")
    d=e._fresh(d,corpus);h=e._fresh(h,corpus)
    current=create_plan(corpus,oracle_commitments={"development":d["oracle_sha256"],"holdout":h["oracle_sha256"]},
                baseline=d["baseline"],candidate=d["candidate"],budget=d["budget"],repetitions=plan["repetitions"],
                require_committed=d["require_committed"])
    e.need(hmac.compare_digest(plan_digest(current),plan_digest(plan)),"optimization_plan_or_source_changed")
    return current


def _freeze(plan,development):
    return e.digest(["agenthq-optimization-freeze/1",plan_digest(plan),development["report_digest"],
                     e.plan_digest(plan["holdout_plan"]),plan["repetitions"]])


def _summary(reports):
    need=e.need
    need(type(reports) is list and 2<=len(reports)<=5,"invalid_holdout_repeats")
    deterministic=[e.deterministic_digest(r) for r in reports]
    gains=[r["difference"]["candidate_minus_baseline_correct"] for r in reports]
    return dict(repeats=len(reports),all_repeated_deterministic_equal=len(set(deterministic))==1,
                correct_gain_each_repeat=gains,total_cases_each_repeat=[r["difference"]["total_cases"] for r in reports],
                observed_candidate_gain_all_repeats=all(g>0 for g in gains),
                no_generalization_or_model_speed_claim=True)


def _result(plan,development,freeze_digest,holdout):
    result=dict(schema=SCHEMA,kind="offline_optimization_report",plan_digest=plan_digest(plan),freeze_digest=freeze_digest,
                change=plan["change"],development=development,holdout_reports=holdout,holdout_summary=_summary(holdout),
                historical_timing_attested=False,model_usage_authorized=False,
                label_access="separate_scorer_only",execution="fixed_offline_rules_no_model")
    result["report_digest"]=e.digest(result)
    return result


class OptimizationLab:
    """Coordinator-owned campaign, not a durable or remotely trusted gate.

    Callers can create a *new* campaign, so this is not a cryptographic ban on
    future overfitting. Never tune against an exposed holdout; use new cases and
    independent oracle custody for an externally credible benchmark.
    """
    def __init__(self,corpus,*,oracle_commitments,baseline,candidate,budget,repetitions=3,require_committed=False):
        self._corpus=e.validate_corpus(corpus)
        self._plan=create_plan(self._corpus,oracle_commitments=oracle_commitments,baseline=baseline,candidate=candidate,
                               budget=budget,repetitions=repetitions,require_committed=require_committed)
        self._development=None
        self._holdout_used=False
        self._lock=threading.Lock()

    @property
    def plan(self):return copy.deepcopy(self._plan)

    @property
    def plan_digest(self):return plan_digest(self._plan)

    @property
    def state(self):return "holdout_used" if self._holdout_used else "development_complete" if self._development else "prepared"

    def run_development(self,development_oracle,reviewed_digest,*,allow_evaluate=False):
        with self._lock:
            e.need(self._development is None and not self._holdout_used,"optimization_development_already_observed")
            e.need(allow_evaluate is True,"explicit_eval_required")
            current=_fresh(self._plan,self._corpus)
            e.need(hmac.compare_digest(plan_digest(current),e.hexadecimal(reviewed_digest)),"optimization_review_changed")
            dp=current["development_plan"]
            # Only the development oracle and filter are made available at this
            # stage. Incorrect split/commitment is rejected before either runner.
            self._development=e.run(dp,self._corpus,development_oracle,e.plan_digest(dp),allow_evaluate=True)
            return copy.deepcopy(self._development)

    def freeze_digest(self):
        with self._lock:
            e.need(self._development is not None and not self._holdout_used,"development_review_required")
            return _freeze(self._plan,self._development)

    def validate_holdout(self,holdout_oracle,reviewed_freeze_digest,*,allow_holdout=False):
        with self._lock:
            e.need(allow_holdout is True,"explicit_holdout_review_required")
            e.need(not self._holdout_used,"frozen_holdout_already_used")
            e.need(self._development is not None,"development_review_required")
            current=_fresh(self._plan,self._corpus)
            frozen=_freeze(current,self._development)
            e.need(hmac.compare_digest(frozen,e.hexadecimal(reviewed_freeze_digest)),"optimization_freeze_changed")
            hp=current["holdout_plan"]
            e.need(type(holdout_oracle) is dict and holdout_oracle.get("split")=="holdout" and
                   hmac.compare_digest(e.oracle_commitment(holdout_oracle),hp["oracle_sha256"]),"oracle_commitment_or_split_changed")
            # Reserve exactly one in-memory held-out evaluation before work.
            # No retry/tuning in this campaign even if a later evaluation errors.
            self._holdout_used=True
            development=copy.deepcopy(self._development)
        reports=[e.run(hp,self._corpus,holdout_oracle,e.plan_digest(hp),allow_evaluate=True)
                 for _ in range(current["repetitions"])]
        _fresh(current,self._corpus)
        return _result(current,development,frozen,reports)


def verify(report,plan,corpus,development_oracle,holdout_oracle,*,allow_replay=False):
    """Independent local replay; never certifies historic wall time or model performance."""
    e.need(allow_replay is True,"explicit_eval_replay_required")
    e.fields(report,"schema kind plan_digest freeze_digest change development holdout_reports holdout_summary historical_timing_attested model_usage_authorized label_access execution report_digest")
    body={k:v for k,v in report.items() if k!="report_digest"}
    e.need(hmac.compare_digest(e.digest(body),e.hexadecimal(report["report_digest"])),"optimization_report_digest_mismatch")
    current=_fresh(plan,corpus);d=report["development"];h=report["holdout_reports"]
    e.need(type(h) is list and len(h)==current["repetitions"],"invalid_holdout_repeats")
    checks=[e.verify(d,current["development_plan"],corpus,development_oracle,allow_replay=True)]
    checks.extend(e.verify(r,current["holdout_plan"],corpus,holdout_oracle,allow_replay=True) for r in h)
    frozen=_freeze(current,d)
    expected=_result(current,d,frozen,h)
    e.need(hmac.compare_digest(expected["report_digest"],report["report_digest"]),"optimization_report_claim_mismatch")
    return dict(schema=SCHEMA,kind="offline_optimization_replay",replay_observed=True,
                deterministic_replay_match=all(r["deterministic_replay_match"] for r in checks),
                exact_committed_source=all(r["exact_committed_source"] for r in checks),
                historical_execution_attested=False,historical_timing_verified=False,
                replayed_reports=len(checks),recorded_report_digest=report["report_digest"])
