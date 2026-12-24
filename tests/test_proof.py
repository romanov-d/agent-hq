"""Git/SQLite proof integration, using only new local synthetic repositories."""
import json
import os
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
                wrong_sha=False, path_for_db=None, whitespace=False):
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
