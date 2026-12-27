"""Opt-in durable notification outbox. Only a fixed synthetic loopback receiver.

No background sender, external webhooks, Telegram, user contact or remote URL.
Delivery receipts do not assert exactly-once external effects. A committed send
fence without an acknowledgement remains uncertain until explicit reconciliation.
"""
import hashlib
import hmac
import json
import math
import re
import secrets
import socket
import time

from agenthq import mission, project_picker

MARKER = 'notification-outbox/1'
PATH = '/agenthq-test-webhook'
_ENDPOINT = re.compile(r'http://127\.0\.0\.1:([1-9][0-9]{3,4})/agenthq-test-webhook\Z')
_SHA = re.compile(r'[a-f0-9]{64}\Z')
_EVENT_TYPES = frozenset(('job_uncertain','job_finished','job_cancelled','job_reconciled','proof_passed','proof_failed'))
_JOB_TYPES = {'dispatch_uncertain':'job_uncertain','attempt_finished':'job_finished',
              'cancelled_before_effect':'job_cancelled','operator_reconciled_terminal':'job_reconciled',
              'operator_closed_unbound_effect':'job_reconciled'}
_JOB_STATES = frozenset(('queued','leased','dispatched','uncertain','completed','failed','blocked','interrupted','cancelled'))
_DDL = (
    """CREATE TABLE notification_subscriptions(id INTEGER PRIMARY KEY AUTOINCREMENT,project_id INTEGER NOT NULL,
        scope_digest TEXT NOT NULL,endpoint TEXT NOT NULL,spec_json TEXT NOT NULL,digest TEXT NOT NULL,
        enabled INTEGER NOT NULL DEFAULT 0,generation INTEGER NOT NULL DEFAULT 0,
        job_cursor INTEGER NOT NULL DEFAULT 0,proof_cursor INTEGER NOT NULL DEFAULT 0,
        created_at REAL NOT NULL,updated_at REAL NOT NULL,UNIQUE(project_id,scope_digest,endpoint))""",
    """CREATE TABLE notification_deliveries(id INTEGER PRIMARY KEY AUTOINCREMENT,subscription_id INTEGER NOT NULL
        REFERENCES notification_subscriptions(id),subscription_generation INTEGER NOT NULL,
        source TEXT NOT NULL,source_event_id INTEGER NOT NULL,event_type TEXT NOT NULL,
        payload_json TEXT NOT NULL,delivery_key TEXT NOT NULL UNIQUE,
        state TEXT NOT NULL CHECK(state IN ('queued','leased','sending','uncertain','delivered','exhausted','cancelled','operator_confirmed','abandoned')),
        tries INTEGER NOT NULL DEFAULT 0,generation INTEGER NOT NULL DEFAULT 0,
        lease_digest TEXT,lease_expires_at REAL,next_at REAL NOT NULL,created_at REAL NOT NULL,updated_at REAL NOT NULL,
        http_status INTEGER,UNIQUE(subscription_id,source,source_event_id))""",
    "CREATE INDEX notification_due ON notification_deliveries(subscription_id,state,next_at,id)",
    """CREATE TABLE notification_events(id INTEGER PRIMARY KEY AUTOINCREMENT,delivery_id INTEGER NOT NULL
        REFERENCES notification_deliveries(id),kind TEXT NOT NULL,state TEXT NOT NULL,generation INTEGER NOT NULL,
        tries INTEGER NOT NULL,recorded_at REAL NOT NULL,evidence_digest TEXT)""",
    "CREATE TABLE notification_clock(id INTEGER PRIMARY KEY CHECK(id=1),high_water REAL NOT NULL,monotonic REAL NOT NULL)",
)


def _need(ok, msg):
    if not ok: raise ValueError(msg)


def _int(x, lo=1, hi=2**63-1):
    _need(type(x) is int and lo <= x <= hi, 'Invalid numeric notification identity or limit')
    return x


def _digest(x):
    _need(isinstance(x,str) and _SHA.fullmatch(x), 'Expected SHA-256 digest')
    return x


def _json(x):
    return json.dumps(x,sort_keys=True,ensure_ascii=True,separators=(',',':'),allow_nan=False)


