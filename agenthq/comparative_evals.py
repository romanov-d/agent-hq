"""Deterministic, local comparative evidence; no model, prompt or plugin execution.

Only closed synthetic developer-decision tasks and built-in offline rule packs.
Public cases go to both runners; a separate salted oracle goes only to scoring.
An exact replay can verify deterministic observations, not historical timing or
billing. No external traffic or arbitrary executable/user repository code.
"""
import copy
import hashlib
import hmac
import json
from pathlib import Path
import platform
import re
import sys
import time

from . import review_git

SCHEMA=1
SPLITS=("development","holdout")
HARNESSES=("direct-v1","guarded-v1")
MODEL={"provider":"offline-none","model":"none","configuration":"deterministic-rules-v1","seed":0}
MAX_JSON=1024*1024
_HEX=re.compile(r"[a-f0-9]{64}\Z")
_ID=re.compile(r"[a-z][a-z0-9_-]{0,47}\Z")
_SOURCE_FILES=("agenthq/comparative_evals.py","agenthq/optimization_lab.py")
_STATUSES=("pass","fail","error","budget_exceeded","timed_out","skipped_budget")
_LOADED_SOURCE=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


class EvalError(ValueError):
    """Fixed safe reason only; do not emit oracle or input values."""


def need(ok,reason):
    if not ok:raise EvalError(reason)


def fields(obj,names):
    need(type(obj) is dict and set(obj)==set(names.split()),"invalid_eval_fields")


def integer(v,lo,hi):
    need(type(v) is int and lo<=v<=hi,"invalid_eval_integer")
    return v


def ident(v):
    need(type(v) is str and _ID.fullmatch(v),"invalid_eval_id")
    return v


def hexadecimal(v):
    need(type(v) is str and _HEX.fullmatch(v),"invalid_eval_digest")
    return v


def canonical(value):
    try:raw=json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=True,allow_nan=False).encode("ascii")
    except (ValueError,TypeError,UnicodeError,RecursionError,OverflowError):raise EvalError("invalid_eval_json") from None
    need(len(raw)<=MAX_JSON,"eval_json_too_large")
    return raw


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def load(raw):
    need(type(raw) is bytes and 0<len(raw)<=MAX_JSON,"invalid_eval_json_size")
    def pairs(items):
        d=dict(items);need(len(d)==len(items),"duplicate_eval_key");return d
    def bad(_):raise EvalError("invalid_eval_number")
    try:return json.loads(raw.decode("utf-8"),object_pairs_hook=pairs,parse_float=bad,parse_constant=bad)
    except EvalError:raise
    except (ValueError,UnicodeError,RecursionError,OverflowError):raise EvalError("invalid_eval_json") from None


def source_binding(*,require_committed=False):
    """Derive own trusted module content; no caller-supplied commit/path claim.

    A dirty/imported distribution can still demonstrate local computations, but
    is visibly content-only, not backed by a verified committed source tree.
    Caller must trust this Python process and checked-out evaluator code.
    """
    root=Path(__file__).resolve().parents[1]
    files={}
    for path in _SOURCE_FILES:
        f=root/path
        try:
            need(f.resolve(strict=True)==f and f.is_file() and f.stat().st_size<=MAX_JSON,"eval_source_unavailable")
            raw=f.read_bytes();files[path]=hashlib.sha256(raw).hexdigest()
        except (OSError,RuntimeError):raise EvalError("eval_source_unavailable") from None
    need(files[_SOURCE_FILES[0]]==_LOADED_SOURCE,"loaded_eval_source_changed")
    commit=tree=None
    try:
        head=review_git.git(root,"rev-parse","--verify","HEAD^{commit}").decode("ascii").strip()
        need(review_git.SHA.fullmatch(head),"eval_source_unavailable")
        if review_git.git(root,"rev-parse","--show-toplevel").decode().strip()==str(root):
            observed={path:hashlib.sha256(review_git.git(root,"cat-file","blob",head+":"+path)).hexdigest() for path in files}
            if observed==files:
                oid=review_git.git(root,"rev-parse","--verify",head+"^{tree}").decode("ascii").strip()
                if review_git.SHA.fullmatch(oid):commit,tree=head,oid
    except (ValueError,OSError,RuntimeError,UnicodeError):pass
    need(require_committed is False or require_committed is True,"invalid_source_policy")
    need(not require_committed or commit is not None,"committed_eval_source_required")
    return {"state":"exact_committed_modules" if commit else "content_only_uncommitted",
            "commit_sha":commit,"tree_oid":tree,"module_sha256":files,
            "python":platform.python_version(),"implementation":sys.implementation.name}


