"""Explicit project-scoped durable local control plane CLI (no automatic run)."""
import json
import os
import secrets
import shutil
import sys
from pathlib import Path
from agenthq import core, durable_jobs, mission, project_picker, runner, runtime_budget


def configure(sub):
    p=sub.add_parser('durable',help='review and dispatch one exact local queued job')
    p.add_argument('--project-id',required=True,type=int)
    p.add_argument('--scope-token',required=True)
    p.set_defaults(fn=dispatch)
    ops=p.add_subparsers(dest='durable_action',required=True)
    x=ops.add_parser('pin-base');x.add_argument('mission_id',type=int);x.add_argument('commit');x.add_argument('--allow-pin',action='store_true')
    for name in ('plan','submit'):
        x=ops.add_parser(name);x.add_argument('mission_id',type=int);x.add_argument('task_id',type=int)
        if name=='submit':
            x.add_argument('--reviewed-digest',required=True);x.add_argument('--idempotency-key',required=True);x.add_argument('--allow-submit',action='store_true')
    x=ops.add_parser('list');x.add_argument('--limit',type=int,default=100)
    x=ops.add_parser('show');x.add_argument('job_id',type=int)
    x=ops.add_parser('events');x.add_argument('job_id',type=int);x.add_argument('--limit',type=int,default=100)
    ops.add_parser('recover')
    for name in ('run','signed-run'):
        x=ops.add_parser(name);x.add_argument('job_id',type=int);x.add_argument('--reviewed-digest',required=True)
        x.add_argument('--worker',required=True);x.add_argument('--worktree-root',required=True);x.add_argument('--timeout',type=int,default=300 if name=='signed-run' else 1800)
        x.add_argument('--lease-seconds',type=int,default=60);x.add_argument('--codex-bin',default='codex');x.add_argument('--allow-execute',action='store_true')
        if name=='signed-run':
            x.add_argument('--snapshot',required=True);x.add_argument('--snapshot-digest',required=True)
            x.add_argument('--stdout-cap',type=int,default=1048576);x.add_argument('--approval-ttl',type=int,default=600)
    for name in ('cancel','reconcile','reopen'):
        x=ops.add_parser(name);x.add_argument('job_id',type=int);x.add_argument('--reviewed-digest',required=True);x.add_argument('--generation',type=int,required=True)
        x.add_argument('--allow-'+name,action='store_true')
        if name=='reconcile':
            x.add_argument('--decision',choices=['close_terminal_attempt','close_unbound_effect','cancel_no_effect','retry_no_effect'],required=True)
            x.add_argument('--evidence-digest',required=True)
    x=ops.add_parser('budget');x.add_argument('--worker',required=True);x.add_argument('--level',choices=['org','project','worker'])
    x.add_argument('--limits-json');x.add_argument('--allow-configure',action='store_true')


