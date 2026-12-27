"""Typed composite browser journey gate over existing review and QA ledgers.

Only the trusted local collect path binds a receipt. A native test result,
optional matrix receipt or imported report is never a journey attachment.
"""
import sqlite3
import time
from . import mission
from .review_git import require
from .review_reports import canonical, digest, keys, load, sha256

KIND="journey"
POLICY_SCHEMA="agenthq.review.policy/2"
MANIFEST_SCHEMA="agenthq.qa.journey-run/1"
SOURCE="committed_static_journey_bundle"


def _existing(conn,table):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone()


def _registration(conn,c):
    from . import qa_receipts
    if "qa_scope" not in c:c=qa_receipts.context(conn,c["attempt"])
    scope=c["qa_scope"]
    row=conn.execute("SELECT scope_token FROM projects WHERE id=?",(scope["project_id"],)).fetchone()
    require(row is not None and mission._attestation_binding_current(conn,c["mission"],scope["project_id"],row[0]),
            "Journey requires the mission's immutable project registration")
    return c,scope


def approved(conn,c,path,expected):
    """Reviewed outer scope plus validated portable scenario; no execution."""
    from . import qa_plan, qa_journey, qa_receipts
    c,scope=_registration(conn,c)
    require(c["latest"]==c["attempt"],"Superseded journey attempt")
    spec,_=qa_plan.approved(path,expected)
    keys(spec,("schema","base","head","project_id","registration_digest","journey"))
    require(spec["schema"]==MANIFEST_SCHEMA and spec["base"]==c["base"] and spec["head"]==c["head"]
            and type(spec["project_id"]) is int and spec["project_id"]==scope["project_id"]
            and spec["registration_digest"]==scope["registration_digest"],"Journey manifest does not match exact selected checkpoint and registration")
    inner=spec["journey"];qa_journey.validate(inner)
    expected_policy=dict(manifest_sha256=sha256(expected),scenario_sha256=qa_journey.scenario_digest(inner),
                         scenario_id=inner["scenario_id"],base=c["base"],head=c["head"],registration=scope,
                         matrix=[{k:case[k] for k in ("browser","width","height","theme")} for case in inner["matrix"]],
                         steps=[{k:step[k] for k in ("id","action","assertion") if k in step} for step in inner["steps"]],
                         files_sha256=digest(canonical(inner["files"])),entry_sha256=digest(inner["entry"].encode()))
    qa_receipts.ensure_current(conn,c)
    return c,inner,expected_policy


def decode_policy(raw):
    """Preserve old array policies; new typed object has an exact schema."""
    from .review_reports import KINDS
    v=load(raw.encode()) if isinstance(raw,str) else raw
    if isinstance(v,list):
        require(all(type(k) is str and k in KINDS for k in v) and len(v)==len(set(v)),"Invalid legacy evidence policy")
        return v
    keys(v,("schema","kinds","journey"))
    require(v["schema"]==POLICY_SCHEMA and isinstance(v["kinds"],list)
            and all(type(k) is str and k in (*KINDS,KIND) for k in v["kinds"])
            and v["kinds"]==sorted(set(v["kinds"])) and KIND in v["kinds"],"Invalid typed journey policy")
    j=v["journey"]
    keys(j,("manifest_sha256","scenario_sha256","scenario_id","base","head","registration","matrix","steps","files_sha256","entry_sha256"))
    from .review_git import SHA
    require(all(type(j[k]) is str and SHA.fullmatch(j[k]) for k in ("base","head")),"Invalid journey source")
    sha256(j["manifest_sha256"]);sha256(j["scenario_sha256"]);sha256(j["files_sha256"]);sha256(j["entry_sha256"])
    require(type(j["scenario_id"]) is str and 0<len(j["scenario_id"])<=100,"Invalid scenario identifier")
    reg=j["registration"];keys(reg,("project_id","registration_digest","checkout_digest"))
    require(type(reg["project_id"]) is int and reg["project_id"]>0,"Invalid journey project")
    sha256(reg["registration_digest"]);sha256(reg["checkout_digest"])
    require(isinstance(j["matrix"],list) and 1<=len(j["matrix"])<=2 and isinstance(j["steps"],list)
            and 1<=len(j["steps"])<=8,"Invalid journey coverage")
    ids=set();actions=set()
    for step in j["steps"]:
        keys(step,("id","action"),("assertion",))
        require(type(step["id"]) is str and 0<len(step["id"])<=64 and step["id"] not in ids
                and step["action"] in ("click","fill","press","expect"),"Invalid journey step identity")
        require((step["action"]=="expect" and step.get("assertion") in ("text","value","visible","checked","focused"))
                or (step["action"]!="expect" and "assertion" not in step),"Invalid journey assertion")
        ids.add(step["id"]);actions.add(step["action"])
    require("expect" in actions and actions.intersection(("click","fill","press")),"Missing journey assertion or interaction")
    for item in j["matrix"]:
        keys(item,("browser","width","height","theme"))
        require(item["browser"] in ("chromium","webkit") and item["theme"] in ("light","dark")
                and type(item["width"]) is int and 320<=item["width"]<=1920
                and type(item["height"]) is int and 320<=item["height"]<=1800,"Invalid journey case")
    return v


