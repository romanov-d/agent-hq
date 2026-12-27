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

from agenthq import bundled_git, core, mission, run_monitor, providers, owned_lifecycle


class RunnerError(ValueError):
    """Fixed, safe-to-display diagnostic; no raw output or prompt attached."""


class LeaseLost(RunnerError):
    pass


class CleanupUncertain(LeaseLost):
    """Do not seal, finish or requeue when the owned lifecycle is unconfirmed."""


class RunCancelled(RunnerError):
    pass


def _check_cancel(cancel_event):
    if cancel_event is not None and cancel_event.is_set():
        raise RunCancelled("Attempt cancelled; explicit requeue required")


def _git_env():
    # A caller's GIT_DIR, GIT_WORK_TREE or GIT_INDEX_FILE must not redirect
    # a commit/index write into the primary checkout.
    # Git setup/sealing is local; it does not need provider credentials,
    # account configuration, proxy auth or arbitrary loader variables.
    keep = {"PATH","HOME","USER","LOGNAME","LANG","TERM","TMPDIR","TMP","TEMP",
            "LC_ALL","LC_CTYPE","LC_COLLATE","LC_MESSAGES","LC_MONETARY","LC_NUMERIC","LC_TIME"}
    env = {k: v for k, v in os.environ.items() if k in keep}
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_NO_REPLACE_OBJECTS"] = "1"
    return env


def _git(path, *args, capture=True):
    try:
        runtime=bundled_git.resolve()
        proc = subprocess.run(
            [runtime.binary if runtime else "git", "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgSign=false",
             "-c", "rerere.enabled=false", "-c", "merge.autoStash=false",
             "-c", "user.name=Agent HQ Checkpoint", "-c", "user.email=checkpoint@localhost",
             "-C", str(path), *args], env=bundled_git.environment(_git_env(),runtime), timeout=45,
            stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            stdout=subprocess.PIPE if capture else subprocess.DEVNULL)
    except (bundled_git.BundleError, OSError, subprocess.TimeoutExpired) as exc:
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
    from agenthq import planner
    if not planner.eligible_after_manual_review(conn,job["id"]):
        raise RunnerError("A required upstream manual acceptance decision is no longer current")
    result = []
    for tid in sorted(job["depends_on"]):
        _check_cancel(cancel_event)
        renew()
        parent = mission.get_task(conn, tid)
        if parent["mission_id"] != mid:
            planner.capture_external(conn,job,parent)
            continue
        if (parent["project_id"] != job["project_id"]
                or not parent["proof_current"] or not parent["current_attempt_id"]):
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


def _wait_child(proc,timeout):
    """Observe the unreaped owned direct child before any numeric group action."""
    try:return owned_lifecycle.wait_exit(proc,timeout)
    except owned_lifecycle.LifecycleError as exc:
        raise CleanupUncertain("Owned direct child identity unavailable; reconcile retained attempt") from exc


def _group_supported():
    return all(hasattr(os,k) for k in ("waitid","P_PID","WNOWAIT","WEXITED","WNOHANG","killpg"))


def _darwin_exited_group(proc, error):
    """Darwin can return EPERM for a group containing only a zombie.
    Require a separate kernel inventory and the unreaped leader on both sides.
    No fallback signal, no success for a missing, truncated or ambiguous list.
    """
    import sys
    import errno
    if sys.platform != 'darwin' or error.errno != errno.EPERM:
        return False
    import ctypes
    try:
        status = owned_lifecycle.peek_exit(proc)
        if status is None:
            return False
        members = (ctypes.c_int * 32)()
        lib = ctypes.CDLL('/usr/lib/libproc.dylib')
        # PROC_PGRP_ONLY = 2. proc_listpids returns bytes, including zombies.
        size = lib.proc_listpids(2, proc.pid, members, ctypes.sizeof(members))
        return (size == ctypes.sizeof(ctypes.c_int) and members[0] == proc.pid
                and owned_lifecycle.peek_exit(proc) == status)
    except (OSError, AttributeError, owned_lifecycle.LifecycleError):
        return False


