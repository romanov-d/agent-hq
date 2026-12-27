"""Immutable reviewed plans over the existing mission DAG. No model calls.

A plan is a manifest, not an instruction to run a process. Each repository
keeps an ordinary mission, isolated attempts, and exact checkpoint evidence.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import time

from agenthq import mission, project_picker

_KEY = re.compile(r"[a-z][a-z0-9_-]{0,47}\Z")
_TOKEN = re.compile(r"[0-9a-f]{32}\Z")
MARKER = "work-plans/1"
_DDL = (
    """CREATE TABLE work_plans(id INTEGER PRIMARY KEY AUTOINCREMENT, digest TEXT UNIQUE NOT NULL,
           objective TEXT NOT NULL, created_at REAL NOT NULL)""",
    """CREATE TABLE work_plan_missions(plan_id INTEGER NOT NULL REFERENCES work_plans(id),
           repository_key TEXT NOT NULL, mission_id INTEGER UNIQUE NOT NULL REFERENCES missions(id),
           scope_token TEXT NOT NULL, PRIMARY KEY(plan_id,repository_key))""",
    """CREATE TABLE work_plan_nodes(plan_id INTEGER NOT NULL REFERENCES work_plans(id), node_key TEXT NOT NULL,
           task_id INTEGER UNIQUE NOT NULL REFERENCES mission_tasks(id), acceptance_required INTEGER NOT NULL CHECK(acceptance_required IN (0,1)), PRIMARY KEY(plan_id,node_key))""",
    """CREATE TABLE work_plan_milestones(plan_id INTEGER NOT NULL REFERENCES work_plans(id),
           milestone_key TEXT NOT NULL,title TEXT NOT NULL,nodes_json TEXT NOT NULL,
           PRIMARY KEY(plan_id,milestone_key))""",
    """CREATE TABLE work_plan_dependency_receipts(attempt_id INTEGER NOT NULL REFERENCES mission_attempts(id),
           parent_task_id INTEGER NOT NULL REFERENCES mission_tasks(id), parent_attempt_id INTEGER NOT NULL REFERENCES mission_attempts(id),
           parent_project_id INTEGER NOT NULL REFERENCES projects(id), sha TEXT NOT NULL,
           observed_at REAL NOT NULL, PRIMARY KEY(attempt_id,parent_task_id))""",
)


def _ready(conn):
    return conn.execute("SELECT 1 FROM meta WHERE key=?", (MARKER,)).fetchone() is not None


def _migrate_in_transaction(conn):
    if not _ready(conn):
        for statement in _DDL:
            conn.execute(statement)
        conn.execute("INSERT INTO meta(key,value) VALUES(?, '1')", (MARKER,))


def _shape(obj, required, optional=()):
    if not isinstance(obj, dict) or set(required)-set(obj) or set(obj)-set(required)-set(optional):
        raise ValueError("Invalid manifest object fields")
    return obj


def _key(k):
    if not isinstance(k, str) or not _KEY.fullmatch(k):
        raise ValueError("Invalid manifest key")
    return k


def _items(v, maximum, minimum=1):
    if not isinstance(v, list) or not minimum <= len(v) <= maximum:
        raise ValueError("Manifest collection size out of bounds")
    return v


def _unique(items):
    keys = [r["key"] for r in items]
    if len(set(keys)) != len(keys):
        raise ValueError("Duplicate manifest key")
    return keys


def _keys(values):
    keys = [_key(k) for k in _items(values, 128, 0)]
    if len(set(keys)) != len(keys):
        raise ValueError("Duplicate dependency or milestone node")
    return sorted(keys)


def _topological(tasks):
    """Stable Kahn order. Reject self references and cycles before mutation."""
    todo = {t["key"]: set(t["depends_on"]) for t in tasks}
    order = []
    while todo:
        ready = sorted(k for k, deps in todo.items() if not deps)
        if not ready:
            raise ValueError("Dependency cycle in reviewed plan")
        order.extend(ready)
        for k in ready:
            del todo[k]
        for deps in todo.values():
            deps.difference_update(ready)
    return order


def _profile(obj):
    # The optional providers module is an independent adapter lane. Never
    # silently fall back to another provider for an explicit profile.
    try:
        from agenthq.providers import validate_profile
    except ImportError:
        if obj is not None:
            raise ValueError("Provider profiles are not installed")
        return None
    return validate_profile(obj)


def validate_manifest(spec):
    """Pure bounded manifest normalization. A reviewed objective is explicit."""
    _shape(spec, {"schema", "objective", "repositories", "tasks"}, {"milestones"})
    if type(spec["schema"]) is not int or spec["schema"] != 1:
        raise ValueError("Unsupported plan schema")
    objective = mission._text(spec["objective"], "objective", 256, True)
    repos = []
    for r in _items(spec["repositories"], 16):
        _shape(r, {"key","project_id","scope_token","base_sha"})
        pid = mission._integer(r["project_id"], "project ID", 1, 2**63-1)
        if not isinstance(r["scope_token"], str) or not _TOKEN.fullmatch(r["scope_token"]):
            raise ValueError("Expected registered project scope token")
        if not isinstance(r["base_sha"], str) or not mission._SHA.fullmatch(r["base_sha"]):
            raise ValueError("Full repository base SHA required")
        repos.append(dict(key=_key(r["key"]),project_id=pid,scope_token=r["scope_token"],base_sha=r["base_sha"]))
    repo_keys = set(_unique(repos))
    if len({r["project_id"] for r in repos}) != len(repos):
        raise ValueError("A repository may occur only once in a plan")
    tasks = []
    for t in _items(spec["tasks"], 128):
        _shape(t, {"key","repository","title","checks"}, {"body","depends_on","priority","max_attempts","profile","require_acceptance"})
        repo = _key(t["repository"])
        if repo not in repo_keys:
            raise ValueError("Unknown task repository")
        checks = mission._checks(t["checks"])
        if not 1 <= len(checks) <= 16:
            raise ValueError("Plan tasks require 1 to 16 acceptance checks")
        # Validate trusted checker shape before any worker is launched.
        # Final validation (tracked test paths, runtimes, exact Git tree)
        # remains at the existing trusted proof boundary.
        for c in checks:
            argv=c["argv"]
            if (not 0<c["timeout"]<=120 or len(argv)>16 or any(not 1<=len(x)<=128 for x in argv)
                    or not (argv==["git","diff","--check"] or argv[:3] in
                        (["python3","-m","unittest"],["python","-m","unittest"]) or argv[:2]==["node","--test"])):
                raise ValueError("Check not allow-listed for reviewed plan")
        node = dict(key=_key(t["key"]),repository=repo,title=mission._text(t["title"],"task title",256,True),
                    body=mission._text(t.get("body",""),"task body",32768),
                    priority=mission._integer(t.get("priority",2),"priority",0,3),
                    max_attempts=mission._integer(t.get("max_attempts",3),"max attempts",1,10),
                    checks=checks,depends_on=_keys(t.get("depends_on",[])))
        if type(t.get("require_acceptance", False)) is not bool:
            raise ValueError("Invalid manual acceptance policy")
        node["require_acceptance"]=t.get("require_acceptance",False)
        if t.get("profile") is not None:
            node["profile"] = _profile(t["profile"])
        tasks.append(node)
    keys = set(_unique(tasks))
    if {t["repository"] for t in tasks} != repo_keys:
        raise ValueError("Every declared repository must own a task")
    if any(set(t["depends_on"])-keys for t in tasks):
        raise ValueError("Unknown dependency")
    _topological(tasks)
    milestones = []
    for m in _items(spec.get("milestones",[]), 128, 0):
        _shape(m, {"key","title","nodes"})
        nodes = _keys(m["nodes"])
        if not nodes or set(nodes)-keys:
            raise ValueError("Milestone must refer to existing tasks")
        milestones.append(dict(key=_key(m["key"]),title=mission._text(m["title"],"milestone",256,True),nodes=nodes))
    _unique(milestones)
    return dict(schema=1,objective=objective,repositories=sorted(repos,key=lambda r:r["key"]),
                tasks=sorted(tasks,key=lambda r:r["key"]),milestones=sorted(milestones,key=lambda r:r["key"]))


def digest(spec):
    return hashlib.sha256(json.dumps(spec,sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()).hexdigest()


def _repo(conn, item):
    from agenthq import runner
    record = project_picker.require_scope(conn, item["project_id"], item["scope_token"])
    if not record["path"] or not os.path.isabs(record["path"]):
        raise ValueError("Registered project path unavailable")
    path = Path(record["path"]).resolve(strict=True)
    # Work in the registered Git root; an arbitrary subdirectory is not a repo.
    if Path(os.fsdecode(runner._git(path,"rev-parse","--show-toplevel"))).resolve() != path:
        raise ValueError("Registered project is not a Git repository root")
    if runner._git(path,"rev-parse","--verify",item["base_sha"]+"^{commit}").decode() != item["base_sha"]:
        raise ValueError("Repository's exact base commit is unavailable")
    return path


def apply_plan(conn, spec, *, allow_create=False):
    if allow_create is not True:
        raise ValueError("Explicit plan creation authorization required")
    plan = validate_manifest(spec)
    key = digest(plan)
    if _ready(conn):
        row = conn.execute("SELECT id FROM work_plans WHERE digest=?", (key,)).fetchone()
        if row:
            return inspect_plan(conn,row[0])
    # Verify existing Git object identities before taking the write lock.
    from agenthq import runner
    gitdirs=[runner._gitdir(_repo(conn,r)) for r in plan["repositories"]]
    if len(set(gitdirs))!=len(gitdirs):
        raise ValueError("Planned repositories must have distinct Git stores")
    tasks = {t["key"]:t for t in plan["tasks"]}
    with mission._write(conn):
        _migrate_in_transaction(conn)
        row = conn.execute("SELECT id FROM work_plans WHERE digest=?", (key,)).fetchone()
        if row:
            return inspect_plan(conn,row[0])
        for r in plan["repositories"]:
            project_picker.require_scope(conn,r["project_id"],r["scope_token"])
        pid = conn.execute("INSERT INTO work_plans(digest,objective,created_at) VALUES(?,?,?)",
                           (key,plan["objective"],time.time())).lastrowid
        mids = {}
        for r in plan["repositories"]:
            title = plan["objective"][:200]+" / "+r["key"]
            mid = conn.execute("INSERT INTO missions(project_id,title,created_at,base_sha) VALUES(?,?,?,?)",
                               (r["project_id"],title,time.time(),r["base_sha"])).lastrowid
            mission._bind_attestation_scope(conn, mid, r["project_id"], r["scope_token"])
            mids[r["key"]]=mid
            conn.execute("INSERT INTO work_plan_missions VALUES(?,?,?,?)",
                         (pid,r["key"],mid,r["scope_token"]))
            mission._event(conn,mid,None,None,"mission_created")
            mission._event(conn,mid,None,None,"base_pinned",sha=r["base_sha"])
        tids = {}
        for k in _topological(plan["tasks"]):
            t=tasks[k]; mid=mids[t["repository"]]
            tid=conn.execute("""INSERT INTO mission_tasks(mission_id,title,body,priority,checks_json,max_attempts,created_at)
                                VALUES(?,?,?,?,?,?,?)""",(mid,t["title"],t["body"],t["priority"],
                                mission._json(t["checks"]),t["max_attempts"],time.time())).lastrowid
            tids[k]=tid
            if "profile" in t:
                from agenthq.providers import store_profile
                store_profile(conn,tid,t["profile"])
            conn.execute("INSERT INTO work_plan_nodes VALUES(?,?,?,?)", (pid,k,tid,int(t["require_acceptance"])))
            conn.executemany("INSERT INTO mission_dependencies(task_id,requires_id) VALUES(?,?)",
                             [(tid,tids[d]) for d in t["depends_on"]])
            mission._event(conn,mid,tid,None,"task_added",dependencies=len(t["depends_on"]),checks=len(t["checks"]))
        conn.executemany("INSERT INTO work_plan_milestones VALUES(?,?,?,?)",
                         [(pid,m["key"],m["title"],mission._json(m["nodes"])) for m in plan["milestones"]])
    return inspect_plan(conn,pid)


def owns_mission(conn, mission_id):
    return _ready(conn) and bool(conn.execute("SELECT 1 FROM work_plan_missions WHERE mission_id=?",(mission_id,)).fetchone())


def _acceptance(conn, tid, aid):
    policy=conn.execute("SELECT acceptance_required FROM work_plan_nodes WHERE task_id=?",(tid,)).fetchone()
    required=bool(policy and policy[0])
    if not required: return False,"not_required"
    try:
        from agenthq.review_queue import acceptance
    except ImportError:
        return True,"unknown"
    return True,acceptance(conn,aid) if aid else "unknown"


def eligible_after_manual_review(conn, task_id):
    """Claim-time gate for explicitly reviewed task policies only."""
    if not _ready(conn): return True
    if not conn.execute("SELECT 1 FROM work_plan_nodes WHERE task_id=?",(task_id,)).fetchone():
        return True
    task=mission.get_task(conn,task_id)
    for dep in task["depends_on"]:
        parent=mission.get_task(conn,dep)
        required,state=_acceptance(conn,dep,parent["current_attempt_id"])
        if required and state!="accepted": return False
    return True


def repositories(conn, plan_id):
    return [dict(r) for r in conn.execute("""SELECT pm.repository_key,pm.scope_token,m.id,m.project_id,m.base_sha
          FROM work_plan_missions pm JOIN missions m ON m.id=pm.mission_id WHERE pm.plan_id=? ORDER BY pm.repository_key""",(plan_id,))]


def inspect_plan(conn, plan_id):
    if not _ready(conn):
        raise ValueError("Unknown work plan")
    own = not conn.in_transaction
    if own: conn.execute("BEGIN")
    try:
        p = mission._one(conn,"SELECT * FROM work_plans WHERE id=?",(plan_id,),"work plan")
        repos = repositories(conn,plan_id)
        keys = {r["task_id"]:r["node_key"] for r in conn.execute("SELECT task_id,node_key FROM work_plan_nodes WHERE plan_id=?",(plan_id,))}
        names = {r["id"]:r["repository_key"] for r in repos}
        nodes = []
        for tid,name in sorted(keys.items(),key=lambda pair:pair[1]):
            t = mission.get_task(conn,tid)
            a = mission.get_attempt(conn,t["current_attempt_id"]) if t["current_attempt_id"] else {}
            item = {k:t[k] for k in ("title","mission_id","status","proof_current","attempt_count","max_attempts","lease_expired")}
            item.update(key=name,task_id=tid,repository_key=names[t["mission_id"]],
                        depends_on=[keys.get(d,"unmapped") for d in t["depends_on"]],
                        checkpoint_sha=a.get("checkpoint_sha") or None,attempt_id=a.get("id"),
                        dependency_receipts=dependency_receipts(conn,a["id"]) if a else [])
            item["require_acceptance"],item["human_acceptance"]=_acceptance(conn,tid,a.get("id"))
            nodes.append(item)
        bykey={t["key"]:t for t in nodes}
        for t in nodes:
            t["ready"] = t["status"]=="queued" and t["attempt_count"]<t["max_attempts"] and all(
                         bykey.get(k,{}).get("proof_current",False) and (not bykey[k]["require_acceptance"] or bykey[k]["human_acceptance"]=="accepted") for k in t["depends_on"])
        milestones = []
        for row in conn.execute("SELECT * FROM work_plan_milestones WHERE plan_id=? ORDER BY milestone_key",(plan_id,)):
            ks=json.loads(row["nodes_json"])
            milestones.append(dict(key=row["milestone_key"],title=row["title"],nodes=ks,total=len(ks),
                                   verified=sum(bool(bykey[k]["proof_current"]) for k in ks),
                                   acceptance_required=sum(bykey[k]["require_acceptance"] for k in ks),
                                   accepted=sum(bykey[k]["human_acceptance"]=="accepted" for k in ks)))
        p.update(missions=[{k:v for k,v in r.items() if k!="scope_token"} for r in repos],
                 nodes=nodes,milestones=milestones,complete=bool(nodes) and all(t["proof_current"] and (not t["require_acceptance"] or t["human_acceptance"]=="accepted") for t in nodes))
        return p
    finally:
        if own: conn.rollback()


def list_summaries(conn, limit=30):
    if not _ready(conn): return []
    return [inspect_plan(conn,row[0]) for row in conn.execute("SELECT id FROM work_plans ORDER BY id DESC LIMIT ?",(limit,)).fetchall()]


def _cross_parents(conn, task):
    result=[]
    for tid in task["depends_on"]:
        parent=mission.get_task(conn,tid)
        if parent["mission_id"]!=task["mission_id"]:
            result.append(parent)
    return result


def _same_plan(conn, a, b):
    if not _ready(conn):
        return False
    return bool(conn.execute("""SELECT 1 FROM work_plan_nodes x JOIN work_plan_nodes y ON x.plan_id=y.plan_id
                               WHERE x.task_id=? AND y.task_id=?""",(a,b)).fetchone())


def _exact_external(conn,parent):
    from agenthq import runner
    if not parent["proof_current"]:
        raise runner.RunnerError("Cross-repository prerequisite is not verified")
    a=mission.get_attempt(conn,parent["current_attempt_id"])
    item=mission.get_mission(conn,parent["mission_id"])
    scope=conn.execute("SELECT scope_token FROM work_plan_missions WHERE mission_id=?",(item["id"],)).fetchone()
    if not scope:
        raise runner.RunnerError("Cross-repository prerequisite is outside reviewed plan")
    try:
        repo=_repo(conn,dict(project_id=item["project_id"],scope_token=scope[0],base_sha=item["base_sha"]))
        name=runner._name(parent["mission_id"],parent["id"],a["id"])
        tree=Path(a["worktree"])
        runner._tree_ok(repo,tree,name)
        sha=runner._sha(a["checkpoint_sha"])
        if runner._head(tree)!=sha:
            raise ValueError("Checkpoint changed")
        runner._git(tree,"merge-base","--is-ancestor",item["base_sha"],sha)
        if runner._git(tree,"status","--porcelain","--ignored","--untracked-files=all"):
            raise ValueError("Foreign checkpoint dirty")
    except (ValueError,OSError) as exc:
        raise runner.RunnerError("Cross-repository checkpoint is no longer exact") from exc
    return a,sha


def capture_external(conn, job, parent):
    """Observe exactly one foreign repository checkpoint; do not merge/import it."""
    from agenthq import runner
    if not _same_plan(conn,job["id"],parent["id"]):
        raise runner.RunnerError("Cross-repository prerequisite is outside this plan")
    a,sha=_exact_external(conn,parent)
    with mission._write(conn):
        lease=mission._leased(conn,job["id"],job["lease_token"])
        now=mission.get_task(conn,parent["id"])
        if not lease or lease["id"]!=job["attempt_id"] or not now["proof_current"] or now["current_attempt_id"]!=a["id"]:
            raise runner.RunnerError("Cross-repository proof changed during observation")
        if mission.get_attempt(conn,a["id"])["checkpoint_sha"]!=sha:
            raise runner.RunnerError("Cross-repository proof changed during observation")
        conn.execute("""INSERT INTO work_plan_dependency_receipts VALUES(?,?,?,?,?,?)""",
                     (lease["id"],parent["id"],a["id"],parent["project_id"],sha,time.time()))
    return dict(task_id=parent["id"],project_id=parent["project_id"],sha=sha)


def validate_receipts(conn, task, attempt_id):
    if not eligible_after_manual_review(conn,task["id"]):
        raise ValueError("A required upstream manual acceptance decision is no longer current")
    parents=_cross_parents(conn,task)
    if not parents: return
    if not _ready(conn):
        raise ValueError("Cross-repository dependency receipts missing")
    for p in parents:
        row=conn.execute("SELECT * FROM work_plan_dependency_receipts WHERE attempt_id=? AND parent_task_id=?",
                         (attempt_id,p["id"])).fetchone()
        if not row or not p["proof_current"] or not _same_plan(conn,task["id"],p["id"]) or row["parent_attempt_id"]!=p["current_attempt_id"]:
            raise ValueError("Cross-repository dependency proof not current")
        a=mission.get_attempt(conn,p["current_attempt_id"])
        if row["parent_project_id"]!=p["project_id"] or row["sha"]!=a["checkpoint_sha"]:
            raise ValueError("Cross-repository dependency checkpoint changed")


def dependency_receipts(conn, attempt_id):
    if not _ready(conn): return []
    return [dict(r) for r in conn.execute("SELECT * FROM work_plan_dependency_receipts WHERE attempt_id=? ORDER BY parent_task_id",(attempt_id,))]


def check_live_external(conn,task,attempt_id):
    """Re-observe foreign checkpoint on both sides of trusted proof execution."""
    validate_receipts(conn,task,attempt_id)
    for p in _cross_parents(conn,task):
        a,sha=_exact_external(conn,p)
        row=conn.execute("SELECT parent_attempt_id,sha FROM work_plan_dependency_receipts WHERE attempt_id=? AND parent_task_id=?",
                         (attempt_id,p["id"])).fetchone()
        if row["parent_attempt_id"]!=a["id"] or row["sha"]!=sha:
            raise ValueError("Cross-repository checkpoint changed")