def _enum(value,allowed):
    need(type(value) is str and value in allowed,"invalid_eval_choice");return value


def _task(task):
    need(type(task) is dict and "kind" in task,"invalid_eval_task")
    kind=_enum(task["kind"],("ledger","access","retry"))
    if kind=="ledger":
        fields(task,"kind entries")
        es=task["entries"];need(type(es) is list and 0<len(es)<=32,"invalid_eval_entries")
        for e in es:
            fields(e,"event_id event_type cents status")
            ident(e["event_id"]);_enum(e["event_type"],("sale","return"));integer(e["cents"],0,10**9)
            _enum(e["status"],("confirmed","pending"))
    elif kind=="access":
        fields(task,"kind role actor_tenant resource_tenant operation locked")
        _enum(task["role"],("viewer","member","admin"));ident(task["actor_tenant"]);ident(task["resource_tenant"])
        _enum(task["operation"],("read","write"));need(type(task["locked"]) is bool,"invalid_eval_flag")
    else:
        fields(task,"kind remaining error effect")
        integer(task["remaining"],0,10);_enum(task["error"],("timeout","auth","limit","bad_input"))
        _enum(task["effect"],("none","unknown","completed"))
    return copy.deepcopy(task)


def validate_corpus(corpus):
    fields(corpus,"schema corpus_id cases")
    need(type(corpus["schema"]) is int and corpus["schema"]==SCHEMA,"unsupported_eval_schema")
    ident(corpus["corpus_id"]);items=corpus["cases"]
    need(type(items) is list and 2<=len(items)<=128,"invalid_eval_case_count")
    seen=set();content={};splits=set();out=[]
    for case in items:
        fields(case,"id split input");cid=ident(case["id"]);split=_enum(case["split"],SPLITS)
        need(cid not in seen,"duplicate_eval_case_id");seen.add(cid);splits.add(split)
        task=_task(case["input"])
        # Detect identical structured inputs crossing splits even under new IDs.
        normalized=copy.deepcopy(task)
        if normalized["kind"]=="ledger":normalized["entries"].sort(key=canonical)
        ih=digest(normalized)
        need(ih not in content,"duplicate_or_leaked_eval_input")
        content[ih]=split;out.append(dict(id=cid,split=split,input=task))
    need(splits==set(SPLITS),"both_eval_splits_required")
    return dict(schema=SCHEMA,corpus_id=corpus["corpus_id"],cases=out)


def _output(value,kind):
    if kind=="ledger":
        fields(value,"state total_cents");state=_enum(value["state"],("ok","conflict"))
        if state=="ok":integer(value["total_cents"],-32*10**9,32*10**9)
        else:need(value["total_cents"] is None,"invalid_eval_output")
    else:
        fields(value,"decision");_enum(value["decision"],("allow","deny") if kind=="access" else ("retry","stop","reconcile"))
    return copy.deepcopy(value)


