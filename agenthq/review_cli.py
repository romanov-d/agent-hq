"""Database-backed review CLI, with no automatic tool installation, execution or uploads."""
import json
from . import review_packet as rp, review_ui
from .review_git import readiness
from .review_reports import KINDS


def parsers(sub):
    q=sub.add_parser("review",help="exact-checkpoint readiness, review packets and bounded diff")
    g=q.add_subparsers(dest="review_action",required=True)
    rd=g.add_parser("readiness",help="inspect nine static signals at a full SHA; never executes repository code")
    rd.add_argument("repo");rd.add_argument("sha")
    declare=g.add_parser("declare",help="pin required artifacts (tests are always required)")
    declare.add_argument("attempt",type=int);declare.add_argument("--require",choices=rp.REQUIREMENT_KINDS,action="append",default=[])
    declare.add_argument("--journey-manifest",help="exact reviewed local journey manifest (required for journey)")
    declare.add_argument("--sha256",help="reviewed journey manifest SHA-256")
    i=g.add_parser("import",help="attach native report as manual evidence; an import cannot satisfy local-run policy")
    i.add_argument("attempt",type=int);i.add_argument("kind",choices=KINDS);i.add_argument("file")
    i.add_argument("--sha256",required=True);i.add_argument("--checkpoint",required=True)
    i.add_argument("--fixture",action="store_true");i.add_argument("--screenshot");i.add_argument("--document")
    run=g.add_parser("collect",help="explicitly execute an approved local tool on the registered checkpoint")
    run.add_argument("attempt",type=int);run.add_argument("kind",choices=KINDS)
    run.add_argument("--document");run.add_argument("--manifest");run.add_argument("--osv-db");run.add_argument("--allow-execute",action="store_true")
    note=g.add_parser("note",help="attach a local plain text note to an exact checkpoint/blob/line (never exported)")
    note.add_argument("attempt",type=int)
    for opt in ("head","path","blob","message"): note.add_argument("--"+opt,required=True)
    note.add_argument("--line",type=int,required=True)
    ex=g.add_parser("export",help="write a redacted packet to stdout; non-green is exit 1")
    ex.add_argument("attempt",type=int);ex.add_argument("--format",choices=("json","markdown","html"),default="json")
    v=g.add_parser("verify",help="compare an exported JSON packet with the exact current ledger and optional clean clone")
    v.add_argument("attempt",type=int);v.add_argument("file");v.add_argument("--repo")
    release=g.add_parser("release-readiness",help="read-only exact packet readiness; never release authorization")
    release.add_argument("attempt",type=int)
    for p in (rd,declare,i,run,note,ex,v,release):p.set_defaults(fn=dispatch)


def dispatch(conn,a):
    act=a.review_action
    if act=="readiness": result=readiness(a.repo,a.sha)
    elif act=="declare":
        rp.declare(conn,a.attempt,a.require,journey_manifest=a.journey_manifest,journey_sha256=a.sha256);result={"attempt":a.attempt,"required":["tests",*sorted(a.require)]}
    elif act=="import": result=rp.import_report(conn,a.attempt,a.kind,a.file,a.sha256,a.checkpoint,a.fixture,screenshot=a.screenshot,document=a.document)
    elif act=="collect": result=rp.collect(conn,a.attempt,a.kind,allow_execute=a.allow_execute,manifest=a.manifest,osv_db=a.osv_db,document=a.document)
    elif act=="note":result={"id":rp.add_note(conn,a.attempt,head=a.head,path=a.path,blob=a.blob,line=a.line,message=a.message)}
    elif act=="release-readiness":
        from .release_readiness import report
        _,result=report(conn,a.attempt)
        print(json.dumps(result,indent=2,sort_keys=True))
        if result["evidence_state"]!="pass":raise SystemExit(1)
        return
    elif act=="verify":
        verdict=rp.recheck(conn,a.attempt,a.file,a.repo);print("Evidence matches; gate "+verdict)
        if verdict!="pass": raise SystemExit(1)
        return
    else:
        packet=rp.packet(conn,a.attempt)
        print({"json":lambda p:json.dumps(p,indent=2,sort_keys=True),"html":review_ui.page,"markdown":review_ui.markdown}[a.format](packet))
        if packet["verdict"]!="pass":raise SystemExit(1)
        return
    print(json.dumps(result,indent=2,sort_keys=True))
    if act=="collect" and (result["observed"]!="pass" or result["origin"]!="local_runner"): raise SystemExit(1)
