"""Local owner-approved mobile pairing and one-use signed cancel intents.

No PWA/HTTP route, external QR service, remote worker authorization, generic shell,
provider token or automatic consent. All callers here are trusted server-side code.
Mobile credentials are separate from the private owner/browser credential.
"""
from contextlib import closing, contextmanager
import hashlib
import hmac
import json
import math
import re
import secrets
import time

from agenthq import durable_jobs, private_access as auth

MARKER = 'mobile-pairing/1'
_TOKEN = re.compile(r'[A-Za-z0-9_-]{43}\Z')
_DEVICE = re.compile(r'[a-f0-9]{32}\Z')
_SHA = re.compile(r'[a-f0-9]{64}\Z')
_CANCEL_STATES = frozenset(('queued','leased','dispatched'))
_DDL = (
    """CREATE TABLE mobile_pair_codes(code_digest TEXT PRIMARY KEY,policy_digest TEXT NOT NULL,owner_id TEXT NOT NULL,
        project_id INTEGER NOT NULL,scope_digest TEXT NOT NULL,owner_session_digest TEXT NOT NULL,issued_at REAL NOT NULL,expires_at REAL NOT NULL,
        device_ttl INTEGER NOT NULL,used_at REAL,revoked_at REAL)""",
    """CREATE TABLE mobile_devices(id TEXT PRIMARY KEY,policy_digest TEXT NOT NULL,owner_id TEXT NOT NULL,
        project_id INTEGER NOT NULL,scope_digest TEXT NOT NULL,credential_digest TEXT NOT NULL UNIQUE,
        generation INTEGER NOT NULL DEFAULT 0,issued_at REAL NOT NULL,expires_at REAL NOT NULL,revoked_at REAL)""",
    """CREATE TABLE mobile_sessions(digest TEXT PRIMARY KEY,device_id TEXT NOT NULL REFERENCES mobile_devices(id),
        generation INTEGER NOT NULL,issued_at REAL NOT NULL,expires_at REAL NOT NULL)""",
    """CREATE TABLE mobile_action_grants(nonce_digest TEXT PRIMARY KEY,device_id TEXT NOT NULL REFERENCES mobile_devices(id),
        owner_session_digest TEXT NOT NULL,body_digest TEXT NOT NULL,signer_digest TEXT NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('issued','consumed','revoked')),issued_at REAL NOT NULL,expires_at REAL NOT NULL,
        project_id INTEGER NOT NULL,job_id INTEGER NOT NULL,receipt_json TEXT)""",
    """CREATE TABLE mobile_events(id INTEGER PRIMARY KEY AUTOINCREMENT,kind TEXT NOT NULL,project_id INTEGER NOT NULL,
        device_id TEXT,job_id INTEGER,recorded_at REAL NOT NULL)""",
    "CREATE TABLE mobile_clock(id INTEGER PRIMARY KEY CHECK(id=1),high_water REAL NOT NULL,monotonic REAL NOT NULL)",
)


class MobileError(ValueError):
    """Safe fixed-purpose denial without raw tokens or payload."""


def _need(ok,msg):
    if not ok:raise MobileError(msg)


def _id(x):
    _need(type(x) is int and 0<x<2**63,'Invalid mobile identity')
    return x


def _ttl(value,maximum):
    _need(type(value) is int and 1<=value<=maximum,'Invalid bounded mobile TTL')
    return value


def _gen(x):
    _need(type(x) is int and 0<=x<2**63,'Invalid generation')
    return x


def _sha(x):
    _need(type(x) is str and _SHA.fullmatch(x),'Exact SHA-256 digest required')
    return x


def _device(x):
    _need(type(x) is str and _DEVICE.fullmatch(x),'Invalid mobile device identity')
    return x


def _hash(s):return hashlib.sha256(s.encode('utf-8')).hexdigest()


def _secret(kind,x):
    _need(type(x) is str and _TOKEN.fullmatch(x),'Invalid mobile credential')
    return _hash('mobile/'+kind+'\0'+x)


def _token():return secrets.token_urlsafe(32)


def _canonical(x):return json.dumps(x,sort_keys=True,ensure_ascii=True,separators=(',',':'),allow_nan=False)


def _signer(key):
    _need(type(key) is bytes and 32<=len(key)<=128,'Local signing authority key required')
    return hashlib.sha256(key).hexdigest()