def _oracle(oracle,cases=None):
    fields(oracle,"schema split salt answers")
    need(type(oracle["schema"]) is int and oracle["schema"]==SCHEMA,"unsupported_eval_schema")
    _enum(oracle["split"],SPLITS);hexadecimal(oracle["salt"])
    answers=oracle["answers"]
    need(type(answers) is list and 1<=len(answers)<=128,"invalid_oracle_answers")
    keys=set();out=[]
    expected={c["id"]:c["input"]["kind"] for c in cases} if cases is not None else None
    for a in answers:
        fields(a,"id expected");cid=ident(a["id"]);need(cid not in keys,"duplicate_oracle_answer");keys.add(cid)
        if expected is not None:
            need(cid in expected,"oracle_case_scope_mismatch");v=_output(a["expected"],expected[cid])
        else:
            # Commitment only: ensure a closed typed output shape before hash.
            v=a["expected"]
            if type(v) is dict and set(v)=={"state","total_cents"}:v=_output(v,"ledger")
            else:
                fields(v,"decision")
                v=_output(v,"access" if v["decision"] in ("allow","deny") else "retry")
        out.append(dict(id=cid,expected=v))
    if expected is not None:need(keys==set(expected),"oracle_case_scope_mismatch")
    return dict(schema=SCHEMA,split=oracle["split"],salt=oracle["salt"],answers=sorted(out,key=lambda a:a["id"]))


def oracle_commitment(oracle):
    """Full salted split commitment; do not export the oracle or salt."""
    return digest(["agenthq-eval-oracle/1",_oracle(oracle)])


def _budget(b):
    fields(b,"max_cases max_steps max_input_bytes max_output_bytes case_timeout_ms run_timeout_ms")
    integer(b["max_cases"],1,128);integer(b["max_steps"],1,512)
    integer(b["max_input_bytes"],32,32768);integer(b["max_output_bytes"],8,4096)
    integer(b["case_timeout_ms"],1,1000);integer(b["run_timeout_ms"],1,10000)
    return dict(b)


def _variant(v):
    fields(v,"id harness");ident(v["id"]);_enum(v["harness"],HARNESSES);return dict(v)


def prepare(corpus,*,split,oracle_sha256,baseline,candidate,budget,model_config=None,require_committed=False):
    """Public review manifest contains no labels, prompts, executable paths or secrets."""
    c=validate_corpus(corpus);split=_enum(split,SPLITS);hexadecimal(oracle_sha256)
    model=copy.deepcopy(MODEL if model_config is None else model_config)
    need(type(model) is dict and canonical(model)==canonical(MODEL),"model_execution_not_supported")
    a,b=_variant(baseline),_variant(candidate)
    need(a["id"]!=b["id"] and a["harness"]!=b["harness"],"distinct_eval_variants_required")
    selected=[v for v in c["cases"] if v["split"]==split]
    return dict(schema=SCHEMA,source=source_binding(require_committed=require_committed),
                corpus_id=c["corpus_id"],corpus_sha256=digest(c),split=split,split_sha256=digest(selected),
                oracle_sha256=oracle_sha256,case_count=len(selected),model_config=model,
                baseline=a,candidate=b,budget=_budget(budget),require_committed=require_committed)


def plan_digest(plan):return digest(["agenthq-comparative-plan/1",plan])


def _fresh(plan,corpus):
    fields(plan,"schema source corpus_id corpus_sha256 split split_sha256 oracle_sha256 case_count model_config baseline candidate budget require_committed")
    actual=prepare(corpus,split=plan["split"],oracle_sha256=plan["oracle_sha256"],baseline=plan["baseline"],
                   candidate=plan["candidate"],budget=plan["budget"],model_config=plan["model_config"],
                   require_committed=plan["require_committed"])
    need(hmac.compare_digest(plan_digest(actual),plan_digest(plan)),"eval_plan_or_source_changed")
    return actual


class _BudgetExceeded(Exception):pass


class _Meter:
    def __init__(self,max_steps):self.max_steps=max_steps;self.steps=0
    def step(self):
        if self.steps>=self.max_steps:raise _BudgetExceeded()
        self.steps+=1


