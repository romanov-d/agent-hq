"""Non-authorizing runtime observations; a lease is not a process liveness check.

No OS PID, prompt, transcript, environment, session ID or lease token is exported.
Cancellation is a fenced mailbox. Only the original runner holds the child handle.
"""
import secrets
import time

from agenthq import mission

STALE_AFTER = 6.0  # supervised runner checks its child at least once per second
_KINDS = frozenset({"mission_created", "base_pinned", "task_added", "claimed", "checkpoint",
                    "attempt_finished", "lease_expired", "requeued", "verification_recorded",
                    "runtime_launch_intent", "runtime_launch_refused", "runtime_started", "runtime_stopped",
                    "runtime_cleanup_uncertain", "cancel_requested"})
_STATES = frozenset({"queued", "running", "review", "verified", "interrupted", "failed", "blocked"})


class Observation:
    """Used only by the runner, on its own connection and after a successful spawn."""
    def __init__(self, conn, job):
        self.conn, self.job = conn, job
        self.handle = secrets.token_hex(8)

    def intent(self):
        """Durable opaque pre-spawn fence; not an observed process start."""
        j=self.job
        with mission._write(self.conn):
            a=mission._leased(self.conn,j["id"],j["lease_token"])
            if not a or a["id"]!=j["attempt_id"] or self.conn.execute(
                    "SELECT 1 FROM mission_events WHERE attempt_id=? AND kind='runtime_launch_intent'",(a["id"],)).fetchone():
                raise ValueError("Stale or repeated runtime launch intent")
            mission._event(self.conn,a["mission_id"],j["id"],a["id"],"runtime_launch_intent")

    def refused(self):
        """Popen failed before returning a child handle; no fabricated runtime."""
        j=self.job
        with mission._write(self.conn):
            a=self.conn.execute("SELECT a.task_id,t.mission_id FROM mission_attempts a JOIN mission_tasks t ON t.id=a.task_id "
                                "WHERE a.id=?",(j["attempt_id"],)).fetchone()
            if (not a or a["task_id"]!=j["id"] or self.conn.execute(
                    "SELECT 1 FROM mission_runtime WHERE attempt_id=?",(j["attempt_id"],)).fetchone()
                    or not self.conn.execute("SELECT 1 FROM mission_events WHERE attempt_id=? AND kind='runtime_launch_intent'",
                                             (j["attempt_id"],)).fetchone()):
                raise ValueError("Launch refusal does not match an unobserved intent")
            mission._event(self.conn,a["mission_id"],j["id"],j["attempt_id"],"runtime_launch_refused")

    def start(self):
        j = self.job
        with mission._write(self.conn):
            a = mission._leased(self.conn, j["id"], j["lease_token"])
            if not a or a["id"] != j["attempt_id"]:
                raise ValueError("Stale run observation")
            ts = time.time()
            self.conn.execute("INSERT INTO mission_runtime(attempt_id,handle,started_at,last_ping_at)"
                              " VALUES(?,?,?,?)", (a["id"], self.handle, ts, ts))
            mission._event(self.conn, a["mission_id"], j["id"], a["id"], "runtime_started")

    def ping(self):
        """Called only after Popen.wait timed out (owned child observed running)."""
        j = self.job
        with mission._write(self.conn):
            aid = j["attempt_id"]
            self.conn.execute("UPDATE mission_runtime SET last_ping_at=? WHERE attempt_id=?"
                              " AND handle=? AND ended_at IS NULL", (time.time(), aid, self.handle))
            row = self.conn.execute("SELECT cancel_requested_at FROM mission_runtime WHERE attempt_id=?"
                                    " AND handle=?", (aid, self.handle)).fetchone()
            return bool(row and row[0] is not None)

    def stopped(self, code, *, scope="direct_child"):
        # Record ONLY a confirmed child exit, even if lease was fenced meanwhile.
        # The scope makes direct-exit evidence distinct from owned group stop;
        # neither claims absence of detached descendants.
        if scope not in ("direct_child","direct_child_eof","owned_group_signal","synthetic_cooperative"):
            raise ValueError("Unknown runtime exit evidence scope")
        if type(code) is not int:
            return
        j = self.job
        with mission._write(self.conn):
            row = self.conn.execute("UPDATE mission_runtime SET ended_at=?,exit_code=? WHERE attempt_id=?"
                                    " AND handle=? AND ended_at IS NULL",
                                    (time.time(), code, j["attempt_id"], self.handle))
            if row.rowcount:
                mission._event(self.conn, j["mission_id"], j["id"], j["attempt_id"],
                               "runtime_stopped", exit_code=code, exit_scope=scope)


    def uncertain(self):
        """Record known cleanup uncertainty, never a fabricated exit or PID."""
        j=self.job
        with mission._write(self.conn):
            aid=j["attempt_id"]
            a=self.conn.execute("SELECT a.task_id,t.mission_id FROM mission_attempts a JOIN mission_tasks t "
                                "ON t.id=a.task_id WHERE a.id=?",(aid,)).fetchone()
            if not a or a["task_id"]!=j["id"]:
                raise ValueError("Cleanup observation scope changed")
            r=self.conn.execute("SELECT handle,ended_at FROM mission_runtime WHERE attempt_id=?",(aid,)).fetchone()
            if r is not None and (r["handle"]!=self.handle or r["ended_at"] is not None):
                raise ValueError("Cleanup observation already changed")
            if not mission._cleanup_marker(self.conn,j["id"],aid):
                mission._event(self.conn,a["mission_id"],j["id"],aid,"runtime_cleanup_uncertain")


