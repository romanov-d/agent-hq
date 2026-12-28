"""Local, opt-in acceptance checks for a mission checkpoint.

Only run checks from a repository whose code you trust. Git worktrees and the
small environment below are not OS sandboxes: Python and Node tests run as the operator.
Proof attests to these checks, not to the quality or completeness of a test suite.
No captured console text is persisted or returned.
"""
import contextlib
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
import threading
import time
from pathlib import Path

from . import bundled_git, core, owned_lifecycle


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


def _runtime():
    try:return bundled_git.resolve()
    except bundled_git.BundleError as exc:raise ProofError(str(exc)) from None


def git_available():
    return bool(_runtime() or _GIT)


def _env(home):
    base={"PATH": os.defpath, "HOME": home, "TMPDIR": home, "LC_ALL": "C",
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_NO_REPLACE_OBJECTS": "1", "GIT_TERMINAL_PROMPT": "0",
            "GIT_OPTIONAL_LOCKS": "0", "GIT_ALLOW_PROTOCOL": ""}
    return bundled_git.environment(base,_runtime())


class _Budget:
    def __init__(self, cancel_event=None, deadline=None, finite_fixture=None):
        if deadline is not None and (type(deadline) not in (int, float) or not math.isfinite(deadline)):
            raise ProofError("deadline must be a finite monotonic time")
        self.cancel_event = cancel_event
        self.deadline = deadline
        self.signalled = False
        self.watch_signals = False
        self.finite_fixture=finite_fixture
        self.finite=False

    def check(self):
        if self.signalled or (self.cancel_event is not None and self.cancel_event.is_set()):
            raise ProofError("proof cancelled; review remains open")
        if self.deadline is not None and time.monotonic() >= self.deadline:
            raise ProofError("proof deadline elapsed; review remains open")

    def interval(self, left):
        self.check()
        if self.watch_signals or self.cancel_event is not None:
            left = min(left, .1)
        if self.deadline is not None:
            left = min(left, max(0, self.deadline - time.monotonic()))
        return left


@contextlib.contextmanager
def _manual_signals(budget):
    """Stop standalone verification without orphaning its new process groups."""
    previous = {}
    if threading.current_thread() is threading.main_thread():
        def mark(_signum, _frame):
            # Do not raise asynchronously between Popen and its cleanup block.
            budget.signalled = True
        for signum in (signal.SIGINT, signal.SIGTERM):
            handler = signal.getsignal(signum)
            if handler in (signal.SIG_DFL, signal.default_int_handler):
                previous[signum] = handler
                signal.signal(signum, mark)
        budget.watch_signals = bool(previous)
    try:
        yield
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