def _stop_group(proc):
    # Only the unreaped Popen leader of our own new session is eligible.
    # A denied group signal is uncertainty, NOT permission for a different
    # direct PID signal. No signal after release/reap of the numeric identity.
    if proc.returncode is not None or not _group_supported():
        raise CleanupUncertain("Owned process-group identity unavailable; reconcile retained attempt")
    # Immediate nonreaping identity fence before any authorized group signal.
    try:_wait_child(proc,0)
    except subprocess.TimeoutExpired:pass # leader is still demonstrably ours/unreaped
    failure=None
    try:
        # A timeout or cancellation is already an explicit bounded stop.
        # One hard signal to our still-unreaped group avoids a late second
        # signal after a graceful leader exit. No signal retry on denial.
        os.killpg(proc.pid,signal.SIGKILL)
    except ProcessLookupError:
        # Group disappearance is acceptable only with the owned, unreaped
        # leader independently observed exited (no stale/reused PID lookup).
        try:_wait_child(proc,0)
        except (OSError,ValueError,subprocess.SubprocessError) as exc:failure=exc
    except OSError as exc:
        if not _darwin_exited_group(proc, exc):
            failure=exc
    try:
        expected=_wait_child(proc,5)
        owned_lifecycle.reap_exit(proc,expected,5)
    except (OSError,ValueError,subprocess.TimeoutExpired) as exc:failure=exc
    if failure is not None or type(proc.returncode) is not int:
        raise CleanupUncertain("Owned process-group cleanup unconfirmed; reconcile retained attempt") from failure


class _SignedExpiry:
    """Signed UTC expiry checked independently of SQLite/provider supervision.

    Keep an owned Popen leader unreaped (waitid WNOWAIT) until the watchdog is
    stopped and joined. Its process-group ID is therefore not a reusable PID.
    No numeric IDs from a job/database and no effect on unsigned legacy runs.
    """
    def __init__(self, approved_until):
        if (type(approved_until) not in (int,float) or not math.isfinite(approved_until)
                or not all(hasattr(os,k) for k in ("waitid","P_PID","WNOWAIT","WEXITED","WNOHANG","killpg"))):
            raise RunnerError("Local launch approval expiry cannot be enforced")
        # Sample monotonic first so the conversion cannot add the sampling
        # latency to the window. A backwards wall-clock change never extends it.
        monotonic_now=time.monotonic()
        wall_left=approved_until-time.time()
        if wall_left<=0:
            raise RunnerError("Local launch approval expired or unavailable")
        self.utc=approved_until
        self.monotonic_deadline=monotonic_now+wall_left
        if not math.isfinite(self.monotonic_deadline):
            raise RunnerError("Local launch approval expiry cannot be enforced")
        self._stop=threading.Event()
        self._fired=threading.Event()
        self._hard_attempted=threading.Event()
        # Fixed categories only: never expose host details or raw child output.
        self.refusal="stop_not_confirmed"
        self._thread=None

    def left(self):
        return min(self.monotonic_deadline-time.monotonic(),self.utc-time.time())

    def expired(self):
        return self._fired.is_set() or self.left()<=0

    def _kill(self,proc,*,expired):
        if expired:self._fired.set()
        self._hard_attempted.set()
        # No poll/wait/reap before signal. Unlike normal graceful cancellation,
        # expiry cannot grant another TERM grace period.
        if proc.returncode is not None:
            self.refusal="leader_already_reaped";return
        try:
            try:_wait_child(proc,0)
            except subprocess.TimeoutExpired:pass
            os.killpg(proc.pid,signal.SIGKILL)
        except CleanupUncertain:
            self.refusal="leader_identity_unconfirmed"
        except ProcessLookupError:
            try:_wait_child(proc,0)
            except (OSError,ValueError,subprocess.SubprocessError):self.refusal="group_absence_unconfirmed"
            else:self.refusal=None
        except PermissionError as exc:
            self.refusal=None if _darwin_exited_group(proc, exc) else "group_signal_denied"
        except OSError:
            # Denied group authority is not a reason to try another PID signal.
            self.refusal="group_signal_failed"
        else:
            self.refusal=None

    def start(self, proc):
        def watch():
            while not self._stop.is_set():
                left=self.left()
                if left<=0:
                    if not self._stop.is_set():self._kill(proc,expired=True)
                    return
                # Also notice an advanced wall clock, independently of a
                # blocked renewal, runtime observation, or stdout drain.
                self._stop.wait(min(left,.05))
        self._thread=threading.Thread(target=watch,name="agenthq-signed-expiry",daemon=True)
        self._thread.start()

    def close(self,proc):
        self._stop.set()
        if self._thread is not None and self._thread.ident is not None:
            self._thread.join()
        # Signed cleanup ALWAYS hard-signals the owned group before reaping,
        # including a normal exit or cancellation shortly before expiry. A
        # TERM grace period must not spill over the authorization window.
        if not self._hard_attempted.is_set():self._kill(proc,expired=self.expired())
        return self.refusal is None


