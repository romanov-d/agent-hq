"""Rehearse declared cross-repository interfaces against pinned local commits.

This is an opt-in runner of TRUSTED repository code, not an OS sandbox.
It does not fetch, install, push, or invoke a shell. The small child environment
does not prevent a Python script from accessing the host filesystem or network.
Never use a manifest, repositories, probes or inputs containing secrets or
supplied by an untrusted party.
"""
import hashlib
import json
import os
import re
import selectors
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unicodedata
from pathlib import Path

from . import bundled_git, proof, owned_lifecycle


class CrashLabError(ValueError):
    """Invalid specification, local Git preflight failure or cancelled run."""


_GIT = shutil.which("git", path=os.defpath)
_SHA = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})\Z")
_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9_./-]{0,255}\Z")
_SCRIPT_PATH = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*(?:/[A-Za-z0-9_][A-Za-z0-9_.-]*)*\.py\Z")
_MANIFEST_LIMIT = 256 * 1024
_OUTPUT_LIMIT = 128 * 1024
_GIT_LIMIT = 2 * 1024 * 1024
_BLOB_LIMIT = 2 * 1024 * 1024
_TREE_LIMIT = 16 * 1024 * 1024
_MAX_FILES = 512
_MAX_CONSUMERS = 4
_MAX_CASES = 12
_MAX_PROBES = 96
_PROCESS_TIMEOUT = 5
_GIT_TIMEOUT = 10
_TOTAL_TIMEOUT = 180

# Isolated Python startup, then explicit paths for first-party repo imports.
_DRIVER = """
import os, runpy, sys
script = os.path.abspath(sys.argv[1])
sys.argv = sys.argv[1:]
sys.path.insert(0, os.path.dirname(script))
sys.path.insert(1, os.getcwd())
runpy.run_path(script, run_name='__main__')
"""


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _runtime():
    try:return bundled_git.resolve()
    except bundled_git.BundleError as exc:raise CrashLabError(str(exc)) from None


def _env(home):
    base={
        "PATH": os.defpath, "HOME": str(home), "TMPDIR": str(home),
        "LC_ALL": "C", "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull, "GIT_NO_REPLACE_OBJECTS": "1",
        "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0",
        "GIT_ALLOW_PROTOCOL": "", "GIT_NO_LAZY_FETCH": "1",
    }
    return bundled_git.environment(base,_runtime())


def _pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("duplicate JSON property")
        result[key] = value
    return result


def _constant(_):
    raise ValueError("nonfinite JSON number")


def _parse(data):
    result = json.loads(data.decode("utf-8"), object_pairs_hook=_pairs,
                        parse_constant=_constant)
    # Large finite decimal literals can parse as infinity as well.
    json.dumps(result, allow_nan=False, ensure_ascii=False).encode("utf-8")
    # Keep both the recursive comparator and indented reports well bounded.
    stack = [(result, 0)]
    while stack:
        value, depth = stack.pop()
        if depth > 64:
            raise ValueError("JSON nesting exceeds 64 levels")
        if isinstance(value, dict):
            stack.extend((v, depth + 1) for v in value.values())
        elif isinstance(value, list):
            stack.extend((v, depth + 1) for v in value)
    return result


def _canonical(value):
    return json.dumps(value, ensure_ascii=True, allow_nan=False, sort_keys=True,
                      separators=(",", ":")).encode("ascii")


def _same(left, right):
    # Canonical parsed JSON preserves JSON type distinctions even where
    # Python equality does not, and ignores object-member order.
    return _canonical(left) == _canonical(right)


def _text(value, label, maximum=256):
    if (not isinstance(value, str) or not value.strip() or len(value) > maximum
            or any(ord(c) < 32 or ord(c) == 127 for c in value)):
        raise CrashLabError("invalid " + label)
    return value


def _shape(value, keys, label):
    if not isinstance(value, dict) or set(value) != set(keys):
        raise CrashLabError("invalid " + label + " fields")