def _run(argv, cwd, env, timeout, limit, retain=False, completion=None, budget=None,
         separate_stderr=False):
    """Drain bounded output incrementally; optionally retain only precise stdout.

    Normal check observations retain the existing merged-output behavior.
    Git metadata reads drain a separate stderr pipe so diagnostics cannot
    corrupt the parsed byte stream. Both streams count toward one limit and
    the observation digest (in observed drain order, not process write order).
    A nonzero exit, timeout, truncation or uncertain cleanup still fails.
    """
    budget = budget or _Budget()
    budget.check()
    try:owned_lifecycle.child_preflight()
    except owned_lifecycle.LifecycleError as exc:raise ProofError(str(exc)) from None
    start = time.monotonic()
    size = 0
    digest = hashlib.sha256()
    data = bytearray()
    truncated = timed_out = False
    try:
        proc = subprocess.Popen(argv, cwd=str(cwd), env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE if separate_stderr else subprocess.STDOUT,
                                close_fds=True, start_new_session=True,
                                pass_fds=(completion.fileno(),) if completion else ())
    except OSError:
        raise ProofError("proof process could not start") from None
    drained = False
    exit_code=None;exit_scope=None;exit_observed=False
    pipes=(proc.stdout,proc.stderr) if separate_stderr else (proc.stdout,)
    def close_pipes():
        failure=False
        for pipe in pipes:
            if not pipe.closed:
                try:pipe.close()
                except OSError:failure=True
        if failure:raise ProofError("proof output channel cleanup unconfirmed")
    try:
        with selectors.DefaultSelector() as selector:
            for pipe in pipes:selector.register(pipe, selectors.EVENT_READ)
            while selector.get_map():
                budget.check()
                left=start+timeout-time.monotonic()
                if left<=0:timed_out=True;break
                for key,_ in selector.select(budget.interval(left)):
                    budget.check()
                    if start+timeout-time.monotonic()<=0:timed_out=True;break
                    pipe=key.fileobj
                    block=os.read(pipe.fileno(),min(65536,limit-size+1))
                    if not block:
                        selector.unregister(pipe);continue
                    size+=len(block);digest.update(block)
                    if size>limit:truncated=True;break
                    if retain and pipe is proc.stdout:data.extend(block)
                if truncated or timed_out:break
            drained=not selector.get_map()
        # EOF alone is insufficient. Observe exact direct child without reaping;
        # when natural completion is known, reap once and do not signal its group.
        if drained and not (timed_out or truncated):
            while True:
                budget.check()
                left=start+timeout-time.monotonic()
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
                    raise ProofError("direct proof child identity or reap unconfirmed; review remains open") from prior
                # A fixed finite fixture under deny-signal isolation does not
                # try group signals on abnormal completion. Neither timeout nor
                # loss of its direct exit can produce proof.
                if budget.finite:
                    try:close_pipes()
                    finally:
                        try:
                            code=owned_lifecycle.wait_exit(proc,2)
                            owned_lifecycle.reap_exit(proc,code,2)
                        except (OSError,ValueError,subprocess.SubprocessError):pass
                    raise ProofError("finite synthetic proof cleanup incomplete; review remains open")
                try:
                    exit_code=owned_lifecycle.stop_group(proc)
                    exit_scope="owned_group_signal"
                except (OSError,ValueError,subprocess.SubprocessError) as exc:
                    reason = ""
                    if isinstance(prior, ProofError):
                        if "cancel" in str(prior):
                            reason = "proof cancelled; "
                        elif "deadline elapsed" in str(prior):
                            reason = "proof deadline elapsed; "
                    raise ProofError(reason+"owned proof process-group cleanup unconfirmed; review remains open") from exc
        finally:close_pipes()
    budget.check()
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
             "output_truncated": truncated,"exit_scope":exit_scope}, bytes(data))


def _git_argv(*args):
    runtime=_runtime();git=runtime.binary if runtime else _GIT
    if not git:
        raise ProofError("git is not installed")
    return [git, "--no-pager", "-c", "core.fsmonitor=false", "-c",
            "core.untrackedCache=false", "-c", "core.hooksPath=" + os.devnull, *args]


def _git(path, env, *args, budget=None):
    result, output = _run(_git_argv(*args), path, bundled_git.environment(env,_runtime()), 10, _GIT_LIMIT, retain=True,
                          budget=budget, separate_stderr=True)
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


