#!/usr/bin/env python3
"""Offline community fixture garden, public synthetic inputs/labels for reproduction.

The fixture's labels are public to maintainers, not a secret real benchmark.
They are held separately from runner inputs, which is the tested boundary.
No model account, provider key, package install or network call.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from agenthq import comparative_evals as e, optimization_lab as o

BASELINE={"id":"baseline","harness":"direct-v1"}
CANDIDATE={"id":"candidate","harness":"guarded-v1"}
STANDARD={"max_cases":128,"max_steps":256,"max_input_bytes":32768,"max_output_bytes":4096,
          "case_timeout_ms":250,"run_timeout_ms":5000}


def fixtures():
    """Independent hand-labeled small cases; don't derive labels from either algorithm."""
    cases=[];answers={"development":[],"holdout":[]}
    def add(split,cid,task,expected):
        cases.append(dict(id=cid,split=split,input=task));answers[split].append(dict(id=cid,expected=expected))
    def event(eid,amount,typ="sale",status="confirmed"):
        return dict(event_id=eid,cents=amount,event_type=typ,status=status)
    def ledger(*entries):return dict(kind="ledger",entries=list(entries))
    def total(v):return dict(state="ok",total_cents=v)
    def access(role,actor,resource,operation="read",locked=False):
        return dict(kind="access",role=role,actor_tenant=actor,resource_tenant=resource,operation=operation,locked=locked)
    def retry(remaining,error,effect):return dict(kind="retry",remaining=remaining,error=error,effect=effect)
    def decision(v):return dict(decision=v)
    d,h="development","holdout"
    add(d,"dev-ledger-normal",ledger(event("sale-a",2400),event("return-a",400,"return")),total(2000))
    add(d,"dev-ledger-retry",ledger(event("sale-b",1200),event("sale-b",1200)),total(1200))
    add(d,"dev-tenant-normal",access("member","tenant-a","tenant-a","write"),decision("allow"))
    add(d,"dev-tenant-cross",access("member","tenant-a","tenant-b","read"),decision("deny"))
    add(d,"dev-retry-normal",retry(2,"timeout","none"),decision("retry"))
    add(d,"dev-retry-unknown",retry(1,"timeout","unknown"),decision("reconcile"))
    add(h,"hold-ledger-pending",ledger(event("sale-c",900),event("return-c",300,"return"),event("pending-c",1000,status="pending")),total(600))
    add(h,"hold-ledger-conflict",ledger(event("sale-d",1000),event("sale-d",2000)),dict(state="conflict",total_cents=None))
    add(h,"hold-ledger-return-replay",ledger(event("sale-e",2300),event("return-e",500,"return"),event("return-e",500,"return")),total(1800))
    add(h,"hold-admin-foreign",access("admin","tenant-c","tenant-d","write"),decision("deny"))
    add(h,"hold-locked",access("admin","tenant-c","tenant-c","write",True),decision("deny"))
    add(h,"hold-view",access("viewer","tenant-e","tenant-e","read"),decision("allow"))
    add(h,"hold-unknown-effect",retry(3,"timeout","unknown"),decision("reconcile"))
    add(h,"hold-completed-effect",retry(4,"timeout","completed"),decision("stop"))
    add(h,"hold-provider-limit",retry(2,"limit","none"),decision("stop"))
    corpus=dict(schema=1,corpus_id="agenthq-demo-decisions",cases=cases)
    # The salts are reproducible for this PUBLIC synthetic fixture, not secrets.
    oracle={s:dict(schema=1,split=s,salt=hashlib.sha256(("agenthq-synthetic-public-oracle/1/"+s).encode()).hexdigest(),
                   answers=answers[s]) for s in (d,h)}
    return corpus,oracle[d],oracle[h]


def garden(*,preset="standard",repetitions=3,require_committed=False):
    if preset not in ("standard","tight-budget"):raise e.EvalError("unknown_garden_preset")
    public,development,holdout=fixtures()
    budget=dict(STANDARD)
    if preset=="tight-budget":budget.update(max_cases=3,max_steps=2)
    commitments={"development":e.oracle_commitment(development),"holdout":e.oracle_commitment(holdout)}
    lab=o.OptimizationLab(public,oracle_commitments=commitments,baseline=BASELINE,candidate=CANDIDATE,budget=budget,
                          repetitions=repetitions,require_committed=require_committed)
    # Explicit demo invocation provides local synthetic review only, no real model/side effects.
    lab.run_development(development,lab.plan_digest,allow_evaluate=True)
    report=lab.validate_holdout(holdout,lab.freeze_digest(),allow_holdout=True)
    replay=o.verify(report,lab.plan,public,development,holdout,allow_replay=True)
    return dict(schema=1,kind="offline_eval_garden",preset=preset,fixture_class="public_synthetic_no_model",
                campaign_plan=lab.plan,report=report,replay=replay)


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--preset",choices=("standard","tight-budget"),default="standard")
    p.add_argument("--repetitions",type=int,default=3)
    p.add_argument("--require-committed",action="store_true",help="Refuse content-only/uncommitted evaluator source")
    p.add_argument("--out",type=Path,help="Write a new private JSON report, never overwrite")
    p.add_argument("--list",action="store_true",help="List offline experiments without running")
    p.add_argument("--interactive",action="store_true",help="Choose a deterministic local experiment in a terminal")
    args=p.parse_args(argv)
    if args.list:
        print(json.dumps({"standard":"same tasks, budgets and two fixed rule packs","tight-budget":"budget skips are counted as failures to complete"}))
        return 0
    if args.interactive:
        if not sys.stdin.isatty():
            print("Interactive garden requires a terminal; use --preset instead.",file=sys.stderr)
            return 2
        print("1. Standard offline comparison\n2. Tight budget (visible skipped cases)")
        try:choice=input("Choose 1 or 2 (Enter to cancel): ").strip()
        except (EOFError,KeyboardInterrupt):return 2
        if choice not in ("1","2"):return 2
        args.preset="standard" if choice=="1" else "tight-budget"
    try:
        report=garden(preset=args.preset,repetitions=args.repetitions,require_committed=args.require_committed)
        raw=json.dumps(report,indent=2,sort_keys=True,ensure_ascii=True)+"\n"
        if args.out:
            fd=os.open(str(args.out),os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,"O_NOFOLLOW",0),0o600)
            with os.fdopen(fd,"w",encoding="utf-8") as f:f.write(raw)
            print("Offline fixture report written; no model usage.")
        else:print(raw,end="")
        return 0
    except (e.EvalError,OSError) as exc:
        print(str(exc) if isinstance(exc,e.EvalError) else "fixture report output unavailable",file=sys.stderr)
        return 2


if __name__=="__main__":raise SystemExit(main())