def _decide(task,harness,meter):
    """Two intentionally different deterministic implementations, no oracle.

    direct-v1 is a simple task-local baseline; guarded-v1 adds duplicate,
    tenant and uncertain-effect guards. Both implement the same public task
    contract, but neither result is a claim about a real model or general tasks.
    """
    guarded=harness=="guarded-v1";meter.step()
    if task["kind"]=="ledger":
        total=0;seen={}
        for e in task["entries"]:
            meter.step()
            if guarded:
                meter.step();value=(e["event_type"],e["cents"],e["status"])
                if e["event_id"] in seen:
                    if seen[e["event_id"]]!=value:return dict(state="conflict",total_cents=None)
                    continue
                seen[e["event_id"]]=value
            if e["status"]=="confirmed":total+=e["cents"] if e["event_type"]=="sale" else -e["cents"]
        return dict(state="ok",total_cents=total)
    if task["kind"]=="access":
        meter.step()
        if guarded:
            meter.step()
            if task["actor_tenant"]!=task["resource_tenant"]:return dict(decision="deny")
        if task["operation"]=="read":return dict(decision="allow")
        meter.step();return dict(decision="allow" if task["role"] in ("member","admin") and not task["locked"] else "deny")
    meter.step()
    if guarded:
        meter.step()
        if task["effect"]=="unknown":return dict(decision="reconcile")
        if task["effect"]=="completed":return dict(decision="stop")
    return dict(decision="retry" if task["remaining"]>0 and task["error"]=="timeout" else "stop")


def _run_variant(public_cases,variant,budget):
    """No oracle argument/path/global. Fixed bounded in-process rules only."""
    start=time.perf_counter_ns();records=[]
    for i,case in enumerate(public_cases):
        if i>=budget["max_cases"] or time.perf_counter_ns()-start>=budget["run_timeout_ms"]*10**6:
            records.append(dict(id=case["id"],state="skipped_budget",steps=0,duration_ns=0,output=None));continue
        begun=time.perf_counter_ns();meter=_Meter(budget["max_steps"]);result=None;state="observed"
        try:
            if len(canonical(case["input"]))>budget["max_input_bytes"]:raise _BudgetExceeded()
            result=_output(_decide(copy.deepcopy(case["input"]),variant["harness"],meter),case["input"]["kind"])
            if len(canonical(result))>budget["max_output_bytes"]:raise _BudgetExceeded()
        except _BudgetExceeded:state="budget_exceeded";result=None
        except Exception:state="error";result=None  # no raw exception/input in evidence
        duration=time.perf_counter_ns()-begun
        if duration>=budget["case_timeout_ms"]*10**6 or time.perf_counter_ns()-start>=budget["run_timeout_ms"]*10**6:
            state="timed_out";result=None
        records.append(dict(id=case["id"],state=state,steps=meter.steps,duration_ns=duration,output=result))
    return records,time.perf_counter_ns()-start


def _score(records,variant,oracle,duration):
    labels={a["id"]:a["expected"] for a in oracle["answers"]};salt=oracle["salt"]
    need([r["id"] for r in records] and set(r["id"] for r in records)==set(labels)
         and len(records)==len(labels),"eval_prediction_scope_mismatch")
    cases=[]
    counts={status:0 for status in _STATUSES}
    for row in records:
        state=row["state"]
        if state=="observed":state="pass" if canonical(row["output"])==canonical(labels[row["id"]]) else "fail"
        need(state in counts,"invalid_eval_outcome");counts[state]+=1
        # No expected output, raw prediction or per-answer unsalted hash leaves
        # the evaluator, even for development. The salt is only in the oracle.
        commitment=digest(["agenthq-eval-result/1",salt,row["id"],row["output"]]) if row["output"] is not None else None
        cases.append(dict(id=row["id"],status=state,steps=row["steps"],duration_ns=row["duration_ns"],output_commitment=commitment))
    return dict(variant=variant,cases=cases,counts=counts,accuracy={"correct":counts["pass"],"total":len(cases)},
                total_steps=sum(r["steps"] for r in cases),observed_wall_ns=duration)


