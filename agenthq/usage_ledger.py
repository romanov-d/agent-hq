"""Observed mission efficiency and optional operator-imported provider usage.

Provider exports are not authenticated billing; this module never scans
transcripts, queries a provider, invents prices, or estimates saved hours.
"""
from collections import Counter, defaultdict
import hashlib
import math
import re
import time

from . import mission, project_picker, providers
from .review_reports import canonical, load, read

_FIELDS={"receipt_sha256","provider","attempt_id","reported_at","input_tokens","output_tokens",
         "cached_input_tokens","cost_usd_micros"}
MAX_RECEIPTS=500


def need(test,message):
    if not test:
        raise ValueError(message)


def validate(bundle):
    need(type(bundle) is dict and set(bundle)=={"schema","source","project_id","project_token","records"} and
         type(bundle["schema"]) is int and bundle["schema"]==1 and
         bundle["source"]=="normalized_provider_export","unsupported usage bundle")
    need(type(bundle["project_id"]) is int and 0<bundle["project_id"]<2**63 and
         isinstance(bundle["project_token"],str) and re.fullmatch(r"[a-f0-9]{32}",bundle["project_token"]),
         "explicit project identity required")
    rows=bundle["records"]
    need(type(rows) is list and 1<=len(rows)<=MAX_RECEIPTS,"invalid receipt count")
    seen=set()
    for r in rows:
        need(type(r) is dict and set(r)==_FIELDS,"invalid receipt fields")
        need(isinstance(r["receipt_sha256"],str) and re.fullmatch(r"[a-f0-9]{64}",r["receipt_sha256"]) and
             isinstance(r["provider"],str) and re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,40}",r["provider"]),
             "expected receipt fingerprint and provider")
        key=(r["provider"],r["receipt_sha256"])
        need(key not in seen,"duplicate receipt in bundle")
        seen.add(key)
        need(type(r["attempt_id"]) is int and 0<r["attempt_id"]<2**63 and
             type(r["reported_at"]) is int and 0<=r["reported_at"]<=4102444800,"invalid attempt/timestamp")
        for field in ("input_tokens","output_tokens","cached_input_tokens","cost_usd_micros"):
            v=r[field]
            need(v is None or type(v) is int and 0<=v<=10**12,"invalid reported value")
        need(r["cached_input_tokens"] is None or r["input_tokens"] is not None and
             r["cached_input_tokens"]<=r["input_tokens"],"cached tokens must be subset of reported input")
        need(any(r[f] is not None for f in ("input_tokens","output_tokens","cost_usd_micros")),
             "receipt contains no observation")
    return bundle


def digest(bundle):
    return hashlib.sha256(canonical(bundle)).hexdigest()


def _exists(conn):
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='usage_receipts'").fetchone())


def attach(conn,bundle,reviewed_digest):
    validate(bundle)
    need(reviewed_digest==digest(bundle),"usage export changed after review")
    conn.execute("BEGIN IMMEDIATE")
    try:
        project_picker.require_scope(conn,bundle["project_id"],bundle["project_token"])
        conn.execute("""CREATE TABLE IF NOT EXISTS usage_receipts(
             provider TEXT NOT NULL,receipt_sha256 TEXT NOT NULL,
             attempt_id INTEGER NOT NULL REFERENCES mission_attempts(id) ON DELETE CASCADE,
             project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
             project_token TEXT NOT NULL,recorded_at INTEGER NOT NULL,
             body TEXT NOT NULL,record_digest TEXT NOT NULL,
             PRIMARY KEY(provider,receipt_sha256))""")
        added=skipped=0
        for record in bundle["records"]:
            row=conn.execute("""SELECT m.project_id FROM mission_attempts a
                JOIN mission_tasks t ON t.id=a.task_id JOIN missions m ON m.id=t.mission_id
                WHERE a.id=?""",(record["attempt_id"],)).fetchone()
            need(row and row[0]==bundle["project_id"],"receipt attempt is outside selected project")
            body=canonical(record).decode()
            fingerprint=digest([record,bundle["project_id"],bundle["project_token"]])
            existing=conn.execute("SELECT record_digest FROM usage_receipts WHERE provider=? AND receipt_sha256=?",
               (record["provider"],record["receipt_sha256"])).fetchone()
            if existing:
                need(existing[0]==fingerprint,"receipt already recorded for a different observation")
                skipped+=1
                continue
            conn.execute("INSERT INTO usage_receipts VALUES(?,?,?,?,?,?,?,?)",
                (record["provider"],record["receipt_sha256"],record["attempt_id"],bundle["project_id"],
                 bundle["project_token"],int(time.time()),body,fingerprint))
            added+=1
        conn.commit()
        return {"added":added,"skipped":skipped,"source":"operator_imported_normalized_provider_export",
                "authenticated_billing":False}
    except BaseException:
        conn.rollback()
        raise


def _sum_known(rows,field):
    found=[r[field] for r in rows if r[field] is not None]
    return {"reported_subset_sum":sum(found) if found else None,"receipts_with_value":len(found),
            "receipts_missing_value":len(rows)-len(found)}


