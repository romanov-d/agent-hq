"""Git/SQLite proof integration, using only new local synthetic repositories."""
import json
import os
import shutil
import signal
import sys
import threading
import time
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agenthq import core, mission, proof


PYUNIT = ["python3", "-m", "unittest", "discover", "-s", "tests"]
WHITESPACE = ["git", "diff", "--check"]


class Proof(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.repo = self.root / "project"
        self.repo.mkdir()
        self.git(self.repo, "init", "-q")
        self.git(self.repo, "config", "user.name", "Fixture")
        self.git(self.repo, "config", "user.email", "fixture@localhost")
        (self.repo / "README.md").write_text("fixture\n")
        (self.repo / ".gitignore").write_text("*.scratch\n")
        self.git(self.repo, "add", ".")
        self.git(self.repo, "commit", "-qm", "base")
        self.conn = core.connect(str(self.root / "db"))
        self.addCleanup(self.conn.close)
        self.project = core.register(self.conn, str(self.repo))
        self.mid = mission.create_mission(self.conn, self.project["id"], "synthetic")["id"]

    def git(self, cwd, *args):
        env = proof._env(str(self.root))
        return subprocess.check_output(proof._git_argv(*args), cwd=str(cwd), env=env,
                                       stderr=subprocess.DEVNULL).decode().strip()

    def prepare(self, checks=(PYUNIT,), test="self.assertEqual(4, 2+2)", *, timeout=4,
                wrong_sha=False, path_for_db=None, whitespace=False, files=None, symlinks=None, executable=()):
        task = mission.add_task(self.conn, self.mid, "sample", checks=[
            {"argv": a, "timeout": timeout} for a in checks])
        job = mission.claim_next(self.conn, self.mid, "fixture")
        self.tid = task["id"]
        self.aid = job["attempt_id"]
        name = "m%d-t%d-a%d" % (self.mid, self.tid, self.aid)
        self.tree = self.root / name
        self.git(self.repo, "worktree", "add", "-qb", "agent-hq/" + name, str(self.tree))
        (self.tree / "tests").mkdir()
        (self.tree / "tests" / "test_sample.py").write_text(
            "import os, time, unittest\nfrom pathlib import Path\nclass Sample(unittest.TestCase):\n"
            "    def test_check(self):\n" + "\n".join("        " + l for l in test.splitlines()) + "\n")
        for name, content in (files or {}).items():
            path = self.tree / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
            if name in executable:
                path.chmod(0o755)
        for name, target in (symlinks or {}).items():
            path = self.tree / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.symlink_to(target)
        if whitespace:
            (self.tree / "README.md").write_text("fixture  \n")
        self.git(self.tree, "add", ".")
        self.git(self.tree, "commit", "-qm", "submitted checkpoint")
        self.sha = self.git(self.tree, "rev-parse", "HEAD")
        path = str(path_for_db(self.tree)) if path_for_db else str(self.tree)
        mission.checkpoint(self.conn, self.tid, job["lease_token"],
                           self.git(self.repo, "rev-parse", "HEAD") if wrong_sha else self.sha, path)
        mission.finish_attempt(self.conn, self.tid, job["lease_token"], "review")

    def verify(self):
        return proof.verify_task(self.conn, self.tid, allow_execute=True)

    def evidence(self):
        return mission.snapshot(self.conn, self.mid)["evidence"]

    def blocked(self):
        with self.assertRaises(proof.ProofError):
            self.verify()
        self.assertEqual(self.evidence(), [])
        self.assertEqual(mission.get_task(self.conn, self.tid)["status"], "review")

    def test_passes_both_exact_checks_and_does_not_store_output(self):
        marker = "FICTITIOUS-CONSOLE-MARKER"
        self.prepare((WHITESPACE, PYUNIT), "print('%s')\nself.assertNotIn('UNRELATED_TOKEN', os.environ)" % marker)
        with patch.dict(os.environ, {"UNRELATED_TOKEN": "fixture"}):
            self.assertEqual(self.verify()["status"], "verified")
        item, = self.evidence()
        self.assertEqual(item["sha"], self.sha)
        self.assertEqual([r["argv"] for r in item["results"]], [WHITESPACE, PYUNIT])
        self.assertNotIn(marker, json.dumps(item))
        for r in item["results"]:
            self.assertEqual(r["exit_code"], 0)
            self.assertRegex(r["output_sha256"], r"^[0-9a-f]{64}$")
        with self.assertRaises(proof.ProofError):
            self.verify()
        self.assertEqual(len(self.evidence()), 1)

    def test_authorization_and_absent_checks(self):
        self.prepare(())
        for consent in (False, None, "yes", 1):
            with self.assertRaises(proof.ProofError):
                proof.verify_task(self.conn, self.tid, allow_execute=consent)
        self.blocked()

    def test_failed_check_stops_plan_and_records_real_exit(self):
        self.prepare((PYUNIT, WHITESPACE), "self.fail('deliberately failing fixture')")
        self.assertEqual(self.verify()["status"], "failed")
        row, = self.evidence()[0]["results"]
        self.assertNotEqual(row["exit_code"], 0)
        self.assertEqual(row["argv"], PYUNIT)

    def test_unittest_discovering_zero_cases_is_not_success(self):
        self.prepare((PYUNIT + ["-p", "none*.py"],))
        self.assertEqual(self.verify()["status"], "failed")

    def test_early_clean_process_exit_is_not_a_completed_test_suite(self):
        self.prepare(test="os._exit(0)")
        self.assertEqual(self.verify()["status"], "failed")
        self.assertIsNone(self.evidence()[0]["results"][0]["exit_code"])

    def test_whitespace_is_checked_on_commit_not_empty_worktree(self):
        self.prepare((WHITESPACE,), whitespace=True)
        self.assertEqual(self.verify()["status"], "failed")

    def test_unapproved_command_rejected_before_valid_checks_start(self):
        self.prepare((PYUNIT, ["unconfigured-check", "--version"]))
        self.blocked()

    def test_non_numeric_or_out_of_policy_timeout(self):
        self.prepare(timeout=121)
        self.blocked()

    def test_wrong_checkpoint(self):
        self.prepare(wrong_sha=True)
        self.blocked()

    def test_different_repository_and_source_checkout_disallowed(self):
        self.prepare(path_for_db=lambda _: self.repo)
        self.blocked()
        other = self.root / "other" / self.tree.name
        other.parent.mkdir()
        unrelated = self.root / "unrelated"
        unrelated.mkdir()
        self.git(unrelated, "init", "-q")
        self.git(unrelated, "-c", "user.name=Fixture", "-c", "user.email=fixture@localhost",
                 "commit", "--allow-empty", "-qm", "unrelated")
        self.git(unrelated, "worktree", "add", "-qb", "agent-hq/" + self.tree.name, str(other))
        self.conn.execute("UPDATE mission_attempts SET worktree=? WHERE id=?", (str(other), self.aid))
        self.conn.commit()
        self.blocked()

    def test_symlinked_directory_rejected(self):
        alias = self.root / "link"
        alias.symlink_to(self.root, target_is_directory=True)
        self.prepare(path_for_db=lambda tree: alias / tree.name)
        self.blocked()

    def test_dirty_and_ignored_input_rejected(self):
        self.prepare()
        for filename in ("extra-file", "old.scratch"):
            extra = self.tree / filename
            extra.write_text("fixture")
            self.blocked()
            extra.unlink()

    def test_check_that_changes_tree_is_not_accepted(self):
        self.prepare(test="Path('written.txt').write_text('fixture')")
        self.blocked()

    def test_output_budget_is_bounded_and_fails_closed(self):
        self.prepare(test="print('x' * 400000)")
        self.assertEqual(self.verify()["status"], "failed")
        row, = self.evidence()[0]["results"]
        self.assertTrue(row["output_truncated"])
        self.assertLessEqual(row["output_bytes"], proof._OUTPUT_LIMIT + 1)

    def test_check_timeout_is_recorded(self):
        self.prepare(test="time.sleep(10)", timeout=.4)
        self.assertEqual(self.verify()["status"], "failed")
        row, = self.evidence()[0]["results"]
        self.assertTrue(row["timed_out"])

    def test_different_branch_is_not_accepted(self):
        self.prepare()
        self.git(self.tree, "checkout", "-qb", "unrelated")
        self.blocked()

    def test_hidden_index_flags_are_not_accepted(self):
        self.prepare()
        self.git(self.tree, "update-index", "--assume-unchanged", "README.md")
        self.blocked()

    def test_denied_signal_to_drained_exited_process_does_not_fail(self):
        with patch.object(proof.os, "killpg", side_effect=PermissionError(1, "denied")):
            result, output = proof._run([sys.executable, "-c", "print('ok')"],
                                        self.repo, proof._env(str(self.root)), 5, 1024, retain=True)
        self.assertTrue(result["passed"])
        self.assertEqual(output, b"ok\n")

    def test_cancelled_active_process_with_denied_group_signal_keeps_original_error(self):
        stop = threading.Event()
        timer = threading.Timer(.3, stop.set)
        timer.start()
        try:
            with patch.object(proof.os, "killpg", side_effect=PermissionError(1, "denied")):
                with self.assertRaisesRegex(proof.ProofError, "cancelled"):
                    proof._run([sys.executable, "-c", "import time; time.sleep(.65)"],
                               self.repo, proof._env(str(self.root)), 5, 1024,
                               budget=proof._Budget(cancel_event=stop))
        finally:
            timer.cancel()
            timer.join()

    def test_cancelled_verification_keeps_pending_review(self):
        self.prepare(test="time.sleep(10)")
        stop = threading.Event()
        timer = threading.Timer(.3, stop.set)
        timer.start()
        start = time.monotonic()
        try:
            with self.assertRaisesRegex(proof.ProofError, "cancelled"):
                proof.verify_task(self.conn, self.tid, allow_execute=True, cancel_event=stop)
        finally:
            timer.cancel()
            timer.join()
        self.assertLess(time.monotonic() - start, 3)
        self.assertEqual(self.evidence(), [])
        self.assertEqual(mission.get_task(self.conn, self.tid)["status"], "review")

    def test_supervisor_deadline_and_expected_attempt_guard(self):
        self.prepare(test="time.sleep(10)")
        with self.assertRaisesRegex(proof.ProofError, "attempt changed"):
            proof.verify_task(self.conn, self.tid, allow_execute=True, expected_attempt_id=self.aid+1)
        with self.assertRaisesRegex(proof.ProofError, "^proof deadline elapsed; review remains open$"):
            proof.verify_task(self.conn, self.tid, allow_execute=True, deadline=time.monotonic()+.3,
                              expected_attempt_id=self.aid)
        self.assertEqual(self.evidence(), [])
        self.assertEqual(mission.get_task(self.conn, self.tid)["status"], "review")

    @unittest.skipUnless(shutil.which("node"), "Node is not installed")
    def test_node_real_test_and_exact_tracked_paths(self):
        checks = ["node", "--test", "./tests/fixture.test.cjs"]
        self.prepare((checks,), files={
            "tests/fixture.test.cjs":
                "const test = require('node:test'); const assert = require('node:assert/strict');"
                "test('addition', () => { console.log('FICTITIOUS-NODE-MARKER');"
                "assert.equal(process.env.NODE_OPTIONS, undefined); assert.equal(2+2, 4); });",
            "tests/other.test.js": "throw new Error('not selected')"})
        with patch.dict(os.environ, {"NODE_OPTIONS": "--trace-warnings"}):
            self.assertEqual(self.verify()["status"], "verified")
        item, = self.evidence()[0]["results"]
        self.assertEqual(item["argv"], checks)
        self.assertNotIn("FICTITIOUS-NODE-MARKER", json.dumps(self.evidence()))

    @unittest.skipUnless(shutil.which("node"), "Node is not installed")
    def test_node_discovery_and_file_wrapper_mixed_with_actual_test(self):
        self.prepare((["node", "--test"],), files={
            "tests/empty.test.cjs": "module.exports = {};",
            "tests/actual.test.mjs": "import { test } from 'node:test'; test('actual', () => {});"})
        self.assertEqual(self.verify()["status"], "verified")
        self.assertEqual(self.evidence()[0]["results"][0]["exit_code"], 0)

    @unittest.skipUnless(shutil.which("node"), "Node is not installed")
    def test_node_failure(self):
        checks = ["node", "--test", "tests/broken.test.js"]
        self.prepare((checks,), files={"tests/broken.test.js":
            "require('node:test')('broken', () => { throw new Error('fixture'); });"})
        self.assertEqual(self.verify()["status"], "failed")
        self.assertNotEqual(self.evidence()[0]["results"][0]["exit_code"], 0)

    @unittest.skipUnless(shutil.which("node"), "Node is not installed")
    def test_node_skip_only_and_empty_wrapper_not_success(self):
        self.prepare((["node", "--test"],), files={
            "tests/empty.test.js": "console.log('no tests here');",
            "tests/skip.test.js": "require('node:test')('not ready', {skip:true}, () => {});"})
        self.assertEqual(self.verify()["status"], "failed")
        self.assertIsNone(self.evidence()[0]["results"][0]["exit_code"])

    @unittest.skipUnless(shutil.which("node"), "Node is not installed")
    def test_node_early_exit_not_success(self):
        self.prepare((["node", "--test"],), files={
            "tests/early.test.js": "require('node:test')('not complete', () => {process.exit(0)});"})
        self.assertEqual(self.verify()["status"], "failed")

    @unittest.skipUnless(shutil.which("node"), "Node is not installed")
    def test_node_without_tracked_tests_fails_precondition(self):
        self.prepare((["node", "--test"],))
        self.blocked()

    @unittest.skipUnless(shutil.which("node"), "Node is not installed")
    def test_node_timeout(self):
        self.prepare((["node", "--test"],), timeout=.4, files={"tests/slow.test.js":
            "require('node:test')('slow', async()=> await new Promise(r=>setTimeout(r, 10000)));"})
        self.assertEqual(self.verify()["status"], "failed")
        self.assertTrue(self.evidence()[0]["results"][0]["timed_out"])

    @unittest.skipUnless(shutil.which("node"), "Node is not installed")
    def test_node_output_limit(self):
        self.prepare((["node", "--test"],), files={"tests/noisy.test.js":
            "require('node:test')('noisy', ()=>console.log('x'.repeat(500000)));"})
        self.assertEqual(self.verify()["status"], "failed")
        self.assertTrue(self.evidence()[0]["results"][0]["output_truncated"])

    @unittest.skipUnless(shutil.which("node"), "Node is not installed")
    def test_node_dirty_postcondition(self):
        self.prepare((["node", "--test"],), files={"tests/writer.test.js":
            "require('node:test')('writer', ()=>require('node:fs').writeFileSync('new.scratch','x'));"})
        self.blocked()

    def test_node_rejects_flags_and_outside_path_before_execution(self):
        for selection in ("--help", "../elsewhere.js", "/tmp/file.js", "unknown.js"):
            with self.subTest(selection=selection):
                self.prepare((["node", "--test", selection],))
                self.blocked()

    def test_node_rejects_tracked_symlink(self):
        self.prepare((["node", "--test"],), symlinks={"tests/linked.test.js": self.repo / "README.md"})
        self.blocked()

    @unittest.skipUnless(shutil.which("node"), "Node is not installed")
    def test_node_binary_cannot_come_from_checkpoint_path(self):
        self.prepare((["node", "--test"],), files={
            "tests/native.test.js": "require('node:test')('ok',()=>{});",
            "bin/node": "fixture binary (not executable code)"}, executable=("bin/node",))
        with patch.dict(os.environ, {"PATH": str(self.tree / "bin") + ":" + os.environ["PATH"]}):
            self.blocked()

    def test_pinned_base_must_be_ancestor_of_checkpoint(self):
        self.prepare()
        self.git(self.repo, "commit", "--allow-empty", "-qm", "advanced base")
        mission.pin_base(self.conn, self.mid, self.git(self.repo, "rev-parse", "HEAD"))
        self.blocked()

    def test_pinned_base_ancestor_valid(self):
        mission.pin_base(self.conn, self.mid, self.git(self.repo, "rev-parse", "HEAD"))
        self.prepare()
        self.assertEqual(self.verify()["status"], "verified")

    def test_manual_sigterm_stops_running_test_and_keeps_review(self):
        started = self.root / "started"
        completed = self.root / "completed"
        self.prepare(test="Path(%r).touch()\ntime.sleep(1.5)\nPath(%r).touch()" %
                     (str(started), str(completed)))
        driver = (
            "from agenthq import core,proof; import sys; "
            "conn=core.connect(sys.argv[1]); "
            "\ntry: proof.verify_task(conn,int(sys.argv[2]),allow_execute=True)"
            "\nexcept proof.ProofError as exc: print(str(exc)); sys.exit(3)"
        )
        proc = subprocess.Popen([sys.executable, "-c", driver, str(self.root / "db"), str(self.tid)],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                cwd=str(Path(proof.__file__).resolve().parents[1]))
        try:
            until = time.monotonic() + 8
            while not started.exists() and proc.poll() is None and time.monotonic() < until:
                time.sleep(.01)
            self.assertTrue(started.exists())
            proc.send_signal(signal.SIGTERM)
            stdout, _ = proc.communicate(timeout=5)
            self.assertEqual(proc.returncode, 3)
            self.assertIn(b"proof cancelled", stdout)
            time.sleep(1.6)
            self.assertFalse(completed.exists())
            self.assertEqual(self.evidence(), [])
            self.assertEqual(mission.get_task(self.conn, self.tid)["status"], "review")
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.communicate(timeout=5)


class GitMetadataPipeTests(unittest.TestCase):
    """Real local subprocesses, including a warning around genuine Git."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.env = proof._env(str(self.root))

    def run_split(self, code, *, timeout=5, limit=1024, budget=None):
        return proof._run([sys.executable,"-c",code],self.root,self.env,timeout,limit,
                          retain=True,budget=budget,separate_stderr=True)

    def test_stdout_exact_stderr_counted_and_digested(self):
        import hashlib
        stdout,stderr=b"exact-root\n",b"synthetic warning\n"
        result,out=self.run_split("import os;os.write(2,b'synthetic warning\\n');os.write(1,b'exact-root\\n')")
        self.assertTrue(result["passed"]);self.assertEqual(result["exit_code"],0)
        self.assertEqual(out,stdout);self.assertEqual(result["output_bytes"],len(stdout)+len(stderr))
        self.assertIn(result["output_sha256"],{hashlib.sha256(x).hexdigest() for x in (stdout+stderr,stderr+stdout)})

    def test_git_nonzero_never_accepted_even_exact_stdout(self):
        command=[sys.executable,"-c","import os,sys;os.write(1,b'exact-root\\n');os.write(2,b'warning\\n');sys.exit(7)"]
        with patch.object(proof,"_git_argv",return_value=command):
            with self.assertRaisesRegex(proof.ProofError,"could not validate Git"):
                proof._git(self.root,self.env,"rev-parse","--show-toplevel")
        result,out=self.run_split(command[-1]);self.assertFalse(result["passed"]);self.assertEqual(result["exit_code"],7)
        self.assertEqual(out,b"exact-root\n")

    def test_total_output_cap_counts_stderr_and_stdout(self):
        code="import os;os.write(1,b'a'*40);os.write(2,b'b'*100000)"
        result,out=self.run_split(code,limit=64)
        self.assertFalse(result["passed"]);self.assertTrue(result["output_truncated"])
        self.assertEqual(result["output_bytes"],65);self.assertLessEqual(len(out),40)
        with patch.object(proof,"_GIT_LIMIT",64),patch.object(proof,"_git_argv",return_value=[sys.executable,"-c",code]):
            with self.assertRaises(proof.ProofError):proof._git(self.root,self.env,"rev-parse")

    def test_timeout_with_both_pipes_open_is_not_pass(self):
        result,out=self.run_split("import os,time;os.write(1,b'x');os.write(2,b'y');time.sleep(10)",timeout=.3)
        self.assertTrue(result["timed_out"]);self.assertFalse(result["passed"]);self.assertEqual(out,b"x")

    def test_cancellation_with_both_pipes_open_keeps_original_error(self):
        stop=threading.Event();timer=threading.Timer(.3,stop.set);timer.start()
        try:
            with patch.object(proof.os,"killpg",side_effect=PermissionError(1,"fixture denied")):
                with self.assertRaisesRegex(proof.ProofError,"cancelled"):
                    self.run_split("import os,time;os.write(1,b'x');os.write(2,b'y');time.sleep(.65)",
                                   budget=proof._Budget(cancel_event=stop))
        finally:timer.cancel();timer.join()

    def test_exited_child_both_drained_is_safe_on_denied_group_signal(self):
        with patch.object(proof.os,"killpg",side_effect=PermissionError(1,"fixture denied")):
            result,out=self.run_split("import os;os.write(1,b'ok');os.write(2,b'warning')")
        self.assertTrue(result["passed"]);self.assertEqual(out,b"ok")

    def test_real_git_metadata_with_fixture_warning(self):
        repo=self.root/"repo";repo.mkdir()
        subprocess.run(proof._git_argv("init","-q"),cwd=repo,env=self.env,check=True,
                       stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        git_argv=proof._git_argv
        def warning(*args):
            return [sys.executable,"-c",
                    "import os,sys;os.write(2,b'fixture diagnostic\\n');os.execv(sys.argv[1],sys.argv[1:])",
                    *git_argv(*args)]
        with patch.object(proof,"_git_argv",side_effect=warning):
            self.assertEqual(proof._git(repo,self.env,"rev-parse","--show-toplevel"),os.fsencode(repo)+b"\n")
