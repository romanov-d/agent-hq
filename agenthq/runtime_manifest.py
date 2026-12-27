"""Local, exact-plan approval receipts with durable one-use fencing.

This is not a worker authentication protocol, an execution or a sandbox API.
The trusted coordinator supplies current queue/snapshot/worker observations and
an authenticated local human decision. Secrets never enter the manifest.
"""
from contextlib import contextmanager
import hashlib
import hmac
import json
from pathlib import Path
import re
import secrets
import stat
import time

from . import project_picker, providers, review_git, runner, workspace_context

SCHEMA = 1
MARKER = "runtime-manifest/1"
SCHEME = "local-hmac-sha256/1"
MAX_JSON = 65536
MAX_TTL = 3600
_HEX = re.compile(r"[a-f0-9]{64}\Z")
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z")
_SNAPSHOT_PATH = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*(?:/[A-Za-z0-9_][A-Za-z0-9_.-]*)*\Z")
_CAPABILITIES = {
    "git-status": "snapshot.read", "git-diff-stat": "snapshot.read",
    "blob-read": "snapshot.read", "proof": "proof.run", "codex-start": "provider.codex",
}


class ManifestError(ValueError):
    """Fixed reason codes; never copy rejected input into a diagnostic."""


def _need(test, reason):
    if not test:
        raise ManifestError(reason)


def _fields(value, names):
    _need(type(value) is dict and set(value) == set(names.split()), "invalid_fields")


def _hex(value):
    _need(type(value) is str and _HEX.fullmatch(value), "invalid_digest")
    return value


def _identity(value):
    _need(type(value) is str and _ID.fullmatch(value), "invalid_identity")
    return value


def _oid(value):
    _need(type(value) is str and review_git.SHA.fullmatch(value), "invalid_git_oid")
    return value


def _bounded_int(value, low, high):
    _need(type(value) is int and low <= value <= high, "invalid_number")
    return value


def canonical(value):
    try:
        raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                         allow_nan=False).encode("ascii")
    except (TypeError, ValueError, UnicodeError, RecursionError, OverflowError):
        raise ManifestError("invalid_json") from None
    _need(len(raw) <= MAX_JSON, "manifest_too_large")
    return raw


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def load(raw):
    """Bound ingress, reject duplicate keys / unsupported JSON numbers."""
    _need(type(raw) is bytes and 0 < len(raw) <= MAX_JSON, "invalid_json_size")

    def pairs(items):
        obj = dict(items)
        _need(len(items) == len(obj), "duplicate_json_key")
        return obj

    def invalid(_value):
        raise ManifestError("invalid_json_number")

    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=pairs, parse_float=invalid,
                          parse_constant=invalid)
    except ManifestError:
        raise
    except (TypeError, ValueError, UnicodeError, RecursionError, OverflowError):
        raise ManifestError("invalid_json") from None


class LocalAuthority:
    """HMAC local coordinator key. Never give it to workers or the dashboard.

    Key generation, storage and local human authentication belong to the trusted
    caller. No default, hidden persistence or fallback key. This shared-secret
    scheme cannot establish off-host authenticity or non-repudiation.
    """
    __slots__ = ("__key", "key_id")

    def __init__(self, key):
        _need(type(key) is bytes and len(key) == 32, "invalid_authority_key")
        self.__key = key
        self.key_id = hmac.new(key, b"agenthq/runtime-manifest/key-id/1", hashlib.sha256).hexdigest()

    def _sign(self, body):
        return hmac.new(self.__key, b"agenthq/runtime-manifest/envelope/1\0" + canonical(body),
                        hashlib.sha256).hexdigest()


def _clock(now):
    # The optional override is for a trusted test/service clock only, not request data.
    return _bounded_int(int(time.time()) if now is None else now, 0, 2**63 - MAX_TTL - 1)


def _relative(value):
    _need(type(value) is str and len(value) <= 512 and _SNAPSHOT_PATH.fullmatch(value)
          and not runner._secret_path(value.encode("ascii"))
          and all(p not in (".", "..") and p.casefold() != ".git" for p in value.split("/")),
          "invalid_snapshot_path")
    try:
        workspace_context.path_value(value)
    except ValueError:
        raise ManifestError("invalid_snapshot_path") from None
    return value