def _hash(s):
    return hashlib.sha256(s.encode('utf-8')).hexdigest()


def _endpoint(s):
    m = _ENDPOINT.fullmatch(s) if isinstance(s,str) else None
    _need(m and 1024 <= int(m[1]) <= 65535, 'Only the fixed numeric loopback test receiver is allowed')
    return int(m[1])


def signing_key_digest(key):
    _need(type(key) is bytes and 32 <= len(key) <= 128, 'Expected 32–128 byte local signing key')
    return hashlib.sha256(key).hexdigest()


def _scope(conn,pid,token):
    project_picker.require_scope(conn,_int(pid),token)
    return _hash(token)


def _ready(conn):
    return bool(conn.execute('SELECT 1 FROM meta WHERE key=?',(MARKER,)).fetchone())


def _table(conn,name):
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(name,)).fetchone())


def migrate(conn):
    if _ready(conn): return
    with mission._write(conn):
        if not _ready(conn):
            for sql in _DDL: conn.execute(sql)
            conn.execute('INSERT INTO meta(key,value) VALUES (?,?)',(MARKER,'1'))


def _clock(conn):
    _need(conn.in_transaction and _ready(conn),'Caller-owned write transaction and initialized outbox required')
    now,mono=time.time(),time.monotonic()
    r=conn.execute('SELECT high_water,monotonic FROM notification_clock WHERE id=1').fetchone()
    _need(math.isfinite(now) and now>=0 and (r is None or now+1>=r[0]),'Notification clock moved backwards')
    if r: now=max(now,r[0]+max(0,mono-r[1]))
    conn.execute('INSERT OR REPLACE INTO notification_clock VALUES (1,?,?)',(now,mono))
    return now


def _validate(spec):
    _need(type(spec) is dict and set(spec)=={'schema','project_id','scope_digest','endpoint','event_types',
           'signing_key_digest','receiver_idempotent','max_attempts','retry_base_seconds'} and
          type(spec['schema']) is int and spec['schema']==1,'Invalid reviewed subscription spec')
    _int(spec['project_id']);_digest(spec['scope_digest']);_endpoint(spec['endpoint']);_digest(spec['signing_key_digest'])
    kinds=spec['event_types']
    _need(type(kinds) is list and 1<=len(kinds)<=len(_EVENT_TYPES) and
          all(type(k) is str and k in _EVENT_TYPES for k in kinds) and kinds==sorted(set(kinds)),
          'Select exact supported event types in canonical order')
    _need(type(spec['receiver_idempotent']) is bool,'Explicit receiver idempotency policy required')
    _int(spec['max_attempts'],1,5);_int(spec['retry_base_seconds'],1,3600)
    return spec


def spec_digest(spec): return _hash(_json(_validate(spec)))


def build_spec(conn,project_id,scope_token,endpoint,event_types,signing_key_fingerprint,*,receiver_idempotent=False,
               max_attempts=3,retry_base_seconds=2):
    _need(type(event_types) in (tuple,list) and all(type(k) is str for k in event_types),'Select event types')
    return _validate(dict(schema=1,project_id=project_id,scope_digest=_scope(conn,project_id,scope_token),endpoint=endpoint,
        event_types=sorted(event_types),signing_key_digest=signing_key_fingerprint,receiver_idempotent=receiver_idempotent,
        max_attempts=max_attempts,retry_base_seconds=retry_base_seconds))


def _sub(conn,pid,sh,sid,digest=None,generation=None):
    r=conn.execute('SELECT * FROM notification_subscriptions WHERE id=? AND project_id=? AND scope_digest=?',
                   (_int(sid),pid,sh)).fetchone() if _ready(conn) else None
    _need(r is not None,'Unknown subscription in selected project')
    if digest is not None:_need(hmac.compare_digest(r['digest'],_digest(digest)),'Subscription review changed')
    if generation is not None:_need(r['generation']==_int(generation,0),'Subscription generation changed')
    spec=_validate(json.loads(r['spec_json']))
    _need(spec_digest(spec)==r['digest'] and spec['project_id']==pid and spec['scope_digest']==sh
          and spec['endpoint']==r['endpoint'],'Stored subscription manifest changed')
    return r,spec


