"""Remote worker enrollment and pull reservation foundation. No remote execution.

All service functions use one trusted coordinator SQLite connection. Each
worker request authenticates before reading or mutating any job state, in the
same transaction as the queue fence. Only the local operator can grant a
project or create an offer. No shell, provider calls, source delivery or
acceptance proof is implemented here.
"""
import hashlib
import hmac
import json
import math
import re
import secrets

from agenthq import durable_jobs as q, mission, runtime_manifest as guard, workspace_snapshot as snapshots

MARKER = 'remote-workers/1'
SCHEMA = 1
PURPOSE = 'metadata-reservation-only'
CAPABILITIES = frozenset(('snapshot.read','proof.run','provider.codex'))
MAX_ENROLL_TTL = 600
MAX_CREDENTIAL_TTL = 3600
MAX_OFFER_TTL = 300
MAX_LEASE = 60
MAX_MESSAGE = 16384
_TOKEN = re.compile(r'[A-Za-z0-9_-]{43}\Z')
_HEX = re.compile(r'[0-9a-f]{64}\Z')
_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,95}\Z')
_SHA = re.compile(r'(?:[0-9a-f]{40}|[0-9a-f]{64})\Z')


class RemoteError(ValueError):
    """Fixed reason; never echo a credential, raw request or path."""


def _need(value, reason):
    if not value:
        raise RemoteError(reason)


def _integer(value, low=1, high=2**63-1):
    _need(type(value) is int and low <= value <= high, 'invalid_number')
    return value


def _text(value, pattern, reason):
    _need(type(value) is str and pattern.fullmatch(value), reason)
    return value


def _ident(value):
    return _text(value, _ID, 'invalid_identity')


def _digest(value):
    return _text(value, _HEX, 'invalid_digest')


def _oid(value):
    return _text(value, _SHA, 'invalid_commit')


def _token(value):
    return _text(value, _TOKEN, 'unauthorized')


def _hash(data):
    return hashlib.sha256(data).hexdigest()


def _token_hash(kind, token):
    return _hash(('agenthq/remote-worker/' + kind + '/1\0' + _token(token)).encode('ascii'))


def _key_id(credential):
    # Distinct public fingerprint, not the credential-authentication digest.
    return _token_hash('key-id', credential)


def canonical(value):
    try:
        raw = json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(',', ':'), allow_nan=False).encode('ascii')
    except (TypeError, ValueError, UnicodeError, RecursionError, OverflowError) as exc:
        raise RemoteError('invalid_message') from exc
    _need(len(raw) <= MAX_MESSAGE, 'message_too_large')
    return raw


def load(raw):
    """Bound and strictly decode untrusted serialized messages."""
    _need(type(raw) is bytes and 0 < len(raw) <= MAX_MESSAGE, 'invalid_message_size')
    def pairs(items):
        data = dict(items)
        _need(len(data) == len(items), 'duplicate_field')
        return data
    def reject(_value):
        raise RemoteError('invalid_number')
    def finite(value):
        item = float(value)
        _need(math.isfinite(item), 'invalid_number')
        return item
    try:
        return json.loads(raw.decode('ascii'), object_pairs_hook=pairs, parse_constant=reject, parse_float=finite)
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise RemoteError('invalid_message') from exc


def _caps(values):
    _need(type(values) is list and 1 <= len(values) <= len(CAPABILITIES)
          and all(type(x) is str and x in CAPABILITIES for x in values)
          and len(values) == len(set(values)), 'invalid_capabilities')
    return sorted(values)


def _observations(runtime_id, toolchain_id, capabilities):
    return _ident(runtime_id), _digest(toolchain_id), _caps(capabilities)


def _ready(conn):
    return bool(conn.execute('SELECT 1 FROM meta WHERE key=? AND value=?', (MARKER,'1')).fetchone())


