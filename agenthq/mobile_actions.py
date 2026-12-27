"""Local, two-context handoff: an owner issues one exact action to one paired device.
Only a queue transition, recorded human decision, or the existing cancel operation.
No shell, workers, network access, merge, provider tokens or signing key export.
"""
import hashlib
import hmac
import json

from . import durable_jobs, mission, mobile_pairing as m, review_queue

ACTIONS = ('cancel', 'requeue', 'approve')
_DDL = """CREATE TABLE IF NOT EXISTS mobile_task_grants(
 nonce TEXT PRIMARY KEY, device TEXT NOT NULL REFERENCES mobile_devices(id), owner_session TEXT NOT NULL,
 body_hash TEXT NOT NULL, action TEXT NOT NULL CHECK(action IN ('requeue','approve')), task INTEGER NOT NULL,
 state TEXT NOT NULL CHECK(state IN ('issued','consumed','revoked')), receipt TEXT)"""


def choices(access, session, csrf, pid):
    """Bounded metadata only. Do not inspect Git for every candidate."""
    with m._transaction(access,owner_session=session,csrf=csrf,owner_required=True,initialize=True) as (p,c,cfg,pd,_,now):
        token,scope=m._scope(p,c,pid)
        devices=[r[0] for r in c.execute('''SELECT d.id FROM mobile_devices d JOIN mobile_sessions s
          ON s.device_id=d.id AND s.generation=d.generation WHERE d.policy_digest=? AND d.scope_digest=?
          AND d.project_id=? AND d.revoked_at IS NULL AND d.expires_at>? AND s.expires_at>?
          ORDER BY s.issued_at DESC LIMIT 100''',(pd,scope,pid,now,now))]
        items=[dict(action='cancel',subject=j['id']) for j in durable_jobs.list_jobs(c,pid,token,limit=100)
               if j['state'] in m._CANCEL_STATES and j['cancel_requested_at'] is None]
        rows=c.execute("""SELECT t.id,t.status FROM mission_tasks t JOIN missions x ON x.id=t.mission_id
          WHERE x.project_id=? AND t.status IN ('failed','interrupted','blocked','verified') ORDER BY t.id DESC LIMIT 100""",(pid,))
        items.extend(dict(action='approve' if r[1]=='verified' else 'requeue',subject=r[0]) for r in rows)
        return dict(devices=devices,items=items)


def _snapshot(c,pid,token,action,subject,actor):
    m._id(subject);m._need(type(action) is str and action in ACTIONS,'Unsupported mobile action')
    if action=='cancel':
        j=durable_jobs.get_job(c,pid,token,subject)
        m._need(j['state'] in m._CANCEL_STATES and j['cancel_requested_at'] is None,'Job not cancellable')
        return dict(action=action,subject=subject,project=pid,digest=j['reviewed_digest'],
                    generation=j['generation'],state=j['state'],attempt=j['attempt_id'])
    t=mission.get_task(c,subject)
    m._need(t['project_id']==pid,'Task outside project')
    base=dict(action=action,subject=subject,project=pid,attempt=t['current_attempt_id'],state=t['status'])
    if action=='requeue':
        m._need(t['status'] in mission._RETRY and t['attempt_count']<t['max_attempts']
                and not mission._cleanup_uncertain(c,subject) and not mission._durable_owns(c,subject),'Task not retryable')
        # Changes in task definition, limits, dependencies, provider or attempt invalidate review.
        return dict(base,digest=m._hash(m._canonical(t)),attempts=t['attempt_count'],limit=t['max_attempts'])
    m._need(t['status']=='verified' and t['proof_current'],'Green current proof required')
    d=review_queue.inspect(c,pid,token,base['attempt'])
    records={r['role']:r for r in d['decisions']}
    recommendation=records.get('reviewer')
    m._need(d['packet_verdict']=='pass' and 'human' not in records and recommendation
            and recommendation['decision']=='accept' and recommendation['packet']==d['packet_sha256']
            and actor.casefold() not in (d['owner'].strip().casefold(),recommendation['actor'].casefold()),
            'Separate reviewer and current passing packet required')
    return dict(base,head=d['head'],packet=d['packet_sha256'],digest=d['state_digest'])


def inspect(access,session,csrf,pid,device,action,subject):
    with m._transaction(access,owner_session=session,csrf=csrf,owner_required=True) as (p,c,cfg,pd,_,now):
        _,token,_=m._record(c,p,cfg,pd,pid,device,now)
        return _snapshot(c,pid,token,action,subject,cfg['owner_id'])


def _signature(key,body):
    m._signer(key)
    return hmac.new(key,b'AgentHQ-Mobile-Task-v1\0'+m._canonical(body).encode('ascii'),hashlib.sha256).hexdigest()