def _public_sub(r,spec):
    return dict(id=r['id'],project_id=r['project_id'],endpoint=r['endpoint'],reviewed_digest=r['digest'],
        enabled=bool(r['enabled']),generation=r['generation'],event_types=spec['event_types'],
        receiver_idempotent=spec['receiver_idempotent'],max_attempts=spec['max_attempts'],
        retry_base_seconds=spec['retry_base_seconds'])


def register(conn,spec,reviewed_digest,*,scope_token,allow_register=False):
    _need(allow_register is True,'Explicit reviewed subscription registration required')
    d=spec_digest(spec)
    _need(hmac.compare_digest(d,_digest(reviewed_digest)),'Subscription differs from reviewed digest')
    migrate(conn)
    with mission._write(conn):
        pid=spec['project_id'];sh=_scope(conn,pid,scope_token);now=_clock(conn)
        _need(sh==spec['scope_digest'],'Project registration changed')
        row=conn.execute('SELECT * FROM notification_subscriptions WHERE project_id=? AND scope_digest=? AND endpoint=?',
                         (pid,sh,spec['endpoint'])).fetchone()
        if row:
            _need(row['digest']==d,'Destination already registered with different review')
            return _public_sub(row,spec)
        count=conn.execute('SELECT count(*) FROM notification_subscriptions WHERE project_id=? AND scope_digest=?',(pid,sh)).fetchone()[0]
        _need(count<20,'Local subscription limit reached')
        sid=conn.execute('''INSERT INTO notification_subscriptions(project_id,scope_digest,endpoint,spec_json,digest,created_at,updated_at)
                    VALUES(?,?,?,?,?,?,?)''',(pid,sh,spec['endpoint'],_json(spec),d,now,now)).lastrowid
        return _public_sub(*_sub(conn,pid,sh,sid))


def _event(conn,did,kind,now,evidence=None):
    conn.execute('''INSERT INTO notification_events(delivery_id,kind,state,generation,tries,recorded_at,evidence_digest)
                    SELECT id,?,state,generation,tries,?,? FROM notification_deliveries WHERE id=?''',(kind,now,evidence,did))


def _revoke(conn,sid,now,kind):
    rows=conn.execute("SELECT id,state FROM notification_deliveries WHERE subscription_id=? AND state IN ('queued','leased','sending','uncertain')",(sid,)).fetchall()
    for r in rows:
        state='uncertain' if r['state'] in ('sending','uncertain') else 'cancelled'
        conn.execute('''UPDATE notification_deliveries SET state=?,generation=generation+1,lease_digest=NULL,
                        lease_expires_at=NULL,updated_at=? WHERE id=?''',(state,now,r['id']))
        _event(conn,r['id'],kind,now)


def _max_source(conn,source):
    if source=='job': return conn.execute('SELECT coalesce(max(id),0) FROM durable_job_events').fetchone()[0] if _table(conn,'durable_job_events') else 0
    return conn.execute('SELECT coalesce(max(id),0) FROM mission_events').fetchone()[0]


def set_enabled(conn,project_id,scope_token,subscription_id,reviewed_digest,expected_generation,enabled,*,allow_change=False):
    _need(allow_change is True and type(enabled) is bool,'Explicit scoped enable or disable required')
    with mission._write(conn):
        sh=_scope(conn,project_id,scope_token);now=_clock(conn)
        r,s=_sub(conn,project_id,sh,subscription_id,_digest(reviewed_digest),_int(expected_generation,0))
        if bool(r['enabled'])==enabled:return _public_sub(r,s)
        if not enabled:_revoke(conn,subscription_id,now,'subscription_revoked')
        conn.execute('''UPDATE notification_subscriptions SET enabled=?,generation=generation+1,updated_at=?,
                        job_cursor=?,proof_cursor=? WHERE id=?''', (int(enabled),now,_max_source(conn,'job'),
                        _max_source(conn,'proof'),subscription_id))
        return _public_sub(*_sub(conn,project_id,sh,subscription_id))