def task_scenarios(conn,task):
    """A retry cannot downgrade or silently replace a required scenario."""
    if not _existing(conn,"review_policies"):return set()
    rows=conn.execute("""SELECT rp.requirements FROM review_policies rp
                        JOIN mission_attempts a ON a.id=rp.attempt WHERE a.task_id=?""",(task,))
    return {p["journey"]["scenario_sha256"] for row in rows
            for p in (decode_policy(row["requirements"]),) if isinstance(p,dict)}


def required_for_task(conn,task):
    return bool(task_scenarios(conn,task))


def validate_receipt(conn,receipt,*,require_current=False):
    """Typed same-registration historical receipt reader; no grant of authority."""
    from . import qa_receipts, qa_journey
    require(isinstance(receipt,dict) and type(receipt.get("attempt")) is int,"Invalid journey receipt")
    validated=qa_receipts._verified(canonical(receipt).decode(),receipt["attempt"])
    require(validated["schema"]==qa_receipts.SCHEMA and validated["kind"]==KIND,"Exact v2 journey receipt required")
    require(qa_receipts.lookup_digest(conn,validated["attempt"],validated["receipt_sha256"])==validated,
            "Journey receipt is not the recorded local evidence")
    c,scope=_registration(conn,qa_receipts.context(conn,validated["attempt"]))
    require(validated["registration"]==scope and validated["base"]==c["base"]
            and validated["head"]==c["head"],"Journey receipt source or registration changed")
    if require_current:
        require(c["latest"]==c["attempt"],"Superseded journey receipt")
    sha256(validated["manifest_sha256"])
    qa_journey.validate_recorded_result(c,validated["result"])
    require(validated["result"]["source"]==SOURCE,"Invalid journey runner source")
    current,ending=_registration(conn,qa_receipts.context(conn,validated["attempt"]))
    require(ending==scope and current["base"]==c["base"] and current["head"]==c["head"]
            and (not require_current or current["latest"]==current["attempt"]),"Journey receipt scope changed during validation")
    return validated


def _match(receipt,policy):
    j=policy["journey"];r=receipt["result"]
    require(receipt["manifest_sha256"]==j["manifest_sha256"] and r["scenario_sha256"]==j["scenario_sha256"]
            and r["scenario_id"]==j["scenario_id"] and receipt["registration"]==j["registration"]
            and receipt["base"]==j["base"] and receipt["head"]==j["head"],"Journey receipt does not match reviewed policy")
    for side in ("baseline","candidate"):
        cases=r[side]["cases"]
        require([{k:x[k] for k in ("browser","width","height","theme")} for x in cases]==j["matrix"]
                and all([{k:x[k] for k in ("id","action","assertion") if k in x} for x in case["steps"]]==j["steps"] for case in cases)
                and digest(canonical([f["path"] for f in r[side]["files"]]))==j["files_sha256"]
                and digest(r["entry"].encode())==j["entry_sha256"],"Journey receipt omits required case, step or source file")


def preflight(conn,c,expected):
    from . import review_packet
    policy=review_packet.policy_record(conn,c)
    require(isinstance(policy,dict) and policy["journey"]==expected,"Declare the exact reviewed journey requirement first")
    require(not conn.execute("SELECT 1 FROM review_attachments WHERE attempt=? AND kind=?",(c["attempt"],KIND)).fetchone(),
            "Journey gate already has an immutable receipt; use a new attempt")
    return policy


def _attachment(receipt,receipt_id,policy,recorded_at):
    # The receipt is the one evidence record. This contains only the binding.
    result=receipt["result"]
    return dict(kind=KIND,observed=result["status"],origin="local_runner",checkpoint=receipt["head"],
                recorded_at=recorded_at,validator_version=1,report_sha256=receipt["receipt_sha256"],
                receipt_id=receipt_id,receipt_sha256=receipt["receipt_sha256"],
                policy_sha256=digest(canonical(policy)),scenario_sha256=result["scenario_sha256"])


