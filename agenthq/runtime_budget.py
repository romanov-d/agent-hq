"""Local, durable reservation/admission accounting for trusted HQ workers.

This is not provider billing, remote authentication or an OS sandbox. Callers
must fence dispatch and stop the actual owned process at the returned deadline.
An expired dispatched reservation continues to occupy its slot until the trusted
executor confirms it stopped. SQL transactions are on the same queue database.
"""
from contextlib import contextmanager
import hashlib
import json
import re
import time

from . import project_picker

MAX_AMOUNT = 10**12  # USD micros; per receipt/admission/cap, never floats
MAX_SECONDS = 86400
MAX_CONCURRENT = 64
MAX_TIMESTAMP = 4102444800
LEVELS = ('org', 'project', 'worker')
DEFAULT_CONCURRENT = {'org': 64, 'project': 64, 'worker': 1}
ACTIVE = ('reserved', 'started', 'stopping')
SCOPE_FIELDS = {'org_id', 'project_id', 'scope_token', 'worker_id'}
REQUEST_REQUIRED = {'job_id', 'lease_generation', 'reviewed_digest', 'duration_seconds',
                    'billing_mode', 'estimated_cost_usd_micros'}
REQUEST_OPTIONAL = {'cpu_millis', 'memory_bytes'}
RECEIPT_FIELDS = {'provider', 'receipt_sha256', 'source', 'cost_usd_micros'}


class BudgetDenied(ValueError):
    """Admission failed closed; no execution is authorized by this error."""


def need(ok, message):
    if not ok:
        raise BudgetDenied(message)


def integer(value, low, high):
    return type(value) is int and low <= value <= high


def identifier(value):
    return isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}', value) is not None


def hex_value(value, size):
    return isinstance(value, str) and re.fullmatch(r'[0-9a-f]{%d}' % size, value) is not None


def _time(now):
    if now is None:
        now = int(time.time())
    need(integer(now, 0, MAX_TIMESTAMP), 'invalid trusted clock')
    return now


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True)


def _fingerprint(value):
    return hashlib.sha256(_canonical(value).encode('ascii')).hexdigest()


def _scope(scope):
    need(type(scope) is dict and set(scope) == SCOPE_FIELDS and
         identifier(scope['org_id']) and identifier(scope['worker_id']) and
         integer(scope['project_id'], 1, 2**63-1) and hex_value(scope['scope_token'], 32),
         'exact organization, project registration and worker identity required')
    # The org key is a trusted caller's accounting namespace, not authenticated
    # membership. Local queue must supply the fixed local org, not request data.
    return dict(scope)


def _request(request):
    need(type(request) is dict and REQUEST_REQUIRED <= set(request) <= REQUEST_REQUIRED | REQUEST_OPTIONAL,
         'invalid reservation request fields')
    r = dict(request)
    need(integer(r['job_id'], 1, 2**63-1) and integer(r['lease_generation'], 1, 2**63-1) and
         hex_value(r['reviewed_digest'], 64) and integer(r['duration_seconds'], 1, MAX_SECONDS),
         'invalid job fence, reviewed digest or duration')
    mode, amount = r['billing_mode'], r['estimated_cost_usd_micros']
    need(mode in ('local_no_api', 'metered_api', 'subscription', 'unknown'), 'unsupported billing mode')
    if mode == 'local_no_api':
        need(amount is None, 'local no-API work does not have an API estimate')
    elif mode == 'metered_api':
        need(amount is None or integer(amount, 1, MAX_AMOUNT), 'metered estimate must be positive or unknown')
    else:
        need(amount is None, 'subscription/unknown billing cannot be estimated as metered cost')
    for key, upper in (('cpu_millis', 1000000), ('memory_bytes', 2**50)):
        r.setdefault(key, None)
        need(r[key] is None or integer(r[key], 1, upper), 'invalid advisory resource request')
    return r


def _receipt(receipt):
    if receipt is None:
        return None
    need(type(receipt) is dict and set(receipt) == RECEIPT_FIELDS and
         isinstance(receipt['provider'], str) and re.fullmatch(r'[a-z0-9][a-z0-9_.-]{0,40}', receipt['provider']) and
         hex_value(receipt['receipt_sha256'], 64) and receipt['source'] in ('provider_reported', 'operator_imported') and
         integer(receipt['cost_usd_micros'], 0, MAX_AMOUNT), 'exact cost receipt required')
    return dict(receipt)


