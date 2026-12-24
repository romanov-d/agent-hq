"""Crash Lab integration tests using real, freshly-created offline Git repositories."""
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agenthq import crash_lab
from agenthq.crash_lab import CrashLabError, run_manifest
from demo.crash_lab_fixture import create_fixture


PASS = "pass"
MISMATCH = "mismatch"
ERROR = "error"


def row(report, producer, consumer, name=None):
    found = [r for r in report["rows"] if r["producer_variant"] == producer
             and r["consumer_variant"] == consumer and (name is None or r["consumer"] == name)]
    assert len(found) == 1, (producer, consumer, name, found)
    return found[0]


class CrashLabTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def git(self, cwd, *args):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                   GIT_TERMINAL_PROMPT="0", GIT_AUTHOR_NAME="Fixture",
                   GIT_AUTHOR_EMAIL="fixture@localhost", GIT_COMMITTER_NAME="Fixture",
                   GIT_COMMITTER_EMAIL="fixture@localhost")
        result = subprocess.run(["git", "-c", "core.hooksPath=" + os.devnull, "-C", str(cwd), *args],
                                env=env, text=True, capture_output=True, check=True)
        return result.stdout.strip()

    def init_repo(self, path):
        path.mkdir()
        self.git(path, "init", "-q")

    def commit(self, path, title):
        self.git(path, "add", ".")
        self.git(path, "commit", "-qm", title)
        return self.git(path, "rev-parse", "HEAD")

    def save(self):
        self.manifest_path.write_text(json.dumps(self.manifest))
        return self.manifest_path

    def setup_custom(self, *, match_value=None, mismatch_value=None, adapter=None, smoke=None, cases=None):
        self.producer, self.consumer = self.root / "producer", self.root / "consumer"
        self.init_repo(self.producer)
        self.init_repo(self.consumer)
        self.marker = self.root / "smoke-ran"
        (self.producer / "smoke.py").write_text(smoke if smoke is not None else
            "from pathlib import Path\nPath(" + repr(str(self.marker)) + ").touch()\n")
        match_value = {"paid": 1, "states": [False]} if match_value is None else match_value
        mismatch_value = {"paid": True, "states": [0]} if mismatch_value is None else mismatch_value
        (self.producer / "value.json").write_text(json.dumps(match_value))
        base = self.commit(self.producer, "producer baseline")
        (self.producer / "value.json").write_text(json.dumps(mismatch_value))
        head = self.commit(self.producer, "producer incompatible change")
        (self.producer / "value.json").write_text(json.dumps(match_value))
        compatible = self.commit(self.producer, "producer compatible correction")
        (self.consumer / "check.py").write_text(adapter if adapter is not None else
            "import json, os, sys\nfrom pathlib import Path\n"
            "assert 'CRASH_LAB_UNRELATED_SECRET' not in os.environ\n"
            "json.load(sys.stdin)\n"
            "assert Path('check.py').is_file()\n"
            "print((Path(sys.argv[1]) / 'value.json').read_text())\n")
        cb = self.commit(self.consumer, "consumer baseline")
        (self.consumer / "readme.txt").write_text("consumer change\n")
        ch = self.commit(self.consumer, "consumer checkpoint")
        if cases is None:
            cases = [
                {"id": "long", "input": {"word": "longer input"}, "expected": match_value},
                {"id": "short", "input": {}, "expected": match_value},
            ]
        self.manifest_path = self.root / "manifest.json"
        self.manifest = {"schema": 1, "title": "Synthetic crash lab",
            "producer": {"repo": "producer", "variants": {"base": base, "head": head, "compatible": compatible}, "smoke": "smoke.py"},
            "consumers": [{"name": "client", "repo": "consumer", "variants": {"base": cb, "head": ch},
                           "adapter": "check.py", "cases": cases}]}
        return self.save()

    def invoke(self):
        return run_manifest(self.manifest_path, allow_execute=True)

    def test_public_fixture_has_real_failure_and_both_mitigations(self):
        path = create_fixture(self.root / "public-demo")
        manifest = json.loads(path.read_text())
        report = run_manifest(path, allow_execute=True)
        self.assertEqual(report["schema"], 1)
        self.assertEqual({c["variant"] for c in report["producer_checks"]}, {"base", "head", "compatible"})
        self.assertTrue(all(c["status"] == PASS for c in report["producer_checks"]))
        expected = {(p, c) for p in ("base", "head", "compatible") for c in ("base", "head")}
        for consumer in manifest["consumers"]:
            name = consumer["name"]
            self.assertEqual({(r["producer_variant"], r["consumer_variant"]) for r in report["rows"] if r["consumer"] == name}, expected)
            for producer, variant in expected:
                current = row(report, producer, variant, name)
                self.assertEqual(current["producer_sha"], manifest["producer"]["variants"][producer])
                self.assertEqual(current["consumer_sha"], consumer["variants"][variant])
                self.assertEqual({c["id"] for c in current["cases"]}, {c["id"] for c in consumer["cases"]})
        # At least an affected consumer has two distinct green fixes; a control stays green throughout.
        affected = [c["name"] for c in manifest["consumers"] if row(report, "head", "base", c["name"])["status"] == MISMATCH]
        controls = [c["name"] for c in manifest["consumers"] if all(row(report, p, cvar, c["name"])["status"] == PASS for p, cvar in expected)]
        self.assertEqual(affected, ["checkout"])
        self.assertEqual(controls, ["reporting"])
        self.assertEqual(row(report, "base", "head", "checkout")["status"], MISMATCH)
        self.assertEqual(row(report, "compatible", "head", "checkout")["status"], PASS)
        for name in affected:
            self.assertEqual(row(report, "base", "base", name)["status"], PASS)
            self.assertEqual(row(report, "compatible", "base", name)["status"], PASS)
            self.assertEqual(row(report, "head", "head", name)["status"], PASS)
            failure = row(report, "head", "base", name)
            witness = failure["counterexample"]
            self.assertIn(witness, failure["cases"])
            self.assertEqual(witness["status"], MISMATCH)
            self.assertEqual(witness["id"], "single-item")
            self.assertEqual(witness["actual"], {"error": "quote missing total_cents"})
            self.assertEqual(witness["expected"], {"charged_cents": 649, "currency": "USD"})

    def test_before_fix_exists_only_requested_variants_are_run(self):
        self.setup_custom()
        del self.manifest["producer"]["variants"]["compatible"]
        del self.manifest["consumers"][0]["variants"]["head"]
        report = run_manifest(self.save(), allow_execute=True)
        self.assertEqual({c["variant"] for c in report["producer_checks"]}, {"base", "head"})
        self.assertEqual(len(report["rows"]), 2)
        self.assertEqual(row(report, "base", "base")["status"], PASS)
        self.assertEqual(row(report, "head", "base")["status"], MISMATCH)
        self.assertTrue(all(r["consumer_variant"] == "base" for r in report["rows"]))

    def test_producer_head_required_and_unknown_variant_rejected(self):
        self.setup_custom()
        head = self.manifest["producer"]["variants"].pop("head")
        with self.assertRaises(CrashLabError):
            run_manifest(self.save(), allow_execute=True)
        self.manifest["producer"]["variants"]["head"] = head
        self.manifest["producer"]["variants"]["invented"] = head
        with self.assertRaises(CrashLabError):
            run_manifest(self.save(), allow_execute=True)
        self.assertFalse(self.marker.exists())

    def test_cli_writes_new_private_report_and_never_touches_hq_database(self):
        self.setup_custom()
        del self.manifest["producer"]["variants"]["compatible"]
        del self.manifest["consumers"][0]["variants"]["head"]
        self.save()
        db = self.root / "unopened.db"
        output = self.root / "result.json"
        page = self.root / "result.html"
        cli = Path(__file__).resolve().parents[1] / "bin" / "agent-hq"
        env = dict(os.environ, AGENTHQ_DB=str(db), HOME=str(self.root))
        # Popen's umask keyword was only added in Python 3.9. Change the mask
        # in a private child and exec the CLI, without altering the test process.
        child = "import os, sys; os.umask(0); os.execv(sys.executable, [sys.executable, '-B', *sys.argv[1:]])"
        args = [sys.executable, "-B", "-c", child, str(cli), "crash-lab", "run", str(self.manifest_path),
                "--report", str(output), "--html", str(page)]
        def cli_run(*extra):
            return subprocess.run(args + list(extra), env=env, cwd=str(self.root), text=True,
                                  capture_output=True, timeout=30)
        refusal = cli_run()
        self.assertEqual(refusal.returncode, 2)
        self.assertFalse(output.exists())
        self.assertFalse(page.exists())
        self.assertFalse(db.exists())
        self.assertFalse(self.marker.exists())
        result = cli_run("--allow-execute")
        self.assertEqual(result.returncode, 1, result.stderr)
        original = output.read_bytes()
        initial_html = page.read_bytes()
        self.assertEqual(json.loads(result.stdout), json.loads(original))
        self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(page.stat().st_mode), 0o600)
        self.assertFalse(db.exists())
        self.assertTrue(self.marker.exists())
        self.marker.unlink()
        again = cli_run("--allow-execute")
        self.assertEqual(again.returncode, 2)
        self.assertFalse(self.marker.exists())
        self.assertEqual(output.read_bytes(), original)
        self.assertEqual(page.read_bytes(), initial_html)
        self.assertFalse(db.exists())

    def test_explicit_execution_consent_is_required(self):
        self.setup_custom()
        for consent in [False, None, 1, "yes"]:
            with self.subTest(consent=consent), self.assertRaises((CrashLabError, PermissionError)):
                run_manifest(self.manifest_path, allow_execute=consent)
            self.assertFalse(self.marker.exists())

    def test_selection_of_pinned_commits_and_working_sources_untouched(self):
        self.setup_custom()
        (self.producer / "value.json").write_text(json.dumps({"later": "committed"}))
        newest = self.commit(self.producer, "unrelated new revision")
        self.assertNotIn(newest, self.manifest["producer"]["variants"].values())
        (self.producer / "value.json").write_text("uncommitted source must remain unchanged")
        (self.consumer / "check.py").write_text("raise Exception('uncommitted must not run')")
        (self.consumer / "untracked").write_text("not in git")
        def snapshot(path):
            return (self.git(path, "rev-parse", "HEAD"), self.git(path, "status", "--porcelain"),
                    self.git(path, "show-ref"), self.git(path, "diff"))
        before = (snapshot(self.producer), snapshot(self.consumer))
        report = self.invoke()
        self.assertEqual(row(report, "base", "base")["status"], PASS)
        self.assertEqual(row(report, "head", "base")["status"], MISMATCH)
        self.assertEqual(row(report, "compatible", "base")["status"], PASS)
        self.assertEqual(before, (snapshot(self.producer), snapshot(self.consumer)))
        self.assertEqual((self.consumer / "untracked").read_text(), "not in git")

    def test_type_exact_json_and_smallest_declared_witness(self):
        self.setup_custom()
        report = self.invoke()
        fail = row(report, "head", "base")
        self.assertEqual(fail["status"], MISMATCH)
        # Python considers True == 1 and False == 0; JSON values are not interchangeable.
        self.assertTrue(all(c["status"] == MISMATCH for c in fail["cases"]))
        self.assertEqual(fail["counterexample"]["id"], "short")
        self.assertEqual(fail["counterexample"]["input"], {})
        self.assertIs(fail["counterexample"]["actual"]["paid"], True)
        self.assertIs(type(fail["counterexample"]["expected"]["paid"]), int)
        self.assertEqual(row(report, "base", "base")["status"], PASS)
        self.assertIsNone(row(report, "base", "base")["counterexample"])

    def test_adapter_nonzero_and_invalid_json_are_errors_not_mismatches(self):
        self.setup_custom(adapter="import json, sys\njson.load(sys.stdin)\nprint('{}')\nsys.exit(9)\n")
        result = self.invoke()
        self.assertTrue(all(r["status"] == ERROR for r in result["rows"]))
        self.assertTrue(all(c["status"] == ERROR for r in result["rows"] for c in r["cases"]))
        self.assertTrue(all(r["counterexample"] is None for r in result["rows"]))

    def test_adapter_malformed_output_is_not_a_valid_value(self):
        self.setup_custom(adapter="print('not JSON')\n")
        result = self.invoke()
        self.assertTrue(all(r["status"] == ERROR for r in result["rows"]))

    def test_invalid_or_non_commit_refs_rejected_before_execution(self):
        self.setup_custom()
        blob = self.git(self.producer, "rev-parse", "HEAD:value.json")
        for invalid in [blob, "0" * 40, "--help", "HEAD~1", "HEAD:smoke.py"]:
            self.manifest["producer"]["variants"]["head"] = invalid
            with self.subTest(ref=invalid), self.assertRaises(CrashLabError):
                run_manifest(self.save(), allow_execute=True)
            self.assertFalse(self.marker.exists())

    def test_adapter_path_cannot_escape_repository(self):
        self.setup_custom()
        outside = self.root / "outside.py"
        outside.write_text("from pathlib import Path\nPath(" + repr(str(self.root / "bad")) + ").touch()")
        for invalid in ["../outside.py", str(outside), "../../outside.py", ".git/config"]:
            self.manifest["consumers"][0]["adapter"] = invalid
            with self.subTest(path=invalid), self.assertRaises(CrashLabError):
                run_manifest(self.save(), allow_execute=True)
            self.assertFalse((self.root / "bad").exists())
        self.assertFalse(self.marker.exists())

    def test_local_refs_are_pinned_to_full_sha(self):
        self.setup_custom()
        pinned = self.manifest["producer"]["variants"]["head"]
        self.git(self.producer, "branch", "candidate-branch", pinned)
        self.manifest["producer"]["variants"]["head"] = "candidate-branch"
        report = run_manifest(self.save(), allow_execute=True)
        self.assertEqual(row(report, "head", "base")["producer_sha"], pinned)
        self.assertEqual(row(report, "head", "base")["status"], MISMATCH)

    def test_tracked_symlink_adapter_rejected(self):
        self.setup_custom()
        (self.consumer / "alias.py").symlink_to("check.py")
        aliased = self.commit(self.consumer, "linked adapter")
        self.manifest["consumers"][0]["variants"] = {"base": aliased, "head": aliased}
        self.manifest["consumers"][0]["adapter"] = "alias.py"
        with self.assertRaises(CrashLabError):
            run_manifest(self.save(), allow_execute=True)
        self.assertFalse(self.marker.exists())

    def test_unrelated_environment_secret_not_forwarded(self):
        self.setup_custom()
        with patch.dict(os.environ, {"CRASH_LAB_UNRELATED_SECRET": "fictional-secret"}):
            report = self.invoke()
        self.assertEqual(row(report, "base", "base")["status"], PASS)
        self.assertNotIn("fictional-secret", json.dumps(report))

    def test_fresh_independent_snapshots_for_every_probe(self):
        self.setup_custom(adapter="import json, sys\nfrom pathlib import Path\n"
                          "json.load(sys.stdin)\np = Path(sys.argv[1]) / 'value.json'\n"
                          "print(p.read_text())\np.write_text('contamination')\n")
        report = self.invoke()
        for p in ("base", "compatible"):
            for c in ("base", "head"):
                self.assertEqual(row(report, p, c)["status"], PASS)
        self.assertEqual(row(report, "head", "base")["status"], MISMATCH)

    def test_duplicate_case_ids_and_unknown_fields_rejected(self):
        self.setup_custom()
        first = self.manifest["consumers"][0]["cases"][0]
        second = self.manifest["consumers"][0]["cases"][1]
        second["id"] = first["id"]
        with self.assertRaises(CrashLabError):
            run_manifest(self.save(), allow_execute=True)
        second["id"] = "unique"
        first["command"] = "ignored?"
        with self.assertRaises(CrashLabError):
            run_manifest(self.save(), allow_execute=True)
        self.assertFalse(self.marker.exists())

    def test_duplicate_json_keys_and_nonfinite_observations_are_rejected(self):
        self.setup_custom(adapter="print('{\"x\":1,\"x\":2}')\n")
        report = self.invoke()
        self.assertTrue(all(r["status"] == ERROR for r in report["rows"]))
        self.manifest_path.write_text(self.manifest_path.read_text().replace('"schema": 1', '"schema": 1, "schema": 1'))
        with self.assertRaises(CrashLabError):
            run_manifest(self.manifest_path, allow_execute=True)

    def test_smoke_failure_is_not_green(self):
        self.setup_custom(smoke="raise SystemExit(7)\n")
        report = self.invoke()
        self.assertTrue(all(c["status"] == ERROR for c in report["producer_checks"]))
        self.assertEqual(row(report, "base", "base")["status"], PASS)

    def test_nonfinite_json_inputs_rejected_before_execution(self):
        self.setup_custom()
        self.manifest["consumers"][0]["cases"][0]["expected"] = float("nan")
        with self.assertRaises(CrashLabError):
            run_manifest(self.save(), allow_execute=True)
        self.assertFalse(self.marker.exists())

    def test_adapter_timeout_is_error_and_diagnostic_evidence(self):
        self.setup_custom(adapter="import time\ntime.sleep(3)\nprint('null')\n")
        del self.manifest["producer"]["variants"]["compatible"]
        del self.manifest["consumers"][0]["variants"]["head"]
        self.manifest["consumers"][0]["cases"] = self.manifest["consumers"][0]["cases"][:1]
        with patch.object(crash_lab, "_PROCESS_TIMEOUT", 0.3):
            report = run_manifest(self.save(), allow_execute=True)
        self.assertTrue(all(r["status"] == ERROR for r in report["rows"]))
        self.assertTrue(all(c["evidence"]["timed_out"] for r in report["rows"] for c in r["cases"]))

    def test_manifest_and_matrix_limits_fail_before_probes(self):
        self.setup_custom()
        self.manifest_path.write_bytes(b" " * (crash_lab._MANIFEST_LIMIT + 1))
        with self.assertRaises(CrashLabError):
            self.invoke()
        cases = [{"id": f"case-{idx}", "input": {}, "expected": None} for idx in range(12)]
        consumer = self.manifest["consumers"][0]
        consumer["cases"] = cases
        self.manifest["consumers"].append(dict(consumer, name="second"))
        with self.assertRaises(CrashLabError):
            run_manifest(self.save(), allow_execute=True)
        self.assertFalse(self.marker.exists())

    def test_raw_stderr_is_not_reported(self):
        self.setup_custom(adapter="import sys\nprint('FICTIONAL-SECRET-STDERR', file=sys.stderr)\nsys.exit(1)\n")
        report = self.invoke()
        self.assertTrue(all(r["status"] == ERROR for r in report["rows"]))
        self.assertNotIn("FICTIONAL-SECRET-STDERR", json.dumps(report))

    def test_excessive_adapter_output_is_bounded_and_not_a_pass(self):
        self.setup_custom(adapter="import json\nprint(json.dumps('x' * 262144))\n")
        report = self.invoke()
        self.assertTrue(all(r["status"] == ERROR for r in report["rows"]))
        self.assertLess(len(json.dumps(report)), 30000)
