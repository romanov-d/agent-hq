#!/usr/bin/env python3
"""Optional real-source reproduction of pallets/jinja#1596.

Prepare from two already-fetched local upstream Git repositories into a NEW
folder outside Agent HQ. Review the pinned source and upstream license files,
then explicitly authorize verification of one fixed, benign HTML-escaping
example. No network, package installation or model is required by this script.
These old versions are for historical reproduction, NOT a production or security
recommendation. The runner is not an OS sandbox; execute historical source only
in an appropriately isolated environment.
"""

import argparse
import json
import os
from pathlib import Path
import platform
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agenthq.crash_lab import run_manifest


# Official upstream tag targets (resolved commit, not annotated tag object).
UPSTREAM = {
    "markupsafe": {
        "url": "https://github.com/pallets/markupsafe.git",
        "variants": {
            "base": ("2.0.1", "7666dffd690186973f03b6feccb4773e5b505c29", "LICENSE.rst"),
            "head": ("2.1.0", "b5a517506d6cb8091e215a4a89e47db5eee6a68f", "LICENSE.rst"),
        },
    },
    "jinja": {
        "url": "https://github.com/pallets/jinja.git",
        "variants": {
            "base": ("2.11.3", "cf215390d4a4d6f0a4de27e2687eed176878f13d", "LICENSE.rst"),
            "head": ("3.1.6", "15206881c006c79667fe5154fe80c01c65410679", "LICENSE.txt"),
        },
    },
}
PROBE = "crash_lab_historical_probe.py"
ISSUE = "https://github.com/pallets/jinja/issues/1596"
CHANGELOG = "https://markupsafe.palletsprojects.com/en/stable/changes/#version-2-1-0"

# Narrow, stable release smoke: escape text using the actual upstream source.
PRODUCER_SMOKE = '''\
from pathlib import Path
import sys

source = Path(__file__).resolve().parent / "src"
sys.path.insert(0, str(source))
sys.dont_write_bytecode = True
import markupsafe
if Path(markupsafe.__file__).resolve() != source / "markupsafe" / "__init__.py":
    raise RuntimeError("Wrong MarkupSafe source")
if str(markupsafe.escape("A&B")) != "A&amp;B":
    raise RuntimeError("HTML escape did not satisfy the fixed contract")
'''

# Catch the precise historical import problem; unrelated execution errors must
# not be mislabeled as proof. Use a constant template with fixed test data only.
CONSUMER_ADAPTER = '''\
from pathlib import Path
import json
import sys

producer_source = Path(sys.argv[1]).resolve() / "src"
consumer_source = Path(__file__).resolve().parent / "src"
sys.path[:0] = [str(producer_source), str(consumer_source)]
sys.dont_write_bytecode = True
payload = json.load(sys.stdin)
if payload != {"name": "A&B"}:
    raise RuntimeError("Only the fixed benign historical example is supported")
import markupsafe
if Path(markupsafe.__file__).resolve() != producer_source / "markupsafe" / "__init__.py":
    raise RuntimeError("Wrong MarkupSafe source")
try:
    import jinja2
except ImportError as exc:
    if exc.name != "markupsafe" or not str(exc).startswith("cannot import name 'soft_unicode'"):
        raise
    actual = {"error": "ImportError", "missing_symbol": "markupsafe.soft_unicode"}
else:
    if Path(jinja2.__file__).resolve() != consumer_source / "jinja2" / "__init__.py":
        raise RuntimeError("Wrong Jinja source")
    actual = {"rendered": jinja2.Environment(autoescape=True).from_string("Invoice for {{ name }}").render(name=payload["name"])}
print(json.dumps(actual, sort_keys=True))
'''


def _git(repo, *args):
    # Ignore caller Git settings, credentials, hooks, signing and repo overrides.
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL="file",
               GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1",
               GIT_AUTHOR_DATE="2024-01-01T00:00:00+00:00",
               GIT_COMMITTER_DATE="2024-01-01T00:00:00+00:00")
    return subprocess.check_output(
        ["git", "-c", "core.hooksPath=" + os.devnull, "-c", "credential.helper=",
         "-c", "core.askPass=", "-c", "commit.gpgSign=false", "-c", "user.name=Crash Lab Probe",
         "-c", "user.email=fixture@localhost", "-C", str(repo), *args],
        env=env, stderr=subprocess.STDOUT, text=True, timeout=90,
    ).strip()