def grant(access,session,csrf,pid,device,action,subject,reviewed,key,*,confirm=False,ttl=60):
    m._need(confirm is True and type(reviewed) is dict,'Explicit exact review required');m._ttl(ttl,120)
    # Cancel already has its own native atomic adapter and interoperable envelope.
    if action=='cancel':
        snapshot=inspect(access,session,csrf,pid,device,action,subject)
        m._need(m._canonical(reviewed)==m._canonical(snapshot),'Review changed')
        return m.grant_cancel(access,session,csrf,pid,device,subject,snapshot['digest'],snapshot['generation'],
                              snapshot['state'],key,ttl=ttl,allow_grant=True,expected_attempt=snapshot['attempt'])
    with m._transaction(access,owner_session=session,csrf=csrf,owner_required=True) as (p,c,cfg,pd,owner,now):
        r,token,scope=m._record(c,p,cfg,pd,pid,device,now)
        current=_snapshot(c,pid,token,action,subject,cfg['owner_id'])
        m._need(m._canonical(reviewed)==m._canonical(current),'Review changed')
        s=c.execute('SELECT expires_at FROM mobile_sessions WHERE device_id=? AND generation=? AND issued_at<=? AND expires_at>?',
                    (device,r['generation'],now,now)).fetchone()
        m._need(s is not None,'Active device session required')
        life=p.execute('SELECT expires_at FROM owner_sessions WHERE digest=?',(owner,)).fetchone()[0]
        until=int(min(life,s[0],r['expires_at'],now+ttl));m._need(until>now,'Grant expired')
        body=dict(kind='agenthq.mobile.task/1',target=current,device=device,generation=r['generation'],
                  scope=scope,policy=pd,issued=int(now),expires=until,nonce=m._token())
        sig=_signature(key,body)
        c.execute(_DDL)
        c.execute("UPDATE mobile_task_grants SET state='revoked' WHERE device=? AND task=? AND state='issued'",(device,subject))
        c.execute("INSERT INTO mobile_task_grants VALUES(?,?,?,?,?,?,'issued',NULL)",
                  (m._secret('task-action',body['nonce']),device,owner,m._hash(m._canonical(body)),action,subject))
        m._event(c,action+'_granted',pid,now,device)
        return dict(body=body,signature=sig)


def consume(access,pid,device,session,envelope,key,*,confirm=False):
    m._need(confirm is True and type(envelope) is dict and set(envelope)=={'body','signature'}
            and type(envelope['body']) is dict,'Explicit signed action required')
    b=envelope['body']
    if b.get('kind')=='agenthq.mobile.action':
        return m.consume_cancel(access,pid,device,session,envelope,key)
    m._need(set(b)=={'kind','target','device','generation','scope','policy','issued','expires','nonce'}
            and b['kind']=='agenthq.mobile.task/1' and type(b['target']) is dict,'Invalid task action')
    m._need(hmac.compare_digest(_signature(key,b),m._sha(envelope['signature'])),'Invalid grant')
    with m._transaction(access) as (p,c,cfg,pd,_,now):
        r,_,token,scope=m._session(c,p,cfg,pd,pid,device,session,now)
        t=b['target'];action=t.get('action');subject=t.get('subject')
        m._need(action in ('requeue','approve') and t.get('project')==pid and b['device']==device and
                b['generation']==r['generation'] and b['scope']==scope and b['policy']==pd and
                b['issued']<=now<b['expires'],'Expired or mismatched grant')
        nonce=m._secret('task-action',b['nonce'])
        g=c.execute('SELECT * FROM mobile_task_grants WHERE nonce=?',(nonce,)).fetchone()
        m._need(g and g['device']==device and g['action']==action and g['task']==subject
                and g['state']!='revoked' and g['body_hash']==m._hash(m._canonical(b)),'Unissued or revoked grant')
        owner=p.execute('SELECT 1 FROM owner_sessions WHERE digest=? AND issued_at<=? AND expires_at>?',
                        (g['owner_session'],now,now)).fetchone()
        m._need(owner is not None,'Expired owner session')
        if g['state']=='consumed':
            return dict(json.loads(g['receipt']),replayed=True)
        m._need(_snapshot(c,pid,token,action,subject,cfg['owner_id'])==t,'Review changed')
        if action=='requeue':
            mission.requeue_in_transaction(c,subject,t['attempt'])
            state='queued'
        else:
            review_queue.decide_in_transaction(c,pid,token,t['attempt'],'human',cfg['owner_id'],'accept',
                                    'Confirmed on paired device',t['packet'],t['digest'],True)
            state='accepted'
        receipt=dict(action=action,project_id=pid,task_id=subject,attempt_id=t['attempt'],state=state)
        c.execute("UPDATE mobile_task_grants SET state='consumed',receipt=? WHERE nonce=?",(m._canonical(receipt),nonce))
        m._event(c,action+'_consumed',pid,now,device)
        return dict(receipt,replayed=False)