def migrate(conn):
    """Owner-controlled migration, additive. Not invoked by worker requests."""
    q.migrate(conn)
    guard.migrate(conn)
    if _ready(conn):
        return
    with mission._write(conn):
        if _ready(conn):
            return
        conn.execute('''CREATE TABLE remote_workers (
            worker_id TEXT PRIMARY KEY, store_digest TEXT NOT NULL, project_id INTEGER NOT NULL,
            scope_digest TEXT NOT NULL, runtime_id TEXT NOT NULL,toolchain_id TEXT NOT NULL,
            capabilities_json TEXT NOT NULL, state TEXT NOT NULL CHECK(state IN ('pending','active','revoked')),
            enrollment_digest TEXT UNIQUE, enrollment_issued_at REAL NOT NULL, enrollment_expires_at REAL NOT NULL,
            credential_ttl INTEGER NOT NULL, credential_digest TEXT UNIQUE,worker_key_id TEXT UNIQUE,
            credential_issued_at REAL, credential_expires_at REAL, last_seen_at REAL, revoked_at REAL)''')
        conn.execute('''CREATE TABLE remote_worker_offers (
            offer_id TEXT PRIMARY KEY, job_id INTEGER NOT NULL, initial_generation INTEGER NOT NULL,
            project_id INTEGER NOT NULL, scope_digest TEXT NOT NULL, worker_id TEXT NOT NULL REFERENCES remote_workers(worker_id),
            worker_key_id TEXT NOT NULL,spec_digest TEXT NOT NULL, snapshot_digest TEXT NOT NULL,commit_sha TEXT NOT NULL,
            tree_oid TEXT NOT NULL,repo_digest TEXT NOT NULL, approval_nonce TEXT NOT NULL, plan_digest TEXT NOT NULL,
            approval_envelope_digest TEXT NOT NULL,capabilities_json TEXT NOT NULL, created_at REAL NOT NULL,expires_at REAL NOT NULL,
            state TEXT NOT NULL CHECK(state IN ('offered','delivered','closed')), delivered_generation INTEGER,
            sequence INTEGER, delivery_digest TEXT, durable_lease_digest TEXT, delivery_expires_at INTEGER, closed_at REAL)''')
        conn.execute("CREATE UNIQUE INDEX remote_offer_job_open ON remote_worker_offers(job_id) WHERE state IN ('offered','delivered')")
        conn.execute("CREATE UNIQUE INDEX remote_offer_worker_open ON remote_worker_offers(worker_id) WHERE state IN ('offered','delivered')")
        conn.execute('INSERT INTO meta VALUES (?,?)', (MARKER,'1'))


def _scope(conn, pid, scope):
    return q._scope(conn,_integer(pid),scope)


def _scope_current(conn, worker):
    row = conn.execute('SELECT scope_token FROM projects WHERE id=?',(worker['project_id'],)).fetchone()
    _need(row is not None and type(row[0]) is str and
          hmac.compare_digest(_hash(row[0].encode('ascii')),worker['scope_digest']), 'unauthorized')
    _need(hmac.compare_digest(worker['store_digest'],guard._store_identity(conn)), 'unauthorized')
    return row[0]


def _worker(conn, worker_id):
    _need(_ready(conn), 'registry_unavailable')
    row=conn.execute('SELECT * FROM remote_workers WHERE worker_id=?',(_ident(worker_id),)).fetchone()
    _need(row is not None,'unauthorized')
    return row


def _public_worker(row):
    return {'worker_id': row['worker_id'],'worker_key_id':row['worker_key_id'],
            'project_id':row['project_id'],'scope_digest':row['scope_digest'],
            'runtime_id':row['runtime_id'],'toolchain_id':row['toolchain_id'],
            'declared_capabilities':json.loads(row['capabilities_json']),
            'state':row['state'],'credential_expires_at':row['credential_expires_at'],
            'last_seen_at':row['last_seen_at'],'execution_authorized':False}


