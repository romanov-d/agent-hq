"""Local owner-reviewed references and one-shot secret delivery. No ambient keys.

This trusted coordinator API is NOT an HTTP/MCP endpoint or worker auth API.
Only the narrowly approved child process receives a resolved value. Database,
metadata, receipts and exceptions contain neither secret bytes nor argv.
"""
import ctypes
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from . import runner

MARKER = 'secret-registry/1'
TABLES = frozenset(('secret_references', 'secret_grants', 'secret_clock'))
SLOTS = frozenset(('OPENAI_API_KEY', 'ANTHROPIC_API_KEY', 'GITHUB_TOKEN'))
MAX_TTL = 300
MAX_TIMEOUT = 300
MAX_SECRET_BYTES = 16384
# Explicitly fictional, one permitted value for the tested local fixture. No
# real credential delivery is admitted by this version.
SYNTHETIC_FIXTURE_VALUE = b'fixture-secret-not-a-real-credential-2026'
MAX_EXECUTABLE_BYTES = 512 * 1024**2
_HEX = re.compile(r'[0-9a-f]{64}\Z')
_SCOPE = re.compile(r'[0-9a-f]{32}\Z')
_SERVICE = b'org.agenthq.scoped-secrets.v1'
_KEYCHAIN_LOCK = threading.Lock()


class SecretError(Exception):
    """Fixed safe reason only. Never include a backend error or command."""


def _need(test, code):
    if not test:
        raise SecretError(code)


def _hex(value):
    _need(type(value) is str and _HEX.fullmatch(value), 'invalid_identifier')
    return value


def _sha(value):
    raw = json.dumps(value, separators=(',', ':'), sort_keys=True, ensure_ascii=True).encode('ascii')
    return hashlib.sha256(raw).hexdigest()


def _eq(a, b):
    return type(a) is str and type(b) is str and hmac.compare_digest(a, b)


def _integer(value, low, high):
    _need(type(value) is int and low <= value <= high, 'invalid_number')
    return value


def _owner(value):
    _need(value is True, 'explicit_owner_approval_required')


def _slot(value):
    _need(type(value) is str and value in SLOTS, 'secret_slot_not_allowed')
    return value


def _store(conn):
    try:
        raw = next(r[2] for r in conn.execute('PRAGMA database_list') if r[1] == 'main')
        p = Path(raw)
        _need(raw and p.is_absolute() and not p.is_symlink(), 'durable_store_required')
        p = p.resolve(strict=True)
        st = p.stat()
        _need(stat.S_ISREG(st.st_mode) and st.st_nlink == 1, 'durable_store_required')
        return _sha(['agenthq/secrets/workspace/1', str(p), st.st_dev, st.st_ino])
    except (OSError, ValueError, RuntimeError, StopIteration):
        raise SecretError('durable_store_required') from None


def _project(conn, project_id, scope):
    _integer(project_id, 1, 2**63-1)
    _need(type(scope) is str and _SCOPE.fullmatch(scope), 'invalid_project_scope')
    marker = conn.execute("SELECT value FROM meta WHERE key='project-scope/1'").fetchone()
    _need(marker is not None and marker[0] == '1', 'project_scope_required')
    row = conn.execute('SELECT scope_token FROM projects WHERE id=?', (project_id,)).fetchone()
    _need(row is not None and _eq(row[0], scope), 'project_scope_changed')


def _ready(conn):
    marker = conn.execute('SELECT value FROM meta WHERE key=?', (MARKER,)).fetchone()
    present = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")} & TABLES
    _need((marker is None and not present) or (marker is not None and marker[0] == '1' and present == TABLES),
          'secret_registry_schema_invalid')
    return marker is not None