@contextmanager
def _write(conn):
    need(not conn.in_transaction, 'use caller-managed *_in_transaction API')
    conn.execute('BEGIN IMMEDIATE')
    try:
        yield
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def _require_tx(conn):
    need(conn.in_transaction, 'caller must hold a write transaction before queue effects')


_DDL = (
    '''CREATE TABLE IF NOT EXISTS runtime_budget_projects (
       scope_token TEXT PRIMARY KEY, project_id INTEGER NOT NULL, org_id TEXT NOT NULL)''',
    '''CREATE TABLE IF NOT EXISTS runtime_budget_policies (
       org_id TEXT NOT NULL, level TEXT NOT NULL, scope_key TEXT NOT NULL,
       max_concurrent INTEGER NOT NULL, max_duration_seconds INTEGER NOT NULL,
       max_cost_usd_micros INTEGER, PRIMARY KEY(org_id,level,scope_key))''',
    '''CREATE TABLE IF NOT EXISTS runtime_budget_reservations (
       reservation_id TEXT PRIMARY KEY, org_id TEXT NOT NULL, project_id INTEGER NOT NULL,
       scope_token TEXT NOT NULL, worker_id TEXT NOT NULL, job_id INTEGER NOT NULL,
       lease_generation INTEGER NOT NULL, request_json TEXT NOT NULL, request_digest TEXT NOT NULL,
       created_at INTEGER NOT NULL, deadline INTEGER NOT NULL, updated_at INTEGER NOT NULL,
       started_at INTEGER, stopped_at INTEGER, state TEXT NOT NULL,
       outcome TEXT, actual_cost_usd_micros INTEGER, receipt_source TEXT,
       receipt_provider TEXT, receipt_sha256 TEXT,
       UNIQUE(scope_token,job_id,lease_generation))''',
    '''CREATE INDEX IF NOT EXISTS runtime_budget_res_org ON runtime_budget_reservations(org_id,state)''',
    '''CREATE INDEX IF NOT EXISTS runtime_budget_res_project ON runtime_budget_reservations(org_id,scope_token,state)''',
    '''CREATE INDEX IF NOT EXISTS runtime_budget_res_worker ON runtime_budget_reservations(org_id,worker_id,state)''',
    '''CREATE TABLE IF NOT EXISTS runtime_budget_receipts (
       provider TEXT NOT NULL, receipt_sha256 TEXT NOT NULL, reservation_id TEXT NOT NULL,
       receipt_digest TEXT NOT NULL, PRIMARY KEY(provider,receipt_sha256))''',
)


def initialize_in_transaction(conn):
    _require_tx(conn)
    # Additive, namespaced, no core schema/global version bump; no CASCADE on
    # project IDs or queue rows. Tombstones survive project deletion and reuse.
    for ddl in _DDL:
        conn.execute(ddl)


def initialize(conn):
    with _write(conn):
        initialize_in_transaction(conn)


def bind_project_in_transaction(conn, scope):
    """Trusted operator/queue registration; not an organization auth API."""
    s = _scope(scope)
    initialize_in_transaction(conn)
    project_picker.require_scope(conn, s['project_id'], s['scope_token'])
    row = conn.execute('SELECT project_id,org_id FROM runtime_budget_projects WHERE scope_token=?',
                       (s['scope_token'],)).fetchone()
    if row:
        need(row['project_id'] == s['project_id'] and row['org_id'] == s['org_id'],
             'project registration belongs to another organization namespace')
        return False
    conn.execute('INSERT INTO runtime_budget_projects VALUES(?,?,?)',
                 (s['scope_token'], s['project_id'], s['org_id']))
    return True


def bind_project(conn, scope):
    with _write(conn):
        return bind_project_in_transaction(conn, scope)


def _bound(conn, s, live=True):
    if live:
        project_picker.require_scope(conn, s['project_id'], s['scope_token'])
    found = conn.execute('SELECT project_id,org_id FROM runtime_budget_projects WHERE scope_token=?',
                         (s['scope_token'],)).fetchone()
    need(found and found['project_id'] == s['project_id'] and found['org_id'] == s['org_id'],
         'project registration is not bound to this organization namespace')


def _level_key(s, level):
    need(level in LEVELS, 'unknown budget level')
    return {'org': '*', 'project': s['scope_token'], 'worker': s['worker_id']}[level]


