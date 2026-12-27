"""One exact-attempt local evidence gate. Imported JSON is not authenticated execution."""
import sqlite3
import time
from pathlib import Path
from . import mission
from .review_git import commit, diff, git, readiness, require, SHA256, trees
from .review_reports import KINDS, canonical, digest, load, read, summarize

REQUIREMENT_KINDS=(*KINDS,"journey")


def context(conn, aid):
    require(type(aid) is int and 0 < aid < 2**63, "positive attempt ID required")
    r = conn.execute("""SELECT a.id AS attempt,a.checkpoint_sha AS head,a.status AS attempt_status,
        t.id AS task,t.checks_json,t.status AS task_status,m.id AS mission,m.base_sha AS base,p.path AS repo,
        (SELECT max(b.id) FROM mission_attempts b WHERE b.task_id=t.id) AS latest
        FROM mission_attempts a JOIN mission_tasks t ON t.id=a.task_id JOIN missions m ON m.id=t.mission_id
        JOIN projects p ON p.id=m.project_id WHERE a.id=?""",(aid,)).fetchone()
    require(r is not None, "unknown attempt")
    c=dict(r)
    require(c["repo"] and Path(c["repo"]).is_absolute() and Path(c["repo"]).is_dir(), "registered project is unavailable")
    commit(c["repo"], c["base"])
    commit(c["repo"], c["head"])
    git(c["repo"], "merge-base","--is-ancestor",c["base"],c["head"])
    return c


