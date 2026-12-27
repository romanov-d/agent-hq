"""Local owner dashboard overview: measured records, never a live agent census."""
from datetime import date, timedelta
import sqlite3
import time

from . import core, project_activity_metrics, usage_normalization


def _token_lanes(report):
    # Keep all distinct observation lanes. Cache and reasoning tokens are
    # subsets of input/output, and fixture/API billing estimates are not usage.
    return {
        "native": report["native_reported"],
        "legacy_import": report["legacy_operator_import"],
        "provider_requests": report["normalized_provider_export"]["requests"],
        "provider_aggregates": report["normalized_provider_export"]["attempt_aggregates"],
    }


def _merge_lane(total, lane):
    for field in ("input_total", "output_total"):
        v = lane["fields"][field]
        amount = v["reported_subset_sum"]
        if amount is not None:
            total["known"] += amount
            total["has_value"] = True
        total["missing_fields"] += v["receipts_missing_value"]
    total["observations"] += lane["receipts"]
    total["withheld"] += (lane.get("excluded_overlapping_domain_receipts", 0)
                          + lane.get("excluded_overlapping_aggregate_receipts", 0))


def report(conn, *, today=None):
    """One local read snapshot; no extra filesystem accesses or provider calls.

    Project-scoped activity and normalized usage remain the source of truth.
    Do not expose registration tokens or any invoice/cost data in the summary.
    Missing/error results are unconfirmed, never invented zeroes.
    """
    own = not conn.in_transaction
    if own:
        conn.execute("BEGIN")
    try:
        last = date.fromisoformat(today or core.today())
        first = last - timedelta(days=29)
        days = [(first + timedelta(days=i)).isoformat() for i in range(30)]
        history_daily = dict(conn.execute("""SELECT substr(started_at,1,10), count(*)
             FROM sessions WHERE substr(started_at,1,10) >= ? AND substr(started_at,1,10) <= ?
             GROUP BY substr(started_at,1,10)""", (days[0], days[-1])))
        totals = conn.execute("""SELECT count(*), count(CASE WHEN imported=1 THEN 1 END),
            count(CASE WHEN ended_at IS NULL OR ended_at='' THEN 1 END) FROM sessions""").fetchone()
        providers = [{"provider": r[0], "records": r[1]} for r in conn.execute("""
            SELECT substr(coalesce(nullif(trim(provider),''),'unknown'),1,64) AS label, count(*) AS records
            FROM sessions GROUP BY label ORDER BY records DESC, label LIMIT 8""")]
        remaining = totals[0] - sum(row["records"] for row in providers)
        if remaining:
            providers.append({"provider": "Other providers", "records": remaining})
        # Use the same exact open statuses as the task register, separately
        # from mission proof tasks, which may represent the same work.
        result = {"active_projects": conn.execute("SELECT count(*) FROM projects WHERE status='active'").fetchone()[0],
                  "open_tasks": conn.execute("SELECT count(*) FROM tasks WHERE status IN ('todo','doing','review','blocked')").fetchone()[0],
                  "sessions": {"records": totals[0], "imported": totals[1], "open_records": totals[2],
                               "providers": providers, "daily": [{"date": d, "starts": history_daily.get(d, 0)} for d in days]}}
        projects = conn.execute("""SELECT DISTINCT p.id,p.scope_token FROM projects p JOIN missions m ON m.project_id=p.id
             JOIN mission_tasks t ON t.mission_id=m.id JOIN mission_attempts a ON a.task_id=t.id""").fetchall()
        now = time.time()
        managed = claims = 0
        unavailable = False
        usage_unavailable = False
        lanes = {key: dict(known=0,has_value=False,observations=0,missing_fields=0,withheld=0)
                 for key in ("native", "legacy_import", "provider_requests", "provider_aggregates")}
        for row in projects:
            pid, token = row
            try:
                live = project_activity_metrics.report(conn, pid, token, now=now)["live"]
                managed += live["active_managed_attempts"]
                claims += live["valid_claims"]
            except (ValueError, OSError, sqlite3.Error, OverflowError, KeyError, TypeError):
                unavailable = True
            try:
                usage = usage_normalization.report(conn, pid, token, include_billing=False)
                for key, lane in _token_lanes(usage).items():
                    _merge_lane(lanes[key], lane)
            except (ValueError, OSError, sqlite3.Error, OverflowError, KeyError, TypeError):
                usage_unavailable = True
        result["managed_attempts"] = None if unavailable else managed
        result["valid_claims"] = None if unavailable else claims
        result["usage_status"] = "unavailable" if usage_unavailable else "recorded"
        result["token_sources"] = [] if usage_unavailable else [
            {"source": key, "known_tokens": str(lane["known"]) if lane["has_value"] else None,
             "observations": lane["observations"], "missing_fields": lane["missing_fields"],
             "withheld": lane["withheld"]} for key, lane in lanes.items()
            if lane["observations"] or lane["withheld"]]
        # No cross-source total; it may count the same provider request twice.
        return result
    finally:
        if own:
            conn.rollback()
