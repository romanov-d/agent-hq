"""Reviewed incident memory over existing QA receipts and workspace decisions.

No test execution, provider access, rule activation or source mutation. The
typed event extension stores references, not a second evidence ledger.
"""
from contextlib import contextmanager
import re
import time

from . import qa_receipts, review_git, review_reports, workspace_context

MARKER = "workspace-immune/1"
EVENT_SCHEMA = "agenthq.immune.event/1"
PLAN_SCHEMA = "agenthq.immune.plan/1"
COLUMNS = ("immune_scope_digest", "immune_fingerprint", "immune_revision", "immune_event_key", "immune_digest")
INDEXES = ("workspace_immune_revision", "workspace_immune_event")
TRIGGER = "workspace_immune_immutable"
STATES = ("candidate", "reviewed", "retired")
RETIRE_REASONS = ("obsolete", "superseded", "false_positive_reviewed")
MAX_INCIDENTS = 128
MAX_EVENTS = 128
MAX_LIST = 50
ID = re.compile(r"[a-z][a-z0-9._-]{0,95}\Z")
HEX = re.compile(r"[a-f0-9]{64}\Z")
SHA = review_git.SHA


class ImmuneError(ValueError):
    pass


def need(ok, message):
    if not ok:
        raise ImmuneError(message)


def canonical(obj):
    return review_reports.canonical(obj)


def hashed(obj):
    return review_reports.digest(canonical(obj))


def hexdigest(value):
    need(type(value) is str and HEX.fullmatch(value), "Expected an exact SHA-256 digest")
    return value


def positive(value):
    need(type(value) is int and 0 < value < 2**63, "Expected one positive integer ID")
    return value


def ident(value):
    need(type(value) is str and ID.fullmatch(value), "Expected one bounded scenario, case or step ID")
    workspace_context.text(value, 96)
    return value


def scope(conn, pid, token):
    return qa_receipts.registration(conn, positive(pid), token)


def ready(conn):
    marker = conn.execute("SELECT value FROM meta WHERE key=?", (MARKER,)).fetchone()
    cols = {r[1] for r in conn.execute("PRAGMA table_info(workspace_nodes)")}.intersection(COLUMNS)
    objects = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE name IN (?,?,?)", (*INDEXES, TRIGGER))}
    need((not cols and not objects and marker is None) or
         (cols == set(COLUMNS) and objects == set((*INDEXES, TRIGGER)) and marker and marker[0] == "1"),
         "Unknown or partial incident memory schema")
    return bool(cols)


def migrate(conn):
    need(conn.in_transaction, "Incident migration requires its own transaction")
    if ready(conn):
        return
    for name in COLUMNS:
        conn.execute("ALTER TABLE workspace_nodes ADD COLUMN " + name + (" INTEGER" if name.endswith("revision") else " TEXT"))
    conn.execute("""CREATE UNIQUE INDEX workspace_immune_revision ON workspace_nodes
      (project_id,scope_token,immune_scope_digest,immune_fingerprint,immune_revision) WHERE immune_fingerprint IS NOT NULL""")
    conn.execute("""CREATE UNIQUE INDEX workspace_immune_event ON workspace_nodes
      (project_id,scope_token,immune_scope_digest,immune_fingerprint,immune_event_key) WHERE immune_fingerprint IS NOT NULL""")
    conn.execute("""CREATE TRIGGER workspace_immune_immutable BEFORE UPDATE ON workspace_nodes
      WHEN OLD.immune_fingerprint IS NOT NULL
      BEGIN SELECT RAISE(ABORT,'immutable incident memory'); END""")
    conn.execute("INSERT INTO meta(key,value) VALUES(?, '1')", (MARKER,))