@contextmanager
def _write(conn):
    _need(not conn.in_transaction, 'unexpected_transaction')
    conn.execute('BEGIN IMMEDIATE')
    try:
        yield
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def migrate(conn):
    if _ready(conn):
        return
    with _write(conn):
        if _ready(conn):
            return
        conn.execute('''CREATE TABLE secret_references (
            reference_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, project_id INTEGER NOT NULL,
            scope_token TEXT NOT NULL, backend_id TEXT NOT NULL, slot TEXT NOT NULL,
            state TEXT NOT NULL CHECK(state IN ('active','revoked')), created_at INTEGER NOT NULL,
            revoked_at INTEGER)''')
        conn.execute('''CREATE TABLE secret_grants (
            grant_id TEXT PRIMARY KEY, reference_id TEXT NOT NULL REFERENCES secret_references(reference_id),
            worker_id TEXT NOT NULL, action_digest TEXT NOT NULL, review_digest TEXT NOT NULL,
            issued_at INTEGER NOT NULL, expires_at INTEGER NOT NULL,
            state TEXT NOT NULL CHECK(state IN ('issued','consumed','revoked')),
            consumed_at INTEGER, revoked_at INTEGER)''')
        conn.execute('CREATE TABLE secret_clock (singleton INTEGER PRIMARY KEY CHECK(singleton=1), floor INTEGER NOT NULL)')
        conn.execute('INSERT INTO secret_clock VALUES(1,0)')
        conn.execute('INSERT INTO meta(key,value) VALUES (?,?)', (MARKER, '1'))


def _clock(conn):
    current = _integer(int(time.time()), 0, 2**63-MAX_TTL-1)
    floor = conn.execute('SELECT floor FROM secret_clock WHERE singleton=1').fetchone()
    _need(floor is not None and type(floor[0]) is int and current >= floor[0], 'secret_clock_rollback')
    conn.execute('UPDATE secret_clock SET floor=? WHERE singleton=1', (current,))
    return current


def _observe_clock(conn):
    # Persist a forward observation even if subsequent authorization/expiry
    # checks fail. A clock rollback cannot resurrect an observed expired grant.
    with _write(conn):
        return _clock(conn)


def _revocation_time(conn):
    # A bad wall clock may block issuing/delivery, but never block revocation.
    row = conn.execute('SELECT floor FROM secret_clock WHERE singleton=1').fetchone()
    _need(row is not None, 'secret_registry_schema_invalid')
    now = max(int(time.time()), row[0])
    conn.execute('UPDATE secret_clock SET floor=? WHERE singleton=1', (now,))
    return now


def _backend_id(backend):
    # Backend is a trusted coordinator dependency, never chosen by an agent,
    # project config, browser or request. No filesystem path/secret in metadata.
    try:
        return _hex(backend.binding_id())
    except Exception:
        raise SecretError('secret_backend_unavailable') from None


def register_reference(conn, *, project_id, scope_token, slot, backend, allow_owner=False):
    """Create a fresh, empty opaque reference. Bytes are provisioned out of band."""
    _owner(allow_owner)
    slot = _slot(slot)
    migrate(conn)
    with _write(conn):
        _project(conn, project_id, scope_token)
        binding = _backend_id(backend)
        reference = secrets.token_hex(32)
        conn.execute('INSERT INTO secret_references VALUES(?,?,?,?,?,?,\'active\',?,NULL)',
                     (reference, _store(conn), project_id, scope_token, binding, slot, _clock(conn)))
    # Required account name for explicit, out-of-band provisioning in the
    # dedicated backend; an opaque ID, NOT an authentication capability.
    return reference


def _reference(conn, reference_id, project_id, scope_token, backend):
    _hex(reference_id)
    _project(conn, project_id, scope_token)
    row = conn.execute('''SELECT workspace_id,project_id,scope_token,backend_id,slot,state
        FROM secret_references WHERE reference_id=?''', (reference_id,)).fetchone()
    _need(row is not None and row[5] == 'active' and row[1] == project_id and _eq(row[2], scope_token)
          and _eq(row[0], _store(conn)) and _eq(row[3], _backend_id(backend)), 'secret_reference_not_authorized')
    return _slot(row[4]), row[0], row[3]


def _exec_stat(st):
    return (st.st_dev,st.st_ino,st.st_mode,st.st_nlink,st.st_size,st.st_mtime_ns,st.st_ctime_ns)


