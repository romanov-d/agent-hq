"""Explicit offline backup and source snapshot entry points (no provider calls)."""
import json
from agenthq import selfhost_backup, workspace_snapshot


def configure(sub):
    p=sub.add_parser('selfhost',help='explicit private backup, verify and fresh restore')
    p.set_defaults(workspace_offline=selfhost_dispatch)
    ops=p.add_subparsers(dest='selfhost_action',required=True)
    x=ops.add_parser('backup');x.add_argument('--db',required=True);x.add_argument('--out',required=True)
    x=ops.add_parser('verify');x.add_argument('--bundle',required=True)
    x=ops.add_parser('restore');x.add_argument('--bundle',required=True);x.add_argument('--out',required=True);x.add_argument('--allow-restore',action='store_true')
    x=ops.add_parser('readiness');x.add_argument('--db',required=True);x.add_argument('--mode',choices=('solo','private','team'),default='solo');x.add_argument('--bundle')
    for x in ops.choices.values():x.add_argument('--timeout',type=int,default=120)
    p=sub.add_parser('snapshot',help='exact reviewed committed-source snapshot')
    p.add_argument('--scope-token',required=True);p.add_argument('--commit',required=True)
    ops=p.add_subparsers(dest='snapshot_action',required=True)
    x=ops.add_parser('create');x.add_argument('--project-id',required=True,type=int);x.add_argument('--out',required=True);x.add_argument('--image-digest');x.set_defaults(fn=create_snapshot)
    x=ops.add_parser('verify');x.add_argument('--archive',required=True);x.add_argument('--expected-digest',required=True);x.set_defaults(workspace_offline=snapshot_dispatch)
    x=ops.add_parser('materialize');x.add_argument('--archive',required=True);x.add_argument('--out',required=True);x.add_argument('--expected-digest',required=True);x.add_argument('--allow-materialize',action='store_true');x.set_defaults(workspace_offline=snapshot_dispatch)


def _emit(result):
    print(json.dumps(result,ensure_ascii=False,indent=2));return 0


def selfhost_dispatch(args):
    if args.selfhost_action=='backup':result=selfhost_backup.create_backup(args.db,args.out,timeout=args.timeout)
    elif args.selfhost_action=='verify':result=selfhost_backup.inspect_backup(args.bundle,timeout=args.timeout)
    elif args.selfhost_action=='readiness':
        from agenthq import selfhost_readiness
        result=selfhost_readiness.report(args.db,mode=args.mode,bundle=args.bundle,timeout=args.timeout)
    else:
        if not args.allow_restore:raise ValueError('Explicit review and --allow-restore required')
        result=selfhost_backup.restore_backup(args.bundle,args.out,timeout=args.timeout)
    return _emit(result)


def create_snapshot(conn,args):
    return _emit(workspace_snapshot.create_snapshot(conn,args.project_id,args.scope_token,args.commit,args.out,image_digest=args.image_digest))


def snapshot_dispatch(args):
    kwargs=dict(expected_digest=args.expected_digest,expected_scope_token=args.scope_token,expected_commit_sha=args.commit)
    if args.snapshot_action=='verify':return _emit(workspace_snapshot.verify_snapshot(args.archive,**kwargs))
    if not args.allow_materialize:raise ValueError('Explicit --allow-materialize required')
    return _emit(workspace_snapshot.materialize_snapshot(args.archive,args.out,**kwargs))