def issue_enrollment(conn, project_id, scope_token, worker_id, *,runtime_id,toolchain_id,capabilities,
                     enrollment_ttl=300,credential_ttl=1800,allow_enroll=False):
    """Explicit local operator selection; returns one secret once, never a worker key in logs."""
    _need(allow_enroll is True,'explicit_enrollment_required')
    worker_id=_ident(worker_id)
    runtime_id,toolchain_id,caps=_observations(runtime_id,toolchain_id,capabilities)
    _integer(enrollment_ttl,1,MAX_ENROLL_TTL);_integer(credential_ttl,1,MAX_CREDENTIAL_TTL)
    migrate(conn)
    with mission._write(conn):
        sh=_scope(conn,project_id,scope_token);now=q._clock(conn)
        _need(conn.execute('SELECT 1 FROM remote_workers WHERE worker_id=?',(worker_id,)).fetchone() is None,
              'worker_id_already_registered')
        secret=secrets.token_urlsafe(32)
        conn.execute('''INSERT INTO remote_workers(worker_id,store_digest,project_id,scope_digest,runtime_id,toolchain_id,
            capabilities_json,state,enrollment_digest,enrollment_issued_at,enrollment_expires_at,credential_ttl)
            VALUES(?,?,?,?,?,?,?,'pending',?,?,?,?)''',
            (worker_id,guard._store_identity(conn),project_id,sh,runtime_id,toolchain_id,canonical(caps).decode(),
             _token_hash('enrollment',secret),now,now+enrollment_ttl,credential_ttl))
        return {'worker_id':worker_id,'enrollment_token':secret,'expires_at':now+enrollment_ttl,
                'project_id':project_id,'scope_digest':sh,'runtime_id':runtime_id,'toolchain_id':toolchain_id,
                'declared_capabilities':caps,'execution_authorized':False}


def enroll(conn, worker_id, enrollment_token, *, runtime_id,toolchain_id,capabilities):
    """Authenticated one-shot enrollment. Echoing metadata is not hardware/tool attestation."""
    digest=_token_hash('enrollment',enrollment_token)
    runtime_id,toolchain_id,caps=_observations(runtime_id,toolchain_id,capabilities)
    with mission._write(conn):
        row=_worker(conn,worker_id);now=q._clock(conn)
        _need(row['state']=='pending' and row['enrollment_digest'] is not None and
              hmac.compare_digest(row['enrollment_digest'],digest) and
              row['enrollment_issued_at']<=now<row['enrollment_expires_at'], 'unauthorized')
        _scope_current(conn,row)
        _need((runtime_id,toolchain_id,caps)==(row['runtime_id'],row['toolchain_id'],json.loads(row['capabilities_json'])),
              'enrollment_observation_mismatch')
        secret=secrets.token_urlsafe(32)
        key=_key_id(secret)
        conn.execute('''UPDATE remote_workers SET state='active',enrollment_digest=NULL,credential_digest=?,worker_key_id=?,
            credential_issued_at=?,credential_expires_at=?,last_seen_at=? WHERE worker_id=? AND state='pending' ''',
            (_token_hash('credential',secret),key,now,now+row['credential_ttl'],now,worker_id))
        return dict(_public_worker(_worker(conn,worker_id)),credential=secret)


def _authenticate(conn,worker_id,credential,now):
    row=_worker(conn,worker_id)
    digest=_token_hash('credential',credential)
    _need(row['state']=='active' and row['credential_digest'] is not None and
          hmac.compare_digest(row['credential_digest'],digest) and
          hmac.compare_digest(row['worker_key_id'],_key_id(credential)) and
          row['credential_issued_at']<=now<row['credential_expires_at'], 'unauthorized')
    scope=_scope_current(conn,row)
    _need(conn.execute("SELECT 1 FROM runtime_manifest_key_revocations WHERE kind='worker' AND key_id=?",
                       (row['worker_key_id'],)).fetchone() is None,'unauthorized')
    return row,scope


