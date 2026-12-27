"""Portable session metadata and revision-fenced task edits. No transcripts or network."""
import re
from datetime import datetime

FORMAT = "agent-hq/session-ledger@1"
MARKER = "workbench/1"
LIMIT = 100
_ID = re.compile(r"[a-z0-9][a-z0-9_.-]{0,62}\Z")
_KEY = re.compile(r"[0-9a-f]{32}\Z")
_COLUMNS = "provider,record_key,started_at,ended_at,workstream,archived"


class Conflict(ValueError):
    pass


def migrate(conn):
    def ready():
        return conn.execute("SELECT 1 FROM meta WHERE key=?", (MARKER,)).fetchone()
    if ready():
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        if not ready():
            for sql in (
                "ALTER TABLE tasks ADD COLUMN revision INTEGER NOT NULL DEFAULT 0",
                "ALTER TABLE tasks ADD COLUMN tags TEXT NOT NULL DEFAULT ''",
                """CREATE TRIGGER workbench_task_change AFTER UPDATE ON tasks
                   WHEN NEW.revision=OLD.revision BEGIN
                   UPDATE tasks SET revision=OLD.revision+1 WHERE id=NEW.id; END""",
                "ALTER TABLE sessions ADD COLUMN record_key TEXT",
                "ALTER TABLE sessions ADD COLUMN workstream TEXT NOT NULL DEFAULT ''",
                "ALTER TABLE sessions ADD COLUMN archived INTEGER NOT NULL DEFAULT 0",
                "ALTER TABLE sessions ADD COLUMN imported INTEGER NOT NULL DEFAULT 0",
                "UPDATE sessions SET record_key=lower(hex(randomblob(16)))",
                "CREATE UNIQUE INDEX workbench_session_key ON sessions(provider,record_key)",
                """CREATE TRIGGER workbench_session_key_insert AFTER INSERT ON sessions
                   WHEN NEW.record_key IS NULL BEGIN UPDATE sessions SET record_key=lower(hex(randomblob(16)))
                   WHERE id=NEW.id; END""",
            ):
                conn.execute(sql)
            conn.execute("INSERT INTO meta(key,value) VALUES(?, '1')", (MARKER,))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def label(value, limit):
    if not isinstance(value, str) or len(value) > limit or any(ord(s)<32 or ord(s)==127 for s in value):
        raise ValueError("Invalid metadata label")
    return value.strip()


def normalize_tags(value):
    tags = [s.strip() for s in label(value, 200).split(",") if s.strip()]
    if len(tags) > 8 or any(len(s) > 24 for s in tags):
        raise ValueError("Use up to eight tags, 24 characters each")
    return ", ".join(dict.fromkeys(tags))


def edit_task(conn, payload):
    from agenthq import core, project_picker
    tid, expected = payload.get("id"), payload.get("revision")
    scope_fields = {"source_project_token", "target_project_token"}
    fields = {k:v for k,v in payload.items() if k not in {"action", "id", "revision"} | scope_fields}
    if "project_id" not in fields and scope_fields.intersection(payload):
        raise ValueError("Project token is only accepted for a project change")
    if type(tid) is not int or type(expected) is not int or not fields or set(fields)-set(core.TASK_FIELDS):
        raise ValueError("Expected task ID, revision and editable fields")
    if not set(fields) <= {"title","body","status","priority","assignee","due","blocked_by","project_id","tags"}:
        raise ValueError("Field is not editable on the board")
    for key in ("title", "body", "assignee", "blocked_by", "tags", "status"):
        if key in fields and not isinstance(fields[key], str):
            raise ValueError("Expected text for " + key)
    if "title" in fields and not fields["title"].strip():
        raise ValueError("Task title is empty")
    if "priority" in fields and str(fields["priority"]) not in ("0", "1", "2", "3"):
        raise ValueError("Priority must be between 0 and 3")
    if fields.get("due"):
        try:
            datetime.strptime(fields["due"], "%Y-%m-%d")
        except (ValueError,TypeError):
            raise ValueError("Invalid due date") from None
    conn.execute("BEGIN IMMEDIATE")
    try:
        old = core.get_task(conn, tid)
        if old["revision"] != expected:
            raise Conflict("Task changed since you opened it. Refresh and retry.")
        if "project_id" in fields:
            target = core._task_link(fields["project_id"])
            # Source and destination identify the exact immutable registrations
            # shown by the drawer, not merely reusable row IDs. The writer lock
            # prevents deletion/re-registration between validation and mutation.
            for pid, key in ((old["project_id"], "source_project_token"),
                             (target, "target_project_token")):
                token = payload.get(key)
                if pid is not None:
                    project_picker.require_scope(conn, pid, token)
                elif token is not None and token != "":
                    raise ValueError("Inbox must not have a project token")
            fields["project_id"] = target
        return {"task":core.set_task(conn,tid,**fields)}
    except BaseException:
        conn.rollback()
        raise