def _invoke(exe, tree, prompt, renew, timeout, interval, cancel_event, observation,
            adapter, profile, resume_sha=None, before_spawn=None, max_output_bytes=None,
            cooperative_fixture=None, allow_execute=False, scope_guard=None):
    """Provider transport shares the existing process-group, lease and checkpoint fence."""
    if allow_execute is not True:
        raise PermissionError("Explicit local provider execution authorization is required")
    if scope_guard is not None and not callable(scope_guard):
        raise RunnerError("Provider launch scope check is invalid")
    events=adapter.events()
    deadline=time.monotonic()+timeout
    expiry=None

    def interrupted(message):
        return "interrupted", message, events.result(interrupted=True)

    def interrupted_before_launch():
        if cancel_event is not None and cancel_event.is_set():
            return interrupted("Attempt cancelled; explicit requeue required")
        if expiry is not None and expiry.expired():
            return interrupted("Signed launch approval expired before worker launch; explicit requeue required")
        if time.monotonic() >= deadline:
            return interrupted("Attempt timed out before worker launch; explicit requeue required")
        return None

    stopped=interrupted_before_launch()
    if stopped:
        return stopped
    try:owned_lifecycle.child_preflight()
    except owned_lifecycle.LifecycleError as exc:raise RunnerError(str(exc)) from None
    if cooperative_fixture is not None:
        if before_spawn is not None or max_output_bytes is not None or profile["model"] or profile["effort"]:
            raise RunnerError("Cooperative synthetic fixture cannot authorize provider or signed runtime execution")
    elif not _group_supported():
        raise RunnerError("Unreaped process-group authority unavailable on this host")
    try:
        contract=adapter.runtime_contract(profile,allow_execute=allow_execute,
                    timeout_seconds=timeout,max_stdout_bytes=max_output_bytes,
                    synthetic_cooperative=cooperative_fixture is not None)
    except ValueError as exc:
        raise RunnerError(str(exc)) from None
    observed=None
    if profile["model"] or profile["effort"]:
        observed=providers.probe("codex",exe)
    try:
        argv=(adapter.resume(exe,profile,resume_sha,observed) if resume_sha else
              adapter.start(exe,profile,observed))
    except ValueError as exc:
        raise RunnerError(str(exc)) from exc

    def done(rc):
        report=events.result(rc)
        state=report["outcome"]
        notes={
            "provider_auth_reported":"Provider reported authentication failure; review own account",
            "provider_auth_suspected":"Provider error suggests authentication failure; confirm manually",
            "provider_limit_reported":"Provider reported usage/rate limit; no automatic retry",
            "provider_limit_suspected":"Provider error suggests usage/rate limit; confirm manually",
            "provider_model_suspected":"Provider error suggests unavailable model; confirm manually",
            "provider_error":"Provider reported a terminal error; inspect privately",
        }
        if state in notes:
            return ("failed" if state=="provider_error" else "blocked"),notes[state],report
        if rc==0:
            msg=("Provider turn completed; independent verification required" if state=="completed" else
                 "Runner exited successfully; provider terminal event not observed; independent verification required")
            return "review",msg,report
        return "failed","Codex exited with status %d" % rc,report

    # Prompt is stdin-only; no transcripts or provider errors are stored.
    with tempfile.TemporaryFile() as instructions, providers.runtime_environment(contract) as env:
        instructions.write(prompt.encode("utf-8"))
        instructions.seek(0)
        with _sigterm():
            # A local capability probe may outlast a short claim. It is not a
            # provider turn and does not authorize a later stale process launch.
            # Recheck the fence after *all* preparation, immediately before spawn.
            stopped=interrupted_before_launch()
            if stopped:
                return stopped
            renew()  # raises LeaseLost: never start a worker with an expired lease
            approved_until = None
            if before_spawn is not None:
                # Trusted local policy adapter checks exact real argv and the
                # worktree after preparation. A slow check cannot bypass lease.
                approved_until = before_spawn(argv, tree, math.ceil(timeout), max_output_bytes)
                renew()
                expiry=_SignedExpiry(approved_until)
                deadline=min(deadline,expiry.monotonic_deadline)
            stopped=interrupted_before_launch()
            if stopped:
                return stopped
            control=None
            if cooperative_fixture is not None:
                try:control=owned_lifecycle.Channel(cooperative_fixture,exe,argv)
                except (OSError,owned_lifecycle.LifecycleError) as exc:raise RunnerError(str(exc)) from None
                env=control.spawn_env(env)
            try:observation.intent()
            except BaseException as exc:
                if control is not None:control.close()
                raise LeaseLost("Could not fence runtime launch before spawn") from exc
            try:
                kwargs=dict(cwd=str(tree),env=env,stdin=instructions,stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL,start_new_session=True)
                if control is not None:kwargs.update(pass_fds=control.child_fds(),close_fds=True)
                # Revalidate once more after durable intent and all preparation.
                # A scope refusal is known to be pre-spawn, not an ambiguous
                # Popen outcome; retain the exact refused receipt.
                if scope_guard is not None:
                    scope_guard()
                stopped=interrupted_before_launch()
                if stopped:
                    if control is not None:control.close()
                    observation.refused()
                    return stopped
                proc=subprocess.Popen(argv,**kwargs)
            except LeaseLost:
                if control is not None:control.close()
                try:observation.refused()
                except Exception as receipt:
                    raise CleanupUncertain("Runtime launch refusal receipt unconfirmed") from receipt
                raise
            except OSError as exc:
                if control is not None:control.close()
                try:observation.refused()
                except Exception as receipt:
                    raise CleanupUncertain("Runtime launch refusal receipt unconfirmed") from receipt
                raise
            except BaseException as exc:
                if control is not None:control.close()
                # A non-OSError interruption before the Popen handle returned
                # cannot certify no child; durable intent remains unresolved.
                try:observation.uncertain()
                except Exception:pass
                raise CleanupUncertain("Runtime launch outcome unconfirmed") from exc
            observed_exit=None;output_eof=False;finished_naturally=False
            try:
                if control is not None:control.attach(proc)
                # Arm before any potentially blocking runtime observation.
                # The signed-only watchdog is joined before group cleanup/reap.
                if expiry is not None:
                    expiry.start(proc)
                fd=proc.stdout.fileno();os.set_blocking(fd,False)
                observed_output=0
                def drain():
                    nonlocal observed_output,output_eof
                    if output_eof:return
                    # Bounded per tick to keep lease renewal/cancellation responsive even on huge output.
                    for _ in range(64):
                        if expiry is not None and expiry.expired():return
                        try:chunk=os.read(fd,8192)
                        except BlockingIOError:return
                        if not chunk:
                            output_eof=True;return
                        observed_output += len(chunk)
                        if observed_output > contract.max_stdout_bytes:
                            raise RunnerError("Approved stdout limit exceeded; owned process stopped")
                        events.feed(chunk)
                end = deadline
                next_renew = time.monotonic() + interval
                try:
                    observation.start()  # runtime is observed only after a successful spawn
                except ValueError as exc:
                    raise LeaseLost("Attempt fenced before runtime observation") from exc
                next_ping = time.monotonic() + 1
                if control is not None:control.hello(deadline)
                while True:
                    if expiry is not None and expiry.expired():
                        return interrupted("Signed launch approval expired; explicit requeue required")
                    drain()
                    if expiry is not None and expiry.expired():
                        return interrupted("Signed launch approval expired; explicit requeue required")
                    if cancel_event is not None and cancel_event.is_set():
                        return interrupted("Attempt cancelled; explicit requeue required")
                    now = time.monotonic()
                    left = end - now
                    if left <= 0:
                        return interrupted("Attempt timed out; explicit requeue required")
                    if now >= next_renew:
                        renew()
                        next_renew = time.monotonic() + interval
                    if expiry is not None:
                        # Renewal can stall or outlast the approved window; the
                        # independent watchdog already signalled at the bound.
                        if expiry.expired():
                            return interrupted("Signed launch approval expired; explicit requeue required")
                        now=time.monotonic()
                        left=min(end-now,expiry.left())
                        if left<=0:
                            return interrupted("Attempt timed out; explicit requeue required")
                    wait = min(left, max(0.01, min(next_renew, next_ping) - now),0.25)
                    try:
                        rc = _wait_child(proc, wait)
                        observed_exit=rc
                        if expiry is not None:
                            if expiry.expired():
                                return interrupted("Signed launch approval expired; explicit requeue required")
                            # Signed launches require the authorized owned-group
                            # hard stop even when the direct leader exits normally.
                            # Stop while that leader is still unreaped, before
                            # waiting for inherited stdout held by descendants.
                            # close() is idempotent; finally reaps exactly once.
                            if not expiry.close(proc):
                                raise CleanupUncertain("Signed owned group stop unconfirmed (%s); reconcile retained attempt" %
                                    (expiry.refusal or "direct_exit_unconfirmed"))
                            if expiry.expired():
                                return interrupted("Signed launch approval expired; explicit requeue required")
                        drain()
                        # Natural direct exit alone is not a complete output
                        # observation: an inherited stdout may still be held.
                        # Wait only a short bounded interval and never claim
                        # absence of detached descendants from pipe closure.
                        eof_deadline=min(end,time.monotonic()+.5)
                        while not output_eof and time.monotonic()<eof_deadline:
                            if expiry is not None and expiry.expired():
                                return interrupted("Signed launch approval expired; explicit requeue required")
                            if cancel_event is not None and cancel_event.is_set():
                                return interrupted("Attempt cancelled; explicit requeue required")
                            time.sleep(min(.02,max(0,eof_deadline-time.monotonic())))
                            drain()
                        if expiry is not None and expiry.expired():
                            return interrupted("Signed launch approval expired; explicit requeue required")
                        if not output_eof:
                            return interrupted("Owned output channel did not close; explicit requeue required")
                        finished_naturally=True
                        return done(rc)
                    except subprocess.TimeoutExpired:
                        if time.monotonic() >= next_ping:
                            if observation.ping():
                                return interrupted("Operator requested cancellation; explicit requeue required")
                            next_ping = time.monotonic() + 1
            finally:
                # Cooperative mode is only the reviewed no-model, no-descendant
                # fixture. It confirms nonce receipt/EOF and true direct exit;
                # neither normal nor interrupted exit uses OS process signals.
                # Generic native provider/approval paths keep owned-group
                # authority, which must succeed rather than retry after denial.
                try:
                    if control is not None:
                        code=control.finish(observed_exit)
                        # Independent receipt pipe EOF + direct wait is not an
                        # observation of stdout. Confirm its actual drain/EOF
                        # separately before recording a completed fixture stop.
                        eof_deadline=time.monotonic()+.5
                        while not output_eof and time.monotonic()<eof_deadline:
                            drain()
                            if not output_eof:time.sleep(.02)
                        if not output_eof:
                            raise CleanupUncertain("Synthetic worker stdout EOF unconfirmed; reconcile retained attempt")
                        scope="synthetic_cooperative"
                    elif expiry is not None:
                        ok=expiry.close(proc)
                        try:
                            expected=_wait_child(proc,5)
                            owned_lifecycle.reap_exit(proc,expected,5)
                        except (OSError,ValueError,subprocess.TimeoutExpired) as exc:
                            raise CleanupUncertain("Signed owned group stop unconfirmed; reconcile retained attempt") from exc
                        if not ok or type(proc.returncode) is not int:
                            raise CleanupUncertain("Signed owned group stop unconfirmed (%s); reconcile retained attempt" %
                                    (expiry.refusal or "direct_exit_unconfirmed"))
                        code=proc.returncode;scope="owned_group_signal"
                    elif finished_naturally:
                        # Natural exit + EOF: a direct-child lifecycle receipt
                        # only. Do not signal a numerical group merely because
                        # the already-exited leader is still unreaped.
                        code=owned_lifecycle.reap_exit(proc,observed_exit,5);scope="direct_child_eof"
                        if code!=observed_exit:
                            raise CleanupUncertain("Direct worker exit changed; reconcile retained attempt")
                    else:
                        adapter.cancel(proc,_stop_group)
                        code=proc.returncode;scope="owned_group_signal"
                    if type(code) is not int:
                        raise CleanupUncertain("Owned worker exit unavailable; reconcile retained attempt")
                    observation.stopped(code,scope=scope)
                except BaseException as exc:
                    # Don't finish/commit an attempt whose cleanup or receipt
                    # write is not established, even if interrupted during cleanup.
                    try:observation.uncertain()
                    except Exception:pass # no invented exit even if evidence storage failed
                    if isinstance(exc,CleanupUncertain):raise
                    raise CleanupUncertain("Owned worker cleanup unconfirmed; reconcile retained attempt") from exc
                finally:proc.stdout.close()


