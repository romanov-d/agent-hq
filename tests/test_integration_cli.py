"""Installer ownership, stdio scope and final local execution boundaries; no model/network calls."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import contextlib
import io
import runpy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_hq import Base, ROOT
from agenthq import codex_install


class Installer(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        env = patch.dict(os.environ, {"CODEX_HOME": str(self.home)})
        env.start()
        self.addCleanup(env.stop)
        self.servers = {}
        # Deterministic stand-in for the Codex *config* command only, not a model.
        def mcp(home, op, *args):
            if op == "list":
                return json.dumps(list(self.servers.values()))
            if op == "get":
                return json.dumps(self.servers[args[0]])
            if op == "add":
                name, separator, command, *argv = args
                self.assertEqual(separator, "--")
                self.assertNotIn(name, self.servers)
                self.servers[name] = {"name": name, "transport": {"type": "stdio", "command": command, "args": argv}}
            elif op == "remove":
                self.servers.pop(args[0])
            else:
                self.fail("unexpected config call")
        stub = patch.object(codex_install, "_codex", mcp)
        stub.start()
        self.addCleanup(stub.stop)

    def test_roundtrip_preserves_existing_groups_servers_and_later_edits(self):
        path = self.home / "hooks.json"
        existing = {"custom": 9, "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "true"}]}],
                                            "SessionEnd": []}}
        path.write_text(json.dumps(existing))
        self.servers["other"] = {"name": "other"}
        codex_install.configure()
        once = json.loads(path.read_text())
        codex_install.configure()
        self.assertEqual(json.loads(path.read_text()), once)
        once["new_setting"] = "untouched"
        path.write_text(json.dumps(once))
        codex_install.configure(uninstall=True)
        self.assertEqual(json.loads(path.read_text()), dict(existing, new_setting="untouched"))
        self.assertEqual(set(self.servers), {"other"})
        self.assertFalse((self.home / codex_install.RECEIPT).exists())

    def test_unmanaged_equivalent_and_manually_changed_entries_are_preserved(self):
        # Preexisting hook belongs to the user. Changes after our install also belong to the user.
        path = self.home / "hooks.json"
        saved = {"hooks": {"Stop": codex_install.hook_config()["hooks"]["Stop"]}}
        path.write_text(json.dumps(saved))
        codex_install.configure()
        self.servers["agent-hq"]["enabled_tools"] = ["briefing"]
        current = json.loads(path.read_text())
        current["hooks"]["SessionStart"][0]["matcher"] = "custom"
        path.write_text(json.dumps(current))
        codex_install.configure(uninstall=True)
        after = json.loads(path.read_text())
        self.assertEqual(after["hooks"]["Stop"], saved["hooks"]["Stop"])
        self.assertEqual(after["hooks"]["SessionStart"][0]["matcher"], "custom")
        self.assertIn("agent-hq", self.servers)

    def test_conflicting_server_and_invalid_hooks_fail_closed(self):
        self.servers["agent-hq"] = {"name": "agent-hq", "transport": {"command": "other"}}
        with self.assertRaises(ValueError):
            codex_install.configure()
        self.assertEqual(list(self.home.iterdir()), [])
        del self.servers["agent-hq"]
        path = self.home / "hooks.json"
        path.write_text("invalid json")
        with self.assertRaises(ValueError):
            codex_install.configure()
        self.assertEqual(path.read_text(), "invalid json")
        self.assertEqual(self.servers, {})

    def test_legacy_same_command_and_metadata_only_hookfile_preserved(self):
        path = self.home / "hooks.json"
        path.write_text('{"description":"original"}')
        codex_install.configure()
        codex_install.configure(uninstall=True)
        self.assertEqual(json.loads(path.read_text()), {"description": "original"})
        existing = codex_install.hook_config()
        existing["hooks"]["SessionEnd"][0]["hooks"][0]["timeout"] = 15
        path.write_text(json.dumps(existing))
        codex_install.configure()
        self.assertEqual(json.loads(path.read_text()), existing)
        codex_install.configure(uninstall=True)
        self.assertEqual(json.loads(path.read_text()), existing)

    def test_uninstall_without_receipt_never_touches_existing_install(self):
        (self.home / "hooks.json").write_text("unchanged")
        codex_install.configure(uninstall=True)
        self.assertEqual((self.home / "hooks.json").read_text(), "unchanged")


class MissionSurface(Base):
    def setUp(self):
        super().setUp()
        self.project = self.core.register(self.conn, self.repo)
        self.other = Path(self.tmp.name, "other")
        self.other.mkdir()
        (self.other / ".git").mkdir()
        self.alt = self.core.register(self.conn, str(self.other))

    def cmd(self, *args, p="shop"):
        return subprocess.run([sys.executable, os.path.join(ROOT, "bin", "agent-hq"), "-p", p, "mission", *args],
                              cwd=self.repo, capture_output=True, text=True, timeout=15)

    def calls(self, requests, pin=True):
        env = dict(os.environ)
        env.pop("AGENTHQ_PROJECT_DIR", None)
        if pin:
            env["AGENTHQ_PROJECT_DIR"] = self.repo
        reply = subprocess.run([sys.executable, os.path.join(ROOT, "agenthq", "codex_mcp.py")],
                               input="\n".join(map(json.dumps, requests)), cwd=self.repo,
                               capture_output=True, env=env, text=True, check=True, timeout=15)
        return [json.loads(row)["result"] for row in reply.stdout.splitlines()]

    @staticmethod
    def invoke(name, **args):
        return {"jsonrpc": "2.0", "method": "tools/call", "id": 1, "params": {"name": name, "arguments": args}}

    def test_legacy_task_operations_respect_selected_project(self):
        tid = self.core.add_task(self.conn, "Other task", self.alt["id"])
        out = self.calls([
            self.invoke("task_claim", project="shop", id=tid, assignee="outsider"),
            self.invoke("task_update", project="shop", id=tid, status="done"),
            self.invoke("log", project="shop", task_id=tid, text="cross project"),
            self.invoke("task_add", project="shop", parent_id=tid, title="cross project"),
            self.invoke("task_list", project="shop", all_projects=True),
            self.invoke("task_update", id=tid, status="done"),
        ], pin=False)
        self.assertTrue(all(r["isError"] for r in out))
        self.assertEqual(self.core.get_task(self.conn, tid)["status"], "todo")

    def test_actual_stdio_exposes_no_execution_proof_or_filesystem_scan(self):
        result = self.calls([{"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
                             self.invoke("mission_verify", task_id=1), self.invoke("import_projects", add=True)])
        names = {t["name"] for t in result[0]["tools"]}
        self.assertTrue({"mission_create", "mission_list", "mission_report"} <= names)
        self.assertFalse(names & {"mission_verify", "record_verification", "mission_run", "import_projects", "agent_cost"})
        self.assertTrue(all(r["isError"] for r in result[1:]))

    def test_mission_cli_requires_operator_and_scopes_ownership(self):
        mid = str(json.loads(self.cmd("create", "local mission").stdout)["id"])
        task = self.cmd("add", mid, "check formatting", "--check", '["git","diff","--check"]')
        tid = str(json.loads(task.stdout)["id"])
        self.assertNotEqual(self.cmd("add", mid, "intruder", p=self.alt["slug"]).returncode, 0)
        self.assertEqual(json.loads(self.cmd("list", p=self.alt["slug"]).stdout), [])
        verify = self.cmd("verify", tid)
        self.assertNotEqual(verify.returncode, 0)
        self.assertIn("--allow-execute", verify.stderr)
        run = self.cmd("run", mid, "--owner", "worker", "--project-root", self.repo,
                       "--worktree-root", str(self.other))
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("--allow-execute", run.stderr)
        run = self.cmd("run", mid, "--owner", "worker", "--project-root", str(self.other),
                       "--worktree-root", self.repo, "--allow-execute")
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("must match", run.stderr)
        self.assertEqual(json.loads(self.cmd("list", mid).stdout)["tasks"][0]["status"], "queued")

    def test_supervisor_requires_consent_and_limits_pool(self):
        mid = str(json.loads(self.cmd("create", "local mission").stdout)["id"])
        args = ("supervise", mid, "--project-root", self.repo, "--worktree-root", str(self.other))
        result = self.cmd(*args, "--workers", "7", "--allow-execute")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("invalid choice", result.stderr)
        result = self.cmd(*args, "--workers", "6", "--allow-verify")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("--allow-execute", result.stderr)

    def test_supervisor_dispatch_passes_two_separate_permissions(self):
        # Mock only the supervisor at the CLI boundary; actual scheduling tested separately.
        from unittest.mock import Mock
        import agenthq
        mid = str(json.loads(self.cmd("create", "local mission").stdout)["id"])
        entry = runpy.run_path(os.path.join(ROOT, "bin", "agent-hq"))
        stub = Mock(return_value={"status": "review"})
        fake = SimpleNamespace(supervise_mission=stub)
        args = ["agent-hq", "-p", "shop", "mission", "supervise", mid, "--owner", "operator",
                "--workers", "6", "--project-root", self.repo, "--worktree-root", str(self.other),
                "--max-launches", "12", "--timeout", "222", "--allow-execute"]
        for verify in (False, True):
            with patch.object(agenthq, "supervisor", fake, create=True):
                with patch.object(sys, "argv", args + (["--allow-verify"] if verify else [])):
                    with contextlib.redirect_stdout(io.StringIO()):
                        entry["main"]()
            stub.assert_called_with(self.core.db_path(), int(mid), "operator", workers=6,
                                    project_root=self.repo, worktree_root=str(self.other),
                                    allow_verify=verify, allow_execute=True, timeout=222, max_launches=12)

    def test_supervisor_dispatch_forwards_explicit_executable_without_check_permission(self):
        from unittest.mock import Mock
        import agenthq
        mid = str(json.loads(self.cmd("create", "local mission").stdout)["id"])
        entry = runpy.run_path(os.path.join(ROOT, "bin", "agent-hq"))
        stub = Mock(return_value={"status": "review"})
        binary = str(self.other / "fixture-codex")
        args = ["agent-hq", "-p", "shop", "mission", "supervise", mid,
                "--project-root", self.repo, "--worktree-root", str(self.other),
                "--codex-bin", binary, "--allow-execute"]
        with patch.object(agenthq, "supervisor", SimpleNamespace(supervise_mission=stub), create=True):
            with patch.object(sys, "argv", args), contextlib.redirect_stdout(io.StringIO()):
                entry["main"]()
        self.assertEqual(stub.call_args.kwargs["codex_bin"], binary)
        self.assertIs(stub.call_args.kwargs["allow_execute"], True)
        self.assertIs(stub.call_args.kwargs["allow_verify"], False)

    def test_supervisor_reports_nonzero_exit_for_unresolved_work(self):
        import agenthq
        from unittest.mock import Mock
        mid = str(json.loads(self.cmd("create", "local mission").stdout)["id"])
        entry = runpy.run_path(os.path.join(ROOT, "bin", "agent-hq"))
        args = ["agent-hq", "-p", "shop", "mission", "supervise", mid,
                "--project-root", self.repo, "--worktree-root", str(self.other), "--allow-execute"]
        for reason, counts, verify, fails in (
            ("deadline", {}, False, True),
            ("idle", {"failed": 1}, False, True),
            ("idle", {"review": 1}, False, False),
            ("idle", {"review": 1}, True, True),
            ("complete", {"verified": 1}, True, False),
        ):
            stub = Mock(return_value={"reason": reason, "counts": counts, "errors": []})
            with patch.object(agenthq, "supervisor", SimpleNamespace(supervise_mission=stub), create=True):
                with patch.object(sys, "argv", args + (["--allow-verify"] if verify else [])):
                    with contextlib.redirect_stdout(io.StringIO()):
                        if fails:
                            with self.assertRaises(SystemExit) as exc:
                                entry["main"]()
                            self.assertEqual(exc.exception.code, 1)
                        else:
                            entry["main"]()

    def test_expire_cli_does_not_retry_abandoned_lease(self):
        mid = str(json.loads(self.cmd("create", "local mission").stdout)["id"])
        tid = str(json.loads(self.cmd("add", mid, "Check").stdout)["id"])
        attempt = json.loads(self.cmd("claim", mid, "--owner", "worker-a").stdout)
        # Drive the clock boundary using a synthetic database fixture, not a sleep.
        self.conn.execute("UPDATE mission_attempts SET lease_expires_at = 0 WHERE id=?",
                          (attempt["attempt_id"],))
        self.conn.commit()
        self.assertNotEqual(self.cmd("expire", mid, p=self.alt["slug"]).returncode, 0)
        self.assertEqual(json.loads(self.cmd("expire", mid).stdout), {"expired": 1})
        self.assertEqual(json.loads(self.cmd("list", mid).stdout)["tasks"][0]["status"], "interrupted")
        self.assertEqual(json.loads(self.cmd("expire", mid).stdout), {"expired": 0})
        self.assertEqual(json.loads(self.cmd("requeue", tid).stdout)["status"], "queued")

    def test_mission_mcp_rejects_cross_project_and_forged_evidence(self):
        mid = json.loads(self.cmd("create", "local mission").stdout)["id"]
        othermid = json.loads(self.cmd("create", "other mission", p=self.alt["slug"]).stdout)["id"]
        results = self.calls([
            self.invoke("mission_add", mission_id=mid, title="Check", checks=["diff"]),
            self.invoke("mission_list", mission_id=othermid), self.invoke("mission_list", project=self.alt["slug"]),
            self.invoke("mission_report", task_id=1, lease_token="x", status="verified"),
            self.invoke("mission_add", mission_id=mid, title="x", argv=["not-an-accepted-field"]),
            self.invoke("mission_add", mission_id=mid, title="x", checks=["unknown"]),
        ])
        self.assertFalse(results[0]["isError"])
        self.assertTrue(all(r["isError"] for r in results[1:]))
        self.assertEqual(len(json.loads(self.cmd("list", str(mid)).stdout)["tasks"]), 1)

    def test_manual_lease_report_does_not_verify_or_leak_tokens(self):
        mid = json.loads(self.cmd("create", "local mission").stdout)["id"]
        tid = json.loads(self.cmd("add", str(mid), "Check").stdout)["id"]
        claim = self.calls([self.invoke("mission_claim", mission_id=mid, owner="manual")])[0]
        token = json.loads(claim["content"][0]["text"])["lease_token"]
        out = self.calls([self.invoke("mission_list", mission_id=mid),
                          self.invoke("mission_report", task_id=tid, lease_token=token, status="interrupted")])
        self.assertNotIn(token, json.dumps(out))
        self.assertFalse(any(r["isError"] for r in out))
        self.assertEqual(json.loads(self.cmd("list", str(mid)).stdout)["tasks"][0]["status"], "interrupted")