def heartbeat_worker(conn,worker_id,credential):
    with mission._write(conn):
        now=q._clock(conn);worker,_=_authenticate(conn,worker_id,credential,now)
        conn.execute('UPDATE remote_workers SET last_seen_at=? WHERE worker_id=?',(now,worker_id))
        return _public_worker(_worker(conn,worker_id))


def _offer_public(row):
    return {k:row[k] for k in ('offer_id','job_id','initial_generation','project_id','worker_id','state','expires_at',
                              'delivered_generation','sequence','spec_digest','snapshot_digest','commit_sha','tree_oid','plan_digest')}


def offer(conn,project_id,scope_token,job_id,worker_id,*,snapshot_archive,expected_snapshot_digest,
          approval_envelope,current_plan,authority,ttl=120,allow_offer=False):
    """Trusted local owner creates one metadata-only delivery. Requires genuine snapshot and signed plan.

    current_plan must be independently rebuilt by coordinator from reviewed actions/current data.
    No approval is consumed; raw action/path/envelope/snapshot bytes are not retained or returned.
    """
    _need(allow_offer is True,'explicit_offer_required');_integer(ttl,1,MAX_OFFER_TTL)
    _digest(expected_snapshot_digest)
    with mission._write(conn):
        worker=_worker(conn,worker_id);sh=_scope(conn,project_id,scope_token);now=q._clock(conn)
        _need(worker['state']=='active' and worker['project_id']==project_id and worker['scope_digest']==sh
              and worker['credential_issued_at']<=now<worker['credential_expires_at'],'worker_unavailable')
        _scope_current(conn,worker)
        row=q._row(conn,job_id,project_id,sh)
        _need(row['state']=='queued' and row['effect_at'] is None,'job_unavailable')
        spec=q._fresh(conn,row)
        # This alpha binds an initial standalone base snapshot, not an already
        # composed downstream dependency workspace or native retry checkpoint.
        _need(spec['expected_previous_attempt_id']==0 and not conn.execute(
            'SELECT 1 FROM mission_dependencies WHERE task_id=?',(spec['task_id'],)).fetchone(),
            'initial_dependency_free_jobs_only')
        snapshot=snapshots.verify_for_project(conn,project_id,scope_token,snapshot_archive,
                            expected_digest=expected_snapshot_digest,expected_commit_sha=spec['base_sha'])
        _need(type(current_plan) is dict and current_plan.get('project_id')==project_id and
              current_plan.get('scope_sha256')==sh and current_plan.get('spec_digest')==row['reviewed_digest'] and
              current_plan.get('snapshot_manifest_digest')==snapshot['manifest_digest'] and
              current_plan.get('worker_id')==worker_id and current_plan.get('worker_key_id')==worker['worker_key_id'] and
              current_plan.get('runtime_id')==worker['runtime_id'] and current_plan.get('toolchain_id')==worker['toolchain_id'],
              'reviewed_plan_scope_mismatch')
        caps=_caps(current_plan.get('capabilities'))
        _need(set(caps)<=set(json.loads(worker['capabilities_json'])),'worker_capability_mismatch')
        repo=current_plan.get('repo')
        _need(type(repo) is dict and repo.get('commit_sha')==snapshot['commit_sha'] and
              repo.get('tree_oid')==snapshot['tree_oid'],'snapshot_commit_mismatch')
        # Real authority verification; neither a digest nor a claimed approval status suffices.
        receipt=guard.verify_issued(conn,approval_envelope,current_plan,authority=authority,in_transaction=True)
        now=q._clock(conn)
        deadline=min(now+ttl,worker['credential_expires_at'],approval_envelope['expires_at'])
        _need(deadline-now>=3,'offer_expired')
        _need(conn.execute("SELECT 1 FROM remote_worker_offers WHERE (job_id=? OR worker_id=?) AND state IN ('offered','delivered')",
                           (job_id,worker_id)).fetchone() is None,'offer_already_open')
        oid=secrets.token_hex(32)
        conn.execute('''INSERT INTO remote_worker_offers(offer_id,job_id,initial_generation,project_id,scope_digest,worker_id,
            worker_key_id,spec_digest,snapshot_digest,commit_sha,tree_oid,repo_digest,approval_nonce,plan_digest,
            approval_envelope_digest,capabilities_json,created_at,expires_at,state)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'offered')''',
            (oid,job_id,row['generation'],project_id,sh,worker_id,worker['worker_key_id'], row['reviewed_digest'],
             snapshot['manifest_digest'],snapshot['commit_sha'],snapshot['tree_oid'],_hash(guard.canonical(repo)),
             receipt['nonce'],receipt['plan_digest'],_hash(guard.canonical(approval_envelope)),canonical(caps).decode(),now,deadline))
        return _offer_public(_offer(conn,oid))


