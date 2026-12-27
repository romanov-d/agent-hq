"""Approved local native scanner and compatibility CI receipts; reuse P0 engines."""
from pathlib import Path
from .review_git import commit, require
from .review_reports import canonical,digest,keys,read,summarize,positive_run
from .qa_receipts import write_json


def exact_scope(spec,c, schema,body_fields,optional=()):
    keys(spec,("schema","base","head",*body_fields),optional)
    require(spec["schema"]==schema and spec["base"]==c["base"] and spec["head"]==c["head"],"approved manifest does not match exact selected checkpoint")


def security(c,spec,out):
    exact_scope(spec,c,"agenthq.qa.security/1",(),("osv_db",))
    cache=spec.get("osv_db")
    if cache is not None:
        require(isinstance(cache,str) and Path(cache).is_absolute(),"explicit absolute offline cache directory required")
    from .security_gate import run_security_gate
    report=run_security_gate(c["repo"],c["head"],allow_execute=True,osv_db=cache)
    file=out/"security-report.json";write_json(file,report);raw=read(file)
    norm=summarize("security",raw,digest(raw),c)
    outcome=dict(norm,status="incomplete" if norm["observed"]=="unknown" else norm["observed"],
                 source="local_native_scanners",scope="pinned Git snapshot and declared offline advisory coverage")
    return outcome,norm


def check_crash_spec(c,spec):
    exact_scope(spec,c,"agenthq.qa.crash/1",("manifest",))
    m=spec["manifest"]
    require(isinstance(m,dict),"native Crash Lab manifest required")
    producer=m.get("producer")
    require(isinstance(producer,dict),"producer missing")
    pr=producer.get("repo")
    require(isinstance(pr,str) and Path(pr).is_absolute() and Path(pr).resolve(strict=True)==Path(c["repo"]).resolve(strict=True),
            "producer must be this registered project")
    variants=producer.get("variants")
    require(isinstance(variants,dict) and variants.get("base")==c["base"] and variants.get("head")==c["head"],
            "producer variants do not match exact selected commits")
    consumers=m.get("consumers")
    require(isinstance(consumers,list) and 1<=len(consumers)<=4,"expected declared consumer list")
    for group in [producer,*consumers]:
        require(isinstance(group,dict) and isinstance(group.get("repo"),str) and Path(group["repo"]).is_absolute() and
                isinstance(group.get("variants"),dict) and group["variants"],"every repository and variant must be explicit")
        for sha in group["variants"].values():commit(group["repo"],sha)
    return m


def crash(c,spec,out):
    m=check_crash_spec(c,spec)
    native=out/"crash-manifest.json";write_json(native,m)
    from .crash_lab import run_manifest
    # Native loader validates complete grammar and case sizes before trusted execution.
    report=run_manifest(native,allow_execute=True)
    file=out/"crash-report.json";write_json(file,report);raw=read(file)
    norm=summarize("crash",raw,digest(raw),c)
    # Keep raw paths, arbitrary consumer names, inputs and observed values
    # in the private report only. The ledger may show typed per-cell counts
    # and exact source commits from the already validated native report.
    slots={};matrix=[]
    for row in report["rows"]:
        slot=slots.setdefault(row["consumer"],len(slots)+1)
        passed=sum(case["status"]=="pass" and positive_run(case["evidence"]) and canonical(case["actual"])==canonical(case["expected"]) for case in row["cases"])
        matrix.append(dict(consumer=slot,producer_variant=row["producer_variant"],consumer_variant=row["consumer_variant"],
                           producer_sha=row["producer_sha"],consumer_sha=row["consumer_sha"],cases=len(row["cases"]),passed=passed,
                           status="pass" if row["status"]=="pass" else "fail"))
    smoke=[dict(variant=x["variant"],sha=x["sha"],status="pass" if x["status"]=="pass" and positive_run(x["evidence"]) else "fail") for x in report["producer_checks"]]
    outcome=dict(norm,status=norm["observed"],scope="declared producer/consumer revisions and case matrix",matrix=matrix,smoke=smoke)
    return outcome,norm