def bind(conn,c,receipt_id,expected):
    """Internal same-invocation collect path only; no import/attach CLI."""
    from . import qa_receipts
    require(conn.in_transaction,"Journey binding requires caller-owned transaction")
    current=qa_receipts.ensure_current(conn,c)
    policy=preflight(conn,current,expected)
    receipt=validate_receipt(conn,qa_receipts.lookup(conn,c["attempt"],receipt_id),require_current=True)
    _match(receipt,policy)
    record=_attachment(receipt,receipt_id,policy,int(time.time()))
    try:
        conn.execute("INSERT INTO review_attachments VALUES(?,?,?)",(c["attempt"],KIND,canonical(record).decode()))
    except sqlite3.IntegrityError:
        raise ValueError("Journey gate already bound; use a new attempt") from None
    return record


def state(conn,c):
    """Fail closed on missing/corrupt/stale policy or referenced receipt."""
    from . import qa_receipts, review_packet
    if not required_for_task(conn,c["task"]):return {"required":False}
    result=dict(required=True,status="incomplete",reason="Journey requires exact current-attempt declaration",attachment=None)
    try:
        policy=review_packet.policy_record(conn,c)
        if not isinstance(policy,dict):return result
        result["policy_sha256"]=digest(canonical(policy))
        current,scope=_registration(conn,qa_receipts.context(conn,c["attempt"]))
        require(current["latest"]==current["attempt"] and current["head"]==policy["journey"]["head"]
                and current["base"]==policy["journey"]["base"] and scope==policy["journey"]["registration"],
                "Journey gate source or registration changed")
        row=conn.execute("SELECT report FROM review_attachments WHERE attempt=? AND kind=?",(c["attempt"],KIND)).fetchone()
        result["reason"]="No bound local journey receipt"
        if row is None:return result
        record=load(row["report"].encode())
        receipt=validate_receipt(conn,qa_receipts.lookup(conn,c["attempt"],record["receipt_id"]),require_current=True)
        _match(receipt,policy)
        require(type(record["recorded_at"]) is int and record["recorded_at"]>=0
                and record==_attachment(receipt,record["receipt_id"],policy,record["recorded_at"]),
                "Journey attachment does not reproduce exact receipt")
        result.update(status=record["observed"],reason="Bound local journey "+record["observed"],attachment=record)
    except (ValueError,TypeError,KeyError,AttributeError,OSError,RuntimeError,sqlite3.Error):
        result.update(status="incomplete",reason="Journey evidence integrity, current scope or source unavailable",attachment=None)
    return result


def for_attempt(conn,aid):
    """No additional Git reads for legacy tasks without typed requirements."""
    row=conn.execute("SELECT task_id FROM mission_attempts WHERE id=?",(aid,)).fetchone()
    require(row is not None,"Unknown journey attempt")
    if not required_for_task(conn,row[0]):return {"required":False}
    from . import review_packet
    try:return state(conn,review_packet.context(conn,aid))
    except (ValueError,TypeError,KeyError,OSError,RuntimeError,sqlite3.Error):
        return {"required":True,"status":"incomplete","reason":"Journey current source unavailable","attachment":None}


def require_release(conn,aid):
    result=for_attempt(conn,aid)
    if not result["required"]:return None
    require(result["status"]=="pass","Required journey proof not current or green")
    return digest(canonical(result))


def required_candidate_targets(conn,pid,sha):
    """Do not permit an explicit release manifest to omit a known required task
    at its exact candidate SHA, including a superseded checkpoint of that task."""
    if not _existing(conn,"review_policies"):return []
    rows=conn.execute("""SELECT DISTINCT t.id AS task,
                (SELECT max(last.id) FROM mission_attempts last WHERE last.task_id=t.id) AS latest
                FROM mission_tasks t JOIN missions m ON m.id=t.mission_id
                JOIN mission_attempts a ON a.task_id=t.id
                WHERE m.project_id=? AND a.checkpoint_sha=?""",(pid,sha))
    answer=[]
    for row in rows:
        if required_for_task(conn,row["task"]):
            current=conn.execute("SELECT checkpoint_sha FROM mission_attempts WHERE id=?",(row["latest"],)).fetchone()
            require(current is not None and current["checkpoint_sha"]==sha,"Required journey candidate is superseded")
            answer.append((row["task"],row["latest"]))
    return answer