def _repo_path(value, parent):
    try:
        path = (parent / _text(value, "repository path", 4096)).resolve(strict=True)
        if not path.is_dir():
            raise ValueError()
    except (OSError, RuntimeError, UnicodeError, ValueError):
        raise CrashLabError("repository must be a local directory") from None
    return path


def _variants(value, required, optional=()):
    if not isinstance(value, dict) or not set(required) <= set(value) <= set(required + optional):
        raise CrashLabError("invalid variants fields")
    result = {}
    for name in required + optional:
        if name not in value:
            continue
        ref = _text(value[name], "Git ref")
        if not _REF.fullmatch(ref) or ".." in ref or "//" in ref:
            raise CrashLabError("only simple local Git refs or commit SHAs are permitted")
        result[name] = ref
    return result


def _script(value):
    path = _text(value, "probe path", 512)
    if not _SCRIPT_PATH.fullmatch(path):
        raise CrashLabError("probe path must be a relative .py file")
    return path


def _load(manifest_path):
    try:
        path = Path(manifest_path).resolve(strict=True)
        if not path.is_file():
            raise ValueError()
        with path.open("rb") as stream:
            raw = stream.read(_MANIFEST_LIMIT + 1)
        if len(raw) > _MANIFEST_LIMIT:
            raise CrashLabError("manifest is too large")
        manifest = _parse(raw)
    except CrashLabError:
        raise
    except (OSError, UnicodeError, RuntimeError, TypeError, ValueError):
        raise CrashLabError("manifest must be a readable, valid UTF-8 JSON file") from None
    if not isinstance(manifest, dict):
        raise CrashLabError("invalid manifest fields")
    _shape(manifest, ("schema", "title", "producer", "consumers") +
           (("source",) if "source" in manifest else ()), "manifest")
    source = manifest.get("source", "local")
    if source not in ("local", "synthetic"):
        raise CrashLabError("source must be local or synthetic")
    if type(manifest["schema"]) is not int or manifest["schema"] != 1:
        raise CrashLabError("unsupported manifest schema")
    title = _text(manifest["title"], "title", 512)
    producer = manifest["producer"]
    _shape(producer, ("repo", "variants", "smoke"), "producer")
    producer = {
        "repo": _repo_path(producer["repo"], path.parent),
        "variants": _variants(producer["variants"], ("base", "head"), ("compatible",)),
        "script": _script(producer["smoke"]),
    }
    consumers = manifest["consumers"]
    if not isinstance(consumers, list) or not 1 <= len(consumers) <= _MAX_CONSUMERS:
        raise CrashLabError("declare between one and four consumers")
    result, names = [], set()
    for consumer in consumers:
        _shape(consumer, ("name", "repo", "variants", "adapter", "cases"), "consumer")
        name = _text(consumer["name"], "consumer name")
        if name in names:
            raise CrashLabError("duplicate consumer name")
        names.add(name)
        cases = consumer["cases"]
        if not isinstance(cases, list) or not 1 <= len(cases) <= _MAX_CASES:
            raise CrashLabError("declare between one and twelve cases per consumer")
        ids = set()
        for case in cases:
            _shape(case, ("id", "input", "expected"), "case")
            case_id = _text(case["id"], "case id")
            if case_id in ids:
                raise CrashLabError("duplicate case id")
            ids.add(case_id)
            if any(len(_canonical(case[key])) > _OUTPUT_LIMIT // 2
                   for key in ("input", "expected")):
                raise CrashLabError("case data exceeds size limit")
        result.append({
            "name": name,
            "repo": _repo_path(consumer["repo"], path.parent),
            "variants": _variants(consumer["variants"], ("base",), ("head",)),
            "script": _script(consumer["adapter"]),
            "cases": cases,
        })
    if len(producer["variants"]) * sum(len(c["variants"]) * len(c["cases"])
                                       for c in result) > _MAX_PROBES:
        raise CrashLabError("matrix exceeds the 96 adapter probe limit")
    return title, source, producer, result, _digest(raw)