def _prepare(db_path, mission_id, project_root, worktree_root, codex_bin,
             allow_execute, timeout, lease_seconds):
    if allow_execute is not True:
        raise PermissionError("Explicit local execution authorization is required")
    if os.name != "posix":
        raise RunnerError("The supervised runner requires macOS or Linux")
    if type(timeout) not in (int,float) or not 0 < timeout <= 86400 or not math.isfinite(timeout):
        raise RunnerError("Invalid run timeout")
    if type(lease_seconds) is not int or not 2 <= lease_seconds <= 86400:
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
        registered = conn.execute("SELECT path,scope_token FROM projects WHERE id=?", (project,)).fetchone()
        if not registered or not registered["path"] or Path(registered["path"]).resolve() != repo:
            raise RunnerError("Mission is not registered to this repository")
        scope=(project,registered["scope_token"])
        _require_launch_scope(conn,mission_id,scope,repo)
        pinned = _sha(mission.pin_base(conn, mission_id, _head(repo)))
        if _git(repo, "rev-parse", "--verify", pinned + "^{commit}").decode("ascii") != pinned:
            raise RunnerError("Mission base no longer exists in the registered repository")
    return exe, repo, root, pinned, scope


def _require_launch_scope(conn,mid,scope,repo):
    # Creation-time registration digest protects even reuse of the same
    # project ID *and* path. A historical unbound mission must not silently
    # acquire authority to send its old task to an account.
    try:
        pid,token=scope
        row=conn.execute("SELECT path,scope_token FROM projects WHERE id=?",(pid,)).fetchone()
        if (row is None or row["scope_token"]!=token or not row["path"] or
                Path(row["path"]).resolve()!=repo or
                not mission._attestation_binding_current(conn,mid,pid,token)):
            raise ValueError("registration_changed")
    except (OSError,ValueError):
        raise LeaseLost("Mission registration changed or unverified; explicit current-project review required") from None