def _layout(repo, tree, name, sha, env, budget=None, base=""):
    def git(path, *args):
        return _git(path, env, *args, budget=budget)

    if (tree.name != name or tree == repo or repo in tree.parents or tree in repo.parents
            or not (tree / ".git").is_file() or (tree / ".git").is_symlink()):
        raise ProofError("not the isolated worktree for this attempt")
    if git(repo, "rev-parse", "--show-toplevel") != os.fsencode(repo) + b"\n":
        raise ProofError("registered project is not a repository root")
    records = git(repo, "worktree", "list", "--porcelain", "-z").split(b"\0\0")
    label = b"refs/heads/agent-hq/" + name.encode("ascii")
    matches = [r.split(b"\0") for r in records
               if r.split(b"\0", 1)[0] == b"worktree " + os.fsencode(tree)]
    if (len(matches) != 1 or b"HEAD " + sha.encode("ascii") not in matches[0]
            or b"branch " + label not in matches[0]):
        raise ProofError("worktree, branch or checkpoint is not registered for this attempt")
    if (git(tree, "rev-parse", "--show-toplevel") != os.fsencode(tree) + b"\n"
            or git(tree, "rev-parse", "--verify", "HEAD^{commit}") != sha.encode() + b"\n"
            or git(tree, "symbolic-ref", "HEAD") != label + b"\n"):
        raise ProofError("checkpoint HEAD or branch changed")
    def common(p):
        return (p / os.fsdecode(git(p, "rev-parse", "--git-common-dir")[:-1])).resolve()

    if common(repo) != common(tree):
        raise ProofError("checkpoint belongs to another repository")
    if base:
        git(tree, "merge-base", "--is-ancestor", base, sha)
    # Include ignored and untracked inputs; they could change discovery/imports
    # without changing HEAD. Do not silently hide submodule changes.
    if git(tree, "status", "--porcelain=v1", "-z", "--ignored",
            "--untracked-files=all", "--ignore-submodules=none"):
        raise ProofError("checkpoint worktree is dirty (including ignored files)")
    tracked = git(tree, "ls-files", "-v", "-z").split(b"\0")
    if any(entry and entry[:1] != b"H" for entry in tracked):
        raise ProofError("checkpoint contains hidden or non-normal index entries")


def _inside(path, parent):
    return path == parent or parent in path.parents


def _node_executable(repo, tree):
    """Use the operator's PATH, not the test worktree or command arguments."""
    for raw in os.environ.get("PATH", os.defpath).split(os.pathsep):
        path = Path(raw)
        if not path.is_absolute():
            continue
        candidate = path / "node"
        if not candidate.is_file() or not os.access(candidate, os.X_OK):
            continue
        try:
            absolute = candidate.resolve(strict=True)
            location = path.resolve(strict=True)
        except (OSError, RuntimeError):
            raise ProofError("cannot resolve node from operator PATH") from None
        for directory in (repo, tree):
            if _inside(absolute, directory) or _inside(location, directory):
                raise ProofError("node executable must be outside the project and checkpoint")
        return str(absolute)
    raise ProofError("node is missing from the operator's absolute PATH entries")


def _node_paths(tree, env, requested, budget=None):
    tracked = {}
    listing = _git(tree, env, "ls-files", "--stage", "-z", budget=budget)
    for record in listing.split(b"\0"):
        if not record:
            continue
        metadata, filename = record.split(b"\t", 1)
        mode, _, stage = metadata.split()
        if stage == b"0":
            tracked[os.fsdecode(filename)] = mode
    # In the absence of explicit paths, discover a conservative subset of
    # Node's built-in JS conventions. Pass exact paths (never a glob).
    def conventional(name):
        p = Path(name)
        return (p.suffix in (".js", ".cjs", ".mjs")
                and (p.stem == "test" or p.stem.startswith("test-")
                     or p.stem.endswith((".test", "-test", "_test"))
                     or "test" in p.parts[:-1]))
    paths = [name[2:] if name.startswith("./") else name for name in requested]
    if not paths:
        paths = sorted(name for name in tracked if conventional(name))
    if not paths or len(paths) > 256 or len(paths) != len(set(paths)):
        raise ProofError("node checks require 1–256 unique tracked test paths")
    safe = r"[A-Za-z0-9_][A-Za-z0-9_.-]*(?:/[A-Za-z0-9_][A-Za-z0-9_.-]*)*"
    for name in paths:
        path = tree / name
        if (len(name) > 512 or not re.fullmatch(safe, name)
                or path.suffix not in (".js", ".cjs", ".mjs")
                or tracked.get(name) not in (b"100644", b"100755")
                or not path.is_file() or path.resolve(strict=True) != path):
            raise ProofError("node test paths must be canonical, tracked JS files inside the checkpoint")
    return paths