def _signature(body,key):
    _signer(key)
    return hmac.new(key,b'AgentHQ-Mobile-Cancel-v1\0'+_canonical(body).encode('ascii'),hashlib.sha256).hexdigest()


def _ready(conn):return bool(conn.execute('SELECT 1 FROM meta WHERE key=?',(MARKER,)).fetchone())


def _migrate(conn):
    _need(conn.in_transaction,'Caller-owned private workspace transaction required')
    if not _ready(conn):
        for sql in _DDL:conn.execute(sql)
        conn.execute('INSERT INTO meta(key,value) VALUES (?,?)',(MARKER,'1'))


def _clock(conn,access):
    _need(conn.in_transaction and _ready(conn),'Mobile pairing ledger unavailable')
    now,mono=access.clock(),time.monotonic()
    r=conn.execute('SELECT high_water,monotonic FROM mobile_clock WHERE id=1').fetchone()
    _need(math.isfinite(now) and now>=0 and (r is None or now+1>=r[0]),'Mobile clock moved backwards')
    if r:now=max(now,r[0]+max(0,mono-r[1]))
    conn.execute('INSERT OR REPLACE INTO mobile_clock VALUES (1,?,?)',(now,mono))
    return now


def _policy_digest(access,cfg):
    return _hash(access.identity+'\0'+cfg['workspace_identity']+'\0'+cfg['owner_id'])


@contextmanager
def _transaction(access,*,owner_session=None,csrf=None,owner_required=False,initialize=False):
    """Auth-first order; hold the existing owner-policy lock until workspace commit.

    Never accept a Principal or actor supplied by a client. Derive policy from the
    Access store and pin the same workspace path/inode as the private owner API.
    """
    _need(isinstance(access,auth.Access),'Trusted private owner policy required')
    with access._auth() as policy:
        cfg=access._config(policy)
        owner_digest=None
        if owner_required:
            owner_digest,session=access._session(policy,owner_session)
            try:valid=hmac.compare_digest(auth._digest('csrf',csrf),session['csrf_digest'])
            except auth.AccessError:valid=False
            _need(valid,'Owner CSRF verification required')
        conn,path,st=auth._private_db(cfg['workspace_path'],'rw')
        with closing(conn):
            _need(auth._identity(st)==cfg['workspace_identity'] and str(path)==cfg['workspace_path'],
                  'Workspace replaced; provision new owner policy')
            auth._workspace(conn)
            with conn:
                conn.execute('BEGIN IMMEDIATE')
                if initialize:_migrate(conn)
                now=_clock(conn,access)
                if owner_required:
                    _need(session['issued_at']<=now<session['expires_at'],'Owner session expired')
                yield policy,conn,cfg,_policy_digest(access,cfg),owner_digest,now


def _scope(policy,conn,pid):
    row=policy.execute('SELECT scope_token FROM project_grants WHERE project_id=?',(_id(pid),)).fetchone()
    actual=auth._project_scope(conn,pid)
    _need(row is not None and actual is not None and hmac.compare_digest(row[0],actual),'Project unavailable to owner policy')
    return actual,_hash(actual)


def _event(conn,kind,pid,now,device=None,job=None):
    conn.execute('INSERT INTO mobile_events(kind,project_id,device_id,job_id,recorded_at) VALUES (?,?,?,?,?)',
                 (kind,pid,device,job,now))


def _record(conn,policy,cfg,pd,pid,did,now):
    token,sh=_scope(policy,conn,pid)
    r=conn.execute('SELECT * FROM mobile_devices WHERE id=? AND project_id=? AND scope_digest=? AND policy_digest=? AND owner_id=?',
                   (_device(did),pid,sh,pd,cfg['owner_id'])).fetchone()
    _need(r is not None and r['revoked_at'] is None and r['issued_at']<=now<r['expires_at'],'Mobile device expired, revoked or unavailable')
    return r,token,sh


def _session(conn,policy,cfg,pd,pid,did,session_token,now):
    r,token,sh=_record(conn,policy,cfg,pd,pid,did,now)
    s=conn.execute('SELECT * FROM mobile_sessions WHERE digest=? AND device_id=?',
                   (_secret('session',session_token),did)).fetchone()
    _need(s is not None and s['generation']==r['generation'] and s['issued_at']<=now<s['expires_at'],
          'Mobile session expired, revoked or unavailable')
    return r,s,token,sh


