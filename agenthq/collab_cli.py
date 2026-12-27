"""Operator-only CLI. Read exact provider object or stage a local proposal."""
import json
from . import core, review_queue as review, issue_bridge as issues, doc_index
from .review_reports import read, load


def configure(sub):
    area=sub.add_parser("collab",help="Review queue, provider proposals and exact-commit docs drift")
    area.add_argument("--project-token",help="scope token from collab scope")
    actions=area.add_subparsers(dest="op",required=True)
    for op in ("scope","queue","providers","review","recommend","human","repair","fixture","provider-read","import-issue","draft","ci-event","docs"):
        sp=actions.add_parser(op);sp.set_defaults(fn=run)
        if op in ("review","recommend","human","repair"):
            sp.add_argument("attempt",type=int)
        if op in ("recommend","human"):
            sp.add_argument("--actor-name",required=True);sp.add_argument("--decision",choices=["accept","changes"],required=True)
            sp.add_argument("--comment",required=True);sp.add_argument("--packet-sha",required=True)
        if op in ("recommend","human","repair"):
            sp.add_argument("--state-digest",required=True)
        if op in ("fixture","provider-read"):
            sp.add_argument("provider",choices=sorted(issues.PROVIDERS))
            sp.add_argument("repo",help="owner/repo or group/project; '-' for Linear")
            sp.add_argument("number")
            sp.add_argument("--kind",choices=["issue","pull"],default="issue")
            if op=="fixture":sp.add_argument("--file",required=True)
        if op=="import-issue":
            sp.add_argument("proposal",type=int);sp.add_argument("--sha256",required=True)
        if op=="draft":
            sp.add_argument("provider",choices=["github","gitlab"]);sp.add_argument("repo")
            for key in ("base","head","revision","title","body"):sp.add_argument("--"+key,required=key!="body",default="")
        if op=="ci-event":
            sp.add_argument("provider",choices=["github","gitlab"]);sp.add_argument("event_id")
            sp.add_argument("head");sp.add_argument("status",choices=["queued","running","passed","failed","cancelled"])
        if op=="docs":
            sp.add_argument("base");sp.add_argument("head");sp.add_argument("--markdown",action="store_true")
        if op not in ("scope","queue","providers","review","docs"):
            sp.add_argument("--approve",action="store_true")


def run(conn,args):
    if args.project and args.project.isdigit() and (len(args.project)>19 or int(args.project)>=2**63):
        raise ValueError("invalid project id")
    p=core.resolve_project(conn,args.project) if args.project else None
    if not p:
        raise ValueError("select an explicit project with -p")
    pid,token=p["id"],p["scope_token"]
    op=args.op
    if op=="scope":
        print(json.dumps({"project_id":pid,"project_token":token}));return
    if token!=args.project_token:
        raise ValueError("inspect project scope first; pass --project-token before operation")
    if op=="queue":out=review.queue(conn,pid,token)
    elif op=="review":out=review.inspect(conn,pid,token,args.attempt)
    elif op in ("recommend","human"):
        out=review.decide(conn,pid,token,args.attempt,"reviewer" if op=="recommend" else "human",
                          args.actor_name,args.decision,args.comment,args.packet_sha,args.state_digest,args.approve)
    elif op=="repair":out=review.repair(conn,pid,token,args.attempt,args.state_digest,args.approve)
    elif op=="providers":out=issues.list_records(conn,pid,token)
    elif op in ("fixture","provider-read"):
        repo="" if args.provider=="linear" and args.repo=="-" else args.repo
        try:number=args.number if args.provider=="linear" else int(args.number)
        except ValueError:raise ValueError("issue number must be an integer") from None
        if not args.approve:raise ValueError("explicit read/staging approval required")
        if op=="fixture":
            item=issues.normalize(args.provider,repo,number,args.kind,load(read(args.file,issues.LIMIT)))
        else:
            item=issues.request(args.provider,repo,number,args.kind,args.approve)
        out=issues.stage(conn,pid,token,"fixture" if op=="fixture" else "provider-read",item,args.approve)
    elif op=="import-issue":out=issues.apply_issue(conn,pid,token,args.proposal,args.sha256,args.approve)
    elif op=="draft":
        item=issues.draft(args.repo,args.provider,args.base,args.head,args.revision,args.title,args.body)
        out=issues.stage(conn,pid,token,"operator-draft",item,args.approve)
    elif op=="ci-event":out=issues.ci_event(conn,pid,token,args.provider,args.event_id,args.head,args.status,args.approve)
    elif op=="docs":
        out=doc_index.scoped(conn,pid,token,args.base,args.head)
        if args.markdown:
            print(doc_index.markdown(out["index"]));return
    else:raise ValueError("unknown collaboration command")
    print(json.dumps(out,indent=2))