def request_cancel(conn, task_id, attempt_id):
    """Mailbox only. Never signal a PID, launch, requeue or release a lease here."""
    with mission._write(conn):
        row = conn.execute("""SELECT r.*,t.mission_id FROM mission_runtime r
           JOIN mission_attempts a ON a.id=r.attempt_id JOIN mission_tasks t ON t.id=a.task_id
           WHERE t.id=? AND a.id=? AND a.status='running' AND t.status='running'
           AND r.ended_at IS NULL AND a.lease_expires_at>?""", (task_id, attempt_id, time.time())).fetchone()
        if not row:
            raise ValueError("No matching active, supervised attempt with an unexpired lease")
        ts = row["cancel_requested_at"]
        if ts is None:
            ts = time.time()
            conn.execute("UPDATE mission_runtime SET cancel_requested_at=? WHERE attempt_id=?", (ts, attempt_id))
            mission._event(conn, row["mission_id"], task_id, attempt_id, "cancel_requested")
        return {"task_id": task_id, "attempt_id": attempt_id, "requested_at": ts, "state": "requested"}


def observations(conn, mission_id=None, at=None):
    at = time.time() if at is None else at
    sql = """SELECT r.* FROM mission_runtime r JOIN mission_attempts a ON a.id=r.attempt_id
             JOIN mission_tasks t ON t.id=a.task_id"""
    vals = () if mission_id is None else (mission_id,)
    if vals:
        sql += " WHERE t.mission_id=?"
    result = {}
    for raw in conn.execute(sql, vals):
        r = dict(raw)
        aid = r.pop("attempt_id")
        # No ending observation means unknown, even when DB status is terminal.
        r["health"] = ("ended" if r["ended_at"] is not None else
                       "recent" if 0 <= at - r["last_ping_at"] <= STALE_AFTER else "stale")
        result[aid] = r
    return result


def unobserved():
    return dict(health="unobserved", handle=None, started_at=None, last_ping_at=None,
                cancel_requested_at=None, ended_at=None, exit_code=None)


def clean_event(e):
    meta = e.get("metadata") or {}
    event = {k: e.get(k) for k in ("id", "mission_id", "task_id", "attempt_id", "created_at")}
    event["kind"] = e["kind"] if e["kind"] in _KINDS else "other"
    if meta.get("status") in _STATES:
        event["status"] = meta["status"]
    if isinstance(meta.get("passed"), bool):
        event["passed"] = meta["passed"]
    if isinstance(meta.get("sha"), str) and mission._SHA.fullmatch(meta["sha"]):
        event["sha"] = meta["sha"]
    if type(meta.get("exit_code")) is int:
        event["exit_code"] = meta["exit_code"]
    if meta.get("exit_scope") in ("direct_child","direct_child_eof","owned_group_signal","synthetic_cooperative"):
        event["exit_scope"]=meta["exit_scope"]
    return event


def handoff(conn, task_id, attempt_id=None):
    """Export a shareable, allowlisted recovery record with proof bound to its SHA."""
    task = mission.get_task(conn, task_id)
    s = mission.snapshot(conn, task["mission_id"])
    # Select from the same read snapshot; never pair a new attempt with an old status.
    task = next(t for t in s["tasks"] if t["id"] == task_id)
    aid = task["current_attempt_id"] if attempt_id is None else attempt_id
    attempt = next((r for r in s["attempts"] if r["id"] == aid and r["task_id"] == task_id), None)
    if aid is not None and not attempt:
        raise ValueError("Attempt is not part of this task")
    checkpoint = (attempt or {}).get("checkpoint_sha") or None
    historical = aid is not None and aid != task["current_attempt_id"]
    proof = []
    for p in s["evidence"]:
        if p["attempt_id"] != aid:
            continue
        stale = historical or p["sha"] != checkpoint
        proof.append({"evidence_id": p["id"], "sha": p["sha"], "passed": p["passed"],
                      "historical": stale,
                      "proof_current": not stale and bool(task["proof_current"]) and p["passed"],
                      "check_count": len(p["results"]), "created_at": p["created_at"]})
    from agenthq import planner
    return {"external_prerequisites": planner.dependency_receipts(conn,aid) if aid else [],
            "schema": 1, "mission_id": task["mission_id"], "task_id": task_id, "attempt_id": aid,
            "status": attempt["status"] if attempt else task["status"],
            "historical": historical, "proof_current": any(p["proof_current"] for p in proof),
            "checkpoint_sha": checkpoint,
            "runtime": (attempt or {}).get("runtime", unobserved()), "evidence": proof,
            "events": [clean_event(e) for e in s["events"]
                       if e["task_id"] == task_id and (attempt_id is None or e["attempt_id"] == aid)]}