def _run(argv, cwd, env, input_data, budget, *, timeout, limit):
    """Bound both stdout and stderr together; never return raw stderr."""
    budget.check()
    started = time.monotonic()
    out, err = bytearray(), bytearray()
    timed_out = truncated = False
    cleanup_uncertain = False
    drained = 0
    with tempfile.TemporaryFile(dir=env["TMPDIR"]) as channel:
        channel.write(input_data)
        channel.seek(0)
        try:owned_lifecycle.child_preflight()
        except owned_lifecycle.LifecycleError as exc:raise CrashLabError(str(exc)) from None
        try:
            proc = subprocess.Popen(
                argv, cwd=str(cwd), env=env, stdin=channel,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                close_fds=True, start_new_session=True,
            )
        except (OSError, ValueError):
            return b"", {
                "exit_code": None, "timed_out": False, "output_truncated": False,
                "stdout_bytes": 0, "stderr_bytes": 0, "stdout_sha256": _digest(b""),
                "stderr_sha256": _digest(b""), "duration_ms": 0,
            }, "could not start process"
        exit_code=None;exit_scope=None;exit_observed=False
        pipes=(proc.stdout,proc.stderr)
        def close_pipes():
            failure=False
            for pipe in pipes:
                if not pipe.closed:
                    try:pipe.close()
                    except OSError:failure=True
            if failure:raise CrashLabError("probe output channel cleanup unconfirmed")
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(proc.stdout,selectors.EVENT_READ,out)
                selector.register(proc.stderr,selectors.EVENT_READ,err)
                while selector.get_map():
                    budget.check()
                    left=started+timeout-time.monotonic()
                    if left<=0:timed_out=True;break
                    for event,_ in selector.select(budget.interval(left)):
                        budget.check()
                        if started+timeout-time.monotonic()<=0:timed_out=True;break
                        remaining=limit-len(out)-len(err)
                        chunk=os.read(event.fd,min(65536,remaining+1))
                        if not chunk:
                            selector.unregister(event.fileobj);continue
                        event.data.extend(chunk)
                        if len(out)+len(err)>limit:
                            truncated=True;break
                    if timed_out or truncated:break
                drained=not selector.get_map()
            if drained and not (timed_out or truncated):
                while True:
                    budget.check()
                    left=started+timeout-time.monotonic()
                    if left<=0:timed_out=True;break
                    observed=owned_lifecycle.peek_exit(proc)
                    if observed is not None:
                        exit_observed=True
                        exit_code=owned_lifecycle.reap_exit(proc,observed,max(0,left))
                        exit_scope="finite_direct_eof" if budget.finite else "direct_child_eof"
                        break
                    time.sleep(min(.05,budget.interval(left)))
        finally:
            prior=sys.exc_info()[1]
            try:
                if exit_code is None:
                    if exit_observed or isinstance(prior,owned_lifecycle.LifecycleError):
                        raise CrashLabError("direct probe identity or reap unconfirmed") from prior
                    if budget.finite:
                        try:close_pipes()
                        finally:
                            try:
                                code=owned_lifecycle.wait_exit(proc,2)
                                owned_lifecycle.reap_exit(proc,code,2)
                            except (OSError,ValueError,subprocess.SubprocessError):pass
                        raise CrashLabError("finite synthetic probe cleanup incomplete")
                    try:
                        exit_code=owned_lifecycle.stop_group(proc)
                        exit_scope="owned_group_signal"
                    except (ValueError,OSError,subprocess.SubprocessError) as exc:
                        raise CrashLabError("owned probe process-group cleanup unconfirmed") from exc
            finally:close_pipes()
    budget.check()
    evidence = {
        "exit_code": exit_code, "timed_out": timed_out,
        "output_truncated": truncated,
        "stdout_bytes": len(out), "stderr_bytes": len(err),
        "stdout_sha256": _digest(out), "stderr_sha256": _digest(err),
        "duration_ms": int((time.monotonic() - started) * 1000),"exit_scope":exit_scope,
    }
    reason = (
        "process timed out" if timed_out else
        "process output exceeded limit" if truncated else
        "process exited nonzero" if exit_code != 0 else None
    )
    return bytes(out), evidence, reason