def create_pairing(access,owner_session,csrf,project_id,*,pair_ttl=120,device_ttl=86400,allow_pair=False):
    """Owner receives one-use private QR payload only; no URL/browser cookie."""
    _need(allow_pair is True,'Explicit owner pairing approval required')
    _ttl(pair_ttl,300);_ttl(device_ttl,30*86400)
    with _transaction(access,owner_session=owner_session,csrf=csrf,owner_required=True,initialize=True) as (p,c,cfg,pd,owner_digest,now):
        _,sh=_scope(p,c,project_id)
        count=c.execute('''SELECT count(*) FROM mobile_devices WHERE policy_digest=? AND owner_id=? AND project_id=?
                          AND revoked_at IS NULL AND expires_at>?''',(pd,cfg['owner_id'],project_id,now)).fetchone()[0]
        _need(count<10,'Mobile device limit reached')
        # A new QR invalidates an earlier unredeemed QR for the exact registration.
        c.execute('''UPDATE mobile_pair_codes SET revoked_at=? WHERE policy_digest=? AND owner_id=? AND project_id=?
                     AND used_at IS NULL AND revoked_at IS NULL''',(now,pd,cfg['owner_id'],project_id))
        code=_token()
        c.execute('INSERT INTO mobile_pair_codes VALUES (?,?,?,?,?,?,?,?,?,NULL,NULL)',
                  (_secret('pairing',code),pd,cfg['owner_id'],project_id,sh,owner_digest,now,now+pair_ttl,device_ttl))
        _event(c,'pairing_issued',project_id,now)
        return dict(project_id=project_id,expires_at=now+pair_ttl,
                    qr_payload=dict(schema=1,kind='agenthq.mobile.pairing',code=code))


def redeem_pairing(access,qr_payload):
    _need(type(qr_payload) is dict and set(qr_payload)=={'schema','kind','code'} and type(qr_payload['schema']) is int
          and qr_payload['schema']==1 and qr_payload['kind']=='agenthq.mobile.pairing','Invalid pairing payload')
    digest=_secret('pairing',qr_payload['code'])
    with _transaction(access) as (p,c,cfg,pd,_,now):
        r=c.execute('SELECT * FROM mobile_pair_codes WHERE code_digest=? AND policy_digest=? AND owner_id=?',
                    (digest,pd,cfg['owner_id'])).fetchone()
        _need(r is not None and r['used_at'] is None and r['revoked_at'] is None and r['issued_at']<=now<r['expires_at'],
              'Pairing code expired, revoked or already used')
        owner=p.execute('SELECT issued_at,expires_at FROM owner_sessions WHERE digest=?',(r['owner_session_digest'],)).fetchone()
        _need(owner is not None and owner['issued_at']<=now<owner['expires_at'],'Pairing owner session expired or revoked')
        pid=r['project_id'];_,sh=_scope(p,c,pid)
        _need(sh==r['scope_digest'],'Project registration changed')
        count=c.execute('''SELECT count(*) FROM mobile_devices WHERE policy_digest=? AND owner_id=? AND project_id=?
                          AND revoked_at IS NULL AND expires_at>?''',(pd,cfg['owner_id'],pid,now)).fetchone()[0]
        _need(count<10,'Mobile device limit reached')
        did=secrets.token_hex(16);credential=_token()
        c.execute('UPDATE mobile_pair_codes SET used_at=? WHERE code_digest=?',(now,digest))
        c.execute('INSERT INTO mobile_devices VALUES (?,?,?,?,?,?,0,?,?,NULL)',
                  (did,pd,cfg['owner_id'],pid,sh,_secret('device',credential),now,now+r['device_ttl']))
        _event(c,'device_paired',pid,now,did)
        return dict(device_id=did,project_id=pid,device_credential=credential,expires_at=now+r['device_ttl'])


