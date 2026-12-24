"""Contract tests with a deterministic fake CLI, real Git and real SQLite.

No Codex account, paid model, user's source tree, or network is accessed.
"""
import contextlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from agenthq import core, mission, runner


@unittest.skipUnless(os.name == "posix", "macOS/Linux runner")
class RunnerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.repo = self.root / "sample"
        self.trees = self.root / "trees"
        self.db = self.root / "test.sqlite"
        self.repo.mkdir()
        self.git("init", "-q")
        self.git("config", "user.name", "Synthetic Fixture")
        self.git("config", "user.email", "fixture@localhost")
        (self.repo / "readme").write_text("baseline\n")
        self.git("add", "readme")
        self.git("commit", "-qm", "Synthetic baseline")
        self.initial = self.git("rev-parse", "HEAD")
        with contextlib.closing(core.connect(str(self.db))) as conn:
            project = core.register(conn, str(self.repo))
            self.mid = mission.create_mission(conn, project["id"], "Synthetic mission")["id"]
            self.tid = mission.add_task(conn, self.mid, "Synthetic task", body="Runtime fixture")["id"]
        self.cli = self.root / "fake-codex"
        self.write_fake("Path('output.txt').write_text('done')")

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.repo), *args],
                                       env=runner._git_env(), text=True).strip()

    def write_fake(self, script):
        self.cli.write_text("#!" + sys.executable + "\n"
            "import sys, time, os, subprocess\nfrom pathlib import Path\n"
            "assert sys.argv[1:] == ['exec', '--sandbox', 'workspace-write', '--ephemeral', '-']\n"
            "assert 'Synthetic task' in sys.stdin.read()\n" + script + "\n")
        self.cli.chmod(0o700)

    def invoke(self, **kw):
        options = dict(allow_execute=True, project_root=self.repo, worktree_root=self.trees,
                       codex_bin=self.cli)
        options.update(kw)
        return runner.run_next(str(self.db), self.mid, "synthetic-operator", **options)

    def snapshot(self):
        with contextlib.closing(core.connect(str(self.db))) as conn:
            return mission.snapshot(conn, self.mid)

    def attempts(self):
        return sorted(self.snapshot()["attempts"], key=lambda a: a["id"])

    def requeue(self):
        with contextlib.closing(core.connect(str(self.db))) as conn:
            mission.requeue(conn, self.tid)

    def test_isolated_commit_and_review_not_verified(self):
        (self.repo / "local-only").write_text("not committed")
        result = self.invoke()
        self.assertEqual(result["status"], "review")
        self.assertIsNone(self.invoke())
        attempt, = self.attempts()
        tree = Path(attempt["worktree"])
        self.assertEqual((tree / "output.txt").read_text(), "done")
        self.assertFalse((tree / "local-only").exists())
        self.assertFalse((self.repo / "output.txt").exists())
        self.assertEqual(self.git("rev-parse", "HEAD"), self.initial)
        self.assertNotEqual(attempt["checkpoint_sha"], self.initial)
        self.assertEqual(self.git("-C", str(tree), "rev-parse", "HEAD"), attempt["checkpoint_sha"])
        self.assertEqual(self.git("-C", str(tree), "status", "--porcelain"), "")

    def test_timeout_preserves_checkpoint_and_retry_continues_in_new_tree(self):
        self.write_fake("Path('partial').write_text('phase one')\ntime.sleep(20)")
        self.assertEqual(self.invoke(timeout=0.6)["status"], "interrupted")
        first, = self.attempts()
        self.assertEqual((Path(first["worktree"]) / "partial").read_text(), "phase one")
        self.assertNotEqual(first["checkpoint_sha"], self.initial)
        # A stale process's uncommitted writes in the old worktree must never be adopted.
        (Path(first["worktree"]) / "late").write_text("old worker")
        self.requeue()
        self.write_fake("assert Path('partial').read_text() == 'phase one'\n"
                        "assert not Path('late').exists()\nPath('finished').write_text('phase two')")
        self.assertEqual(self.invoke()["status"], "review")
        _, second = self.attempts()
        self.assertNotEqual(first["worktree"], second["worktree"])
        self.assertEqual(self.git("-C", second["worktree"], "rev-parse", "HEAD^"), first["checkpoint_sha"])
        self.assertEqual(self.git("rev-parse", "HEAD"), self.initial)

    def test_nonzero_stdout_stderr_not_disclosed(self):
        self.write_fake("Path('partial').write_text('wip')\nprint('private-stdout')\n"
                        "print('private-stderr', file=sys.stderr)\nsys.exit(9)")
        self.assertEqual(self.invoke()["status"], "failed")
        snapshot = json.dumps(self.snapshot())
        self.assertNotIn("private-stdout", snapshot)
        self.assertNotIn("private-stderr", snapshot)
        self.assertIn("status 9", snapshot)
        self.assertFalse((self.repo / "partial").exists())

    def test_does_not_forward_unrelated_secrets_or_git_index(self):
        self.write_fake("assert 'AWS_SECRET_ACCESS_KEY' not in os.environ\n"
                        "assert 'GIT_INDEX_FILE' not in os.environ\n"
                        "assert 'AGENTHQ_DB' not in os.environ\nPath('clean').touch()")
        with mock.patch.dict(os.environ, {"AWS_SECRET_ACCESS_KEY": "fictional",
                                          "GIT_INDEX_FILE": str(self.repo / ".git/index"),
                                          "AGENTHQ_DB": str(self.db)}):
            self.assertEqual(self.invoke()["status"], "review")
        self.assertEqual(self.git("rev-parse", "HEAD"), self.initial)

    def test_sensitive_filename_never_staged(self):
        self.write_fake("Path('.env').write_text('synthetic token')")
        self.assertEqual(self.invoke()["status"], "blocked")
        attempt, = self.attempts()
        self.assertEqual(attempt["checkpoint_sha"], self.initial)
        self.assertNotIn(".env", self.git("-C", attempt["worktree"], "ls-files"))
        self.assertNotIn("synthetic token", json.dumps(self.snapshot()))

    def test_authorization_and_scope_before_claim(self):
        with self.assertRaises(PermissionError):
            self.invoke(allow_execute=False)
        with self.assertRaises(runner.RunnerError):
            self.invoke(worktree_root=self.repo / "unsafe")
        other = self.root / "another"
        subprocess.run(["git", "init", "-q", str(other)], check=True)
        with self.assertRaises(runner.RunnerError):
            self.invoke(project_root=other)
        self.assertEqual(self.attempts(), [])

    def test_fenced_worker_cannot_finish(self):
        self.write_fake("Path('partial').write_text('stale')\ntime.sleep(30)")
        original = mission.heartbeat
        calls = []
        def lose(conn, task, token, **kw):
            calls.append(kw)
            return len(calls) < 2 and original(conn, task, token, **kw)
        started = time.monotonic()
        with mock.patch.object(mission, "heartbeat", side_effect=lose):
            with self.assertRaises(runner.LeaseLost):
                self.invoke(lease_seconds=2)
        self.assertLess(time.monotonic() - started, 10)
        attempt, = self.attempts()
        self.assertEqual(attempt["status"], "running")
        self.assertEqual(attempt["checkpoint_sha"], self.initial)
        self.assertFalse((self.repo / "partial").exists())

    def test_heartbeat_renews_a_live_process(self):
        self.write_fake("time.sleep(2.4)\nPath('later').write_text('done')")
        with mock.patch.object(mission, "heartbeat", wraps=mission.heartbeat) as heartbeat:
            self.assertEqual(self.invoke(lease_seconds=2)["status"], "review")
        self.assertGreaterEqual(heartbeat.call_count, 4)

    def test_swapped_prior_worktree_rejected(self):
        self.write_fake("sys.exit(1)")
        self.invoke()
        attempt, = self.attempts()
        tree = Path(attempt["worktree"])
        tree.rename(tree.with_name("retained-original"))
        tree.symlink_to(self.repo, target_is_directory=True)
        self.requeue()
        self.assertEqual(self.invoke()["status"], "blocked")
        self.assertEqual(self.git("rev-parse", "HEAD"), self.initial)

    def test_explicit_retries_obey_persistent_attempt_budget(self):
        self.write_fake("sys.exit(1)")
        for i in range(3):
            self.assertEqual(self.invoke()["status"], "failed")
            self.assertIsNone(self.invoke())
            if i < 2:
                self.requeue()
        with self.assertRaises(ValueError):
            self.requeue()
        self.assertEqual(len(self.attempts()), 3)
        self.assertIsNone(self.invoke())

    def test_sigterm_checkpoints_only_the_supervised_child(self):
        # The test runner must not receive signals. Invoke the supervisor in a
        # disposable Python process and stop it once its own child is running.
        self.write_fake("Path('partial').write_text('interrupted')\ntime.sleep(30)")
        script = ("from agenthq.runner import run_next; import sys; "
                  "run_next(sys.argv[1],int(sys.argv[2]),'synthetic-operator',"
                  "allow_execute=True,project_root=sys.argv[3],worktree_root=sys.argv[4],"
                  "codex_bin=sys.argv[5])")
        import signal
        proc = subprocess.Popen([sys.executable, "-c", script, str(self.db), str(self.mid),
                                 str(self.repo), str(self.trees), str(self.cli)],
                                cwd=Path(runner.__file__).resolve().parents[1],
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
        try:
            for _ in range(100):
                if list(self.trees.glob("*/partial")):
                    break
                time.sleep(0.03)
            else:
                self.fail("Synthetic worker did not start")
            proc.send_signal(signal.SIGTERM)
            self.assertEqual(proc.wait(timeout=5), 0)
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=5)
        attempt, = self.attempts()
        self.assertEqual(attempt["status"], "interrupted")
        self.assertNotEqual(attempt["checkpoint_sha"], self.initial)