def _source_rows(conn,pid,sh,source,*,after=0,one=None,limit=100):
    _need(source in ('job','proof'),'Unknown notification event source')
    if not _table(conn,'durable_job_events'):return []
    if source=='job':
        sql='''SELECT e.id,e.kind,e.state,e.attempt_id,e.recorded_at,j.id AS job_id,j.project_id,j.mission_id,j.task_id
             FROM durable_job_events e JOIN durable_jobs j ON j.id=e.job_id WHERE j.project_id=? AND j.scope_digest=?'''
    else:
        # Only exact proof events associated with a scoped durable attempt; legacy
        # missions alone do not retain the registration nonce. Read no raw metadata.
        sql='''SELECT e.id,e.kind,e.attempt_id,e.created_at AS recorded_at,j.id AS job_id,j.project_id,j.mission_id,j.task_id,
             CASE p.passed WHEN 1 THEN 'verified' ELSE 'failed' END AS state FROM mission_events e
             JOIN durable_jobs j ON j.attempt_id=e.attempt_id AND j.mission_id=e.mission_id AND j.task_id=e.task_id
             JOIN mission_evidence p ON p.attempt_id=e.attempt_id
             WHERE j.project_id=? AND j.scope_digest=? AND e.kind='verification_recorded' '''
    params=[pid,sh]
    if one is None:sql+=' AND e.id>?';params.append(after)
    else:sql+=' AND e.id=?';params.append(_int(one))
    return conn.execute(sql+' ORDER BY e.id LIMIT ?',params+[limit]).fetchall()


def _payload(source,r):
    if source=='job':
        kind=_JOB_TYPES.get(r['kind'])
        if not kind or r['state'] not in _JOB_STATES:return None
    else:kind='proof_passed' if r['state']=='verified' else 'proof_failed'
    return dict(schema=1,event_type=kind,source=source,source_event_id=r['id'],project_id=r['project_id'],
                mission_id=r['mission_id'],task_id=r['task_id'],job_id=r['job_id'],attempt_id=r['attempt_id'],
                event_state=r['state'],recorded_at=r['recorded_at'])


def _insert(conn,sub,spec,source,row,now):
    body=_payload(source,row)
    if not body or body['event_type'] not in spec['event_types']:return 0
    if conn.execute('SELECT 1 FROM notification_deliveries WHERE subscription_id=? AND source=? AND source_event_id=?',
                    (sub['id'],source,row['id'])).fetchone():return 0
    # Stable random idempotency key is created once and reused only for this event.
    did=conn.execute('''INSERT INTO notification_deliveries(subscription_id,subscription_generation,source,source_event_id,
                event_type,payload_json,delivery_key,state,next_at,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,'queued',?,?,?)''',(sub['id'],sub['generation'],source,row['id'],body['event_type'],
                _json(body),secrets.token_hex(32),now,now,now)).lastrowid
    _event(conn,did,'enqueued',now)
    return 1


def enqueue_in_transaction(conn,project_id,scope_token,source,event_id):
    """Source event and enqueue can commit atomically; no network.

    Call after migrate() and source insertion in the same trusted write transaction.
    A later replay is harmless; unknown or foreign source is denied.
    """
    _need(conn.in_transaction,'Caller-owned write transaction required')
    sh=_scope(conn,project_id,scope_token);now=_clock(conn)
    rows=_source_rows(conn,project_id,sh,source,one=event_id,limit=1)
    _need(rows,'Unknown or foreign source event')
    count=0
    for sub in conn.execute('SELECT * FROM notification_subscriptions WHERE project_id=? AND scope_digest=? AND enabled=1',
                            (project_id,sh)).fetchall():
        r,s=_sub(conn,project_id,sh,sub['id'])
        if event_id>r['job_cursor' if source=='job' else 'proof_cursor']:
            count+=_insert(conn,r,s,source,rows[0],now)
    return count


def sync(conn,project_id,scope_token,*,limit=100):
    """Bounded catch-up from real event journals after restart, never retroactive before enable."""
    _int(limit,1,1000);migrate(conn)
    with mission._write(conn):
        sh=_scope(conn,project_id,scope_token);now=_clock(conn);count=0
        for sub in conn.execute('SELECT id FROM notification_subscriptions WHERE project_id=? AND scope_digest=? AND enabled=1',
                                (project_id,sh)).fetchall():
            r,s=_sub(conn,project_id,sh,sub['id'])
            for source,field in (('job','job_cursor'),('proof','proof_cursor')):
                rows=_source_rows(conn,project_id,sh,source,after=r[field],limit=limit)
                for event in rows:count+=_insert(conn,r,s,source,event,now)
                if rows:
                    conn.execute('UPDATE notification_subscriptions SET '+field+'=? WHERE id=?',(rows[-1]['id'],r['id']))
        return count


