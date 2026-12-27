"""Deterministic fake Codex workers; real concurrent claims, commits and proof.

The stub is an intentionally synthetic executable, never a real model call.
"""
import contextlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from agenthq import core, mission, supervisor


@unittest.skipUnless(os.name == "posix", "macOS/Linux supervisor")
class SupervisorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.repo = self.root / "sample"
        self.trees = self.root / "trees"
        self.db = self.root / "test.sqlite"
        self.cli = self.root / "fake-codex"
        self.repo.mkdir()
        self.git("init", "-q")
        self.git("config", "user.name", "Synthetic Fixture")
        self.git("config", "user.email", "fixture@localhost")
        (self.repo / "readme").write_text("baseline\n")
        (self.repo / "tests").mkdir()
        (self.repo / "tests/test_parent.py").write_text(
            "import unittest\nfrom pathlib import Path\n"
            "class Parent(unittest.TestCase):\n"
            " def test_parent(self): self.assertEqual(Path('parent.txt').read_text(), 'parent')\n")
        (self.repo / "tests/test_child.py").write_text(
            "import unittest\nfrom pathlib import Path\n"
            "class Child(unittest.TestCase):\n"
            " def test_child(self): self.assertEqual(Path('child.txt').read_text(), 'child')\n")
        self.git("add", ".")
        self.git("commit", "-qm", "Synthetic baseline")
        self.initial = self.git("rev-parse", "HEAD")
        with contextlib.closing(core.connect(str(self.db))) as conn:
            p = core.register(conn, str(self.repo))
            self.mid = mission.create_mission(conn, p["id"], "Concurrent synthetic mission")["id"]
        self.fake("Path('output').write_text('done')")

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.repo), *args], text=True).strip()

    def fake(self, script):
        self.cli.write_text("#!" + sys.executable + "\n"
            "from pathlib import Path\nimport sys, time, os, json, fcntl\n"
            "assert sys.argv[1:] == ['exec', '--sandbox', 'workspace-write', '--ephemeral', '--json', '-']\n"
            "prompt = sys.stdin.read()\n" + script + "\n")
        self.cli.chmod(0o700)

    def add(self, title, depends_on=(), checks=()):
        with contextlib.closing(core.connect(str(self.db))) as conn:
            return mission.add_task(conn, self.mid, title, depends_on=depends_on, checks=checks)["id"]

    def snapshot(self):
        with contextlib.closing(core.connect(str(self.db))) as conn:
            return mission.snapshot(conn, self.mid)

    def run_supervisor(self, **kw):
        options = dict(allow_execute=True, project_root=self.repo, worktree_root=self.trees,
                       codex_bin=self.cli, workers=3, timeout=15)
        options.update(kw)
        return supervisor.supervise_mission(str(self.db), self.mid, "synthetic", **options)

    def test_six_real_concurrent_slots_and_no_duplicate_claims(self):
        for i in range(8):
            self.add("Synthetic task %d" % i)
        meter = self.root / "meter.json"
        meter.write_text('{"active":0,"peak":0,"runs":0}')
        # A file barrier proves the first six fake CLI processes are all live.
        self.fake("meter = Path(%r)\n" % str(meter) +
            "def change(n):\n"
            " with meter.open('r+') as f:\n"
            "  fcntl.flock(f, fcntl.LOCK_EX)\n"
            "  d = json.load(f); d['active'] += n\n"
            "  if n > 0: d['runs'] += 1\n"
            "  d['peak'] = max(d['active'], d['peak'])\n"
            "  f.seek(0); json.dump(d, f); f.truncate(); f.flush()\n"
            "  return d\n"
            "change(1)\n"
            "try:\n"
            " stop = time.monotonic() + 8\n"
            " while change(0)['peak'] < 6 and time.monotonic() < stop: time.sleep(0.03)\n"
            " assert change(0)['peak'] == 6\n"
            " Path('output').write_text('done')\n time.sleep(0.1)\n"
            "finally: change(-1)\n")
        report = self.run_supervisor(workers=6)
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["launched"], 8)
        self.assertEqual(report["counts"]["review"], 8)
        self.assertEqual(report["counts"]["verified"], 0)
        self.assertEqual(json.loads(meter.read_text()), {"active": 0, "peak": 6, "runs": 8})
        attempts = self.snapshot()["attempts"]
        self.assertEqual(len(attempts), 8)
        self.assertEqual(len({a["task_id"] for a in attempts}), 8)
        self.assertEqual(len({a["worktree"] for a in attempts}), 8)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.initial)

    def test_verified_dependency_unlock_with_actual_checker(self):
        a = self.add("Parent", checks=[{"argv": ["python3", "-m", "unittest", "discover",
                                                "-s", "tests", "-p", "test_parent.py"], "timeout": 5}])
        b = self.add("Child", depends_on=[a], checks=[{"argv": ["python3", "-m", "unittest", "discover",
                                                "-s", "tests", "-p", "test_child.py"], "timeout": 5}])
        self.fake("if 'Task: Parent' in prompt:\n Path('parent.txt').write_text('parent')\n"
                  "elif 'Task: Child' in prompt:\n assert Path('parent.txt').read_text() == 'parent'\n Path('child.txt').write_text('child')\n"
                  "else: raise RuntimeError('wrong task')")
        report = self.run_supervisor(workers=6, max_launches=2, allow_verify=True)
        self.assertEqual(report["reason"], "complete")
        self.assertEqual(report["counts"]["verified"], 2)
        self.assertEqual(report["launched"], 2)
        snap = self.snapshot()
        self.assertEqual(len(snap["evidence"]), 2)
        self.assertTrue(all(e["passed"] for e in snap["evidence"]))
        self.assertEqual([r["task_id"] for r in report["results"]], [a, b])
        self.assertFalse((self.repo / "parent.txt").exists())
        self.assertFalse((self.repo / "child.txt").exists())

    def test_failed_attempt_not_retried_and_dependent_not_run(self):
        a = self.add("Fail")
        self.add("Dependent", depends_on=[a])
        self.add("Independent")
        self.fake("if 'Task: Fail' in prompt: sys.exit(9)\nPath('done').touch()")
        report = self.run_supervisor()
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["counts"]["failed"], 1)
        self.assertEqual(report["counts"]["queued"], 1)
        self.assertEqual(report["counts"]["review"], 1)
        self.assertEqual(report["launched"], 2)

    def test_failed_proof_never_unlocks_dependency(self):
        a = self.add("Parent", checks=[{"argv": ["python3", "-m", "unittest", "discover",
                                               "-s", "tests", "-p", "test_parent.py"], "timeout": 5}])
        self.add("Child", depends_on=[a])
        self.fake("Path('parent.txt').write_text('wrong')")
        report = self.run_supervisor(allow_verify=True)
        self.assertEqual(report["counts"]["failed"], 1)
        self.assertEqual(report["counts"]["queued"], 1)
        self.assertEqual(report["launched"], 1)
        self.assertFalse(self.snapshot()["evidence"][0]["passed"])

    def test_proof_opt_in_and_launch_limit(self):
        for _ in range(4):
            self.add("Synthetic task", checks=[{"argv": ["git", "diff", "--check"]}])
        with self.assertRaises(PermissionError):
            self.run_supervisor(allow_execute=False)
        with self.assertRaises(ValueError):
            self.run_supervisor(workers=7)
        self.assertEqual(self.snapshot()["attempts"], [])
        report = self.run_supervisor(workers=6, max_launches=2)
        self.assertEqual(report["reason"], "launch_limit")
        self.assertEqual(report["launched"], 2)
        self.assertEqual(report["counts"]["review"], 2)
        self.assertEqual(report["counts"]["queued"], 2)
        self.assertEqual(self.snapshot()["evidence"], [])

    def test_supervisor_signal_drains_owned_children_and_checkpoints(self):
        for _ in range(3):
            self.add("Long task")
        self.fake("Path('partial').write_text('saved')\ntime.sleep(30)")
        code = ("from agenthq.supervisor import supervise_mission; import sys, json; "
                "print(json.dumps(supervise_mission(sys.argv[1],int(sys.argv[2]),'synthetic',"
                "allow_execute=True,workers=2,project_root=sys.argv[3],worktree_root=sys.argv[4],"
                "codex_bin=sys.argv[5],timeout=30)))")
        proc = subprocess.Popen([sys.executable, "-c", code, str(self.db), str(self.mid),
                                 str(self.repo), str(self.trees), str(self.cli)],
                                cwd=Path(supervisor.__file__).resolve().parents[1], stdout=subprocess.PIPE)
        try:
            for _ in range(200):
                if len(list(self.trees.glob("*/partial"))) == 2:
                    break
                time.sleep(0.03)
            else:
                self.fail("Synthetic worker processes did not reach running state")
            proc.send_signal(signal.SIGTERM)
            stdout, _ = proc.communicate(timeout=8)
            self.assertEqual(proc.returncode, 0)
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.communicate(timeout=8)
        report = json.loads(stdout)
        self.assertEqual(report["reason"], "cancelled")
        self.assertEqual(report["counts"]["interrupted"], 2)
        self.assertEqual(report["counts"]["queued"], 1)
        for a in self.snapshot()["attempts"]:
            self.assertNotEqual(a["checkpoint_sha"], self.initial)
            self.assertEqual((Path(a["worktree"]) / "partial").read_text(), "saved")
        self.assertEqual(self.git("rev-parse", "HEAD"), self.initial)

    def test_cancellation_during_proof_leaves_review_no_evidence(self):
        marker = self.root / "proof-start"
        self.add("Slow proof", checks=[{"argv": ["python3", "-m", "unittest", "discover",
                                                "-s", "tests", "-p", "test_slow.py"], "timeout": 20}])
        slow = ("import unittest, time\nfrom pathlib import Path\n"
                "class Slow(unittest.TestCase):\n"
                " def test_slow(self):\n  Path(%r).touch()\n  time.sleep(20)\n" % str(marker))
        self.fake("Path('tests/test_slow.py').write_text(%r)" % slow)
        cancel = threading.Event()
        def mark():
            for _ in range(200):
                if marker.exists():
                    break
                time.sleep(0.03)
            cancel.set()
        timer = threading.Thread(target=mark)
        timer.start()
        self.addCleanup(timer.join)
        report = self.run_supervisor(allow_verify=True, cancel_event=cancel, timeout=12)
        self.assertTrue(marker.exists())
        self.assertEqual(report["reason"], "cancelled")
        self.assertEqual(report["counts"]["review"], 1)
        self.assertEqual(self.snapshot()["evidence"], [])
        self.assertIn("cancel", report["results"][0]["verification_message"].lower())

    def test_deadline_stops_launches_and_retains_partial_attempts(self):
        for _ in range(3):
            self.add("Long task")
        self.fake("Path('partial').write_text('saved')\ntime.sleep(30)")
        report = self.run_supervisor(workers=1, timeout=1.5)
        self.assertEqual(report["reason"], "deadline")
        self.assertEqual(report["counts"]["interrupted"], 1)
        self.assertEqual(report["counts"]["queued"], 2)
        self.assertEqual(report["launched"], 1)
        self.assertLess(report["elapsed_seconds"], 8)
        attempt, = self.snapshot()["attempts"]
        self.assertEqual((Path(attempt["worktree"]) / "partial").read_text(), "saved")
        self.assertNotEqual(attempt["checkpoint_sha"], self.initial)