def _policy(conn, s, level):
    key = _level_key(s, level)
    row = conn.execute('SELECT max_concurrent,max_duration_seconds,max_cost_usd_micros '
                       'FROM runtime_budget_policies WHERE org_id=? AND level=? AND scope_key=?',
                       (s['org_id'], level, key)).fetchone()
    return dict(row) if row else {'max_concurrent': DEFAULT_CONCURRENT[level],
                                 'max_duration_seconds': MAX_SECONDS, 'max_cost_usd_micros': None}


def configure_in_transaction(conn, scope, level, limits):
    s = _scope(scope)
    initialize_in_transaction(conn)
    _bound(conn, s)
    key = _level_key(s, level)
    need(type(limits) is dict and set(limits) <= {'max_concurrent', 'max_duration_seconds',
         'max_cost_usd_micros', 'max_cpu_millis', 'max_memory_bytes'}, 'unsupported budget field')
    need(limits.get('max_cpu_millis') is None and limits.get('max_memory_bytes') is None,
         'hard CPU/memory enforcement unsupported; use a verified OS-backed executor')
    # Omitted fields preserve existing restrictions. Only explicit None on
    # the monetary cap clears it; concurrency/time are always bounded.
    current = _policy(conn, s, level)
    result = {key: limits.get(key, current[key]) for key in current}
    need(integer(result['max_concurrent'], 0, MAX_CONCURRENT) and
         integer(result['max_duration_seconds'], 1, MAX_SECONDS) and
         (result['max_cost_usd_micros'] is None or integer(result['max_cost_usd_micros'], 0, MAX_AMOUNT)),
         'invalid concurrency, duration or USD-micros cap')
    conn.execute('INSERT INTO runtime_budget_policies VALUES(?,?,?,?,?,?) '
                 'ON CONFLICT(org_id,level,scope_key) DO UPDATE SET '
                 'max_concurrent=excluded.max_concurrent,max_duration_seconds=excluded.max_duration_seconds,'
                 'max_cost_usd_micros=excluded.max_cost_usd_micros',
                 (s['org_id'], level, key, result['max_concurrent'], result['max_duration_seconds'],
                  result['max_cost_usd_micros']))
    return result


def configure(conn, scope, level, limits):
    with _write(conn):
        return configure_in_transaction(conn, scope, level, limits)


def _rows_level(conn, s, level):
    query = 'SELECT * FROM runtime_budget_reservations WHERE org_id=?'
    values = (s['org_id'],)
    if level == 'project':
        query += ' AND scope_token=?'
        values += (s['scope_token'],)
    elif level == 'worker':
        query += ' AND worker_id=?'
        values += (s['worker_id'],)
    return conn.execute(query, values)


def _sweep_unstarted(conn, now):
    # Only a persisted pre-dispatch reservation may be released without a stop
    # receipt. Dispatch MUST mark_started beforehand in the queue transaction.
    conn.execute("UPDATE runtime_budget_reservations SET state='expired_unstarted',"
                 "outcome='expired',updated_at=? WHERE state='reserved' AND deadline<=?", (now, now))


def _exposure(row):
    """Return estimated held exposure, observed receipt amount, unknown count.

    Never treat missing provider cost as zero. Terminal unknowns remain unknown
    and prevent admission once a monetary cap exists, even after restart.
    """
    if row['state'] in ('cancelled_unstarted', 'expired_unstarted'):
        return 0, None, False
    request = json.loads(row['request_json'])
    if request['billing_mode'] == 'local_no_api':
        return 0, None, False  # trusted no-metered-call classification, not a provider receipt
    if row['actual_cost_usd_micros'] is not None:
        return 0, row['actual_cost_usd_micros'], False
    estimate = request['estimated_cost_usd_micros']
    return estimate if estimate is not None else 0, None, (
        estimate is None or row['state'] == 'settled')


def _totals(conn, s, level):
    result = {'active_reservations': 0, 'estimated_exposure_usd_micros': 0,
              'observed_cost_usd_micros': None, 'unknown_cost_reservations': 0,
              'observations': 0, 'provider_reported_observations': 0, 'operator_imported_observations': 0,
              'provider_reported_cost_usd_micros': None, 'operator_imported_cost_usd_micros': None}
    for row in _rows_level(conn, s, level):
        estimate, amount, unknown = _exposure(row)
        result['active_reservations'] += int(row['state'] in ACTIVE)
        result['estimated_exposure_usd_micros'] += estimate
        result['unknown_cost_reservations'] += int(unknown)
        if amount is not None:
            # Python integers preserve exact sums without SQLite SUM overflow.
            result['observed_cost_usd_micros'] = (result['observed_cost_usd_micros'] or 0) + amount
            result['observations'] += 1
            result[row['receipt_source'] + '_observations'] += 1
            source_total = row['receipt_source'] + '_cost_usd_micros'
            result[source_total] = (result[source_total] or 0) + amount
    return result