def _executable_identity(program):
    """Hash the actual canonical regular executable, not just mutable stat metadata."""
    try:
        _need(os.name=='posix' and hasattr(os,'O_NOFOLLOW'), 'approved_process_unavailable')
        st=program.lstat()
        _need(program.resolve(strict=True)==program and stat.S_ISREG(st.st_mode) and st.st_nlink==1
              and not st.st_mode & (stat.S_IWGRP|stat.S_IWOTH) and os.access(str(program),os.X_OK)
              and 0<st.st_size<=MAX_EXECUTABLE_BYTES, 'approved_process_unavailable')
        deadline=time.monotonic()+15
        digest=hashlib.sha256()
        with os.fdopen(os.open(str(program),os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),'rb') as handle:
            _need(_exec_stat(os.fstat(handle.fileno()))==_exec_stat(st), 'secret_action_changed')
            count=0
            while True:
                _need(time.monotonic()<deadline,'approved_process_hash_timeout')
                chunk=handle.read(65536)
                if not chunk:break
                count+=len(chunk)
                _need(count<=st.st_size,'secret_action_changed')
                digest.update(chunk)
            _need(count==st.st_size and _exec_stat(os.fstat(handle.fileno()))==_exec_stat(st)
                  and _exec_stat(program.lstat())==_exec_stat(st),'secret_action_changed')
        return [*_exec_stat(st),digest.hexdigest()]
    except SecretError:
        raise
    except (OSError,RuntimeError,ValueError,TypeError):
        raise SecretError('approved_process_unavailable') from None


def _action(argv, cwd, timeout):
    """Exact local *synthetic* recipe, never a generic credential-bearing command.

    Only the current trusted Python executable with isolated, no-site, no-cache
    inline reviewed code. No mutable external script, shell or other executable
    is accepted. Even this does not attest dynamic libraries or called code;
    launch is limited to the known dummy value and explicitly synthetic backend.
    """
    _integer(timeout, 1, MAX_TIMEOUT)
    _need(type(argv) in (tuple,list) and 1<=len(argv)<=64 and
          all(type(a) is str and len(a.encode('utf-8','surrogatepass'))<=8192 and '\0' not in a for a in argv),
          'invalid_approved_command')
    try:
        program=Path(argv[0]);directory=Path(cwd)
        _need(program.is_absolute() and directory.is_absolute(),'absolute_process_paths_required')
        _need(program.resolve(strict=True)==program and directory.resolve(strict=True)==directory,
              'approved_process_unavailable')
        _need(program==Path(sys.executable).resolve(strict=True) and list(argv[1:5])==['-I','-S','-B','-c']
              and len(argv)>=6 and bool(argv[5]),'unsupported_synthetic_action')
        root=directory.lstat()
        _need(stat.S_ISDIR(root.st_mode),'approved_process_unavailable')
        identity=_executable_identity(program)
        command=[str(program),*argv[1:]]
        digest=_sha(['agenthq/secret-synthetic-action/2',command,str(directory),identity,
                     root.st_dev,root.st_ino,timeout])
        return digest,command,str(directory)
    except SecretError:
        raise
    except (OSError,RuntimeError,ValueError,TypeError):
        raise SecretError('approved_process_unavailable') from None

def action_digest(argv, cwd, timeout=30):
    return _action(argv, cwd, timeout)[0]


def _review(conn, reference_id, project_id, scope_token, worker_id, action, backend, ttl):
    _hex(worker_id)
    _hex(action)
    _integer(ttl, 1, MAX_TTL)
    slot, workspace, binding = _reference(conn, reference_id, project_id, scope_token, backend)
    return _sha(['agenthq/secret-grant/1', workspace, project_id, scope_token, reference_id,
                 binding, worker_id, action, slot, ttl])


def review_grant(conn, *, reference_id, project_id, scope_token, worker_id, action, backend, ttl=60):
    """Concurrency guard only, not consent; trusted owner reviews actual child action."""
    _need(_ready(conn), 'secret_registry_not_migrated')
    return _review(conn, reference_id, project_id, scope_token, worker_id, action, backend, ttl)