def _proof_argv(args):
    """Only a syntax subset of proof._checks, not a substitute for its runtime checks."""
    if args == ["git", "diff", "--check"]:
        return
    if args[:2] == ["node", "--test"]:
        # Explicit paths only for a reviewed manifest; proof checks actual tracked files.
        paths = args[2:]
        _need(bool(paths) and len(paths) == len(set(paths)), "unsupported_argv")
        for p in paths:
            _relative(p)
            _need(Path(p).suffix in (".js", ".cjs", ".mjs"), "unsupported_argv")
        return
    _need(args[:3] in (["python3", "-m", "unittest"], ["python", "-m", "unittest"]),
          "unsupported_argv")
    tail = args[3:]
    if not tail:
        return
    if tail[0] != "discover":
        _need(any(x != "-v" for x in tail) and all(x == "-v" or
              re.fullmatch(r"tests?(?:\.[A-Za-z_][A-Za-z0-9_]*)+", x) for x in tail), "unsupported_argv")
        return
    rest = list(tail[1:])
    if rest and not rest[0].startswith("-"):
        rest.insert(0, "-s")
    seen = set()
    while rest:
        flag = rest.pop(0)
        _need(flag in ("-v", "-s", "-p") and flag not in seen, "unsupported_argv")
        seen.add(flag)
        if flag == "-v":
            continue
        _need(bool(rest), "unsupported_argv")
        value = rest.pop(0)
        if flag == "-s":
            _need(value == "." or re.fullmatch(r"[A-Za-z0-9_]+(/[A-Za-z0-9_]+)*", value),
                  "unsupported_argv")
        else:
            _need(re.fullmatch(r"[A-Za-z0-9_*.]+\.py", value), "unsupported_argv")


def _codex_argv(args):
    # Exact canonical form from the native adapter. Symbolic executable name is
    # resolved by the trusted toolchain, not by the requesting worker.
    start = ["codex", "exec", "--sandbox", "workspace-write", "--ephemeral", "--json"]
    _need(args[:len(start)] == start and args[-1:] == ["-"], "unsupported_argv")
    flags = args[len(start):-1]
    p = {}
    if flags[:1] == ["--model"]:
        _need(len(flags) >= 2, "unsupported_argv")
        p["model"] = flags[1]
        flags = flags[2:]
    if flags[:1] == ["--effort"]:
        _need(len(flags) == 2, "unsupported_argv")
        p["effort"] = flags[1]
        flags = flags[2:]
    _need(not flags and all(p.values()), "unsupported_argv")
    try:
        providers.validate_profile(p)
    except ValueError:
        raise ManifestError("unsupported_argv") from None


def _action(action):
    _fields(action, "kind cwd path argv")
    kind = action["kind"]
    _need(type(kind) is str and kind in _CAPABILITIES, "unsupported_action")
    # Work from the snapshot root only; no host paths, search roots or nested repo.
    _need(action["cwd"] == ".", "unsupported_cwd")
    args = action["argv"]
    _need(type(args) is list and len(args) <= 16 and
          all(type(x) is str and 0 < len(x) <= 128 and x.isascii() and x.isprintable() for x in args),
          "invalid_argv")
    if kind == "blob-read":
        _relative(action["path"])
        _need(not args, "unsupported_argv")
    else:
        _need(action["path"] is None, "unexpected_path")
        if kind == "git-status":
            _need(args in (["git", "status", "--short"], ["git", "status", "--short", "--branch"]),
                  "unsupported_argv")
        elif kind == "git-diff-stat":
            _need(args == ["git", "diff", "--no-ext-diff", "--no-textconv", "--stat"], "unsupported_argv")
        elif kind == "proof":
            _proof_argv(args)
        else:
            _codex_argv(args)
    return dict(kind=kind, cwd=".", path=action["path"], argv=list(args),
                argv_sha256=_sha(canonical(args)))


def _constraints(actions, capabilities, limits):
    _need(type(actions) is list and 1 <= len(actions) <= 16, "invalid_actions")
    result = [_action(action) for action in actions]
    _need(len({canonical(a) for a in result}) == len(result), "duplicate_action")
    _need(type(capabilities) is list and all(type(x) is str for x in capabilities)
          and len(capabilities) == len(set(capabilities)) and set(capabilities) ==
          {_CAPABILITIES[a["kind"]] for a in result}, "capability_mismatch")
    _fields(limits, "timeout_seconds max_output_bytes max_actions")
    _bounded_int(limits["timeout_seconds"], 1, 3600)
    _bounded_int(limits["max_output_bytes"], 1, 16 * 1024 * 1024)
    _bounded_int(limits["max_actions"], len(result), 16)
    # One approval is for this exact ordered plan, not extra unused actions/budget.
    _need(limits["max_actions"] == len(result), "action_limit_mismatch")
    return result, sorted(capabilities), dict(limits)