@contextmanager
def write(conn):
    need(not conn.in_transaction, "Incident updates require an independent transaction")
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def _receipt(conn, ref, expected_scope):
    """Only existing locally collected typed evidence; imported text is not proof."""
    from . import journey_gate
    receipt = qa_receipts.lookup(conn, positive(ref["attempt"]), positive(ref["receipt_id"]))
    need(receipt["receipt_sha256"] == hexdigest(ref["receipt_sha256"]), "Journey receipt changed")
    journey_gate.validate_receipt(conn, receipt, require_current=False)
    need(receipt["kind"] == "journey" and receipt["schema"] == qa_receipts.SCHEMA
         and receipt["registration"] == expected_scope, "Journey receipt is not from this registration")
    return receipt


def observe(conn, expected_scope, ref, case_id, step_id, outcome):
    """Resolve one actual measured assertion from an already-recorded receipt."""
    case_id, step_id = ident(case_id), ident(step_id)
    need(outcome in ("pass", "fail"), "Expected a measured assertion outcome")
    receipt = _receipt(conn, ref, expected_scope)
    result = receipt["result"]
    need(result.get("schema") == "agenthq.journey.result/1"
         and result.get("source") == "committed_static_journey_bundle"
         and result.get("status") == outcome, "Journey is not a measured matching outcome")
    candidate = result["candidate"]
    need(candidate["commit"] == receipt["head"], "Journey source does not match checkpoint")
    matches = [c for c in candidate["cases"] if c.get("case_id") == case_id]
    need(len(matches) == 1, "Exact unique journey profile required")
    case = matches[0]
    need(case["status"] == outcome, "Selected journey profile did not reach measured outcome")
    steps = [s for s in case["steps"] if s.get("id") == step_id]
    need(len(steps) == 1, "Exact unique journey assertion required")
    step = steps[0]
    assertion = ident(step["assertion"])
    need(step["action"] == "expect" and step["status"] == outcome
         and step["matched"] is (outcome == "pass"), "Selected step is not a measured assertion outcome")
    failure = step.get("failure_class")
    need(failure == "assertion_mismatch" if outcome == "fail" else failure is None,
         "Only a measured assertion mismatch is eligible")
    need(all(type(receipt[k]) is str and SHA.fullmatch(receipt[k]) for k in ("head", "base")),
         "Full checkpoint required")
    # No raw observed text, selectors, screenshot bytes, paths, prompts or tokens.
    return dict(attempt=positive(ref["attempt"]), receipt_id=positive(ref["receipt_id"]),
                receipt_sha256=hexdigest(receipt["receipt_sha256"]),
                manifest_sha256=hexdigest(receipt["manifest_sha256"]),
                base=receipt["base"], head=receipt["head"], scenario_id=ident(result["scenario_id"]),
                scenario_sha256=hexdigest(result["scenario_sha256"]), case_id=case_id, step_id=step_id,
                assertion=assertion, outcome=outcome, failure_class=failure,
                report_sha256=hexdigest(case["report_sha256"]))


def _reference(obs):
    return {k: obs[k] for k in ("attempt", "receipt_id", "receipt_sha256")}


def _semantic(obs):
    return [obs[k] for k in ("scenario_id", "scenario_sha256", "case_id", "step_id", "assertion")]


def fingerprint(s, obs):
    need(obs["outcome"] == "fail" and obs["failure_class"] == "assertion_mismatch", "Measured mismatch required")
    return hashed(["agenthq/incident-fingerprint/1", s, *_semantic(obs), obs["failure_class"]])


def _observation_key(obs):
    return hashed(["agenthq/immune-observation/1", _reference(obs), obs["case_id"], obs["step_id"]])