def _write_json(path, value):
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600),
                   "w", encoding="utf-8") as handle:
        json.dump(value, handle, indent=2, allow_nan=False)
        handle.write("\n")


def _prepare(root, name, probe_text, source):
    spec = UPSTREAM[name]
    repo = root / name
    repo.mkdir()
    _git(repo, "init", "--quiet", "--template=", "--initial-branch=main", "--object-format=sha1")
    refspecs = [f"refs/tags/{tag}:refs/tags/{tag}" for tag, _, _ in spec["variants"].values()]
    _git(repo, "fetch", "--depth=1", "--no-tags", "--no-recurse-submodules", str(source), *refspecs)
    variants = {}
    provenance = {}
    for variant, (tag, upstream_sha, license_path) in spec["variants"].items():
        actual_sha = _git(repo, "rev-parse", f"refs/tags/{tag}^{{commit}}")
        if actual_sha != upstream_sha:
            raise ValueError(f"Upstream tag {name}/{tag} changed; refusing to run")
        _git(repo, "checkout", "--quiet", "--detach", upstream_sha)
        if not (repo / license_path).is_file() or (repo / PROBE).exists() or (repo / PROBE).is_symlink():
            raise ValueError(f"Missing license or probe path collision: {name}/{tag}")
        with (repo / PROBE).open("x", encoding="utf-8") as handle:
            handle.write(probe_text)
        _git(repo, "add", "--", PROBE)
        _git(repo, "commit", "--quiet", "-m", "Add standalone Agent HQ historical test probe")
        probe_sha = _git(repo, "rev-parse", "HEAD")
        if (_git(repo, "rev-parse", "HEAD^") != upstream_sha or
                _git(repo, "diff-tree", "--no-commit-id", "--name-status", "-r", probe_sha) != "A\t" + PROBE or
                _git(repo, "status", "--porcelain")):
            raise ValueError("Added test probe is not the only change to pinned upstream")
        # Preserve these temporary branches so adapters can be replayed offline.
        _git(repo, "branch", "crash-lab-" + variant, probe_sha)
        variants[variant] = probe_sha
        provenance[variant] = {"url": spec["url"], "tag": tag, "upstream_sha": upstream_sha,
                               "added_probe": PROBE, "probe_commit_sha": probe_sha,
                               "license": license_path}
    return variants, provenance


def _manifest(producer, consumer):
    return {
        "schema": 1,
        "source": "local",
        "title": "Historical import regression: MarkupSafe 2.1.0 and Jinja 2.11.3 (Pallets issue #1596)",
        "producer": {"repo": "markupsafe", "variants": producer, "smoke": PROBE},
        "consumers": [{"name": "jinja", "repo": "jinja", "variants": consumer, "adapter": PROBE,
                       "cases": [{"id": "escape-ampersand", "input": {"name": "A&B"},
                                  "expected": {"rendered": "Invoice for A&amp;B"}}]}],
    }


def prepare(root, markupsafe_source, jinja_source):
    producer, producer_provenance = _prepare(root, "markupsafe", PRODUCER_SMOKE, markupsafe_source)
    consumer, consumer_provenance = _prepare(root, "jinja", CONSUMER_ADAPTER, jinja_source)
    _write_json(root / "manifest.json", _manifest(producer, consumer))
    _write_json(root / "provenance.json", {
        "source": "Historical upstream source, with one additive local test probe per commit; no code modifications",
        "reported_issue": ISSUE, "upstream_changelog": CHANGELOG,
        "prepared_with_python": platform.python_version(),
        "scope": "Pure-Python source imports and one fixed HTML escape example; not wheel builds, full suites or security audit",
        "producer": producer_provenance, "consumer": consumer_provenance,
    })
    print(f"Prepared local snapshots and provenance in {root}. No probes executed. Review source, then verify.")