def _admit(conn, s, req, *, adding):
    estimate = req['estimated_cost_usd_micros']
    for level in LEVELS:
        policy = _policy(conn, s, level)
        total = _totals(conn, s, level)
        need(total['active_reservations'] + int(adding) <= policy['max_concurrent'],
             level + ' concurrency cap reached')
        need(req['duration_seconds'] <= policy['max_duration_seconds'], level + ' time cap exceeded')
        cap = policy['max_cost_usd_micros']
        if cap is not None:
            need(total['unknown_cost_reservations'] == 0 and
                 (req['billing_mode'] == 'local_no_api' or estimate is not None),
                 level + ' monetary admission denied: unknown cost/exposure')
            used = (total['observed_cost_usd_micros'] or 0) + total['estimated_exposure_usd_micros']
            if adding and estimate is not None:
                used += estimate
            need(used <= cap, level + ' USD-micros budget exposure exceeded')


def _match_row(conn, scope, reservation_id, *, live):
    s = _scope(scope)
    need(identifier(reservation_id), 'invalid reservation id')
    _bound(conn, s, live=live)
    row = conn.execute('SELECT * FROM runtime_budget_reservations WHERE reservation_id=?',
                       (reservation_id,)).fetchone()
    need(row and all(row[k] == s[k] for k in SCOPE_FIELDS), 'reservation is outside exact scope')
    return row


def _view(row, now):
    state = row['state']
    # Do NOT return raw project token or receipt fingerprint in reports.
    return {'reservation_id': row['reservation_id'], 'org_id': row['org_id'],
            'project_id': row['project_id'], 'worker_id': row['worker_id'],
            'job_id': row['job_id'], 'lease_generation': row['lease_generation'],
            'state': state, 'deadline': row['deadline'], 'created_at': row['created_at'],
            'started_at': row['started_at'], 'stopped_at': row['stopped_at'],
            'remaining_seconds': max(0, row['deadline'] - now) if now >= row['updated_at'] else 0,
            'stop_required': state in ('started', 'stopping') and
                             (state == 'stopping' or now >= row['deadline'] or now < row['updated_at']),
            'expired_unstarted': state == 'reserved' and now >= row['deadline'],
            'outcome': row['outcome'], 'actual_cost_usd_micros': row['actual_cost_usd_micros'],
            'receipt_source': row['receipt_source'],
            'estimated_cost_usd_micros': json.loads(row['request_json'])['estimated_cost_usd_micros'],
            'billing_mode': json.loads(row['request_json'])['billing_mode'],
            'authenticated_billing': False, 'hard_cpu_memory_enforced': False}


def reserve_in_transaction(conn, scope, reservation_id, request, *, now=None):
    """Caller holds BEGIN IMMEDIATE; commit reservation with queue claim."""
    s, r, now = _scope(scope), _request(request), _time(now)
    need(identifier(reservation_id) and now + r['duration_seconds'] <= MAX_TIMESTAMP, 'invalid reservation identity/deadline')
    initialize_in_transaction(conn)
    _bound(conn, s)
    _sweep_unstarted(conn, now)
    digest = _fingerprint([s, reservation_id, r])
    existing = conn.execute('SELECT * FROM runtime_budget_reservations WHERE reservation_id=?',
                            (reservation_id,)).fetchone()
    if existing:
        need(existing['request_digest'] == digest, 'reservation id already bound to another request')
        return dict(_view(existing, now), replayed=True)
    same_job = conn.execute('SELECT 1 FROM runtime_budget_reservations WHERE scope_token=? AND job_id=? AND lease_generation=?',
                            (s['scope_token'], r['job_id'], r['lease_generation'])).fetchone()
    need(not same_job, 'job lease generation already has a reservation')
    # Fencing a new generation does not establish that the OLD process stopped.
    # Do not let a different worker's newer lease overlap a dispatched job.
    prior = conn.execute('SELECT lease_generation,state FROM runtime_budget_reservations '
                         'WHERE scope_token=? AND job_id=? ORDER BY lease_generation DESC',
                         (s['scope_token'],r['job_id'])).fetchall()
    need(not any(p['state'] in ACTIVE for p in prior), 'previous job generation still holds an admission')
    need(not prior or prior[0]['lease_generation'] < r['lease_generation'], 'stale job lease generation')
    _admit(conn, s, r, adding=True)
    conn.execute('INSERT INTO runtime_budget_reservations '
                 '(reservation_id,org_id,project_id,scope_token,worker_id,job_id,lease_generation,'
                 'request_json,request_digest,created_at,deadline,updated_at,state) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                 (reservation_id,s['org_id'],s['project_id'],s['scope_token'],s['worker_id'],r['job_id'],
                  r['lease_generation'],_canonical(r),digest,now,now+r['duration_seconds'],now,'reserved'))
    return dict(_view(_match_row(conn,s,reservation_id,live=True), now), replayed=False)


