"""Project QA receipts. Initiation requires the exact reviewed manifest digest and explicit execution consent."""
import json
from . import qa_plan, qa_receipts, review_packet
from .review_git import require



def configure(sub):
    p=sub.add_parser("qa",help="approved test plans, local project QA and readiness comparison")
    g=p.add_subparsers(dest="qa_action",required=True)
    plan=g.add_parser("plan",help="propose exact-tree checks without executing")
    plan.add_argument("repo");plan.add_argument("sha")
    apply=g.add_parser("apply-plan",help="approve the exact reviewed plan and create a queued task (never executes)")
    apply.add_argument("mission",type=int);apply.add_argument("file");apply.add_argument("--sha256",required=True);apply.add_argument("--title",required=True)
    compare=g.add_parser("readiness",help="compare identical static readiness rules at two commits")
    compare.add_argument("repo");compare.add_argument("base");compare.add_argument("head")
    collect=g.add_parser("collect",help="run approved bounded local QA for a selected checkpoint")
    collect.add_argument("attempt",type=int);collect.add_argument("kind",choices=qa_receipts.KINDS)
    collect.add_argument("manifest");collect.add_argument("--sha256",required=True)
    collect.add_argument("--output",required=True,help="new private output directory")
    collect.add_argument("--allow-execute",action="store_true");collect.add_argument("--bind-gate",action="store_true",help="also attach native security/crash or typed journey result to already declared Evidence Gate")
    trace=g.add_parser("trace",help="capture a private local static journey trace; supplemental only")
    trace.add_argument("attempt",type=int);trace.add_argument("manifest");trace.add_argument("--sha256",required=True)
    trace.add_argument("--output",required=True,help="new directory inside an existing owner-only private directory")
    trace.add_argument("--allow-execute",action="store_true");trace.add_argument("--allow-private-trace",action="store_true",help="I reviewed the fixture and understand DOM/screenshots/network data are retained privately")
    trace_check=g.add_parser("trace-check",help="rehash one exact retained private trace receipt; never opens or executes it")
    trace_check.add_argument("output");trace_check.add_argument("--receipt-sha256",required=True)
    listp=g.add_parser("inspect",help="read exact-checkpoint QA receipts")
    listp.add_argument("attempt",type=int)
    for action in (plan,apply,compare,collect,trace,trace_check,listp):action.set_defaults(fn=dispatch)


def collect(conn, aid, kind, path, expected, output, allow_execute=False, bind=False):
    require(kind in qa_receipts.KINDS,"unknown QA kind")
    # Readiness is an object comparison, not code execution. All other runners require opt-in.
    require(kind=="readiness" or allow_execute is True,"review manifest and pass --allow-execute for trusted local execution")
    c=qa_receipts.context(conn,aid)
    require(c["latest"]==aid,"superseded attempt")
    if kind=="journey":
        from . import journey_gate, qa_journey
        c,inner,policy=journey_gate.approved(conn,c,path,expected)
        if bind:journey_gate.preflight(conn,c,policy)
        out=qa_receipts.new_output(output)
        result=qa_journey.run(c,inner,out)
        qa_journey.validate_result(c,inner,result)
        receipt,row_id=qa_receipts.record(conn,c,kind,expected,result,return_id=True)
        qa_receipts.write_json(out/"receipt.json",receipt)
        # Incomplete runner/cleanup is not a trustworthy witnessed result.
        # It remains supplemental; only actual complete pass/fail can bind.
        if bind and result["status"] in ("pass","fail"):
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                journey_gate.bind(conn,c,row_id,policy)
        return receipt
    spec,_=qa_plan.approved(path,expected)
    if bind:
        require(kind in ("security","crash"),"only native security/crash evidence may bind the existing gate")
        require(kind in (review_packet.policy(conn,c) or []),"declare native gate requirement first")
        if review_packet.existing(conn,"review_attachments"):
            require(not conn.execute("SELECT 1 FROM review_attachments WHERE attempt=? AND kind=?",(aid,kind)).fetchone(),"native gate already has evidence")
    from . import qa_ci, qa_browser, qa_contract
    # Do grammar/scope preflight before allocating output or executing.
    if kind=="browser":
        qa_ci.exact_scope(spec,c,"agenthq.qa.browser-run/1",("browser",))
        qa_browser.validate(spec["browser"])
    elif kind=="api":
        qa_ci.exact_scope(spec,c,"agenthq.qa.api-run/1",("contract",))
        qa_contract.validate(spec["contract"])
    elif kind=="crash":qa_ci.check_crash_spec(c,spec)
    elif kind=="security":qa_ci.exact_scope(spec,c,"agenthq.qa.security/1",(),("osv_db",))
    else:qa_ci.exact_scope(spec,c,"agenthq.qa.readiness-run/1",())
    out=qa_receipts.new_output(output)
    norm=None
    if kind=="browser":r=qa_browser.run(c,spec["browser"],out)
    elif kind=="api":r=qa_contract.run(spec["contract"])
    elif kind=="security":r,norm=qa_ci.security(c,spec,out)
    elif kind=="crash":r,norm=qa_ci.crash(c,spec,out)
    else:r=dict(qa_plan.compare(c["repo"],c["base"],c["head"]),status="observed",source="committed_git_tree")
    receipt=qa_receipts.record(conn,c,kind,expected,r)
    qa_receipts.write_json(out/"receipt.json",receipt)
    if bind and norm is not None:
        origin="fixture" if norm.get("source")=="synthetic" else "local_runner"
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            qa_receipts.ensure_current(conn,c)
            review_packet.bind(conn,c,kind,norm,origin)
    return receipt


def dispatch(conn,a):
    if a.qa_action=="plan":r=qa_plan.generate(a.repo,a.sha)
    elif a.qa_action=="apply-plan":r=qa_plan.apply(conn,a.mission,a.file,a.sha256,a.title)
    elif a.qa_action=="readiness":r=qa_plan.compare(a.repo,a.base,a.head)
    elif a.qa_action=="collect":r=collect(conn,a.attempt,a.kind,a.manifest,a.sha256,a.output,a.allow_execute,a.bind_gate)
    elif a.qa_action=="trace":
        from . import qa_journey_trace
        r=qa_journey_trace.collect(conn,a.attempt,a.manifest,a.sha256,a.output,allow_execute=a.allow_execute,allow_private_trace=a.allow_private_trace)
    elif a.qa_action=="trace-check":
        from . import qa_journey_trace
        r=qa_journey_trace.inspect(conn,a.output,a.receipt_sha256)
    else:r=qa_receipts.attached(conn,review_packet.context(conn,a.attempt))
    print(json.dumps(r,sort_keys=True,indent=2,ensure_ascii=True))
    if a.qa_action=="collect" and r["result"]["status"] not in ("pass","observed"):raise SystemExit(1)
    if a.qa_action=="trace" and (r["trace_receipt"]["status"]!="recorded" or r["journey_receipt"]["result"]["status"]!="pass"):raise SystemExit(1)
    if a.qa_action=="trace-check" and r["status"]!="recorded":raise SystemExit(1)
