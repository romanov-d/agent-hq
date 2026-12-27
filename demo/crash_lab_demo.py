#!/usr/bin/env python3
"""Reproduce a green library release that breaks downstream checkout.

All Git revisions, smoke checks and adapter runs are real local operations on
synthetic fixtures. This demo makes no model calls and requires no account.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agenthq.crash_lab import run_manifest
from agenthq.crash_report import render_report
from demo.crash_lab_fixture import create_fixture


# Explicit fixture expectations, independent of the runner's verdicts and the
# producer library under test. Exit success is conditional on the whole matrix.
PRODUCER_VARIANTS = ("base", "head", "compatible")
CONSUMER_VARIANTS = ("base", "head")
CASE_OUTPUTS = {
    "checkout": {
        "single-item": {"charged_cents": 649, "currency": "USD"},
        "multiple-items-free-delivery": {"charged_cents": 6950, "currency": "USD"},
    },
    "reporting": {
        "single-item": {"merchandise_cents": 250},
        "multiple-items": {"merchandise_cents": 6950},
    },
}
EXPECTED_FAILURES = {
    ("checkout", "head", "base"): {"error": "quote missing total_cents"},
    ("checkout", "base", "head"): {"error": "quote missing totals.payable_cents"},
}


def require(condition, message):
    if not condition:
        raise ValueError(f"Fixture verification failed: {message}")


def verify_fixture(report, manifest):
    require(report.get("schema") == 1, "unexpected report schema")
    checks = report["producer_checks"]
    producer_variants = manifest["producer"]["variants"]
    require(len(checks) == len(PRODUCER_VARIANTS), "wrong producer smoke check count")
    require({item["variant"] for item in checks} == set(PRODUCER_VARIANTS), "missing producer variant")
    for check in checks:
        variant = check["variant"]
        require(check["sha"] == producer_variants[variant], f"wrong smoke SHA: {variant}")
        require(check["status"] == "pass", f"producer smoke failed: {variant}")
    consumer_variants = {item["name"]: item["variants"] for item in manifest["consumers"]}
    expected_rows = {(consumer, producer, revision) for consumer in CASE_OUTPUTS
                     for producer in PRODUCER_VARIANTS for revision in CONSUMER_VARIANTS}
    seen_rows = set()
    for row in report["rows"]:
        key = (row["consumer"], row["producer_variant"], row["consumer_variant"])
        label = "/".join(key)
        require(key in expected_rows and key not in seen_rows, f"unexpected or duplicate row: {label}")
        seen_rows.add(key)
        consumer, producer, revision = key
        require(row["producer_sha"] == producer_variants[producer], f"wrong producer SHA: {label}")
        require(row["consumer_sha"] == consumer_variants[consumer][revision], f"wrong consumer SHA: {label}")
        expected_status = "mismatch" if key in EXPECTED_FAILURES else "pass"
        require(row["status"] == expected_status, f"wrong row status: {label} (expected {expected_status})")
        cases = row["cases"]
        expected_outputs = CASE_OUTPUTS[consumer]
        require(len(cases) == len(expected_outputs), f"wrong case count: {label}")
        require({case["id"] for case in cases} == set(expected_outputs), f"wrong case IDs: {label}")
        for case in cases:
            expected = expected_outputs[case["id"]]
            actual = EXPECTED_FAILURES.get(key, expected)
            require(case["status"] == expected_status, f"wrong case status: {label}/{case['id']}")
            require(case["expected"] == expected, f"wrong expected output: {label}/{case['id']}")
            require(case["actual"] == actual, f"wrong actual output: {label}/{case['id']}")
        counterexample = row.get("counterexample")
        if expected_status == "mismatch":
            require(isinstance(counterexample, dict) and counterexample["status"] == "mismatch"
                    and counterexample["id"] in expected_outputs
                    and counterexample["actual"] == EXPECTED_FAILURES[key],
                    f"missing or wrong counterexample: {label}")
        else:
            require(counterexample is None, f"unexpected counterexample: {label}")
    require(seen_rows == expected_rows, "incomplete compatibility matrix")


def write_new_output(path, data):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(path, flags, 0o600), "w", encoding="utf-8") as f:
        f.write(data)


def run(root, keep):
    manifest_path, authority = create_fixture(root,finite_scope=True)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    report = run_manifest(manifest_path, allow_execute=True, finite_fixture=authority)
    data = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if keep:
        report_path, html_path = root / "report.json", root / "report.html"
        write_new_output(report_path, data)
        write_new_output(html_path, render_report(report))
        print(f"Manifest: {manifest_path}\nJSON: {report_path}\nHTML: {html_path}", file=sys.stderr)
    sys.stdout.write(data)
    verify_fixture(report, manifest)
    print("Fixture verified: all producer smoke checks pass; the deliberate checkout mismatches "
          "are reproduced; compatibility restoration, migration and the negative control pass.", file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keep", metavar="NEW_DIRECTORY", type=Path,
                        help="retain local fixture repos, manifest, and offline JSON/HTML reports in a new directory")
    args = parser.parse_args()
    try:
        if args.keep:
            root = args.keep.expanduser().absolute()
            if root.exists() or root.is_symlink():
                parser.error("--keep requires a new directory; existing data is never overwritten")
            root.mkdir(mode=0o700)
            run(root.resolve(), keep=True)
        else:
            with tempfile.TemporaryDirectory(prefix="agent-hq-crash-lab-") as tmp:
                run(Path(tmp), keep=False)
    except (ValueError, OSError, RuntimeError, LookupError, TypeError, AttributeError, subprocess.SubprocessError) as exc:
        print(f"Crash Lab demo failed: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