def _checked_variants(root, name, probe_text):
    # Verify the local probe commits before agreeing to execute them. The original
    # upstream Git object IDs are fixed, and the sole addition is our probe text.
    repo = root / name
    variants = {}
    for variant, (_, upstream_sha, license_path) in UPSTREAM[name]["variants"].items():
        sha = _git(repo, "rev-parse", "refs/heads/crash-lab-" + variant + "^{commit}")
        if (_git(repo, "rev-parse", sha + "^") != upstream_sha or
                _git(repo, "diff-tree", "--no-commit-id", "--name-status", "-r", sha) != "A\t" + PROBE or
                _git(repo, "show", f"{sha}:{PROBE}") != probe_text.strip() or
                not _git(repo, "show", f"{upstream_sha}:{license_path}")):
            raise ValueError(f"Pinned upstream or additive probe mismatch: {name}/{variant}")
        variants[variant] = sha
    return variants


def verify(root):
    producer = _checked_variants(root, "markupsafe", PRODUCER_SMOKE)
    consumer = _checked_variants(root, "jinja", CONSUMER_ADAPTER)
    manifest_path = root / "manifest.json"
    if json.loads(manifest_path.read_text(encoding="utf-8")) != _manifest(producer, consumer):
        raise ValueError("Manifest does not match the fixed historical example")
    if any((root / name).exists() or (root / name).is_symlink() for name in ("report.json", "execution.json")):
        raise FileExistsError("Output reports already exist; do not overwrite")
    report = run_manifest(manifest_path, allow_execute=True)
    _write_json(root / "report.json", report)
    _write_json(root / "execution.json", {"python_version": platform.python_version(),
                                         "platform": platform.platform(),
                                         "manifest_sha256": report["manifest_sha256"]})
    print(json.dumps(report, indent=2, allow_nan=False))
    checks = report["producer_checks"]
    if len(checks) != 2 or any(c["status"] != "pass" or c["sha"] != producer[c["variant"]] for c in checks):
        raise RuntimeError("Producer smoke checks did not confirm the narrow historical contract")
    expected_rows = {("base", "base"), ("base", "head"), ("head", "base"), ("head", "head")}
    seen = set()
    for row in report["rows"]:
        key = (row["producer_variant"], row["consumer_variant"])
        if key in seen or key not in expected_rows or row["producer_sha"] != producer[key[0]] or row["consumer_sha"] != consumer[key[1]]:
            raise RuntimeError("Unexpected or duplicate historical matrix row")
        seen.add(key)
        broken = key == ("head", "base")
        actual = {"error": "ImportError", "missing_symbol": "markupsafe.soft_unicode"} if broken else {"rendered": "Invoice for A&amp;B"}
        verdict = "mismatch" if broken else "pass"
        if (row["status"] != verdict or len(row["cases"]) != 1 or
                row["cases"][0]["actual"] != actual or row["cases"][0]["status"] != verdict):
            raise RuntimeError("Historical runtime did not reproduce the expected outcome")
    if seen != expected_rows:
        raise RuntimeError("Historical matrix incomplete")
    print("Historical observation verified: one import failure; upgrading Jinja restores the fixed render.", file=sys.stderr)
    print(f"Manifest, report, upstream refs and probe commits preserved at {root}", file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    preparation = commands.add_parser("prepare", help="Copy already-fetched pinned local tags; never run code")
    preparation.add_argument("--markupsafe-repo", type=Path, required=True)
    preparation.add_argument("--jinja-repo", type=Path, required=True)
    preparation.add_argument("--output", type=Path, required=True, metavar="NEW_DIRECTORY")
    verification = commands.add_parser("verify", help="Run the reviewed historical snapshots locally")
    verification.add_argument("directory", type=Path)
    verification.add_argument("--allow-execute", action="store_true", required=True,
                              help="Execute the fixed probe and trusted historical source after review")
    args = parser.parse_args()
    checkout = Path(__file__).resolve().parents[1]
    try:
        if args.command == "prepare":
            sources = [args.markupsafe_repo.expanduser().resolve(strict=True),
                       args.jinja_repo.expanduser().resolve(strict=True)]
            requested = args.output.expanduser()
            root = requested.resolve()
            if (requested.is_symlink() or root.exists() or
                    any(root == parent or parent in root.parents for parent in [checkout, *sources])):
                parser.error("provide a new directory outside Agent HQ and both input repositories")
            root.mkdir(mode=0o700)
            prepare(root, *sources)
        else:
            root = args.directory.expanduser().resolve(strict=True)
            verify(root)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print(f"Historical reproduction could not be verified: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