def _offer(conn,offer_id):
    row=conn.execute('SELECT * FROM remote_worker_offers WHERE offer_id=?',(_digest(offer_id),)).fetchone()
    _need(row is not None,'offer_unavailable')
    return row


def _check_offer(conn,offer_row,worker,scope,now):
    _need(offer_row['worker_id']==worker['worker_id'] and offer_row['worker_key_id']==worker['worker_key_id'] and
          offer_row['project_id']==worker['project_id'] and offer_row['scope_digest']==worker['scope_digest'] and
          offer_row['created_at']<=now<offer_row['expires_at'],'offer_unavailable')
    approved=conn.execute('SELECT * FROM runtime_manifest_approvals WHERE nonce=?',(offer_row['approval_nonce'],)).fetchone()
    _need(approved is not None and approved['state']=='issued' and approved['project_id']==worker['project_id'] and
          approved['worker_key_id']==worker['worker_key_id'] and approved['plan_digest']==offer_row['plan_digest'] and
          approved['envelope_digest']==offer_row['approval_envelope_digest'] and approved['issued_at']<=now<approved['expires_at'],
          'approval_unavailable')
    guard._key_check(conn,approved['authority_key_id'],approved['worker_key_id'])
    repo=guard._repository(conn,worker['project_id'],scope,offer_row['commit_sha'])
    _need(hmac.compare_digest(_hash(guard.canonical(repo)),offer_row['repo_digest']) and
          repo['tree_oid']==offer_row['tree_oid'],'repository_changed')
    row=q._row(conn,offer_row['job_id'],worker['project_id'],worker['scope_digest'],offer_row['spec_digest'])
    spec=q._fresh(conn,row)
    _need(spec['base_sha']==offer_row['commit_sha'] and spec['expected_previous_attempt_id']==0 and
          not conn.execute('SELECT 1 FROM mission_dependencies WHERE task_id=?',(spec['task_id'],)).fetchone(),
          'job_changed')
    return row


def _lease_duration(now, deadline, requested):
    _integer(requested,2,MAX_LEASE)
    # Leave a conservative gap for clock movement while q validates a claim.
    duration=min(requested,int(deadline-now)-1)
    _need(duration>=2,'offer_expired')
    return duration


def _signature(body,credential):
    # Shared per-worker HMAC authenticates this delivery transport; it cannot
    # replace the separate coordinator-only signed approval or server state.
    key=hmac.new(_token(credential).encode('ascii'),b'agenthq/remote-delivery/key/1',hashlib.sha256).digest()
    return hmac.new(key,b'agenthq/remote-delivery/envelope/1\0'+canonical(body),hashlib.sha256).hexdigest()


