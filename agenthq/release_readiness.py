"""Exact-checkpoint readiness projection. Never authorizes a release."""
from .review_reports import canonical, digest

OUTCOMES = ("pass", "fail", "incomplete", "observed")

def summary(packet, window):
    """Summarize only the already validated packet and supplemental receipts.

    A visible supplemental failure cannot be hidden by a later passing receipt;
    truncated history cannot be marked passing. Static
    observations and fixture results never become release proof. Human approval
    is separate and is not implied by any count, verdict or imported report.
    """
    rows = []
    def add(name, state, source, reference=None, required=False):
        rows.append(dict(name=name, state=state, source=source,
                         reference=reference, required=required))
    tests = packet["tests"]
    add("Declared checks", tests["status"] if tests["status"] in ("pass","fail") else "incomplete",
        "local_mission_ledger", tests["plan_sha256"], True)
    for kind in packet["required"] or ():
        evidence = packet["artifacts"].get(kind)
        state = "incomplete"
        if evidence:
            if evidence["observed"] == "fail":
                state = "fail"
            elif evidence["observed"] == "pass" and evidence["origin"] == "local_runner":
                state = "pass"
        add(kind, state, evidence["origin"] if evidence else "missing",
            evidence.get("report_sha256") if evidence else None, True)
    bound_journey=packet["artifacts"].get("journey",{}).get("receipt_sha256")
    for r in packet.get("qa_receipts", ()):
        if bound_journey and r["kind"]=="journey" and r["receipt_sha256"]==bound_journey:
            continue  # same evidence is already the typed required row
        if r["attempt"] != packet["attempt"] or r["head"] != packet["head"] or r["base"] != packet["base"]:
            continue
        value = r["result"]["status"]
        add(r["kind"], value if value in OUTCOMES else "incomplete",
            "supplemental", r["receipt_sha256"])
    if window.get("complete") is not True:
        add("Supplemental receipt coverage", "incomplete", "bounded_history")
    totals = {s: sum(row["state"] == s for row in rows) for s in OUTCOMES}
    evidence = "fail" if packet["verdict"] == "fail" or totals["fail"] else (
        "incomplete" if packet["historical"] or packet["verdict"] != "pass" or totals["incomplete"] else "pass")
    body = dict(schema="agenthq.release-readiness/1", attempt=packet["attempt"],
                base=packet["base"], head=packet["head"], historical=packet["historical"],
                packet_sha256=packet["packet_sha256"], receipt_window=window,
                evidence_state=evidence, checks=rows, totals=totals,
                release_authorized=False, human_approval="required",
                # This tool cannot assert release-channel or remote deployment coverage.
                deployment_verified=False)
    return dict(body, readiness_sha256=digest(canonical(body)))


def report(conn, attempt):
    """Read exact legacy packet and bounded coverage in one SQLite snapshot.

    The packet body and digest are unchanged: an application upgrade must not
    invalidate already reviewed or signed evidence by adding a derived field.
    """
    from . import review_packet
    owned = not conn.in_transaction
    if owned:
        conn.execute("BEGIN")
    try:
        packet = review_packet.packet(conn, attempt)
        recorded = conn.execute("SELECT count(*) FROM qa_receipts WHERE attempt=?",(attempt,)).fetchone()[0] if review_packet.existing(conn,"qa_receipts") else 0
        displayed = len(packet.get("qa_receipts", ()))
        window = dict(recorded=recorded,displayed=displayed,complete=recorded==displayed)
        return packet, summary(packet,window)
    finally:
        if owned:
            conn.rollback()