def add_note(conn,aid,*,head,path,blob,line,message):
    """Local only. An annotation is never guessed onto a newer revision or line."""
    c=context(conn,aid)
    require(c["latest"]==aid and c["head"]==head, "stale review selection")
    require(isinstance(path,str) and len(path)<=1024, "invalid note path")
    require(isinstance(message,str) and 0<len(message.strip())<=500 and all(ch.isprintable() for ch in message), "plain text note required (1..500 chars)")
    obj=trees(c["repo"],head).get(path)
    require(obj and obj[0] in ("100644","100755") and obj[2]==blob, "stale blob anchor")
    body=git(c["repo"],"cat-file","blob",blob)
    require(b"\0" not in body and type(line) is int and 1<=line<=len(body.splitlines()), "invalid line anchor")
    with conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS review_notes(id INTEGER PRIMARY KEY,
            attempt INTEGER NOT NULL REFERENCES mission_attempts(id) ON DELETE CASCADE,
            checkpoint TEXT NOT NULL, file TEXT NOT NULL, blob TEXT NOT NULL,
            line INTEGER NOT NULL, note TEXT NOT NULL)""")
        return conn.execute("INSERT INTO review_notes(attempt,checkpoint,file,blob,line,note) VALUES(?,?,?,?,?,?)",
                (aid,head,path,blob,line,message.strip())).lastrowid


def notes(conn,aid,head):
    if not existing(conn,"review_notes"): return []
    return [dict(row) for row in conn.execute(
        "SELECT file,blob,line,note FROM review_notes WHERE attempt=? AND checkpoint=? ORDER BY id",(aid,head))]


def existing(conn,name):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(name,)).fetchone()


def declare(conn, aid, kinds, *, journey_manifest=None, journey_sha256=None):
    from . import journey_gate
    c=context(conn,aid)
    require(c["latest"]==aid, "superseded attempt")
    require(len(kinds)==len(set(kinds)) and set(kinds)<=set(REQUIREMENT_KINDS), "unknown or duplicate evidence kind")
    typed=journey_gate.KIND in kinds
    require(typed==(journey_manifest is not None and journey_sha256 is not None)
            and (typed or journey_manifest is None and journey_sha256 is None),"Review exact journey manifest and SHA-256 for journey requirements only")
    if typed:
        c,_,expected=journey_gate.approved(conn,c,journey_manifest,journey_sha256)
        value=canonical(dict(schema=journey_gate.POLICY_SCHEMA,kinds=sorted(kinds),journey=expected)).decode()
        journey_gate.decode_policy(value)
    else:value=canonical(sorted(kinds)).decode()
    with conn:
        # Legacy policies keep the existing storage bytes. The typed policy
        # and inherited requirement are checked under an immediate writer.
        if not conn.in_transaction:conn.execute("BEGIN IMMEDIATE")
        now=context(conn,aid)
        require(now["latest"]==aid and now["head"]==c["head"] and now["base"]==c["base"],"Review checkpoint changed")
        if typed:
            from . import qa_receipts
            qa_receipts.ensure_current(conn,c)
        prior_scenarios=journey_gate.task_scenarios(conn,c["task"])
        require(typed or not prior_scenarios,"Retry must explicitly redeclare the required journey")
        require(not typed or not prior_scenarios or prior_scenarios=={expected["scenario_sha256"]},
                "Retry must preserve the reviewed journey scenario; use a new task for a different scenario")
        conn.execute("""CREATE TABLE IF NOT EXISTS review_policies(
            attempt INTEGER PRIMARY KEY REFERENCES mission_attempts(id) ON DELETE CASCADE,
            head TEXT NOT NULL, requirements TEXT NOT NULL)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS review_attachments(
            attempt INTEGER REFERENCES review_policies(attempt) ON DELETE CASCADE,
            kind TEXT NOT NULL, report TEXT NOT NULL, PRIMARY KEY(attempt,kind))""")
        old=conn.execute("SELECT head,requirements FROM review_policies WHERE attempt=?",(aid,)).fetchone()
        if old:
            require(old["head"]==c["head"] and old["requirements"]==value, "requirements already pinned; use a new attempt")
        else:
            require(not typed or now["task_status"]=="review" and now["attempt_status"]=="review",
                    "Declare the journey on the current review checkpoint before native verification")
            conn.execute("INSERT INTO review_policies VALUES(?,?,?)",(aid,c["head"],value))


def policy_record(conn,c):
    from . import journey_gate
    if not existing(conn,"review_policies"): return None
    r=conn.execute("SELECT * FROM review_policies WHERE attempt=?",(c["attempt"],)).fetchone()
    if not r: return None
    require(r["head"]==c["head"], "stale review policy")
    return journey_gate.decode_policy(r["requirements"])


def policy(conn,c):
    record=policy_record(conn,c)
    return record["kinds"] if isinstance(record,dict) else record


def bind(conn,c,kind,normalized,origin):
    require(kind in KINDS,"Journey requires the trusted local QA receipt binding")
    require(c["latest"]==c["attempt"] and kind in (policy(conn,c) or []), "stale attempt or undeclared artifact")
    if normalized.get("source")=="synthetic": origin="fixture"
    record=dict(normalized,origin=origin,checkpoint=c["head"],recorded_at=int(time.time()),validator_version=1)
    with conn:
        # Keep the first association immutable; never overwrite a failed report with a good one.
        try:
            conn.execute("INSERT INTO review_attachments VALUES(?,?,?)",(c["attempt"],kind,canonical(record).decode()))
        except sqlite3.IntegrityError:
            raise ValueError("artifact already bound; use a new attempt") from None
    return record


def import_report(conn,aid,kind,path,expected,checkpoint,fixture=False,**options):
    c=context(conn,aid)
    require(checkpoint==c["head"], "declared checkpoint does not match attempt")
    normalized=summarize(kind,read(path),expected,c,**options)
    return bind(conn,c,kind,normalized,"fixture" if fixture else "operator_import")


def collect(conn, aid, kind, *, allow_execute=False, manifest=None, osv_db=None, document=None):
    """Only these approved local runners can create local execution provenance."""
    require(allow_execute is True, "explicit permission for reviewed tools and trusted code required")
    c=context(conn,aid)
    require(c["latest"]==aid and kind in (policy(conn,c) or []), "stale attempt or undeclared artifact")
    if kind=="visual":
        from .review_visual import capture
        return bind(conn,c,kind,capture(c,manifest,document),"local_runner")
    if kind=="security":
        from .security_gate import run_security_gate
        r=run_security_gate(c["repo"],c["head"],allow_execute=True,osv_db=osv_db)
    elif kind=="crash":
        from .crash_lab import run_manifest
        require(manifest,"reviewed local manifest required")
        r=run_manifest(manifest,allow_execute=True)
    else:
        raise ValueError("unknown tool")
    raw=canonical(r)
    normalized=summarize(kind,raw,digest(raw),c)
    return bind(conn,c,kind,normalized,"local_runner")


def packet(conn, aid):
    c=context(conn,aid)
    plan=load(c["checks_json"].encode())
    e=conn.execute("SELECT * FROM mission_evidence WHERE attempt_id=?",(aid,)).fetchone()
    tests=dict(status="unknown",source="local_mission_ledger", recorded_at=None, runner_versions=[], declared=len(plan), plan_sha256=digest(canonical(plan)), runs=[])
    if e:
        require(e["sha"]==c["head"], "stale test evidence")
        runs=mission._proof_rows(plan,load(e["results_json"].encode()),bool(e["passed"]))
        require(all(SHA256.fullmatch(r.get("output_sha256","")) for r in runs), "missing test output digest")
        tests.update(status="pass" if e["passed"] else "fail",recorded_at=int(e["created_at"]),runner_versions=sorted({r.get("tool_version","not recorded") for r in runs}),runs=[dict(
            command_sha256=digest(canonical(r["argv"])), version=r.get("tool_version","not recorded"), output_sha256=r["output_sha256"],
            exit_code=r["exit_code"],timed_out=r["timed_out"],output_truncated=r.get("output_truncated",False))
            for r in runs])
    from . import journey_gate
    requirements=policy(conn,c)
    journey=journey_gate.state(conn,c)
    attach={}
    if requirements is not None:
        for row in conn.execute("SELECT kind,report FROM review_attachments WHERE attempt=?",(aid,)):
            if row["kind"]==journey_gate.KIND:continue  # validate exact receipt separately
            a=load(row["report"].encode())
            require(a.get("checkpoint")==c["head"] and a["kind"]==row["kind"] in requirements, "stale/mismatched artifact")
            attach[row["kind"]]=a
    reasons=[]
    if requirements is None: reasons.append("No pinned evidence policy.")
    if journey["required"]:
        requirements=sorted(set((requirements or [])+[journey_gate.KIND]))
        if journey["attachment"] is not None:attach[journey_gate.KIND]=journey["attachment"]
        if journey["status"]!="pass":reasons.append(journey["reason"])
    if c["latest"]!=aid: reasons.append("Superseded attempt.")
    if tests["status"]!="pass": reasons.append("Declared test proof is not green.")
    if c["attempt_status"]!="verified" or c["task_status"]!="verified": reasons.append("Attempt not verified by the local checker.")
    for kind in requirements or []:
        a=attach.get(kind)
        if not a: reasons.append(kind+": no artifact")
        elif a["origin"]!="local_runner": reasons.append(kind+": "+a["origin"]+" is not a locally witnessed run")
        elif a["observed"]!="pass": reasons.append(kind+": "+a["observed"])
    failed=tests["status"]=="fail" or any(a["observed"]=="fail" for a in attach.values())
    body=dict(schema="agenthq.review/1", mission=c["mission"],task=c["task"],attempt=aid,
              base=c["base"],head=c["head"],historical=c["latest"]!=aid,required=requirements,tests=tests,artifacts=attach,
              verdict="fail" if failed else "incomplete" if reasons else "pass",reasons=reasons,
              readiness=readiness(c["repo"],c["head"]),change=diff(c["repo"],c["base"],c["head"]))
    if journey["required"]:
        body["journey_gate"]={k:v for k,v in journey.items() if k!="attachment"}
    from .qa_receipts import attached
    try:qa=attached(conn,c)
    except ValueError:
        if not journey["required"]:raise
        qa=[]
        body["reasons"].append("QA receipt integrity unavailable.")
        if body["verdict"]=="pass":body["verdict"]="incomplete"
    if qa: body["qa_receipts"]=qa
    return dict(body,packet_sha256=digest(canonical(body)))


def recheck(conn,aid,path,repo=None):
    submitted=load(read(path))
    expected=packet(conn,aid)
    require(canonical(submitted)==canonical(expected), "bundle differs from current trusted mission ledger")
    if repo is not None:
        require(readiness(repo,expected["head"])==expected["readiness"] and
                diff(repo,expected["base"],expected["head"])==expected["change"],
                "checkout does not reproduce the Git evidence")
    return expected["verdict"]