def _node_completed(output, tree, paths):
    """Recognize the native TAP completion summary, excluding file wrappers.

    Node can report a file that has no test() calls (or exits early) as one
    successful wrapper. A wrapper alone is not evidence that a test passed.
    A test deliberately named exactly like a file may be conservatively
    rejected. TAP is not an authenticity protocol against hostile test code.
    """
    lines = output.decode("utf-8", "replace").splitlines()
    if not lines or lines[0] != "TAP version 13":
        return False
    # Require the final native summary, not arbitrary occurrence of counts.
    summary = re.search(
        r"(?m)^1\.\.(\d+)\n# tests (\d+)\n(?:# suites \d+\n)?"
        r"# pass (\d+)\n# fail (\d+)\n# cancelled (\d+)\n"
        r"# skipped (\d+)\n# todo (\d+)\n# duration_ms [0-9.]+\n?\Z",
        "\n".join(lines))
    if not summary:
        return False
    plan, count, passed, fail, cancelled, skipped, todo = map(int, summary.groups())
    if not plan or not count or fail or cancelled or count != passed + skipped + todo:
        return False
    file_labels = set(paths)
    file_labels.update("./" + path for path in paths)
    file_labels.update(str(tree / path) for path in paths)
    # Only root-level file wrappers are counted; nested tests are real cases.
    wrappers = 0
    for line in lines:
        match = re.fullmatch(r"ok \d+ - (.+)", line)
        if match and match.group(1) in file_labels:
            wrappers += 1
    return passed > wrappers


def _checks(checks, repo, tree, sha, env, budget=None):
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
        elif args[:2] == ["node", "--test"]:
            actual = _node_paths(tree, env, args[2:], budget=budget)
            actual = [_node_executable(repo, tree), "--test", "--test-reporter=tap", *actual]
        else:
            raise ProofError("check not allow-listed; use unittest, node --test or git diff --check")
        plan.append((args, timeout, actual))
    return plan


def _store():
    from . import mission
    return mission


def verify_task(conn, task_id, *, allow_execute=False, cancel_event=None,
                deadline=None, expected_attempt_id=None, finite_fixture=None):
    """Verify a reviewed, current attempt. Preconditions never create evidence."""
    if allow_execute is not True:
        raise ProofError("local operator must explicitly authorize test execution")
    if os.name != "posix":
        raise ProofError("process-group verification requires macOS or Linux")
    if finite_fixture is not None and type(finite_fixture) is not owned_lifecycle.FixtureAuthority:
        raise ProofError("explicit built-in finite proof fixture required")
    budget = _Budget(cancel_event, deadline, finite_fixture=finite_fixture)
    with _manual_signals(budget):
        return _verify(conn, task_id, budget, expected_attempt_id)


