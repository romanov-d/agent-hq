"""Reviewed DAG schedules. Local UTC due slots and optional exact-job queue submission. No process launch."""
import hashlib
from pathlib import Path
import re
import time

from .review_reports import canonical, load, read

_TABLE="workflow_schedules"


def need(ok,message):
    if not ok:
        raise ValueError(message)


def _integer(value,lo,hi,label):
    need(type(value) is int and lo<=value<=hi,"invalid "+label)
    return value


def cadence(cron):
    """Deliberately small UTC cron grammar: every N divisor minutes, or daily."""
    need(isinstance(cron,str),"invalid cron")
    if cron=="* * * * *":
        return 60,0
    m=re.fullmatch(r"\*/([1-9][0-9]?) \* \* \* \*",cron)
    if m:
        n=int(m[1])
        need(n<=60 and 60%n==0,"minute cadence must divide one hour")
        return n*60,0
    m=re.fullmatch(r"(0|[1-9][0-9]?) (0|[1-9][0-9]?) \* \* \*",cron)
    need(m and int(m[1])<60 and int(m[2])<24,"unsupported UTC cron expression")
    return 86400,60*int(m[1])+3600*int(m[2])


def spec_digest(spec):
    return hashlib.sha256(canonical(spec)).hexdigest()


def validate(spec):
    need(type(spec) is dict and set(spec)=={"schema","key","plan_id","plan_digest","cron",
         "start_at","grace_seconds","max_attempts"},"unsupported schedule fields")
    need(type(spec["schema"]) is int and spec["schema"]==1,"unsupported schedule schema")
    need(isinstance(spec["key"],str) and re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,47}",spec["key"]),"invalid schedule key")
    _integer(spec["plan_id"],1,2**63-1,"plan ID")
    need(isinstance(spec["plan_digest"],str) and re.fullmatch(r"[0-9a-f]{64}",spec["plan_digest"]),
         "exact plan digest needed")
    cadence(spec["cron"])
    _integer(spec["start_at"],0,4102444800,"start timestamp")
    _integer(spec["grace_seconds"],0,86400,"grace seconds")
    _integer(spec["max_attempts"],1,10,"attempt limit")
    return spec


def inspect_dag(conn,spec):
    try:
        from . import planner
    except ImportError:
        raise ValueError("planner is unavailable") from None
    plan=planner.inspect_plan(conn,spec["plan_id"])
    need(isinstance(plan,dict) and plan.get("digest")==spec["plan_digest"],"DAG digest changed or unavailable")
    return plan


def _exists(conn):
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(_TABLE,)).fetchone())


