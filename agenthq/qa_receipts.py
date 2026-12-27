"""Immutable supplemental QA receipts scoped to exact selected attempts; no automatic gate promotion."""
import time
from pathlib import Path
from .review_git import require
from .review_reports import canonical, digest, load, sha256
from . import review_packet

KINDS=("browser","api","security","crash","readiness","journey")


# v1 packets remain inspectable by their original attempt. Only v2 records
# captured with the same durable registration and checkout may appear as
# current project evidence. The digest is local integrity, not a signature.
SCHEMA="agenthq.qa.receipt/2"
READ_WINDOW=100
REPORT_LIMIT=12


def registration(conn,pid,token):
    from . import agent_cli, project_picker
    import os, stat
    row=project_picker.require_scope(conn,pid,token)
    try:
        raw=row["path"];root=Path(raw);st=root.lstat();dotgit=(root/".git").lstat()
        require(root.is_absolute() and root.resolve(strict=True)==root and stat.S_ISDIR(st.st_mode)
                and st.st_uid==os.getuid() and (stat.S_ISDIR(dotgit.st_mode) or stat.S_ISREG(dotgit.st_mode)),
                "Registered checkout unavailable")
        checkout=digest(canonical(["agenthq/qa/checkout/1",str(root),st.st_dev,st.st_ino,dotgit.st_dev,dotgit.st_ino]))
        return dict(project_id=pid,registration_digest=agent_cli._registration_digest(conn,row),checkout_digest=checkout)
    except (OSError,ValueError,TypeError,RuntimeError):
        raise ValueError("Registered QA checkout unavailable") from None


def _attempt_binding(conn,aid,repo=None):
    row=conn.execute("""SELECT p.id,p.path,p.scope_token FROM mission_attempts a
        JOIN mission_tasks t ON t.id=a.task_id JOIN missions m ON m.id=t.mission_id
        JOIN projects p ON p.id=m.project_id WHERE a.id=?""",(aid,)).fetchone()
    require(row is not None and (repo is None or row["path"]==repo),"QA project registration changed")
    return registration(conn,row["id"],row["scope_token"])


def context(conn,aid):
    # Before and after read checks also fence a registration change concurrent
    # with resolving the Git objects. Capture before executing the runner.
    scope=_attempt_binding(conn,aid)
    c=review_packet.context(conn,aid)
    require(_attempt_binding(conn,aid,c["repo"])==scope,"QA project registration changed")
    return dict(c,qa_scope=scope)


def ensure_current(conn,c):
    now=context(conn,c["attempt"])
    require(now["latest"]==c["attempt"] and now["base"]==c["base"] and now["head"]==c["head"],"selected checkpoint changed during QA")
    require(now["qa_scope"]==c["qa_scope"],"QA project registration changed during QA")
    return now


def record(conn, c, kind, manifest_hash, result, *, return_id=False):
    require(kind in KINDS and isinstance(result,dict),"unknown QA receipt")
    sha256(manifest_hash)
    require(result.get("status") in ("pass","fail","incomplete","observed"),"invalid QA outcome")
    # The caller must capture the checkout before the observation begins;
    # never manufacture this authority when an unbound result arrives.
    require("qa_scope" in c,"Capture QA registration before recording evidence")
    require(not conn.in_transaction,"QA receipt needs its own transaction")
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        ensure_current(conn,c)
        body={"schema":SCHEMA,"attempt":c["attempt"],"base":c["base"],"head":c["head"],
              "kind":kind,"manifest_sha256":manifest_hash,"recorded_at":int(time.time()),"result":result,
              "registration":c["qa_scope"]}
        receipt=dict(body,receipt_sha256=digest(canonical(body)))
        conn.execute("""CREATE TABLE IF NOT EXISTS qa_receipts (
            id INTEGER PRIMARY KEY,
            attempt INTEGER NOT NULL REFERENCES mission_attempts(id) ON DELETE CASCADE,
            record_json TEXT NOT NULL)""")
        row_id=conn.execute("INSERT INTO qa_receipts(attempt,record_json) VALUES(?,?)",(c["attempt"],canonical(receipt).decode())).lastrowid
    return (receipt,row_id) if return_id else receipt