def _git(repo, env, budget, *args, limit=_GIT_LIMIT):
    runtime=_runtime();git=runtime.binary if runtime else _GIT
    if not git:
        raise CrashLabError("Git is not installed")
    argv = [git, "--no-pager", "-c", "core.fsmonitor=false",
            "-c", "core.hooksPath=" + os.devnull, *args]
    out, _, reason = _run(argv, repo, bundled_git.environment(env,runtime), b"", budget,
                          timeout=_GIT_TIMEOUT, limit=limit)
    if reason:
        raise CrashLabError("local Git " + args[0] + " failed: " + reason)
    return out


def _pin(repo, ref, env, budget):
    root = os.fsdecode(_git(repo, env, budget, "rev-parse", "--show-toplevel")).rstrip("\n")
    if Path(root).resolve() != repo or not root:
        raise CrashLabError("repository path must identify the local Git root")
    # Git's ordinary rev-parse may exit zero with an ambiguity warning
    # (e.g. a branch and a tag with identical spelling). Resolve a symbolic
    # name to one full ref first; empty output is an ambiguous/non-ref name.
    target = ref
    if ref != "HEAD" and not _SHA.fullmatch(ref):
        target = _git(repo, env, budget, "rev-parse", "--verify",
                      "--symbolic-full-name", "--end-of-options", ref).decode("utf-8").strip()
        if not target.startswith("refs/") or not _REF.fullmatch(target):
            raise CrashLabError("ref must uniquely identify a local named ref or full SHA")
    sha = _git(repo, env, budget, "rev-parse", "--verify",
               "--end-of-options", target + "^{commit}").decode("ascii").strip()
    if not _SHA.fullmatch(sha) or (_SHA.fullmatch(ref) and sha != ref):
        raise CrashLabError("ref did not resolve to the requested full commit SHA")
    return sha


def _safe_tree_path(raw):
    try:
        name = raw.decode("utf-8")
    except UnicodeError:
        raise CrashLabError("non-UTF-8 Git paths are unsupported") from None
    pieces = name.split("/")
    if (len(name) > 1024 or any(
            not part or part in (".", "..") or part.casefold() == ".git"
            or "\\" in part or any(ord(c) < 32 or ord(c) == 127 for c in part)
            for part in pieces)):
        raise CrashLabError("unsafe Git tree path")
    return Path(*pieces)


