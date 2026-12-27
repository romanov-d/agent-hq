"""Offline advisory policy regressions; use only disposable project trees."""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

from agenthq.policy import evaluate

CLI = Path(__file__).resolve().parents[1] / "bin" / "agent-hq"


class PolicyTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name).resolve()
        (self.root / "src").mkdir()
        (self.root / "src" / "file").write_text("fixture")
        self.rule = {"id": "read-src", "effect": "allow", "tool": "files",
                     "action": "read", "cwd_prefix": ".", "path_prefix": "src", "argv": []}
        self.policy = {"schema": 1, "project": str(self.root), "rules": [self.rule]}
        self.plan = {"schema": 1, "project": str(self.root), "tool": "files", "action": "read",
                     "cwd": ".", "path": "src/file", "argv": [], "expires_at": int(time.time()) + 600}

    def run_plan(self, digest=None):
        return evaluate(self.root, self.policy, self.plan, digest)

    def test_exact_review_and_no_side_effect(self):
        out = self.run_plan()
        self.assertEqual((out["decision"], out["policy_decision"]), ("ask", "allow"))
        self.assertEqual(out["matched_rules"], ["read-src"])
        self.assertEqual(self.run_plan(out["digest"])["decision"], "allow")
        self.assertEqual((self.root / "src/file").read_text(), "fixture")

    def test_ask_and_deny_precede_allow(self):
        for effect in ["ask", "deny"]:
            self.policy["rules"].append(dict(self.rule, id=effect, effect=effect))
        self.assertEqual(self.run_plan()["decision"], "deny")
        self.policy["rules"].pop()
        first = self.run_plan()
        self.assertEqual(self.run_plan(first["digest"])["decision"], "ask")

    def test_unmatched_and_component_not_string_prefix(self):
        (self.root / "src-copy").mkdir()
        (self.root / "src-copy/file").touch()
        self.plan["path"] = "src-copy/file"
        self.assertEqual(self.run_plan()["policy_decision"], "ask")

    def test_symlink_traversal_absolute_and_hardlink_rejected(self):
        (self.root / "link").symlink_to(self.root.parent, target_is_directory=True)
        (self.root / "src/link").symlink_to("file")
        os.link(self.root / "src/file", self.root / "twin")
        for path in ["link/other", "src/link", "../away", "/etc/passwd", "src/../file", "twin"]:
            with self.subTest(path=path):
                self.plan["path"] = path
                self.assertEqual(self.run_plan()["decision"], "deny")

    def test_missing_target_only_valid_for_write_and_never_created(self):
        self.plan["path"] = "src/new"
        self.assertEqual(self.run_plan()["decision"], "deny")
        self.plan["action"] = self.rule["action"] = "write"
        self.assertEqual(self.run_plan(self.run_plan()["digest"])["decision"], "allow")
        self.assertFalse((self.root / "src/new").exists())
        self.plan["path"] = "absent/new"
        self.assertEqual(self.run_plan()["decision"], "deny")

    def test_exact_closed_argv_and_no_shell(self):
        (self.root / ".git").mkdir()
        self.plan.update(tool="git", action="status", path=None, argv=["git", "status", "--short"])
        self.rule.update(tool="git", action="status", path_prefix=None, argv=["git", "status", "--short"])
        self.assertEqual(self.run_plan(self.run_plan()["digest"])["decision"], "allow")
        self.plan["argv"] = ["git", "status", "--short", "--branch"]
        self.assertEqual(self.run_plan()["reason"], "no_matching_rule")
        for argv in ["git status", [], ["git", "status", "&&"], ["bash", "-c", "echo"], ["python", "-c", "pass"],
                     ["git", "-c", "alias.x=!", "x"], ["git", "status", "--porcelain", ";"], ["git status"]]:
            with self.subTest(argv=argv):
                self.plan["argv"] = argv
                self.assertEqual(self.run_plan()["decision"], "deny")

    def test_changed_plan_policy_or_expiry_invalidates_prior_review(self):
        digest = self.run_plan()["digest"]
        other = self.root / "src/other"
        other.touch()
        self.plan["path"] = "src/other"
        self.assertEqual(self.run_plan(digest)["decision"], "deny")
        self.plan["path"] = "src/file"
        self.rule["id"] = "renamed"
        self.assertEqual(self.run_plan(digest)["decision"], "deny")
        self.rule["id"] = "read-src"
        self.assertEqual(evaluate(self.root, self.policy, self.plan, digest,
                                  now=self.plan["expires_at"])["decision"], "deny")

    def test_git_external_discovery_or_nested_repo_is_not_in_scope(self):
        self.plan.update(tool="git", action="status", path=None, argv=["git", "status", "--short"])
        self.rule.update(tool="git", action="status", path_prefix=None, argv=["git", "status", "--short"])
        self.assertEqual(self.run_plan()["decision"], "deny")
        (self.root / ".git").mkdir()
        (self.root / "src/.git").write_text("gitdir: ../other")
        self.plan["cwd"] = "src"
        self.assertEqual(self.run_plan()["reason"], "nested_git_root")

    def test_case_alias_and_duplicate_rules_and_expiry(self):
        self.plan["path"] = "Src/file"
        self.assertEqual(self.run_plan()["decision"], "deny")
        self.plan["path"] = "src/file"
        self.policy["rules"].append(dict(self.rule))
        self.assertEqual(self.run_plan()["reason"], "duplicate_rule")
        self.policy["rules"].pop()
        self.plan["expires_at"] = int(time.time()) + 86500
        self.assertEqual(self.run_plan()["decision"], "deny")

    def test_distinct_roots_cannot_reuse_old_review(self):
        digest = self.run_plan()["digest"]
        with tempfile.TemporaryDirectory() as b:
            root = Path(b).resolve()
            (root / "src").mkdir()
            (root / "src/file").touch()
            self.policy["project"] = self.plan["project"] = str(root)
            self.assertEqual(evaluate(root, self.policy, self.plan, digest)["reason"], "review_digest_mismatch")

    def test_cli_input_is_bounded_and_link_and_fifo_refused_without_blocking(self):
        from agenthq.policy_cli import read_input
        config = self.root / "policy.json"
        config.write_bytes(b" " * 65537)
        with self.assertRaises(ValueError):
            read_input(config)
        link = self.root / "link"
        link.symlink_to(config)
        with self.assertRaises(OSError):
            read_input(link)
        fifo = self.root / "pipe"
        os.mkfifo(fifo)
        with self.assertRaises(ValueError):
            read_input(fifo)

    def test_unrelated_project_or_cwd_rejected(self):
        with tempfile.TemporaryDirectory() as b:
            result = evaluate(Path(b), self.policy, self.plan)
            self.assertEqual(result["decision"], "deny")
        self.plan["cwd"] = "../"
        self.assertEqual(self.run_plan()["decision"], "deny")

    def test_invalid_types_extra_keys_unknown_rule_are_closed(self):
        self.plan["extra"] = "never"
        self.assertEqual(self.run_plan()["decision"], "deny")
        self.plan.pop("extra")
        for patch in [dict(effect="automatic"), dict(tool="unknown"), dict(action="eval"),
                      dict(path_prefix="/"), dict(cwd_prefix=1), dict(extra=True)]:
            p = copy.deepcopy(self.policy)
            p["rules"][0].update(patch)
            self.assertEqual(evaluate(self.root, p, self.plan)["decision"], "deny")
        self.plan["schema"] = True
        self.assertEqual(self.run_plan()["decision"], "deny")

    def test_html_escapes_scope_and_omits_unvalidated_input(self):
        from agenthq.policy_report import render
        bad_name = "<unsafe>"
        nested = self.root / bad_name
        nested.mkdir()
        (nested / "src").mkdir()
        (nested / "src/file").touch()
        self.plan["project"] = self.policy["project"] = str(nested)
        report = render(evaluate(nested, self.policy, self.plan))
        self.assertIn("&lt;unsafe&gt;", report)
        self.assertNotIn(bad_name, report)
        self.plan["extra"] = "do-not-echo"
        report = render(evaluate(nested, self.policy, self.plan))
        self.assertNotIn("do-not-echo", report)
        self.assertNotIn("&lt;unsafe&gt;", report)
        self.assertIn("invalid_fields", report)
        self.assertNotIn("<script", report)

    def test_cli_real_and_reject_duplicate_keys_without_db(self):
        config = self.root / "policy.json"
        plan = self.root / "plan.json"
        config.write_text(json.dumps(self.policy))
        plan.write_text(json.dumps(self.plan))
        cmd = [sys.executable, str(CLI), "policy", "explain", "--root", str(self.root),
               "--rules", str(config), "--plan", str(plan)]
        env = dict(os.environ, HOME=str(self.root), AGENTHQ_DB=str(self.root / "never.sqlite3"),
                   PYTHONDONTWRITEBYTECODE="1")
        def call(*args):
            p = subprocess.run(cmd + list(args), env=env, text=True, capture_output=True)
            return p.returncode, json.loads(p.stdout)
        rc, data = call()
        self.assertEqual((rc, data["decision"]), (1, "ask"))
        self.assertEqual(call("--reviewed-digest", data["digest"])[0], 0)
        plan.write_text('{"schema":1,"schema":1}')
        self.assertEqual(call()[0], 2)
        self.assertFalse((self.root / "never.sqlite3").exists())