def _verified(raw,aid):
    require(isinstance(raw,str) and len(raw)<=512*1024,"invalid QA receipt size")
    receipt=load(raw.encode());require(isinstance(receipt,dict),"invalid QA receipt")
    fields={"schema","attempt","base","head","kind","manifest_sha256","recorded_at","result","receipt_sha256"}
    schema=receipt.get("schema")
    require(schema in ("agenthq.qa.receipt/1",SCHEMA) and set(receipt)==(fields|{"registration"} if schema==SCHEMA else fields),"invalid QA receipt schema")
    body=dict(receipt);claimed=body.pop("receipt_sha256")
    require(claimed==digest(canonical(body)) and type(receipt["attempt"]) is int and receipt["attempt"]==aid,"invalid QA receipt integrity")
    require(receipt["kind"] in KINDS and isinstance(receipt["result"],dict),"invalid QA receipt kind")
    if schema==SCHEMA:
        reg=receipt["registration"]
        require(isinstance(reg,dict) and set(reg)=={"project_id","registration_digest","checkout_digest"} and type(reg["project_id"]) is int and reg["project_id"]>0,"invalid QA registration")
        sha256(reg["registration_digest"]);sha256(reg["checkout_digest"])
    return receipt


def lookup(conn,attempt_id,receipt_id):
    """Exact immutable row lookup; not a new verification or authority."""
    require(type(attempt_id) is int and attempt_id>0 and type(receipt_id) is int and receipt_id>0
            and review_packet.existing(conn,"qa_receipts"),"QA receipt unavailable")
    row=conn.execute("SELECT record_json FROM qa_receipts WHERE attempt=? AND id=?",(attempt_id,receipt_id)).fetchone()
    require(row is not None,"QA receipt unavailable")
    return _verified(row["record_json"],attempt_id)


def lookup_digest(conn,attempt_id,receipt_digest):
    """Resolve an exact receipt digest without the bounded display window."""
    sha256(receipt_digest)
    require(type(attempt_id) is int and attempt_id>0 and review_packet.existing(conn,"qa_receipts"),"QA receipt unavailable")
    # Canonical receipt bytes contain the exact digest field. Avoid a dependency
    # on SQLite JSON1; a nested/malformed match can only fail closed below.
    needle='"receipt_sha256":"'+receipt_digest+'"'
    rows=conn.execute("SELECT id FROM qa_receipts WHERE attempt=? AND instr(record_json,?)>0 LIMIT 2",
                      (attempt_id,needle)).fetchall()
    require(len(rows)==1,"Exact QA receipt unavailable or ambiguous")
    r=lookup(conn,attempt_id,rows[0]["id"]);require(r["receipt_sha256"]==receipt_digest,"QA receipt digest mismatch")
    return r


def attached(conn,c):
    if not review_packet.existing(conn,"qa_receipts"):
        return []
    result=[]
    records=conn.execute("SELECT record_json FROM qa_receipts WHERE attempt=? ORDER BY id DESC LIMIT 20",(c["attempt"],)).fetchall()
    for row in records:
        receipt=_verified(row["record_json"],c["attempt"])
        # Do not silently attach a v2 record from a different registration or
        # restored database. Preserve historical v1 packet semantics.
        if receipt["schema"]==SCHEMA:
            try:scope=_attempt_binding(conn,c["attempt"],c["repo"])
            except ValueError:continue
            if receipt["registration"]!=scope:continue
        if receipt["base"]==c["base"] and receipt["head"]==c["head"]:
            result.append(receipt)
    return result


