"""Explicit recipe, workflow and usage commands; no UI launch or implicit execution."""
import json
from . import recipe, workflow_schedule as workflow, usage_ledger as usage


def _print(value):
    print(json.dumps(value,indent=2,sort_keys=True))


def recipe_command(args):
    spec=recipe.load_manifest(args.manifest)
    if args.recipe_action=="explain":
        _print(recipe.inspect(spec))
        return 0
    result=recipe.execute(spec,args.reviewed_digest,allow_execute=args.allow_execute)
    _print(result)
    return 0 if result["state"]=="pass" else 1


def workflow_command(conn,args):
    action=args.workflow_action
    if action in ("explain","register"):
        spec=workflow.load_manifest(args.manifest)
        digest=workflow.spec_digest(spec)
        if action=="explain":
            plan=workflow.inspect_dag(conn,spec)
            result={"manifest":spec,"digest":digest,"plan_id":plan["id"],"plan_digest":plan["digest"],
                    "new_schedule_disabled":True,"execution":"none"}
        else:
            result={"schedule_id":workflow.register(conn,spec,args.reviewed_digest),"digest":digest,
                    "execution":"none"}
    elif action in ("enable","disable"):
        result=workflow.toggle(conn,args.schedule,action=="enable",args.reviewed_digest)
    elif action=="preview":
        result=workflow.preview(conn,args.schedule,args.at)
    elif action=="tick":
        result=workflow.tick(conn,args.schedule,args.reviewed_digest)
    elif action=="watch":
        result=workflow.watch(conn,args.schedule,args.reviewed_digest,ticks=args.ticks,
                              interval_seconds=args.interval_seconds,allow_watch=args.allow_watch)
    elif action in ("enqueue","dispatch-slot"):
        method=workflow.enqueue if action=="enqueue" else workflow.dispatch_slot
        options={} if action=="enqueue" else dict(ticks=args.ticks,interval_seconds=args.interval_seconds,allow_watch=args.allow_watch)
        result=method(conn,args.schedule,args.slot,args.reviewed_digest,args.project_id,args.scope_token,
                                args.mission_id,args.task_id,args.job_digest,allow_submit=args.allow_submit,**options)
    elif action=="intent":
        result=workflow.reserve(conn,args.schedule,args.slot,args.expected_attempts,args.reviewed_digest)
    else:
        result=workflow.history(conn,args.schedule)
    _print(result)


def usage_explain(args):
    bundle=usage.load_bundle(args.file)
    _print({"digest":usage.digest(bundle),"project_id":bundle["project_id"],
            "records":len(bundle["records"]),"source":"operator_imported_normalized_provider_export",
            "authenticated_billing":False})
    return 0


def usage_command(conn,args):
    if args.usage_action=="contexts":
        _print({"projects":[dict(r) for r in conn.execute("SELECT id,name,scope_token FROM projects ORDER BY id")]})
    elif args.usage_action=="import":
        _print(usage.attach(conn,usage.load_bundle(args.file),args.reviewed_digest))
    else:
        _print(usage.report(conn,args.project_id,args.project_token))


def parsers(sub):
    root=sub.add_parser("recipe",help="review and run a pinned local workspace recipe")
    cmds=root.add_subparsers(dest="recipe_action",required=True)
    for name in ("explain","run"):
        p=cmds.add_parser(name);p.add_argument("manifest")
        if name=="run":
            p.add_argument("--reviewed-digest",required=True)
            p.add_argument("--allow-execute",action="store_true")
        p.set_defaults(workspace_offline=recipe_command)
    root=sub.add_parser("workflow",help="UTC DAG schedule ledger and explicitly approved local job queueing")
    cmds=root.add_subparsers(dest="workflow_action",required=True)
    for name in ("explain","register","enable","disable","preview","tick","watch","enqueue","dispatch-slot","intent","history"):
        p=cmds.add_parser(name)
        if name in ("explain","register"):
            p.add_argument("manifest")
        else:
            p.add_argument("schedule",type=int)
        if name in ("register","enable","disable","tick","intent","watch","enqueue","dispatch-slot"):
            p.add_argument("--reviewed-digest",required=True)
        if name=="preview":
            p.add_argument("--at",type=int,help="UTC Unix seconds for read-only preview")
        if name in ("watch","dispatch-slot"):
            p.add_argument("--ticks",type=int,default=1)
            p.add_argument("--interval-seconds",type=int,default=60)
            p.add_argument("--allow-watch",action="store_true")
        if name in ("enqueue","dispatch-slot"):
            p.add_argument("--project-id",type=int,required=True)
            p.add_argument("--scope-token",required=True)
            p.add_argument("--mission-id",type=int,required=True)
            p.add_argument("--task-id",type=int,required=True)
            p.add_argument("--job-digest",required=True)
            p.add_argument("--allow-submit",action="store_true")
        if name in ("intent","enqueue","dispatch-slot"):
            p.add_argument("--slot",required=True,type=int)
        if name=="intent":
            p.add_argument("--expected-attempts",required=True,type=int)
        p.set_defaults(fn=workflow_command)
    root=sub.add_parser("usage",help="observed mission and optional provider-export metadata")
    cmds=root.add_subparsers(dest="usage_action",required=True)
    for name in ("explain","import","report","contexts"):
        p=cmds.add_parser(name)
        if name in ("explain","import"):
            p.add_argument("file")
        elif name=="report":
            p.add_argument("--project-id",required=True,type=int)
            p.add_argument("--project-token",required=True)
        if name=="import":
            p.add_argument("--reviewed-digest",required=True)
        if name=="explain":
            p.set_defaults(workspace_offline=usage_explain)
        else:
            p.set_defaults(fn=usage_command)
