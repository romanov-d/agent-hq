#!/usr/bin/env python3
"""Real local scanner observations against three intentionally fictional commits.

No embedded credential is real; no dependency is installed and no source is
executed. Optional public offline advisory cache must be supplied explicitly.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agenthq.security_gate import SecurityGateError, run_security_gate


def _git(repo, *args):
    env = {"PATH": os.defpath, "HOME": str(repo.parent),
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_TERMINAL_PROMPT": "0", "GIT_AUTHOR_NAME": "Synthetic Fixture",
           "GIT_AUTHOR_EMAIL": "fixture@localhost",
           "GIT_COMMITTER_NAME": "Synthetic Fixture",
           "GIT_COMMITTER_EMAIL": "fixture@localhost",
           "GIT_AUTHOR_DATE": "2026-01-01T00:00:00Z",
           "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z"}
    return subprocess.check_output(
        ["git", "-c", "core.hooksPath=" + os.devnull, "-C", str(repo), *args],
        env=env, stderr=subprocess.DEVNULL, text=True, timeout=10).strip()


def create_fixture_versions(repo):
    repo.mkdir()
    _git(repo, "init", "-q")
    # This is intentionally fictional and not recognized as a real service token.
    fake = "AGENTHQ_" + "DEMO_" + "1234567890ABCDEF1234"
    (repo / "example.txt").write_text("DEMO_ONLY=" + fake + "\n", encoding="utf-8")
    (repo / "calculator.py").write_text("def example():\n    return eval('1+2')\n", encoding="utf-8")
    (repo / "requirements.txt").write_text("requests==2.19.1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "Synthetic insecure patterns")
    bad = _git(repo, "rev-parse", "HEAD")
    (repo / "example.txt").write_text("DEMO_ONLY=no-credential\n", encoding="utf-8")
    (repo / "calculator.py").write_text("def example():\n    return 3\n", encoding="utf-8")
    (repo / "requirements.txt").write_text("requests==2.32.5\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "Synthetic patterns removed; dependency version changed")
    intermediate = _git(repo, "rev-parse", "HEAD")
    # Real published release, selected after checking PyPI and separately
    # observing the public offline advisory dataset; no package installation.
    (repo / "requirements.txt").write_text("requests==2.33.0\n", encoding="utf-8")
    _git(repo, "add", "requirements.txt")
    _git(repo, "commit", "-qm", "Synthetic published dependency candidate")
    return bad, intermediate, _git(repo, "rev-parse", "HEAD")


def create_fixture(repo):
    """First and final synthetic SHAs for the focused regression tests."""
    bad, _, fixed = create_fixture_versions(repo)
    return bad, fixed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow-execute", action="store_true",
                        help="run trusted local installed scanners, without network")
    parser.add_argument("--osv-db", type=Path, help="reviewed public local OSV offline cache directory")
    args = parser.parse_args()
    if not args.allow_execute:
        parser.error("explicit --allow-execute is required")
    with tempfile.TemporaryDirectory(prefix="agent-hq-security-demo-") as directory:
        repo = Path(directory).resolve() / "synthetic-project"
        bad, intermediate, fixed = create_fixture_versions(repo)
        try:
            reports = {"schema": 1, "source": "synthetic", "baseline": bad,
                       "intermediate": intermediate, "candidate": fixed,
                       "before": run_security_gate(repo, bad, allow_execute=True, osv_db=args.osv_db),
                       "intermediate_result": run_security_gate(repo, intermediate, allow_execute=True, osv_db=args.osv_db),
                       "after": run_security_gate(repo, fixed, allow_execute=True, osv_db=args.osv_db)}
        except SecurityGateError as exc:
            parser.error(str(exc))
    print(json.dumps(reports, indent=2))
    before = {item["name"]: item for item in reports["before"]["scanners"]}
    after = {item["name"]: item for item in reports["after"]["scanners"]}
    # Demo proves only these two observations; dependency verdict remains
    # independently visible. Missing/error scanner observations are not success.
    if any(before[name]["status"] != "findings" or after[name]["status"] != "pass"
           for name in ("gitleaks", "semgrep")):
        return 2
    return 3 if reports["after"]["status"] == "not_verified" else (
        1 if reports["after"]["status"] == "findings" else 0)


if __name__ == "__main__":
    sys.exit(main())