def _number(v,lo=0,hi=2**53-1):
    require(type(v) is int and lo<=v<=hi,"invalid QA measurement")
    return v


def _report_summary(r):
    """Only typed metadata, never raw native output, file content, or paths."""
    from .review_git import SHA
    kind=r["kind"];v=r["result"];status=v.get("status")
    require(status in ("pass","fail","incomplete"),"invalid report outcome")
    require(all(type(r[k]) is str and SHA.fullmatch(r[k]) for k in ("base","head")),"invalid checkpoint")
    s={k:r[k] for k in ("attempt","base","head","receipt_sha256","manifest_sha256","recorded_at")}
    sha256(r["manifest_sha256"]);_number(r["recorded_at"])
    s.update(kind=kind,status=status,supplemental=True)
    if kind=="security":
        source=v.get("source");coverage=v.get("coverage");count=_number(v.get("known_findings"));scanners=v.get("scanners")
        require(source=="local_native_scanners" and coverage in ("incomplete","complete") and isinstance(scanners,list) and len(scanners)==3,"invalid scanner summary")
        rows=[]
        for a in scanners:
            name=a["name"];state=a["status"];count_one=a["findings"]
            require(name in ("gitleaks","semgrep","osv-scanner") and state in ("pass","findings","not_verified"),"invalid scanner summary")
            require((count_one is None and state=="not_verified") or _number(count_one)>=0,"invalid scanner finding count")
            require(state!="pass" or count_one==0,"inconsistent scanner pass")
            require(state!="findings" or count_one>0,"inconsistent scanner findings")
            rows.append(dict(name=name,status=state,findings=count_one))
        require(len({a["name"] for a in rows})==3 and sum(a["findings"] or 0 for a in rows)==count,"inconsistent scanner coverage")
        require(coverage==("incomplete" if any(a["status"]=="not_verified" for a in rows) else "complete"),"inconsistent scanner coverage")
        require(status==("fail" if count else "incomplete" if coverage=="incomplete" else "pass"),"inconsistent scanner outcome")
        s.update(source=source,coverage=coverage,known_findings=count,scanners=rows,report_sha256=sha256(v["report_sha256"]))
    elif kind=="crash":
        require(v.get("source") in ("local","synthetic") and status in ("pass","fail") and v.get("observed")==status,"invalid compatibility result")
        s.update(source=v["source"],cells=_number(v["cells"],1,24),report_sha256=sha256(v["report_sha256"]))
        smoke=v.get("smoke");matrix=v.get("matrix")
        require(isinstance(smoke,list) and 2<=len(smoke)<=3 and isinstance(matrix,list) and len(matrix)==s["cells"],"missing compatibility cells")
        variants={};smoke_rows=[];matrix_rows=[];seen=set()
        for x in smoke:
            variant=x["variant"];sha=x["sha"];state=x["status"]
            require(variant in ("base","head","compatible") and variant not in variants and isinstance(sha,str) and SHA.fullmatch(sha) and state in ("pass","fail"),"invalid producer smoke check")
            variants[variant]=sha;smoke_rows.append(dict(variant=variant,sha=sha,status=state))
        require(variants.get("base")==r["base"] and variants.get("head")==r["head"],"inconsistent compatibility revisions")
        for x in matrix:
            ident=(_number(x["consumer"],1,4),x["producer_variant"],x["consumer_variant"]);consumer_sha=x["consumer_sha"];producer_sha=x["producer_sha"]
            count=_number(x["cases"],1,12);passed=_number(x["passed"],0,count);state=x["status"]
            require(ident not in seen and ident[1] in variants and ident[2] in ("base","head") and producer_sha==variants[ident[1]] and isinstance(consumer_sha,str) and SHA.fullmatch(consumer_sha) and state in ("pass","fail") and (state=="pass")== (passed==count),"invalid compatibility cell")
            seen.add(ident);matrix_rows.append(dict(consumer=ident[0],producer_variant=ident[1],consumer_variant=ident[2],producer_sha=producer_sha,consumer_sha=consumer_sha,cases=count,passed=passed,status=state))
        require(all((n,p,c) in seen for n,_,c in seen for p in variants),"incomplete compatibility matrix")
        require((status=="pass")==all(x["status"]=="pass" for x in smoke_rows+matrix_rows),"inconsistent compatibility outcome")
        s.update(matrix=matrix_rows,smoke=smoke_rows)
    elif kind=="browser":
        require(v.get("source")=="committed_static_browser_bundle","invalid browser source")
        n=_number(v.get("case_count"),1,6);s.update(source=v["source"],case_count=n)
        for side,sha in (("baseline",r["base"]),("candidate",r["head"])):
            container=v[side];cases=container["cases"]
            require(container["commit"]==sha and isinstance(cases,list) and len(cases)==n,"invalid browser matrix")
            rows=[]
            for row in cases:
                state=row["status"]
                require(row["browser"] in ("chromium","webkit") and row["theme"] in ("light","dark") and state in ("pass","fail","incomplete"),"invalid browser case")
                obj=dict(browser=row["browser"],theme=row["theme"],width=_number(row["width"],320,1920),height=_number(row["height"],320,1800),status=state)
                if state in ("pass","fail"):obj["screenshot_sha256"]=sha256(row["screenshot_sha256"])
                rows.append(obj)
            s[side]=rows
        require([(a['browser'],a['width'],a['height'],a['theme']) for a in s['baseline']]==[(a['browser'],a['width'],a['height'],a['theme']) for a in s['candidate']],"inconsistent browser matrix")
        if status=="pass":require(all(a["status"]=="pass" for a in s["candidate"]) and all(a["status"]!="incomplete" for a in s["baseline"]),"incomplete browser proof")
        if status=="fail":require(any(a["status"]=="fail" for a in s["candidate"]),"inconsistent browser failure")
    elif kind=="journey":
        # The caller validates the typed historical receipt from the original
        # exact committed bundle, without emitting raw locator/input values.
        require(v.get("source")=="committed_static_journey_bundle","invalid journey source")
        n=_number(v["case_count"],1,6)
        s.update(source=v["source"],case_count=n,scenario_id=v["scenario_id"],scenario_sha256=sha256(v["scenario_sha256"]))
        for side in ("baseline","candidate"):
            rows=[]
            for case in v[side]["cases"]:
                summary={k:case[k] for k in ("case_id","browser","width","height","theme","status")}
                summary["steps"]=[{k:step[k] for k in ("id","action","status","assertion","matched","failure_class") if k in step}
                                  for step in case["steps"]]
                if "screenshot_sha256" in case:summary["screenshot_sha256"]=sha256(case["screenshot_sha256"])
                rows.append(summary)
            require(len(rows)==n and v[side]["commit"]==r["base" if side=="baseline" else "head"],"invalid journey source matrix")
            s[side]=rows
    else:raise ValueError("unsupported project report kind")
    return s


