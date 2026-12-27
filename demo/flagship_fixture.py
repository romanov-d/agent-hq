#!/usr/bin/env python3
"""Build a real disposable B/X/F/R web fixture and run local native checks.

No model, account, external site, package download or user projects. Literal
source below is deliberate, reviewable fixture material. Separate journey and
HQ proof tooling consume exact commits; no browser observations, HQ mission
attempts or verification receipts are simulated here.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import time

SCHEMA = "agenthq.flagship.fixture/1"
SOURCE = Path(__file__).resolve()
SOURCE_ROOT = SOURCE.parents[1]
JOURNEY = {
    "schema": "agenthq.journey/1",
    "scenario_id": "focus-status-save",
    "entry": "status.html",
    "files": ["status.html", "status.mjs", "state.mjs", "app.css"],
    "matrix": [
        {"browser": "chromium", "width": 1280, "height": 900, "theme": "light"},
        {"browser": "webkit", "width": 390, "height": 844, "theme": "light"},
    ],
    "steps": [
        {"id": "expect-available-before-save", "action": "expect",
         "target": {"role": "status", "name": "Current status"},
         "assertion": "text", "value": "Current status: Available"},
        {"id": "choose-focus", "action": "click",
         "target": {"role": "radio", "name": "Focus"}},
        {"id": "save-status", "action": "click",
         "target": {"role": "button", "name": "Save status"}},
        {"id": "expect-focus-after-save", "action": "expect",
         "target": {"role": "status", "name": "Current status"},
         "assertion": "text", "value": "Current status: Focus"},
    ],
}
HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Focus Status</title>
  <link rel="stylesheet" href="app.css">
  <script type="module" src="status.mjs"></script>
</head>
<body>
  <main>
    <div class="brand"><span class="mark" aria-hidden="true"></span> Focus Status</div>
    <section class="card" aria-labelledby="heading">
      <header>
        <p class="eyebrow">WORKSPACE PREFERENCES</p>
        <h1 id="heading">Your status</h1>
        <p class="description">Let your team know whether you are available or focusing.</p>
      </header>
      <div class="status-card">
        <span class="signal" aria-hidden="true"></span>
        <p role="status" aria-label="Current status" id="current">Current status: Available</p>
      </div>
      <form id="preferences">
        <fieldset>
          <legend>Choose a status</legend>
          <label class="choice">
            <input type="radio" name="status" value="Available" checked aria-label="Available">
            <span class="choice-copy"><span class="choice-name">Available</span>
            <span class="choice-description">Open for conversations and reviews.</span></span>
          </label>
          <label class="choice">
            <input type="radio" name="status" value="Focus" aria-label="Focus">
            <span class="choice-copy"><span class="choice-name">Focus</span>
            <span class="choice-description">Keep interruptions to a minimum.</span></span>
          </label>
        </fieldset>
        <footer>
          <button type="submit">Save status</button>
          <p id="confirmation" aria-live="polite"></p>
        </footer>
      </form>
    </section>
    <p class="footnote">A local Agent HQ regression fixture.</p>
  </main>
</body>
</html>
"""
CSS = """*{box-sizing:border-box}
:root{color:#152331;background:#edf1f3;font-family:system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;font-size:16px;line-height:1.45}
body{margin:0;min-height:100vh}
main{width:min(100%,620px);margin:0 auto;padding:54px 24px}
.brand{display:flex;align-items:center;gap:10px;font-weight:650;font-size:18px;margin-bottom:26px}
.mark{width:24px;height:24px;border-radius:8px;background:#1f625b;display:inline-grid;place-items:center}
.mark::before{content:"";width:10px;height:10px;border:2px solid #fff;border-radius:4px;transform:rotate(45deg)}
.card{background:#fff;border-radius:20px;padding:36px;box-shadow:0 12px 40px rgba(27,52,61,.06)}
.eyebrow{font-size:11px;letter-spacing:.11em;font-weight:720;color:#52666b;margin:0 0 8px}
h1{font-size:32px;font-weight:700;letter-spacing:-.03em;line-height:1.16;margin:0;color:#12242c}
.description{font-size:15px;line-height:1.5;margin:12px 0 24px;color:#51636b}
.status-card{background:#e8f4ef;padding:15px 16px;border-radius:12px;display:flex;align-items:center;gap:10px;margin-bottom:28px;color:#214f45}
.signal{width:10px;height:10px;border-radius:50%;background:#29866b;flex:none}
.status-card p{font-size:15px;line-height:1.35;font-weight:650;margin:0}
fieldset{padding:0;margin:0;border:0;min-inline-size:0}
legend{font-size:14px;font-weight:675;margin-bottom:10px;color:#273d45}
.choice{display:flex;gap:12px;align-items:center;padding:15px 14px;border:1px solid #dce5e7;border-radius:12px;margin:0 0 9px;min-height:66px;cursor:pointer}
.choice:has(input:checked){border-color:#26655b;background:#f2f8f6}
input{width:19px;height:19px;margin:0;accent-color:#24665b;flex:none}
.choice-copy{display:grid;gap:3px;min-width:0}
.choice-name{font-weight:620;font-size:15px}
.choice-description{font-size:13px;color:#566b70}
footer{display:flex;gap:16px;align-items:center;margin-top:24px;min-height:48px}
button{color:#fff;background:#205f55;border:none;border-radius:10px;padding:13px 22px;min-height:48px;min-width:132px;font-family:inherit;font-weight:650;font-size:15px;cursor:pointer}
button:hover{background:#19483f}
button:focus-visible,input:focus-visible{outline:2px solid #1658b3;outline-offset:3px}
#confirmation{font-size:14px;color:#22584b;font-weight:640;margin:0}
.footnote{font-size:12px;color:#64757a;margin:22px 0 0;text-align:center}
@media(max-width:480px){main{padding:24px 16px}.brand{margin-bottom:18px}.card{padding:24px;border-radius:16px}h1{font-size:28px}.description{margin-bottom:20px}.status-card{margin-bottom:24px}.choice{padding:13px 12px}.choice-description{font-size:12px}}
"""
STATE_GOOD = """const STATUSES = ["Available", "Focus"];

// One state transition shared by the rendered form and the functional test.
export function saveStatus(previous, selected) {
  if (!STATUSES.includes(previous) || !STATUSES.includes(selected)) {
    throw new TypeError("Invalid status");
  }
  return selected;
}
"""
STATE_BAD = STATE_GOOD.replace("  return selected;\n", "  return previous;\n")
UI = """import { saveStatus } from "./state.mjs";

let current = "Available";
const form = document.getElementById("preferences");
const status = document.getElementById("current");
const confirmation = document.getElementById("confirmation");

form.addEventListener("submit", (event) => {
  event.preventDefault();
  const selected = new FormData(form).get("status");
  current = saveStatus(current, selected);
  status.textContent = "Current status: " + current;
  confirmation.textContent = "Saved.";
});
"""
NODE_TEST = """import test from "node:test";
import assert from "node:assert/strict";
import { saveStatus } from "../state.mjs";

test("saving the selected Focus status must update the visible state", () => {
  assert.equal(saveStatus("Available", "Focus"), "Focus");
});
test("saving an unchanged status preserves it", () => {
  assert.equal(saveStatus("Available", "Available"), "Available");
});
test("reject unsupported status values", () => {
  assert.throws(() => saveStatus("Available", "Unknown"), TypeError);
});
"""
EXPORTER_BODY = """    normalized = status.strip().lower()
    labels = {"available": "Available", "focus": "Focus"}
    if normalized not in labels:
        raise ValueError("Invalid status")
    label = labels[normalized]
    return {"label": label, "available": normalized == "available"}
"""
# Two identical module-level synchronous functions; this ordinary duplicate
# is independent of the UI defect. Correct variant has one shared helper and
# short delegating wrappers. R reintroduces only the UI bug.
EXPORTER_GOOD = (
    '"""Two output channels reuse a single status formatter."""\n\n'
    "def _format(status):\n" + EXPORTER_BODY
    + "\n\ndef summary_for_card(status):\n    return _format(status)\n"
    + "\n\ndef summary_for_log(status):\n    return _format(status)\n"
)
EXPORTER_DUPLICATE = (
    '"""Deliberately duplicated formatter for a static-analysis exercise."""\n\n'
    "def summary_for_card(status):\n" + EXPORTER_BODY
    + "\n\ndef summary_for_log(status):\n" + EXPORTER_BODY
)
PY_TEST = """import unittest
from tooling.status_export import summary_for_card, summary_for_log


class ExportTests(unittest.TestCase):
    def test_channels_share_behavior(self):
        for render in (summary_for_card, summary_for_log):
            self.assertEqual(render(" focus "), {"label": "Focus", "available": False})
            self.assertEqual(render("Available"), {"label": "Available", "available": True})

    def test_reject_invalid(self):
        for render in (summary_for_card, summary_for_log):
            with self.assertRaises(ValueError):
                render("Unknown")
"""
FIXTURE_README = """# Focus Status (disposable Agent HQ fixture)

This is a fictional local web project, not a live product or an agent-generated repair.
The UI and Node test share one status transition. The fixed, reviewed journey is
journey.json. Git revisions B/X/F/R are written by the fixture generator.

B: correct behavior; X: deliberately preserve previous status after Save, with a
separate duplicated Python export helper; F: repair status and consolidate helper;
R: reintroduce only the UI defect. Python exporter tests pass throughout.

No persistence, backend, registration, account or external service. No AI model
or paid call is invoked. Browser and mission evidence belong to separate actual
Agent HQ checks; this repository contains no precomputed passing receipt.
"""