def move_task(conn, payload):
    """Status-only mutation bound to the exact rendered task and project."""
    from agenthq import core, project_picker
    if set(payload) != {"action","id","revision","project_id","project_token","status"}:
        raise ValueError("Expected exact task, revision, project registration and status")
    tid, rev, pid, token, state = (payload[k] for k in ("id","revision","project_id","project_token","status"))
    if (type(tid) is not int or tid <= 0 or type(rev) is not int or rev < 0
            or (pid is not None and (type(pid) is not int or not 0 < pid < 2**63))
            or type(state) is not str or state not in core.TASK_STATUSES):
        raise ValueError("Invalid task status move")
    conn.execute("BEGIN IMMEDIATE")
    try:
        try:
            old=core.get_task(conn,tid)
        except (KeyError,ValueError):
            raise Conflict("Task no longer exists. Refresh the board.") from None
        if old["revision"]!=rev or old["project_id"]!=pid:
            raise Conflict("Task changed since it was displayed. Refresh and retry.")
        if pid is not None:
            project_picker.require_scope(conn,pid,token)
        elif token is not None:
            raise ValueError("Inbox must not have a project token")
        if old["status"]==state:
            conn.rollback()
            return {"task":old}
        return {"task":core.set_task(conn,tid,status=state)}
    except BaseException:
        conn.rollback()
        raise


