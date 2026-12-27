"""Durable, local-only dispatch ledger. No process launches or arbitrary commands.

A claim is a reservation, not evidence that a worker is alive. Committing the
pre-effect fence is one-way: an expired dispatched job is uncertain, not ready.
The native runner must bind exactly one mission attempt in its claim transaction.
"""
import hashlib
import hmac
import json
import math
import re
import secrets
import time

from agenthq import mission, planner, project_picker

MARKER = 'durable-jobs/1'
KIND = 'local_mission_attempt'
_HEX = re.compile(r'[0-9a-f]{64}\Z')
_SHA = re.compile(r'(?:[0-9a-f]{40}|[0-9a-f]{64})\Z')
_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,95}\Z')
_TERMINAL = frozenset(('completed', 'failed', 'blocked', 'interrupted', 'cancelled'))
_FIELDS = ('id', 'project_id', 'mission_id', 'task_id', 'expected_previous_attempt_id',
           'attempt_id', 'reviewed_digest', 'worker_id', 'generation', 'state', 'created_at',
           'updated_at', 'lease_expires_at', 'last_heartbeat_at', 'effect_at',
           'cancel_requested_at', 'checkpoint_sha', 'mission_attempt_status')
_DDL = (
    """CREATE TABLE durable_jobs (
        id INTEGER PRIMARY KEY AUTOINCREMENT, project_id INTEGER NOT NULL,
        scope_digest TEXT NOT NULL, mission_id INTEGER NOT NULL, task_id INTEGER NOT NULL,
        expected_previous_attempt_id INTEGER NOT NULL, attempt_id INTEGER UNIQUE,
        spec_json TEXT NOT NULL, reviewed_digest TEXT NOT NULL, submission_digest TEXT NOT NULL,
        worker_id TEXT, generation INTEGER NOT NULL DEFAULT 0,
        state TEXT NOT NULL CHECK(state IN ('queued','leased','dispatched','uncertain','completed','failed','blocked','interrupted','cancelled')),
        created_at REAL NOT NULL, updated_at REAL NOT NULL,
        lease_digest TEXT, lease_expires_at REAL,last_heartbeat_at REAL,effect_at REAL,cancel_requested_at REAL,
        checkpoint_sha TEXT,mission_attempt_status TEXT,
        UNIQUE(project_id,scope_digest,submission_digest),
        UNIQUE(project_id,scope_digest,task_id,expected_previous_attempt_id))""",
    "CREATE INDEX durable_jobs_queue ON durable_jobs(project_id,scope_digest,state,id)",
    """CREATE TABLE durable_job_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,job_id INTEGER NOT NULL REFERENCES durable_jobs(id),
        generation INTEGER NOT NULL,kind TEXT NOT NULL,state TEXT NOT NULL,recorded_at REAL NOT NULL,
        attempt_id INTEGER,evidence_digest TEXT)""",
    "CREATE INDEX durable_job_events_job ON durable_job_events(job_id,id)",
    "CREATE TABLE durable_job_clock (id INTEGER PRIMARY KEY CHECK(id=1),high_water REAL NOT NULL,monotonic REAL NOT NULL)",
)


def _need(ok, message):
    if not ok:
        raise ValueError(message)


def _id(x):
    _need(type(x) is int and 0 < x < 2**63, 'Invalid job identity')
    return x


def _digest(x):
    _need(isinstance(x, str) and _HEX.fullmatch(x), 'Expected exact SHA-256 digest')
    return x


def _key(x):
    _need(isinstance(x, str) and _ID.fullmatch(x), 'Invalid opaque worker or submission ID')
    return x


def _sha(x):
    _need(isinstance(x, str) and _SHA.fullmatch(x), 'Pinned full Git checkpoint required')
    return x


