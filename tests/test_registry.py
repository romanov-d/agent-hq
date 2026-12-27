"""No real user DB, client accounts, package installs or external network."""
import ast
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

from agenthq import core, registry, registry_probe, server

ROOT = Path(__file__).resolve().parents[1]
SKILL = "skill:frontend-state"


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.temp.name, "registry.db")
        self.conn = core.connect(self.db)
        for id, slug in [(1, "demo-a"), (2, "demo-b")]:
            self.conn.execute("INSERT INTO projects(id,name,slug) VALUES(?,?,?)", (id, slug, slug))
        self.conn.commit()

    def tearDown(self):
        self.conn.close()
        self.temp.cleanup()

    def item(self, ref=SKILL, pid=1):
        return next(x for x in registry.inspect(self.conn, pid)["entries"] if x["ref"] == ref)

    def set(self, op, ref=SKILL, pid=1, address="", **kw):
        row = self.item(ref, pid)
        return registry.change(self.conn, pid, ref, op, row["version"], row["sha256"], address,
                               project_token=row["project_token"], **kw)

    def cli(self, *args, good=True):
        env = {"HOME": self.temp.name, "AGENTHQ_DB": self.db, "PATH": os.defpath,
               "PYTHONDONTWRITEBYTECODE": "1"}
        result = subprocess.run([sys.executable, "-B", str(ROOT / "bin/agent-hq"), *args],
                                capture_output=True, env=env, cwd=self.temp.name, timeout=8)
        self.assertEqual(result.returncode == 0, good, result.stderr)
        return json.loads(result.stdout) if good else result.stderr

    def test_curated_coverage_licenses_and_real_digests(self):
        catalog = registry.catalog()
        tracks = {x["track"] for x in catalog.values()}
        self.assertTrue({"design","frontend","backend","qa","security","architecture","docs","performance"} <= tracks)
        for row in catalog.values():
            self.assertEqual(row["license"], "MIT")
            self.assertTrue(row["scopes"])
            if row["kind"] == "skill":
                raw = (ROOT / "skills" / row["name"] / "SKILL.md").read_bytes()
                self.assertEqual(registry._digest(raw), row["content_sha256"])

    def test_pin_enable_disable_uninstall_isolated_persistent_and_idempotent(self):
        self.assertEqual(self.item()["status"], "not pinned")
        self.assertFalse(registry._exists(self.conn))
        self.set("pin")
        self.assertFalse(self.set("pin")["changed"])
        self.set("enable")
        self.conn.close()
        self.conn = core.connect(self.db)
        self.assertEqual(self.item()["status"], "enabled")
        self.assertEqual(self.item(pid=2)["status"], "not pinned")
        self.set("disable")
        self.assertEqual(self.item()["status"], "disabled")
        self.set("uninstall")
        self.assertEqual(self.item()["status"], "not pinned")
        self.assertTrue((ROOT / "skills/frontend-state/SKILL.md").is_file())

    def test_changed_bytes_and_stale_review_fail_closed(self):
        read = registry.packaged.read_packaged
        def tamper(parts, limit):
            raw = read(parts, limit)
            return raw + b" altered" if parts == ("skills", "ui-design", "SKILL.md") else raw
        with mock.patch.object(registry.packaged, "read_packaged", side_effect=tamper), self.assertRaises(ValueError):
            registry.catalog()
        row = self.item()
        manifest = registry.MANIFEST
        def change_scope(parts, limit):
            raw = read(parts, limit)
            if parts != manifest:
                return raw
            data = json.loads(raw)
            data["skills"]["frontend-state"]["scopes"] = ["metadata:read"]
            return json.dumps(data).encode()
        with mock.patch.object(registry.packaged, "read_packaged", side_effect=change_scope):
            self.assertNotEqual(self.item()["sha256"], row["sha256"])
        for rev,digest in [("2.0.0",row["sha256"]),("1.0.0","0"*64)]:
            with self.assertRaises(ValueError):
                registry.change(self.conn,1,SKILL,"pin",rev,digest, project_token=row["project_token"])
        self.set("pin", expected_revision=None)
        with self.assertRaises(ValueError):
            self.set("enable", expected_revision=None)
        self.assertEqual(self.item()["status"], "disabled")

    def test_invalid_profiles_no_network_no_exec(self):
        ref = "mcp:loopback-http"
        for addr in ["https://service.test/mcp", "http://localhost:9000/mcp", "http://127.0.0.1:0/mcp",
                     "http://127.0.0.1:22/mcp", "http://127.0.0.1:65536/mcp", "file:///local",
                     "http://u:p@127.0.0.1:9000/mcp", "http://127.0.0.1:9000/mcp?token=redacted"]:
            with self.assertRaises(ValueError):
                self.set("pin", ref, address=addr)
        for pid in (None, True, 0, 3, 2**64):
            with self.assertRaises(ValueError):
                registry.inspect(self.conn, pid)
        for ref2 in ("shell:any", "mcp:unknown", "skill:../../file"):
            with self.assertRaises(ValueError):
                registry.change(self.conn,1,ref2,"enable","1.0.0","0"*64, project_token=registry._project(self.conn,1))
        with self.assertRaises(ValueError):
            server._apply_action(self.conn, {"action":"registry_inspect", "project_id":1, "command":"ignored"})
        with self.assertRaises(ValueError):
            server._apply_action(self.conn, {"action":"registry_probe","project_id":1})
        with mock.patch("socket.socket", side_effect=AssertionError), mock.patch("subprocess.Popen", side_effect=AssertionError):
            self.set("pin", ref, address="http://127.0.0.1:9999/mcp")
            self.set("enable", ref)
            self.assertIsNone(self.item(ref)["listed_at"])

    def test_stdio_requires_consent_and_real_listing_never_executes(self):
        ref = "mcp:agent-hq"
        with self.assertRaises(ValueError):
            registry_probe.probe(self.conn, 1, ref, True, registry._project(self.conn,1))
        self.set("pin", ref); self.set("enable", ref)
        with self.assertRaises(ValueError):
            registry_probe.probe(self.conn, 1, ref, False, registry._project(self.conn,1))
        with self.assertRaises(ValueError):
            registry_probe._stdio("0" * 64)
        # Execute the real isolated subprocess, inspect only its fixed
        # discovery inputs and ensure the fixture DB remains absent.
        real_run=subprocess.run
        def observed_run(argv, **kwargs):
            work=Path(kwargs["cwd"])
            self.assertEqual({p.name for p in (work/"agenthq").iterdir()},
                             {"__init__.py","core.py","mcp_server.py","agent_history_contract.py"})
            messages=[json.loads(line) for line in kwargs["input"].splitlines()]
            self.assertEqual([msg["method"] for msg in messages],
                             ["initialize","notifications/initialized","tools/list"])
            result=real_run(argv,**kwargs)
            self.assertFalse(Path(kwargs["env"]["AGENTHQ_DB"]).exists())
            return result
        with mock.patch.object(registry_probe.subprocess,"run",side_effect=observed_run):
            result = registry_probe.probe(self.conn, 1, ref, True, registry._project(self.conn,1))
        from agenthq import mcp_server
        self.assertEqual(result["tool_names"],sorted(tool["name"] for tool in mcp_server.TOOLS))
        self.assertEqual(len(result["tool_names"]),18)
        self.assertFalse(result["tool_executed"])
        self.assertIsNotNone(self.item(ref)["listed_at"])
        self.assertIsNone(self.item(ref, 2)["listed_at"])
        self.set("disable", ref)
        self.assertEqual(self.item(ref)["observed_tools"], [])

    def test_stdio_contract_is_digest_pinned_not_dynamically_discovered(self):
        files, reviewed = registry.stdio_sources()
        self.assertEqual(set(files),{"__init__.py","core.py","mcp_server.py","agent_history_contract.py"})
        contract=ast.parse(files["agent_history_contract.py"])
        self.assertFalse(any(isinstance(node,(ast.Import,ast.ImportFrom)) for node in ast.walk(contract)))
        read=registry.packaged.read_packaged
        def changed(parts,limit):
            raw=read(parts,limit)
            return raw+b"\n# changed reviewed schema\n" if parts==("agenthq","agent_history_contract.py") else raw
        with mock.patch.object(registry.packaged,"read_packaged",side_effect=changed):
            self.assertNotEqual(reviewed,registry.stdio_sources()[1])
            with mock.patch.object(registry_probe.subprocess,"run",side_effect=AssertionError("must not execute changed source")):
                with self.assertRaisesRegex(ValueError,"source changed after review"):
                    registry_probe._stdio(reviewed)

    def test_streamable_http_loopback_session_and_bounded_methods(self):
        ref = "mcp:loopback-http"
        seen = []
        class Fixture(BaseHTTPRequestHandler):
            def log_message(self, *args): pass
            def do_POST(self):
                msg = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                seen.append((msg["method"], self.headers.get("Mcp-Session-Id")))
                if msg["method"] == "notifications/initialized":
                    self.send_response(202); self.end_headers(); return
                result = {"protocolVersion":registry_probe.VERSION,"serverInfo":{"name":"fixture","version":"1"},"capabilities":{"tools":{}}} if msg["id"] == 1 else {
                    "tools":[{"name":"fixture_list","description":"private description not persisted"}]}
                self.send_response(200); self.send_header("Content-Type","application/json")
                if msg["id"] == 1:self.send_header("Mcp-Session-Id","synthetic-session")
                self.end_headers(); self.wfile.write(json.dumps({"jsonrpc":"2.0","id":msg["id"],"result":result}).encode())
        httpd = ThreadingHTTPServer(("127.0.0.1",0),Fixture)
        thread=threading.Thread(target=httpd.serve_forever,daemon=True);thread.start()
        try:
            self.set("pin", ref, address="http://127.0.0.1:%s/mcp"%httpd.server_port); self.set("enable",ref)
            out=registry_probe.probe(self.conn,1,ref,True, registry._project(self.conn,1))
            self.assertEqual(out["tool_names"],["fixture_list"])
            self.assertEqual(seen,[("initialize",None),("notifications/initialized","synthetic-session"),("tools/list","synthetic-session")])
            self.assertNotIn("private description", str(self.item(ref)))
        finally:
            httpd.shutdown();httpd.server_close();thread.join()

    def test_bad_discovery_outputs_not_accepted(self):
        for result in [{"tools":[{"name":"x"},{"name":"x"}]}, {"tools":[{"name":"invalid name"}]},
                       {"tools":[{}]},{"tools":[],"nextCursor":"p"}]:
            with self.assertRaises(ValueError):
                registry_probe._tool_names(json.dumps({"jsonrpc":"2.0","id":2,"result":result}).encode())
        with self.assertRaises(ValueError):registry_probe._result(b'{"jsonrpc":"2.0","id":true,"result":{}}',1)
        with self.assertRaises(ValueError):registry_probe._check_init(b'{"jsonrpc":"2.0","id":1,"result":{}}')

    def test_docs_cli_replay_and_effective_context(self):
        a = ("-p","demo-a","registry")
        self.assertEqual(self.cli(*a,"context"),[])
        row = self.cli(*a,"inspect",SKILL)
        self.assertIn("request B finish before A", row["instructions"])
        opts = ("--version",row["version"],"--sha256",row["sha256"],"--project-token",row["project_token"])
        self.cli(*a,"pin",SKILL,*opts);self.cli(*a,"enable",SKILL,*opts)
        self.assertEqual([x["ref"] for x in self.cli(*a,"context")],[SKILL])
        self.assertEqual(self.cli("-p","demo-b","registry","context"),[])
        self.cli(*a,"disable",SKILL,*opts)
        self.assertEqual(self.cli(*a,"context"),[])
        self.cli(*a,"uninstall",SKILL,*opts)
        self.cli("registry","list",good=False)

    def test_stale_observation_during_probe_does_not_update_new_pin(self):
        ref="mcp:agent-hq"
        self.set("pin",ref);self.set("enable",ref)
        def racing(_source_digest):
            self.set("disable",ref);self.set("enable",ref)
            return ["fixture"]
        with mock.patch.object(registry_probe,"_stdio",side_effect=racing), self.assertRaises(ValueError):
            registry_probe.probe(self.conn,1,ref,True, registry._project(self.conn,1))
        self.assertIsNone(self.item(ref)["listed_at"])

    def test_registry_core_has_no_process_or_transport_dependency(self):
        module=ast.parse((ROOT/"agenthq/registry.py").read_text())
        imported={a.name.split(".")[0] for n in ast.walk(module) if isinstance(n,ast.Import) for a in n.names}
        self.assertFalse(imported & {"socket","http","subprocess","requests","urllib3"})
        self.assertNotIn("registry_probe", (ROOT/"agenthq/registry.py").read_text())

    def replace_project(self):
        old = registry._project(self.conn, 1)
        core.forget_project(self.conn, 1)
        self.conn.execute("INSERT INTO projects(id,name,slug) VALUES(1,'demo-a','demo-a')")
        self.conn.commit()
        self.assertNotEqual(old, registry._project(self.conn, 1))

    def test_project_id_slug_reuse_cannot_replay_inspection_or_pin(self):
        row = self.item()
        old_token = row["project_token"]
        payload = {"action":"registry_change", "project_id":1, "project_token":old_token,
                   "ref":SKILL, "operation":"pin", "version":row["version"], "sha256":row["sha256"],
                   "endpoint":"", "expected_revision":None}
        self.replace_project()
        with self.assertRaisesRegex(ValueError, "identity changed"):
            server._apply_action(self.conn, dict(payload))
        with self.assertRaisesRegex(ValueError, "identity changed"):
            server._apply_action(self.conn, {"action":"registry_inspect", "project_id":1, "project_token":old_token})
        with self.assertRaises(ValueError):
            registry.change(self.conn,1,SKILL,"pin",row["version"],row["sha256"])
        self.assertIn(b"identity changed", self.cli("-p","demo-a","registry","pin",SKILL,"--version",
                      row["version"],"--sha256",row["sha256"],"--project-token",old_token,good=False))
        self.assertEqual(self.item()["status"],"not pinned")

    def test_project_replaced_between_validation_and_sql_transaction(self):
        row = self.item()
        real_catalog = registry.catalog
        def racing_catalog(*a, **kw):
            self.replace_project()
            return real_catalog(*a, **kw)
        with mock.patch.object(registry,"catalog",side_effect=racing_catalog):
            with self.assertRaisesRegex(ValueError,"identity changed"):
                registry.change(self.conn,1,SKILL,"pin",row["version"],row["sha256"],
                                project_token=row["project_token"])
        self.assertEqual(self.item()["status"],"not pinned")

    def test_project_path_rebind_invalidates_enabled_pins(self):
        self.set("pin"); self.set("enable")
        original = self.item()
        self.conn.execute("UPDATE projects SET path='/fictional/rebound' WHERE id=1")
        self.conn.commit()
        self.assertNotEqual(self.item()["project_token"], original["project_token"])
        self.assertEqual(self.item()["status"],"not pinned")
        with self.assertRaisesRegex(ValueError,"identity changed"):
            registry.change(self.conn,1,SKILL,"disable",original["version"],original["sha256"],
                            project_token=original["project_token"])
        self.set("pin")
        self.assertEqual(self.item()["status"],"disabled")