def _create(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS workflow_schedules(
        id INTEGER PRIMARY KEY AUTOINCREMENT,key TEXT NOT NULL UNIQUE,
        plan_id INTEGER NOT NULL,digest TEXT NOT NULL,spec TEXT NOT NULL,
        enabled INTEGER NOT NULL DEFAULT 0,cursor INTEGER,
        created_at INTEGER NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS workflow_due_slots(
        schedule_id INTEGER NOT NULL REFERENCES workflow_schedules(id) ON DELETE CASCADE,
        scheduled_at INTEGER NOT NULL, recorded_at INTEGER NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(schedule_id,scheduled_at))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS workflow_missed_slots(
        schedule_id INTEGER NOT NULL REFERENCES workflow_schedules(id) ON DELETE CASCADE,
        first_at INTEGER NOT NULL,last_at INTEGER NOT NULL,slots INTEGER NOT NULL,
        recorded_at INTEGER NOT NULL,PRIMARY KEY(schedule_id,first_at))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS workflow_dispatch_intents(
        schedule_id INTEGER NOT NULL,scheduled_at INTEGER NOT NULL,attempt INTEGER NOT NULL,
        recorded_at INTEGER NOT NULL,PRIMARY KEY(schedule_id,scheduled_at,attempt),
        FOREIGN KEY(schedule_id,scheduled_at) REFERENCES workflow_due_slots(schedule_id,scheduled_at) ON DELETE CASCADE)""")


def register(conn,spec,reviewed_digest):
    validate(spec)
    digest=spec_digest(spec)
    need(reviewed_digest==digest,"schedule changed after review")
    conn.execute("BEGIN IMMEDIATE")
    try:
        inspect_dag(conn,spec)
        sid=_register_validated_in_transaction(conn,spec,digest)
        conn.commit()
        return sid
    except BaseException:
        conn.rollback()
        raise


def _register_validated_in_transaction(conn,spec,digest):
    """Shared storage primitive; caller already validated plan/digest in writer transaction."""
    need(conn.in_transaction,"schedule writer transaction required")
    _create(conn)
    row=conn.execute("SELECT id,digest FROM workflow_schedules WHERE key=?",(spec["key"],)).fetchone()
    if row:
        need(row["digest"]==digest,"schedule key already belongs to a different plan; use a new key")
        return row["id"]
    return conn.execute("INSERT INTO workflow_schedules(key,plan_id,digest,spec,created_at) VALUES(?,?,?,?,?)",
        (spec["key"],spec["plan_id"],digest,canonical(spec).decode(),int(time.time()))).lastrowid


def _get(conn,sid,reviewed_digest=None,validate_plan=True):
    need(type(sid) is int and 0<sid<2**63 and _exists(conn),"schedule not found")
    row=conn.execute("SELECT * FROM workflow_schedules WHERE id=?",(sid,)).fetchone()
    need(row is not None,"schedule not found")
    spec=validate(load(row["spec"].encode()))
    need(spec_digest(spec)==row["digest"] and (reviewed_digest is None or reviewed_digest==row["digest"]),
         "schedule digest mismatch")
    if validate_plan:
        inspect_dag(conn,spec)
    return row,spec


def toggle(conn,sid,enabled,reviewed_digest):
    need(type(enabled) is bool,"explicit enable or disable required")
    need(isinstance(reviewed_digest,str),"reviewed digest required")
    conn.execute("BEGIN IMMEDIATE")
    try:
        row,_=_get(conn,sid,reviewed_digest,validate_plan=enabled)
        conn.execute("UPDATE workflow_schedules SET enabled=? WHERE id=?",(int(enabled),sid))
        conn.commit()
        return {"schedule_id":sid,"enabled":enabled,"execution":"none"}
    except BaseException:
        conn.rollback()
        raise


def upcoming(row,spec,at):
    _integer(at,0,4102444800,"UTC clock")
    step,offset=cadence(spec["cron"])
    lower=max(spec["start_at"], (row["cursor"]+step) if row["cursor"] is not None else 0)
    first=((lower-offset+step-1)//step)*step+offset
    last=((at-offset)//step)*step+offset
    next_at=max(first,last+step)
    if first>last:
        return [],None,next_at,None
    # Compress any backlog outside the reviewed grace window. Do not iterate
    # millions of minutes after long downtime; at most 1,441 eligible due slots.
    eligible=max(first,((at-spec["grace_seconds"]-offset+step-1)//step)*step+offset)
    missed_last=min(last,eligible-step)
    missed=None if missed_last<first else {"first_at":first,"last_at":missed_last,
                                          "count":(missed_last-first)//step+1}
    due=list(range(eligible,last+1,step))
    return due,missed,next_at,last


def preview(conn,sid,at=None):
    at=int(time.time()) if at is None else at
    row,spec=_get(conn,sid)
    due,missed,next_at,_=upcoming(row,spec,at)
    return {"schedule_id":sid,"digest":row["digest"],"enabled":bool(row["enabled"]),
            "plan_id":spec["plan_id"],"plan_digest":spec["plan_digest"],"clock_utc_seconds":at,
            "due_preview":due,"missed_preview":missed,"next_at":next_at,"max_attempts":spec["max_attempts"],
            "execution":"none"}


def tick(conn,sid,reviewed_digest,at=None):
    """Record due and missed metadata once. No process, cron install, or task launch."""
    need(isinstance(reviewed_digest,str),"reviewed digest required")
    at=int(time.time()) if at is None else at
    conn.execute("BEGIN IMMEDIATE")
    try:
        row,spec=_get(conn,sid,reviewed_digest)
        need(bool(row["enabled"]),"schedule is disabled")
        due,missed,next_at,cursor=upcoming(row,spec,at)
        if missed:
            conn.execute("INSERT INTO workflow_missed_slots VALUES(?,?,?,?,?)",
                (sid,missed["first_at"],missed["last_at"],missed["count"],at))
        for slot in due:
            conn.execute("INSERT INTO workflow_due_slots(schedule_id,scheduled_at,recorded_at) VALUES(?,?,?)",
                         (sid,slot,at))
        if cursor is not None:
            conn.execute("UPDATE workflow_schedules SET cursor=? WHERE id=?",(cursor,sid))
        conn.commit()
        return {"schedule_id":sid,"recorded_due":due,"recorded_missed":missed,"next_at":next_at,"execution":"none"}
    except BaseException:
        conn.rollback()
        raise


def reserve(conn,sid,slot,expected_attempts,reviewed_digest,at=None):
    """Explicit dry-run dispatch intent. This records no completed/failed run."""
    at=int(time.time()) if at is None else at
    need(isinstance(reviewed_digest,str),"reviewed digest required")
    _integer(slot,0,4102444800,"slot")
    _integer(expected_attempts,0,10,"attempt count")
    _integer(at,0,4102444800,"UTC clock")
    conn.execute("BEGIN IMMEDIATE")
    try:
        row,spec=_get(conn,sid,reviewed_digest)
        need(bool(row["enabled"]),"schedule is disabled")
        found=conn.execute("SELECT attempts FROM workflow_due_slots WHERE schedule_id=? AND scheduled_at=?",(sid,slot)).fetchone()
        need(found and found[0]==expected_attempts,"slot absent or attempt changed")
        need(expected_attempts<spec["max_attempts"],"maximum attempts reached")
        need(slot<=at<=slot+spec["grace_seconds"],"slot is outside reviewed window")
        attempt=expected_attempts+1
        conn.execute("UPDATE workflow_due_slots SET attempts=? WHERE schedule_id=? AND scheduled_at=?",(attempt,sid,slot))
        conn.execute("INSERT INTO workflow_dispatch_intents VALUES(?,?,?,?)",(sid,slot,attempt,at))
        conn.commit()
        return {"schedule_id":sid,"scheduled_at":slot,"attempt_intent":attempt,"execution":"none"}
    except BaseException:
        conn.rollback()
        raise


def _poll_bounds(ticks,interval_seconds):
    _integer(ticks,1,60,"tick count")
    _integer(interval_seconds,1,60,"poll interval")


def watch(conn,sid,reviewed_digest,*,ticks=1,interval_seconds=60,allow_watch=False):
    """Bounded foreground observer. No sleeping past the last tick and no installation."""
    need(allow_watch is True,"explicit watch approval required")
    _poll_bounds(ticks,interval_seconds)
    due=missed=0
    for n in range(ticks):
        if n:
            time.sleep(interval_seconds)
        result=tick(conn,sid,reviewed_digest)
        due+=len(result["recorded_due"])
        missed+=(result["recorded_missed"] or {}).get("count",0)
    return {"schedule_id":sid,"ticks":ticks,"due":due,"missed":missed,
            "next_at":result["next_at"],"execution":"none"}


def _enqueue_schema(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS workflow_enqueued_slots(
        schedule_id INTEGER NOT NULL,scheduled_at INTEGER NOT NULL,
        job_id INTEGER NOT NULL UNIQUE REFERENCES durable_jobs(id),recorded_at INTEGER NOT NULL,
        PRIMARY KEY(schedule_id,scheduled_at),
        FOREIGN KEY(schedule_id,scheduled_at) REFERENCES workflow_due_slots(schedule_id,scheduled_at))""")


def enqueue(conn,sid,slot,reviewed_digest,project_id,scope_token,mission_id,task_id,
            reviewed_job_digest,*,allow_submit=False):
    """Queue one reviewed node on one recorded slot. No provider execution or implicit retries."""
    from . import durable_jobs as jobs, mission
    need(allow_submit is True,"explicit queue submission approval required")
    need(isinstance(reviewed_digest,str),"reviewed schedule digest required")
    _integer(slot,0,4102444800,"slot")
    _integer(mission_id,1,2**63-1,"mission ID")
    _integer(task_id,1,2**63-1,"task ID")
    with mission._write(conn):
        row,spec=_get(conn,sid,reviewed_digest)
        need(bool(row["enabled"]),"schedule is disabled")
        jobs._scope(conn,project_id,scope_token)
        at=int(time.time())
        due=conn.execute("SELECT attempts FROM workflow_due_slots WHERE schedule_id=? AND scheduled_at=?",
                         (sid,slot)).fetchone()
        need(due is not None,"slot has not been recorded")
        jobs._migrate_in_transaction(conn)
        _enqueue_schema(conn)
        old=conn.execute("SELECT job_id FROM workflow_enqueued_slots WHERE schedule_id=? AND scheduled_at=?",
                         (sid,slot)).fetchone()
        if old:
            job=jobs.get_job(conn,project_id,scope_token,old[0])
            need(job["reviewed_digest"]==reviewed_job_digest and job["mission_id"]==mission_id
                 and job["task_id"]==task_id,"slot already bound to a different job")
        else:
            need(slot<=at<=slot+spec["grace_seconds"],"slot is outside reviewed window")
            need(due[0]<spec["max_attempts"],"maximum attempts reached")
            job_spec=jobs.build_spec(conn,project_id,scope_token,mission_id,task_id)
            need((job_spec["plan_id"],job_spec["plan_digest"])==(spec["plan_id"],spec["plan_digest"]),
                 "task does not belong to reviewed schedule plan")
            key="workflow-"+str(sid)+"-"+str(slot)
            job=jobs.submit_in_transaction(conn,job_spec,reviewed_job_digest,key,
                                           scope_token=scope_token,allow_submit=True)
            conn.execute("UPDATE workflow_due_slots SET attempts=attempts+1 WHERE schedule_id=? AND scheduled_at=?",(sid,slot))
            conn.execute("INSERT INTO workflow_enqueued_slots VALUES(?,?,?,?)",(sid,slot,job["id"],at))
        return {"schedule_id":sid,"slot":slot,"job_id":job["id"],"job_state":job["state"],
                "replay":old is not None,"execution":"none"}


def dispatch_slot(conn,sid,slot,reviewed_digest,project_id,scope_token,mission_id,task_id,
                  reviewed_job_digest,*,ticks=1,interval_seconds=60,allow_watch=False,allow_submit=False):
    """Foreground only: monitor exactly one UTC slot and queue only its pre-reviewed job."""
    from . import durable_jobs as jobs
    need(allow_watch is True and allow_submit is True,"explicit watch and queue approvals required")
    _poll_bounds(ticks,interval_seconds)
    _integer(slot,0,4102444800,"slot")
    need(isinstance(reviewed_digest,str),"reviewed schedule digest required")
    row,spec=_get(conn,sid,reviewed_digest)
    need(bool(row["enabled"]),"schedule is disabled")
    step,offset=cadence(spec["cron"])
    need(slot>=spec["start_at"] and (slot-offset)%step==0,"slot is not on reviewed cadence")
    args=(conn,sid,slot,reviewed_digest,project_id,scope_token,mission_id,task_id,reviewed_job_digest)
    # A replay does not depend on the job still being runnable; an already queued job might have completed.
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='workflow_enqueued_slots'").fetchone():
        if conn.execute("SELECT 1 FROM workflow_enqueued_slots WHERE schedule_id=? AND scheduled_at=?",
                        (sid,slot)).fetchone():
            return dict(enqueue(*args,allow_submit=True),reason="already_recorded",ticks=0)
    job_spec=jobs.build_spec(conn,project_id,scope_token,mission_id,task_id)
    need(jobs.spec_digest(job_spec)==reviewed_job_digest and
         (job_spec["plan_id"],job_spec["plan_digest"])==(spec["plan_id"],spec["plan_digest"]),
         "reviewed scheduled task changed or is foreign")
    for n in range(1,ticks+1):
        if n>1:
            time.sleep(interval_seconds)
        now=int(time.time())
        tick(conn,sid,reviewed_digest,now)
        if now>slot+spec["grace_seconds"]:
            reason="window_elapsed"
            break
        if now>=slot:
            # Enqueue revalidates everything in a write transaction, including the live clock.
            result=enqueue(*args,allow_submit=True)
            return dict(result,reason="already_recorded" if result["replay"] else "queued",ticks=n)
    else:
        reason="poll_limit"
    return {"schedule_id":sid,"slot":slot,"reason":reason,"ticks":n,"job_id":None,"execution":"none"}


def history(conn,sid):
    row,spec=_get(conn,sid,validate_plan=False)
    try:
        inspect_dag(conn,spec)
        plan_state="matches"
    except (ValueError,OSError):
        plan_state="missing_or_changed"
    has_queue=conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='workflow_enqueued_slots'").fetchone()
    queued=[] if not has_queue else [dict(r) for r in conn.execute(
        """SELECT scheduled_at,job_id,recorded_at FROM workflow_enqueued_slots
           WHERE schedule_id=? ORDER BY scheduled_at DESC LIMIT 100""",(sid,))]
    return {"queued":queued,"schedule_id":sid,"key":row["key"],"plan_state":plan_state,"enabled":bool(row["enabled"]),
      "digest":row["digest"],"max_attempts":spec["max_attempts"],
      "due":[dict(r) for r in conn.execute("SELECT scheduled_at,recorded_at,attempts FROM workflow_due_slots WHERE schedule_id=? ORDER BY scheduled_at DESC LIMIT 100",(sid,))],
      "missed":[dict(r) for r in conn.execute("SELECT first_at,last_at,slots,recorded_at FROM workflow_missed_slots WHERE schedule_id=? ORDER BY first_at DESC LIMIT 100",(sid,))],
      "intents":[dict(r) for r in conn.execute("SELECT scheduled_at,attempt,recorded_at FROM workflow_dispatch_intents WHERE schedule_id=? ORDER BY recorded_at DESC,scheduled_at DESC,attempt DESC LIMIT 100",(sid,))],
      "history_limit_per_kind":100,"execution":"none"}


def load_manifest(path):
    raw=read(path,65536)
    if Path(path).suffix.lower() not in (".yaml",".yml") or raw.lstrip().startswith(b"{"):
        return validate(load(raw))
    # Deliberately *not* a general YAML loader. Only our eight schema fields, a flat
    # mapping of decimal integers and quoted ASCII strings; no tags or references.
    spec={}
    number_fields={"schema","plan_id","start_at","grace_seconds","max_attempts"}
    text_fields={"key","plan_digest","cron"}
    for line in raw.decode("utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m=re.fullmatch(r"([a-z_]+): +([^\r\n]+?) *",line)
        need(m is not None,"expected one unindented YAML field per line")
        field,value=m.groups()
        need(field not in spec and field in number_fields|text_fields,"unknown or duplicate YAML field")
        if field in number_fields:
            need(re.fullmatch(r"(0|[1-9][0-9]{0,18})",value),"expected unsigned decimal YAML integer")
            spec[field]=int(value)
        else:
            need(len(value)>=2 and value[0] in ("'",'"') and value[-1]==value[0],
                 "quote YAML string fields")
            spec[field]=value[1:-1]
    return validate(spec)