def reserve(conn, scope, reservation_id, request, *, now=None):
    with _write(conn):
        return reserve_in_transaction(conn, scope, reservation_id, request, now=now)


def mark_started_in_transaction(conn, scope, reservation_id, reviewed_digest, *, now=None):
    """Pre-dispatch fence. Only the FIRST committed transition permits spawn.

    Caller must verify the live queue lease/generation, authority and current
    reviewed action in the SAME transaction. After successful commit, enforce
    remaining time with the owned process's monotonic timeout and cancellation.
    """
    now = _time(now)
    _require_tx(conn)
    row = _match_row(conn, scope, reservation_id, live=True)
    req = json.loads(row['request_json'])
    need(req['reviewed_digest'] == reviewed_digest, 'reviewed action changed')
    if row['state'] != 'reserved':
        return dict(_view(row, now), dispatch_permitted=False, replayed=True)
    need(row['updated_at'] <= now < row['deadline'], 'reservation deadline elapsed or clock regressed')
    _sweep_unstarted(conn, now)
    _admit(conn, scope, req, adding=False)
    conn.execute("UPDATE runtime_budget_reservations SET state='started',started_at=?,updated_at=? WHERE reservation_id=?",
                 (now, now, reservation_id))
    return dict(_view(_match_row(conn, scope, reservation_id, live=True), now), dispatch_permitted=True, replayed=False)


def mark_started(conn, scope, reservation_id, reviewed_digest, *, now=None):
    with _write(conn):
        return mark_started_in_transaction(conn, scope, reservation_id, reviewed_digest, now=now)


def cancel_in_transaction(conn, scope, reservation_id, *, now=None):
    now = _time(now)
    _require_tx(conn)
    # Exact historical fencing permits stopping a worker after project rebind.
    row = _match_row(conn, scope, reservation_id, live=False)
    need(now >= row['updated_at'], 'clock regressed')
    if row['state'] == 'reserved':
        conn.execute("UPDATE runtime_budget_reservations SET state='cancelled_unstarted',outcome='cancelled',"
                     "updated_at=? WHERE reservation_id=?", (now, reservation_id))
    elif row['state'] == 'started':
        conn.execute("UPDATE runtime_budget_reservations SET state='stopping',updated_at=? WHERE reservation_id=?",
                     (now, reservation_id))
    return _view(_match_row(conn,scope,reservation_id,live=False), now)


def cancel(conn, scope, reservation_id, *, now=None):
    with _write(conn):
        return cancel_in_transaction(conn, scope, reservation_id, now=now)


