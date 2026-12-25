"""Transactional local missions. Workers report checkpoints; only a checker verifies.

Each mutation takes the SQLite write lock BEFORE reading state and time. Claim
tokens are attempt-specific, stored as digests, and never included in snapshots.
Fencing protects database updates; it cannot stop a process writing to its
filesystem. Runners must isolate attempts. This module never executes commands.
"""
import contextlib
import hashlib
import hmac
import json
import os
import re
import secrets
import time

_TERMINALS = ("review", "interrupted", "failed", "blocked")
_RETRY = ("interrupted", "failed", "blocked")
_SHA = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})\Z")
_ATTEMPT_FIELDS = ("a.id,a.task_id,t.mission_id,a.owner,a.status,a.lease_expires_at,"
                   "a.created_at,a.ended_at,a.checkpoint_sha,a.worktree,a.summary,a.session_id")
# Latest attempt wins. A historic verdict or a worker-reported status cannot
# verify a new checkpoint. The same predicate gates counts and dependencies.
def _proof_current(alias):
    # alias is always an internal SQL alias, never request input.
    return f"""({alias}.status='verified' AND EXISTS (
 SELECT 1 FROM mission_attempts pa JOIN mission_evidence pe ON pe.attempt_id=pa.id
 WHERE pa.id=(SELECT max(last.id) FROM mission_attempts last WHERE last.task_id={alias}.id)
 AND pa.status='verified' AND pa.checkpoint_sha!='' AND pa.checkpoint_sha=pe.sha AND pe.passed=1))"""


_TASK_FIELDS = """t.id,t.mission_id,m.project_id,t.title,t.body,t.priority,t.status,t.created_at,
 t.checks_json,t.max_attempts,
 (SELECT max(a.id) FROM mission_attempts a WHERE a.task_id=t.id) AS current_attempt_id,
 (SELECT count(*) FROM mission_attempts a WHERE a.task_id=t.id) AS attempt_count,
 (SELECT a.lease_expires_at FROM mission_attempts a WHERE a.task_id=t.id
  AND a.status='running' LIMIT 1) AS active_lease_expires_at"""
_TASK_FIELDS += ", " + _proof_current("t") + " AS proof_current"
_TASK_QUERY = "SELECT " + _TASK_FIELDS + " FROM mission_tasks t JOIN missions m ON m.id=t.mission_id"


@contextlib.contextmanager
def _write(conn):
    # No nested implicit commit of a calling application's transaction.
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def _text(x, name, limit, required=False):
    if not isinstance(x, str) or "\0" in x or len(x) > limit or (required and not x.strip()):
        raise ValueError("Invalid " + name)
    return x


def _integer(x, name, low, high):
    if type(x) is not int or not low <= x <= high:
        raise ValueError("Invalid " + name)
    return x


def _seconds(x, max_seconds, name):
    if type(x) not in (int, float) or not 0 < x <= max_seconds:
        raise ValueError("Invalid " + name)
    return x