def _public(r):
    return {k:r[k] for k in ('id','subscription_id','subscription_generation','source','source_event_id','event_type',
          'state','tries','generation','lease_expires_at','next_at','created_at','updated_at','http_status')}


def _delivery(conn,sid,did):
    r=conn.execute('SELECT * FROM notification_deliveries WHERE id=? AND subscription_id=?',(_int(did),sid)).fetchone()
    _need(r is not None,'Unknown delivery in selected subscription')
    return r


def subscriptions(conn,pid,scope_token):
    sh=_scope(conn,pid,scope_token)
    if not _ready(conn):return []
    return [_public_sub(*_sub(conn,pid,sh,r[0])) for r in conn.execute(
        'SELECT id FROM notification_subscriptions WHERE project_id=? AND scope_digest=? ORDER BY id',(pid,sh))]


def deliveries(conn,pid,scope_token,sid,*,limit=100):
    _int(limit,1,500);_sub(conn,pid,_scope(conn,pid,scope_token),sid)
    return [_public(r) for r in conn.execute('SELECT * FROM notification_deliveries WHERE subscription_id=? ORDER BY id LIMIT ?',
                                            (sid,limit))]


def events(conn,pid,scope_token,sid,did,*,limit=100):
    _int(limit,1,500);_sub(conn,pid,_scope(conn,pid,scope_token),sid);_delivery(conn,sid,did)
    return [dict(r) for r in conn.execute('SELECT * FROM notification_events WHERE delivery_id=? ORDER BY id DESC LIMIT ?',
                                         (did,limit))]


def _recover(conn,sid,now):
    rows=conn.execute("SELECT id,state FROM notification_deliveries WHERE subscription_id=? AND state IN ('leased','sending') AND lease_expires_at<=?",(sid,now)).fetchall()
    for r in rows:
        state='queued' if r['state']=='leased' else 'uncertain'
        conn.execute('UPDATE notification_deliveries SET state=?,lease_digest=NULL,lease_expires_at=NULL,updated_at=? WHERE id=?',
                     (state,now,r['id']))
        _event(conn,r['id'],'reservation_expired' if state=='queued' else 'send_uncertain',now)
    return len(rows)


def recover(conn,pid,scope_token,sid):
    with mission._write(conn):
        _sub(conn,pid,_scope(conn,pid,scope_token),sid)
        return _recover(conn,sid,_clock(conn))


def claim(conn,pid,scope_token,sid,reviewed_digest,subscription_generation,*,allow_claim=False,lease_seconds=15):
    _need(allow_claim is True,'Explicit local notification claim required');_int(lease_seconds,2,120)
    with mission._write(conn):
        sh=_scope(conn,pid,scope_token);now=_clock(conn);r,s=_sub(conn,pid,sh,sid,_digest(reviewed_digest),_int(subscription_generation,0))
        _need(bool(r['enabled']),'Subscription disabled')
        _recover(conn,sid,now)
        d=conn.execute('''SELECT * FROM notification_deliveries WHERE subscription_id=? AND subscription_generation=?
                     AND state='queued' AND next_at<=? AND tries<? ORDER BY id LIMIT 1''',(sid,r['generation'],now,s['max_attempts'])).fetchone()
        if not d:return None
        token=secrets.token_urlsafe(32)
        conn.execute("""UPDATE notification_deliveries SET state='leased',generation=generation+1,lease_digest=?,
                     lease_expires_at=?,updated_at=? WHERE id=?""",(_hash(token),now+lease_seconds,now,d['id']))
        _event(conn,d['id'],'claimed',now)
        out=_public(_delivery(conn,sid,d['id']));out['lease_token']=token
        return out


