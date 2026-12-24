"""Local, opt-in acceptance checks for a mission checkpoint.

Only run checks from a repository whose code you trust. Git worktrees and the
small environment below are not OS sandboxes: Python tests run as the operator.
Proof attests to these checks, not to the quality or completeness of a test suite.
No captured console text is persisted or returned.
"""
import hashlib
import math
import os
import re
import selectors
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import core


class ProofError(ValueError):
    """No proof possible; the review stays open."""


_OUTPUT_LIMIT = 256 * 1024
_GIT_LIMIT = 2 * 1024 * 1024
_MAX_TIMEOUT = 120
_MAX_CHECKS = 16
_GIT = shutil.which("git", path=os.defpath)

# No repo code is imported until the stdlib test runner is loaded. On Python
# versions where discovery of zero tests exits 0, do not report a green check.
_UNITTEST_DRIVER = """
import os, sys, unittest
sys.path.insert(0, os.getcwd())
fd = int(sys.argv[1])
p = unittest.main(module=None, argv=['unittest'] + sys.argv[2:], exit=False)
r = p.result
ok = r.wasSuccessful() and r.testsRun > len(r.skipped)
os.write(fd, b"1")
sys.exit(0 if ok else 1)
"""


def _env(home):
    return {"PATH": os.defpath, "HOME": home, "TMPDIR": home, "LC_ALL": "C",
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_NO_REPLACE_OBJECTS": "1", "GIT_TERMINAL_PROMPT": "0",
            "GIT_OPTIONAL_LOCKS": "0", "GIT_ALLOW_PROTOCOL": ""}


def _run(argv, cwd, env, timeout, limit, retain=False, completion=None):
    """Drain a pipe incrementally. Never buffer external output beyond limit."""
    start = time.monotonic()
    size = 0
    digest = hashlib.sha256()
    data = bytearray()
    truncated = timed_out = False
    try:
        proc = subprocess.Popen(argv, cwd=str(cwd), env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                close_fds=True, start_new_session=True,
                                pass_fds=(completion.fileno(),) if completion else ())
    except OSError:
        raise ProofError("proof process could not start") from None
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(proc.stdout, selectors.EVENT_READ)
            while selector.get_map() or proc.poll() is None:
                left = start + timeout - time.monotonic()
                if left <= 0:
                    timed_out = True
                    break
                if not selector.get_map():
                    try:
                        proc.wait(timeout=left)
                    except subprocess.TimeoutExpired:
                        timed_out = True
                    break
                if not selector.select(left):
                    timed_out = True
                    break
                block = os.read(proc.stdout.fileno(), min(65536, limit - size + 1))
                if not block:
                    selector.unregister(proc.stdout)
                    continue
                size += len(block)
                digest.update(block)
                if size > limit:
                    truncated = True
                    break
                if retain:
                    data.extend(block)
    finally:
        # Clean up only the group created above, including child processes that
        # kept the output pipe open after their parent exited.
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.stdout.close()
        proc.wait()
    exit_code = proc.returncode
    if completion is not None and exit_code == 0:
        completion.seek(0)
        if completion.read(2) != b"1":
            # Parent got success from the process, but the suite did not return
            # to the harness (e.g. unexpected exit during module discovery).
            exit_code = None
    return ({"exit_code": exit_code, "timed_out": timed_out,
             "passed": not (timed_out or truncated) and exit_code == 0,
             "duration_ms": int((time.monotonic() - start) * 1000),
             "output_bytes": size, "output_sha256": digest.hexdigest(),
             "output_truncated": truncated}, bytes(data))


def _git_argv(*args):
    if not _GIT:
        raise ProofError("git is not installed")
    return [_GIT, "--no-pager", "-c", "core.fsmonitor=false", "-c",
            "core.untrackedCache=false", "-c", "core.hooksPath=" + os.devnull, *args]