def _verify(conn, task_id, budget, expected_attempt_id):
    budget.check()
    store = _store()
    task = store.get_task(conn, task_id)
    aid = task.get("current_attempt_id")
    if task["status"] != "review" or not aid:
        raise ProofError("only a current review attempt may be verified")
    if expected_attempt_id is not None and aid != expected_attempt_id:
        raise ProofError("review attempt changed since it was selected")
    attempt = store.get_attempt(conn, aid)
    if attempt["task_id"] != task["id"] or attempt["status"] != "review" or attempt["id"] != aid:
        raise ProofError("attempt does not belong to the reviewed task")
    sha = attempt.get("checkpoint_sha") or ""
    if not re.fullmatch(r"(?:[a-f0-9]{40}|[a-f0-9]{64})", sha):
        raise ProofError("a full checkpoint SHA is required")
    base = store.get_mission(conn, task["mission_id"]).get("base_sha") or ""
    if base and not re.fullmatch(r"(?:[a-f0-9]{40}|[a-f0-9]{64})", base):
        raise ProofError("invalid pinned mission base")
    from agenthq import planner
    name = "m%d-t%d-a%d" % (task["mission_id"], task["id"], aid)
    project = core.resolve_project(conn, task["project_id"])
    if not project or project["id"] != task["project_id"]:
        raise ProofError("project is not registered")
    repo, tree = _directory(project["path"]), _directory(attempt.get("worktree"))
    checks = task.get("checks")
    if budget.finite_fixture is not None:
        try:budget.finite_fixture.proof_scope(conn,repo,tree,checks)
        except (OSError,ValueError) as exc:raise ProofError("finite proof fixture scope changed") from exc
        if conn.execute("SELECT 1 FROM mission_dependencies WHERE task_id=?",(task_id,)).fetchone() or planner.dependency_receipts(conn,aid):
            raise ProofError("finite proof fixture cannot use external dependencies")
        budget.finite=True
    try:
        planner.check_live_external(conn,task,aid)
    except ValueError as exc:
        raise ProofError("Current prerequisite proof and required acceptance needed before verification") from exc
    results = []
    with tempfile.TemporaryDirectory(prefix="agent-hq-proof-") as home:
        env = _env(home)
        _layout(repo, tree, name, sha, env, budget=budget, base=base)
        plan = _checks(checks, repo, tree, sha, env, budget=budget)
        for argv, timeout, actual in plan:
            # Do not silently follow a changed symlink/parent between checks.
            _directory(str(tree))
            _layout(repo, tree, name, sha, env, budget=budget, base=base)
            if argv[0] in ("python", "python3"):
                with tempfile.TemporaryFile(dir=home) as channel:
                    driver = [sys.executable, "-I", "-B", "-c", _UNITTEST_DRIVER,
                              str(channel.fileno()), *actual]
                    result, _ = _run(driver, tree, env, timeout, _OUTPUT_LIMIT, completion=channel, budget=budget)
            elif argv[0] == "node":
                result, output = _run(actual, tree, env, timeout, _OUTPUT_LIMIT, retain=True, budget=budget)
                if result["passed"] and not _node_completed(output, tree, actual[3:]):
                    # A zero exit without positive actual tests is incomplete.
                    result["exit_code"] = None
                    result["passed"] = False
                del output
            else:
                result, _ = _run(actual, tree, env, timeout, _OUTPUT_LIMIT, budget=budget)
            _directory(str(tree))
            _layout(repo, tree, name, sha, env, budget=budget, base=base)
            # Capture only the version of the already selected trusted runtime.
            # Older evidence legitimately has no such field; never infer its version later.
            if argv[0] in ("python","python3"):
                tool_version = "Python %d.%d.%d" % sys.version_info[:3]
            else:
                found, text = _run([actual[0], "--version"], home, env, 3, 512, retain=True, budget=budget)
                version_text = text.decode("ascii", "ignore").strip()
                tool_version = version_text if found["passed"] and re.fullmatch(r"[a-zA-Z0-9 .()+_-]{1,96}", version_text) else None
            if tool_version:
                result["tool_version"] = tool_version
            results.append(dict(result, argv=argv))
            if not result["passed"]:
                break
    budget.check()
    if (store.get_mission(conn, task["mission_id"]).get("base_sha") or "") != base:
        raise ProofError("mission base changed during proof")
    if budget.finite and (conn.execute("SELECT 1 FROM mission_dependencies WHERE task_id=?",(task_id,)).fetchone()
                          or planner.dependency_receipts(conn,aid)):
        raise ProofError("finite proof fixture dependencies changed")
    try:
        planner.check_live_external(conn,task,aid)
    except ValueError as exc:
        raise ProofError("Prerequisite proof, checkpoint or acceptance changed during verification") from exc
    return store.record_verification(conn, task["id"], aid, sha,
                                     all(r["passed"] for r in results), results)
