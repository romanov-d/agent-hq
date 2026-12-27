"""Explicit local durable dispatch through the existing supervised Codex runner.

No network service, automatic provider access, or remote execution authority.
The durable claim, budget and native mission attempt are separate records tied
transactionally. A crash after dispatch is uncertain; never silently rerun it.
"""
from contextlib import closing
import threading
import time
import os
import secrets

from agenthq import core, durable_jobs, mission, project_picker, runner, runtime_budget, audit_ledger, notification_outbox


def run_job(db_path, project_id, scope_token, job_id, reviewed_digest, worker_id, *,
            worktree_root, timeout=1800, lease_seconds=60, codex_bin='codex',
            allow_execute=False, signed_guard=None, signed_envelope=None, max_output_bytes=None):
    if allow_execute is not True:
        raise PermissionError('Explicit local durable execution authorization required')
    if type(timeout) is not int or not 1 <= timeout <= 86400:
        raise ValueError('Invalid reviewed local duration')
    if type(lease_seconds) is not int or not 2 <= lease_seconds <= 86400:
        raise ValueError('Invalid lease duration')
    signed=signed_guard is not None
    if signed != (signed_envelope is not None) or (signed and (type(max_output_bytes) is not int or not 1<=max_output_bytes<=16*1024*1024)) or (not signed and max_output_bytes is not None):
        raise ValueError('Signed local execution requires complete explicit approval and stdout cap')
    # Only a trusted, authenticated scoped guard may bind an organization.
    scope = dict(org_id='local', project_id=project_id, scope_token=scope_token,
                 worker_id=worker_id)
    audit_scope=dict(org_id='local',project_id=project_id,scope_token=scope_token)
    executor_role = 'owner'
    def audit(c,kind,action,target):
        # Trusted local OS identity label, not a remote/team authentication claim.
        return audit_ledger.append_in_transaction(c,audit_scope,dict(event_id=secrets.token_hex(16),
            actor_id='local-uid-%d'%os.geteuid(),actor_role=executor_role,action=kind+'.'+action,
            target_kind=kind,target_id=target,outcome='committed'))
    with closing(core.connect(db_path)) as conn:
        project_picker.require_scope(conn, project_id, scope_token)
        project = conn.execute('SELECT path FROM projects WHERE id=?',(project_id,)).fetchone()
        if not project or not project[0]:
            raise ValueError('Registered local repository required')
        repo_root = project[0]
        job = durable_jobs.get_job(conn, project_id, scope_token, job_id)
        if job['reviewed_digest'] != reviewed_digest:
            raise ValueError('Review digest changed')
        durable_jobs.migrate(conn)
        # Claim and reserve atomically before a runner can start. Do not allow
        # the caller to declare Codex execution free or inject a price receipt.
        with mission._write(conn):
            if signed:
                from .signed_dispatch import SignedGuard
                if type(signed_guard) is SignedGuard:
                    org_id = signed_guard.authenticated_dispatch_org(conn, project_id, scope_token, job, worker_id)
                    if org_id is not None:
                        scope['org_id'] = audit_scope['org_id'] = org_id
                        executor_role = 'worker'  # local OS actor, not the reviewing human
            claimed = durable_jobs.claim_in_transaction(conn, project_id, scope_token,
                worker_id, lease_seconds=lease_seconds, job_id=job_id, allow_claim=True)
            if claimed is None:
                return {'job': durable_jobs.get_job(conn, project_id, scope_token, job_id),
                        'runner': None, 'budget': None}
            runtime_budget.bind_project_in_transaction(conn, scope)
            reservation = 'durable-%s-%s' % (job_id, claimed['generation'])
            request = dict(job_id=job_id, lease_generation=claimed['generation'],
                reviewed_digest=reviewed_digest, duration_seconds=timeout,
                billing_mode='unknown', estimated_cost_usd_micros=None)
            reserved = runtime_budget.reserve_in_transaction(conn, scope, reservation, request)
            if reserved['state'] != 'reserved' or reserved['replayed']:
                raise ValueError('Reservation already used or unavailable')
            audit(conn,'job','claim',job_id);audit(conn,'budget','reserve',reservation)
        args=(job_id, project_id, scope_token, reviewed_digest, worker_id,
              claimed['generation'], claimed['lease_token'])
    cancel_event=threading.Event()
    deadline=time.monotonic()+max(0,min(reserved['remaining_seconds'],reserved['deadline']-time.time()))

    native_context = {}
    def bind(c, task):
        # Runs in the native mission claim transaction, AFTER exact attempt
        # insertion. Rejecting either fence rolls back both records.
        durable_jobs.dispatch_and_bind_in_transaction(c, *args, task['attempt_id'], allow_execute=True)
        if signed:
            signed_guard.consume_in_transaction(c,signed_envelope,claimed,task)
            native_context.update(conn=c,task=task)
        b=runtime_budget.mark_started_in_transaction(c, scope, reservation, reviewed_digest)
        if not b['dispatch_permitted'] or b['stop_required']:
            raise ValueError('Budget no longer authorizes dispatch')
        audit(c,'job','dispatch',job_id);audit(c,'budget','start',reservation)
        if signed:audit(c,'runtime_manifest','consume',signed_envelope['nonce'])

    def renew(c, task):
        try:
            beat=durable_jobs.heartbeat(c,*args,lease_seconds=lease_seconds)
            budget=runtime_budget.status(c,scope,reservation)
        except ValueError as exc:
            raise runner.LeaseLost('Durable ownership or reservation lost') from exc
        if beat['cancel_requested'] or budget['stop_required'] or time.monotonic()>=deadline:
            cancel_event.set()
        if signed and signed_guard.pre_spawn_receipt is not None:
            try:
                signed_guard.check_live(c)
            except runner.RunnerError:
                cancel_event.set()

    def signed_before_spawn(argv,tree,actual_timeout,actual_output_cap):
        if not native_context:
            raise runner.RunnerError('Signed job was not atomically bound')
        return signed_guard.before_spawn(native_context['conn'],signed_envelope,claimed,native_context['task'],
                                         argv,tree,actual_timeout,actual_output_cap)

    # Release only UNSTARTED budget reservations if a preflight refuses. A
    # started reservation is held until actual stop+terminal receipt. No
    # recovery logic in this process fabricates stopped/verified state.
    def release_unstarted():
        with closing(core.connect(db_path)) as c:
            b=runtime_budget.status(c,scope,reservation)
            if b['state']=='reserved':
                runtime_budget.cancel(c,scope,reservation)

    try:
        result=runner.run_next(db_path, claimed['mission_id'], worker_id,
            project_root=repo_root, worktree_root=worktree_root, codex_bin=codex_bin,
            allow_execute=True, timeout=timeout, lease_seconds=lease_seconds,
            cancel_event=cancel_event, exact_task_id=claimed['task_id'],
            expected_previous_attempt=claimed['expected_previous_attempt_id'],
            claim_hook=bind, dispatcher_renew=renew, dispatcher_deadline=deadline,
            dispatcher_before_spawn=signed_before_spawn if signed else None,
            dispatcher_max_output_bytes=max_output_bytes)
    except BaseException:
        # If cleanup/checkpoint could not be established, leave started record
        # and lease for explicit reconciliation. Don't hide the original error.
        try:
            release_unstarted()
        except (ValueError, OSError):
            pass
        raise
    if result is None:
        release_unstarted()
        with closing(core.connect(db_path)) as conn:
            return {'job':durable_jobs.get_job(conn,project_id,scope_token,job_id),
                    'runner':None,'budget':runtime_budget.status(conn,scope,reservation)}
    with closing(core.connect(db_path)) as conn:
        with mission._write(conn):
            finished=durable_jobs.finish_in_transaction(conn,*args)
            status=finished['mission_attempt_status']
            outcome=('completed' if status in ('review','verified') else
                     'timed_out' if time.monotonic()>=deadline else
                     'cancelled' if status=='interrupted' else 'failed')
            budget=runtime_budget.settle_in_transaction(conn,scope,reservation,outcome)
            audit(conn,'job','settle',job_id);audit(conn,'budget','settle',reservation)
            if conn.execute("SELECT 1 FROM meta WHERE key=?",(notification_outbox.MARKER,)).fetchone():
                event_id=conn.execute("SELECT MAX(id) FROM durable_job_events WHERE job_id=? AND kind='attempt_finished'",(job_id,)).fetchone()[0]
                if event_id is None:raise ValueError('Missing terminal source event')
                notification_outbox.enqueue_in_transaction(conn,project_id,scope_token,'job',event_id)

        return {'job':finished,'runner':{'task_id':result['id'],
                  'attempt_id':result['runner_attempt_id'],'status':result['status']},
                'budget':budget,'policy':signed_guard.pre_spawn_receipt if signed else None}