def run_next(db_path, mission_id, owner, *, project_root, worktree_root,
             allow_execute=False, timeout=1800, lease_seconds=60, codex_bin="codex",
             cancel_event=None, exact_task_id=None,
             expected_previous_attempt=mission._UNSPECIFIED_ATTEMPT,
             claim_hook=None, dispatcher_renew=None, dispatcher_deadline=None, dispatcher_before_spawn=None,
             dispatcher_max_output_bytes=None, cooperative_fixture=None):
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
    if dispatcher_renew is not None and (not callable(dispatcher_renew) or claim_hook is None):
        raise RunnerError("Dispatcher renewal requires an exact bound claim")
    if dispatcher_max_output_bytes is not None and (dispatcher_before_spawn is None or
        type(dispatcher_max_output_bytes) is not int or not 1<=dispatcher_max_output_bytes<=16*1024*1024):
        raise RunnerError("Approved stdout limit requires a bounded policy callback")
    if dispatcher_before_spawn is not None and (dispatcher_renew is None or not callable(dispatcher_before_spawn)):
        raise RunnerError("Pre-spawn policy requires a bound dispatcher")
    if dispatcher_deadline is not None and (dispatcher_renew is None or
                                             type(dispatcher_deadline) not in (int,float) or
                                             not math.isfinite(dispatcher_deadline)):
        raise RunnerError("Dispatcher deadline requires a bound renewal callback")
    if exact_task_id is not None and expected_previous_attempt is mission._UNSPECIFIED_ATTEMPT:
        raise RunnerError("Exact task requires a reviewed prior attempt")
    if cooperative_fixture is not None:
        if (type(cooperative_fixture) is not owned_lifecycle.FixtureAuthority or claim_hook is not None
                or dispatcher_renew is not None or dispatcher_deadline is not None
                or dispatcher_before_spawn is not None or exact_task_id is not None):
            raise RunnerError("Cooperative control is available only for the built-in synthetic fixture")
        try:cooperative_fixture.scope(db_path,project_root,worktree_root,str(Path(codex_bin).resolve()))
        except (OSError,owned_lifecycle.LifecycleError) as exc:raise RunnerError(str(exc)) from None
    if cancel_event is not None and cancel_event.is_set():
        return None
    exe, repo, root, pinned, scope = _prepare(db_path, mission_id, project_root, worktree_root,
                                       codex_bin, allow_execute, timeout, lease_seconds)
    with contextlib.closing(core.connect(os.fspath(db_path))) as conn:
        if cancel_event is not None and cancel_event.is_set():
            return None
        _require_launch_scope(conn,mission_id,scope,repo)
        if exact_task_id is None and claim_hook is None:
            job = mission.claim_next(conn, mission_id, owner, lease_seconds=lease_seconds)
        else:
            job = mission.claim_next(conn, mission_id, owner, lease_seconds=lease_seconds,
                                     task_id=exact_task_id,
                                     expected_previous_attempt=expected_previous_attempt,
                                     claim_hook=claim_hook)
        if not job:
            return None
        tid, aid, token = job["id"], job["attempt_id"], job["lease_token"]
        name = _name(mission_id, tid, aid)
        tree = root / name
        def scope_guard():
            _require_launch_scope(conn,mission_id,scope,repo)
        def renew():
            scope_guard()
            _renew(conn, job, lease_seconds)
            if dispatcher_renew is not None:
                # Trusted local callback, never supplied by a browser/request.
                # It may raise LeaseLost or RunCancelled; _invoke then stops
                # its owned process group before returning.
                dispatcher_renew(conn, job)
        try:
            renew()
            profile=providers.validate_profile(job.get("provider_profile"))
            try: adapter=providers.adapter_for(profile)
            except ValueError as exc:raise RunnerError(str(exc)) from exc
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
            prompt += "\nLocal HQ task role: "+profile["role"]+" (does not grant tools or permissions).\n"
            # Supply bounded handoff metadata, not foreign source or raw logs.
            from agenthq import planner
            receipts = planner.dependency_receipts(conn,aid)
            if receipts:
                prompt += "\nVerified external prerequisites (not merged or fetched):\n"
                for receipt in receipts:
                    prompt += "Project %d task %d exact checkpoint %s\n" % (receipt["parent_project_id"], receipt["parent_task_id"], receipt["sha"])
            previous = job.get("previous_checkpoint")
            if previous:
                failed = conn.execute("SELECT results_json FROM mission_evidence WHERE attempt_id=? AND passed=0",
                                      (previous["attempt_id"],)).fetchone()
                if failed:
                    import json
                    results = json.loads(failed[0])
                    prompt += "\nPrevious attempt failed acceptance check %d. Repair in this worktree; independent proof is required.\n" % len(results)
            from agenthq.workspace_context import prompt_fragment
            try:
                prompt += prompt_fragment(conn, tid)
            except ValueError:
                raise RunnerError("Approved context packet unavailable or no longer matches the pinned base") from None
            renew()
            _check_cancel(cancel_event)
            try:
                remaining = timeout if dispatcher_deadline is None else min(timeout, max(0, dispatcher_deadline-time.monotonic()))
                status, message, metadata = _invoke(exe, tree, prompt, renew, remaining, min(5, lease_seconds/4),
                                          cancel_event, run_monitor.Observation(conn, job),adapter, profile,
                                          base if job.get("previous_checkpoint") else None,
                                          before_spawn=dispatcher_before_spawn,max_output_bytes=dispatcher_max_output_bytes,
                                          cooperative_fixture=cooperative_fixture,
                                          allow_execute=allow_execute,scope_guard=scope_guard)
                renew()
                try:providers.record_run(conn,job,profile,metadata)
                except ValueError as exc:raise LeaseLost("Provider observation fence lost") from exc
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