def approve_grant(conn, *, reference_id, project_id, scope_token, worker_id, action, backend,
                  reviewed_digest, ttl=60, allow_owner=False):
    _owner(allow_owner)
    _need(_ready(conn), 'secret_registry_not_migrated')
    with _write(conn):
        review = _review(conn, reference_id, project_id, scope_token, worker_id, action, backend, ttl)
        _need(_eq(_hex(reviewed_digest), review), 'secret_review_changed')
        issued = _clock(conn)
        grant = secrets.token_hex(32)
        conn.execute('''INSERT INTO secret_grants VALUES(?,?,?,?,?,?,?,'issued',NULL,NULL)''',
                     (grant, reference_id, worker_id, action, review, issued, issued+ttl))
    return grant


def _grant(conn, grant, project_id, scope, worker, action, backend, expected, observed=None):
    _hex(grant)
    _hex(worker)
    _hex(action)
    row = conn.execute('''SELECT reference_id,worker_id,action_digest,issued_at,expires_at,state
        FROM secret_grants WHERE grant_id=?''', (grant,)).fetchone()
    _need(row is not None and row[5] == expected and _eq(row[1], worker) and _eq(row[2], action),
          'secret_grant_not_authorized')
    now = _clock(conn) if observed is None else observed
    _need(row[3] <= now < row[4], 'secret_grant_expired')
    slot, _, _ = _reference(conn, row[0], project_id, scope, backend)
    return row[0], slot, now


def revoke_grant(conn, grant_id, *, allow_owner=False):
    _owner(allow_owner)
    _need(_ready(conn), 'secret_registry_not_migrated')
    with _write(conn):
        return conn.execute("UPDATE secret_grants SET state='revoked',revoked_at=? WHERE grant_id=? AND state!='revoked'",
                            (_revocation_time(conn), _hex(grant_id))).rowcount == 1


def revoke_reference(conn, reference_id, *, allow_owner=False):
    _owner(allow_owner)
    _need(_ready(conn), 'secret_registry_not_migrated')
    with _write(conn):
        rid = _hex(reference_id)
        now = _revocation_time(conn)
        count = conn.execute("UPDATE secret_references SET state='revoked',revoked_at=? WHERE reference_id=? AND state='active'",
                             (now, rid)).rowcount
        conn.execute("UPDATE secret_grants SET state='revoked',revoked_at=? WHERE reference_id=? AND state!='revoked'", (now, rid))
        # Revokes HQ delivery only. The actual provider credential is rotated
        # by its owner outside HQ; no implied upstream revocation.
        return count == 1


def metadata(conn, *, project_id, scope_token):
    """Safe display/export summary: no IDs, paths, key fingerprints, values or argv."""
    _project(conn, project_id, scope_token)
    if not _ready(conn):
        return []
    workspace = _store(conn)
    return [{'slot': r[0], 'state': 'registered' if r[1] == 'active' and _eq(r[2], workspace) else 'revoked-or-stale',
             'value': '••••••••'} for r in conn.execute('''SELECT slot,state,workspace_id FROM secret_references
        WHERE project_id=? AND scope_token=? ORDER BY created_at,reference_id''', (project_id, scope_token))
            if r[0] in SLOTS]


def quarantine_after_restore_in_transaction(conn):
    """In caller's restore transaction, revoke every inherited reference and grant."""
    _need(conn.in_transaction, 'restore_transaction_required')
    if not _ready(conn):
        return 0
    # A clock rollback must not stop revocation. No new grant is issued here.
    now = _revocation_time(conn)
    grants = conn.execute("UPDATE secret_grants SET state='revoked',revoked_at=? WHERE state!='revoked'", (now,)).rowcount
    refs = conn.execute("UPDATE secret_references SET state='revoked',revoked_at=? WHERE state='active'", (now,)).rowcount
    return grants + refs


