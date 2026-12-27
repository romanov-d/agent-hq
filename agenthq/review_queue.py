"""Operator-reviewed recommendations and human gates; no model, merge or push."""
import re
import time
from . import core, mission, review_packet
from .project_picker import require_scope
from .review_reports import canonical, digest

SHA = re.compile(r"[a-f0-9]{64}")


def text(value, limit, required=True):
    if (not isinstance(value, str) or len(value) > limit or "\0" in value or
            required and not value.strip()):
        raise ValueError("invalid review text")
    return value.strip()


def _has(conn, table):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is not None


def _context(conn, aid):
    if type(aid) is not int or not 0 < aid < 2**63:
        raise ValueError("invalid attempt")
    r = conn.execute("""SELECT a.id AS attempt,a.owner,a.checkpoint_sha AS head,a.status AS attempt_status,
        t.id AS task,t.title,t.checks_json,t.max_attempts,t.status,m.id AS mission,p.id AS project,
        p.scope_token AS project_token,(SELECT max(id) FROM mission_attempts WHERE task_id=t.id) AS latest,
        (SELECT count(*) FROM mission_attempts WHERE task_id=t.id) AS tries
        FROM mission_attempts a JOIN mission_tasks t ON t.id=a.task_id
        JOIN missions m ON m.id=t.mission_id JOIN projects p ON p.id=m.project_id WHERE a.id=?""",(aid,)).fetchone()
    if not r:
        raise ValueError("unknown attempt")
    c = dict(r)
    if c["latest"] != aid or not c["head"] or c["status"] not in ("review", "verified", "failed"):
        raise ValueError("select the current checkpoint review")
    return c


def _scope(conn, project, token, aid):
    require_scope(conn, project, token)
    c = _context(conn, aid)
    if c["project"] != project or c["project_token"] != token:
        raise ValueError("attempt belongs to another project")
    return c


def _state(conn, c):
    data = {"context": c, "proof": None, "policy": None, "attachments": []}
    r = conn.execute("SELECT sha,passed,created_at,results_json FROM mission_evidence WHERE attempt_id=?", (c["attempt"],)).fetchone()
    if r:
        data["proof"] = dict(r)
    if _has(conn,"review_policies"):
        r = conn.execute("SELECT * FROM review_policies WHERE attempt=?", (c["attempt"],)).fetchone()
        if r:
            data["policy"] = dict(r)
    if _has(conn,"review_attachments"):
        data["attachments"] = [dict(r) for r in conn.execute(
            "SELECT kind,report FROM review_attachments WHERE attempt=? ORDER BY kind",(c["attempt"],))]
    from . import journey_gate
    if journey_gate.required_for_task(conn,c["task"]):
        # Only typed policies get the extra exact referenced receipt integrity
        # and current registration state; preserve legacy decision digests.
        data["journey_gate"]=journey_gate.for_attempt(conn,c["attempt"])
    return digest(canonical(data))


def _records(conn, c, state):
    if not _has(conn,"review_gate_decisions"):
        return []
    return [dict(r) for r in conn.execute("""SELECT role,actor,decision,comment,packet,recorded_at
        FROM review_gate_decisions WHERE attempt_id=? AND project_token=? AND state_digest=? ORDER BY role""",
        (c["attempt"],c["project_token"],state))]


def acceptance(conn, attempt_id):
    """Metadata-only current human decision, never equated to proof, merge or identity verification."""
    try:
        c = _context(conn, attempt_id)
        state = _state(conn,c)
        row = next((r for r in _records(conn,c,state) if r["role"]=="human"),None)
        if not row:
            return "unknown"
        if row["decision"]=="changes":
            return "changes"
        from . import journey_gate
        journey=journey_gate.for_attempt(conn,attempt_id)
        if journey["required"] and journey["status"]!="pass":return "unknown"
        return "accepted" if c["status"]=="verified" and mission.get_task(conn,c["task"])["proof_current"] else "unknown"
    except ValueError:
        return "unknown"


def queue(conn, project, token):
    require_scope(conn, project, token)
    items=[]
    for r in conn.execute("""SELECT a.id FROM mission_attempts a JOIN mission_tasks t ON t.id=a.task_id
        JOIN missions m ON m.id=t.mission_id WHERE m.project_id=? AND a.checkpoint_sha!=''
        AND t.status IN ('review','verified','failed')
        AND a.id=(SELECT max(id) FROM mission_attempts WHERE task_id=t.id)
        ORDER BY a.id DESC LIMIT 100""",(project,)):
        c = _context(conn,r[0])
        items.append(dict({k:c[k] for k in ("attempt","task","title","owner","head","status")},
                          acceptance=acceptance(conn,r[0])))
    return {"items":items, "merge_performed":False}


