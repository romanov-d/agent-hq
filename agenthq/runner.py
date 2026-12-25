"""Local, opt-in Codex runner. Recovery restores a Git checkpoint, not a chat.

Only trusted local repositories should be executed. Every attempt has its own Git
worktree/branch. Old processes cannot overwrite a retry's files or checkpoint.
No pushes, primary-branch changes, transcript reads or implicit verified status.
"""
import contextlib
import os
from pathlib import Path
import math
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time

from agenthq import core, mission, run_monitor


class RunnerError(ValueError):
    """Fixed, safe-to-display diagnostic; no raw output or prompt attached."""


class LeaseLost(RunnerError):
    pass


class RunCancelled(RunnerError):
    pass


def _check_cancel(cancel_event):
    if cancel_event is not None and cancel_event.is_set():
        raise RunCancelled("Attempt cancelled; explicit requeue required")


def _git_env():
    # A caller's GIT_DIR, GIT_WORK_TREE or GIT_INDEX_FILE must not redirect
    # a commit/index write into the primary checkout.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_NO_REPLACE_OBJECTS"] = "1"
    return env


def _git(path, *args, capture=True):
    try:
        proc = subprocess.run(
            ["git", "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgSign=false",
             "-c", "rerere.enabled=false", "-c", "merge.autoStash=false",
             "-c", "user.name=Agent HQ Checkpoint", "-c", "user.email=checkpoint@localhost",
             "-C", str(path), *args], env=_git_env(), timeout=45,
            stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            stdout=subprocess.PIPE if capture else subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RunnerError("Git unavailable or timed out") from exc
    if proc.returncode:
        raise RunnerError("Git worktree validation or checkpoint failed")
    return (proc.stdout or b"").rstrip(b"\n")


def _sha(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", value):
        raise RunnerError("Invalid checkpoint object ID")
    return value


def _gitdir(path):
    return (path / os.fsdecode(_git(path, "rev-parse", "--git-common-dir"))).resolve()


def _head(path):
    return _sha(_git(path, "rev-parse", "--verify", "HEAD^{commit}").decode("ascii"))


def _name(mid, tid, aid):
    return "m%d-t%d-a%d" % (int(mid), int(tid), int(aid))


def _tree_ok(repo, tree, name):
    if tree.is_symlink() or tree.resolve() != tree or not (tree / ".git").is_file():
        raise RunnerError("Invalid linked working directory")
    if (Path(os.fsdecode(_git(tree, "rev-parse", "--show-toplevel"))).resolve() != tree
            or _gitdir(tree) != _gitdir(repo)
            or _git(tree, "symbolic-ref", "--short", "HEAD") != ("agent-hq/" + name).encode()):
        raise RunnerError("Attempt no longer owns this worktree/branch")


def _renew(conn, job, seconds):
    if not mission.heartbeat(conn, job["id"], job["lease_token"], lease_seconds=seconds):
        raise LeaseLost("Attempt lease lost; previous worktree preserved")


def _base(conn, job, root, repo, mid, pinned):
    previous = job.get("previous_checkpoint")
    if not previous:
        return pinned
    aid = previous["attempt_id"]
    attempt = mission.get_attempt(conn, aid)
    name = _name(mid, job["id"], aid)
    old = root / name
    sha = _sha(previous["sha"])
    if (attempt.get("task_id") != job["id"] or attempt.get("checkpoint_sha") != sha
            or attempt.get("worktree") != str(old) or previous["worktree"] != str(old)):
        raise RunnerError("Checkpoint does not belong to this task and root")
    _tree_ok(repo, old, name)
    # The immutable SHA is authoritative. Never adopt unfinished or divergent
    # changes from a process that outlived its lease; leave them for inspection.
    _git(old, "merge-base", "--is-ancestor", sha, "HEAD")
    _git(old, "merge-base", "--is-ancestor", pinned, sha)
    return sha



def _dependency_shas(conn, job, mid, root, repo, renew, cancel_event):
    """Read immutable verified commits, not the current HEAD of a parent's branch."""
    result = []
    for tid in sorted(job["depends_on"]):
        _check_cancel(cancel_event)
        renew()
        parent = mission.get_task(conn, tid)
        if (parent["mission_id"] != mid or parent["project_id"] != job["project_id"]
                or parent["status"] != "verified" or not parent["current_attempt_id"]):
            raise RunnerError("Prerequisite task %d is not verified for this mission" % tid)
        attempt = mission.get_attempt(conn, parent["current_attempt_id"])
        name = _name(mid, tid, attempt["id"])
        tree = root / name
        sha = _sha(attempt["checkpoint_sha"])
        if (attempt["task_id"] != tid or attempt["mission_id"] != mid
                or attempt["status"] != "verified" or attempt["worktree"] != str(tree)):
            raise RunnerError("Prerequisite task %d has no owned verified checkpoint" % tid)
        try:
            _tree_ok(repo, tree, name)
            _git(tree, "merge-base", "--is-ancestor", sha, "HEAD")
        except RunnerError as exc:
            raise RunnerError("Prerequisite task %d worktree or checkpoint invalid" % tid) from exc
        result.append((tid, sha))
    return result


def _inherit_dependencies(conn, job, mid, repo, root, tree, name, renew, base, cancel_event):
    """Integrate only verified SHA(s), in stable task-ID order, in the new attempt.

    A retry may start from its own prior checkpoint (possibly already containing
    prerequisites). Git then sees those SHAs as ancestors and makes no changes.
    A conflict is left in the isolated tree; never rewrite or auto-resolve.
    """
    for tid, sha in _dependency_shas(conn, job, mid, root, repo, renew, cancel_event):
        _check_cancel(cancel_event)
        renew()
        try:
            _git(tree, "merge", "--ff", "--no-edit", "--no-gpg-sign", sha, capture=False)
        except RunnerError as exc:
            # Failed merge preserves the index, conflicting files and last clean
            # checkpoint. The parent branches and primary checkout are untouched.
            message = "Prerequisite task %d merge failed; isolated conflict retained" % tid
            renew()
            raise RunnerError(message) from exc
        renew()
        _tree_ok(repo, tree, name)
        _git(tree, "merge-base", "--is-ancestor", sha, "HEAD")
        if _git(tree, "status", "--porcelain", "--untracked-files=all"):
            raise RunnerError("Prerequisite merge left a dirty worktree")
        base = _head(tree)
        mission.checkpoint(conn, job["id"], job["lease_token"], base, str(tree),
                           summary="Verified prerequisite task %d inherited" % tid)
        _check_cancel(cancel_event)
    return base

def _secret_path(path):
    bits = Path(os.fsdecode(path)).parts
    name = bits[-1].lower() if bits else ""
    return (name == ".env" or name.startswith(".env.") and name not in {".env.example", ".env.sample"}
            or name in {"credentials.json", "auth.json", "id_ed25519", "id_rsa", ".npmrc", ".netrc"}
            or name.endswith((".key", ".pem", ".p12", ".pfx"))
            or any(bit in {".aws", ".ssh"} for bit in bits))


def _seal(repo, tree, name, base, key):
    _tree_ok(repo, tree, name)
    _git(tree, "merge-base", "--is-ancestor", base, "HEAD")
    # Names only; never inspect credentials or carry arbitrary untracked files
    # from the real project. This guard is not a content/secret scanner.
    names = _git(tree, "ls-files", "-z", "--others", "--exclude-standard")
    changed = _git(tree, "diff", "--name-only", "-z", base, "--", ".")
    if any(_secret_path(path) for paths in (changed, names) for path in paths.split(b"\0") if path):
        raise RunnerError("Sensitive filename: worktree retained for manual review")
    if _git(tree, "status", "--porcelain", "--untracked-files=all"):
        _git(tree, "add", "-A", "--", ".", capture=False)
        if _git(tree, "diff", "--cached", "--name-only", "-z"):
            _git(tree, "commit", "-m", "Agent HQ checkpoint for attempt %d" % key, capture=False)
    if _git(tree, "status", "--porcelain", "--untracked-files=all"):
        raise RunnerError("Checkpoint is not clean; worktree retained for inspection")
    _tree_ok(repo, tree, name)
    return _head(tree)


@contextlib.contextmanager
def _sigterm():
    installed = threading.current_thread() is threading.main_thread()
    if installed:
        previous = signal.getsignal(signal.SIGTERM)
        def interrupt(_signum, _frame):
            raise KeyboardInterrupt
        signal.signal(signal.SIGTERM, interrupt)
    try:
        yield
    finally:
        if installed:
            signal.signal(signal.SIGTERM, previous)


def _wait_child(proc, timeout):
    """Observe completion without releasing the owned PID until group cleanup.

    Older POSIX Python builds without waitid can reap the direct child here;
    group cleanup then conservatively skips numeric PIDs that may be reused.
    """
    if not all(hasattr(os, k) for k in ("waitid", "P_PID", "WNOWAIT")):
        return proc.wait(timeout=timeout)
    end = time.monotonic() + timeout
    while True:
        event = os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
        if event is not None and event.si_pid:
            return event.si_status if event.si_code == os.CLD_EXITED else -event.si_status
        remaining = end - time.monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired("owned worker", timeout)
        time.sleep(min(.05, remaining))


def _stop_group(proc):
    # No read of a database PID. The only caller has exclusive ownership of an
    # unreaped Popen child launched with start_new_session=True. Do NOT reap or
    # poll between group signals: its PID could then be recycled by the OS.
    if proc.returncode is not None:
        return
    try:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
            try:
                if all(hasattr(os, k) for k in ("waitid", "P_PID", "WNOWAIT")):
                    _wait_child(proc, .5)
                else:
                    time.sleep(.5)  # keep leader unreaped across group signals
            except subprocess.TimeoutExpired:
                pass
            if proc.returncode is None:
                os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except PermissionError as exc:
            # Darwin can deny group signals when only the exited leader remains.
            # Do not signal again after poll: it reaps an exited child.
            if proc.poll() is None:
                proc.kill()
                raise RunnerError("Could not confirm owned process-group cleanup; inspect retained worktree") from exc
    finally:
        proc.wait(timeout=5)


def _invoke(exe, tree, prompt, renew, timeout, interval, cancel_event, observation):
    # Keep prompts out of argv and transcripts out of HQ. No secrets from
    # worker output are ingested into local status, events or evidence.
    with tempfile.TemporaryFile() as instructions:
        instructions.write(prompt.encode("utf-8"))
        instructions.seek(0)
        # Pass only the CLI's operating environment and its own auth route,
        # not unrelated provider keys, database URLs, SSH agents, or HQ secrets.
        keep = {"PATH", "HOME", "USER", "LOGNAME", "LANG", "TERM", "TMPDIR", "TMP", "TEMP",
                "CODEX_HOME", "OPENAI_API_KEY", "CODEX_API_KEY", "XDG_CONFIG_HOME",
                "XDG_CACHE_HOME", "XDG_DATA_HOME", "SSL_CERT_FILE", "SSL_CERT_DIR",
                "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "https_proxy", "http_proxy", "no_proxy"}
        env = {k: v for k, v in os.environ.items() if k in keep or k.startswith("LC_")}
        env["GIT_TERMINAL_PROMPT"] = "0"
        if cancel_event is not None and cancel_event.is_set():
            return "interrupted", "Attempt cancelled; explicit requeue required"
        with _sigterm():
            proc = subprocess.Popen(
                [exe, "exec", "--sandbox", "workspace-write", "--ephemeral", "-"],
                cwd=str(tree), env=env, stdin=instructions, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, start_new_session=True)
            end = time.monotonic() + timeout
            next_renew = time.monotonic() + interval
            try:
                observation.start()
                next_ping = time.monotonic() + 1
                while True:
                    if cancel_event is not None and cancel_event.is_set():
                        return "interrupted", "Attempt cancelled; explicit requeue required"
                    now = time.monotonic()
                    left = end - now
                    if left <= 0:
                        return "interrupted", "Attempt timed out; explicit requeue required"
                    if now >= next_renew:
                        renew()
                        next_renew = time.monotonic() + interval
                    wait = min(left, max(0.01, min(next_renew, next_ping) - now))
                    if cancel_event is not None:
                        wait = min(wait, 0.2)
                    try:
                        rc = _wait_child(proc, wait)
                        if rc == 0:
                            return "review", "Runner completed; independent verification required"
                        return "failed", "Codex exited with status %d" % rc
                    except subprocess.TimeoutExpired:
                        if time.monotonic() >= next_ping:
                            if observation.ping():
                                return "interrupted", "Operator requested cancellation; explicit requeue required"
                            next_ping = time.monotonic() + 1
            finally:
                try:
                    _stop_group(proc)
                finally:
                    observation.stopped(proc.returncode)


def _prepare(db_path, mission_id, project_root, worktree_root, codex_bin,
             allow_execute, timeout, lease_seconds):
    if allow_execute is not True:
        raise PermissionError("Explicit local execution authorization is required")
    if os.name != "posix":
        raise RunnerError("The supervised runner requires macOS or Linux")
    if not math.isfinite(timeout) or not 0 < timeout <= 86400:
        raise RunnerError("Invalid run timeout")
    if not isinstance(lease_seconds, int) or not 2 <= lease_seconds <= 86400:
        raise RunnerError("Invalid lease duration")
    exe = shutil.which(os.fspath(codex_bin))
    if not exe:
        raise RunnerError("Codex executable not found")
    exe = str(Path(exe).resolve())
    repo = Path(project_root).expanduser().resolve(strict=True)
    root = Path(worktree_root).expanduser().resolve()
    if (repo == root or repo in root.parents or root in repo.parents
            or Path(os.fsdecode(_git(repo, "rev-parse", "--show-toplevel"))).resolve() != repo):
        raise RunnerError("Choose a Git project root and a separate worktree directory")
    if root == _gitdir(repo) or _gitdir(repo) in root.parents:
        raise RunnerError("Worktrees must not live inside Git metadata")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with contextlib.closing(core.connect(os.fspath(db_path))) as conn:
        project = mission.get_mission(conn, mission_id)["project_id"]
        registered = conn.execute("SELECT path FROM projects WHERE id=?", (project,)).fetchone()
        if not registered or not registered[0] or Path(registered[0]).resolve() != repo:
            raise RunnerError("Mission is not registered to this repository")
        pinned = _sha(mission.pin_base(conn, mission_id, _head(repo)))
        if _git(repo, "rev-parse", "--verify", pinned + "^{commit}").decode("ascii") != pinned:
            raise RunnerError("Mission base no longer exists in the registered repository")
    return exe, repo, root, pinned


def run_next(db_path, mission_id, owner, *, project_root, worktree_root,
             allow_execute=False, timeout=1800, lease_seconds=60, codex_bin="codex",
             cancel_event=None):
    """Run at most one claim on an explicitly named local repository (POSIX).

    Returns a task dict, or None if nothing was claimable. After interruption or
    failure the operator must requeue. A new task starts at the mission's pinned
    base; retries use their own last checkpoint. Verified prerequisites are merged
    into that tree in task-ID order. No automatic retry, session replay, primary
    merge or push. Optional cooperative cancellation stops the owned subprocess
    and allows checkpoint cleanup before returning.
    """
    if allow_execute is not True:
        raise PermissionError("Explicit local execution authorization is required")
    if cancel_event is not None and cancel_event.is_set():
        return None
    exe, repo, root, pinned = _prepare(db_path, mission_id, project_root, worktree_root,
                                       codex_bin, allow_execute, timeout, lease_seconds)
    with contextlib.closing(core.connect(os.fspath(db_path))) as conn:
        if cancel_event is not None and cancel_event.is_set():
            return None
        job = mission.claim_next(conn, mission_id, owner, lease_seconds=lease_seconds)
        if not job:
            return None
        tid, aid, token = job["id"], job["attempt_id"], job["lease_token"]
        name = _name(mission_id, tid, aid)
        tree = root / name
        renew = lambda: _renew(conn, job, lease_seconds)
        try:
            renew()
            _check_cancel(cancel_event)
            base = _base(conn, job, root, repo, mission_id, pinned)
            _check_cancel(cancel_event)
            if tree.exists() or tree.is_symlink():
                raise RunnerError("Attempt worktree path already exists")
            _git(repo, "worktree", "add", "-b", "agent-hq/" + name, str(tree), base, capture=False)
            _tree_ok(repo, tree, name)
            mission.checkpoint(conn, tid, token, base, str(tree), summary="Starting checkpoint")
            base = _inherit_dependencies(conn, job, mission_id, repo, root, tree, name, renew, base,
                                         cancel_event)
            prompt = ("Work only in this isolated Git worktree. Do not merge, push, change "
                      "branches, publish, or read another workspace. Your answer does not "
                      "verify the task.\nStarting commit: %s\nTask: %s\n%s\n"
                      % (base, job["title"], job.get("body") or ""))
            try:
                status, message = _invoke(exe, tree, prompt, renew, timeout, min(5, lease_seconds/4),
                                          cancel_event, run_monitor.Observation(conn, job))
            except KeyboardInterrupt:
                status, message = "interrupted", "Stopped by operator; explicit requeue required"
            renew()
            sha = _seal(repo, tree, name, base, aid)
            mission.checkpoint(conn, tid, token, sha, str(tree), summary=message)
        except LeaseLost:
            raise
        except RunCancelled as exc:
            status, message = "interrupted", str(exc)
        except RunnerError as exc:
            status, message = "blocked", str(exc)
        except (OSError, subprocess.SubprocessError):
            status, message = "blocked", "Local process error; check the retained working tree"
        # Never finish or report an outcome after expiry/another owner's claim.
        renew()
        if status in {"blocked", "interrupted"}:
            # Preserve the last recorded commit even if the working tree is now
            # conflicted/dirty. Store only this runner's fixed diagnostic, never
            # CLI output. An attempt blocked before any checkpoint has no anchor.
            recorded = mission.get_attempt(conn, aid)
            if recorded["checkpoint_sha"]:
                mission.checkpoint(conn, tid, token, recorded["checkpoint_sha"],
                                   recorded["worktree"], summary=message)
        mission.finish_attempt(conn, tid, token, status, message=message)
        result = mission.get_task(conn, tid)
        result["runner_message"] = message
        result["runner_attempt_id"] = aid
        return result
