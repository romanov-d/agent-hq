"""Opt-in local security observations of one exact, small, trusted Git tree.

Runs only installed scanner executables with fixed local scanner configurations.
No repository code, remote rules, online advisory lookups, installs or checkout
hooks are executed. This is NOT a system sandbox or a complete security audit.
The operator must trust the local tools, source repository and optional offline
public advisory data. No raw scanner findings or logs leave the runner.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import time

from . import crash_lab, proof


class SecurityGateError(ValueError):
    """Invalid source, execution not authorized or interrupted preflight."""


_NAMES = ("gitleaks", "semgrep", "osv-scanner")
_OUTPUT_LIMIT = 2 * 1024 * 1024
_SCAN_TIMEOUT = 35
_TOTAL_TIMEOUT = 180
_MAX_EXECUTABLE = 512 * 1024 * 1024
_MAX_CACHE = 512 * 1024 * 1024
_LOCKFILES = {"package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml",
              "yarn.lock", "Cargo.lock", "go.sum", "poetry.lock", "uv.lock",
              "Pipfile.lock", "Gemfile.lock", "composer.lock", "packages.lock.json",
              "pubspec.lock", "Package.resolved", "requirements.txt"}

# Extend the scanner's own built-in rules. The clearly fictional sentinel
# verifies the pipeline without using a credential that could be live.
_GITLEAKS_RULES = """
title = "Agent HQ local directory scan"
[extend]
useDefault = true
[[rules]]
id = "agenthq-demonstration-sentinel"
description = "Synthetic evidence pipeline sentinel (never a live credential)"
regex = '''AGENTHQ_DEMO_[A-Z0-9]{20,}'''
"""
# Small reviewed starter rules, not a language-wide SAST rule pack.
_SEMGREP_RULES = {"rules": [
    {"id": "agenthq-python-eval", "languages": ["python"],
     "message": "Review use of eval", "severity": "WARNING", "pattern": "eval(...)"},
    {"id": "agenthq-python-exec", "languages": ["python"],
     "message": "Review use of exec", "severity": "WARNING", "pattern": "exec(...)"},
    {"id": "agenthq-python-os-system", "languages": ["python"],
     "message": "Review direct shell invocation", "severity": "WARNING",
     "pattern": "os.system(...)"},
]}


def _hash_file(path, maximum, output=None):
    """Streaming bounded digest; optionally copy an explicit public cache file."""
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        while True:
            block = stream.read(1024 * 1024)
            if not block:
                break
            size += len(block)
            if size > maximum:
                raise SecurityGateError("local input exceeds size limit")
            digest.update(block)
            if output is not None:
                output.write(block)
    return digest.hexdigest(), size


def _executable(name, repo):
    """Use only the operator's absolute PATH directories outside source tree."""
    for entry in os.environ.get("PATH", os.defpath).split(os.pathsep):
        directory = Path(entry)
        if not directory.is_absolute():
            continue
        path = directory / name
        try:
            if not path.is_file() or not os.access(path, os.X_OK):
                continue
            parent = directory.resolve(strict=True)
            actual = path.resolve(strict=True)
            if any(repo == place or repo in place.parents for place in (parent, actual)):
                raise SecurityGateError("scanner executable inside source repository is not trusted")
            if not stat.S_ISREG(actual.stat().st_mode):
                raise SecurityGateError("scanner executable is not a regular file")
            return actual
        except (OSError, RuntimeError):
            return None
    return None


def _scanner_env(home, executable):
    env = crash_lab._env(home)
    env.update({
        "PATH": str(executable.parent) + os.pathsep + os.defpath,
        "XDG_CACHE_HOME": str(home / "cache"),
        "XDG_CONFIG_HOME": str(home / "config"),
        "SEMGREP_SEND_METRICS": "off",
        "SEMGREP_ENABLE_VERSION_CHECK": "false",
        "SEMGREP_SETTINGS_FILE": str(home / "semgrep-settings.yml"),
        "NO_COLOR": "1",
    })
    # The local macOS Semgrep package needs public trust anchors at startup.
    # This never enables registry, API or version requests; those are disabled.
    if Path("/etc/ssl/cert.pem").is_file():
        env["SSL_CERT_FILE"] = "/etc/ssl/cert.pem"
    return env


def _safe_evidence(evidence):
    # Even hashes of raw console contents are intentionally not exported.
    return {key: evidence[key] for key in ("exit_code", "timed_out",
        "output_truncated", "duration_ms", "stdout_bytes", "stderr_bytes")}


def _invoke(executable, args, home, budget, *, extra_env=None, timeout=_SCAN_TIMEOUT):
    env = _scanner_env(home, executable)
    if extra_env:
        env.update(extra_env)
    out, evidence, reason = crash_lab._run(
        [str(executable), *args], home, env, b"", budget,
        timeout=timeout, limit=_OUTPUT_LIMIT)
    return out, _safe_evidence(evidence), reason