def _native_observations(conn,project_id,scope_token):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mission_provider_usage'").fetchone():
        return []
    rows=[]
    for row in conn.execute("""SELECT u.attempt_id,u.input_tokens,u.output_tokens,u.cached_input_tokens,
              u.reasoning_output_tokens,r.profile_json FROM mission_provider_usage u
              JOIN mission_provider_runs r ON r.attempt_id=u.attempt_id
              JOIN mission_attempts a ON a.id=u.attempt_id JOIN mission_tasks t ON t.id=a.task_id
              JOIN missions m ON m.id=t.mission_id JOIN projects p ON p.id=m.project_id
              WHERE m.project_id=? AND p.scope_token=? AND r.observed_terminal=1""",(project_id,scope_token)):
        profile=providers.validate_profile(load(row["profile_json"].encode()))
        if profile["provider"]!="codex":
            continue
        observed=providers.native_usage({k:row[k] for k in providers.USAGE_FIELDS})
        if observed is not None:
            rows.append(dict(observed,attempt_id=row["attempt_id"],provider="codex"))
    return rows


def _native_sum(rows,field):
    found=[r[field] for r in rows if r[field] is not None]
    return {"reported_subset_sum":sum(found) if found else None,"observations_with_value":len(found),
            "observations_missing_value":len(rows)-len(found)}


def _human_acceptance(conn,attempt):
    # P1 E2 optional integration. The human gate is separate from task proof.
    try:
        from . import review_queue
    except ImportError:
        return "unknown"
    try:
        value=review_queue.acceptance(conn,attempt)
        return value if value in ("accepted","changes") else "unknown"
    except (ValueError,OSError):
        return "unknown"


def report(conn,project_id,scope_token):
    own=not conn.in_transaction
    if own:
        conn.execute("BEGIN")
    try:
        project_picker.require_scope(conn,project_id,scope_token)
        mids=[r[0] for r in conn.execute("SELECT id FROM missions WHERE project_id=?",(project_id,))]
        tasks,attempts=[],[]
        for mid in mids:
            snap=mission.snapshot(conn,mid)
            tasks.extend(snap["tasks"])
            attempts.extend(snap["attempts"])
        attempt_ids={a["id"] for a in attempts}
        counts=Counter(a["task_id"] for a in attempts)
        duration=[]
        for a in attempts:
            r=a.get("runtime") or {}
            start,end=r.get("started_at"),r.get("ended_at")
            if type(start) in (float,int) and type(end) in (float,int) and math.isfinite(start) and math.isfinite(end) and end>=start:
                duration.append(end-start)
        verified=[t for t in tasks if t["proof_current"]]
        # Bound costly current-review validation. Older/current remaining records
        # are explicitly unknown, not silently counted as accepted or rejected.
        selected=sorted(verified,key=lambda t:t["current_attempt_id"],reverse=True)[:500]
        human=Counter(_human_acceptance(conn,t["current_attempt_id"]) for t in selected)
        human["unknown"]+=len(verified)-len(selected)
        receipts=[]
        if _exists(conn):
            for row in conn.execute("""SELECT body FROM usage_receipts WHERE project_id=? AND project_token=?
                 ORDER BY recorded_at,provider,receipt_sha256""",(project_id,scope_token)):
                receipts.append(load(row[0].encode()))
        by=defaultdict(list)
        for r in receipts:
            by[r["provider"]].append(r)
        fields=("input_tokens","output_tokens","cached_input_tokens","cost_usd_micros")
        native=_native_observations(conn,project_id,scope_token)
        native_attempts={r["attempt_id"] for r in native}
        operator_attempts={r["attempt_id"] for r in receipts}
        reported_attempts=native_attempts|operator_attempts
        imported_totals={f:_sum_known(receipts,f) for f in fields}
        return {"schema":1,"project_id":project_id,"source":"local_mission_observations_and_explicit_imports",
                "missions":len(mids),"tasks":len(tasks),"attempted_tasks":len(counts),"attempts":len(attempts),
                "retry_attempts":sum(max(0,n-1) for n in counts.values()),
                "tasks_with_retries":sum(n>1 for n in counts.values()),
                "retry_task_fraction":sum(n>1 for n in counts.values())/len(counts) if counts else None,
                "observed_runtime_seconds":round(sum(duration),3) if duration else None,
                "attempts_with_completed_runtime":len(duration),
                "attempts_without_completed_runtime":len(attempts)-len(duration),
                "current_verified_tasks":len(verified),"human_accepted_current_tasks":human["accepted"],
                "human_requested_changes_current_verified_tasks":human["changes"],
                "human_decision_unknown_current_verified_tasks":human["unknown"],
                "human_acceptance_validation_limit":500,"merged_changes":None,
                "usage_source":"native_terminal_observations_and_operator_imported_normalized_provider_exports",
                "authenticated_billing":False,
                "usage_receipts":len(receipts),"native_usage_observations":len(native),
                "attempts_with_native_reported_usage":len(native_attempts & attempt_ids),
                "attempts_with_operator_imported_usage":len(operator_attempts & attempt_ids),
                "attempts_with_overlapping_sources":len(native_attempts & operator_attempts & attempt_ids),
                "attempts_with_reported_usage":len(reported_attempts & attempt_ids),
                "attempts_without_reported_usage":len(attempt_ids-reported_attempts),
                "cross_source_totals_combined":False,
                "native_reported":{f:_native_sum(native,f) for f in providers.USAGE_FIELDS},
                # 'reported' remains the backward-compatible import-only view;
                # a receipt may overlap a native terminal event. Never add them.
                "reported":imported_totals,"operator_import":imported_totals,
                "by_provider":{k:{"receipts":len(v),**{f:_sum_known(v,f) for f in fields}} for k,v in sorted(by.items())},
                "total_cost_usd_micros":None,"total_tokens":None,"saved_hours":None}
    finally:
        if own:
            conn.rollback()


def load_bundle(path):
    return validate(load(read(path,2*1024*1024)))
