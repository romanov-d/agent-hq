"""The local dashboard inventory reports observations, not live permissions."""
from contextlib import closing, ExitStack
import hashlib
import http.client
import json
import os
import re
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from unittest import mock

from agenthq import core, dashboard_catalog, mcp_server, server


class CatalogHTTPTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / "private-home"
        self.home.mkdir()
        (self.home / "auth.json").write_text("PRIVATE-AUTH-SENTINEL")
        (self.home / "config.toml").write_text("PRIVATE-CONFIG-SENTINEL")
        (self.home / "history.jsonl").write_text("PRIVATE-HISTORY-SENTINEL")
        (self.home / "agent-hq-install.json").write_text("PRIVATE-RECEIPT-SENTINEL")
        env = mock.patch.dict(os.environ, {"AGENTHQ_DB": str(self.root / "db.sqlite"),
                                           "CODEX_HOME": str(self.home),
                                           "AGENTHQ_TRANSCRIPTS": str(self.home / "*.jsonl")})
        env.start()
        self.addCleanup(env.stop)
        with closing(core.connect()) as conn:
            core.register(conn, str(self.root))
        self.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        t = threading.Thread(target=self.httpd.serve_forever,
                             kwargs={"poll_interval": .025}, daemon=True)
        t.start()
        self.addCleanup(t.join, 2)
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def call(self, path, headers=None, method="GET", body=None):
        with closing(http.client.HTTPConnection(*self.httpd.server_address, timeout=5)) as client:
            client.request(method, path, headers=headers or {}, body=body)
            response = client.getresponse()
            return response.status, response.headers, response.read()

    def test_inventory_is_shipped_and_presence_checks_are_not_access(self):
        # The receipt is deliberately invalid JSON: this page may check
        # presence but must never read or attempt to interpret it.
        old_open = os.open
        old_connect = socket.socket.connect

        def guarded_connect(sock, address):
            # The test client may reach its own loopback server; a GET handler
            # may not connect to an external service or execute a tool.
            if address != self.httpd.server_address:
                raise AssertionError("GET made an external connection")
            return old_connect(sock, address)

        def guarded_open(path, *args, **kwargs):
            if isinstance(path, (str, bytes, os.PathLike)) and os.fsdecode(path).startswith(str(self.home)):
                raise AssertionError("private Codex file read")
            return old_open(path, *args, **kwargs)

        with ExitStack() as context:
            context.enter_context(mock.patch("subprocess.Popen", side_effect=AssertionError("GET executed a subprocess")))
            context.enter_context(mock.patch("urllib.request.urlopen", side_effect=AssertionError("GET called network")))
            context.enter_context(mock.patch.object(socket.socket, "connect", new=guarded_connect))
            shell = context.enter_context(mock.patch.object(dashboard_catalog, "shutil"))
            context.enter_context(mock.patch("os.open", side_effect=guarded_open))
            context.enter_context(mock.patch.object(core, "agent_cost", side_effect=AssertionError("GET scanned transcripts")))
            shell.which.side_effect = lambda name: "/private/path/to/" + name if name in {
                "git", "gitleaks", "node"} else None
            code, headers, raw = self.call("/api/state")
        self.assertEqual(code, 200)
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertIsNone(headers.get("Access-Control-Allow-Origin"))
        inventory = json.loads(raw)["capabilities"]
        self.assertEqual(inventory["version"], json.loads(
            (dashboard_catalog.ROOT / "plugin.json").read_text())["version"])
        self.assertEqual([skill["name"] for skill in inventory["skills"]],
                         list(dashboard_catalog.SKILLS))
        self.assertTrue(all(skill["status"] == "bundled" and skill["description"]
                            and skill["content"] for skill in inventory["skills"]))
        self.assertEqual(inventory["tools"], [
            {"name": tool["name"], "description": tool["description"]}
            for tool in mcp_server.TOOLS])
        self.assertEqual(len(inventory["hooks"]), 5)
        self.assertEqual(inventory["checks"], {
            "codex_cli": False, "managed_receipt": True, "git": True,
            "python": True, "db": True, "model_access": "unverified",
            "oidc": {"state": "blocked_missing_mature_oidc_adapter",
                     "production_login_available": False, "fixture_boundary_available": True,
                     "credentials_issued": False, "network_requests": False, "authorization_granted": False}})
        toolchain = inventory["toolchain"]
        self.assertEqual(toolchain["scanners"], [
            {"name": "Gitleaks", "detected": True}, {"name": "OSV-Scanner", "detected": False},
            {"name": "Semgrep", "detected": False}])
        self.assertTrue(toolchain["node_detected"])
        self.assertEqual(shell.which.call_args_list, [mock.call(name) for name in (
            "codex", "git", "gitleaks", "osv-scanner", "semgrep", "node")])
        expected = json.loads(dashboard_catalog.ROOT.joinpath(*dashboard_catalog.TOOLCHAIN_PINS).read_text())["packages"]
        self.assertEqual(toolchain["mcp_pins"], [{"name": name, "version": expected[name]["version"],
                                                 "license": expected[name]["license"]}
                                                for name in ("@playwright/mcp", "chrome-devtools-mcp")])
        self.assertNotIn("/private/path/to/gitleaks", json.dumps(inventory))
        self.assertNotIn("/private/path/to/node", json.dumps(inventory))
        self.assertNotIn(str(self.home), json.dumps(inventory))
        self.assertNotIn("/private/path/to/git", json.dumps(inventory))
        for marker in (b"PRIVATE-AUTH-SENTINEL", b"PRIVATE-CONFIG-SENTINEL",
                       b"PRIVATE-HISTORY-SENTINEL", b"PRIVATE-RECEIPT-SENTINEL"):
            self.assertNotIn(marker, raw)

    def test_missing_receipt_does_not_infer_model_connection(self):
        (self.home / "agent-hq-install.json").unlink()
        code, _, raw = self.call("/api/state")
        self.assertEqual(code, 200)
        checks = json.loads(raw)["capabilities"]["checks"]
        self.assertFalse(checks["managed_receipt"])
        self.assertEqual(checks["model_access"], "unverified")

    def test_historical_report_has_explicit_artifact_provenance(self):
        code, _, raw = self.call("/api/state")
        self.assertEqual(code, 200)
        data = json.loads(raw)["capabilities"]["crash_lab"]
        self.assertTrue(data["available"])
        self.assertFalse(data["runtime_run"])
        self.assertEqual(data["provenance"], "checked-in historical example")
        self.assertEqual(data["artifact_sha256"], dashboard_catalog.HISTORICAL_REPORT_SHA256)
        source = dashboard_catalog.ROOT.joinpath(*dashboard_catalog.HISTORICAL_REPORT)
        self.assertEqual(data["report"], json.loads(source.read_text()))
        self.assertTrue(any(row["status"] == "mismatch" for row in data["report"]["rows"]))

    def test_toolchain_evidence_has_exact_reviewed_provenance(self):
        source = dashboard_catalog.ROOT.joinpath(*dashboard_catalog.TOOLCHAIN_EVIDENCE)
        code, _, raw = self.call("/api/state")
        self.assertEqual(code, 200)
        evidence = json.loads(raw)["capabilities"]["toolchain"]["evidence"]
        self.assertEqual(evidence["source"], "bundled synthetic example")
        if not source.exists() and dashboard_catalog.TOOLCHAIN_EVIDENCE_SHA256 is None:
            self.assertFalse(evidence["available"])
            self.assertIsNone(evidence["report"])
            self.assertIsNone(evidence["artifact_sha256"])
        else:
            self.assertTrue(evidence["available"])
            self.assertEqual(evidence["artifact_sha256"], dashboard_catalog.TOOLCHAIN_EVIDENCE_SHA256)
            self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), evidence["artifact_sha256"])
            self.assertEqual(evidence["report"], json.loads(source.read_text()))
            self.assertEqual(evidence["report"]["mcp"]["model_calls"], 0)

    def test_assets_and_local_host_guard(self):
        # Check the shipped picker explicitly; the loop below exercises every registered
        # asset. Adding a separately tested page should not break a fixed historical count.
        self.assertIn("/assets/project-picker.js", server.DASHBOARD_ASSETS)
        # No missing bundle and no registered file outside the shipped UI.
        html = (dashboard_catalog.ROOT / "agenthq" / "dashboard.html").read_text()
        referenced = set(re.findall(r'(?:src|href)="(/assets/[^"]+)"', html))
        self.assertTrue(referenced)
        self.assertEqual(set(server.DASHBOARD_ASSETS), referenced)
        self.assertIn("/assets/registry.js", server.DASHBOARD_ASSETS)
        for path, (filename, mime) in server.DASHBOARD_ASSETS.items():
            with self.subTest(path=path):
                code, headers, raw = self.call(path)
                self.assertEqual(code, 200)
                self.assertEqual(headers["Content-Type"], mime)
                self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
                self.assertEqual(headers["Content-Length"], str(len(raw)))
                self.assertEqual(headers["Cache-Control"], "no-store")
                self.assertEqual(raw, (dashboard_catalog.ROOT / "agenthq" / "dashboard" / filename).read_bytes())
                self.assertEqual(self.call(path, headers={"Host": "external.invalid"})[0], 403)
        self.assertEqual(self.call("/api/state", headers={"Host": "external.invalid"})[0], 403)

    def test_only_whitelisted_routes_and_no_new_write_actions(self):
        for path in ("/assets/not-present.js", "/assets/../server.py",
                     "/assets/%2e%2e/server.py", "/assets/base.css/../shell.js",
                     "/assets/base.css%00", "/assets/.env", "/plugin.json",
                     "/docs/examples/jinja-markupsafe/report.json", "/api/capabilities",
                     "/docs/examples/toolchain/evidence.json", "/toolchain/mcp-pins.json", "/api/toolchain"):
            with self.subTest(path=path):
                self.assertEqual(self.call(path)[0], 404)
        for action in ("install", "connect_model", "crash_lab_run", "security_scan", "visual_proof_run", "mcp_install"):
            code, _, _ = self.call("/api/action", method="POST",
                                   headers={"X-AgentHQ": "1"},
                                   body=json.dumps({"action": action}))
            self.assertEqual(code, 400)