def _version(name, executable, home, budget):
    args = (["version"] if name == "gitleaks" else
            ["scan", "--metrics=off", "--disable-version-check", "--version"]
            if name == "semgrep" else ["--version"])
    out, evidence, reason = _invoke(executable, args, home, budget, timeout=8)
    if reason:
        return None
    try:
        # Restrict output to the actual numeric version, not package paths or
        # arbitrary launcher diagnostics.
        first = out.decode("utf-8").splitlines()[0].strip()
    except (UnicodeError, IndexError):
        return None
    match = re.fullmatch(r"(?:osv-scanner version: |gitleaks version )?v?([0-9]+\.[0-9]+\.[0-9]+(?:[-+][A-Za-z0-9.-]+)?)", first)
    return match.group(1) if match else None


def _parse(raw):
    try:
        return crash_lab._parse(raw)
    except (UnicodeError, ValueError, RecursionError):
        return None


def _base(name):
    return {"name": name, "version": None, "executable_sha256": None,
            "status": "not_verified", "findings": None}


def _failure(result, reason, *, evidence=None):
    result.update(status="not_verified", reason=reason)
    # Zero in incomplete output is not evidence that no findings exist.
    if result.get("findings") == 0:
        result["findings"] = None
    if evidence is not None:
        result["evidence"] = evidence
    return result


def _output_ok(evidence, accepted):
    return (not evidence["timed_out"] and not evidence["output_truncated"]
            and evidence["exit_code"] in accepted)


def _finish(result, count, evidence, accepted, error_count=0):
    result["findings"] = count
    result["evidence"] = evidence
    if not _output_ok(evidence, accepted) or error_count:
        return _failure(result, "scanner failed or returned incomplete results")
    if type(count) is not int:
        return _failure(result, "scanner did not produce a valid structured result")
    result["status"] = "findings" if count else "pass"
    return result


def _gitleaks(executable, result, tree, home, budget):
    config = home / "gitleaks.toml"
    config.write_text(_GITLEAKS_RULES, encoding="utf-8")
    ignore = home / "empty.ignore"
    ignore.write_text("", encoding="utf-8")
    args = ["dir", "--config", str(config), "--gitleaks-ignore-path", str(ignore),
            "--ignore-gitleaks-allow", "--no-banner", "--no-color", "--redact=100",
            "--log-level", "error", "--exit-code", "23", "--report-format", "json",
            "--report-path=-", "--max-target-megabytes", "3", "--timeout", "30",
            str(tree)]
    raw, evidence, _ = _invoke(executable, args, home, budget)
    data = _parse(raw)
    count = len(data) if isinstance(data, list) and all(isinstance(item, dict) for item in data) else None
    result["rules_sha256"] = hashlib.sha256(config.read_bytes()).hexdigest()
    result["scope"] = "pinned directory; built-in secret rules plus synthetic sentinel"
    # Finding exit and JSON count must agree; stderr at error log level is
    # never silently accepted. A scanner reporting zero without JSON is not green.
    mismatch = (count is not None and (evidence["exit_code"] == 23) != (count > 0))
    return _finish(result, count, evidence, (0, 23),
                   error_count=int(mismatch or evidence["stderr_bytes"] > 0))


def _projection(tree, destination, selected):
    destination.mkdir()
    for path in selected:
        target = destination / path.relative_to(tree)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
    return destination


def _semgrep(executable, result, tree, home, budget):
    files = sorted(path for path in tree.rglob("*") if path.is_file() and path.suffix == ".py")
    result.update(scope="minimal Python rule pack, not a complete SAST audit",
                  candidate_files=len(files))
    if not files:
        return _failure(result, "no Python files in the selected commit")
    # Only Python files are copied verbatim; source-provided ignore files,
    # registry config and other instructions are never interpreted.
    directory = _projection(tree, home / "python", files)
    (directory / ".semgrepignore").write_text("", encoding="utf-8")
    config = home / "rules.yml"
    config.write_text(json.dumps(_SEMGREP_RULES, sort_keys=True), encoding="utf-8")
    args = ["scan", "--config", str(config), "--metrics=off", "--disable-version-check",
            "--disable-nosem", "--no-git-ignore", "--no-exclude-binary-files", "--strict", "--error", "--json",
            "--jobs", "1", "--max-target-bytes", "2097152", str(directory)]
    raw, evidence, _ = _invoke(executable, args, home, budget)
    data = _parse(raw)
    findings = data.get("results") if isinstance(data, dict) else None
    errors = data.get("errors") if isinstance(data, dict) else None
    paths = data.get("paths") if isinstance(data, dict) else None
    scanned = paths.get("scanned") if isinstance(paths, dict) else None
    count = len(findings) if isinstance(findings, list) and all(isinstance(f, dict) for f in findings) else None
    err = len(errors) if isinstance(errors, list) else 1
    expected = {str(directory / p.relative_to(tree)) for p in files}
    try:
        observed = {str((home / path).resolve()) for path in scanned} if isinstance(scanned, list) and all(isinstance(p, str) for p in scanned) else set()
    except (OSError, RuntimeError, ValueError):
        observed = set()
    result["scanned_files"] = len(observed)
    result["rules_sha256"] = hashlib.sha256(config.read_bytes()).hexdigest()
    # Fail closed on skipped or missing target coverage, partial errors or
    # inconsistent exit status. Only accept the exact declared Python files.
    mismatch = (count is not None and (evidence["exit_code"] == 1) != (count > 0))
    return _finish(result, count, evidence, (0, 1),
                   error_count=err + int(observed != expected or mismatch))