def _repository(conn, project_id, scope_token, commit_sha):
    try:
        row = project_picker.require_scope(conn, project_id, scope_token)
        root = workspace_context.repo(row)
        # Git metadata only. Pinned object, not mutable HEAD/working-tree files.
        sha = review_git.commit(root, _oid(commit_sha))
        tree = _oid(review_git.git(root, "rev-parse", "--verify", sha + "^{tree}").decode("ascii").strip())
        st = root.stat()
        return dict(path=str(root), device=st.st_dev, inode=st.st_ino, commit_sha=sha, tree_oid=tree)
    except (ValueError, OSError, RuntimeError, UnicodeError):
        raise ManifestError("repository_scope_unavailable") from None


def _store_identity(conn):
    """Bind fresh-path restores to a different authority context without exposing DB path."""
    try:
        raw = next(row[2] for row in conn.execute("PRAGMA database_list") if row[1] == "main")
        _need(type(raw) is str and raw and Path(raw).is_absolute(), "durable_store_required")
        p = Path(raw).resolve(strict=True)
        st = p.stat()
        _need(stat.S_ISREG(st.st_mode) and st.st_nlink == 1, "durable_store_required")
        return _sha(canonical(["agenthq/runtime-manifest/store/1", str(p), st.st_dev, st.st_ino]))
    except ManifestError:
        raise
    except (OSError, RuntimeError, StopIteration, ValueError):
        raise ManifestError("durable_store_required") from None


def build_plan(conn, *, project_id, scope_token, commit_sha, spec_digest, snapshot_manifest_digest,
               worker_id, worker_key_id, runtime_id, toolchain_id, actions, capabilities, limits):
    """Trusted coordinator derives an exact plan from current observations.

    spec_digest/snapshot_manifest_digest and worker/runtime/toolchain IDs are
    supplied from the trusted queue, independently validated snapshot, and
    enrolled runtime (not request or stored-envelope claims). This module binds
    them but does not independently authenticate the worker or materialization.
    """
    _bounded_int(project_id, 1, 2**63-1)
    _need(type(scope_token) is str and re.fullmatch(r"[a-f0-9]{32}", scope_token), "invalid_scope")
    specs = _constraints(actions, capabilities, limits)
    repo = _repository(conn, project_id, scope_token, commit_sha)
    # A blob action cannot choose an absent/symlinked tracked object, even if an
    # operator typed a matching path. This reads Git metadata, not content.
    paths = [a["path"] for a in specs[0] if a["kind"] == "blob-read"]
    paths.extend(p for a in specs[0] if a["kind"] == "proof" and a["argv"][:2] == ["node", "--test"]
                 for p in a["argv"][2:])
    if paths:
        try:
            records = review_git.trees(Path(repo["path"]), repo["commit_sha"])
            _need(all(p in records and records[p][:2] in (("100644", "blob"), ("100755", "blob"))
                      for p in paths), "unavailable_blob")
        except ManifestError:
            raise
        except (ValueError, OSError, RuntimeError):
            raise ManifestError("unavailable_blob") from None
    return dict(schema=SCHEMA, project_id=project_id, scope_sha256=_sha(scope_token.encode("ascii")),
                store_sha256=_store_identity(conn),
                repo=repo, spec_digest=_hex(spec_digest), snapshot_manifest_digest=_hex(snapshot_manifest_digest),
                worker_id=_identity(worker_id), worker_key_id=_hex(worker_key_id),
                runtime_id=_identity(runtime_id), toolchain_id=_hex(toolchain_id), actions=specs[0],
                capabilities=specs[1], limits=specs[2])