def _chain(conn, pid, token, s, fp):
    hexdigest(fp)
    if not ready(conn):
        return []
    rows = conn.execute("""SELECT id,body,immune_revision,immune_event_key,immune_digest FROM workspace_nodes
        WHERE project_id=? AND scope_token=? AND immune_scope_digest=? AND immune_fingerprint=?
        ORDER BY immune_revision LIMIT ?""", (pid, token, hashed(s), fp, MAX_EVENTS + 1)).fetchall()
    need(len(rows) <= MAX_EVENTS, "Incident history exceeds retained event limit")
    events = []
    previous = None
    state = None
    keys = set()
    for i, row in enumerate(rows, 1):
        need(type(row["body"]) is str and len(row["body"].encode("utf-8")) <= 8192,
             "Invalid incident event size")
        ev = review_reports.load(row["body"].encode("utf-8"))
        fields = {"schema", "scope", "fingerprint", "revision", "previous_digest", "event_key", "kind", "state",
                  "data", "review_digest"}
        need(type(ev) is dict and set(ev) == fields and ev["schema"] == EVENT_SCHEMA
             and ev["scope"] == s and ev["fingerprint"] == fp
             and ev["revision"] == row["immune_revision"] == i and ev["previous_digest"] == previous
             and ev["event_key"] == row["immune_event_key"] and ev["event_key"] not in keys
             and hashed(ev) == row["immune_digest"], "Invalid incident event chain")
        hexdigest(ev["event_key"]);hexdigest(ev["review_digest"])
        need(ev["state"] in STATES and ev["kind"] in ("observation", "review", "retire")
             and isinstance(ev["data"], dict), "Invalid incident event")
        if ev["kind"] == "observation":
            need(ev["state"] == (state or "candidate"), "Invalid observation transition")
        elif ev["kind"] == "review":
            need(state in ("candidate", "reviewed") and ev["state"] == "reviewed", "Invalid review transition")
        else:
            need(state in ("candidate", "reviewed") and ev["state"] == "retired", "Invalid retire transition")
        state = ev["state"]
        previous = row["immune_digest"]
        keys.add(ev["event_key"])
        events.append(dict(ev, node_id=row["id"], event_digest=previous))
    return events


def _summary(events):
    if not events:
        return None
    fails = [e for e in events if e["kind"] == "observation"]
    reviews = [e for e in events if e["kind"] == "review"]
    last = reviews[-1]["revision"] if reviews else 0
    repaired = reviews[-1]["data"]["passing"]["head"] if reviews else None
    observed = {e["data"]["failure"]["head"] for e in fails}
    recurrent = {e["data"]["failure"]["head"] for e in fails if last and e["revision"] > last}
    old = {e["data"]["failure"]["head"] for e in fails if e["revision"] <= last}
    return dict(fingerprint=events[-1]["fingerprint"], state=events[-1]["state"], revision=events[-1]["revision"],
                head_event_digest=events[-1]["event_digest"], first_node_id=events[0]["node_id"],
                scenario_id=fails[0]["data"]["failure"]["scenario_id"],
                case_id=fails[0]["data"]["failure"]["case_id"], step_id=fails[0]["data"]["failure"]["step_id"],
                observation_count=len(fails), distinct_failed_revisions=len(observed),
                recurrence_revisions_since_review=len(recurrent-old), repaired_sha=repaired,
                has_observations_since_review=bool(recurrent),
                journey_evidence="recorded_reference_only" if reviews else None,
                journey_gate_requirement="separate_attempt_review",
                evidence_rechecked=False, rule_activation_performed=False, execution_authorized=False)


def listing(conn, pid, token, *, limit=25, fp=None):
    s = scope(conn, pid, token)
    need(type(limit) is int and 1 <= limit <= MAX_LIST, "Choose an incident list limit from 1 to 50")
    if fp is not None:
        events = _chain(conn, pid, token, s, fp)
        need(events, "Incident unavailable in this registration")
        return {"incident": _summary(events), "events": events, "scope": s,
                "boundary": "Historical owner decisions and receipt references; the separate attempt review determines gate requirements. Earlier immutable supplemental labels referred only to incident memory."}
    items = []
    more = False
    if ready(conn):
        rows = conn.execute("""SELECT immune_fingerprint AS fp, max(id) AS recent FROM workspace_nodes
            WHERE project_id=? AND scope_token=? AND immune_scope_digest=? AND immune_fingerprint IS NOT NULL
            GROUP BY immune_fingerprint ORDER BY recent DESC LIMIT ?""", (pid, token, hashed(s), limit + 1)).fetchall()
        more = len(rows) > limit
        for row in rows[:limit]:
            items.append(_summary(_chain(conn, pid, token, s, row["fp"])))
    return {"incidents": items, "more": more, "scope": s,
            "boundary": "Historical owner decisions and receipt references; the separate attempt review determines gate requirements. Earlier immutable supplemental labels referred only to incident memory."}