def inspect(conn, project, token, aid):
    c = _scope(conn,project,token,aid)
    state = _state(conn,c)
    packet = review_packet.packet(conn,aid)
    if _state(conn,_scope(conn,project,token,aid)) != state:
        raise ValueError("review changed while inspected")
    return {"attempt":aid,"task":c["task"],"title":c["title"],"owner":c["owner"],"head":c["head"],
            "state_digest":state,"packet_sha256":packet["packet_sha256"],"packet_verdict":packet["verdict"],
            "reasons":packet["reasons"],"decisions":_records(conn,c,state),"acceptance":acceptance(conn,aid),
            "merge_performed":False,"identity":"local operator labels; not authenticated reviewer identities"}


def decide(conn, project, token, aid, role, actor, decision, comment, packet_sha, state_digest, approved):
    with mission._write(conn):
        decide_in_transaction(conn, project, token, aid, role, actor, decision, comment, packet_sha, state_digest, approved)
    return inspect(conn,project,token,aid)


def decide_in_transaction(conn, project, token, aid, role, actor, decision, comment, packet_sha, state_digest, approved):
    """A fixed gate decision under a caller-owned write lock. Does not run or merge anything."""
    if not conn.in_transaction:
        raise ValueError("Caller-owned transaction required")
    if type(approved) is not bool or not approved or role not in ("reviewer","human") or decision not in ("accept","changes"):
        raise ValueError("explicit reviewed decision required")
    actor, comment = text(actor,128),text(comment,2048)
    detail = inspect(conn,project,token,aid)
    if packet_sha!=detail["packet_sha256"] or state_digest!=detail["state_digest"]:
        raise ValueError("review packet changed; inspect it again")
    c = _scope(conn,project,token,aid)
    if _state(conn,c)!=state_digest:
        raise ValueError("review context changed; inspect again")
    rows = _records(conn,c,state_digest)
    by_role = {r["role"]:r for r in rows}
    if role in by_role:
        raise ValueError("decision already recorded for this immutable evidence context")
    if actor.casefold()==c["owner"].strip().casefold():
        raise ValueError("checkpoint author cannot review or accept own work")
    if role=="human":
        recommendation=by_role.get("reviewer")
        if not recommendation or recommendation["actor"].casefold()==actor.casefold():
            raise ValueError("separate reviewer recommendation and human operator required")
        if (decision=="accept" and (recommendation["decision"]!="accept" or
                detail["packet_verdict"]!="pass" or recommendation["packet"]!=packet_sha)):
            raise ValueError("acceptance requires green exact-checkpoint proof and reviewer recommendation")
    conn.execute("""CREATE TABLE IF NOT EXISTS review_gate_decisions(
        attempt_id INTEGER NOT NULL REFERENCES mission_attempts(id) ON DELETE CASCADE,
        project_token TEXT NOT NULL,state_digest TEXT NOT NULL,packet TEXT NOT NULL,
        role TEXT NOT NULL,actor TEXT NOT NULL,decision TEXT NOT NULL,comment TEXT NOT NULL,
        recorded_at REAL NOT NULL,PRIMARY KEY(attempt_id,project_token,state_digest,role))""")
    conn.execute("INSERT INTO review_gate_decisions VALUES(?,?,?,?,?,?,?,?,?)",
                 (aid,token,state_digest,packet_sha,role,actor,decision,comment,time.time()))
    mission._event(conn,c["mission"],c["task"],aid,"review_decision",role=role,decision=decision)


def repair(conn, project, token, aid, state_digest, approved):
    if approved is not True:
        raise ValueError("explicit repair approval required")
    with mission._write(conn):
        c = _scope(conn,project,token,aid)
        state = _state(conn,c)
        if state!=state_digest or acceptance(conn,aid)!="changes":
            raise ValueError("current human changes decision required")
        if c["tries"]>=c["max_attempts"]:
            raise ValueError("attempt budget exhausted")
        # A previously started downstream task may already depend on this proof.
        # Do not silently invalidate that work: require an integration plan.
        downstream=conn.execute("""WITH RECURSIVE d(id) AS (
            SELECT task_id FROM mission_dependencies WHERE requires_id=? UNION
            SELECT x.task_id FROM mission_dependencies x JOIN d ON x.requires_id=d.id)
            SELECT 1 FROM d JOIN mission_tasks t ON t.id=d.id
            WHERE EXISTS(SELECT 1 FROM mission_attempts a WHERE a.task_id=t.id) LIMIT 1""",(c["task"],)).fetchone()
        if downstream:
            raise ValueError("dependent work already attempted; plan its repair separately")
        conn.execute("UPDATE mission_tasks SET status='queued' WHERE id=?",(c["task"],))
        mission._event(conn,c["mission"],c["task"],aid,"repair_requested",sha=c["head"])
    return {"task":c["task"],"previous_attempt":aid,"checkpoint":c["head"],"status":"queued","merge_performed":False}