def _delivery(conn,offer_row,worker,job,credential,sequence,lease_digest,now):
    expiration=int(min(job['lease_expires_at'],offer_row['expires_at'],worker['credential_expires_at']))
    issued=int(now);_need(issued<expiration and expiration-issued<=MAX_LEASE,'offer_expired')
    body=dict(schema=SCHEMA,purpose=PURPOSE,offer_id=offer_row['offer_id'],sequence=sequence,
              worker_id=worker['worker_id'],worker_key_id=worker['worker_key_id'],project_id=worker['project_id'],
              scope_digest=worker['scope_digest'],runtime_id=worker['runtime_id'],toolchain_id=worker['toolchain_id'],
              capabilities=json.loads(offer_row['capabilities_json']),job_id=job['id'],generation=job['generation'],
              spec_digest=offer_row['spec_digest'],snapshot_digest=offer_row['snapshot_digest'],commit_sha=offer_row['commit_sha'],
              tree_oid=offer_row['tree_oid'],plan_digest=offer_row['plan_digest'],issued_at=issued,expires_at=expiration,
              execution_authorized=False)
    envelope=dict(body,signature=_signature(body,credential))
    conn.execute('''UPDATE remote_worker_offers SET state='delivered',delivered_generation=?,sequence=?,delivery_digest=?,
                    durable_lease_digest=?,delivery_expires_at=? WHERE offer_id=?''',
                 (job['generation'],sequence,_hash(canonical(envelope)),lease_digest,expiration,offer_row['offer_id']))
    return envelope


_FIELDS=set('schema purpose offer_id sequence worker_id worker_key_id project_id scope_digest runtime_id toolchain_id capabilities job_id generation spec_digest snapshot_digest commit_sha tree_oid plan_digest issued_at expires_at execution_authorized signature'.split())


def verify_delivery(envelope,credential,expected_worker,*,now):
    """Worker-side bounded HMAC/identity check; metadata only, never execution permission.

    The worker knows this symmetric key and *cannot* independently attest the
    coordinator's approval. Coordinator checks recorded issue digest on renewals.
    """
    _need(type(envelope) is dict and set(envelope)==_FIELDS and type(expected_worker) is dict,'invalid_delivery')
    _need(type(envelope['schema']) is int and envelope['schema']==SCHEMA and envelope['purpose']==PURPOSE
          and envelope['execution_authorized'] is False,'invalid_delivery')
    for key in ('offer_id','worker_key_id','scope_digest','toolchain_id','spec_digest','snapshot_digest','plan_digest','signature'):
        _digest(envelope[key])
    for key in ('worker_id','runtime_id'):_ident(envelope[key])
    for key in ('commit_sha','tree_oid'):_oid(envelope[key])
    for key in ('sequence','project_id','job_id','generation'):_integer(envelope[key])
    issued=_integer(envelope['issued_at'],0);expiry=_integer(envelope['expires_at'],issued+1,issued+MAX_LEASE)
    _need(issued<=now<expiry,'delivery_expired')
    caps=_caps(envelope['capabilities'])
    _need(caps==envelope['capabilities'] and set(caps)<=set(_caps(expected_worker.get('declared_capabilities'))),
          'delivery_capability_mismatch')
    for key in ('worker_id','worker_key_id','project_id','scope_digest','runtime_id','toolchain_id'):
        _need(envelope[key]==expected_worker.get(key),'delivery_scope_mismatch')
    _need(hmac.compare_digest(_key_id(credential),envelope['worker_key_id']),'delivery_key_mismatch')
    body={k:v for k,v in envelope.items() if k!='signature'}
    _need(hmac.compare_digest(_signature(body,credential),envelope['signature']),'delivery_bad_mac')
    return {'purpose':PURPOSE,'job_id':envelope['job_id'],'generation':envelope['generation'],
            'sequence':envelope['sequence'],'execution_authorized':False}