def _current_plan(conn, plan):
    _fields(plan, "schema project_id scope_sha256 store_sha256 repo spec_digest snapshot_manifest_digest worker_id worker_key_id runtime_id toolchain_id actions capabilities limits")
    _need(type(plan["schema"]) is int and plan["schema"] == SCHEMA, "unsupported_schema")
    _fields(plan["repo"], "path device inode commit_sha tree_oid")
    _need(hmac.compare_digest(_hex(plan["store_sha256"]), _store_identity(conn)), "store_changed")
    pid = _bounded_int(plan["project_id"], 1, 2**63-1)
    row = conn.execute("SELECT scope_token FROM projects WHERE id=?", (pid,)).fetchone()
    _need(row is not None and type(row[0]) is str and
          hmac.compare_digest(_sha(row[0].encode("ascii")), _hex(plan["scope_sha256"])), "scope_changed")
    _need(type(plan["actions"]) is list and 1 <= len(plan["actions"]) <= 16, "invalid_actions")
    actions = []
    for a in plan["actions"]:
        _fields(a, "kind cwd path argv argv_sha256")
        actions.append({k: v for k, v in a.items() if k != "argv_sha256"})
    rebuilt = build_plan(conn, project_id=pid, scope_token=row[0], commit_sha=plan["repo"]["commit_sha"],
                         spec_digest=plan["spec_digest"], snapshot_manifest_digest=plan["snapshot_manifest_digest"],
                         worker_id=plan["worker_id"], worker_key_id=plan["worker_key_id"],
                         runtime_id=plan["runtime_id"], toolchain_id=plan["toolchain_id"], actions=actions,
                         capabilities=plan["capabilities"], limits=plan["limits"])
    _need(hmac.compare_digest(canonical(rebuilt), canonical(plan)), "plan_changed")
    return rebuilt


def plan_digest(plan):
    return _sha(b"agenthq/runtime-manifest/plan/1\0" + canonical(plan))


def migrate(conn):
    """Additive isolated tables. Prepare before a caller-owned queue transaction."""
    if conn.execute("SELECT 1 FROM meta WHERE key=?", (MARKER,)).fetchone():
        return
    with _write(conn, False):
        if conn.execute("SELECT 1 FROM meta WHERE key=?", (MARKER,)).fetchone():
            return
        conn.execute("""CREATE TABLE runtime_manifest_approvals (
            nonce TEXT PRIMARY KEY, envelope_digest TEXT NOT NULL, plan_digest TEXT NOT NULL,
            authority_key_id TEXT NOT NULL, worker_key_id TEXT NOT NULL,
            project_id INTEGER NOT NULL, issued_at INTEGER NOT NULL, expires_at INTEGER NOT NULL,
            state TEXT NOT NULL CHECK(state IN ('issued','consumed','cancelled','revoked')),
            updated_at INTEGER NOT NULL, changed_by TEXT NOT NULL, consumed_at INTEGER)""")
        conn.execute("""CREATE TABLE runtime_manifest_key_revocations (
            kind TEXT NOT NULL CHECK(kind IN ('authority','worker')), key_id TEXT NOT NULL,
            revoked_at INTEGER NOT NULL, actor TEXT NOT NULL, PRIMARY KEY(kind,key_id))""")
        conn.execute("INSERT INTO meta(key,value) VALUES(?, '1')", (MARKER,))


@contextmanager
def _write(conn, in_transaction):
    if in_transaction is True:
        # SQLite doesn't expose whether BEGIN was IMMEDIATE. Caller must hold a
        # write transaction on the very same queue connection, not a deferred read.
        _need(conn.in_transaction, "queue_transaction_required")
        yield
        return
    _need(in_transaction is False and not conn.in_transaction, "unexpected_transaction")
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def _ready(conn, in_transaction):
    if in_transaction is True:
        _need(conn.execute("SELECT 1 FROM meta WHERE key=?", (MARKER,)).fetchone(), "manifest_store_not_migrated")
    else:
        migrate(conn)


def _key_check(conn, authority_key_id, worker_key_id):
    row = conn.execute("""SELECT 1 FROM runtime_manifest_key_revocations
        WHERE (kind='authority' AND key_id=?) OR (kind='worker' AND key_id=?)""",
                       (authority_key_id, worker_key_id)).fetchone()
    _need(row is None, "key_revoked")


