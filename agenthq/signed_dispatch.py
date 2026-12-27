"""Opt-in local exact-snapshot dispatch guard for a first native Codex attempt.

Only trusted local coordinator calls this. It never starts a subprocess other
than bounded Git metadata inspection via the existing helpers, never makes a
provider call and never provides a remote worker or host/egress sandbox. An
actual runner must use the claim and pre-spawn hooks; merely constructing the
guard or passing a HMAC is not enforcement.
"""
import copy
import hashlib
import hmac
import os
from pathlib import Path
import sqlite3
import stat
import sys
import time

from . import (durable_jobs, mission, project_picker, rule_resolver, runner, runtime_manifest,
               workspace_context, workspace_snapshot)


_EXPECTED = ["codex", "exec", "--sandbox", "workspace-write", "--ephemeral", "--json", "-"]
_MAX_EXECUTABLE = 512 * 1024 * 1024


class GuardError(runner.RunnerError):
    """Fixed local guard reason; do not emit source text or paths in errors."""


def _need(ok, reason):
    if not ok:
        raise GuardError(reason)


def _digest(value):
    return hashlib.sha256(runtime_manifest.canonical(value)).hexdigest()


def _canonical(value):
    try:
        p = Path(value)
        _need(p.is_absolute() and p.resolve(strict=True) == p, "noncanonical_guard_path")
        return p
    except (OSError, RuntimeError, TypeError, ValueError):
        raise GuardError("noncanonical_guard_path") from None