def pull(conn,worker_id,credential,*,lease_seconds=30):
    """Only a pre-offered exact job can be reserved. Nothing is dispatched or executed."""
    _integer(lease_seconds,2,MAX_LEASE)
    with mission._write(conn):
        now=q._clock(conn);worker,scope=_authenticate(conn,worker_id,credential,now)
        offer_row=conn.execute("SELECT * FROM remote_worker_offers WHERE worker_id=? AND state='offered'",(worker_id,)).fetchone()
        if offer_row is None:
            conn.execute('UPDATE remote_workers SET last_seen_at=? WHERE worker_id=?',(now,worker_id))
            return None
        row=_check_offer(conn,offer_row,worker,scope,now)
        _need(row['state']=='queued' and row['generation']==offer_row['initial_generation'] and row['effect_at'] is None,
              'job_changed')
        now=q._clock(conn);_authenticate(conn,worker_id,credential,now)
        duration=_lease_duration(now,offer_row['expires_at'],lease_seconds)
        job=q.claim_in_transaction(conn,worker['project_id'],scope,worker_id,job_id=row['id'],
                                   lease_seconds=duration,allow_claim=True)
        _need(job is not None and job['generation']==row['generation']+1 and job['effect_at'] is None,'job_changed')
        now=q._clock(conn)
        _need(job['lease_expires_at']<=offer_row['expires_at'] and job['lease_expires_at']>now,'offer_expired')
        conn.execute('UPDATE remote_workers SET last_seen_at=? WHERE worker_id=?',(now,worker_id))
        # The queue lease capability is coordinator-only. Store its digest (not
        # the token) as a reservation fence; the worker never receives it.
        return _delivery(conn,offer_row,worker,job,credential,1,q._hash(job['lease_token']),now)


def _current_delivery_in_transaction(conn,worker_id,credential,envelope):
    """Existing exact, current metadata reservation fence; does not renew a lease."""
    _need(conn.in_transaction,'delivery_transaction_required')
    now=q._clock(conn);worker,scope=_authenticate(conn,worker_id,credential,now)
    verify_delivery(envelope,credential,_public_worker(worker),now=now)
    offer_row=_offer(conn,envelope['offer_id'])
    _need(offer_row['state']=='delivered' and offer_row['worker_id']==worker_id and
          offer_row['delivered_generation']==envelope['generation'] and offer_row['sequence']==envelope['sequence'] and
          hmac.compare_digest(offer_row['delivery_digest'],_hash(canonical(envelope))) and
          now<offer_row['delivery_expires_at'],'delivery_stale')
    row=_check_offer(conn,offer_row,worker,scope,now)
    # Recheck after source inspection before the reservation can be observed.
    # This lane does not authorize or begin an effect.
    now=q._clock(conn);_authenticate(conn,worker_id,credential,now)
    _need(now<offer_row['delivery_expires_at'],'delivery_expired')
    row=q._row(conn,offer_row['job_id'],worker['project_id'],worker['scope_digest'],offer_row['spec_digest'])
    _need(row['worker_id']==worker_id and row['generation']==envelope['generation'] and
          row['lease_digest'] is not None and hmac.compare_digest(row['lease_digest'],_digest(offer_row['durable_lease_digest'])) and
          row['lease_expires_at'] is not None and row['lease_expires_at']>now and row['state']=='leased' and
          row['effect_at'] is None and row['attempt_id'] is None and row['cancel_requested_at'] is None,'job_changed')
    return now,worker,scope,offer_row,row


def heartbeat_job(conn,worker_id,credential,envelope,*,lease_seconds=30):
    """Rotate the exact outstanding envelope once; stale/replay/expired deliveries never renew."""
    _integer(lease_seconds,2,MAX_LEASE)
    with mission._write(conn):
        now,worker,scope,offer_row,row=_current_delivery_in_transaction(conn,worker_id,credential,envelope)
        duration=_lease_duration(now,offer_row['expires_at'],lease_seconds)
        conn.execute('UPDATE durable_jobs SET lease_expires_at=?,last_heartbeat_at=?,updated_at=? WHERE id=?',
                     (now+duration,now,now,row['id']))
        conn.execute('UPDATE remote_workers SET last_seen_at=? WHERE worker_id=?',(now,worker_id))
        job=dict(row,lease_expires_at=now+duration)
        return _delivery(conn,offer_row,worker,job,credential,envelope['sequence']+1,offer_row['durable_lease_digest'],now)