def sha(data):
    return hashlib.sha256(data).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def canonical(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True,
                       separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")


def exclusive(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(data)


def environment(home, tmp):
    return {
        "PATH": os.defpath, "HOME": str(home), "TMPDIR": str(tmp),
        "LANG": "C", "LC_ALL": "C", "TZ": "UTC", "PYTHONDONTWRITEBYTECODE": "1",
        "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull, "GIT_TERMINAL_PROMPT": "0",
        "GIT_NO_REPLACE_OBJECTS": "1", "GIT_NO_LAZY_FETCH": "1",
        "GIT_ALLOW_PROTOCOL": "", "GIT_AUTHOR_DATE": "2020-01-01T00:00:00+00:00",
        "GIT_COMMITTER_DATE": "2020-01-01T00:00:00+00:00",
    }


def trusted_exec(path):
    selected = Path(path).expanduser().resolve(strict=True)
    mode = selected.stat().st_mode
    require(selected.is_absolute() and stat.S_ISREG(mode) and os.access(str(selected), os.X_OK)
            and not mode & 0o022, "Expected one locally installed trusted executable")
    return str(selected)


def git(git_bin, repo, env, *args):
    return subprocess.check_output(
        [git_bin, "-c", "core.hooksPath=" + os.devnull, "-c", "commit.gpgSign=false",
         "-c", "core.autocrlf=false", "-c", "core.filemode=false",
         "-c", "user.name=Agent HQ Fixture", "-c", "user.email=fixture@localhost",
         "-C", str(repo), *args], env=env, stderr=subprocess.PIPE, timeout=30
    )


def text_git(git_bin, repo, env, *args):
    return git(git_bin, repo, env, *args).decode("utf-8", "strict").strip()


def check_source(git_bin, env):
    require(text_git(git_bin, SOURCE_ROOT, env, "rev-parse", "--show-toplevel") == str(SOURCE_ROOT),
            "Fixture generator must be in the trusted Agent HQ checkout")
    revision = text_git(git_bin, SOURCE_ROOT, env, "rev-parse", "HEAD")
    rel = SOURCE.relative_to(SOURCE_ROOT).as_posix()
    tracked = git(git_bin, SOURCE_ROOT, env, "show", revision + ":" + rel)
    require(SOURCE.read_bytes() == tracked, "Commit/review the exact fixture generator before execution")
    return revision, sha(tracked)


def fixture_files():
    return {
        "README.md": FIXTURE_README.encode(),
        "status.html": HTML.encode(),
        "status.mjs": UI.encode(),
        "state.mjs": STATE_GOOD.encode(),
        "app.css": CSS.encode(),
        "tests/status.test.mjs": NODE_TEST.encode(),
        "tooling/status_export.py": EXPORTER_GOOD.encode(),
        "tests/test_status_export.py": PY_TEST.encode(),
        "journey.json": canonical(JOURNEY),
    }


def counts(pattern, output):
    matches = re.findall(pattern, output, re.MULTILINE)
    require(len(matches) == 1, "Local test runner did not report a unique summary")
    return int(matches[0])


def observed(out, label, name, args, repo, env, expected):
    start = time.monotonic()
    run = subprocess.run(args, cwd=str(repo), env=env, stdin=subprocess.DEVNULL,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
    text = run.stdout.decode("utf-8", "replace")
    if name == "node":
        tests = counts(r"^# tests (\d+)$", text)
        passed = counts(r"^# pass (\d+)$", text)
        failed = counts(r"^# fail (\d+)$", text)
        skipped = counts(r"^# skipped (\d+)$", text)
        require(tests == 3 and passed + failed == tests and skipped == 0,
                "Unexpected actual native Node test count")
    else:
        tests = counts(r"^Ran (\d+) tests? in ", text)
        require(tests == 2 and "\nOK\n" in text, "Unexpected actual Python exporter test count")
        passed, failed, skipped = tests, 0, 0
    status = "pass" if run.returncode == 0 and failed == 0 else "fail" if run.returncode == 1 and failed > 0 else "incomplete"
    require(status == expected, "%s native %s outcome differs from the declared fixture" % (label, name))
    if name == "node":
        require(failed == (1 if expected == "fail" else 0), "Expected exactly one functional regression")
    path = Path("native") / ("%s-%s.txt" % (label, name))
    exclusive(out / path, run.stdout)
    return {
        "status": status, "exit_code": run.returncode, "tests": tests,
        "passed": passed, "failed": failed, "skipped": skipped,
        "output_sha256": sha(run.stdout), "output_path": path.as_posix(),
        "duration_ms": round((time.monotonic() - start) * 1000),
    }


def build(out, node=None):
    """Create one new fixture directory and return measured native receipts.

    Output is deliberately never overwritten. Only fixed literal fixture
    sources are executed, using local reviewed Git, Node and Python.
    """
    require(os.name == "posix" and __debug__, "Fixture requires macOS/Linux without -O")
    raw = Path(out).expanduser()
    parent = raw.absolute().parent.resolve(strict=True)
    require(parent.is_dir() and raw.name not in ("", ".", ".."), "New output directory required")
    target = parent / raw.name
    require(not target.exists() and not target.is_symlink(), "Output directory already exists")
    git_bin = trusted_exec(shutil.which("git", path=os.defpath) or "")
    node_bin = trusted_exec(node or shutil.which("node") or "")
    python_bin = trusted_exec(sys.executable)
    target.mkdir(mode=0o700)
    repo = target / "fixture"
    home = target / "home"
    scratch = target / "scratch"
    for folder in (repo, home, scratch):
        folder.mkdir(mode=0o700)
    env = environment(home, scratch)
    source_sha, script_sha = check_source(git_bin, env)
    version = subprocess.check_output([node_bin, "--version"], env=env, cwd=str(home),
                                      stderr=subprocess.PIPE, timeout=10).decode().strip()
    require(bool(re.fullmatch(r"v\d+\.\d+\.\d+", version)), "Expected local Node version")
    git(git_bin, repo, env, "init", "--quiet", "--object-format=sha1")
    git(git_bin, repo, env, "symbolic-ref", "HEAD", "refs/heads/main")
    files = fixture_files()
    for path, data in files.items():
        exclusive(repo / path, data)
    revisions = []
    invariant_paths = ("status.html", "status.mjs", "app.css", "journey.json",
                       "tests/status.test.mjs", "tests/test_status_export.py")
    parent_sha = None
    for label, message, stage_state, stage_exporter, expected in (
        ("B", "B: working status", STATE_GOOD, EXPORTER_GOOD, "pass"),
        ("X", "X: deliberately regress Save and duplicate export helper", STATE_BAD, EXPORTER_DUPLICATE, "fail"),
        ("F", "F: restore selected status and shared exporter", STATE_GOOD, EXPORTER_GOOD, "pass"),
        ("R", "R: deliberately reintroduce Save regression only", STATE_BAD, EXPORTER_GOOD, "fail"),
    ):
        (repo / "state.mjs").write_bytes(stage_state.encode())
        (repo / "tooling/status_export.py").write_bytes(stage_exporter.encode())
        git(git_bin, repo, env, "add", "--", *sorted(files))
        git(git_bin, repo, env, "commit", "--quiet", "-m", message)
        head = text_git(git_bin, repo, env, "rev-parse", "HEAD")
        parents = text_git(git_bin, repo, env, "show", "-s", "--format=%P", head).split()
        require(parents == ([parent_sha] if parent_sha else []), "Fixture commit chain changed")
        require(not text_git(git_bin, repo, env, "status", "--porcelain"), "Fixture worktree not clean before checks")
        for path in invariant_paths:
            require(git(git_bin, repo, env, "show", head + ":" + path) == files[path],
                    "Regression test, journey or rendered UI changed across fixture commits")
        nt = observed(target, label, "node",
                      [node_bin, "--test", "--test-reporter=tap", "tests/status.test.mjs"], repo, env, expected)
        pt = observed(target, label, "python",
                      [python_bin, "-B", "-m", "unittest", "discover", "-s", "tests"], repo, env, "pass")
        require(text_git(git_bin, repo, env, "rev-parse", "HEAD") == head and not text_git(git_bin, repo, env, "status", "--porcelain"),
                "Local fixture checks changed the exact checkout")
        revisions.append({
            "label": label, "sha": head, "parent": parent_sha,
            "status": nt["status"], "expected_native": expected,
            "node_test": nt, "python_test": pt,
            "journey_blob": text_git(git_bin, repo, env, "rev-parse", head + ":journey.json"),
            "node_test_blob": text_git(git_bin, repo, env, "rev-parse", head + ":tests/status.test.mjs"),
            "exporter_blob": text_git(git_bin, repo, env, "rev-parse", head + ":tooling/status_export.py"),
        })
        parent_sha = head
    require(len({x["sha"] for x in revisions}) == 4, "Fixture must have four distinct real Git commits")
    require(len({x["journey_blob"] for x in revisions}) == len({x["node_test_blob"] for x in revisions}) == 1,
            "Fixture scenario and native test must remain invariant")
    result = {
        "schema": SCHEMA, "source_sha": source_sha, "source_script_sha256": script_sha,
        "repo": "fixture", "journey": "fixture/journey.json",
        "journey_sha256": sha(files["journey.json"]), "revisions": revisions,
        "native_plan": ["node", "--test", "tests/status.test.mjs"],
        "exporter_plan": ["python3", "-m", "unittest", "discover", "-s", "tests"],
        "node_version": version, "python_version": ".".join(map(str, sys.version_info[:3])),
        "observed_at_utc": datetime.now(timezone.utc).isoformat(),
        "no_provider_calls": 0, "model_calls": 0, "claims": "No HQ mission/proof or browser evidence generated here",
        "expected_native_matrix_observed": True,
    }
    exclusive(target / "fixture-receipt.json", canonical(result))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, help="new output directory (must not exist)")
    parser.add_argument("--allow-local-fixture", action="store_true", required=True,
                        help="explicitly authorize only these fixed local fixture checks")
    parser.add_argument("--node", help="explicit already installed trusted Node executable")
    args = parser.parse_args()
    require(sys.flags.isolated and sys.flags.dont_write_bytecode, "Run this command with Python -I -B")
    try:
        result = build(args.out, args.node)
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        print(json.dumps({"schema": SCHEMA, "status": "incomplete", "diagnostic": str(error)[:200]}))
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
