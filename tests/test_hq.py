"""Tests for Agent HQ. Standard library only: python3 -m unittest discover tests"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, ROOT)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["AGENTHQ_DB"] = os.path.join(self.tmp.name, "agent-hq.db")
        os.environ["AGENTHQ_TRANSCRIPTS"] = os.path.join(self.tmp.name, "tr", "*.jsonl")
        from agenthq import core
        self.core = core
        self.conn = core.connect()
        self.repo = os.path.join(self.tmp.name, "code", "shop")
        os.makedirs(os.path.join(self.repo, ".git"))
        with open(os.path.join(self.repo, "package.json"), "w") as f:
            json.dump({"description": "A flower shop", "dependencies": {"next": "15", "react": "19"}}, f)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def run_py(self, script, payload, env=None):
        e = dict(os.environ, **(env or {}))
        return subprocess.run([sys.executable, os.path.join(ROOT, script)], input=json.dumps(payload),
                              capture_output=True, text=True, timeout=20, env=e)


class Core(Base):
    def test_auto_register_from_subfolder(self):
        sub = os.path.join(self.repo, "src", "app")
        os.makedirs(sub)
        p = self.core.ensure_project(self.conn, sub)
        self.assertEqual(p["path"], os.path.realpath(self.repo))
        self.assertEqual(p["section"], "site")
        self.assertEqual(p["summary"], "A flower shop")
        self.assertEqual(self.core.ensure_project(self.conn, sub)["id"], p["id"])

    def test_forgotten_folder_is_not_readded(self):
        p = self.core.ensure_project(self.conn, self.repo)
        self.core.forget_project(self.conn, p["id"])
        self.assertIsNone(self.core.ensure_project(self.conn, self.repo))

    def test_home_is_never_a_project(self):
        self.assertIsNone(self.core.project_root(os.path.expanduser("~")))

    def test_subtask_inherits_project_and_status_dates(self):
        p = self.core.register(self.conn, self.repo)
        parent = self.core.add_task(self.conn, "Checkout", p["id"])
        child = self.core.add_task(self.conn, "Cart", parent_id=parent)
        self.assertEqual(self.core.get_task(self.conn, child)["project_id"], p["id"])
        t = self.core.set_task(self.conn, child, status="doing")
        self.assertIsNotNone(t["started_at"])
        t = self.core.set_task(self.conn, child, status="done")
        self.assertIsNotNone(t["done_at"])
        t = self.core.set_task(self.conn, child, status="todo")
        self.assertIsNone(t["done_at"])

    def test_bad_input_is_rejected(self):
        with self.assertRaises(ValueError):
            self.core.add_task(self.conn, "  ")
        with self.assertRaises(ValueError):
            self.core.add_task(self.conn, "x", due="tomorrow")
        tid = self.core.add_task(self.conn, "x")
        with self.assertRaises(ValueError):
            self.core.set_task(self.conn, tid, status="finished")
        with self.assertRaises(ValueError):
            self.core.set_task(self.conn, tid, **{"title; DROP TABLE tasks": "x"})

    def test_result_entry_becomes_where_we_left_off(self):
        p = self.core.register(self.conn, self.repo)
        self.core.log(self.conn, "Checkout works on staging", "result", p["id"])
        brief = self.core.briefing(self.conn, self.core.resolve_project(self.conn, p["slug"]))
        self.assertIn("Where we left off: Checkout works on staging", brief)

    def test_deal_paid_when_fully_paid(self):
        did = self.core.add_deal(self.conn, "Acme", 1000, stage="invoiced")
        self.core.pay(self.conn, did, 400)
        self.assertEqual(self.conn.execute("SELECT stage FROM deals").fetchone()[0], "invoiced")
        self.core.pay(self.conn, did, 600)
        self.assertEqual(self.conn.execute("SELECT stage FROM deals").fetchone()[0], "paid")

    def test_agent_cost_attributed_by_cwd(self):
        p = self.core.register(self.conn, self.repo)
        os.makedirs(os.path.join(self.tmp.name, "tr"))
        from datetime import datetime
        line = {"timestamp": datetime.now().strftime("%Y-%m-%dT10:00:00Z"),
                "cwd": os.path.join(os.path.realpath(self.repo), "src"),
                "message": {"id": "m1", "model": "synthetic-fixture-model",
                            "usage": {"input_tokens": 1_000_000, "output_tokens": 0}}}
        with open(os.path.join(self.tmp.name, "tr", "a.jsonl"), "w") as f:
            f.write(json.dumps(line) + "\n" + json.dumps(line) + "\n")   # duplicate id counted once
        pricing = os.path.join(self.tmp.name, "fixture-prices.json")
        with open(pricing, "w") as f:
            json.dump({"models": {"synthetic-fixture-model": {"input_tokens": 2.0}}}, f)
        c = self.core.agent_cost(self.conn, pricing=pricing)
        self.assertEqual((c["calls"], c["priced_calls"], c["unpriced_calls"]), (1, 1, 0))
        self.assertEqual(c["by_project"][str(p["id"])], 2.0)
        self.assertEqual(c["total"], 2.0)

        # No default model rate; a missing positive usage bucket is also unpriced.
        from unittest.mock import patch
        with patch.dict(os.environ, {"AGENTHQ_PRICES": ""}):
            unpriced = self.core.agent_cost(self.conn)
        self.assertEqual((unpriced["calls"], unpriced["priced_calls"], unpriced["unpriced_calls"]), (1, 0, 1))
        self.assertEqual(unpriced["by_project"], {})
        with open(pricing, "w") as f:
            json.dump({"models": {"synthetic-fixture-model": {"output_tokens": 10.0}}}, f)
        partial = self.core.agent_cost(self.conn, pricing=pricing)
        self.assertEqual((partial["priced_calls"], partial["unpriced_calls"]), (0, 1))


class Hooks(Base):
    def codex(self, event, sid="s1", **fields):
        data = {"cwd": self.repo, "session_id": sid, "turn_id": "t1",
                "hook_event_name": event, **fields}
        r = self.run_py("hooks/codex.py", data, {"AGENTHQ_CODEX_STOP": "block"})
        self.assertEqual(r.returncode, 0)
        return json.loads(r.stdout)

    def test_session_start_registers_and_briefs(self):
        for sid in ("s1", "s2"):
            output = self.codex("SessionStart", sid)
            self.assertIn("Project: shop", output["hookSpecificOutput"]["additionalContext"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 2)

    def test_prompt_hook_reminds_only_on_task_like_prompts(self):
        self.codex("SessionStart")
        output = self.codex("UserPromptSubmit", prompt="Please add dark mode to settings")
        self.assertIn("If this is a new task", output["hookSpecificOutput"]["additionalContext"])
        output = self.codex("UserPromptSubmit", prompt="what does this regex match?")
        self.assertNotIn("If this is a new task", output["hookSpecificOutput"]["additionalContext"])

    def test_stop_blocks_silent_work_then_allows(self):
        self.codex("SessionStart")
        self.codex("PostToolUse", tool_name="apply_patch", tool_use_id="u1")
        self.assertEqual(self.codex("Stop")["decision"], "block")
        self.assertEqual(self.codex("Stop", stop_hook_active=True), {})
        p = self.core.project_for(self.conn, self.repo)
        self.core.log(self.conn, "did things", "result", p["id"], actor="codex", session_id="s1", turn_id="t1")
        self.assertEqual(self.codex("Stop"), {})

    def test_hooks_survive_garbage_input(self):
        r = subprocess.run([sys.executable, os.path.join(ROOT, "hooks/codex.py")], input="not json",
                           capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(json.loads(r.stdout), {})


class Mcp(Base):
    def call(self, *msgs):
        r = subprocess.run([sys.executable, os.path.join(ROOT, "agenthq/mcp_server.py")],
                           input="\n".join(json.dumps(m) for m in msgs), capture_output=True,
                           text=True, timeout=20, cwd=self.repo)
        return [json.loads(l) for l in r.stdout.splitlines() if l.strip()]

    def test_handshake_and_task_flow(self):
        self.core.register(self.conn, self.repo)
        out = self.call(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "task_add", "arguments": {"project": "shop", "title": "Add search"}}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
             "params": {"name": "task_update", "arguments": {"project": "shop", "id": 1, "status": "done"}}},
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call",
             "params": {"name": "task_update", "arguments": {"project": "shop", "id": 1, "status": "nope"}}},
            {"jsonrpc": "2.0", "id": 6, "method": "nope"})
        self.assertEqual([m["id"] for m in out], [1, 2, 3, 4, 5, 6])
        self.assertEqual(out[0]["result"]["serverInfo"]["name"], "agent-hq")
        names = {t["name"] for t in out[1]["result"]["tools"]}
        self.assertTrue({"briefing", "task_add", "log", "mission_list"} <= names)
        self.assertIn("in shop", out[2]["result"]["content"][0]["text"])
        self.assertIn("[done]", out[3]["result"]["content"][0]["text"])
        self.assertTrue(out[4]["result"]["isError"])
        self.assertEqual(out[5]["error"]["code"], -32601)


class Plugin(unittest.TestCase):
    def test_every_skill_has_frontmatter(self):
        import glob
        import re
        skills = glob.glob(os.path.join(ROOT, "skills", "*", "SKILL.md"))
        self.assertGreaterEqual(len(skills), 7)
        for f in skills:
            with open(f, encoding="utf-8") as fh:
                text = fh.read()
            m = re.match(r"---\nname: ([a-z0-9-]+)\ndescription: (.+?)\n---\n", text, re.S)
            self.assertIsNotNone(m, f)
            self.assertEqual(m.group(1), os.path.basename(os.path.dirname(f)))
            self.assertGreater(len(m.group(2)), 60, f)

    def test_manifests_are_valid_json(self):
        for f in ("plugin.json", "mcp.json", "hooks/codex-hooks.json", "agenthq/prices.json",
                  ".agents/plugins/marketplace.json"):
            with open(os.path.join(ROOT, f), encoding="utf-8") as fh:
                json.load(fh)
        # The current distribution uses the unified package manifest, not
        # abandoned vendor-specific hidden plugin directories.
        self.assertFalse([name for name in os.listdir(ROOT)
                          if name.startswith(".") and name.endswith("-plugin")])
        for f in (".mcp.json", "hooks/prompt.py", "hooks/hooks.json", "commands"):
            self.assertFalse(os.path.exists(os.path.join(ROOT, f)), f)


class Server(Base):
    def test_actions_validate(self):
        from agenthq import server
        p = self.core.register(self.conn, self.repo)
        tid = server.do_action({"action": "task_add", "title": "x", "project_id": p["id"]})["id"]
        old = self.core.get_task(self.conn, tid)
        token = self.conn.execute("SELECT scope_token FROM projects WHERE id=?", (p["id"],)).fetchone()[0]
        with self.assertRaisesRegex(ValueError, "revision-fenced"):
            server.do_action({"action": "task_set", "id": tid, "project_id": ""})
        t = server.do_action({"action": "board_edit", "id": tid, "revision": old["revision"],
                              "priority": "0", "project_id": "", "source_project_token": token})["task"]
        self.assertEqual(t["priority"], 0)
        self.assertIsNone(t["project_id"])
        with self.assertRaises(ValueError):
            server.do_action({"action": "rm -rf"})

    def test_deal_edit_pay_delete(self):
        from agenthq import server
        did = server.do_action({"action": "deal_add", "client": "Acme", "amount": 500})["id"]
        server.do_action({"action": "deal_set", "id": did, "amount": "800", "currency": "EUR",
                          "project_id": "", "next_action": "Call", "next_at": "2030-01-01"})
        server.do_action({"action": "pay", "id": did, "amount": 800})
        d = dict(self.conn.execute("SELECT * FROM deals").fetchone())
        self.assertEqual((d["amount"], d["currency"], d["stage"]), (800.0, "EUR", "paid"))
        server.do_action({"action": "deal_delete", "id": did})
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
