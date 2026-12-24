#!/usr/bin/env python3
"""Reproduce an interrupted worker and independently verified retry, without an account.

The worker executable is synthetic. Git, worktrees, leases, subprocess interruption,
unit tests, SQLite evidence and the measured durations are real local operations.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agenthq import core, mission, proof, runner

CHECK = ["python3", "-m", "unittest", "discover", "-s", "tests"]
FIXTURE_WORKER = """#!/usr/bin/env python3
from pathlib import Path
import sys, time
if sys.argv[1:] != ["exec", "--sandbox", "workspace-write", "--ephemeral", "-"]:
    raise SystemExit(2)
sys.stdin.read()
p = Path("counter.py")
state = p.read_text()
stages = ["COUNT = 0\\n", "COUNT = 1\\n", "COUNT = 2\\n", "COUNT = 3\\n"]
index = stages.index(state)
p.write_text(stages[index + 1])
if index == 0:
    time.sleep(120)  # intentionally interrupted by the real supervisor's timeout
"""


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def git(repo, *args):
    # Explicit -C is not sufficient with a caller's GIT_DIR or GIT_INDEX_FILE.
    # This synthetic demo must never stage or commit into the contributor's repo.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_TERMINAL_PROMPT="0")
    return subprocess.check_output(
        ["git", "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgSign=false",
         "-c", "user.name=Demo Fixture", "-c", "user.email=fixture@localhost",
         "-C", str(repo), *args], env=env, stderr=subprocess.STDOUT).decode().strip()


def race(db, repo, workers=6):
    """Simultaneously claim one independent job, with a connection per worker."""
    with closing(core.connect(str(db))) as conn:
        proj = core.register(conn, str(repo))
        mid = mission.create_mission(conn, proj["id"], "Claim contention")["id"]
        mission.add_task(conn, mid, "Single available job")
    gate = threading.Barrier(workers)

    def try_claim(n):
        with closing(core.connect(str(db))) as conn:
            gate.wait(timeout=15)
            return mission.claim_next(conn, mid, "worker-%d" % n) is not None

    with ThreadPoolExecutor(max_workers=workers) as pool:
        winners = sum(pool.map(try_claim, range(workers)))
    with closing(core.connect(str(db))) as conn:
        attempts = len(mission.snapshot(conn, mid)["attempts"])
    require(winners == attempts == 1, "The claim race did not yield one owner")
    return dict(concurrent_workers=workers, winners=winners, recorded_attempts=attempts)


def run(base):
    start = time.monotonic()
    repo = base / "example"
    repo.mkdir()
    git(repo, "init", "--quiet")
    (repo / "tests").mkdir()
    (repo / "counter.py").write_text("COUNT = 0\n")
    (repo / "tests" / "test_answer.py").write_text(
        "import unittest\nfrom counter import COUNT\n\n"
        "class CounterTest(unittest.TestCase):\n"
        "    def test_completed_value(self):\n        self.assertEqual(COUNT, 3)\n")
    git(repo, "add", "tests", "counter.py")
    git(repo, "commit", "-qm", "Synthetic starting point")
    initial = git(repo, "rev-parse", "HEAD")
    fake = base / "fixture-codex"
    fake.write_text(FIXTURE_WORKER)
    fake.chmod(0o700)
    db = base / "missions.db"
    with closing(core.connect(str(db))) as conn:
        project = core.register(conn, str(repo))
        mid = mission.create_mission(conn, project["id"], "Recover a counter fix")["id"]
        tid = mission.add_task(conn, mid, "Correct the counter",
                               checks=[{"argv": CHECK, "timeout": 15}])["id"]
        trace = []

        def observe(expected):
            actual = mission.get_task(conn, tid)["status"]
            require(actual == expected, "Expected %s; observed %s" % (expected, actual))
            trace.append(actual)

        def work(owner, timeout):
            result = runner.run_next(str(db), mid, owner, project_root=repo,
                                     worktree_root=base / "worktrees", allow_execute=True,
                                     timeout=timeout, lease_seconds=10, codex_bin=str(fake))
            require(result is not None, "No task claimed")
            return mission.get_attempt(conn, result["current_attempt_id"])

        observe("queued")
        stopped = work("fixture-first", 1.0)
        observe("interrupted")
        require(git(repo, "show", stopped["checkpoint_sha"] + ":counter.py") == "COUNT = 1",
                "Interrupted edit not checkpointed")
        mission.requeue(conn, tid)
        incorrect = work("fixture-second", 10)
        observe("review")
        require(git(repo, "rev-parse", incorrect["checkpoint_sha"] + "^") == stopped["checkpoint_sha"],
                "Retry did not inherit the interrupted revision")
        proof.verify_task(conn, tid, allow_execute=True)
        observe("failed")
        mission.requeue(conn, tid)
        corrected = work("fixture-third", 10)
        observe("review")
        require(git(repo, "rev-parse", corrected["checkpoint_sha"] + "^") == incorrect["checkpoint_sha"],
                "Second retry did not inherit the failed revision")
        proof.verify_task(conn, tid, allow_execute=True)
        observe("verified")
        snapshot = mission.snapshot(conn, mid)
        evidence = snapshot["evidence"]
        require([e["sha"] for e in evidence] == [incorrect["checkpoint_sha"], corrected["checkpoint_sha"]],
                "Proof is missing or bound to the wrong change")
        require([e["passed"] for e in evidence] == [False, True], "Unexpected proof verdicts")
        require(git(repo, "rev-parse", "HEAD") == initial and not git(repo, "status", "--porcelain"),
                "Original checkout changed")
        require(snapshot["missions"][0]["verified_count"] == 1, "Wrong completion count")
    return dict(worker="synthetic CLI (no model, account, API calls or tokens)", states=trace,
                attempts=len(snapshot["attempts"]), verified_tasks=1,
                original_checkout_unchanged=True, evidence=evidence,
                claim_race=race(base / "race.db", repo),
                elapsed_seconds=round(time.monotonic() - start, 3))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keep", metavar="NEW_DIRECTORY", type=Path,
                        help="keep the fixture DB and worktrees in a NEW directory")
    args = parser.parse_args()
    if args.keep:
        base = args.keep.expanduser().resolve()
        try:
            base.mkdir(mode=0o700)
        except FileExistsError:
            parser.error("--keep requires a new directory; existing data is never overwritten")
        result = run(base)
        result["database"] = str(base / "missions.db")
    else:
        with tempfile.TemporaryDirectory(prefix="agent-hq-demo-") as tmp:
            result = run(Path(tmp).resolve())
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