def _leased(conn,pid,scope_token,sid,digest,sg,did,generation,token,now,state):
    sh=_scope(conn,pid,scope_token);r,s=_sub(conn,pid,sh,sid,_digest(digest),_int(sg,0));d=_delivery(conn,sid,did)
    _need(r['enabled'] and d['subscription_generation']==r['generation'] and d['generation']==_int(generation,1)
          and d['state']==state and d['lease_expires_at'] is not None and d['lease_expires_at']>now
          and type(token) is str and 1<=len(token)<=128 and d['lease_digest'] is not None
          and hmac.compare_digest(d['lease_digest'],_hash(token)),'Stale or revoked notification lease')
    return d,s


def _begin(conn,pid,scope_token,sid,digest,sg,did,generation,token,key,timeout):
    with mission._write(conn):
        now=_clock(conn);d,s=_leased(conn,pid,scope_token,sid,digest,sg,did,generation,token,now,'leased')
        _need(hmac.compare_digest(signing_key_digest(key),s['signing_key_digest']),'Signing key does not match reviewed destination')
        _need(d['tries']<s['max_attempts'] and d['lease_expires_at']>now+timeout+.25,'Attempt limit or lease too short')
        # Reconstruct the exact source payload before signing, not arbitrary DB text.
        rows=_source_rows(conn,pid,s['scope_digest'],d['source'],one=d['source_event_id'],limit=1)
        b=_payload(d['source'],rows[0]) if rows else None
        _need(b is not None and _json(b)==d['payload_json'] and b['event_type'] in s['event_types'] and
              _SHA.fullmatch(d['delivery_key']),'Stored notification payload changed')
        conn.execute("UPDATE notification_deliveries SET state='sending',tries=tries+1,updated_at=? WHERE id=?",(now,did))
        _event(conn,did,'send_fenced',now)
        return s['endpoint'],d['delivery_key'],dict(b,delivery_id=d['delivery_key'])


def _send_http(endpoint,delivery_key,payload,key,timeout):
    """Hard numeric loopback; bounded absolute deadline and header cap; no redirects/proxies/DNS.

    Return (result, HTTP code or None). Only connect failure before send is
    known to have no delivered request. Once sendall is attempted, loss is uncertain.
    """
    port=_endpoint(endpoint);body=_json(payload).encode('ascii')
    _need(len(body)<=2048 and _SHA.fullmatch(delivery_key),'Invalid bounded delivery payload')
    sig=hmac.new(key,body,hashlib.sha256).hexdigest();deadline=time.monotonic()+timeout
    header=('POST '+PATH+' HTTP/1.1\r\nHost: 127.0.0.1:'+str(port)+'\r\nConnection: close\r\n'
           'Content-Type: application/json\r\nContent-Length: '+str(len(body))+'\r\nIdempotency-Key: '+delivery_key+
           '\r\nX-AgentHQ-Signature: sha256='+sig+'\r\n\r\n').encode('ascii')
    sent=False
    def remaining():
        left=deadline-time.monotonic()
        if left<=0:raise socket.timeout()
        return left
    try:
        with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as sock:
            sock.settimeout(remaining());sock.connect(('127.0.0.1',port))
            sock.settimeout(remaining());sent=True;sock.sendall(header+body)
            buf=b''
            while b'\r\n\r\n' not in buf:
                if len(buf)>=8192:return 'uncertain',None
                sock.settimeout(remaining());chunk=sock.recv(min(1024,8192-len(buf)))
                if not chunk:return 'uncertain',None
                buf+=chunk
            head=buf.split(b'\r\n\r\n',1)[0].split(b'\r\n')
            match=re.fullmatch(rb'HTTP/1\.[01] ([1-5][0-9][0-9])(?: [^\r\n]*)?',head[0])
            if not match:return 'uncertain',None
            status=int(match[1]);acks=[]
            for line in head[1:]:
                if b':' not in line:return 'uncertain',status
                name,value=line.split(b':',1)
                if name.lower()==b'x-agenthq-delivery-id':acks.append(value.strip())
            if 200<=status<300 and acks==[delivery_key.encode('ascii')]:return 'acknowledged',status
            return 'uncertain',status
    except (OSError,ValueError):
        return ('uncertain' if sent else 'not_connected'),None