def login_device(access,project_id,device_id,device_credential,*,session_ttl=900):
    """Rotate the independent device credential; previous credentials/sessions cannot replay."""
    _ttl(session_ttl,3600);digest=_secret('device',device_credential)
    with _transaction(access) as (p,c,cfg,pd,_,now):
        r,_,_=_record(c,p,cfg,pd,project_id,device_id,now)
        _need(hmac.compare_digest(r['credential_digest'],digest),'Invalid device credential')
        new_credential,new_session=_token(),_token();generation=r['generation']+1
        expiry=min(now+session_ttl,r['expires_at'])
        c.execute('DELETE FROM mobile_sessions WHERE device_id=?',(device_id,))
        c.execute("UPDATE mobile_action_grants SET state='revoked' WHERE device_id=? AND state='issued'",(device_id,))
        c.execute('UPDATE mobile_devices SET credential_digest=?,generation=? WHERE id=?',(_secret('device',new_credential),generation,device_id))
        c.execute('INSERT INTO mobile_sessions VALUES (?,?,?,?,?)',(_secret('session',new_session),device_id,generation,now,expiry))
        _event(c,'device_session_rotated',project_id,now,device_id)
        return dict(device_id=device_id,project_id=project_id,device_credential=new_credential,
                    mobile_session=new_session,session_generation=generation,session_expires_at=expiry)


def read_status(access,project_id,device_id,mobile_session,*,limit=100):
    """Mobile client can read only status/count metadata for its one granted registration."""
    _ttl(limit,500)
    with _transaction(access) as (p,c,cfg,pd,_,now):
        _,_,token,_=_session(c,p,cfg,pd,project_id,device_id,mobile_session,now)
        meta=auth._metadata(c,project_id)
        fields=('id','mission_id','task_id','attempt_id','reviewed_digest','generation','state','cancel_requested_at')
        meta['jobs']=[{key:j[key] for key in fields} for j in durable_jobs.list_jobs(c,project_id,token,limit=limit)]
        return meta


def _revoke(c,pid,did,now):
    c.execute('UPDATE mobile_devices SET revoked_at=?,generation=generation+1 WHERE id=?',(now,did))
    c.execute('DELETE FROM mobile_sessions WHERE device_id=?',(did,))
    if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mobile_task_grants'").fetchone():
        c.execute("UPDATE mobile_task_grants SET state='revoked' WHERE device=? AND state='issued'",(did,))
    c.execute("UPDATE mobile_action_grants SET state='revoked' WHERE device_id=? AND state='issued'",(did,))
    _event(c,'device_revoked',pid,now,did)


def revoke_device(access,owner_session,csrf,project_id,device_id,*,allow_revoke=False):
    _need(allow_revoke is True,'Explicit owner revocation required')
    with _transaction(access,owner_session=owner_session,csrf=csrf,owner_required=True) as (p,c,cfg,pd,_,now):
        _,sh=_scope(p,c,project_id)
        r=c.execute('SELECT * FROM mobile_devices WHERE id=? AND project_id=? AND scope_digest=? AND policy_digest=? AND owner_id=?',
                    (_device(device_id),project_id,sh,pd,cfg['owner_id'])).fetchone()
        _need(r is not None,'Device unavailable to owner')
        if r['revoked_at'] is None:_revoke(c,project_id,device_id,now)
        return dict(device_id=device_id,project_id=project_id,revoked=True)


def revoke_all(access,owner_session,csrf,project_id,*,allow_revoke=False):
    _need(allow_revoke is True,'Explicit owner revocation required')
    with _transaction(access,owner_session=owner_session,csrf=csrf,owner_required=True) as (p,c,cfg,pd,_,now):
        _,sh=_scope(p,c,project_id)
        c.execute('''UPDATE mobile_pair_codes SET revoked_at=? WHERE policy_digest=? AND owner_id=? AND project_id=?
                     AND scope_digest=? AND used_at IS NULL AND revoked_at IS NULL''',(now,pd,cfg['owner_id'],project_id,sh))
        rows=c.execute('''SELECT id FROM mobile_devices WHERE policy_digest=? AND owner_id=? AND project_id=?
                           AND scope_digest=? AND revoked_at IS NULL''',(pd,cfg['owner_id'],project_id,sh)).fetchall()
        for r in rows:_revoke(c,project_id,r[0],now)
        return len(rows)