def _usage():
    return {"model_calls":0,"input_tokens":None,"output_tokens":None,"provider_cost_usd_micros":None,
            "total_cost_usd_micros":None,"metered_model_usage":"not_applicable_no_model","authenticated_billing":False,
            "cost_coverage":"unknown_local_compute_and_human_time"}


def run(plan,corpus,oracle,reviewed_digest,*,allow_evaluate=False):
    need(allow_evaluate is True,"explicit_eval_required")
    current=_fresh(plan,corpus)
    need(hmac.compare_digest(plan_digest(current),hexadecimal(reviewed_digest)),"eval_review_changed")
    cases=[c for c in validate_corpus(corpus)["cases"] if c["split"]==current["split"]]
    # Validate labels but never give them, the salt, or their file/path to a
    # variant. Both predictions must finish before the scoring step.
    private=_oracle(oracle,cases)
    need(private["split"]==current["split"] and hmac.compare_digest(oracle_commitment(private),current["oracle_sha256"]),
         "oracle_commitment_or_split_changed")
    ar,at=_run_variant(copy.deepcopy(cases),current["baseline"],current["budget"])
    br,bt=_run_variant(copy.deepcopy(cases),current["candidate"],current["budget"])
    a,b=_score(ar,current["baseline"],private,at),_score(br,current["candidate"],private,bt)
    _fresh(current,corpus)  # refuse source/corpus drift during evaluation
    report=dict(schema=SCHEMA,kind="offline_comparative_eval",plan_digest=plan_digest(current),source=current["source"],
                split=current["split"],model_config=current["model_config"],budget=current["budget"],
                corpus_sha256=current["corpus_sha256"],oracle_sha256=current["oracle_sha256"],
                variants=[a,b],difference={"candidate_minus_baseline_correct":b["accuracy"]["correct"]-a["accuracy"]["correct"],
                                         "total_cases":len(cases)},usage=_usage(),
                timing="local_wall_observations_not_historical_attestation",execution="fixed_offline_rules_no_model")
    report["report_digest"]=digest(report)
    return report


def _deterministic(report):
    """Separate replayable case outcomes from untrusted historical timing."""
    obj=copy.deepcopy(report)
    obj.pop("report_digest",None)
    for v in obj["variants"]:
        v.pop("observed_wall_ns",None)
        for c in v["cases"]:c.pop("duration_ns",None)
    return obj


def deterministic_digest(report):return digest(_deterministic(report))


def verify(report,plan,corpus,oracle,*,allow_replay=False):
    """Checks exact shape and replays observed decisions, never attests old run times."""
    need(allow_replay is True,"explicit_eval_replay_required")
    fields(report,"schema kind plan_digest source split model_config budget corpus_sha256 oracle_sha256 variants difference usage timing execution report_digest")
    body={k:v for k,v in report.items() if k!="report_digest"}
    need(hmac.compare_digest(digest(body),hexadecimal(report["report_digest"])),"eval_report_digest_mismatch")
    need(type(report["variants"]) is list and len(report["variants"])==2,"invalid_eval_report_variants")
    for v in report["variants"]:
        fields(v,"variant cases counts accuracy total_steps observed_wall_ns")
        integer(v["observed_wall_ns"],0,10**15);need(type(v["cases"]) is list and 1<=len(v["cases"])<=128,"invalid_eval_report_cases")
        for c in v["cases"]:
            fields(c,"id status steps duration_ns output_commitment");integer(c["duration_ns"],0,10**15)
    actual=run(plan,corpus,oracle,plan_digest(plan),allow_evaluate=True)
    need(hmac.compare_digest(deterministic_digest(actual),deterministic_digest(report)),"eval_report_replay_mismatch")
    return dict(schema=SCHEMA,deterministic_replay_match=True,replay_observed=True,
                exact_committed_source=actual["source"]["state"]=="exact_committed_modules",
                historical_timing_verified=False,historical_execution_attested=False,authenticated_billing=False,
                replay_report_digest=actual["report_digest"],recorded_report_digest=report["report_digest"])