def settle_in_transaction(conn, scope, reservation_id, outcome, *, receipt=None, now=None):
    """Trusted executor confirms actual process stopped (not lease expiry).

    A later exact normalized cost receipt can fill missing cost, but a second
    different receipt or altered replay is rejected; no duplicate deductions.
    """
    now, receipt = _time(now), _receipt(receipt)
    _require_tx(conn)
    need(outcome in ('completed','failed','cancelled','timed_out'), 'invalid terminal outcome')
    row = _match_row(conn, scope, reservation_id, live=False)
    need(now >= row['updated_at'] and row['state'] in ('started','stopping','settled'),
         'only dispatched work with confirmed termination can settle')
    if row['state'] == 'settled':
        need(row['outcome'] == outcome, 'settlement outcome already fixed')
    request = json.loads(row['request_json'])
    need(not receipt or request['billing_mode'] != 'local_no_api', 'local no-API request cannot accept a paid receipt')
    if receipt is not None:
        source, provider, sha, amount = (receipt[k] for k in ('source','provider','receipt_sha256','cost_usd_micros'))
        digest = _fingerprint([scope,reservation_id,receipt])
        prior = conn.execute('SELECT reservation_id,receipt_digest FROM runtime_budget_receipts WHERE provider=? AND receipt_sha256=?',
                             (provider,sha)).fetchone()
        if row['receipt_sha256'] is not None:
            need(row['receipt_provider']==provider and row['receipt_sha256']==sha and prior and
                 prior['reservation_id']==reservation_id and prior['receipt_digest']==digest,
                 'settlement receipt already fixed')
            return dict(_view(row,now), replayed=True)
        need(not prior, 'receipt already settled another reservation')
        conn.execute('INSERT INTO runtime_budget_receipts VALUES(?,?,?,?)', (provider,sha,reservation_id,digest))
        conn.execute('UPDATE runtime_budget_reservations SET actual_cost_usd_micros=?,receipt_source=?,receipt_provider=?,receipt_sha256=? '
                     'WHERE reservation_id=?', (amount,source,provider,sha,reservation_id))
    elif row['state'] == 'settled':
        return dict(_view(row,now), replayed=True)
    conn.execute("UPDATE runtime_budget_reservations SET state='settled',outcome=?,stopped_at=COALESCE(stopped_at,?),updated_at=? WHERE reservation_id=?",
                 (outcome,now,now,reservation_id))
    return dict(_view(_match_row(conn,scope,reservation_id,live=False),now), replayed=False)


def settle(conn, scope, reservation_id, outcome, *, receipt=None, now=None):
    with _write(conn):
        return settle_in_transaction(conn, scope, reservation_id, outcome, receipt=receipt, now=now)


def expire_in_transaction(conn, *, now=None):
    """Report overdue dispatched reservations; never release their slots."""
    now = _time(now)
    initialize_in_transaction(conn)
    _sweep_unstarted(conn, now)
    rows = conn.execute("SELECT * FROM runtime_budget_reservations WHERE state='stopping' OR (state='started' AND (deadline<=? OR updated_at>?)) ORDER BY reservation_id", (now, now))
    return [_view(row, now) for row in rows]


def expire(conn, *, now=None):
    with _write(conn):
        return expire_in_transaction(conn, now=now)


def status(conn, scope, reservation_id, *, now=None):
    return _view(_match_row(conn,scope,reservation_id,live=False),_time(now))


def summary(conn, scope):
    """Exact local accounting namespace/project/worker totals, no auth implied.

    Operator must separately authorize workspace-wide rollups; don't expose the
    org totals to an arbitrary project member. Call after expire() to reap the
    unstarted admissions that will never dispatch. Live scope required.
    """
    s = _scope(scope)
    own = not conn.in_transaction
    if own:
        conn.execute('BEGIN')
    try:
        _bound(conn,s)
        results = {}
        for level in LEVELS:
            limits = _policy(conn,s,level)
            total = _totals(conn,s,level)
            cap = limits['max_cost_usd_micros']
            remaining = None if cap is None or total['unknown_cost_reservations'] else (
                cap - (total['observed_cost_usd_micros'] or 0) - total['estimated_exposure_usd_micros'])
            results[level] = dict(total, limits=limits, remaining_admission_usd_micros=remaining)
        if own:
            conn.commit()
        return {'levels':results,'authenticated_billing':False,'hard_cpu_memory_enforced':False,
                'accounting_namespace_only':True,'provider_hard_spend_enforced':False}
    except BaseException:
        if own:
            conn.rollback()
        raise


def quarantine_after_restore_in_transaction(conn):
    """Cancel unstarted holds; keep started slots/cost exposure until reconciliation."""
    _require_tx(conn)
    tables={r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    expected={'runtime_budget_projects','runtime_budget_policies','runtime_budget_reservations','runtime_budget_receipts'}
    if not tables.intersection(expected):return 0
    need(expected<=tables,'incomplete restored budget schema')
    now=_time(None)
    a=conn.execute("UPDATE runtime_budget_reservations SET state='cancelled_unstarted',outcome='cancelled',updated_at=MAX(updated_at,?) WHERE state='reserved'",(now,)).rowcount
    b=conn.execute("UPDATE runtime_budget_reservations SET state='stopping',updated_at=MAX(updated_at,?) WHERE state='started'",(now,)).rowcount
    return a+b