class PackagedFileTests(unittest.TestCase):
    def test_symlink_nonregular_and_large_files_fail_closed(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            outside = root / "outside"
            outside.mkdir()
            (outside / "secret").write_text("do not expose")
            package = root / "package"
            package.mkdir()
            assets = package / "assets"
            assets.mkdir()
            (assets / "link").symlink_to(outside / "secret")
            (package / "directory-link").symlink_to(outside, target_is_directory=True)
            (assets / "large").write_bytes(b"x" * 100)
            (assets / "safe").write_bytes(b"ok")
            os.mkfifo(assets / "fifo")
            with mock.patch.object(dashboard_catalog, "ROOT", package):
                self.assertIsNone(dashboard_catalog.read_packaged(("assets", "link"), 100))
                self.assertIsNone(dashboard_catalog.read_packaged(("directory-link", "secret"), 100))
                self.assertIsNone(dashboard_catalog.read_packaged(("assets", "large"), 10))
                self.assertIsNone(dashboard_catalog.read_packaged(("assets", "fifo"), 100))
                self.assertIsNone(dashboard_catalog.read_packaged(("..", "outside", "secret"), 100))
                self.assertEqual(dashboard_catalog.read_packaged(("assets", "safe"), 10), b"ok")

    def test_catalog_gracefully_omits_missing_or_modified_sources(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            report = root.joinpath(*dashboard_catalog.HISTORICAL_REPORT)
            report.parent.mkdir(parents=True)
            report.write_text('{"title":"fake artifact","secret":"not for users"}')
            with mock.patch.object(dashboard_catalog, "ROOT", root):
                data = dashboard_catalog.snapshot()
            self.assertIsNone(data["version"])
            self.assertEqual(data["skills"], [])
            self.assertEqual(data["hooks"], [])
            self.assertFalse(data["checks"]["db"])
            self.assertFalse(data["crash_lab"]["available"])
            self.assertFalse(data["crash_lab"]["runtime_run"])
            self.assertIsNone(data["crash_lab"]["report"])
            self.assertNotIn("not for users", json.dumps(data))
            self.assertEqual(data["toolchain"]["mcp_pins"], [])
            self.assertEqual(data["toolchain"]["evidence"], {"available": False,
                "source": "bundled synthetic example", "report": None, "artifact_sha256": None})

    def test_mcp_pins_reject_modified_shape_and_symlink(self):
        original = dashboard_catalog.ROOT.joinpath(*dashboard_catalog.TOOLCHAIN_PINS).read_bytes()
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            path = root.joinpath(*dashboard_catalog.TOOLCHAIN_PINS)
            path.parent.mkdir(parents=True)
            path.write_bytes(original)
            with mock.patch.object(dashboard_catalog, "ROOT", root):
                self.assertEqual(len(dashboard_catalog._mcp_pins()), 2)
                for key, value in (("version", "latest"), ("license", "private-token"),
                                   ("repository", "https://untrusted.invalid/"),
                                   ("tarball", "file:///private/secret"), ("integrity", "sha512-invalid"),
                                   ("extra", "private")):
                    with self.subTest(key=key):
                        bad = json.loads(original)
                        bad["packages"]["@playwright/mcp"][key] = value
                        path.write_text(json.dumps(bad))
                        self.assertEqual(dashboard_catalog._mcp_pins(), [])
                bad = json.loads(original)
                bad["schema"] = True
                path.write_text(json.dumps(bad))
                self.assertEqual(dashboard_catalog._mcp_pins(), [])
                valid = json.loads(original)
                valid.pop("schema")
                path.write_text('{"schema":1,"schema":1,' + json.dumps(valid)[1:])
                self.assertEqual(dashboard_catalog._mcp_pins(), [])
                path.write_bytes(b"x" * (16 * 1024 + 1))
                self.assertEqual(dashboard_catalog._mcp_pins(), [])
                path.unlink()
                other = root / "elsewhere.json"
                other.write_bytes(original)
                path.symlink_to(other)
                self.assertEqual(dashboard_catalog._mcp_pins(), [])

    def test_toolchain_evidence_rejects_wrong_digest_bad_shape_and_symlink(self):
        # A synthetic unit-test object tests source validation, not scanners.
        expected = {"schema": 1, "source": "bundled synthetic example", "security": {},
                    "visual": {}, "mcp": {"model_calls": 0}}
        raw = json.dumps(expected).encode()
        digest = hashlib.sha256(raw).hexdigest()
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            path = root.joinpath(*dashboard_catalog.TOOLCHAIN_EVIDENCE)
            path.parent.mkdir(parents=True)
            path.write_bytes(raw)
            with mock.patch.object(dashboard_catalog, "ROOT", root), \
                    mock.patch.object(dashboard_catalog, "TOOLCHAIN_EVIDENCE_SHA256", digest):
                self.assertEqual(dashboard_catalog._toolchain_evidence(), {"available": True,
                    "source": "bundled synthetic example", "report": expected, "artifact_sha256": digest})
                path.write_bytes(raw + b"\n")
                self.assertFalse(dashboard_catalog._toolchain_evidence()["available"])
                bad = json.dumps(dict(expected, schema=True)).encode()
                path.write_bytes(bad)
                with mock.patch.object(dashboard_catalog, "TOOLCHAIN_EVIDENCE_SHA256",
                                       hashlib.sha256(bad).hexdigest()):
                    self.assertFalse(dashboard_catalog._toolchain_evidence()["available"])
                path.unlink()
                other = root / "elsewhere.json"
                other.write_bytes(raw)
                path.symlink_to(other)
                self.assertFalse(dashboard_catalog._toolchain_evidence()["available"])
                path.unlink()
                huge = b"x" * (dashboard_catalog.TOOLCHAIN_EVIDENCE_LIMIT + 1)
                path.write_bytes(huge)
                with mock.patch.object(dashboard_catalog, "TOOLCHAIN_EVIDENCE_SHA256",
                                       hashlib.sha256(huge).hexdigest()):
                    self.assertFalse(dashboard_catalog._toolchain_evidence()["available"])


if __name__ == "__main__":
    unittest.main()
