"""Bounded local coordination of real, separately fenced Codex attempts.

No hidden retries or approvals. With a distinct verification opt-in, run the
independent proof checker only for attempts completed by this invocation.
"""
import contextlib
import math
import os
import signal
import threading
import time
import uuid
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

from agenthq import core, mission, proof, runner


@contextlib.contextmanager
def _signal_flag():
    """Handle terminal cancellation in the coordinator, not worker threads."""
    received = [False]
    def mark(_signum, _frame):
        # Do not lock or join in a signal handler.
        received[0] = True
    previous = {}
    if threading.current_thread() is threading.main_thread():
        for sig in (signal.SIGINT, signal.SIGTERM):
            previous[sig] = signal.signal(sig, mark)
    try:
        yield received
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def _slot(db_path, mission_id, owner, project_root, worktree_root, deadline,
          lease_seconds, codex_bin, cancel, allow_verify):
    remaining = deadline - time.monotonic()
    if remaining <= 0 or cancel.is_set():
        return None
    task = runner.run_next(db_path, mission_id, owner, project_root=project_root,
                           worktree_root=worktree_root, allow_execute=True, timeout=remaining,
                           lease_seconds=lease_seconds, codex_bin=codex_bin, cancel_event=cancel)
    if task is None:
        return None
    tid, aid = task["id"], task["runner_attempt_id"]
    result = {"task_id": tid, "attempt_id": aid, "runner_message": task["runner_message"]}
    with contextlib.closing(core.connect(os.fspath(db_path))) as conn:
        attempt = mission.get_attempt(conn, aid)
        if allow_verify and attempt["status"] == "review":
            if cancel.is_set() or time.monotonic() >= deadline:
                result["verification_message"] = "Review retained; supervisor stopping"
            else:
                try:
                    proof.verify_task(conn, tid, allow_execute=True, cancel_event=cancel,
                                      deadline=deadline, expected_attempt_id=aid)
                except proof.ProofError as exc:
                    # ProofError diagnostics are fixed strings, never process output.
                    result["verification_message"] = str(exc)
                except ValueError:
                    result["verification_message"] = "Verification state changed; inspect current attempt"
        result["status"] = mission.get_attempt(conn, aid)["status"]
    return result


def supervise_mission(db_path, mission_id, owner, *, project_root, worktree_root,
                      workers=1, allow_execute=False, allow_verify=False, timeout=1800,
                      max_launches=100, lease_seconds=60, codex_bin="codex", cancel_event=None):
    """Run at most six slots until there is no further runnable work.

    The supervisor only schedules new claims and newly reviewed attempts of its
    own workers. It does not repair failed jobs or claim existing review work.
    Explicit requeue/verify commands remain available to the operator. Deadline
    and terminal signals stop new launches and cooperatively end child groups;
    bounded Git setup/checkpoint cleanup may finish after the deadline.
    """
    if allow_execute is not True:
        raise PermissionError("Explicit local execution authorization is required")
    if type(allow_verify) is not bool:
        raise ValueError("Invalid verification authorization")
    if type(workers) is not int or not 1 <= workers <= 6:
        raise ValueError("worker count must be between 1 and 6")
    if type(max_launches) is not int or not 1 <= max_launches <= 1000:
        raise ValueError("launch limit must be between 1 and 1000")
    if not isinstance(owner, str) or not owner.strip() or len(owner) > 110 or "\x00" in owner:
        raise ValueError("Invalid supervisor name")
    if not math.isfinite(timeout) or not 0 < timeout <= 86400:
        raise ValueError("Invalid supervisor timeout")
    cancel = cancel_event if cancel_event is not None else threading.Event()
    start = time.monotonic()
    deadline = start + timeout
    results, errors = [], []
    reservations = 0
    active = {}
    available = set(range(1, workers + 1))
    run_id = uuid.uuid4().hex[:12]
    owners = {slot: "%s/%s/%d" % (owner, run_id, slot) for slot in available}
    generation = 0
    last_scanned = dict.fromkeys(available, -1)
    reason = "idle"

    def fill(executor):
        nonlocal reservations
        # Reserve launch budget before each claim to prevent overshoot even
        # when threads are delayed opening their independent SQLite connection.
        while available and reservations < max_launches and not cancel.is_set() and time.monotonic() < deadline:
            eligible = [slot for slot in available if last_scanned[slot] < generation]
            if not eligible:
                break
            slot = min(eligible)
            available.remove(slot)
            future = executor.submit(_slot, db_path, mission_id, owners[slot],
                                     project_root, worktree_root, deadline, lease_seconds,
                                     codex_bin, cancel, allow_verify)
            active[future] = (slot, generation)
            reservations += 1

    with _signal_flag() as received:
        # Validate scope and pin a single actual base before starting workers.
        runner._prepare(db_path, mission_id, project_root, worktree_root, codex_bin,
                        allow_execute, timeout, lease_seconds)
        with ThreadPoolExecutor(max_workers=workers) as executor:
            if not received[0]:
                fill(executor)
            while active:
                if received[0] or cancel.is_set():
                    if reason == "idle":
                        reason = "cancelled"
                    cancel.set()
                if time.monotonic() >= deadline:
                    if reason == "idle":
                        reason = "deadline"
                    cancel.set()
                done, _ = wait(active, timeout=0.1, return_when=FIRST_COMPLETED)
                for future in sorted(done, key=lambda f: active[f]):
                    slot, scanned = active.pop(future)
                    available.add(slot)
                    try:
                        result = future.result()
                    except Exception as exc:
                        # Unexpected exceptions may follow a claim. Conservatively
                        # keep its reservation; do not pretend a task completed.
                        errors.append({"slot": slot, "message":
                            "Worker lost its lease; inspect attempt state" if isinstance(exc, runner.LeaseLost)
                            else "Worker did not finish normally; inspect local mission"})
                        reason = "error"
                        cancel.set()
                        continue
                    if result is None:
                        reservations -= 1
                        last_scanned[slot] = scanned
                    else:
                        results.append(result)
                        generation += 1
                # A slot which found no task waits for another worker to finish;
                # no repeated empty polls and no need to wait for external agents.
                if done and not received[0] and not cancel.is_set():
                    fill(executor)

        if reason == "idle" and (received[0] or cancel.is_set()):
            reason = "cancelled"
        if reason == "idle" and time.monotonic() >= deadline:
            reason = "deadline"

    with contextlib.closing(core.connect(os.fspath(db_path))) as conn:
        final = mission.snapshot(conn, mission_id)
    states = ("queued", "running", "review", "verified", "interrupted", "failed", "blocked")
    counts = dict.fromkeys(states, 0)
    counts["total"] = len(final["tasks"])
    for task in final["tasks"]:
        counts[task["status"]] += 1
    if reason == "idle":
        if counts["total"] and counts["verified"] == counts["total"]:
            reason = "complete"
        elif reservations >= max_launches and counts["queued"]:
            reason = "launch_limit"
    # Count actual persisted claims, including a failed worker that threw after
    # claiming. Reservations were a conservative scheduler budget, not evidence.
    launched = sum(a["owner"] in owners.values() for a in final["attempts"])
    return {"mission_id": mission_id, "reason": reason, "launched": launched,
            "counts": counts, "results": sorted(results, key=lambda r: r["attempt_id"]),
            "errors": errors, "elapsed_seconds": round(time.monotonic() - start, 3)}