def _git(path, env, *args):
    result, output = _run(_git_argv(*args), path, env, 10, _GIT_LIMIT, retain=True)
    if not result["passed"]:
        raise ProofError("could not validate Git worktree metadata")
    return output


def _directory(value):
    if not isinstance(value, str) or not value:
        raise ProofError("checkpoint needs a canonical absolute directory")
    path = Path(value)
    try:
        if (not path.is_absolute() or path.resolve(strict=True) != path
                or str(path) != value or not path.is_dir()):
            raise ProofError("checkpoint directory is not canonical")
    except (OSError, RuntimeError):
        raise ProofError("checkpoint directory does not exist") from None
    return path


def _layout(repo, tree, name, sha, env):
    if (tree.name != name or tree == repo or repo in tree.parents or tree in repo.parents
            or not (tree / ".git").is_file() or (tree / ".git").is_symlink()):
        raise ProofError("not the isolated worktree for this attempt")
    if _git(repo, env, "rev-parse", "--show-toplevel") != os.fsencode(repo) + b"\n":
        raise ProofError("registered project is not a repository root")
    records = _git(repo, env, "worktree", "list", "--porcelain", "-z").split(b"\0\0")
    label = b"refs/heads/agent-hq/" + name.encode("ascii")
    matches = [r.split(b"\0") for r in records
               if r.split(b"\0", 1)[0] == b"worktree " + os.fsencode(tree)]
    if (len(matches) != 1 or b"HEAD " + sha.encode("ascii") not in matches[0]
            or b"branch " + label not in matches[0]):
        raise ProofError("worktree, branch or checkpoint is not registered for this attempt")
    if (_git(tree, env, "rev-parse", "--show-toplevel") != os.fsencode(tree) + b"\n"
            or _git(tree, env, "rev-parse", "--verify", "HEAD^{commit}") != sha.encode() + b"\n"
            or _git(tree, env, "symbolic-ref", "HEAD") != label + b"\n"):
        raise ProofError("checkpoint HEAD or branch changed")
    def common(p):
        return (p / os.fsdecode(_git(p, env, "rev-parse", "--git-common-dir")[:-1])).resolve()

    if common(repo) != common(tree):
        raise ProofError("checkpoint belongs to another repository")
    # Include ignored and untracked inputs; they could change discovery/imports
    # without changing HEAD. Do not silently hide submodule changes.
    if _git(tree, env, "status", "--porcelain=v1", "-z", "--ignored",
            "--untracked-files=all", "--ignore-submodules=none"):
        raise ProofError("checkpoint worktree is dirty (including ignored files)")
    tracked = _git(tree, env, "ls-files", "-v", "-z").split(b"\0")
    if any(entry and entry[:1] != b"H" for entry in tracked):
        raise ProofError("checkpoint contains hidden or non-normal index entries")


