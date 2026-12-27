"""Bounded plan scheduling over the existing supervised local runner."""
import contextlib
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import math
from pathlib import Path
import threading
import time
import uuid

from agenthq import core, mission, planner, runner, supervisor


def run_plan(db_path, plan_id, digest, *, worktree_root, owner="plan",
             workers=1, timeout=1800, max_launches=100, allow_execute=False,
             allow_verify=False, allow_repair=False, codex_bin="codex",
             lease_seconds=60, cancel_event=None):
    if allow_execute is not True:
        raise PermissionError("Explicit plan execution authorization required")
    if type(allow_verify) is not bool or type(allow_repair) is not bool or (allow_repair and not allow_verify):
        raise ValueError("Automatic repair requires separate check and repair authorization")
    mission._integer(workers,"worker count",1,6)
    mission._integer(max_launches,"launch budget",1,1000)
    mission._text(owner,"supervisor owner",80,True)
    if type(timeout) not in (int,float) or not math.isfinite(timeout) or not 0<timeout<=86400:
        raise ValueError("Invalid run deadline")
    if cancel_event is not None and cancel_event.is_set():
        return {"plan_id":plan_id,"reason":"cancelled","launched":0,"results":[]}
    root=Path(worktree_root).expanduser().resolve()
    # Full reviewed digest, all scope tokens, and actual local bases must match
    # before any workers claim work. No implicit repo discovery or network.
    with contextlib.closing(core.connect(db_path)) as conn:
        plan=planner.inspect_plan(conn,plan_id)
        if digest!=plan["digest"]:
            raise ValueError("Reviewed plan digest does not match")
        repos=planner.repositories(conn,plan_id)
        paths={r["id"]:planner._repo(conn,r) for r in repos}
    if any(root==p or p in root.parents or root in p.parents for p in paths.values()):
        raise ValueError("Choose a worktree root outside every planned repository")
    roots={mid:root/("project-%d"%mid) for mid in paths}
    if any(target.resolve()!=target or any(target==p or p in target.parents or target in p.parents for p in paths.values())
           for target in roots.values()):
        raise ValueError("Worktree destination must not alias any registered repository")
    if len({runner._gitdir(p) for p in paths.values()})!=len(paths):
        raise ValueError("Planned repositories must have distinct Git stores")
    for mid in paths:
        runner._prepare(db_path,mid,paths[mid],roots[mid],codex_bin,True,timeout,lease_seconds)
    cancel=cancel_event if cancel_event is not None else threading.Event()
    run_id=uuid.uuid4().hex[:12]
    start=time.monotonic(); deadline=start+timeout
    results=[]; errors=[]; slots={}; launched=0; reason="idle"
    available=set(range(1,workers+1))
    owners={slot:"%s/%s/%d"%(owner,run_id,slot) for slot in available}
    def inspect():
        with contextlib.closing(core.connect(db_path)) as conn:
            return planner.inspect_plan(conn,plan_id)
    def repair(result):
        # Only concrete failed acceptance evidence on *this supervisor's*
        # latest attempt is repairable. Interruptions and unsafe preconditions
        # stay escalated; never retry failed worker output blindly.
        if not allow_repair or result["status"]!="failed":
            return False
        with contextlib.closing(core.connect(db_path)) as conn:
            t=mission.get_task(conn,result["task_id"])
            a=mission.get_attempt(conn,result["attempt_id"])
            failed=conn.execute("SELECT 1 FROM mission_evidence WHERE attempt_id=? AND sha=? AND passed=0",
                                (a["id"],a["checkpoint_sha"])).fetchone()
            if (not failed or not a["checkpoint_sha"] or a["owner"] not in owners.values()
                    or t["attempt_count"]>=t["max_attempts"] or t["current_attempt_id"]!=a["id"]):
                return False
            mission.requeue(conn,t["id"],expected_attempt=a["id"])
            return True

    with supervisor._signal_flag() as received, ThreadPoolExecutor(max_workers=workers) as pool:
        while True:
            if received[0] or cancel.is_set():
                if reason=="idle": reason="cancelled"
                cancel.set()
            elif time.monotonic()>=deadline:
                if reason=="idle": reason="deadline"
                cancel.set()
            if not cancel.is_set():
                snap=inspect()
                # Per-repo reservations prevent overscheduling; actual claims
                # remain atomic even if another local operator is running.
                permits={mid:0 for mid in paths}
                for slot,mid in slots.values(): permits[mid]+=1
                ready={mid:0 for mid in paths}
                for t in snap["nodes"]:
                    if t["ready"]:ready[t["mission_id"]]+=1
                while available and launched+len(slots)<max_launches:
                    target=next((mid for mid in sorted(paths) if ready[mid]>permits[mid]),None)
                    if target is None:break
                    slot=min(available); available.remove(slot); permits[target]+=1
                    future=pool.submit(supervisor._slot,db_path,target,owners[slot],paths[target],roots[target],
                                       deadline,lease_seconds,codex_bin,cancel,allow_verify)
                    slots[future]=(slot,target)
            if not slots:break
            done,_=wait(slots,timeout=.1,return_when=FIRST_COMPLETED)
            for future in sorted(done,key=lambda f:slots[f]):
                slot,_=slots.pop(future); available.add(slot)
                try:
                    result=future.result()
                    if result is None:continue
                    launched+=1
                    if not cancel.is_set() and not received[0] and time.monotonic()<deadline and launched+len(slots)<max_launches:
                        result["repair_queued"]=repair(result)
                    results.append(result)
                except Exception:
                    errors.append({"slot":slot,"message":"Worker or proof did not finish normally; inspect current attempts"})
                    reason="error";cancel.set()
    final=inspect()
    if errors: reason="error"
    elif reason=="idle":
        if final["complete"]:reason="complete"
        elif launched>=max_launches:reason="launch_limit"
        else:reason="attention"
    attention=[dict(task_id=t["task_id"],key=t["key"],status=t["status"],
                    reason="retry budget exhausted" if t["attempt_count"]>=t["max_attempts"] and t["status"] in
                    ("failed","interrupted","blocked") else
                    "awaiting human acceptance" if t["proof_current"] and t["require_acceptance"] and t["human_acceptance"]!="accepted" else
                    "awaiting independent proof" if t["status"]=="review" else
                    "waiting for prerequisites" if t["status"]=="queued" and not t["ready"] else
                    "operator review required")
               for t in final["nodes"] if not t["proof_current"] or (t["require_acceptance"] and t["human_acceptance"]!="accepted")]
    return dict(plan_id=plan_id,digest=digest,reason=reason,launched=launched,results=results,errors=errors,
                attention=attention,verified=sum(t["proof_current"] for t in final["nodes"]),
                total=len(final["nodes"]),elapsed_seconds=round(time.monotonic()-start,3))