def _json(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _checks(checks):
    if not isinstance(checks, (tuple, list)) or len(checks) > 32:
        raise ValueError("Invalid checks")
    clean = []
    for c in checks:
        if not isinstance(c, dict) or set(c) - {"argv", "timeout"}:
            raise ValueError("Invalid check")
        argv = c.get("argv")
        if not isinstance(argv, (tuple, list)) or not 1 <= len(argv) <= 64:
            raise ValueError("Invalid check argv")
        clean.append({"argv": [_text(a, "check argument", 2048, i == 0) for i, a in enumerate(argv)],
                      "timeout": _seconds(c.get("timeout", 60), 3600, "check timeout")})
    if len(_json(clean)) > 32768:
        raise ValueError("Checks too large")
    return clean


def _one(conn, sql, args, label):
    row = conn.execute(sql, args).fetchone()
    if row is None:
        raise ValueError("Unknown " + label)
    return dict(row)


def _event(conn, mid, tid, aid, kind, **metadata):
    # Call sites use bounded server-defined metadata, not worker messages or task bodies.
    conn.execute("INSERT INTO mission_events(mission_id,task_id,attempt_id,kind,created_at,metadata_json)"
                 " VALUES(?,?,?,?,?,?)", (mid, tid, aid, kind, time.time(), _json(metadata)))


def _mission_rows(conn, where="", args=()):
    sql = f"""SELECT m.id,m.project_id,m.title,m.created_at,m.base_sha,
 count(t.id) AS task_count,
 count(CASE WHEN {_proof_current('t')} THEN 1 END) AS verified_count,
 CASE WHEN count(t.id)=0 THEN 'queued'
      WHEN count(t.id)=count(CASE WHEN {_proof_current('t')} THEN 1 END) THEN 'verified'
      WHEN count(CASE WHEN t.status='running' THEN 1 END)>0 THEN 'running'
      WHEN count(CASE WHEN t.status='review' OR (t.status='verified' AND NOT {_proof_current('t')}) THEN 1 END)>0 THEN 'review'
      WHEN count(CASE WHEN t.status='failed' THEN 1 END)>0 THEN 'failed'
      WHEN count(CASE WHEN t.status='interrupted' THEN 1 END)>0 THEN 'interrupted'
      WHEN count(CASE WHEN t.status='blocked' THEN 1 END)>0 THEN 'blocked'
      ELSE 'queued' END AS status
 FROM missions m LEFT JOIN mission_tasks t ON t.mission_id=m.id"""
    return [dict(r) for r in conn.execute(sql + where + " GROUP BY m.id ORDER BY m.id", args)]


def get_mission(conn, mission_id):
    rows = _mission_rows(conn, " WHERE m.id=?", (mission_id,))
    if not rows:
        raise ValueError("Unknown mission")
    return rows[0]


def list_missions(conn, project_id):
    return _mission_rows(conn, " WHERE m.project_id=?", (project_id,))


def create_mission(conn, project_id, title):
    title = _text(title, "mission title", 256, True)
    with _write(conn):
        _one(conn, "SELECT id FROM projects WHERE id=?", (project_id,), "project")
        mid = conn.execute("INSERT INTO missions(project_id,title,created_at) VALUES(?,?,?)",
                           (project_id, title, time.time())).lastrowid
        _event(conn, mid, None, None, "mission_created")
        return get_mission(conn, mid)


def pin_base(conn, mission_id, sha):
    """Pin one full Git hash for this mission; no subsequent runner changes it.

    The runner validates Git ownership before using this hash. Manual worker
    claims remain independent of repository tools.
    """
    if not isinstance(sha, str) or not _SHA.fullmatch(sha):
        raise ValueError("Mission base requires a full git commit SHA")
    with _write(conn):
        row = _one(conn, "SELECT base_sha FROM missions WHERE id=?", (mission_id,), "mission")
        if row["base_sha"]:
            return row["base_sha"]
        conn.execute("UPDATE missions SET base_sha=? WHERE id=?", (sha, mission_id))
        _event(conn, mission_id, None, None, "base_pinned", sha=sha)
        return sha


def _is_expired(status, deadline, at):
    return status == "running" and deadline is not None and deadline <= at


def _task(row, deps, at=None):
    result = dict(row)
    result["proof_current"] = bool(result["proof_current"])
    result["checks"] = json.loads(result.pop("checks_json"))
    result["depends_on"] = deps
    result["lease_expired"] = _is_expired(result["status"], result.pop("active_lease_expires_at"),
                                         time.time() if at is None else at)
    return result


def get_task(conn, task_id):
    row = _one(conn, _TASK_QUERY + " WHERE t.id=?", (task_id,), "mission task")
    deps = [r[0] for r in conn.execute("SELECT requires_id FROM mission_dependencies WHERE task_id=?"
                                       " ORDER BY requires_id", (task_id,))]
    return _task(row, deps)


def _attempt(row, at=None):
    item = dict(row)
    item["lease_expired"] = _is_expired(item["status"], item["lease_expires_at"],
                                       time.time() if at is None else at)
    return item


def get_attempt(conn, attempt_id):
    return _attempt(_one(conn, "SELECT " + _ATTEMPT_FIELDS + " FROM mission_attempts a JOIN mission_tasks t"
                         " ON t.id=a.task_id WHERE a.id=?", (attempt_id,), "mission attempt"))


def add_task(conn, mission_id, title, body="", priority=2, depends_on=(), checks=(), max_attempts=3):
    title = _text(title, "task title", 256, True)
    body = _text(body, "task body", 32768)
    priority = _integer(priority, "priority", 0, 3)
    _integer(max_attempts, "max attempts", 1, 10)
    checks = _checks(checks)
    if not isinstance(depends_on, (list, tuple)) or len(depends_on) > 128:
        raise ValueError("Invalid dependencies")
    deps = sorted({_integer(d, "dependency id", 1, 2**63 - 1) for d in depends_on})
    with _write(conn):
        _one(conn, "SELECT id FROM missions WHERE id=?", (mission_id,), "mission")
        # Only existing nodes may be predecessors; without mutable edges the graph stays acyclic.
        for d in deps:
            if not conn.execute("SELECT id FROM mission_tasks WHERE id=? AND mission_id=?",
                                (d, mission_id)).fetchone():
                raise ValueError("Dependency not in this mission")
        tid = conn.execute("INSERT INTO mission_tasks(mission_id,title,body,priority,checks_json,"
                           "max_attempts,created_at) VALUES(?,?,?,?,?,?,?)",
                           (mission_id, title, body, priority, _json(checks), max_attempts, time.time())).lastrowid
        conn.executemany("INSERT INTO mission_dependencies(task_id,requires_id) VALUES(?,?)",
                         [(tid, d) for d in deps])
        _event(conn, mission_id, tid, None, "task_added", dependencies=len(deps), checks=len(checks))
        return get_task(conn, tid)


def claim_next(conn, mission_id, owner, lease_seconds=60):
    _text(owner, "worker name", 128, True)
    _seconds(lease_seconds, 86400, "lease")
    with _write(conn):
        _one(conn, "SELECT id FROM missions WHERE id=?", (mission_id,), "mission")
        # Fence abandoned owners after their deadline, even when the queue is empty.
        # This only persists interruption; claiming again always requires requeue.
        _expire(conn, mission_id=mission_id)
        ready = conn.execute("""SELECT t.id FROM mission_tasks t
          WHERE t.mission_id=? AND t.status='queued'
            AND (SELECT count(*) FROM mission_attempts a WHERE a.task_id=t.id) < t.max_attempts
            AND NOT EXISTS (SELECT 1 FROM mission_dependencies d JOIN mission_tasks dep ON dep.id=d.requires_id
                            WHERE d.task_id=t.id AND NOT {proof})
          ORDER BY t.priority,t.id LIMIT 1""".format(proof=_proof_current("dep")), (mission_id,)).fetchone()
        if not ready:
            return None
        tid = ready[0]
        # Only committed checkpoints can be recovery anchors; no fabricated worktrees or SHAs.
        prev = conn.execute("""SELECT id AS attempt_id,checkpoint_sha AS sha,worktree,summary,session_id
          FROM mission_attempts WHERE task_id=? AND checkpoint_sha!='' ORDER BY id DESC LIMIT 1""", (tid,)).fetchone()
        token, ts = secrets.token_urlsafe(32), time.time()
        aid = conn.execute("INSERT INTO mission_attempts(task_id,owner,status,lease_digest,"
                           "lease_expires_at,created_at) VALUES(?,?,'running',?,?,?)",
                           (tid, owner, hashlib.sha256(token.encode()).hexdigest(), ts+lease_seconds, ts)).lastrowid
        conn.execute("UPDATE mission_tasks SET status='running' WHERE id=?", (tid,))
        _event(conn, mission_id, tid, aid, "claimed")
        task = get_task(conn, tid)
        task.update(task_id=tid, attempt_id=aid, lease_token=token, owner=owner, lease_expires_at=ts+lease_seconds,
                    previous_checkpoint=dict(prev) if prev else None)
        return task


def _leased(conn, tid, token):
    if not isinstance(token, str) or not 1 <= len(token) <= 128:
        return None
    row = conn.execute("""SELECT a.id,a.lease_digest,a.checkpoint_sha,t.mission_id
        FROM mission_attempts a JOIN mission_tasks t ON t.id=a.task_id
        WHERE a.task_id=? AND a.status='running' AND t.status='running' AND a.lease_expires_at>?""",
                       (tid, time.time())).fetchone()
    if row and hmac.compare_digest(row["lease_digest"], hashlib.sha256(token.encode()).hexdigest()):
        return row
    return None


def heartbeat(conn, task_id, lease_token, lease_seconds=60):
    _seconds(lease_seconds, 86400, "lease")
    with _write(conn):
        a = _leased(conn, task_id, lease_token)
        if not a:
            return False
        conn.execute("UPDATE mission_attempts SET lease_expires_at=? WHERE id=?",
                     (time.time()+lease_seconds, a["id"]))
        return True


def checkpoint(conn, task_id, lease_token, sha, worktree, summary="", session_id=""):
    if not isinstance(sha, str) or not _SHA.fullmatch(sha):
        raise ValueError("Checkpoint requires a full git commit SHA")
    _text(worktree, "worktree", 4096, True)
    if not os.path.isabs(worktree):
        raise ValueError("Checkpoint requires an absolute worktree")
    _text(summary, "checkpoint summary", 512)
    _text(session_id, "session id", 256)
    with _write(conn):
        a = _leased(conn, task_id, lease_token)
        if not a:
            raise ValueError("Stale lease")
        conn.execute("UPDATE mission_attempts SET checkpoint_sha=?,worktree=?,summary=?,session_id=? WHERE id=?",
                     (sha, worktree, summary, session_id, a["id"]))
        _event(conn, a["mission_id"], task_id, a["id"], "checkpoint", sha=sha)
        return get_attempt(conn, a["id"])


def _finish(conn, tid, aid, mid, status, kind):
    conn.execute("UPDATE mission_attempts SET status=?,ended_at=?,lease_digest=NULL,lease_expires_at=NULL WHERE id=?",
                 (status, time.time(), aid))
    conn.execute("UPDATE mission_tasks SET status=? WHERE id=?", (status, tid))
    _event(conn, mid, tid, aid, kind, status=status)


def finish_attempt(conn, task_id, lease_token, status, message=""):
    if status not in _TERMINALS:
        raise ValueError("Invalid finish status")
    _text(message, "worker message", 1024)  # Not persisted: caller output can contain secrets.
    with _write(conn):
        a = _leased(conn, task_id, lease_token)
        if not a:
            raise ValueError("Stale lease")
        if status == "review" and not a["checkpoint_sha"]:
            raise ValueError("Review requires a checkpoint")
        _finish(conn, task_id, a["id"], a["mission_id"], status, "attempt_finished")
        return get_task(conn, task_id)


def _expire(conn, mission_id=None, task_id=None):
    """Sweep under an already-held write lock; live leases may not be revoked."""
    sql = """SELECT a.id,a.task_id,t.mission_id FROM mission_attempts a
      JOIN mission_tasks t ON t.id=a.task_id WHERE a.status='running' AND a.lease_expires_at<=?"""
    args = [time.time()]
    if mission_id is not None:
        sql += " AND t.mission_id=?"
        args.append(mission_id)
    if task_id is not None:
        sql += " AND a.task_id=?"
        args.append(task_id)
    expired = conn.execute(sql, args).fetchall()
    for a in expired:
        _finish(conn, a["task_id"], a["id"], a["mission_id"], "interrupted", "lease_expired")
    return len(expired)


def expire_leases(conn, mission_id=None):
    with _write(conn):
        return _expire(conn, mission_id=mission_id)


def requeue(conn, task_id, expected_attempt=None):
    with _write(conn):
        if expected_attempt is not None and get_task(conn, task_id)["current_attempt_id"] != expected_attempt:
            raise ValueError("Attempt changed; refresh before retrying")
        _expire(conn, task_id=task_id)
        task = get_task(conn, task_id)
        if task["status"] not in _RETRY:
            raise ValueError("Only interrupted, failed, blocked or expired tasks can be requeued")
        if task["attempt_count"] >= task["max_attempts"]:
            raise ValueError("Attempt limit reached")
        conn.execute("UPDATE mission_tasks SET status='queued' WHERE id=?", (task_id,))
        _event(conn, task["mission_id"], task_id, task["current_attempt_id"], "requeued")
        return get_task(conn, task_id)


def _proof_rows(checks, results, passed):
    """Match the ordered evidence to the entire check plan (or a failed prefix)."""
    if type(passed) is not bool or not checks or not isinstance(results, (list, tuple)):
        raise ValueError("A verdict and a nonempty check plan are required")
    if not 1 <= len(results) <= len(checks) or (passed and len(results) != len(checks)):
        raise ValueError("Evidence does not cover the check plan")
    clean, all_ok = [], True
    for spec, raw in zip(checks, results):
        if not isinstance(raw, dict) or raw.get("argv") != spec["argv"] or "exit_code" not in raw:
            raise ValueError("Evidence does not match the declared command")
        ec = raw["exit_code"]
        if ec is not None:
            _integer(ec, "exit code", -(2**31), 2**32-1)
        timed_out = raw.get("timed_out", False)
        if type(timed_out) is not bool:
            raise ValueError("Invalid timeout evidence")
        truncated = raw.get("output_truncated", False)
        if type(truncated) is not bool:
            raise ValueError("Invalid output truncation flag")
        ok = ec == 0 and not timed_out and not truncated
        if "passed" in raw and raw["passed"] is not ok:
            raise ValueError("Check result contradicts exit status")
        row = dict(argv=spec["argv"], exit_code=ec, timed_out=timed_out, passed=ok)
        if "duration_ms" in raw:
            row["duration_ms"] = _integer(raw["duration_ms"], "duration", 0, 2**53-1)
        if "output_bytes" in raw:
            row["output_bytes"] = _integer(raw["output_bytes"], "byte count", 0, 2**53-1)
        if "tool_version" in raw:
            version = raw["tool_version"]
            if not isinstance(version, str) or not re.fullmatch(r"[a-zA-Z0-9 .()+_-]{1,96}", version):
                raise ValueError("Invalid checker version")
            row["tool_version"] = version
        if "output_sha256" in raw:
            digest = raw["output_sha256"]
            if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
                raise ValueError("Invalid output digest")
            row["output_sha256"] = digest
        if "output_truncated" in raw:
            row["output_truncated"] = truncated
        # Never store unknown fields, stdout/stderr, or credentials from the environment.
        clean.append(row)
        all_ok = all_ok and ok
    if passed != all_ok:
        raise ValueError("Verification verdict contradicts results")
    return clean


def record_verification(conn, task_id, attempt_id, sha, passed, results):
    """Internal trusted checker's persistence boundary. Not an HTTP, CLI or MCP action."""
    with _write(conn):
        task = get_task(conn, task_id)
        if task["status"] != "review" or task["current_attempt_id"] != attempt_id:
            raise ValueError("Verification requires the current review attempt")
        a = get_attempt(conn, attempt_id)
        if a["status"] != "review" or not a["checkpoint_sha"] or sha != a["checkpoint_sha"]:
            raise ValueError("Checkpoint SHA does not match the reviewed attempt")
        clean = _proof_rows(task["checks"], results, passed)
        conn.execute("INSERT INTO mission_evidence(attempt_id,sha,passed,results_json,created_at)"
                     " VALUES(?,?,?,?,?)", (attempt_id, sha, int(passed), _json(clean), time.time()))
        status = "verified" if passed else "failed"
        conn.execute("UPDATE mission_attempts SET status=? WHERE id=?", (status, attempt_id))
        conn.execute("UPDATE mission_tasks SET status=? WHERE id=?", (status, task_id))
        _event(conn, task["mission_id"], task_id, attempt_id, "verification_recorded",
               passed=passed, sha=sha, checks=len(clean))
        return get_task(conn, task_id)


def snapshot(conn, mission_id=None):
    """One consistent read. Do not expose claim capabilities, digests or raw task prompts."""
    own_read = not conn.in_transaction
    if own_read:
        conn.execute("BEGIN")
    try:
        args = () if mission_id is None else (mission_id,)
        at = time.time()  # all expiry indicators use the same observation time
        def where(alias):
            return "" if mission_id is None else " WHERE %s=?" % alias
        missions = _mission_rows(conn, where("m.id"), args)
        if mission_id is not None and not missions:
            raise ValueError("Unknown mission")
        deps = {}
        for r in conn.execute("SELECT d.task_id,d.requires_id FROM mission_dependencies d JOIN mission_tasks t"
                              " ON t.id=d.task_id" + where("t.mission_id") + " ORDER BY d.requires_id", args):
            deps.setdefault(r[0], []).append(r[1])
        tasks = []
        for r in conn.execute(_TASK_QUERY + where("t.mission_id") + " ORDER BY t.id", args):
            t = _task(r, deps.get(r["id"], []), at)
            del t["body"]
            tasks.append(t)
        attempts = [_attempt(r, at) for r in conn.execute("SELECT " + _ATTEMPT_FIELDS +
                    " FROM mission_attempts a JOIN mission_tasks t ON t.id=a.task_id" +
                    where("t.mission_id") + " ORDER BY a.id", args)]
        from agenthq import run_monitor
        runtimes = run_monitor.observations(conn, mission_id, at)
        for attempt in attempts:
            attempt["runtime"] = runtimes.get(attempt["id"]) or run_monitor.unobserved()
        events = []
        for r in conn.execute("SELECT id,mission_id,task_id,attempt_id,kind,created_at,metadata_json "
                              "FROM mission_events" + where("mission_id") + " ORDER BY id", args):
            item = dict(r)
            item["metadata"] = json.loads(item.pop("metadata_json"))
            events.append(item)
        evidence = []
        for r in conn.execute("""SELECT e.id,t.mission_id,a.task_id,e.attempt_id,e.sha,e.passed,e.results_json,e.created_at
            FROM mission_evidence e JOIN mission_attempts a ON a.id=e.attempt_id JOIN mission_tasks t ON t.id=a.task_id"""
                              + where("t.mission_id") + " ORDER BY e.id", args):
            item = dict(r)
            item["passed"] = bool(item["passed"])
            item["results"] = json.loads(item.pop("results_json"))
            evidence.append(item)
        return dict(missions=missions, tasks=tasks, attempts=attempts, events=events, evidence=evidence)
    finally:
        if own_read:
            conn.rollback()  # only our own read transaction