def _json(x):
    return json.dumps(x, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def _hash(x):
    return hashlib.sha256(x.encode('utf-8')).hexdigest()


def _scope(conn, project_id, scope_token):
    project_picker.require_scope(conn, _id(project_id), scope_token)
    return _hash(scope_token)


def _ready(conn):
    return bool(conn.execute('SELECT 1 FROM meta WHERE key=?', (MARKER,)).fetchone())


def _tx(conn):
    _need(conn.in_transaction, 'Caller-owned BEGIN IMMEDIATE required')


def migrate(conn):
    """Optional additive migration. Existing databases and mission tables unchanged."""
    if _ready(conn):
        return
    with mission._write(conn):
        _migrate_in_transaction(conn)


def _migrate_in_transaction(conn):
    _tx(conn)
    if not _ready(conn):
        for sql in _DDL:
            conn.execute(sql)
        conn.execute('INSERT INTO meta(key,value) VALUES (?,?)', (MARKER, '1'))


def _clock(conn):
    # Never revive an expired lease when the machine wall clock moves backwards.
    # Refuse mutation until corrected; existing processes cannot renew in this period.
    _tx(conn)
    _need(_ready(conn), 'Durable job ledger is not initialized')
    now, mono = time.time(), time.monotonic()
    row = conn.execute('SELECT high_water,monotonic FROM durable_job_clock WHERE id=1').fetchone()
    _need(math.isfinite(now) and now >= 0 and (row is None or now + 1 >= row[0]),
          'Queue clock moved backwards; correct host clock before resuming')
    if row:
        # Monotonic time is system-wide on supported hosts. Across reboot a
        # lower reading falls back to wall time; an overestimate only expires
        # earlier, never renews an old claim. A <=1s skew cannot extend lease.
        now = max(now, row[0] + max(0, mono-row[1]))
    conn.execute('INSERT OR REPLACE INTO durable_job_clock VALUES (1,?,?)', (now, mono))
    return now


def _lease_seconds(v):
    _need(type(v) is int and 2 <= v <= 3600, 'Lease duration must be 2–3600 seconds')
    return v


def _generation(v):
    _need(type(v) is int and 0 <= v < 2**63, 'Invalid claim generation')
    return v


def _validate_spec(spec):
    keys = {'schema', 'kind', 'project_id', 'scope_digest', 'mission_id', 'task_id',
            'expected_previous_attempt_id', 'base_sha', 'task_digest', 'plan_id', 'plan_digest'}
    _need(type(spec) is dict and set(spec) == keys and type(spec['schema']) is int
          and spec['schema'] == 1 and spec['kind'] == KIND, 'Invalid local job manifest')
    for key in ('project_id', 'mission_id', 'task_id'):
        _id(spec[key])
    _generation(spec['expected_previous_attempt_id'])
    for key in ('scope_digest', 'task_digest'):
        _digest(spec[key])
    _sha(spec['base_sha'])
    if spec['plan_id'] is None:
        _need(spec['plan_digest'] is None, 'Plan identity incomplete')
    else:
        _id(spec['plan_id'])
        _digest(spec['plan_digest'])
    return spec


def spec_digest(spec):
    return _hash(_json(_validate_spec(spec)))


def _build(conn, project_id, scope_digest, mission_id, task_id, bound=None):
    m = mission.get_mission(conn, _id(mission_id))
    t = mission.get_task(conn, _id(task_id))
    _need(m['project_id'] == project_id and t['mission_id'] == mission_id and t['project_id'] == project_id,
          'Mission task not in selected project')
    previous = t['current_attempt_id'] or 0
    if bound is None:
        _need(t['status'] == 'queued' and t['attempt_count'] < t['max_attempts'], 'Exact task is not queued')
    else:
        _need(previous == bound and t['status'] == 'running', 'Attempt is not the current running task')
        previous = conn.execute('SELECT coalesce(max(id),0) FROM mission_attempts WHERE task_id=? AND id<?',
                                (task_id, bound)).fetchone()[0]
    deps = []
    for tid in t['depends_on']:
        parent = mission.get_task(conn, tid)
        _need(parent['proof_current'], 'Dependency has no current passing proof')
        attempt = mission.get_attempt(conn, parent['current_attempt_id'])
        pr = conn.execute('SELECT scope_token FROM projects WHERE id=?', (parent['project_id'],)).fetchone()
        proof = conn.execute('SELECT id,results_json FROM mission_evidence WHERE attempt_id=? AND passed=1 AND sha=?',
                             (attempt['id'], attempt['checkpoint_sha'])).fetchone()
        _need(pr is not None and proof is not None, 'Dependency identity unavailable')
        if planner.owns_mission(conn, parent['mission_id']):
            registered = conn.execute('SELECT scope_token FROM work_plan_missions WHERE mission_id=?',
                                      (parent['mission_id'],)).fetchone()
            _need(registered and registered[0] == pr[0], 'Dependency repository scope changed')
        deps.append([tid, parent['project_id'], _hash(pr[0]), attempt['id'], _sha(attempt['checkpoint_sha']),
                     proof['id'], _hash(proof['results_json'])])
    _need(planner.eligible_after_manual_review(conn, task_id), 'Dependency requires independent acceptance')
    plan_id = plan_digest = None
    if planner.owns_mission(conn, mission_id):
        row = conn.execute('''SELECT p.id,p.digest,m.scope_token FROM work_plans p
                              JOIN work_plan_missions m ON m.plan_id=p.id
                              JOIN work_plan_nodes n ON n.plan_id=p.id AND n.task_id=?
                              WHERE m.mission_id=?''', (task_id, mission_id)).fetchone()
        _need(row is not None and _hash(row['scope_token']) == scope_digest, 'Reviewed plan scope changed')
        plan_id, plan_digest = row['id'], row['digest']
    # Retry uses exactly the prior recorded checkpoint, including when a later
    # interrupted attempt did not manage to checkpoint. Never persist its path.
    anchor = conn.execute("SELECT id,checkpoint_sha,worktree FROM mission_attempts WHERE task_id=? AND id<=? AND checkpoint_sha!='' ORDER BY id DESC LIMIT 1",
                          (task_id, previous)).fetchone()
    recovery = [anchor['id'], _sha(anchor['checkpoint_sha']), _hash(anchor['worktree'])] if anchor else None
    # Store only hashes of task text, checks, profiles and proof anchors.
    task_digest = _hash(_json(dict(title=t['title'], body=t['body'], priority=t['priority'],
        checks=t['checks'], provider_profile=t['provider_profile'], max_attempts=t['max_attempts'], dependencies=deps, recovery=recovery)))
    return _validate_spec(dict(schema=1, kind=KIND, project_id=project_id, scope_digest=scope_digest,
        mission_id=mission_id, task_id=task_id, expected_previous_attempt_id=previous,
        base_sha=_sha(m['base_sha']), task_digest=task_digest, plan_id=plan_id, plan_digest=plan_digest))


def build_spec(conn, project_id, scope_token, mission_id, task_id):
    """Read-only reviewed manifest for one eligible exact task, not a command."""
    return _build(conn, project_id, _scope(conn, project_id, scope_token), mission_id, task_id)


def _fresh(conn, row, bound=None):
    spec = _validate_spec(json.loads(row['spec_json']))
    _need(spec_digest(spec) == row['reviewed_digest'], 'Stored job manifest changed')
    actual = _build(conn, row['project_id'], row['scope_digest'], row['mission_id'], row['task_id'], bound=bound)
    _need(spec_digest(actual) == row['reviewed_digest'], 'Reviewed task, scope or dependency changed')
    return spec


def _row(conn, job_id, pid, scope_hash, reviewed_digest=None):
    row = conn.execute('SELECT * FROM durable_jobs WHERE id=? AND project_id=? AND scope_digest=?',
                       (_id(job_id), pid, scope_hash)).fetchone() if _ready(conn) else None
    _need(row is not None, 'Unknown job in selected project')
    if reviewed_digest is not None:
        _need(hmac.compare_digest(row['reviewed_digest'], _digest(reviewed_digest)), 'Job digest changed')
    return row


def _public(row):
    result = {k: row[k] for k in _FIELDS}
    result['kind'] = KIND
    result['expected_previous_attempt_id'] = result['expected_previous_attempt_id'] or None
    return result


def _event(conn, jid, kind, now, evidence_digest=None):
    conn.execute('''INSERT INTO durable_job_events(job_id,generation,kind,state,recorded_at,attempt_id,evidence_digest)
                    SELECT id,generation,?,state,?,attempt_id,? FROM durable_jobs WHERE id=?''',
                 (kind, now, evidence_digest, jid))


def submit(conn, spec, reviewed_digest, idempotency_key, *, scope_token, allow_submit=False):
    with mission._write(conn):
        return submit_in_transaction(conn, spec, reviewed_digest, idempotency_key, scope_token=scope_token, allow_submit=allow_submit)


def submit_in_transaction(conn, spec, reviewed_digest, idempotency_key, *, scope_token, allow_submit=False):
    """Caller owns the write transaction, including rollback on any validation failure."""
    _tx(conn)
    _need(allow_submit is True, 'Explicit local job submission required')
    d = spec_digest(spec)
    _need(hmac.compare_digest(d, _digest(reviewed_digest)), 'Manifest differs from reviewed digest')
    key = _hash(_key(idempotency_key))
    _migrate_in_transaction(conn)
    sh = _scope(conn, spec['project_id'], scope_token)
    _need(sh == spec['scope_digest'], 'Reviewed project scope changed')
    now = _clock(conn)
    row = conn.execute('SELECT * FROM durable_jobs WHERE project_id=? AND scope_digest=? AND submission_digest=?',
                       (spec['project_id'], sh, key)).fetchone()
    if row:
        _need(row['reviewed_digest'] == d, 'Submission ID already belongs to a different manifest')
        return _public(row)
    actual = _build(conn, spec['project_id'], sh, spec['mission_id'], spec['task_id'])
    _need(spec_digest(actual) == d, 'Reviewed task changed before submission')
    row = conn.execute('''SELECT id FROM durable_jobs WHERE project_id=? AND scope_digest=? AND task_id=?
                          AND expected_previous_attempt_id=?''', (spec['project_id'], sh, spec['task_id'],
                          spec['expected_previous_attempt_id'])).fetchone()
    _need(row is None, 'This exact attempt already has a durable job; use its existing job record')
    _need(not _active_job(conn, spec['task_id']), 'An active or uncertain dispatch already owns this task')
    jid = conn.execute('''INSERT INTO durable_jobs(project_id,scope_digest,mission_id,task_id,
         expected_previous_attempt_id,spec_json,reviewed_digest,submission_digest,state,created_at,updated_at)
         VALUES (?,?,?,?,?,?,?,?,'queued',?,?)''', (spec['project_id'], sh, spec['mission_id'], spec['task_id'],
         spec['expected_previous_attempt_id'], _json(spec), d, key, now, now)).lastrowid
    _event(conn, jid, 'submitted', now)
    return _public(_row(conn, jid, spec['project_id'], sh))


def _recover(conn, pid, sh, now):
    expired = conn.execute('''SELECT * FROM durable_jobs WHERE project_id=? AND scope_digest=?
                AND state IN ('leased','dispatched') AND lease_expires_at<=? ORDER BY id''', (pid, sh, now)).fetchall()
    for row in expired:
        state = 'queued' if row['state'] == 'leased' else 'uncertain'
        conn.execute('''UPDATE durable_jobs SET state=?,updated_at=?,lease_digest=NULL,lease_expires_at=NULL
                        WHERE id=?''', (state, now, row['id']))
        _event(conn, row['id'], 'reservation_expired' if state == 'queued' else 'dispatch_uncertain', now)
    return len(expired)


def recover(conn, project_id, scope_token):
    migrate(conn)
    with mission._write(conn):
        sh = _scope(conn, project_id, scope_token)
        return _recover(conn, project_id, sh, _clock(conn))


def claim_in_transaction(conn, project_id, scope_token, worker_id, *, lease_seconds=60, job_id=None,
                         allow_claim=False):
    """Used by trusted local coordinator inside BEGIN IMMEDIATE, after migrate()."""
    _tx(conn)
    _need(_ready(conn) and allow_claim is True, 'Explicit local claim required')
    _key(worker_id)
    _lease_seconds(lease_seconds)
    sh = _scope(conn, project_id, scope_token)
    now = _clock(conn)
    _recover(conn, project_id, sh, now)
    sql = "SELECT * FROM durable_jobs WHERE project_id=? AND scope_digest=? AND state='queued'"
    params = [project_id, sh]
    if job_id is not None:
        _row(conn, job_id, project_id, sh)
        sql += ' AND id=?'
        params.append(job_id)
    for row in conn.execute(sql+' ORDER BY id', params).fetchall():
        try:
            _fresh(conn, row)
        except ValueError:
            conn.execute("UPDATE durable_jobs SET state='blocked',updated_at=? WHERE id=?", (now, row['id']))
            _event(conn, row['id'], 'reviewed_scope_or_task_changed', now)
            continue
        token = secrets.token_urlsafe(32)
        conn.execute('''UPDATE durable_jobs SET state='leased',generation=generation+1,worker_id=?,lease_digest=?,
                      lease_expires_at=?,last_heartbeat_at=?,updated_at=? WHERE id=?''',
                     (worker_id, _hash(token), now+lease_seconds, now, now, row['id']))
        _event(conn, row['id'], 'claimed', now)
        result = _public(_row(conn, row['id'], project_id, sh))
        result['lease_token'] = token  # once, to trusted caller only; never log or return via UI
        return result
    return None


def claim(conn, project_id, scope_token, worker_id, *, lease_seconds=60, job_id=None, allow_claim=False):
    migrate(conn)
    with mission._write(conn):
        return claim_in_transaction(conn, project_id, scope_token, worker_id, lease_seconds=lease_seconds,
                                    job_id=job_id, allow_claim=allow_claim)


def _leased(conn, job_id, project_id, scope_token, reviewed_digest, worker_id, generation, lease_token, now):
    sh = _scope(conn, project_id, scope_token)
    row = _row(conn, job_id, project_id, sh, _digest(reviewed_digest))
    _need(isinstance(lease_token, str) and 1 <= len(lease_token) <= 128 and row['lease_digest'] is not None
          and hmac.compare_digest(row['lease_digest'], _hash(lease_token))
          and row['worker_id'] == _key(worker_id) and row['generation'] == _generation(generation)
          and row['state'] in ('leased','dispatched') and row['lease_expires_at'] > now,
          'Stale or foreign job lease')
    return row


def heartbeat(conn, job_id, project_id, scope_token, reviewed_digest, worker_id, generation, lease_token,
              *, lease_seconds=60):
    _lease_seconds(lease_seconds)
    with mission._write(conn):
        now = _clock(conn)
        row = _leased(conn, job_id, project_id, scope_token, reviewed_digest, worker_id, generation, lease_token, now)
        conn.execute('''UPDATE durable_jobs SET lease_expires_at=?,last_heartbeat_at=?,updated_at=? WHERE id=?''',
                     (now+lease_seconds, now, now, row['id']))
        return dict(lease_expires_at=now+lease_seconds, cancel_requested=row['cancel_requested_at'] is not None)


def begin_effect_in_transaction(conn, job_id, project_id, scope_token, reviewed_digest, worker_id, generation,
                                lease_token, *, allow_execute=False):
    """Fence BEFORE effects. Caller MUST COMMIT before any launch; cannot replay."""
    _need(allow_execute is True, 'Explicit local execution required')
    now = _clock(conn)
    row = _leased(conn, job_id, project_id, scope_token, reviewed_digest, worker_id, generation, lease_token, now)
    _need(row['state'] == 'leased' and row['cancel_requested_at'] is None and row['effect_at'] is None,
          'Dispatch already fenced or cancelled; reconciliation required')
    _fresh(conn, row)
    conn.execute("UPDATE durable_jobs SET state='dispatched',effect_at=?,updated_at=? WHERE id=?", (now, now, job_id))
    _event(conn, job_id, 'dispatch_fenced', now)
    return _public(_row(conn, job_id, project_id, row['scope_digest']))


def begin_effect(conn, job_id, project_id, scope_token, reviewed_digest, worker_id, generation, lease_token,
                 *, allow_execute=False):
    with mission._write(conn):
        return begin_effect_in_transaction(conn, job_id, project_id, scope_token, reviewed_digest, worker_id,
                                           generation, lease_token, allow_execute=allow_execute)


def bind_attempt_in_transaction(conn, job_id, project_id, scope_token, reviewed_digest, worker_id, generation,
                                lease_token, attempt_id):
    """Call inside native mission claim transaction, AFTER insert and BEFORE commit.

    This revalidates exact prior attempt, dependencies, digest and same worker; an
    invalid binding aborts the entire native claim. No process may start yet.
    """
    now = _clock(conn)
    row = _leased(conn, job_id, project_id, scope_token, reviewed_digest, worker_id, generation, lease_token, now)
    _need(row['state'] == 'dispatched' and row['attempt_id'] is None and row['cancel_requested_at'] is None,
          'Dispatch is already bound or cancelled')
    a = mission.get_attempt(conn, _id(attempt_id))
    _need(a['task_id'] == row['task_id'] and a['mission_id'] == row['mission_id'] and a['owner'] == worker_id
          and a['status'] == 'running' and not a['lease_expired'] and a['created_at'] >= row['effect_at'],
          'Mission attempt is not owned by this dispatch')
    _fresh(conn, row, bound=attempt_id)
    conn.execute('UPDATE durable_jobs SET attempt_id=?,updated_at=? WHERE id=?', (attempt_id, now, job_id))
    _event(conn, job_id, 'attempt_bound', now)
    return _public(_row(conn, job_id, project_id, row['scope_digest']))


def dispatch_and_bind_in_transaction(conn, job_id, project_id, scope_token, reviewed_digest, worker_id,
                                     generation, lease_token, attempt_id, *, allow_execute=False):
    """Preferred native claim hook: reserve + exact attempt in ONE transaction.

    Call only after native claim inserts attempt and before its commit. If this
    fails, native claim must roll back. Never launch before commit succeeds.
    """
    _need(allow_execute is True, 'Explicit local execution required')
    now = _clock(conn)
    row = _leased(conn, job_id, project_id, scope_token, reviewed_digest, worker_id, generation, lease_token, now)
    _need(row['state'] == 'leased' and row['attempt_id'] is None and row['effect_at'] is None
          and row['cancel_requested_at'] is None, 'Dispatch already fenced or cancelled')
    a = mission.get_attempt(conn, _id(attempt_id))
    _need(a['task_id'] == row['task_id'] and a['mission_id'] == row['mission_id'] and a['owner'] == worker_id
          and a['status'] == 'running' and not a['lease_expired'], 'Mission attempt is not owned by this dispatch')
    _fresh(conn, row, bound=attempt_id)
    conn.execute("UPDATE durable_jobs SET state='dispatched',effect_at=?,attempt_id=?,updated_at=? WHERE id=?",
                 (now, attempt_id, now, job_id))
    _event(conn, job_id, 'dispatch_fenced', now)
    _event(conn, job_id, 'attempt_bound', now)
    return _public(_row(conn, job_id, project_id, row['scope_digest']))


def quarantine_after_restore_in_transaction(conn):
    """Trusted private restore only; do not activate jobs from a backup copy."""
    _tx(conn)
    if not _ready(conn):
        _need(not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='durable_jobs'").fetchone(),
              'Durable job migration marker missing; restore quarantined')
        return 0
    row = conn.execute('SELECT high_water FROM durable_job_clock WHERE id=1').fetchone()
    now = max(time.time(), row[0] if row else 0)
    conn.execute('INSERT OR REPLACE INTO durable_job_clock VALUES (1,?,?)', (now, time.monotonic()))
    active = conn.execute("SELECT id,state FROM durable_jobs WHERE state IN ('queued','leased','dispatched','uncertain')").fetchall()
    for r in active:
        state = 'cancelled' if r['state'] in ('queued','leased') else 'uncertain'
        conn.execute("""UPDATE durable_jobs SET state=?,generation=generation+1,lease_digest=NULL,
                        lease_expires_at=NULL,updated_at=? WHERE id=?""", (state, now, r['id']))
        _event(conn, r['id'], 'restore_quarantined', now)
    return len(active)


def _active_job(conn, task_id):
    return _ready(conn) and bool(conn.execute("SELECT 1 FROM durable_jobs WHERE task_id=? AND state IN ('queued','leased','dispatched','uncertain') LIMIT 1",
                                                  (_id(task_id),)).fetchone())


def blocks_native_claim(conn, task_id):
    """Prevent legacy dispatch/requeue of queue-owned tasks (including uncertainty).

    Even a cancelled, blocked or reconciled unbound job still owns its exact
    unstarted native attempt; otherwise a legacy supervisor could silently run
    it despite cancellation or known external effect. Explicit reopen is separate.
    A terminal bound attempt can be explicitly requeued via normal mission repair.
    Use inside the native mission write transaction; not an auth boundary.
    """
    if _active_job(conn, task_id):
        return True
    if not _ready(conn):
        return False
    return bool(conn.execute("""SELECT 1 FROM durable_jobs j WHERE j.task_id=? AND j.attempt_id IS NULL
        AND j.expected_previous_attempt_id=(SELECT coalesce(max(id),0) FROM mission_attempts WHERE task_id=j.task_id)
        LIMIT 1""", (_id(task_id),)).fetchone())


def _terminal_attempt(conn, row):
    _need(row['attempt_id'] is not None, 'No bound mission attempt; reconcile dispatch first')
    a = mission.get_attempt(conn, row['attempt_id'])
    t = mission.get_task(conn, row['task_id'])
    _need(a['task_id'] == row['task_id'] and a['mission_id'] == row['mission_id'] and a['owner'] == row['worker_id']
          and t['current_attempt_id'] == a['id'] and t['status'] == a['status'], 'Bound mission attempt changed')
    # All paths that close a bound job, including explicit post-expiry
    # reconciliation, must honor the native runtime's durable receipt fence.
    # Neither an elapsed lease nor an operator's evidence digest is an exit.
    _need(not mission._cleanup_uncertain(conn, a['task_id'], a['id']),
          'Runtime exit unconfirmed; retain dispatch for reconciliation')
    status = a['status']
    _need(status in ('review','verified','failed','blocked','interrupted'), 'Mission attempt has not ended')
    if status in ('review','verified'):
        _sha(a['checkpoint_sha'])
        if status == 'verified':
            _need(t['proof_current'], 'Bound attempt has no current passing proof')
    state = 'completed' if status in ('review','verified') else status
    return state, status, a['checkpoint_sha'] or None


def _close(conn, row, now, kind, evidence_digest=None):
    state, status, sha = _terminal_attempt(conn, row)
    conn.execute('''UPDATE durable_jobs SET state=?,mission_attempt_status=?,checkpoint_sha=?,updated_at=?,
                    lease_digest=NULL,lease_expires_at=NULL WHERE id=?''', (state, status, sha, now, row['id']))
    _event(conn, row['id'], kind, now, evidence_digest)
    return _public(_row(conn, row['id'], row['project_id'], row['scope_digest']))


def finish_in_transaction(conn, job_id, project_id, scope_token, reviewed_digest, worker_id, generation, lease_token):
    """Finish dispatch from exact terminal mission receipt, never verify a task."""
    now = _clock(conn)
    row = _leased(conn, job_id, project_id, scope_token, reviewed_digest, worker_id, generation, lease_token, now)
    _need(row['state'] == 'dispatched', 'Dispatch was not fenced')
    return _close(conn, row, now, 'attempt_finished')


def finish(conn, job_id, project_id, scope_token, reviewed_digest, worker_id, generation, lease_token):
    with mission._write(conn):
        return finish_in_transaction(conn, job_id, project_id, scope_token, reviewed_digest, worker_id,
                                     generation, lease_token)


def request_cancel_in_transaction(conn, job_id, project_id, scope_token, reviewed_digest, expected_generation, *, allow_cancel=False):
    """Explicit scoped cancellation under a trusted caller-owned write transaction."""
    _tx(conn)
    _need(allow_cancel is True, 'Explicit scoped cancellation required')
    now = _clock(conn)
    sh = _scope(conn, project_id, scope_token)
    row = _row(conn, job_id, project_id, sh, _digest(reviewed_digest))
    _need(row['generation'] == _generation(expected_generation), 'Claim changed; refresh before cancellation')
    if row['state'] in _TERMINAL:
        return _public(row)
    if row['cancel_requested_at'] is not None:
        return _public(row)
    if row['state'] in ('queued','leased'):
        conn.execute("""UPDATE durable_jobs SET state='cancelled',cancel_requested_at=?,updated_at=?,
                         lease_digest=NULL,lease_expires_at=NULL WHERE id=?""", (now, now, job_id))
        kind = 'cancelled_before_effect'
    else:
        conn.execute('UPDATE durable_jobs SET cancel_requested_at=?,updated_at=? WHERE id=?', (now, now, job_id))
        kind = 'cancel_requested'
    _event(conn, job_id, kind, now)
    return _public(_row(conn, job_id, project_id, sh))

def request_cancel(conn, job_id, project_id, scope_token, reviewed_digest, expected_generation, *, allow_cancel=False):
    """Cancel reservation immediately; running effect only gets fenced mailbox request."""
    with mission._write(conn):
        return request_cancel_in_transaction(conn, job_id, project_id, scope_token, reviewed_digest,
                                             expected_generation, allow_cancel=allow_cancel)


def reconcile(conn, job_id, project_id, scope_token, reviewed_digest, expected_generation, decision, evidence_digest,
              *, allow_reconcile=False):
    """Operator attestation: prior runtime stopped and effects independently checked.

    Only unbound, unchanged dispatch may explicitly retry after no-effect proof.
    A bound attempt never auto-requeues; terminal receipt is collected separately.
    Evidence digest identifies an operator-held record, not verified evidence by itself.
    """
    _need(allow_reconcile is True, 'Explicit reconciliation authorization required')
    _digest(evidence_digest)
    _need(decision in ('close_terminal_attempt','close_unbound_effect','cancel_no_effect','retry_no_effect'), 'Unknown reconciliation decision')
    with mission._write(conn):
        now = _clock(conn)
        sh = _scope(conn, project_id, scope_token)
        row = _row(conn, job_id, project_id, sh, _digest(reviewed_digest))
        _need(row['state'] == 'uncertain' and row['generation'] == _generation(expected_generation),
              'Only exact uncertain dispatch can be reconciled')
        if decision == 'close_terminal_attempt':
            return _close(conn, row, now, 'operator_reconciled_terminal', evidence_digest)
        _need(row['attempt_id'] is None, 'A bound attempt requires terminal reconciliation, not no-effect retry')
        if decision == 'close_unbound_effect':
            conn.execute("UPDATE durable_jobs SET state='interrupted',updated_at=? WHERE id=?", (now, job_id))
            _event(conn, job_id, 'operator_closed_unbound_effect', now, evidence_digest)
            return _public(_row(conn, job_id, project_id, sh))
        _fresh(conn, row)
        state = 'queued' if decision == 'retry_no_effect' else 'cancelled'
        conn.execute('''UPDATE durable_jobs SET state=?,generation=generation+1,effect_at=NULL,cancel_requested_at=NULL,updated_at=?
                        WHERE id=?''', (state, now, job_id))
        _event(conn, job_id, 'operator_'+decision, now, evidence_digest)
        return _public(_row(conn, job_id, project_id, sh))


def reopen_cancelled(conn, job_id, project_id, scope_token, reviewed_digest, expected_generation, *, allow_reopen=False):
    """Explicitly review unchanged, never-bound cancellation; no implicit retry."""
    _need(allow_reopen is True, 'Explicit reviewed reopen required')
    with mission._write(conn):
        now = _clock(conn)
        sh = _scope(conn, project_id, scope_token)
        row = _row(conn, job_id, project_id, sh, _digest(reviewed_digest))
        _need(row['state'] == 'cancelled' and row['attempt_id'] is None and row['effect_at'] is None
              and row['generation'] == _generation(expected_generation), 'Only exact no-effect cancellation can reopen')
        _fresh(conn, row)
        _need(not _active_job(conn, row['task_id']), 'Another active dispatch owns this task')
        conn.execute("UPDATE durable_jobs SET state='queued',generation=generation+1,cancel_requested_at=NULL,updated_at=? WHERE id=?",
                     (now, job_id))
        _event(conn, job_id, 'operator_reopened_cancelled', now)
        return _public(_row(conn, job_id, project_id, sh))


def get_job(conn, project_id, scope_token, job_id):
    return _public(_row(conn, job_id, project_id, _scope(conn, project_id, scope_token)))


def list_jobs(conn, project_id, scope_token, *, limit=100):
    sh = _scope(conn, project_id, scope_token)
    _need(type(limit) is int and 1 <= limit <= 500, 'Invalid job list limit')
    if not _ready(conn):
        return []
    return [_public(r) for r in conn.execute('''SELECT * FROM durable_jobs WHERE project_id=? AND scope_digest=?
                     ORDER BY id DESC LIMIT ?''', (project_id, sh, limit))]


def events(conn, project_id, scope_token, job_id, *, limit=100):
    _row(conn, job_id, project_id, _scope(conn, project_id, scope_token))
    _need(type(limit) is int and 1 <= limit <= 500, 'Invalid job event limit')
    return [dict(r) for r in conn.execute('''SELECT id,generation,kind,state,recorded_at,attempt_id,evidence_digest
                             FROM durable_job_events WHERE job_id=? ORDER BY id DESC LIMIT ?''', (job_id, limit))]