def launch_approved(conn, *, grant_id, project_id, scope_token, worker_id, argv, cwd, backend, timeout=30,
                    allow_synthetic=False):
    """One-shot delivery of the single known dummy value, never a real credential.

    Caller must be a trusted local synthetic fixture and explicitly authorize
    this recipe. Native/backend production delivery is currently blocked before
    any backend read; an actual confined runtime and independent adapter test
    are needed first. No remote, agent, web or arbitrary executable access.
    """
    _need(allow_synthetic is True,'production_secret_delivery_blocked')
    _need(not isinstance(backend,DisposableMacKeychain) and getattr(backend,'synthetic_fixture',False) is True,
          'synthetic_backend_required')
    # Never allow Popen.wait/poll to reap the direct leader before group signals.
    _need(os.name=='posix' and all(hasattr(os,k) for k in ('waitid','P_PID','WNOWAIT','WEXITED','WNOHANG','killpg')),
          'owned_process_group_unavailable')
    _need(_ready(conn),'secret_registry_not_migrated')
    action,_,_=_action(argv,cwd,timeout)
    observed=_observe_clock(conn)
    with _write(conn):
        _,_,now=_grant(conn,grant_id,project_id,scope_token,worker_id,action,backend,'issued',observed)
        rowcount=conn.execute("UPDATE secret_grants SET state='consumed',consumed_at=? WHERE grant_id=? AND state='issued'",
                              (now,grant_id)).rowcount
        _need(rowcount==1,'secret_grant_not_authorized')
    child=None; env=None; value=None; decoded=None
    try:
        with _write(conn):
            rid,slot,_=_grant(conn,grant_id,project_id,scope_token,worker_id,action,backend,'consumed')
            try:
                value=backend._read_for_child(rid)
                _need(type(value) is bytes and 0<len(value)<=MAX_SECRET_BYTES and b'\0' not in value,
                      'secret_backend_read_failed')
                decoded=value.decode('utf-8','strict')
            except Exception:
                raise SecretError('secret_backend_read_failed') from None
            _need(hmac.compare_digest(value,SYNTHETIC_FIXTURE_VALUE),'only_known_synthetic_value_allowed')
            _grant(conn,grant_id,project_id,scope_token,worker_id,action,backend,'consumed')
            verified,command,directory=_action(argv,cwd,timeout)
            _need(_eq(verified,action),'secret_action_changed')
            # Hashing the executable may consume the review window. Check
            # immediately after that bounded observation, not just beforehand.
            _grant(conn,grant_id,project_id,scope_token,worker_id,action,backend,'consumed')
            env={'PATH':os.defpath,slot:decoded}
            try:
                started=time.monotonic()
                child=subprocess.Popen(command,cwd=directory,env=env,shell=False,
                    stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                    close_fds=True,start_new_session=True)
            except Exception:
                raise SecretError('secret_process_start_failed') from None
            finally:
                env.clear();value=None;decoded=None
        # Observe exit but NEVER reap the leader before cleanup. On failure,
        # timeout, success or interruption, the finally owns the same group.
        try:
            rc=runner._wait_child(child,max(0,timeout-(time.monotonic()-started)))
            return {'state':'exited','exit_code':rc}
        except subprocess.TimeoutExpired:
            return {'state':'timeout','exit_code':None}
    finally:
        if env is not None:env.clear()
        value=None;decoded=None
        if child is not None:
            # Retain the owned unreaped leader to avoid signalling reused PID/
            # group. The shared helper signals group TERM/KILL then reaps it.
            # No guarantee about descendants that escaped their process group.
            try:
                _need(child.returncode is None,'secret_process_group_cleanup_unconfirmed')
                runner._stop_group(child)
                _need(child.returncode is not None,'secret_process_group_cleanup_unconfirmed')
            except (OSError,RuntimeError,ValueError,subprocess.SubprocessError,SecretError):
                raise SecretError('secret_process_group_cleanup_unconfirmed') from None