def approve(conn, plan, reviewed_digest, *, authority, actor, ttl_seconds=300, allow_approve=False,
            now=None):
    """Issue only after a separately authenticated operator agrees to exact plan.

    `actor`, `allow_approve`, and `authority` must originate in the trusted local
    coordinator; the reviewed digest is just a concurrency guard, not consent.
    """
    _need(allow_approve is True, "explicit_approval_required")
    _need(type(authority) is LocalAuthority, "invalid_authority")
    actor = _identity(actor)
    ttl = _bounded_int(ttl_seconds, 1, MAX_TTL)
    _ready(conn, False)
    with _write(conn, False):
        current = _current_plan(conn, plan)
        pd = plan_digest(current)
        _need(hmac.compare_digest(pd, _hex(reviewed_digest)), "review_digest_mismatch")
        _key_check(conn, authority.key_id, current["worker_key_id"])
        issued = _clock(now)
        body = dict(schema=SCHEMA, scheme=SCHEME, authority_key_id=authority.key_id, actor=actor,
                    nonce=secrets.token_hex(32), issued_at=issued, expires_at=issued+ttl,
                    plan_digest=pd, plan=current)
        envelope = dict(body, signature=authority._sign(body))
        conn.execute("""INSERT INTO runtime_manifest_approvals VALUES(?,?,?,?,?,?,?,?,'issued',?,?,NULL)""",
                     (body["nonce"], _sha(canonical(envelope)), pd, authority.key_id,
                      current["worker_key_id"], current["project_id"], issued, issued+ttl, issued, actor))
    return envelope


def _verify(conn, envelope, expected_plan, authority, required_state, now):
    _need(type(authority) is LocalAuthority, "invalid_authority")
    _fields(envelope, "schema scheme authority_key_id actor nonce issued_at expires_at plan_digest plan signature")
    _need(type(envelope["schema"]) is int and envelope["schema"] == SCHEMA and envelope["scheme"] == SCHEME,
          "unsupported_schema")
    _need(hmac.compare_digest(_hex(envelope["authority_key_id"]), authority.key_id), "authority_changed")
    _identity(envelope["actor"])
    nonce = _hex(envelope["nonce"])
    body = {k:v for k,v in envelope.items() if k != "signature"}
    _need(hmac.compare_digest(_hex(envelope["signature"]), authority._sign(body)), "bad_signature")
    issued = _bounded_int(envelope["issued_at"], 0, 2**63-MAX_TTL-1)
    expiry = _bounded_int(envelope["expires_at"], issued+1, issued+MAX_TTL)
    clock_override = now
    now = _clock(clock_override)
    _need(issued <= now < expiry, "approval_expired_or_future")
    row = conn.execute("""SELECT envelope_digest,plan_digest,state,authority_key_id,worker_key_id
        FROM runtime_manifest_approvals WHERE nonce=?""", (nonce,)).fetchone()
    _need(row is not None, "unknown_approval")
    _need(hmac.compare_digest(row[0], _sha(canonical(envelope))), "stored_envelope_mismatch")
    _need(row[2] == required_state, "approval_not_" + required_state)
    _key_check(conn, row[3], row[4])
    # Current inputs are independently observed by caller. Do not copy the
    # envelope's plan into expected_plan or rely on its claimed digest alone.
    current = _current_plan(conn, expected_plan)
    expected = plan_digest(current)
    _need(hmac.compare_digest(_hex(envelope["plan_digest"]), expected) and
          hmac.compare_digest(row[1], expected) and
          hmac.compare_digest(canonical(envelope["plan"]), canonical(current)), "plan_changed")
    # Re-check real time after possibly slow Git metadata operations.
    now = _clock(clock_override)
    _need(now < expiry, "approval_expired_or_future")
    return current, nonce, now


def verify_issued(conn, envelope, expected_plan, *, authority, in_transaction=False, now=None):
    """Observe an issued approval without consuming it or authorizing any effect.

    Metadata-only delivery/reservation is not execution. Future dispatch must
    independently rederive the plan and atomically consume with its own fence.
    Caller-owned write transaction is useful for a separate queue reservation.
    """
    _ready(conn, in_transaction)
    with _write(conn, in_transaction):
        current, nonce, _stamp = _verify(conn,envelope,expected_plan,authority,"issued",now)
    return {"schema":SCHEMA,"nonce":nonce,"plan_digest":plan_digest(current),
            "state":"issued","executed":False}