def dispatch(conn,args):
    pid,token,op=args.project_id,args.scope_token,args.durable_action
    project=project_picker.require_scope(conn,pid,token)
    if op=='pin-base':
        if not args.allow_pin:
            raise ValueError('Explicit review and --allow-pin required')
        if mission.get_mission(conn,args.mission_id)['project_id']!=pid:
            raise ValueError('Mission is outside selected project')
        if not project['path']:
            raise ValueError('Registered repository path required')
        root=Path(project['path']).resolve(strict=True)
        check=runner._sha(args.commit)
        if Path(runner._git(root,'rev-parse','--show-toplevel').decode().strip()).resolve()!=root or \
                runner._git(root,'rev-parse','--verify',check+'^{commit}').decode().strip()!=check:
            raise ValueError('Review exact commit in the registered Git root')
        if mission.get_mission(conn,args.mission_id)['base_sha'] not in ('',None,check):
            raise ValueError('Mission already pinned to another base')
        actual=mission.pin_base(conn,args.mission_id,check)
        if actual!=check:
            raise ValueError('Mission base changed; refresh reviewed plan')
        result={'base_sha':actual}
    elif op in ('plan','submit'):
        spec=durable_jobs.build_spec(conn,pid,token,args.mission_id,args.task_id)
        result={'spec':spec,'reviewed_digest':durable_jobs.spec_digest(spec)} if op=='plan' else durable_jobs.submit(conn,spec,args.reviewed_digest,args.idempotency_key,scope_token=token,allow_submit=args.allow_submit)
    elif op=='list':result=durable_jobs.list_jobs(conn,pid,token,limit=args.limit)
    elif op=='show':result=durable_jobs.get_job(conn,pid,token,args.job_id)
    elif op=='events':result=durable_jobs.events(conn,pid,token,args.job_id,limit=args.limit)
    elif op=='recover':result=durable_jobs.recover(conn,pid,token)
    elif op in ('run','signed-run'):
        from agenthq import durable_dispatch
        options={}
        if op=='signed-run':
            # Same-process reviewed approval. No persisted signer secret, no
            # automation bypass, and no public endpoint. A crash requires fresh
            # review and reconciliation rather than replaying authority.
            if not args.allow_execute or not sys.stdin.isatty() or not sys.stderr.isatty():
                raise ValueError('Signed local execution requires an interactive terminal and --allow-execute')
            from agenthq import runtime_manifest,signed_dispatch
            j=durable_jobs.get_job(conn,pid,token,args.job_id)
            if j['state']!='queued' or j['reviewed_digest']!=args.reviewed_digest:
                raise ValueError('Exact queued job with reviewed digest required')
            executable=shutil.which(args.codex_bin)
            if not executable:raise ValueError('Explicit trusted local executable unavailable')
            guard=signed_dispatch.prepare_guard(conn,project_id=pid,scope_token=token,mission_id=j['mission_id'],task_id=j['task_id'],
                snapshot_archive=Path(args.snapshot).resolve(strict=True),expected_snapshot_digest=args.snapshot_digest,
                executable=Path(executable).resolve(strict=True),worktree_root=Path(args.worktree_root).resolve(strict=True),
                worker_id=args.worker,authority=runtime_manifest.LocalAuthority(secrets.token_bytes(32)),
                timeout_seconds=args.timeout,max_output_bytes=args.stdout_cap)
            print(json.dumps(guard.plan,ensure_ascii=False,indent=2),file=sys.stderr)
            print('Review exact local snapshot, executable, task and limits. Type the plan digest to approve this single launch:',file=sys.stderr)
            print(guard.plan_digest,file=sys.stderr,flush=True)
            if input().strip()!=guard.plan_digest:raise ValueError('Local approval not granted')
            envelope=guard.approve(conn,guard.plan_digest,actor='local-uid-%d'%os.geteuid(),allow_approve=True,ttl_seconds=args.approval_ttl)
            options=dict(signed_guard=guard,signed_envelope=envelope,max_output_bytes=args.stdout_cap)
        result=durable_dispatch.run_job(core.db_path(),pid,token,args.job_id,args.reviewed_digest,args.worker,
            worktree_root=args.worktree_root,timeout=args.timeout,lease_seconds=args.lease_seconds,
            codex_bin=args.codex_bin,allow_execute=args.allow_execute,**options)
    elif op=='cancel':result=durable_jobs.request_cancel(conn,args.job_id,pid,token,args.reviewed_digest,args.generation,allow_cancel=args.allow_cancel)
    elif op=='reconcile':result=durable_jobs.reconcile(conn,args.job_id,pid,token,args.reviewed_digest,args.generation,args.decision,args.evidence_digest,allow_reconcile=args.allow_reconcile)
    elif op=='reopen':result=durable_jobs.reopen_cancelled(conn,args.job_id,pid,token,args.reviewed_digest,args.generation,allow_reopen=args.allow_reopen)
    elif op=='budget':
        scope=dict(org_id='local',project_id=pid,scope_token=token,worker_id=args.worker)
        if args.level or args.limits_json:
            if not args.allow_configure or not args.level or not args.limits_json:
                raise ValueError('Review explicit limits, choose a level and pass --allow-configure')
            runtime_budget.bind_project(conn,scope)
            result=runtime_budget.configure(conn,scope,args.level,json.loads(args.limits_json))
        else:
            result=runtime_budget.summary(conn,scope)
    else:raise ValueError('Unknown durable action')
    print(json.dumps(result,ensure_ascii=False,indent=2))
    if op in ('run','signed-run') and result['job']['state']!='completed':
        raise SystemExit(1)