def _checks(checks, tree, sha):
    if not isinstance(checks, (list, tuple)) or not 1 <= len(checks) <= _MAX_CHECKS:
        raise ProofError("declare between 1 and 16 acceptance checks")
    plan = []
    for check in checks:
        if not isinstance(check, dict):
            raise ProofError("invalid check")
        args, timeout = check.get("argv"), check.get("timeout", 30)
        if (not isinstance(args, (list, tuple)) or not 1 <= len(args) <= 16
                or not all(isinstance(s, str) and 1 <= len(s) <= 128 for s in args)
                or type(timeout) not in (int, float) or not math.isfinite(timeout)
                or not 0 < timeout <= _MAX_TIMEOUT):
            raise ProofError("invalid check arguments or timeout (allowed >0 to 120s)")
        args = list(args)
        if args == ["git", "diff", "--check"]:
            # The operator's whitespace check applies to the submitted commit's
            # patch, not the always-empty working-tree diff of a clean checkout.
            # Against every parent for merges; include the first commit too.
            actual = _git_argv("diff-tree", "-m", "--root", "-r", "--no-commit-id",
                               "--no-ext-diff", "--no-textconv", "--check", sha)
        elif args[:3] in (["python3", "-m", "unittest"], ["python", "-m", "unittest"]):
            tail = args[3:]
            if not tail:
                tail = ["discover"]
            if tail[0] == "discover":
                start = "."
                tokens = list(tail[1:])
                if tokens and not tokens[0].startswith("-"):
                    tokens = ["-s"] + tokens
                rest = iter(tokens)
                seen = set()
                for flag in rest:
                    if flag not in ("-v", "-s", "-p") or flag in seen:
                        raise ProofError("unsupported unittest discovery option")
                    seen.add(flag)
                    if flag == "-s":
                        start = next(rest, "")
                        if start != "." and not re.fullmatch(r"[A-Za-z0-9_]+(/[A-Za-z0-9_]+)*", start):
                            raise ProofError("discovery must be inside the checkpoint")
                    if flag == "-p" and not re.fullmatch(r"[A-Za-z0-9_*.]+\.py", next(rest, "")):
                        raise ProofError("invalid unittest discovery pattern")
                directory = tree / start
                if not directory.is_dir() or directory.resolve() != directory:
                    raise ProofError("invalid or symlinked test directory")
            elif not all(s == "-v" or re.fullmatch(r"tests?(?:\.[A-Za-z_]\w*)+", s) for s in tail) or all(s == "-v" for s in tail):
                raise ProofError("unsupported unittest target")
            actual = tail  # executed by the fixed unittest driver below
        else:
            raise ProofError("check not allow-listed; use unittest or git diff --check")
        plan.append((args, timeout, actual))
    return plan


def _store():
    from . import mission
    return mission


def verify_task(conn, task_id, *, allow_execute=False):
    """Verify a reviewed, current attempt. Preconditions never create evidence."""
    if allow_execute is not True:
        raise ProofError("local operator must explicitly authorize test execution")
    if os.name != "posix":
        raise ProofError("process-group verification requires macOS or Linux")
    store = _store()
    task = store.get_task(conn, task_id)
    aid = task.get("current_attempt_id")
    if task["status"] != "review" or not aid:
        raise ProofError("only a current review attempt may be verified")
    attempt = store.get_attempt(conn, aid)
    if attempt["task_id"] != task["id"] or attempt["status"] != "review" or attempt["id"] != aid:
        raise ProofError("attempt does not belong to the reviewed task")
    sha = attempt.get("checkpoint_sha") or ""
    if not re.fullmatch(r"(?:[a-f0-9]{40}|[a-f0-9]{64})", sha):
        raise ProofError("a full checkpoint SHA is required")
    name = "m%d-t%d-a%d" % (task["mission_id"], task["id"], aid)
    project = core.resolve_project(conn, task["project_id"])
    if not project or project["id"] != task["project_id"]:
        raise ProofError("project is not registered")
    repo, tree = _directory(project["path"]), _directory(attempt.get("worktree"))
    checks = task.get("checks")
    results = []
    with tempfile.TemporaryDirectory(prefix="agent-hq-proof-") as home:
        env = _env(home)
        _layout(repo, tree, name, sha, env)
        plan = _checks(checks, tree, sha)
        for argv, timeout, actual in plan:
            # Do not silently follow a changed symlink/parent between checks.
            _directory(str(tree))
            _layout(repo, tree, name, sha, env)
            if argv[0] in ("python", "python3"):
                with tempfile.TemporaryFile(dir=home) as channel:
                    driver = [sys.executable, "-I", "-B", "-c", _UNITTEST_DRIVER,
                              str(channel.fileno()), *actual]
                    result, _ = _run(driver, tree, env, timeout, _OUTPUT_LIMIT, completion=channel)
            else:
                result, _ = _run(actual, tree, env, timeout, _OUTPUT_LIMIT)
            _directory(str(tree))
            _layout(repo, tree, name, sha, env)
            results.append(dict(result, argv=argv))
            if not result["passed"]:
                break
    return store.record_verification(conn, task["id"], aid, sha,
                                     all(r["passed"] for r in results), results)
