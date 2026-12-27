"""Explicit CLI interface. Validate does not create/open a store."""
import json
import os
import stat

from agenthq import core, planner, plan_supervisor


def _pairs(items):
    result={}
    for key,value in items:
        if key in result: raise ValueError("Duplicate JSON key")
        result[key]=value
    return result


def read_manifest(path):
    flags=os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
    with os.fdopen(os.open(path,flags),"rb") as stream:
        info=os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size>1024*1024:
            raise ValueError("Expected a bounded manifest JSON file")
        data=stream.read(1024*1024+1)
    if len(data)>1024*1024: raise ValueError("Manifest too large")
    return json.loads(data.decode(),object_pairs_hook=_pairs)


def validate(args):
    try:
        normalized=planner.validate_manifest(read_manifest(args.manifest))
        print(json.dumps({"digest":planner.digest(normalized),"plan":normalized},ensure_ascii=False,indent=2))
        return 0
    except (ValueError,OSError) as exc:
        print(json.dumps({"error":str(exc)}))
        return 1


def command(conn,args):
    action=args.plan_action
    if action=="apply":
        spec=planner.validate_manifest(read_manifest(args.manifest))
        if args.reviewed_digest!=planner.digest(spec):
            raise ValueError("Review and pass the exact manifest digest before import")
        result=planner.apply_plan(conn,spec,allow_create=args.allow_create)
    elif action=="inspect":
        result=planner.inspect_plan(conn,args.plan_id)
    elif action=="list":
        result=planner.list_summaries(conn)
    else:
        result=plan_supervisor.run_plan(core.db_path(),args.plan_id,args.reviewed_digest,worktree_root=args.worktree_root,
                 owner=args.owner,workers=args.workers,timeout=args.timeout,max_launches=args.max_launches,
                 allow_execute=args.allow_execute,allow_verify=args.allow_verify,allow_repair=args.allow_repair,
                 codex_bin=args.codex_bin)
    print(json.dumps(result,ensure_ascii=False,indent=2))
    if action=="run" and result["reason"]!="complete": raise SystemExit(1)


def configure(sub):
    p=sub.add_parser("plan",help="immutable reviewed objective, DAG, milestones and scoped repository execution")
    modes=p.add_subparsers(dest="plan_action",required=True)
    valid=modes.add_parser("validate");valid.add_argument("manifest")
    valid.set_defaults(policy_handler=validate)
    apply=modes.add_parser("apply");apply.add_argument("manifest")
    apply.add_argument("--reviewed-digest",required=True);apply.add_argument("--allow-create",action="store_true")
    show=modes.add_parser("inspect");show.add_argument("plan_id",type=int)
    modes.add_parser("list")
    run=modes.add_parser("run");run.add_argument("plan_id",type=int)
    run.add_argument("--reviewed-digest",required=True);run.add_argument("--worktree-root",required=True)
    run.add_argument("--owner",default="plan");run.add_argument("--workers",type=int,default=1)
    run.add_argument("--timeout",type=float,default=1800);run.add_argument("--max-launches",type=int,default=100)
    run.add_argument("--allow-execute",action="store_true");run.add_argument("--allow-verify",action="store_true")
    run.add_argument("--allow-repair",action="store_true");run.add_argument("--codex-bin",default="codex")
    p.set_defaults(fn=command)