def _plan(s, fp, prior, kind, event_key, data, state):
    duplicate = next((e for e in prior if e["event_key"] == event_key), None)
    body = dict(schema=PLAN_SCHEMA, scope=s, fingerprint=fp,
                previous_digest=prior[-1]["event_digest"] if prior else None,
                expected_revision=len(prior), kind=kind, event_key=event_key, data=data, state=state,
                would_change=duplicate is None)
    return dict(body, review_digest=hashed(body), execution_authorized=False,
                rule_activation_performed=False)


def preview_record(conn, pid, token, ref, case_id, step_id):
    s = scope(conn, pid, token)
    failure = observe(conn, s, ref, case_id, step_id, "fail")
    fp = fingerprint(s, failure)
    prior = _chain(conn, pid, token, s, fp)
    return _plan(s, fp, prior, "observation", _observation_key(failure), {"failure": failure},
                 prior[-1]["state"] if prior else "candidate")


def preview_review(conn, pid, token, fp, ref, case_id, step_id, *, artifact=None):
    s = scope(conn, pid, token)
    prior = _chain(conn, pid, token, s, fp)
    need(prior and prior[-1]["state"] in ("candidate", "reviewed"), "Only an open incident may be reviewed")
    failed = next(e["data"]["failure"] for e in reversed(prior) if e["kind"] == "observation")
    # Revalidate the exact historical failure at review time, not merely its
    # cached memory description. It need not remain the latest attempt.
    actual = observe(conn, s, _reference(failed), failed["case_id"], failed["step_id"], "fail")
    need(actual == failed and fingerprint(s, actual) == fp, "Original incident evidence changed")
    passed = observe(conn, s, ref, case_id, step_id, "pass")
    need(_semantic(passed) == _semantic(failed) and passed["head"] != failed["head"],
         "Repair replay must match the failing scenario and a new checkpoint")
    from . import project_picker, workspace_records
    root = project_picker.require_scope(conn, pid, token)["path"]
    review_git.git(root, "merge-base", "--is-ancestor", failed["head"], passed["head"])
    # Optional existing tracked artifact, explicitly selected. Manifest-only
    # journey replay is valid without an invented tracked-file association.
    linked = None
    if artifact is not None:
        row = workspace_records.node(conn, pid, token, positive(artifact))
        need(row["kind"] == "artifact" and row["commit_sha"] == passed["head"],
             "Regression artifact must belong to the repaired checkpoint")
        file = review_reports.load(row["file_json"].encode("utf-8"))
        current, _ = workspace_context.read_file(root, passed["head"], file["path"], "allowed")
        need(file == current, "Regression artifact changed")
        linked = dict(node_id=artifact, blob=current["blob"], sha256=current["sha256"])
    data = {"failure": failed, "passing": passed, "regression_artifact": linked,
            "native_gate": "separate_existing_review", "journey_evidence": "recorded_reference_only"}
    key = hashed(["agenthq/immune-review/1", _observation_key(failed), _reference(passed), linked])
    return _plan(s, fp, prior, "review", key, data, "reviewed")


