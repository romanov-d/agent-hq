"""Local dashboard read model for P2 operational records, not an auth boundary.

No initialization, network, provider calls, passwords, raw tokens, arbitrary
commands, or inference that a registered worker is actually executing.
"""
import hashlib
from agenthq import project_picker, durable_jobs


def _exists(conn, name):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(name,)).fetchone() is not None


def _counts(conn, query, args, allowed):
    result={k:0 for k in allowed}
    for key,n in conn.execute(query,args):
        if key in result:result[key]=int(n)
    return result


def inspect(conn, project_id, scope_token):
    own = not conn.in_transaction
    if own:conn.execute('BEGIN')
    try:
        return _inspect(conn,project_id,scope_token)
    finally:
        if own:conn.rollback()


def _inspect(conn, project_id, scope_token):
    project_picker.require_scope(conn,project_id,scope_token)
    scope_hash=hashlib.sha256(scope_token.encode()).hexdigest()
    jobs=durable_jobs.list_jobs(conn,project_id,scope_token,limit=100)
    safe=[{k:j[k] for k in ('id','mission_id','task_id','state','generation','attempt_id','checkpoint_sha','mission_attempt_status')}
          for j in jobs]
    workers=None
    if _exists(conn,'remote_workers'):
        workers=_counts(conn,'SELECT state, COUNT(*) FROM remote_workers WHERE project_id=? AND scope_digest=? GROUP BY state',(project_id,scope_hash),('pending','active','revoked'))
    budget=None
    if _exists(conn,'runtime_budget_reservations'):
        budget=_counts(conn,'SELECT state, COUNT(*) FROM runtime_budget_reservations WHERE project_id=? AND scope_token=? GROUP BY state',(project_id,scope_token),('reserved','started','stopping','settled','cancelled_unstarted','expired_unstarted'))
    secrets=None
    if _exists(conn,'secret_references'):
        secrets=_counts(conn,'SELECT state,COUNT(*) FROM secret_references WHERE project_id=? AND scope_token=? GROUP BY state',(project_id,scope_token),('active','revoked'))
    notifications=None
    if _exists(conn,'notification_subscriptions'):
        notifications=_counts(conn,'SELECT enabled,COUNT(*) FROM notification_subscriptions WHERE project_id=? AND scope_digest=? GROUP BY enabled',(project_id,scope_hash),(0,1))
        notifications={'disabled':notifications[0],'enabled':notifications[1]}
    audit_count=None
    # Stored event count only; no guessed chain integrity or costs. Stream
    # identity is derived from the exact selected project via audited scope API.
    if _exists(conn,'audit_ledger_streams'):
        from agenthq import audit_ledger
        scope=audit_ledger._scope(dict(org_id='local',project_id=project_id,scope_token=scope_token))
        stream=audit_ledger._stream_id(scope)
        row=conn.execute('SELECT head_seq FROM audit_ledger_streams WHERE stream_id=?',(stream,)).fetchone()
        audit_count=int(row[0]) if row else 0
    return {'project_id':project_id,'jobs':safe,'job_limit':100,'workers':workers,'budget':budget,'secret_references':secrets,'notifications':notifications,'audit_recorded':audit_count,
            'mode':'local_metadata_only','remote_execution_verified':False,'runtime_isolation_verified':False}