def verify_and_consume(conn, envelope, expected_plan, *, authority, in_transaction=False, now=None):
    """Exactly one durable consumption; caller can fence it with queue claim.

    No launch occurs here. A caller-owned BEGIN IMMEDIATE must commit both the
    use and its queue/effect state, or roll back both. Never retry a committed
    consumption automatically. If the effect cannot be observed, re-review.
    """
    _ready(conn, in_transaction)
    with _write(conn, in_transaction):
        current, nonce, stamp = _verify(conn, envelope, expected_plan, authority, "issued", now)
        cur = conn.execute("""UPDATE runtime_manifest_approvals SET state='consumed',updated_at=?,consumed_at=?
            WHERE nonce=? AND state='issued'""", (stamp, stamp, nonce))
        _need(cur.rowcount == 1, "approval_already_used")
    return {"schema":SCHEMA, "nonce":nonce, "plan_digest":plan_digest(current),
            "state":"consumed", "executed":False}


def revalidate_consumed(conn, envelope, expected_plan, *, authority, in_transaction=False, now=None):
    """Read consumed authorization again before controlled effect, not another grant.

    A cancellation/revocation after a committed launch requires the owning
    runner to stop its own process. This call alone cannot terminate anything.
    """
    _ready(conn, in_transaction)
    with _write(conn, in_transaction):
        current, nonce, _stamp = _verify(conn, envelope, expected_plan, authority, "consumed", now)
    return {"schema":SCHEMA, "nonce":nonce, "plan_digest":plan_digest(current),
            "state":"consumed", "executed":False}


def _end(conn, nonce, actor, state, allow_manage, now):
    _need(allow_manage is True, "explicit_management_required")
    nonce, actor = _hex(nonce), _identity(actor)
    _ready(conn, False)
    with _write(conn, False):
        cur = conn.execute("""UPDATE runtime_manifest_approvals SET state=?,updated_at=?,changed_by=?
            WHERE nonce=? AND state IN ('issued','consumed')""", (state, _clock(now), actor, nonce))
        _need(cur.rowcount == 1, "approval_not_active")
    return {"schema":SCHEMA, "nonce":nonce, "state":state, "process_stopped":False}


def cancel(conn, nonce, *, actor, allow_manage=False, now=None):
    return _end(conn, nonce, actor, "cancelled", allow_manage, now)


def revoke(conn, nonce, *, actor, allow_manage=False, now=None):
    return _end(conn, nonce, actor, "revoked", allow_manage, now)


def revoke_key(conn, kind, key_id, *, actor, allow_manage=False, now=None):
    _need(allow_manage is True, "explicit_management_required")
    _need(kind in ("authority", "worker"), "invalid_key_kind")
    key_id, actor = _hex(key_id), _identity(actor)
    _ready(conn, False)
    with _write(conn, False):
        conn.execute("""INSERT INTO runtime_manifest_key_revocations VALUES(?,?,?,?)
            ON CONFLICT(kind,key_id) DO NOTHING""", (kind, key_id, _clock(now), actor))
    return {"schema":SCHEMA, "kind":kind, "state":"revoked", "process_stopped":False}


def quarantine_after_restore_in_transaction(conn):
    """Revoke active restored authorizations in caller-owned restoration fence.

    This is trusted restore code, never a request action. Historic issuance,
    consumption time and key revocations survive. Fresh-store identity also
    prevents the restored envelope from being reused even with an old key.
    """
    _need(conn.in_transaction, "queue_transaction_required")
    _ready(conn, True)
    cur = conn.execute("""UPDATE runtime_manifest_approvals SET state='revoked', updated_at=?,
        changed_by='restore-quarantine' WHERE state IN ('issued','consumed')""", (_clock(None),))
    return cur.rowcount


def status(conn, nonce, *, now=None):
    """Trusted local lookup; a status is not proof or an execution receipt."""
    _ready(conn, False)
    row = conn.execute("""SELECT state,issued_at,expires_at,authority_key_id,worker_key_id,plan_digest,consumed_at
        FROM runtime_manifest_approvals WHERE nonce=?""", (_hex(nonce),)).fetchone()
    _need(row is not None, "unknown_approval")
    state = row[0]
    if state in ("issued", "consumed"):
        try:
            _key_check(conn,row[3],row[4])
        except ManifestError:
            state = "key_revoked"
        else:
            if not row[1] <= _clock(now) < row[2]:
                state = "expired"
    return {"schema":SCHEMA,"state":state,"recorded_state":row[0],"plan_digest":row[5],
            "issued_at":row[1],"expires_at":row[2],"consumed_at":row[6],"current_plan_validated":False,"execution":"not_attested"}