def _validate_body(body):
    keys={'schema','kind','action','device_id','device_generation','project_id','scope_digest','policy_digest',
          'job_id','reviewed_digest','job_generation','job_state','attempt_id','nonce','issued_at','expires_at'}
    _need(type(body) is dict and set(body)==keys and type(body['schema']) is int and body['schema']==1
          and body['kind']=='agenthq.mobile.action' and body['action']=='cancel' and type(body['job_state']) is str and body['job_state'] in _CANCEL_STATES,
          'Invalid or unsupported mobile action')
    _device(body['device_id']);_gen(body['device_generation']);_id(body['project_id']);_id(body['job_id']);_gen(body['job_generation'])
    if body['attempt_id'] is not None:_id(body['attempt_id'])
    for key in ('scope_digest','policy_digest','reviewed_digest'):_sha(body[key])
    _secret('action',body['nonce'])
    _need(type(body['issued_at']) is int and type(body['expires_at']) is int and 0<=body['issued_at']<body['expires_at']
          and body['expires_at']-body['issued_at']<=120,'Invalid action expiry')
    return body


def _job(c,pid,token,jid,digest,generation,state,attempt_id=None,*,check_attempt=False):
    j=durable_jobs.get_job(c,pid,token,_id(jid))
    _need(j['reviewed_digest']==_sha(digest) and j['generation']==_gen(generation) and j['state']==state
          and type(state) is str and state in _CANCEL_STATES and j['cancel_requested_at'] is None and
          (not check_attempt or j['attempt_id']==attempt_id),'Reviewed job state changed; request fresh owner approval')
    return j


_ANY_ATTEMPT = object()


def grant_cancel(access,owner_session,csrf,project_id,device_id,job_id,reviewed_digest,expected_generation,
                 expected_state,signing_key,*,ttl=60,allow_grant=False,expected_attempt=_ANY_ATTEMPT):
    """Explicit authenticated owner grant for exactly one currently running/queued cancel intent."""
    _need(allow_grant is True,'Explicit owner action grant required');_ttl(ttl,120);fingerprint=_signer(signing_key)
    with _transaction(access,owner_session=owner_session,csrf=csrf,owner_required=True) as (p,c,cfg,pd,owner_digest,now):
        r,token,sh=_record(c,p,cfg,pd,project_id,device_id,now)
        s=c.execute('SELECT expires_at FROM mobile_sessions WHERE device_id=? AND generation=? AND issued_at<=? AND expires_at>?',
                    (device_id,r['generation'],now,now)).fetchone()
        _need(s is not None,'Device requires an active mobile session')
        owner=p.execute('SELECT expires_at FROM owner_sessions WHERE digest=?',(owner_digest,)).fetchone()
        j=_job(c,project_id,token,job_id,reviewed_digest,expected_generation,expected_state)
        _need(expected_attempt is _ANY_ATTEMPT or expected_attempt==j['attempt_id'],'Reviewed attempt changed')
        issued=int(now);expiry=int(min(now+ttl,r['expires_at'],s[0],owner[0]))
        _need(expiry>issued,'Grant would already be expired')
        body=_validate_body(dict(schema=1,kind='agenthq.mobile.action',action='cancel',device_id=device_id,
             device_generation=r['generation'],project_id=project_id,scope_digest=sh,policy_digest=pd,job_id=job_id,
             reviewed_digest=reviewed_digest,job_generation=expected_generation,job_state=expected_state,
             attempt_id=j['attempt_id'],nonce=_token(),issued_at=issued,expires_at=expiry))
        # Supersede any unconsumed grant for the same device/job; no automatic action.
        c.execute("UPDATE mobile_action_grants SET state='revoked' WHERE device_id=? AND job_id=? AND state='issued'",(device_id,job_id))
        c.execute('INSERT INTO mobile_action_grants VALUES (?,?,?,?,?,\'issued\',?,?,?,?,NULL)',
                  (_secret('action',body['nonce']),device_id,owner_digest,_hash(_canonical(body)),fingerprint,
                   issued,expiry,project_id,job_id))
        _event(c,'cancel_granted',project_id,now,device_id,job_id)
        return dict(body=body,signature=_signature(body,signing_key))


def _consume_cancel_in_transaction(c,body,token):
    """One fixed typed callback; never a client-supplied callback or arbitrary command."""
    fn=getattr(durable_jobs,'request_cancel_in_transaction',None)
    _need(callable(fn),'Atomic native cancellation adapter unavailable')
    return fn(c,body['job_id'],body['project_id'],token,body['reviewed_digest'],body['job_generation'],allow_cancel=True)