def _copy_public_cache(source, target, budget):
    """Copy only explicitly provided public OSV all.zip files to temp storage."""
    target.mkdir()
    if source is None:
        return []
    try:
        root = Path(source).resolve(strict=True) / "osv-scalibr"
        if not root.is_dir() or root.resolve(strict=True) != root:
            raise OSError()
        records, used = [], 0
        for ecosystem in sorted(root.iterdir()):
            budget.check()
            if len(records) >= 64:
                raise SecurityGateError("offline cache exceeds ecosystem limit")
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.+-]{0,47}", ecosystem.name):
                continue
            path = ecosystem / "all.zip"
            if not path.is_file():
                continue
            if path.resolve(strict=True) != path:
                raise SecurityGateError("offline advisory data must be regular local files")
            out = target / "osv-scalibr" / ecosystem.name / "all.zip"
            out.parent.mkdir(parents=True)
            with out.open("xb") as stream:
                digest, size = _hash_file(path, _MAX_CACHE - used, stream)
            used += size
            records.append({"ecosystem": ecosystem.name, "sha256": digest, "bytes": size})
        return records
    except (OSError, RuntimeError, ValueError, TypeError):
        raise SecurityGateError("could not read explicitly supplied offline advisory data") from None


def _osv(executable, result, tree, home, budget, osv_db):
    files = sorted(path for path in tree.rglob("*")
                   if path.is_file() and path.name in _LOCKFILES)
    result.update(scope="supported dependency lockfiles; local advisory data only",
                  lockfile_count=len(files))
    if not files or len(files) > 24:
        return _failure(result, "no supported lockfiles or lockfile limit exceeded")
    # requirements files can instruct readers to include other paths or fetch
    # packages. Accept only simple already-pinned names/versions in this runner;
    # reject unsupported directives rather than interpreting them.
    for file in files:
        if file.name == "requirements.txt":
            try:
                lines = file.read_text(encoding="utf-8").splitlines()
            except (OSError, UnicodeError):
                return _failure(result, "unsupported requirements export")
            for line in lines:
                line = line.strip()
                if line and not line.startswith("#") and not re.fullmatch(
                        r"[A-Za-z0-9][A-Za-z0-9_.-]*==[A-Za-z0-9][A-Za-z0-9_.+!-]*", line):
                    return _failure(result, "requirements export must contain simple pinned package versions only")
    directory = _projection(tree, home / "lockfiles", files)
    cache = home / "advisory-cache"
    try:
        dbs = _copy_public_cache(osv_db, cache, budget)
    except SecurityGateError:
        return _failure(result, "offline advisory cache not usable")
    result["offline_databases"] = dbs
    result["database_freshness"] = "unverified"
    config = home / "osv.toml"
    config.write_text("", encoding="utf-8")
    args = ["scan", "source", "--offline", "--no-resolve", "--all-packages",
            "--format", "json", "--verbosity", "error", "--config", str(config)]
    for file in files:
        args += ["--lockfile", str(directory / file.relative_to(tree))]
    raw, evidence, _ = _invoke(executable, args, home, budget,
                               extra_env={"OSV_SCANNER_LOCAL_DB_CACHE_DIRECTORY": str(cache)})
    data = _parse(raw)
    rows = data.get("results") if isinstance(data, dict) else None
    packages, ecosystems, count, valid = 0, set(), 0, isinstance(rows, list) and bool(rows)
    expected_sources = {str(directory / f.relative_to(tree)) for f in files}
    observed_sources = set()
    for row in rows if isinstance(rows, list) else []:
        items = row.get("packages") if isinstance(row, dict) else None
        source = row.get("source") if isinstance(row, dict) else None
        if not isinstance(source, dict) or source.get("type") != "lockfile" or not isinstance(source.get("path"), str):
            valid = False
        else:
            try:
                observed = str((home / source["path"]).resolve())
                if observed in observed_sources:
                    valid = False
                observed_sources.add(observed)
            except (OSError, RuntimeError, ValueError):
                valid = False
        if not isinstance(items, list) or not items:
            valid = False
            continue
        for item in items:
            package = item.get("package") if isinstance(item, dict) else None
            vulnerabilities = item.get("vulnerabilities", []) if isinstance(item, dict) else None
            if (not isinstance(package, dict) or not isinstance(package.get("ecosystem"), str)
                    or not isinstance(vulnerabilities, list)
                    or not all(isinstance(v, dict) for v in vulnerabilities)):
                valid = False
                continue
            ecosystems.add(package["ecosystem"])
            packages += 1
            count += len(vulnerabilities)
    result["package_count"] = packages
    result["scanned_lockfiles"] = len(observed_sources)
    valid = valid and observed_sources == expected_sources
    result["findings"] = count if count or (valid and packages) else None
    result["evidence"] = evidence
    if not dbs:
        return _failure(result, "no explicit local advisory database; offline scan not verified")
    if not valid or not packages or not ecosystems <= {db["ecosystem"] for db in dbs}:
        return _failure(result, "offline result did not establish package/database coverage")
    mismatch = (evidence["exit_code"] == 1) != (count > 0)
    return _finish(result, count, evidence, (0, 1),
                   error_count=int(mismatch or evidence["stderr_bytes"] > 0))