class DisposableMacKeychain:
    """Read-only explicit native adapter for an *isolated temporary* Keychain.

    No create/delete, unlock, default, login or list operations; no implicit search.
    The path and native UI suppression are mandated. No plaintext fallback.
    An administrator must prepare a genuinely disposable backend separately.
    """
    def __init__(self, path):
        _need(sys.platform == 'darwin', 'secret_backend_unavailable')
        self._path = Path(path)
        self._binding = self._inspect()

    def _inspect(self):
        try:
            raw = self._path
            _need(raw.is_absolute() and raw.name == 'agenthq-test.keychain-db' and not raw.is_symlink(),
                  'isolated_keychain_required')
            parent = raw.parent
            _need(not parent.is_symlink() and parent.name.startswith('agenthq-secret-fixture-') and
                  parent.resolve(strict=True).parent == Path(tempfile.gettempdir()).resolve(strict=True),
                  'isolated_keychain_required')
            st = raw.lstat()
            dst = parent.lstat()
            _need(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_uid == os.getuid() and
                  st.st_mode & 0o077 == 0 and stat.S_ISDIR(dst.st_mode) and dst.st_uid == os.getuid() and
                  dst.st_mode & 0o077 == 0, 'isolated_keychain_required')
            return _sha(['agenthq/disposable-macos-keychain/1', str(raw.resolve(strict=True)), st.st_dev, st.st_ino])
        except (OSError, RuntimeError, ValueError):
            raise SecretError('isolated_keychain_required') from None

    def binding_id(self):
        _need(_eq(self._inspect(), self._binding), 'secret_backend_changed')
        return self._binding

    @staticmethod
    def _libraries():
        security = ctypes.CDLL('/System/Library/Frameworks/Security.framework/Security')
        cf = ctypes.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
        void, u32, boolean, status = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_ubyte, ctypes.c_int32
        functions = (
            (security.SecKeychainOpen, [ctypes.c_char_p, ctypes.POINTER(void)], status),
            (security.SecKeychainFindGenericPassword, [void, u32, ctypes.c_char_p, u32, ctypes.c_char_p,
                ctypes.POINTER(u32), ctypes.POINTER(void), void], status),
            (security.SecKeychainItemFreeContent, [void, void], status),
            (security.SecKeychainGetUserInteractionAllowed, [ctypes.POINTER(boolean)], status),
            (security.SecKeychainSetUserInteractionAllowed, [boolean], status),
            (cf.CFRelease, [void], None),
        )
        for func, args, rest in functions:
            func.argtypes, func.restype = args, rest
        return security, cf

    def _read_for_child(self, reference_id):
        self.binding_id()
        account = _hex(reference_id).encode('ascii')
        # Process-local Security.framework user-interaction suppression is
        # mandatory, restored in finally. No GUI prompt or unlocking fallback.
        with _KEYCHAIN_LOCK:
            try:
                security, cf = self._libraries()
                keychain, data = ctypes.c_void_p(), ctypes.c_void_p()
                length, previous = ctypes.c_uint32(), ctypes.c_ubyte()
                _need(security.SecKeychainGetUserInteractionAllowed(ctypes.byref(previous)) == 0,
                      'secret_backend_read_failed')
                # Even a failed suppression call may leave interaction state
                # uncertain. Once a mutation is attempted, always restore the
                # observed prior state; do not open any handle on denial.
                try:
                    _need(security.SecKeychainSetUserInteractionAllowed(0) == 0, 'secret_backend_read_failed')
                    _need(security.SecKeychainOpen(os.fsencode(str(self._path)), ctypes.byref(keychain)) == 0 and keychain.value,
                          'secret_backend_read_failed')
                    # Never NULL keychainOrArray: that would search default keychains.
                    result = security.SecKeychainFindGenericPassword(keychain, len(_SERVICE), _SERVICE,
                             len(account), account, ctypes.byref(length), ctypes.byref(data), None)
                    _need(result == 0 and data.value and 0 < length.value <= MAX_SECRET_BYTES,
                          'secret_backend_read_failed')
                    self.binding_id()
                    return ctypes.string_at(data, length.value)
                finally:
                    try:
                        # Do not return a value when native buffer release is
                        # unconfirmed. Still release the owned keychain handle
                        # and restore interaction, even if a preceding cleanup
                        # step raises. Never retry/prompt/search another store.
                        try:
                            if data.value:
                                _need(security.SecKeychainItemFreeContent(None, data) == 0,
                                      'secret_backend_read_failed')
                        finally:
                            if keychain.value:
                                cf.CFRelease(keychain)
                    finally:
                        _need(security.SecKeychainSetUserInteractionAllowed(previous.value) == 0,
                              'secret_backend_read_failed')
            except Exception:
                raise SecretError('secret_backend_read_failed') from None
