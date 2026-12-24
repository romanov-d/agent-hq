"""Security Gate tests use invented Git trees and optional installed scanners."""
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock

from agenthq import proof, security_gate as gate
from demo.security_gate_demo import create_fixture, _git


def evidence(code=0, timed_out=False, truncated=False, stderr=0):
    return {"exit_code": code, "timed_out": timed_out, "output_truncated": truncated,
            "duration_ms": 1, "stdout_bytes": 100, "stderr_bytes": stderr}


class GateTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.repo = self.root / "source"
        self.bad, self.fixed = create_fixture(self.repo)

    def test_explicit_opt_in_before_any_git_or_scanner_execution(self):
        with mock.patch.object(gate.crash_lab, "_pin") as pin:
            for consent in (False, None, 1, "yes"):
                with self.assertRaises(gate.SecurityGateError):
                    gate.run_security_gate(self.repo, self.bad, allow_execute=consent)
            pin.assert_not_called()

    def test_invalid_ref_and_missing_tools_not_verified(self):
        with self.assertRaises(gate.SecurityGateError):
            gate.run_security_gate(self.repo, "--help", allow_execute=True)
        with mock.patch.object(gate, "_executable", return_value=None):
            data = gate.run_security_gate(self.repo, self.bad, allow_execute=True)
        self.assertEqual(data["source_sha"], self.bad)
        self.assertEqual(data["status"], "not_verified")
        self.assertEqual(data["known_findings"], 0)
        self.assertTrue(all(r["status"] == "not_verified" and r["findings"] is None
                            for r in data["scanners"]))

    def test_scanner_errors_never_turn_zero_into_pass(self):
        for count, result in [(0, gate._base("demo")), (None, gate._base("demo"))]:
            self.assertEqual(gate._finish(result, count, evidence(127), (0, 1))["status"], "not_verified")
            self.assertIsNone(result["findings"])
        r = gate._finish(gate._base("demo"), 2, evidence(127), (0, 1))
        self.assertEqual((r["status"], r["findings"]), ("not_verified", 2))
        r = gate._finish(gate._base("demo"), 0, evidence(truncated=True), (0, 1))
        self.assertEqual((r["status"], r["findings"]), ("not_verified", None))

    def test_missing_database_with_json_packages_is_not_green(self):
        tree = self.root / "tree"
        tree.mkdir()
        (tree / "requirements.txt").write_text("requests==2.19.1\n")
        home = self.root / "home"
        home.mkdir()
        def fake_run(executable, args, home, budget, **kwargs):
            self.assertIn("--offline", args)
            self.assertIn("--no-resolve", args)
            self.assertNotIn("--download-offline-databases", args)
            source = args[args.index("--lockfile") + 1]
            return json.dumps({"results": [{"source": {"path": source, "type": "lockfile"},
                "packages": [{"package": {"ecosystem": "PyPI"}, "vulnerabilities": []}]}]}).encode(), evidence(127), "error"
        with mock.patch.object(gate, "_invoke", side_effect=fake_run):
            result = gate._osv(Path("/usr/bin/osv-scanner"), gate._base("osv-scanner"),
                               tree, home, proof._Budget(), None)
        self.assertEqual(result["status"], "not_verified")
        self.assertIsNone(result["findings"])
        self.assertEqual(result["package_count"], 1)

    def test_offline_scan_must_cover_all_lockfile_sources(self):
        tree = self.root / "tree"
        tree.mkdir()
        (tree / "requirements.txt").write_text("requests==2.19.1\n")
        (tree / "Pipfile.lock").write_text("{}")
        home = self.root / "home"
        home.mkdir()
        def fake_run(executable, args, home, budget, **kwargs):
            source = args[args.index("--lockfile") + 1]
            return json.dumps({"results": [{"source": {"path": source, "type": "lockfile"},
                "packages": [{"package": {"ecosystem": "PyPI"}, "vulnerabilities": []}]}]}).encode(), evidence(), None
        fake_db = [{"ecosystem": "PyPI", "sha256": "a" * 64, "bytes": 1}]
        with mock.patch.object(gate, "_copy_public_cache", return_value=fake_db), mock.patch.object(gate, "_invoke", side_effect=fake_run):
            result = gate._osv(Path("/usr/bin/osv-scanner"), gate._base("osv-scanner"),
                               tree, home, proof._Budget(), self.root)
        self.assertEqual(result["status"], "not_verified")
        self.assertIsNone(result["findings"])
        self.assertEqual((result["lockfile_count"], result["scanned_lockfiles"]), (2, 1))

    def test_requirements_directives_are_rejected_without_scanner_call(self):
        tree = self.root / "tree"
        tree.mkdir()
        (tree / "requirements.txt").write_text("-r ../../private.txt\n")
        home = self.root / "home"
        home.mkdir()
        with mock.patch.object(gate, "_invoke") as invoke:
            result = gate._osv(Path("/usr/bin/osv-scanner"), gate._base("osv-scanner"),
                               tree, home, proof._Budget(), None)
        self.assertEqual(result["status"], "not_verified")
        invoke.assert_not_called()

    def test_semgrep_must_cover_all_selected_python_files(self):
        tree = self.root / "tree"
        tree.mkdir()
        (tree / "first.py").write_text("print(1)\n")
        (tree / "second.py").write_text("print(2)\n")
        home = self.root / "home"
        home.mkdir()
        with mock.patch.object(gate, "_invoke", return_value=(
                b'{"results":[],"errors":[],"paths":{"scanned":["python/first.py"]}}', evidence(), None)):
            r = gate._semgrep(Path("/usr/bin/semgrep"), gate._base("semgrep"), tree, home, proof._Budget())
        self.assertEqual(r["status"], "not_verified")
        self.assertEqual((r["candidate_files"], r["scanned_files"]), (2, 1))

    @unittest.skipUnless(shutil.which("gitleaks") and shutil.which("semgrep"),
                         "optional local scanner executables are not installed")
    def test_real_scanners_on_pinned_synthetic_commits_no_raw_findings(self):
        # Deliberately dirty the live source; scanning uses pinned Git blobs.
        (self.repo / "calculator.py").write_text("raise RuntimeError('uncommitted source must not run')\n")
        source_status = _git(self.repo, "status", "--porcelain")
        before = gate.run_security_gate(self.repo, self.bad, allow_execute=True)
        after = gate.run_security_gate(self.repo, self.fixed, allow_execute=True)
        for report in (before, after):
            self.assertEqual(report["status"], "not_verified")  # no explicit OSV cache
            serialized = json.dumps(report)
            self.assertNotIn("AGENTHQ_DEMO_", serialized)
            self.assertNotIn(str(self.repo), serialized)
            self.assertNotIn("uncommitted source must not run", serialized)
        b = {r["name"]: r for r in before["scanners"]}
        a = {r["name"]: r for r in after["scanners"]}
        for name in ("gitleaks", "semgrep"):
            self.assertEqual(b[name]["status"], "findings", b[name])
            self.assertGreaterEqual(b[name]["findings"], 1)
            self.assertEqual(a[name]["status"], "pass", a[name])
            self.assertEqual(a[name]["findings"], 0)
            self.assertEqual(len(b[name]["executable_sha256"]), 64)
        self.assertEqual((b["osv-scanner"]["status"], a["osv-scanner"]["status"]),
                         ("not_verified", "not_verified"))
        self.assertIsNone(a["osv-scanner"]["findings"])
        self.assertEqual(source_status, _git(self.repo, "status", "--porcelain"))


if __name__ == "__main__":
    unittest.main()