def _extract(repo, sha, dest, env, budget):
    """Read raw pinned Git blobs; do not checkout or execute repo filters.

    Reject Git symlinks/submodules; never read untracked or working-tree files.
    The materialized tree intentionally has no .git metadata.
    """
    listing = _git(repo, env, budget, "ls-tree", "-r", "-z", "--full-tree", sha)
    records = listing.rstrip(b"\0").split(b"\0") if listing else []
    if len(records) > _MAX_FILES:
        raise CrashLabError("repository snapshot exceeds the 512-file limit")
    total = 0
    normalized_paths = {}
    dest.mkdir()
    for record in records:
        try:
            meta, rawpath = record.split(b"\t", 1)
            mode, kind, oid = meta.split(b" ")
        except ValueError:
            raise CrashLabError("invalid Git tree metadata") from None
        if mode not in (b"100644", b"100755") or kind != b"blob":
            raise CrashLabError("Git symlinks, submodules and special files are unsupported")
        if not _SHA.fullmatch(oid.decode("ascii")):
            raise CrashLabError("invalid Git blob id")
        relative = _safe_tree_path(rawpath)
        # macOS can fold case and normalize Unicode path segments. Reject
        # aliases of any parent as well as duplicate final filenames.
        for count in range(1, len(relative.parts) + 1):
            prefix = relative.parts[:count]
            normalized = tuple(unicodedata.normalize("NFC", part).casefold()
                               for part in prefix)
            if normalized_paths.setdefault(normalized, prefix) != prefix:
                raise CrashLabError("Git tree has case or Unicode path aliases")
        blob = _git(repo, env, budget, "cat-file", "blob", oid.decode("ascii"),
                    limit=_BLOB_LIMIT)
        total += len(blob)
        if total > _TREE_LIMIT:
            raise CrashLabError("repository snapshot exceeds the 16 MiB limit")
        target = dest / relative
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as stream:
                stream.write(blob)
            target.chmod(0o755 if mode == b"100755" else 0o644)
        except OSError:
            raise CrashLabError("snapshot path collision or filesystem error") from None


def _probe_path(root, filename):
    script = root / filename
    try:
        if script.resolve(strict=True) != script or not stat.S_ISREG(script.stat().st_mode):
            raise OSError()
    except OSError:
        raise CrashLabError("required probe is not a tracked regular Python file") from None
    return str(script)


def _prepare(spec, workspace, env, budget, count):
    snapshots = {}
    for variant, ref in spec["variants"].items():
        sha = _pin(spec["repo"], ref, env, budget)
        path = workspace / ("snapshot-%d-%s" % (count, variant))
        _extract(spec["repo"], sha, path, env, budget)
        if budget.finite:
            try:budget.finite_fixture.snapshot(sha,path)
            except (OSError,ValueError) as exc:raise CrashLabError("finite synthetic snapshot changed") from exc
        _probe_path(path, spec["script"])
        snapshots[variant] = (sha, path)
    return snapshots


def _python(script, cwd, env, budget, *, args=(), input_data=b""):
    return _run([sys.executable, "-I", "-B", "-S", "-X", "utf8", "-c", _DRIVER,
                 script, *args], cwd, env, input_data, budget,
                timeout=_PROCESS_TIMEOUT, limit=_OUTPUT_LIMIT)


def _fresh(source, target):
    shutil.copytree(source, target, symlinks=True)
    return target


def _case_result(case, producer_tree, consumer_tree, script, workspace, budget):
    result = dict(case, actual=None)
    with tempfile.TemporaryDirectory(prefix="probe-", dir=workspace) as directory:
        home = Path(directory).resolve()
        producer = _fresh(producer_tree, home / "producer")
        consumer = _fresh(consumer_tree, home / "consumer")
        output, evidence, reason = _python(
            _probe_path(consumer, script), consumer, _env(home), budget,
            args=(str(producer),), input_data=_canonical(case["input"]),
        )
    result["evidence"] = evidence
    if not reason:
        try:
            result["actual"] = _parse(output)
        except (UnicodeError, RecursionError, ValueError):
            reason = "adapter stdout is not a single strict JSON value"
    if reason:
        result.update(status="error", error=reason)
    else:
        result["status"] = "pass" if _same(result["actual"], case["expected"]) else "mismatch"
    return result


