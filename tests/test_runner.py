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
            "assert sys.argv[1:] == ['exec', '--sandbox', 'workspace-write', '--ephemeral', '--json', '-']\n"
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

    def test_darwin_group_inventory_requires_only_the_same_exited_leader(self):
        proc = mock.Mock(pid=421, returncode=None)
        denied = PermissionError(1, "denied")
        with mock.patch("sys.platform", "darwin"), mock.patch("ctypes.CDLL") as library, \
                mock.patch.object(runner.owned_lifecycle, "peek_exit", return_value=0) as peek:
            for pids, expected in [([], False), ([422], False), ([421, 422], False), ([421], True)]:
                def inventory(kind, group, output, size):
                    self.assertEqual((kind, group), (2, proc.pid))
                    output[:len(pids)] = pids
                    return 4 * len(pids)
                library.return_value.proc_listpids.side_effect = inventory
                self.assertIs(runner.owned_lifecycle._darwin_exited_group(proc, denied), expected)
            peek.side_effect = [0, None]
            self.assertFalse(runner.owned_lifecycle._darwin_exited_group(proc, denied))

    def test_observe_keeps_exited_and_signaled_children_waitable(self):
        import signal
        for expected in (42, -signal.SIGKILL):
            code = "raise SystemExit(42)" if expected == 42 else "import time; time.sleep(10)"
            with subprocess.Popen([sys.executable, "-c", code]) as child:
                if expected < 0:
                    child.kill()
                self.assertEqual(runner._wait_child(child, 5), expected)
                self.assertEqual(runner._wait_child(child, 0), expected)
                self.assertIsNone(child.returncode)
                self.assertEqual(child.wait(timeout=5), expected)

    def test_denied_group_signal_even_with_direct_exit_is_uncertain(self):
        import signal
        proc = mock.Mock(pid=1234, returncode=None)
        proc.wait.return_value = -signal.SIGTERM
        proc.poll.return_value = -signal.SIGTERM
        with mock.patch.object(runner, "_wait_child", return_value=-signal.SIGTERM), \
                mock.patch.object(runner.os, "killpg", side_effect=PermissionError(1, "denied")) as group:
            with self.assertRaises(runner.CleanupUncertain):runner._stop_group(proc)
        self.assertEqual(group.call_args_list, [mock.call(1234, signal.SIGKILL)])
        proc.kill.assert_not_called()

    def test_denied_termination_of_live_leader_fails_closed(self):
        import signal
        proc = mock.Mock(pid=1234, returncode=None)
        proc.wait.return_value = -signal.SIGKILL
        proc.poll.return_value = None
        with mock.patch.object(runner, "_wait_child", side_effect=subprocess.TimeoutExpired("owned worker", .5)), \
                mock.patch.object(runner.os, "killpg", side_effect=PermissionError(1, "denied")):
            with self.assertRaises(runner.RunnerError):
                runner._stop_group(proc)
        proc.kill.assert_not_called()

    def test_natural_direct_exit_and_eof_do_not_signal(self):
        with mock.patch.object(runner.os,"killpg",side_effect=AssertionError("unexpected group signal")), \
                mock.patch.object(runner.os,"kill",side_effect=AssertionError("unexpected PID signal")):
            result=self.invoke()
        self.assertEqual(result["status"],"review")
        events=self.snapshot()["events"]
        self.assertEqual([e["metadata"].get("exit_scope") for e in events if e["kind"]=="runtime_stopped"],
                         ["direct_child_eof"])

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
        self.assertEqual(self.invoke(timeout=2.5)["status"], "interrupted")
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

    def _add_checked_parent(self, body):
        check = [sys.executable, "-c", body]
        with contextlib.closing(core.connect(str(self.db))) as conn:
            return mission.add_task(conn, self.mid, "Synthetic task parent",
                                    checks=[{"argv": check, "timeout": 10}])["id"]

    def _add_child(self, parents):
        with contextlib.closing(core.connect(str(self.db))) as conn:
            return mission.add_task(conn, self.mid, "Synthetic task child",
                                    depends_on=parents)["id"]

    def _verify_parent(self, parent_id):
        # A real local Python check in a synthetic repository. This fixture uses
        # D1's internal trusted persistence boundary, not the production checker.
        with contextlib.closing(core.connect(str(self.db))) as conn:
            parent = mission.get_task(conn, parent_id)
            a = mission.get_attempt(conn, parent["current_attempt_id"])
            argv = parent["checks"][0]["argv"]
            self.assertEqual(self.git("-C", a["worktree"], "rev-parse", "HEAD"), a["checkpoint_sha"])
            rc = subprocess.run(argv, cwd=a["worktree"], timeout=10).returncode
            self.assertEqual(rc, 0)
            mission.record_verification(conn, parent_id, a["id"], a["checkpoint_sha"],
                                        True, [{"argv": argv, "exit_code": rc}])
            return a

    def _complete_initial_task(self):
        # The default test fixture already contains an independent first task.
        # Move it to review; it must never be treated as a verified dependency.
        self.assertEqual(self.invoke()["id"], self.tid)

    def test_child_inherits_verified_checkpoint_only_and_keeps_basis_on_retry(self):
        self._complete_initial_task()
        parent = self._add_checked_parent("assert open('parent.txt').read() == 'verified'")
        child = self._add_child([parent])
        self.write_fake("Path('parent.txt').write_text('verified')")
        self.assertEqual(self.invoke()["id"], parent)
        # Review is not verification; scheduler must not claim dependent work.
        self.assertIsNone(self.invoke())
        a = self._verify_parent(parent)
        tree = Path(a["worktree"])
        # A later local commit is not part of the proof and must be excluded.
        (tree / "later.txt").write_text("unverified")
        self.git("-C", str(tree), "add", "later.txt")
        self.git("-C", str(tree), "commit", "-m", "Unverified later commit")
        self.write_fake("assert Path('parent.txt').read_text() == 'verified'\n"
                        "assert not Path('later.txt').exists()\n"
                        "Path('child.txt').write_text('partial child')\ntime.sleep(10)")
        result = self.invoke(timeout=2.5)
        self.assertEqual((result["id"], result["status"]), (child, "interrupted"))
        interrupted = self.attempts()[-1]
        self.assertEqual(self.git("-C", interrupted["worktree"], "rev-parse", "HEAD^"), a["checkpoint_sha"])
        with contextlib.closing(core.connect(str(self.db))) as conn:
            mission.requeue(conn, child)
        self.write_fake("assert Path('parent.txt').read_text() == 'verified'\n"
                        "assert Path('child.txt').read_text() == 'partial child'\n"
                        "assert not Path('later.txt').exists()\nPath('child.txt').write_text('finished child')")
        self.assertEqual(self.invoke()["status"], "review")
        self.assertEqual(self.git("-C", self.attempts()[-1]["worktree"], "rev-parse", "HEAD^"),
                         interrupted["checkpoint_sha"])
        self.assertEqual(self.git("rev-parse", "HEAD"), self.initial)
        self.assertFalse((self.repo / "parent.txt").exists())
        self.assertEqual((tree / "later.txt").read_text(), "unverified")

    def test_prerequisite_conflict_is_retained_and_cannot_start_worker(self):
        self._complete_initial_task()
        first = self._add_checked_parent("assert open('readme').read() == 'first'")
        second = self._add_checked_parent("assert open('readme').read() == 'second'")
        child = self._add_child([second, first])  # Input order does not control merge order.
        self.write_fake("Path('readme').write_text('first')")
        self.assertEqual(self.invoke()["id"], first)
        a = self._verify_parent(first)
        self.write_fake("Path('readme').write_text('second')")
        self.assertEqual(self.invoke()["id"], second)
        b = self._verify_parent(second)
        start_marker = self.root / "worker-started"
        self.write_fake("Path(%r).touch()" % str(start_marker))
        result = self.invoke()
        self.assertEqual((result["id"], result["status"]), (child, "blocked"))
        failed = self.attempts()[-1]
        self.assertIn("Prerequisite task %d merge failed" % second, failed["summary"])
        tree = Path(failed["worktree"])
        self.assertTrue(self.git("-C", str(tree), "ls-files", "-u"))
        self.assertFalse(start_marker.exists())
        self.assertEqual(failed["checkpoint_sha"], a["checkpoint_sha"])
        self.assertEqual(self.git("rev-parse", "HEAD"), self.initial)
        self.assertEqual((self.repo / "readme").read_text(), "baseline\n")
        self.assertEqual((Path(a["worktree"]) / "readme").read_text(), "first")
        self.assertEqual((Path(b["worktree"]) / "readme").read_text(), "second")

    def test_two_nonconflicting_verified_parents_are_both_inherited(self):
        self._complete_initial_task()
        a_id = self._add_checked_parent("assert open('a').read() == 'a'")
        b_id = self._add_checked_parent("assert open('b').read() == 'b'")
        child = self._add_child([b_id, a_id])
        self.write_fake("Path('a').write_text('a')")
        self.assertEqual(self.invoke()["id"], a_id)
        a = self._verify_parent(a_id)
        self.write_fake("Path('b').write_text('b')")
        self.assertEqual(self.invoke()["id"], b_id)
        b = self._verify_parent(b_id)
        self.write_fake("assert Path('a').read_text() == 'a'\nassert Path('b').read_text() == 'b'")
        result = self.invoke()
        self.assertEqual((result["id"], result["status"]), (child, "review"))
        attempt = self.attempts()[-1]
        # With no worker changes, HEAD is a local merge commit whose parents
        # are the verified exact SHAs in deterministic order.
        self.assertEqual(self.git("-C", attempt["worktree"], "rev-parse", "HEAD^1"), a["checkpoint_sha"])
        self.assertEqual(self.git("-C", attempt["worktree"], "rev-parse", "HEAD^2"), b["checkpoint_sha"])
        self.assertEqual(self.git("rev-parse", "HEAD"), self.initial)

    def test_swapped_verified_prerequisite_is_rejected(self):
        self._complete_initial_task()
        parent = self._add_checked_parent("assert open('parent').read() == 'a'")
        child = self._add_child([parent])
        self.write_fake("Path('parent').write_text('a')")
        self.assertEqual(self.invoke()["id"], parent)
        a = self._verify_parent(parent)
        tree = Path(a["worktree"])
        tree.rename(tree.with_name("preserved-parent"))
        tree.symlink_to(self.repo, target_is_directory=True)
        result = self.invoke()
        self.assertEqual((result["id"], result["status"]), (child, "blocked"))
        self.assertIn("worktree or checkpoint invalid", result["runner_message"])
        self.assertEqual(self.git("rev-parse", "HEAD"), self.initial)

    def test_pins_mission_base_when_primary_head_changes(self):
        self._complete_initial_task()
        first = self.attempts()[0]
        self.assertEqual(self.git("-C", first["worktree"], "rev-parse", "HEAD^"), self.initial)
        # A separate primary commit made by the operator must not change the
        # next task's base in this mission.
        (self.repo / "later-primary").write_text("different base")
        self.git("add", "later-primary")
        self.git("commit", "-m", "Unrelated primary change")
        changed = self.git("rev-parse", "HEAD")
        tid = self._add_checked_parent("assert True")
        self.write_fake("assert not Path('later-primary').exists()\nPath('new-task').touch()")
        self.assertEqual(self.invoke()["id"], tid)
        second = self.attempts()[-1]
        self.assertEqual(self.git("-C", second["worktree"], "rev-parse", "HEAD^"), self.initial)
        self.assertEqual(self.git("rev-parse", "HEAD"), changed)
        self.assertEqual(self.snapshot()["missions"][0]["base_sha"], self.initial)