def _delay(spec,tries):return min(3600,spec['retry_base_seconds']*2**max(0,tries-1))


def deliver_claim(conn,pid,scope_token,sid,reviewed_digest,subscription_generation,delivery_id,generation,lease_token,
                  signing_key,*,allow_deliver=False,timeout=3):
    """Explicit one-shot synthetic local delivery; never starts background execution."""
    _need(allow_deliver is True,'Explicit local delivery required')
    _need(type(timeout) in (int,float) and math.isfinite(timeout) and .1<=timeout<=5,'Invalid HTTP deadline')
    args=(pid,scope_token,sid,reviewed_digest,subscription_generation,delivery_id,generation,lease_token)
    endpoint,key,body=_begin(conn,*args,signing_key,timeout)
    # Last pre-network scope/lease check; disable can still race an already
    # fenced/in-flight send, which is intentionally marked uncertain, not stopped.
    with mission._write(conn):
        now=_clock(conn);d,_=_leased(conn,*args,now,'sending')
        _need(d['lease_expires_at']>now+timeout+.25,'Lease no longer covers the bounded send; reconcile without replay')
    outcome,status=_send_http(endpoint,key,body,signing_key,timeout)
    with mission._write(conn):
        now=_clock(conn);d,s=_leased(conn,*args,now,'sending')
        if outcome=='acknowledged':state='delivered';next_at=now
        elif outcome=='not_connected':
            state='queued' if d['tries']<s['max_attempts'] else 'exhausted';next_at=now+_delay(s,d['tries'])
        else:state='uncertain';next_at=now
        conn.execute('''UPDATE notification_deliveries SET state=?,http_status=?,lease_digest=NULL,lease_expires_at=NULL,
                        next_at=?,updated_at=? WHERE id=?''',(state,status,next_at,now,delivery_id))
        _event(conn,delivery_id,outcome,now)
        return _public(_delivery(conn,sid,delivery_id))


def reconcile(conn,pid,scope_token,sid,reviewed_digest,subscription_generation,delivery_id,expected_generation,
              decision,evidence_digest,*,allow_reconcile=False):
    _need(allow_reconcile is True,'Explicit notification reconciliation required');_digest(evidence_digest)
    _need(decision in ('operator_confirmed','abandoned','retry_idempotent'),'Unknown reconciliation decision')
    with mission._write(conn):
        sh=_scope(conn,pid,scope_token);now=_clock(conn);sub,s=_sub(conn,pid,sh,sid,_digest(reviewed_digest),_int(subscription_generation,0))
        d=_delivery(conn,sid,delivery_id)
        _need(d['state']=='uncertain' and d['generation']==_int(expected_generation,1),'Exact uncertain delivery required')
        if decision=='retry_idempotent':
            _need(sub['enabled'] and d['subscription_generation']==sub['generation'] and s['receiver_idempotent']
                  and d['tries']<s['max_attempts'],'Uncertain delivery cannot safely retry')
            state='queued';next_at=now+_delay(s,d['tries'])
        else:state=decision;next_at=now
        conn.execute('UPDATE notification_deliveries SET state=?,generation=generation+1,next_at=?,updated_at=? WHERE id=?',
                     (state,next_at,now,delivery_id))
        _event(conn,delivery_id,'operator_'+decision,now,evidence_digest)
        return _public(_delivery(conn,sid,delivery_id))


def quarantine_after_restore_in_transaction(conn):
    """Disable all restored destinations and fence claims in a private restore."""
    _need(conn.in_transaction,'Caller-owned restore transaction required')
    if not _ready(conn):
        _need(not _table(conn,'notification_subscriptions'),'Notification migration marker missing')
        return 0
    row=conn.execute('SELECT high_water FROM notification_clock WHERE id=1').fetchone()
    now=max(time.time(),row[0] if row else 0)
    conn.execute('INSERT OR REPLACE INTO notification_clock VALUES (1,?,?)',(now,time.monotonic()))
    rows=conn.execute('SELECT id FROM notification_subscriptions').fetchall()
    for r in rows:_revoke(conn,r[0],now,'restore_quarantined')
    conn.execute('UPDATE notification_subscriptions SET enabled=0,generation=generation+1,updated_at=?',(now,))
    return len(rows)