def project_reports(conn,pid,token,head,kind):
    require(kind in ("crash","security","browser","journey"),"unsupported project report kind")
    scope=registration(conn,pid,token)
    # Read a bounded set only from the selected project. Never expose legacy
    # unbound or foreign-registration records, even as historical details.
    current=[];archive=[];unbound=0;invalid=0;foreign=0;more=False;gates={}
    if review_packet.existing(conn,"qa_receipts"):
        # Journey rows recheck committed source objects and bounded step
        # metadata on read; keep its projection window deliberately smaller.
        window=24 if kind=="journey" else READ_WINDOW
        rows=conn.execute("""SELECT r.id AS receipt_id,r.attempt,CASE WHEN length(r.record_json)<=524288 THEN r.record_json END AS record_json,
            a.checkpoint_sha AS actual_head,m.base_sha AS actual_base,a.status AS attempt_status,t.status AS task_status,
            (SELECT max(b.id) FROM mission_attempts b WHERE b.task_id=t.id) AS latest
            FROM qa_receipts r JOIN mission_attempts a ON a.id=r.attempt JOIN mission_tasks t ON t.id=a.task_id
            JOIN missions m ON m.id=t.mission_id WHERE m.project_id=? ORDER BY r.id DESC LIMIT ?""",(pid,window+1)).fetchall()
        more=len(rows)>window
        for row in rows[:window]:
            try:
                r=_verified(row["record_json"],row["attempt"])
                if r["kind"]!=kind:continue
                if r["schema"]!=SCHEMA:unbound+=1;continue
                if r["registration"]!=scope:foreign+=1;continue
                if kind=="journey":
                    from . import journey_gate
                    journey_gate.validate_receipt(conn,r,require_current=False)
                summary=_report_summary(r)
            except (ValueError,TypeError,KeyError,AttributeError,RecursionError):invalid+=1;continue
            same= r["head"]==row["actual_head"] and r["base"]==row["actual_base"]
            latest= row["latest"]==r["attempt"] and row["task_status"] in ("review","verified","failed") and row["attempt_status"] in ("review","verified","failed")
            is_current=bool(head and r["head"]==head and same and latest)
            if kind=="journey":
                summary["receipt_id"]=_number(row["receipt_id"],1)
                # A recorded pass is not the mandatory gate. Inspect only the
                # exact current attempt, and distinguish its bound receipt from
                # other observations of the same scenario/commit.
                summary["gate"]="historical" if not is_current else "supplemental"
                if is_current:
                    if r["attempt"] not in gates:gates[r["attempt"]]=journey_gate.for_attempt(conn,r["attempt"])
                    gate=gates[r["attempt"]];attachment=gate.get("attachment") or {}
                    if gate.get("required"):
                        if attachment.get("receipt_sha256")==r["receipt_sha256"] and attachment.get("receipt_id")==row["receipt_id"]:
                            summary["gate"]="bound_"+gate["status"]
                            summary["supplemental"]=False
                        else:summary["gate"]="unbound_required"
            if is_current:current.append(summary)
            else:archive.append(dict(summary,reason="checkpoint_changed" if not same else "superseded" if not latest else "other_revision"))
    checkpoints=conn.execute("""SELECT a.id AS attempt,a.checkpoint_sha AS head FROM mission_attempts a
        JOIN mission_tasks t ON t.id=a.task_id JOIN missions m ON m.id=t.mission_id
        WHERE m.project_id=? AND a.checkpoint_sha IS NOT NULL AND a.checkpoint_sha!='' AND a.status IN ('review','verified','failed')
        AND t.status IN ('review','verified','failed') AND a.id=(SELECT max(b.id) FROM mission_attempts b WHERE b.task_id=t.id)
        ORDER BY a.id DESC LIMIT 12""",(pid,)).fetchall()
    from .review_git import SHA
    checks=[dict(r) for r in checkpoints if type(r["head"]) is str and SHA.fullmatch(r["head"])]
    more=more or len(current)>REPORT_LIMIT or len(archive)>REPORT_LIMIT
    require(registration(conn,pid,token)==scope,"QA project registration changed")
    return dict(head=head,registration_digest=scope["registration_digest"],current=current[:REPORT_LIMIT],archive=archive[:REPORT_LIMIT],
                checkpoints=checks,history_truncated=more,excluded_unbound=unbound,excluded_registration=foreign,excluded_invalid=invalid,
                scope="committed_HEAD_only",supplemental=True,release_authorized=False)

def new_output(path):
    p=Path(path).absolute()
    require(p.parent.is_dir() and not p.exists() and not p.is_symlink(),"choose a new output directory")
    p.mkdir(mode=0o700)
    return p


def write_json(path, data):
    with open(path,"xb") as f: f.write(canonical(data)+b"\n")
    return digest(path.read_bytes())