def _one(name, repo, tree, workspace, budget, osv_db):
    result = _base(name)
    try:
        executable = _executable(name, repo)
        if executable is None:
            return _failure(result, "scanner executable not installed on trusted absolute PATH")
        digest, _ = _hash_file(executable, _MAX_EXECUTABLE)
        result["executable_sha256"] = digest
        with tempfile.TemporaryDirectory(prefix="scanner-", dir=workspace) as temp:
            home = Path(temp).resolve()
            result["version"] = _version(name, executable, home, budget)
            if not result["version"]:
                return _failure(result, "could not establish scanner version")
            # A scanner's local scratch effects must not alter another
            # scanner's evidence. Each sees a fresh copy of the pinned tree.
            snapshot = shutil.copytree(tree, home / "snapshot")
            if name == "gitleaks":
                outcome = _gitleaks(executable, result, snapshot, home, budget)
            elif name == "semgrep":
                outcome = _semgrep(executable, result, snapshot, home, budget)
            else:
                outcome = _osv(executable, result, snapshot, home, budget, osv_db)
            if _hash_file(executable, _MAX_EXECUTABLE)[0] != digest:
                return _failure(outcome, "scanner executable changed during observation")
            return outcome
    except (proof.ProofError, crash_lab.CrashLabError):
        raise
    except (OSError, SecurityGateError, ValueError):
        return _failure(result, "local scanner or input could not be prepared")


def run_security_gate(repo, ref, *, allow_execute=False, osv_db=None):
    """Observe trusted local files at one pinned commit using fixed scanner commands.

    Missing, failed or incomplete checks are NOT verified even if another tool
    found nothing. Findings are never silently discarded on aggregate failure.
    """
    if allow_execute is not True:
        raise SecurityGateError("explicit permission to execute trusted local scanners is required")
    if os.name != "posix":
        raise SecurityGateError("Security Gate requires macOS or Linux")
    if not isinstance(ref, str) or not crash_lab._REF.fullmatch(ref) or ".." in ref or "//" in ref:
        raise SecurityGateError("use a simple local Git ref or full commit SHA")
    try:
        repo = Path(repo).resolve(strict=True)
        if not repo.is_dir():
            raise OSError()
    except (TypeError, OSError, RuntimeError, ValueError):
        raise SecurityGateError("repository must be a local Git directory") from None
    budget = proof._Budget(deadline=time.monotonic() + _TOTAL_TIMEOUT)
    try:
        with proof._manual_signals(budget), tempfile.TemporaryDirectory(prefix="agent-hq-security-") as temp:
            workspace = Path(temp).resolve()
            env = crash_lab._env(workspace)
            sha = crash_lab._pin(repo, ref, env, budget)
            tree = workspace / "source"
            crash_lab._extract(repo, sha, tree, env, budget)
            snapshot_count = sum(path.is_file() for path in tree.rglob("*"))
            scanners = [_one(name, repo, tree, workspace, budget, osv_db) for name in _NAMES]
            budget.check()
    except (proof.ProofError, crash_lab.CrashLabError) as exc:
        raise SecurityGateError(str(exc)) from None
    status = ("not_verified" if any(r["status"] == "not_verified" for r in scanners)
              else "findings" if any(r["status"] == "findings" for r in scanners) else "pass")
    return {"schema": 1, "source_sha": sha, "snapshot_files": snapshot_count,
            "status": status, "known_findings": sum(r["findings"] or 0 for r in scanners),
            "scanners": scanners}