def _stat_key(st):
    return (st.st_dev, st.st_ino, st.st_mode, st.st_nlink, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def _identity(path, kind):
    try:
        st = path.lstat()
        allowed = stat.S_ISDIR(st.st_mode) if kind == "directory" else stat.S_ISREG(st.st_mode) and st.st_nlink == 1
        _need(allowed and not path.is_symlink() and path.resolve(strict=True) == path, "guard_path_changed")
        # Directory contents can legitimately change when attempt worktree is made.
        return [str(path), st.st_dev, st.st_ino] if kind == "directory" else [str(path), *_stat_key(st)]
    except (OSError, RuntimeError):
        raise GuardError("guard_path_changed") from None


def _inside(path, parent):
    return path == parent or parent in path.parents


def _toolchain(executable):
    """Hash the actual local executable, including its canonical path/identity.

    This is not a fingerprint of all dynamic libraries, env, dependencies or an
    attestation of the process that will open it. Local trusted-toolchain only.
    """
    try:
        before = _identity(executable, "file")
        _need(os.access(str(executable), os.X_OK), "guard_executable_unavailable")
        deadline = time.monotonic() + 15
        digest = hashlib.sha256()
        with os.fdopen(os.open(str(executable), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as handle:
            st = os.fstat(handle.fileno())
            _need(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and 0 < st.st_size <= _MAX_EXECUTABLE
                  and [str(executable), *_stat_key(st)] == before, "guard_executable_changed")
            count = 0
            while True:
                _need(time.monotonic() < deadline, "guard_executable_timeout")
                chunk = handle.read(65536)
                if not chunk:
                    break
                count += len(chunk)
                _need(count <= st.st_size, "guard_executable_changed")
                digest.update(chunk)
            _need(count == st.st_size and _stat_key(os.fstat(handle.fileno())) == _stat_key(st)
                  and _identity(executable, "file") == before, "guard_executable_changed")
        return _digest(["agenthq-local-executable/1", before, digest.hexdigest()])
    except GuardError:
        raise
    except (OSError, RuntimeError):
        raise GuardError("guard_executable_unavailable") from None


class SignedGuard:
    """Private in-memory coordinator guard; cannot be rehydrated after a crash.

    A caller must explicitly approve the exact plan, retain the guard instance
    and envelope only in trusted coordinator memory, bind the C job and consume
    the one-use approval within the same native claim transaction, then call
    before_spawn with the actual runner argv/worktree/limits immediately before
    the one eligible spawn. The root runner still owns its process and consent.
    """
    def __init__(self, *, project_id, scope_token, mission_id, task_id, snapshot_archive,
                 expected_snapshot_digest, executable, worktree_root, worker_id,
                 authority, timeout_seconds, max_output_bytes):
        _need(type(authority) is runtime_manifest.LocalAuthority, "invalid_local_authority")
        _need(os.name == "posix", "local_posix_only")
        self._project_id, self._scope = project_id, scope_token
        self._mission_id, self._task_id = mission_id, task_id
        self._archive = _canonical(snapshot_archive)
        self._snapshot_digest = expected_snapshot_digest
        self._exe = _canonical(executable)
        self._tree_root = _canonical(worktree_root)
        self._worker = worker_id
        self._authority = authority
        self._limits = dict(timeout_seconds=timeout_seconds, max_output_bytes=max_output_bytes, max_actions=1)
        self._process = (os.getpid(), os.geteuid())
        # This is an opaque local process/authority label, NOT an actual enrolled
        # worker public key, token, remote identity or credential.
        self._worker_key = _digest(["agenthq-local-worker-label/1", authority.key_id,
                                    worker_id, list(self._process)])
        self._plan = None
        self._binding = None
        self._reviewed_rules = None  # only the dedicated factory can opt into scoped authority
        self._live_envelope = None
        self._spawn_checked = False
        self._receipt = None

    @property
    def plan(self):
        return copy.deepcopy(self._plan)

    @property
    def plan_digest(self):
        return runtime_manifest.plan_digest(self._plan)

    @property
    def pre_spawn_receipt(self):
        return copy.deepcopy(self._receipt)

    def authenticated_dispatch_org(self, conn, project_id, scope_token, job, worker_id):
        """Return the AUTHENTICATED accounting namespace before any reservation.

        Local-only signed guards have no team claim. Never substitute a caller
        supplied organization for a missing, revoked or ineligible binding.
        """
        if self._reviewed_rules is None:
            return None
        _need(conn.in_transaction and (project_id, scope_token, job["mission_id"], job["task_id"], worker_id)
              == (self._project_id, self._scope, self._mission_id, self._task_id, self._worker),
              "scoped_dispatch_target_changed")
        credential, org_id, binding_id = self._reviewed_rules
        try:
            principal, _ = rule_resolver._check(conn, credential, org_id, project_id, scope_token,
                                                self._plan, binding_id, "issued", rule_resolver._clock(None))
            return principal["org_id"]
        except (ValueError, OSError, RuntimeError, sqlite3.Error):
            raise GuardError("scoped_rule_binding_unavailable") from None

    def _runtime_id(self, roots, arc):
        return "local-" + _digest(["agenthq-native-guard/1",sys.platform,list(self._process),roots,arc])

    def _eligible(self, conn, bound=None):
        _need(self._process == (os.getpid(), os.geteuid()), "local_worker_process_changed")
        t = mission.get_task(conn, self._task_id)
        _need(t["project_id"] == self._project_id and t["mission_id"] == self._mission_id,
              "task_scope_changed")
        _need(not t["depends_on"] and t["attempt_count"] == (1 if bound is not None else 0)
              and t["current_attempt_id"] == bound and t["status"] == ("running" if bound else "queued"),
              "only_first_independent_attempt")
        profile = t["provider_profile"]
        _need(profile["provider"] == "codex" and not profile["model"] and not profile["effort"],
              "only_default_codex_profile")
        # C's spec covers task text/profile/checks and dependency receipts, but
        # not separately editable approved context packet binding/prompts yet.
        _need(conn.execute("SELECT 1 FROM workspace_task_context WHERE task_id=?",(self._task_id,)).fetchone() is None,
              "context_packet_not_supported")

    def _observe(self, conn, spec):
        _need(spec["expected_previous_attempt_id"] == 0 and spec["project_id"] == self._project_id
              and spec["mission_id"] == self._mission_id and spec["task_id"] == self._task_id,
              "job_spec_changed")
        row = project_picker.require_scope(conn, self._project_id, self._scope)
        repo = workspace_context.repo(row)
        roots = _identity(self._tree_root, "directory")
        arc = _identity(self._archive, "file")
        _need(not _inside(self._tree_root, repo) and not _inside(repo, self._tree_root)
              and not _inside(self._exe, repo) and not _inside(self._exe, self._tree_root)
              and not _inside(self._archive, repo) and not _inside(self._archive, self._tree_root),
              "guard_paths_not_isolated")
        manifest = workspace_snapshot.verify_for_project(conn, self._project_id, self._scope,
                        str(self._archive), expected_digest=self._snapshot_digest,
                        expected_commit_sha=spec["base_sha"])
        _need(_identity(self._archive,"file") == arc and _identity(self._tree_root,"directory") == roots,
              "guard_path_changed")
        _need(manifest["image_digest"] is None, "declared_image_not_native_runtime")
        # B's source digest and runtime path identity are independently observed;
        # no signed-envelope fields are used as authoritative inputs.
        runtime_id = self._runtime_id(roots,arc)
        plan = runtime_manifest.build_plan(conn, project_id=self._project_id,
                    scope_token=self._scope,commit_sha=spec["base_sha"],
                    spec_digest=durable_jobs.spec_digest(spec),snapshot_manifest_digest=manifest["manifest_digest"],
                    worker_id=self._worker,worker_key_id=self._worker_key,runtime_id=runtime_id,
                    toolchain_id=_toolchain(self._exe),
                    actions=[dict(kind="codex-start",cwd=".",path=None,argv=list(_EXPECTED))],
                    capabilities=["provider.codex"],limits=self._limits)
        _need(plan["repo"]["tree_oid"] == manifest["tree_oid"], "snapshot_tree_mismatch")
        return plan, manifest

    def _queued(self, conn):
        self._eligible(conn)
        return self._observe(conn, durable_jobs.build_spec(conn,self._project_id,self._scope,
                                                          self._mission_id,self._task_id))

    def approve(self, conn, reviewed_digest, *, actor, allow_approve=False, ttl_seconds=300):
        try:
            plan, _ = self._queued(conn)
            return runtime_manifest.approve(conn,plan,reviewed_digest,authority=self._authority,
                                           actor=actor,allow_approve=allow_approve,ttl_seconds=ttl_seconds)
        except GuardError:
            raise
        except runtime_manifest.ManifestError as exc:
            raise GuardError(str(exc)) from None
        except (ValueError, OSError, RuntimeError, sqlite3.Error):
            raise GuardError("current_job_snapshot_or_runtime_unavailable") from None

    def _bound(self, conn, claim, native_task):
        _need(conn.in_transaction, "queue_transaction_required")
        _need(type(claim) is dict and type(native_task) is dict, "invalid_native_binding")
        _need({"id","reviewed_digest","worker_id","generation","lease_token"} <= set(claim)
              and {"task_id","attempt_id","owner","lease_token"} <= set(native_task), "invalid_native_binding")
        aid = native_task["attempt_id"]
        _need(native_task["task_id"] == self._task_id and native_task["owner"] == self._worker
              and claim["worker_id"] == self._worker, "foreign_native_binding")
        self._eligible(conn, aid)
        # Use the C fence, not independently invented lease/clock/digest math.
        row = durable_jobs._leased(conn,claim["id"],self._project_id,self._scope,claim["reviewed_digest"],
                    self._worker,claim["generation"],claim["lease_token"], durable_jobs._clock(conn))
        _need(row["state"] == "dispatched" and row["attempt_id"] == aid and row["task_id"] == self._task_id
              and row["effect_at"] is not None and row["cancel_requested_at"] is None, "native_job_not_fenced")
        actual = mission._leased(conn,self._task_id,native_task["lease_token"])
        _need(actual is not None and actual["id"] == aid, "native_attempt_lease_lost")
        spec = durable_jobs._fresh(conn,row,bound=aid)
        return spec, (row["id"],row["generation"],aid)

    def consume_in_transaction(self, conn, envelope, claim, native_task):
        """After C dispatch+bind, within the native claim's one write transaction."""
        try:
            _need(not self._spawn_checked, "local_spawn_already_reserved")
            spec, binding = self._bound(conn,claim,native_task)
            plan, _ = self._observe(conn,spec)
            # Slow snapshot/metadata/executable validation may exceed a lease.
            _need(self._bound(conn,claim,native_task)[1] == binding, "native_attempt_lease_lost")
            if self._reviewed_rules is not None:
                credential, org_id, binding_id = self._reviewed_rules
                receipt = rule_resolver.consume_binding_in_transaction(
                    conn, credential, org_id, self._project_id, self._scope, plan, binding_id,
                    envelope, authority=self._authority)
            else:
                receipt = runtime_manifest.verify_and_consume(conn,envelope,plan,authority=self._authority,
                                                              in_transaction=True)
            self._binding = (*binding,envelope["nonce"])
            return receipt
        except GuardError:
            raise
        except runtime_manifest.ManifestError as exc:
            raise GuardError(str(exc)) from None
        except (ValueError, OSError, RuntimeError, sqlite3.Error):
            raise GuardError("native_claim_scope_or_evidence_changed") from None

    def before_spawn(self, conn, envelope, claim, native_task, argv, tree, timeout_seconds, max_output_bytes):
        """Revalidate exact executable, args, current job/lease/snapshot and actual tree.

        This reserves only one in-memory launch callback after durable consume;
        the existing C one-way dispatch fence must already be committed. Runner
        must independently enforce actual limits, own the process and refuse
        all side effects on exception. No additional spawn/resume on this guard.
        """
        _need(not self._spawn_checked and self._binding is not None, "local_spawn_not_reserved_or_already_used")
        _need(not conn.in_transaction, "unexpected_transaction")
        _need(type(envelope) is dict, "invalid_envelope")
        _need(type(argv) is list and argv == [str(self._exe),*_EXPECTED[1:]], "actual_argv_changed")
        _need(type(timeout_seconds) is int and 0 < timeout_seconds <= self._limits["timeout_seconds"]
              and type(max_output_bytes) is int and max_output_bytes == self._limits["max_output_bytes"],
              "actual_runtime_limits_changed")
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                spec, binding = self._bound(conn,claim,native_task)
                _need((*binding,envelope.get("nonce")) == self._binding, "native_claim_binding_changed")
                plan, manifest = self._observe(conn,spec)
                name=runner._name(self._mission_id,self._task_id,binding[2])
                worktree = _canonical(tree)
                _need(worktree == self._tree_root / name, "actual_worktree_changed")
                repo=Path(plan["repo"]["path"])
                a=mission.get_attempt(conn,binding[2])
                _need(a["checkpoint_sha"] == spec["base_sha"] and a["worktree"] == str(worktree),
                      "native_checkpoint_changed")
                owned_identity=_identity(worktree,"directory")
                runner._tree_ok(repo,worktree,name)
                observation = workspace_snapshot.verify_checkout(str(worktree),manifest,
                                  expected_digest=self._snapshot_digest,expected_scope_token=self._scope,
                                  expected_commit_sha=spec["base_sha"],expected_root_identity=tuple(owned_identity[1:]))
                _need(observation.get("source_tree_verified") is True, "actual_snapshot_tree_unverified")
                _need(self._bound(conn,claim,native_task)[1] == binding, "native_attempt_lease_lost")
                # Re-observe executable after tree verification. Local OS still
                # trusts its operator; this is not an fd-bound exec or sandbox.
                _need(_toolchain(self._exe) == plan["toolchain_id"], "guard_executable_changed")
                _need(self._runtime_id(_identity(self._tree_root,"directory"),_identity(self._archive,"file")) ==
                      plan["runtime_id"], "guard_path_changed")
                if self._reviewed_rules is not None:
                    receipt = self._revalidate_rules(conn, envelope, plan)
                else:
                    receipt=runtime_manifest.revalidate_consumed(conn,envelope,plan,authority=self._authority,
                                                                 in_transaction=True)
                _need(self._bound(conn,claim,native_task)[1] == binding, "native_attempt_lease_lost")
                _need(_identity(worktree,"directory") == owned_identity, "actual_worktree_changed")
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
        except GuardError:
            raise
        except runtime_manifest.ManifestError as exc:
            raise GuardError(str(exc)) from None
        except (ValueError, OSError, RuntimeError, sqlite3.Error):
            raise GuardError("native_spawn_scope_or_evidence_changed") from None
        self._spawn_checked=True
        self._receipt=dict(schema=1,state="pre_spawn_checked",plan_digest=receipt["plan_digest"],
                           source_tree_verified=True,executed=False,os_sandbox=False,runtime="local_native_only",
                           expires_at=receipt.get("expires_at", envelope["expires_at"]))
        if self._reviewed_rules is not None:
            self._live_envelope = copy.deepcopy(envelope)
            self._receipt["scoped_rules_checked"] = True
        return self._receipt["expires_at"]

    def _revalidate_rules(self, conn, envelope, plan):
        credential, org_id, binding_id = self._reviewed_rules
        return rule_resolver.revalidate_binding_in_transaction(
            conn, credential, org_id, self._project_id, self._scope, plan, binding_id,
            envelope, authority=self._authority)

    def check_live(self, conn):
        """Cheap stop check on owned-process renewals; never authorizes a spawn.

        Scope/cancellation of the native C/mission lease remains the runner's
        separate responsibility. Project source is expected to change while
        the editor works; no repeated expensive snapshot verification here.
        """
        _need(self._spawn_checked and self._binding is not None and
              self._process == (os.getpid(),os.geteuid()), "local_spawn_not_reserved_or_already_used")
        try:
            if self._reviewed_rules is not None:
                # Exact role, policy, profile, repository HEAD and both authorities.
                # Only guarded launches pay the cost of rechecking current guidance.
                _need(not conn.in_transaction, "unexpected_transaction")
                conn.execute("BEGIN")
                try:
                    current = self._revalidate_rules(conn, self._live_envelope, self._plan)
                    _need(current["expires_at"] == self._receipt["expires_at"],
                          "local_approval_no_longer_active")
                    return current["expires_at"]
                finally:
                    conn.rollback()
            status=runtime_manifest.status(conn,self._binding[3])
            _need(status["state"] == "consumed" and status["expires_at"] == self._receipt["expires_at"] and
                  hmac.compare_digest(status["plan_digest"],self._receipt["plan_digest"]), "local_approval_no_longer_active")
            return status["expires_at"]
        except GuardError:
            raise
        except (ValueError,OSError,RuntimeError,sqlite3.Error):
            raise GuardError("local_approval_no_longer_active") from None


def prepare_guard(conn, *, project_id, scope_token, mission_id, task_id, snapshot_archive,
                  expected_snapshot_digest, executable, worktree_root, worker_id, authority,
                  timeout_seconds, max_output_bytes):
    """Construct from trusted sources; neither claim, approve, nor run anything.

    A newly created guard has no authority until approve() returns an issued
    envelope from a separately authenticated exact human decision. The caller
    must persist the queue spec separately, use the same local in-memory guard
    and authority for claim/spawn, and never reconstruct from an envelope alone.
    """
    try:
        _need(not conn.in_transaction, "unexpected_transaction")
        runtime_manifest.migrate(conn)
        durable_jobs.migrate(conn)
        g=SignedGuard(project_id=project_id,scope_token=scope_token,mission_id=mission_id,task_id=task_id,
                      snapshot_archive=snapshot_archive,expected_snapshot_digest=expected_snapshot_digest,
                      executable=executable,worktree_root=worktree_root,worker_id=worker_id,authority=authority,
                      timeout_seconds=timeout_seconds,max_output_bytes=max_output_bytes)
        g._plan,_=g._queued(conn)
        return g
    except GuardError:
        raise
    except runtime_manifest.ManifestError as exc:
        raise GuardError(str(exc)) from None
    except (ValueError,OSError,RuntimeError,sqlite3.Error):
        raise GuardError("current_job_snapshot_or_runtime_unavailable") from None



def prepare_rule_guard(conn, *, credential, org_id, binding_id, **native_options):
    """Prepare a scoped guard only for an already reviewed, eligible binding.

    Pass the resulting guard and a matching native envelope to run_job. The
    legacy unscoped factory is never called as recovery from an access failure.
    Authentication is checked before reading the target repository's contents.
    """
    try:
        _need(not conn.in_transaction, "unexpected_transaction")
        project_id = native_options["project_id"]
        scope_token = native_options["scope_token"]
        with rule_resolver._read(conn):
            principal = rule_resolver._auth(conn, credential, org_id, "job.dispatch",
                pid=project_id, token=scope_token, now=rule_resolver._clock(None))
            rule_resolver._binding(conn, principal, project_id, binding_id, "issued", rule_resolver._clock(None))
        guard = prepare_guard(conn, **native_options)
        with rule_resolver._read(conn):
            rule_resolver._check(conn, credential, org_id, project_id, scope_token,
                                 guard.plan, binding_id, "issued", rule_resolver._clock(None))
        guard._reviewed_rules = (credential, org_id, binding_id)
        return guard
    except GuardError:
        raise
    except (ValueError, KeyError, OSError, RuntimeError, sqlite3.Error):
        raise GuardError("scoped_rule_binding_unavailable") from None