def _receipt(body,result):
    fields={'action','project_id','job_id','generation','state','cancel_requested_at'}
    _need(type(result) is dict and set(result)==fields and result['action']=='cancel' and
          result['project_id']==body['project_id'] and result['job_id']==body['job_id'] and
          result['generation']==body['job_generation'] and result['state'] in ('cancelled','dispatched') and
          type(result['cancel_requested_at']) in (int,float) and math.isfinite(result['cancel_requested_at']),
          'Stored cancellation receipt mismatch')
    return {k:result[k] for k in fields}


def consume_cancel(access,project_id,device_id,mobile_session,envelope,signing_key):
    """Verify/consume one exact owner grant and native cancellation in same transaction."""
    _need(type(envelope) is dict and set(envelope)=={'body','signature'},'Invalid signed mobile envelope')
    body=_validate_body(envelope['body']);sig=_sha(envelope['signature']);fingerprint=_signer(signing_key)
    _need(hmac.compare_digest(_signature(body,signing_key),sig),'Invalid mobile action signature')
    with _transaction(access) as (p,c,cfg,pd,_,now):
        r,_,token,sh=_session(c,p,cfg,pd,project_id,device_id,mobile_session,now)
        _need(body['project_id']==project_id and body['device_id']==device_id and body['device_generation']==r['generation']
              and body['scope_digest']==sh and body['policy_digest']==pd and body['issued_at']<=now<body['expires_at'],
              'Expired or mismatched mobile grant')
        grant=c.execute('SELECT * FROM mobile_action_grants WHERE nonce_digest=?',(_secret('action',body['nonce']),)).fetchone()
        _need(grant is not None and grant['device_id']==device_id and grant['project_id']==project_id and grant['job_id']==body['job_id']
              and grant['body_digest']==_hash(_canonical(body)) and grant['signer_digest']==fingerprint
              and grant['issued_at']<=now<grant['expires_at'] and grant['state']!='revoked','Action was not owner-granted or is revoked')
        owner=p.execute('SELECT issued_at,expires_at FROM owner_sessions WHERE digest=?',(grant['owner_session_digest'],)).fetchone()
        _need(owner is not None and owner['issued_at']<=now<owner['expires_at'],'Owner grant session revoked or expired')
        if grant['state']=='consumed':
            # Idempotent offline replay returns prior safe receipt, not a second action.
            return dict(_receipt(body,json.loads(grant['receipt_json'])),replayed=True)
        _job(c,project_id,token,body['job_id'],body['reviewed_digest'],body['job_generation'],body['job_state'],
             body['attempt_id'],check_attempt=True)
        result=_consume_cancel_in_transaction(c,body,token)
        _need(result['id']==body['job_id'] and result['project_id']==project_id and result['state'] in ('cancelled','dispatched')
              and result['cancel_requested_at'] is not None,'Native cancellation receipt mismatch')
        receipt=dict(action='cancel',project_id=project_id,job_id=result['id'],generation=result['generation'],
                     state=result['state'],cancel_requested_at=result['cancel_requested_at'])
        receipt=_receipt(body,receipt)
        c.execute("UPDATE mobile_action_grants SET state='consumed',receipt_json=? WHERE nonce_digest=?",(_canonical(receipt),grant['nonce_digest']))
        _event(c,'cancel_consumed',project_id,now,device_id,result['id'])
        return dict(receipt,replayed=False)


def quarantine_after_restore_in_transaction(conn):
    """Fresh private restore never revives mobile enrollment, sessions or actions."""
    _need(conn.in_transaction,'Caller-owned restore transaction required')
    if not _ready(conn):
        _need(not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mobile_devices'").fetchone(),
              'Mobile migration marker missing')
        return 0
    r=conn.execute('SELECT high_water FROM mobile_clock WHERE id=1').fetchone()
    now=max(time.time(),r[0] if r else 0)
    conn.execute('INSERT OR REPLACE INTO mobile_clock VALUES (1,?,?)',(now,time.monotonic()))
    rows=conn.execute('SELECT id,project_id FROM mobile_devices WHERE revoked_at IS NULL').fetchall()
    for r in rows:_revoke(conn,r['project_id'],r['id'],now)
    conn.execute('UPDATE mobile_pair_codes SET revoked_at=? WHERE used_at IS NULL AND revoked_at IS NULL',(now,))
    conn.execute("UPDATE mobile_action_grants SET state='revoked' WHERE state='issued'")
    conn.execute('DELETE FROM mobile_sessions')
    return len(rows)