def list_sessions(conn, payload):
    """Filter before pagination, including sessions older than dashboard's latest 200."""
    q=label(payload.get("query",""),100).lower()
    archived=payload.get("archived",False)
    page=payload.get("page",0)
    if type(archived) is not bool or type(page) is not int or not 0<=page<=1_000_000:
        raise ValueError("Invalid ledger filter")
    sql=""" FROM sessions s LEFT JOIN projects p ON p.id=s.project_id
        WHERE s.archived=? AND (?='' OR instr(lower(s.provider||' '||coalesce(p.name,'')||' '||
        s.workstream||' '||coalesce(s.started_at,'')||' '||s.record_key),?)>0)"""
    args=(int(archived),q,q)
    project=label(payload.get("project",""),24)
    provider=label(payload.get("provider",""),64)
    if project:
        if not project.isdecimal() or not 0<int(project)<2**63:
            raise ValueError("Invalid project filter")
        sql+=" AND s.project_id=?"
        args+= (int(project),)
    if "project_token" in payload:
        if not project:
            raise ValueError("An exact project is required for a scoped session filter")
        from agenthq.project_picker import require_scope
        require_scope(conn,int(project),payload["project_token"])
        # Include the scope in the actual rows/count reads as well as preflight.
        sql+=" AND p.scope_token=?"
        args+=(payload["project_token"],)
    if provider:
        sql+=" AND s.provider=?"
        args+= (provider,)
    total=conn.execute("SELECT count(*)"+sql,args).fetchone()[0]
    page=min(page,max(0,(total-1)//LIMIT))
    rows=conn.execute("SELECT s.id,s.provider,s.record_key,p.name AS project,s.started_at,s.ended_at,"
          "s.workstream,s.archived,s.imported"+sql+
          " ORDER BY s.workstream COLLATE NOCASE,s.started_at DESC,s.id DESC LIMIT ? OFFSET ?", (*args,LIMIT,page*LIMIT))
    if project:
        provider_sql="SELECT DISTINCT s.provider FROM sessions s JOIN projects p ON p.id=s.project_id WHERE s.project_id=?"
        provider_args=(int(project),)
        if "project_token" in payload:
            provider_sql+=" AND p.scope_token=?";provider_args+=(payload["project_token"],)
        providers=[r[0] for r in conn.execute(provider_sql+" ORDER BY s.provider",provider_args)]
    else:
        providers=[r[0] for r in conn.execute("SELECT DISTINCT provider FROM sessions ORDER BY provider")]
    return {"sessions":[dict(r) for r in rows],"total":total,"page":page,"limit":LIMIT,"providers":providers}


def _stamp(value):
    if value is None:
        return None
    if not isinstance(value,str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}',value):
        raise ValueError("Invalid session timestamp")
    datetime.fromisoformat(value)
    return value


def _portable(row):
    d=dict(row)
    if set(d)!=set(_COLUMNS.split(',')):
        raise ValueError("Unknown or missing session fields")
    if not isinstance(d["provider"],str) or not _ID.fullmatch(d["provider"]) or not isinstance(d["record_key"],str) or not _KEY.fullmatch(d["record_key"]):
        raise ValueError("Invalid provider or portable record ID")
    d["workstream"]=label(d["workstream"],64)
    if type(d["archived"]) not in (int,bool) or d["archived"] not in (0,1):
        raise ValueError("Invalid archive flag")
    d["archived"]=int(d["archived"])
    for k in ("started_at","ended_at"):
        d[k]=_stamp(d[k])
    if d["started_at"] and d["ended_at"] and datetime.fromisoformat(d["ended_at"]) < datetime.fromisoformat(d["started_at"]):
        raise ValueError("Session ends before it starts")
    return d


def _ledger_scope(conn, payload):
    if "project" not in payload and "project_token" not in payload:
        return None
    project=label(payload.get("project",""),24)
    if not project.isdecimal() or not 0<int(project)<2**63 or "project_token" not in payload:
        raise ValueError("Expected an exact project registration")
    from agenthq.project_picker import require_scope
    require_scope(conn,int(project),payload["project_token"])
    return int(project),payload["project_token"]


def session_action(conn, a):
    act=a["action"]
    if act=="session_list":
        return list_sessions(conn,a)
    if act=="session_export":
        ids=a.get("ids")
        if not isinstance(ids,list) or not (1<=len(ids)<=LIMIT) or not all(type(i) is int and i>0 for i in ids):
            raise ValueError("Select up to 100 visible records")
        scope=_ledger_scope(conn,a)
        query="SELECT "+_COLUMNS+" FROM sessions WHERE id IN ("+",".join("?"*len(ids))+")"
        args=tuple(ids)
        if scope:
            query+=" AND project_id=? AND EXISTS(SELECT 1 FROM projects p WHERE p.id=sessions.project_id AND p.scope_token=?)"
            args+=scope
        rows=[_portable(r) for r in conn.execute(query+" ORDER BY id",args)]
        if scope and len(rows)!=len(set(ids)):
            raise Conflict("A session is outside the selected project or unavailable.")
        return {"bundle":{"format":FORMAT,"sessions":rows}}
    if act=="session_import":
        bundle=a.get("bundle")
        if not isinstance(bundle,dict) or set(bundle)!={"format","sessions"} or bundle["format"]!=FORMAT:
            raise ValueError("Not an Agent HQ session ledger")
        records=bundle["sessions"]
        if not isinstance(records,list) or not 1<=len(records)<=LIMIT or not all(isinstance(r,dict) for r in records):
            raise ValueError("Expected 1–100 metadata rows")
        rows=[_portable(r) for r in records]
        with conn:
            added=0
            for r in rows:
                # An imported historical row never has a hook session_id, cwd or active worker.
                cur=conn.execute("INSERT INTO sessions ("+_COLUMNS+",imported) VALUES(?,?,?,?,?,?,1) "
                    "ON CONFLICT(provider,record_key) DO NOTHING",tuple(r[k] for k in _COLUMNS.split(",")))
                added+=cur.rowcount
        return {"added":added,"skipped":len(rows)-added}
    if act=="session_edit":
        tid=a.get("id")
        if type(tid) is not int or tid<1:
            raise ValueError("Expected a session record")
        scoped="project" in a or "project_token" in a
        fields=set(a)-({"project","project_token"} if scoped else set())
        if fields=={"action","id","workstream"}:
            field="workstream"; value=label(a[field],64)
        elif fields=={"action","id","archived"} and type(a["archived"]) is bool:
            field="archived"; value=int(a[field])
        else:
            raise ValueError("Expected one editable session field")
        with conn:
            scope=_ledger_scope(conn,a)
            sql="UPDATE sessions SET "+field+"=? WHERE id=?"
            args=(value,tid)
            if scope:
                # Same statement fences a concurrent project rebind.
                sql+=" AND project_id=? AND EXISTS(SELECT 1 FROM projects p WHERE p.id=sessions.project_id AND p.scope_token=?)"
                args+=scope
            if conn.execute(sql,args).rowcount!=1:
                if scope:raise Conflict("Session is outside the selected project or unavailable.")
                raise ValueError("Session no longer available")
        return {}
    raise ValueError("Unknown session action")