def _close_offer(conn,offer_row,now):
    """Cancel only our exact never-dispatched reservation; never assert process stop."""
    if offer_row['state']=='delivered':
        row=conn.execute('SELECT * FROM durable_jobs WHERE id=?',(offer_row['job_id'],)).fetchone()
        if (row is not None and row['project_id']==offer_row['project_id'] and row['scope_digest']==offer_row['scope_digest'] and
                row['worker_id']==offer_row['worker_id'] and row['generation']==offer_row['delivered_generation'] and
                row['state']=='leased' and row['attempt_id'] is None and row['effect_at'] is None and
                row['lease_digest'] is not None and hmac.compare_digest(row['lease_digest'],_digest(offer_row['durable_lease_digest']))):
            conn.execute("""UPDATE durable_jobs SET state='cancelled',cancel_requested_at=?,updated_at=?,
                         lease_digest=NULL,lease_expires_at=NULL WHERE id=?""",(now,now,row['id']))
            q._event(conn,row['id'],'remote_reservation_cancelled',now)
    conn.execute("UPDATE remote_worker_offers SET state='closed',delivery_digest=NULL,durable_lease_digest=NULL,closed_at=? WHERE offer_id=?",
                 (now,offer_row['offer_id']))


def withdraw(conn,project_id,scope_token,offer_id,*,allow_withdraw=False):
    _need(allow_withdraw is True,'explicit_withdraw_required')
    with mission._write(conn):
        now=q._clock(conn);sh=_scope(conn,project_id,scope_token);row=_offer(conn,offer_id)
        _need(row['project_id']==project_id and row['scope_digest']==sh,'offer_unavailable')
        if row['state']!='closed':_close_offer(conn,row,now)
        return _offer_public(_offer(conn,offer_id))


def revoke(conn,project_id,scope_token,worker_id,*,actor,allow_revoke=False):
    _need(allow_revoke is True,'explicit_revocation_required');_ident(actor)
    with mission._write(conn):
        now=q._clock(conn);sh=_scope(conn,project_id,scope_token);row=_worker(conn,worker_id)
        _need(row['project_id']==project_id and row['scope_digest']==sh,'worker_unavailable')
        if row['state']!='revoked':
            conn.execute("UPDATE remote_workers SET state='revoked',enrollment_digest=NULL,credential_digest=NULL,revoked_at=? WHERE worker_id=?",
                         (now,worker_id))
            if row['worker_key_id'] is not None:
                # Same transaction and semantics as the D key revocation API.
                conn.execute("INSERT INTO runtime_manifest_key_revocations VALUES('worker',?,?,?) ON CONFLICT(kind,key_id) DO NOTHING",
                             (row['worker_key_id'],int(now),actor))
            for item in conn.execute("SELECT * FROM remote_worker_offers WHERE worker_id=? AND state!='closed'",(worker_id,)).fetchall():
                _close_offer(conn,item,now)
        return dict(_public_worker(_worker(conn,worker_id)),process_stopped=False)


def quarantine_after_restore_in_transaction(conn):
    """Trusted restore hook: disable all copied credentials/offers, not direct queue recovery."""
    _need(conn.in_transaction,'restore_transaction_required')
    if not _ready(conn):return 0
    import time
    now=time.time()
    cur=conn.execute("UPDATE remote_workers SET state='revoked',enrollment_digest=NULL,credential_digest=NULL,revoked_at=? WHERE state!='revoked'",(now,))
    conn.execute("UPDATE remote_worker_offers SET state='closed',delivery_digest=NULL,durable_lease_digest=NULL,closed_at=? WHERE state!='closed'",(now,))
    return cur.rowcount
