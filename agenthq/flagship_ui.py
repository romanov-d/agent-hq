"""Bounded, safe local project verification projection. Read-only, no execution.

The caller pins the selected registration and HEAD before and after the same
SQLite read snapshot. Each module retains its existing evidence contract.
"""
import sqlite3
from . import immune, mission, proof_attestation, qa_receipts, journey_gate

_ERRORS=(ValueError,TypeError,KeyError,AttributeError,OSError,RuntimeError,sqlite3.Error)


def _attempts(conn,pid,token,head):
    candidates=proof_attestation.list_evidence(conn,pid,token,limit=12)["items"]
    # The current row is an exact selected revision, not the most recent
    # unrelated checkout or an assertion that all project checks passed.
    current=[];archive=[]
    for row in candidates:
        if not mission._attestation_binding_current(conn,row["mission_id"],pid,token):continue
        item={k:row[k] for k in ("attempt_id","source_sha","proof_recorded","proof_current")}
        (current if head and item["source_sha"]==head else archive).append(item)
    observed=None
    if current:
        item=current[0]
        try:
            value=proof_attestation.inspect_evidence(conn,pid,token,item["attempt_id"])
            if value["source_sha"]!=head or value["attempt_id"]!=item["attempt_id"]:raise ValueError("Proof source changed")
            observed={k:value[k] for k in ("attempt_id","source_sha","verdict","tests_status","observed_checks","declared_checks","human_acceptance","human_acceptance_required","source_rechecked","packet_digest","evidence_digest")}
            gate=journey_gate.for_attempt(conn,item["attempt_id"])
            observed["journey_required"]=gate["required"]
            observed["journey_status"]=gate.get("status") if gate["required"] else None
        except _ERRORS:observed=None
    return {"current":observed,"current_candidates":current,"archive":archive,
            "state":"recorded" if observed else "unavailable" if current else "empty",
            "history_bounded":len(candidates)==12,"release_authorized":False}


def _incidents(conn,pid,token):
    result=immune.listing(conn,pid,token,limit=12)
    fields=("fingerprint","state","revision","head_event_digest","scenario_id","case_id","step_id",
            "observation_count","distinct_failed_revisions","recurrence_revisions_since_review","repaired_sha",
            "has_observations_since_review","evidence_rechecked","rule_activation_performed")
    items=[{k:row[k] for k in fields} for row in result["incidents"]]
    return {"state":"recorded" if items else "empty","items":items,"more":result["more"],
            "historical_references":True,"rule_activation_performed":False,"execution_authorized":False}


def _slop(conn,pid,token,head):
    from . import anti_slop
    if not callable(getattr(anti_slop,"project_reports",None)):
        return {"state":"unavailable","current":[],"archive":[],"supplemental":True,"recording_available":False}
    value=anti_slop.project_reports(conn,pid,token,head)
    # The receipt module validates stored source and policy. This is a second
    # narrow projection: no raw source, exception text or arbitrary paths.
    def row(r):
        coverage=r["coverage"]
        return {"commit":r["commit"],"status":r["status"],"report_sha256":r["report_sha256"],
                "policy_sha256":r["policy_sha256"],"recorded_at":r["recorded_at"],"record_sha256":r["record_sha256"],"findings_limited":r["findings_limited"],
                "unsuppressed_count":r["unsuppressed_count"],"suppressed_count":r["suppressed_count"],
                "coverage":{k:coverage[k] for k in ("complete","selected_sources","inspected_sources","omitted_groups")},
                "findings":[{"rule":f["rule"],"finding_id":f["finding_id"],"evidence_sha256":f["evidence_sha256"],
                             "suppressed":f["suppressed"],"anchor_count":f["anchor_count"],"anchors_limited":f["anchors_limited"],"anchors":[{k:a[k] for k in ("blob_oid","line","end_line")} for a in f["anchors"]]}
                            for f in r["findings"]]}
    current=[row(r) for r in value["current"]];archive=[row(r) for r in value["archive"]]
    return {"state":"recorded" if current else "empty","current":current,"archive":archive,
            "supplemental":True,"history_bounded":bool(value.get("history_truncated")),"excluded_records":value.get("excluded_invalid",0)+value.get("excluded_registration",0),"recording_available":True,"release_authorized":False}


def slop_report(conn,pid,token,head):
    try:return _slop(conn,pid,token,head)
    except _ERRORS:return {"state":"unavailable","current":[],"archive":[],"supplemental":True,"recording_available":False}


def project_report(conn,pid,token,head,binding):
    if not conn.in_transaction:raise ValueError("Flagship projection needs one read snapshot")
    try:
        journeys=qa_receipts.project_reports(conn,pid,token,head,"journey")
        journeys["state"]="recorded" if journeys["current"] else "empty"
    except _ERRORS:journeys={"state":"unavailable","current":[],"archive":[]}
    try:proof=_attempts(conn,pid,token,head)
    except _ERRORS:proof={"state":"unavailable","current":None,"current_candidates":[],"archive":[]}
    try:incidents=_incidents(conn,pid,token)
    except _ERRORS:incidents={"state":"unavailable","items":[]}
    slop={"state":"unavailable","current":[],"archive":[],"supplemental":True,"recording_available":False}
    if qa_receipts.registration(conn,pid,token)!=binding:raise ValueError("Flagship registration changed")
    return {"head":head,"registration_digest":binding["registration_digest"],"journey":journeys,
            "proof":proof,"immune":incidents,"anti_slop":slop,"release_authorized":False}