def preview_retire(conn, pid, token, fp, reason):
    s = scope(conn, pid, token)
    need(reason in RETIRE_REASONS, "Choose a retirement reason")
    prior = _chain(conn, pid, token, s, fp)
    need(prior, "Incident unavailable in this registration")
    if prior[-1]["state"] == "retired":
        old = next(e for e in reversed(prior) if e["kind"] == "retire")
        need(old["data"]["reason"] == reason, "Incident already retired")
        key = old["event_key"]
    else:
        key = hashed(["agenthq/immune-retire/1", fp, reason, prior[-1]["event_digest"]])
    return _plan(s, fp, prior, "retire", key, {"reason": reason}, "retired")


def _apply(conn, pid, token, preview, *, reviewed_digest, allow_owner=False):
    """Rebuild the caller-selected preview under the same transaction before insert."""
    need(allow_owner is True, "Explicit owner review required")
    hexdigest(reviewed_digest)
    with write(conn):
        plan = preview()
        need(plan["review_digest"] == reviewed_digest, "Incident review changed; inspect again")
        s = scope(conn, pid, token)
        need(plan["scope"] == s, "Incident registration changed")
        fp = plan["fingerprint"]
        prior = _chain(conn, pid, token, s, fp)
        if not plan["would_change"]:
            return dict(incident=_summary(prior), changed=False, rule_activation_performed=False)
        need(len(prior) < MAX_EVENTS, "Incident event capacity reached")
        migrate(conn)
        if not prior:
            count = conn.execute("""SELECT COUNT(DISTINCT immune_fingerprint) FROM workspace_nodes
                WHERE project_id=? AND scope_token=? AND immune_scope_digest=? AND immune_fingerprint IS NOT NULL""", (pid, token, hashed(s))).fetchone()[0]
            need(count < MAX_INCIDENTS, "Project incident capacity reached")
        body = {k: plan[k] for k in ("scope", "fingerprint", "previous_digest", "kind", "event_key",
                                     "data", "state", "review_digest")}
        body.update(schema=EVENT_SCHEMA, revision=plan["expected_revision"] + 1)
        raw = canonical(body)
        need(len(raw) <= 8192, "Incident metadata size exceeded")
        event_digest = hashed(body)
        node_id = conn.execute("""INSERT INTO workspace_nodes
          (project_id,scope_token,kind,title,body,file_json,commit_sha,created_at,
           immune_scope_digest,immune_fingerprint,immune_revision,immune_event_key,immune_digest)
          VALUES (?,?,'decision',?,?,NULL,NULL,?,?,?,?,?,?)""",
          (pid, token, "Agent Immune " + plan["kind"], raw.decode("utf-8"), time.time(), hashed(s), fp,
           body["revision"], body["event_key"], event_digest)).lastrowid
        if plan["kind"] == "review" and plan["data"]["regression_artifact"] is not None:
            conn.execute("INSERT INTO workspace_edges VALUES(?,?, 'supports',?)",
                         (plan["data"]["regression_artifact"]["node_id"], node_id, time.time()))
        events = _chain(conn, pid, token, s, fp)
        need(scope(conn, pid, token) == s, "Incident project changed")
        return dict(incident=_summary(events), changed=True, node_id=node_id, event_digest=event_digest,
                    rule_activation_performed=False, execution_authorized=False)

def record(conn, pid, token, ref, case_id, step_id, *, reviewed_digest, allow_owner=False):
    return _apply(conn, pid, token, lambda:preview_record(conn, pid, token, ref, case_id, step_id),
                  reviewed_digest=reviewed_digest, allow_owner=allow_owner)


def review(conn, pid, token, fp, ref, case_id, step_id, *, artifact=None, reviewed_digest, allow_owner=False):
    return _apply(conn, pid, token, lambda:preview_review(conn, pid, token, fp, ref, case_id, step_id,
                                                         artifact=artifact),
                  reviewed_digest=reviewed_digest, allow_owner=allow_owner)


def retire(conn, pid, token, fp, reason, *, reviewed_digest, allow_owner=False):
    return _apply(conn, pid, token, lambda:preview_retire(conn, pid, token, fp, reason),
                  reviewed_digest=reviewed_digest, allow_owner=allow_owner)