def _run_manifest(manifest_path, budget):
    if budget.finite_fixture is not None:
        try:
            path=Path(manifest_path)
            if path!=budget.finite_fixture.manifest or path.resolve()!=path:
                raise ValueError("path")
            with path.open("rb") as stream:raw=stream.read(_MANIFEST_LIMIT+1)
            if len(raw)>_MANIFEST_LIMIT or _digest(raw)!=budget.finite_fixture.digest:
                raise ValueError("digest")
        except (OSError,ValueError) as exc:raise CrashLabError("finite synthetic manifest changed") from exc
    title, source, producer, consumers, manifest_hash = _load(manifest_path)
    if budget.finite_fixture is not None:
        try:budget.finite_fixture.validate(manifest_path,producer,consumers,manifest_hash)
        except (OSError,ValueError) as exc:raise CrashLabError("finite synthetic fixture scope changed") from exc
        budget.finite=True
    report = {"schema": 1, "title": title, "source": source, "manifest_sha256": manifest_hash,
              "producer_checks": [], "rows": []}
    with tempfile.TemporaryDirectory(prefix="agent-hq-crash-lab-") as directory:
        workspace = Path(directory).resolve()
        env = _env(workspace)
        # Pin and preflight every variant before executing any code. The source
        # repositories' HEAD, working files and refs are never checked out.
        producers = _prepare(producer, workspace, env, budget, 0)
        prepared = [_prepare(consumer, workspace, env, budget, number)
                    for number, consumer in enumerate(consumers, 1)]
        for variant, (sha, snapshot) in producers.items():
            with tempfile.TemporaryDirectory(prefix="smoke-", dir=workspace) as directory:
                home = Path(directory).resolve()
                path = _fresh(snapshot, home / "producer")
                _, evidence, reason = _python(
                    _probe_path(path, producer["script"]), path, _env(home), budget)
            check = {"variant": variant, "sha": sha,
                     "status": "error" if reason else "pass", "evidence": evidence}
            if reason:
                check["error"] = reason
            report["producer_checks"].append(check)
        for consumer, variants in zip(consumers, prepared):
            for producer_variant, (producer_sha, producer_tree) in producers.items():
                for consumer_variant, (consumer_sha, consumer_tree) in variants.items():
                    cases = [_case_result(case, producer_tree, consumer_tree,
                                          consumer["script"], workspace, budget)
                             for case in consumer["cases"]]
                    mismatch = [case for case in cases if case["status"] == "mismatch"]
                    status = ("error" if any(case["status"] == "error" for case in cases)
                              else "mismatch" if mismatch else "pass")
                    # An explicitly declared failing input; not a claim of
                    # global minimization or discovery of undisclosed behavior.
                    smallest = min(mismatch, key=lambda case: (
                        len(_canonical(case["input"])), _canonical(case["input"]), case["id"]
                    )) if mismatch else None
                    report["rows"].append({
                        "consumer": consumer["name"], "producer_variant": producer_variant,
                        "producer_sha": producer_sha, "consumer_variant": consumer_variant,
                        "consumer_sha": consumer_sha, "status": status, "cases": cases,
                        "counterexample": smallest,
                    })
    budget.check()
    return report


def run_manifest(manifest_path, *, allow_execute=False, finite_fixture=None):
    """Rehearse local Python probes with explicit opt-in; return JSON evidence.

    Each invocation runs locally and independently on fresh, bounded snapshots.
    Pass means the exact declared checks passed; it is not permission to release.
    Invalid spec/ref preflight raises CrashLabError without executing probes.
    Probe timeout, invalid JSON, output overflow or nonzero exit is an error,
    never a compatibility mismatch or a successful result.
    """
    if allow_execute is not True:
        raise CrashLabError("explicit permission to execute trusted local probes is required")
    if os.name != "posix":
        raise CrashLabError("Crash Lab requires macOS or Linux")
    if finite_fixture is not None and type(finite_fixture) is not owned_lifecycle.CrashFixtureAuthority:
        raise CrashLabError("explicit built-in finite Crash Lab fixture required")
    budget = proof._Budget(deadline=time.monotonic() + _TOTAL_TIMEOUT,finite_fixture=finite_fixture)
    try:
        with proof._manual_signals(budget):
            return _run_manifest(manifest_path, budget)
    except proof.ProofError as exc:
        raise CrashLabError(str(exc)) from None
    except (OSError, UnicodeError, RecursionError):
        raise CrashLabError("local execution failed while reading or preparing files") from None
