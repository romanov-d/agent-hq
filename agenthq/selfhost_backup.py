"""Private, explicitly scoped SQLite archives for an owner-operated installation.

The manifest detects accidental corruption, not an attacker who can rewrite
both files. This is intentionally not an import format for untrusted databases,
a full OS/worktree backup, or an authentication credential export.
"""
import hashlib
import hmac
import json
import os
import re
import sqlite3
import stat
import tempfile
import time
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

from . import core, mission

FORMAT = "agent-hq-selfhost-backup@1"
DATABASE = "workspace.sqlite3"
MANIFEST = "manifest.json"
RESTORE_STATE = "selfhost_restore_state"
MAX_MANIFEST = 8192
SUPPORTED = frozenset(("1", "2", "3", core.SCHEMA_VERSION))
CHUNK = 1024 * 1024


def _need(condition, message):
    if not condition:
        raise ValueError(message)


def _absolute(path):
    _need(isinstance(path, (str, os.PathLike)) and os.path.isabs(path),
          "An explicit absolute path is required.")
    p = Path(path)
    _need(p.name not in ("", ".", ".."), "Choose a named file or directory.")
    return p.parent.resolve(strict=True) / p.name


def _regular(st):
    _need(stat.S_ISREG(st.st_mode) and st.st_nlink == 1,
          "Choose a regular file, not a symlink, device or hard link.")


@contextmanager
def _read_file(path):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    fd = os.open(str(path), flags)
    try:
        _regular(os.fstat(fd))
        with os.fdopen(fd, "rb") as f:
            fd = None
            yield f
    finally:
        if fd is not None:
            os.close(fd)


def _source_path(path):
    p = _absolute(path)
    with _read_file(p):
        pass
    # SQLite can read WAL/SHM alongside a database. Refuse linked sidecars.
    for suffix in ("-wal", "-shm", "-journal"):
        sidecar = Path(str(p) + suffix)
        try:
            _regular(sidecar.lstat())
        except FileNotFoundError:
            pass
    return p


def _bundle(path):
    p = _absolute(path)
    st = p.lstat()
    _need(stat.S_ISDIR(st.st_mode) and st.st_mode & 0o077 == 0,
          "Choose a private backup directory (0700), not a symlink.")
    _need(set(os.listdir(str(p))) == {DATABASE, MANIFEST},
          "Expected exactly the database and completed manifest; sidecars or extra files are unsafe.")
    return p


@contextmanager
def _fresh_dir(path):
    p = _absolute(path)
    # mkdir refuses pre-existing files, directories and symlinks. No replacement.
    p.mkdir(mode=0o700)
    try:
        _need(p.lstat().st_mode & 0o077 == 0, "Output directory is not private.")
        yield p
    except BaseException:
        # Only known files created by this invocation, not arbitrary directory trees.
        for name in (MANIFEST, DATABASE, DATABASE+"-wal", DATABASE+"-shm", DATABASE+"-journal"):
            try:
                (p / name).unlink()
            except (FileNotFoundError, IsADirectoryError):
                pass
        try:
            p.rmdir()
        except OSError:
            pass
        raise


def _create_file(path):
    return os.fdopen(os.open(str(path), os.O_WRONLY | os.O_CREAT |
                             os.O_EXCL | os.O_NOFOLLOW, 0o600), "wb")


def _flush(f):
    f.flush()
    os.fsync(f.fileno())


def _sync_dir(path):
    fd = os.open(str(path), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _timeout(value):
    _need(type(value) in (int, float) and 0 < value <= 3600,
          "Backup/validation timeout must be between 0 and 3600 seconds.")
    return time.monotonic() + value


def _check(conn, deadline):
    conn.set_progress_handler(lambda: int(time.monotonic() >= deadline), 2000)
    try:
        conn.execute("PRAGMA trusted_schema=OFF")
        tables = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        _need({"meta", "projects", "tasks", "entries", "sessions"} <= tables,
              "Not an Agent HQ workspace database.")
        schemas = conn.execute("SELECT value FROM meta WHERE key='schema'").fetchall()
        _need(len(schemas) == 1 and schemas[0][0] in SUPPORTED,
              "Unsupported or missing Agent HQ schema version.")
        _need([r[0] for r in conn.execute("PRAGMA integrity_check")] == ["ok"],
              "SQLite integrity check failed.")
        _need(conn.execute("PRAGMA foreign_key_check").fetchone() is None,
              "SQLite reference integrity check failed.")
        return schemas[0][0]
    finally:
        conn.set_progress_handler(None, 0)


def _hash(path, destination=None, size_limit=None, deadline=None):
    sha = hashlib.sha256()
    n = 0
    with _read_file(path) as src:
        if size_limit is not None:
            _need(os.fstat(src.fileno()).st_size == size_limit, "Backup size mismatch.")
        while True:
            if deadline is not None:
                _need(time.monotonic() < deadline, "Backup or validation deadline exceeded.")
            chunk = src.read(CHUNK)
            if not chunk:
                break
            sha.update(chunk)
            n += len(chunk)
            _need(size_limit is None or n <= size_limit, "Backup size mismatch.")
            if destination is not None:
                destination.write(chunk)
    return n, sha.hexdigest()


def _manifest(bundle):
    with _read_file(bundle / MANIFEST) as f:
        try:
            raw = f.read(MAX_MANIFEST + 1)
            _need(len(raw) <= MAX_MANIFEST, "Backup manifest too large.")
            def unique(pairs):
                result = {}
                for key, value in pairs:
                    _need(key not in result, "Invalid duplicate manifest key.")
                    result[key] = value
                return result
            data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
        except (UnicodeError, json.JSONDecodeError):
            raise ValueError("Invalid backup manifest.") from None
    _need(type(data) is dict and set(data) == {"format", "schema_version", "created_at", "database"}
          and data["format"] == FORMAT and type(data["schema_version"]) is str
          and data["schema_version"] in SUPPORTED and isinstance(data["created_at"], str)
          and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", data["created_at"]),
          "Invalid or unsupported backup manifest.")
    info = data["database"]
    _need(type(info) is dict and set(info) == {"filename", "bytes", "sha256"}
          and info["filename"] == DATABASE and type(info["bytes"]) is int and info["bytes"] > 0
          and isinstance(info["sha256"], str) and re.fullmatch(r"[a-f0-9]{64}", info["sha256"]),
          "Invalid database manifest metadata.")
    return data


def _copy_verified(bundle, manifest, dest, deadline):
    info = manifest["database"]
    with _create_file(dest) as target:
        size, digest = _hash(bundle / DATABASE, target, info["bytes"], deadline)
        _need(size == info["bytes"] and hmac.compare_digest(digest, info["sha256"]),
              "Backup checksum mismatch.")
        _flush(target)
    # A private copy is verified before it is opened as SQLite. The copied bytes
    # are exactly the bytes whose hash was checked, even if the source is altered.
    with closing(sqlite3.connect(dest.as_uri() + "?mode=ro&immutable=1", uri=True)) as conn:
        conn.execute("PRAGMA query_only=ON")
        _need(_check(conn, deadline) == manifest["schema_version"], "Database schema differs from manifest.")


def create_backup(source_db, bundle_dir, *, timeout=120):
    """Online SQLite snapshot into a new private directory; includes committed WAL."""
    deadline = _timeout(timeout)
    source = _source_path(source_db)
    try:
        with _fresh_dir(bundle_dir) as bundle:
            target_file = bundle / DATABASE
            with _create_file(target_file):
                pass
            with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, timeout=5)) as src:
                src.execute("PRAGMA query_only=ON")
                # Validate the resulting snapshot rather than trusting a
                # pre-copy version read that could race a migration.
                with closing(sqlite3.connect(target_file.as_uri() + "?mode=rw", uri=True, timeout=5)) as dest:
                    def progress(_status, _remaining, _total):
                        _need(time.monotonic() < deadline, "SQLite backup deadline exceeded.")
                    src.backup(dest, pages=128, progress=progress, sleep=0.05)
                    _need(dest.execute("PRAGMA journal_mode=DELETE").fetchone()[0].lower() == "delete",
                          "Could not produce a standalone database snapshot.")
                    schema = _check(dest, deadline)
            with _read_file(target_file) as f:
                os.fsync(f.fileno())
            size, digest = _hash(target_file, deadline=deadline)
            result = {"format": FORMAT, "schema_version": schema,
                      "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                      "database": {"filename": DATABASE, "bytes": size, "sha256": digest}}
            _need(os.listdir(str(bundle)) == [DATABASE], "SQLite backup left unexpected files.")
            # Manifest written last, so a partially created directory is never a
            # finished backup. No user/host paths or credential values in metadata.
            with _create_file(bundle / MANIFEST) as f:
                f.write((json.dumps(result, sort_keys=True, indent=2) + "\n").encode("utf-8"))
                _flush(f)
            _sync_dir(bundle)
            _sync_dir(bundle.parent)
        return result
    except sqlite3.DatabaseError:
        raise ValueError("SQLite backup or integrity check failed.") from None


def inspect_backup(bundle_dir, *, timeout=120):
    """Verify manifest, exact digest, schema and integrity in an isolated copy."""
    deadline = _timeout(timeout)
    bundle = _bundle(bundle_dir)
    manifest = _manifest(bundle)
    try:
        with tempfile.TemporaryDirectory(prefix="agenthq-verify-") as tmp:
            _copy_verified(bundle, manifest, Path(tmp) / DATABASE, deadline)
        return manifest
    except sqlite3.DatabaseError:
        raise ValueError("Backup database validation failed.") from None


def _fence_local_runtime(conn):
    """Never revive a lease, runtime authority, or enabled schedule from a copy."""
    running = conn.execute("""SELECT a.id AS attempt_id,a.task_id,t.mission_id
        FROM mission_attempts a JOIN mission_tasks t ON t.id=a.task_id
        WHERE a.status='running'""").fetchall()
    for row in running:
        mission._finish(conn, row["task_id"], row["attempt_id"], row["mission_id"],
                        "interrupted", "attempt_finished")
    # Defensive sanitization of any formerly active authority. Preserve the
    # original immutable archive, checkpoint/evidence, and events.
    conn.execute("UPDATE mission_attempts SET lease_digest=NULL,lease_expires_at=NULL")
    conn.execute("UPDATE mission_tasks SET status='interrupted' WHERE status='running'")
    # No confirmed child exit after restore: don't fabricate ended_at/exit_code.
    # Completed observations remain useful history; incomplete handle rows are
    # removed, so the restored UI cannot report a fresh live heartbeat.
    unobserved = conn.execute("DELETE FROM mission_runtime WHERE ended_at IS NULL").rowcount
    schedules = 0
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='workflow_schedules'").fetchone():
        schedules = conn.execute("UPDATE workflow_schedules SET enabled=0 WHERE enabled!=0").rowcount
    return {"interrupted_mission_attempts": len(running),
            "discarded_incomplete_runtime_handles": unobserved,
            "disabled_schedules": schedules}


def restore_backup(bundle_dir, destination_dir, *, timeout=120, revoke=None):
    """Verify archive and restore *only* into a new private directory.

    Migrate only the verified copy. Restored DB credentials (the private TLS
    service keeps authentication in a separate store) must be provisioned anew.
    A trusted extension revoke(conn) may fence additional authority within the
    caller-owned transaction; it must not commit, execute or use the network.
    """
    deadline = _timeout(timeout)
    bundle = _bundle(bundle_dir)
    manifest = _manifest(bundle)
    try:
        with _fresh_dir(destination_dir) as dest:
            target_file = dest / DATABASE
            _copy_verified(bundle, manifest, target_file, deadline)
            # Migrations are performed against this copy, never the archive/source.
            with closing(core.connect(str(target_file))) as conn:
                _need(_check(conn, deadline) == core.SCHEMA_VERSION, "Restored schema migration failed.")
                conn.execute("BEGIN IMMEDIATE")
                try:
                    fenced = _fence_local_runtime(conn)
                    # A marker without its table (or vice versa) is not
                    # a usable authority store, even if SQLite integrity is ok.
                    tables = {r[0] for r in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'")}
                    markers = {r[0]:r[1] for r in conn.execute("SELECT key,value FROM meta")}
                    if "durable-jobs/1" in markers or tables.intersection({
                            "durable_jobs", "durable_job_events", "durable_job_clock"}):
                        _need(markers.get("durable-jobs/1")=="1" and {
                            "durable_jobs", "durable_job_events", "durable_job_clock"} <= tables,
                            "Durable job schema marker or tables missing.")
                        try:
                            from . import durable_jobs
                            hook = durable_jobs.quarantine_after_restore_in_transaction
                        except (ImportError, AttributeError):
                            raise ValueError("Durable job restore fencing is unavailable in this build.") from None
                        fenced["quarantined_durable_jobs"] = hook(conn)
                    if "runtime-manifest/1" in markers or tables.intersection({
                            "runtime_manifest_approvals", "runtime_manifest_key_revocations"}):
                        _need(markers.get("runtime-manifest/1")=="1" and {
                            "runtime_manifest_approvals", "runtime_manifest_key_revocations"} <= tables,
                            "Runtime approval schema marker or tables missing.")
                        try:
                            from . import runtime_manifest
                            hook = runtime_manifest.quarantine_after_restore_in_transaction
                        except (ImportError, AttributeError):
                            raise ValueError("Runtime approval restore fencing is unavailable in this build.") from None
                        fenced["quarantined_runtime_approvals"] = hook(conn)
                    # Fixed set of additional P2 authority stores. Refuse a
                    # partial schema and invalidate restored grants before use.
                    from . import runtime_budget, notification_outbox, secret_registry, remote_worker, mobile_pairing, terminal_session
                    budget_tables={"runtime_budget_projects","runtime_budget_policies","runtime_budget_reservations","runtime_budget_receipts"}
                    if tables.intersection(budget_tables):
                        _need(budget_tables<=tables,"Runtime budget tables incomplete.")
                        fenced["quarantined_budget_reservations"]=runtime_budget.quarantine_after_restore_in_transaction(conn)
                    for marker,required,hook,key in (
                        ("notification-outbox/1",{"notification_subscriptions","notification_deliveries","notification_events","notification_clock"},notification_outbox.quarantine_after_restore_in_transaction,"quarantined_notification_subscriptions"),
                        ("secret-registry/1",{"secret_references","secret_grants","secret_clock"},secret_registry.quarantine_after_restore_in_transaction,"quarantined_secret_references_and_grants"),
                        ("remote-workers/1",{"remote_workers","remote_worker_offers"},remote_worker.quarantine_after_restore_in_transaction,"quarantined_remote_workers"),
                        ("mobile-pairing/1",{"mobile_pair_codes","mobile_devices","mobile_sessions","mobile_action_grants","mobile_events","mobile_clock"},mobile_pairing.quarantine_after_restore_in_transaction,"quarantined_mobile_devices"),
                        ("terminal-session/1",{"terminal_sessions","terminal_grants","terminal_clock"},terminal_session.quarantine_after_restore_in_transaction,"quarantined_terminal_permissions")):
                        if marker in markers or tables.intersection(required):
                            _need(markers.get(marker)=="1" and required<=tables,"Restored authority schema missing or unsupported.")
                            fenced[key]=hook(conn)
                    if any(name.startswith("team_access_") for name in tables):
                        from . import team_access
                        fenced["quarantined_team_access"] = team_access.quarantine_after_restore_in_transaction(conn)
                    from . import team_ownership, team_branding
                    if team_ownership.MARKER in markers or tables.intersection(team_ownership.TABLES):
                        _need(markers.get(team_ownership.MARKER)=="1" and team_ownership.TABLES<=tables,
                              "Restored team ownership schema missing or unsupported.")
                        fenced["historical_team_assignments"]=team_ownership.quarantine_after_restore_in_transaction(conn)
                    if team_branding.MARKER in markers or "team_branding_revisions" in tables:
                        _need(markers.get(team_branding.MARKER)=="1" and "team_branding_revisions" in tables,
                              "Restored team appearance schema missing or unsupported.")
                        for org in conn.execute('SELECT DISTINCT org_id FROM team_branding_revisions').fetchall():
                            team_branding._current(conn,org[0])
                    # P3 reviewed extensions/packages are descriptive until
                    # explicitly re-reviewed in the fresh local workspace.
                    from . import extension_sdk, community_registry, integration_events
                    for module,key in ((extension_sdk,"quarantined_extension_reviews"),
                                       (community_registry,"quarantined_community_packages")):
                        if module.MARKER in markers or tables.intersection(module.TABLES):
                            _need(markers.get(module.MARKER)=="1" and module.TABLES<=tables,
                                  "Restored P3 registry schema missing or unsupported.")
                            fenced[key]=module.quarantine_after_restore_in_transaction(conn)
                    if integration_events.MARKER in markers or integration_events.TABLE in tables:
                        _need(markers.get(integration_events.MARKER)=="1" and integration_events.TABLE in tables,
                              "Restored interoperability history schema missing or unsupported.")
                    from . import oidc_boundary
                    oidc_tables={"oidc_boundary_policies","oidc_boundary_links","oidc_boundary_flows"}
                    if oidc_boundary.MARKER in markers or tables.intersection(oidc_tables):
                        _need(markers.get(oidc_boundary.MARKER)=="1" and oidc_tables<=tables,
                              "Restored OIDC fixture schema missing or unsupported.")
                        fenced["quarantined_oidc_boundary"] = oidc_boundary.quarantine_after_restore_in_transaction(conn)
                    from . import workflow_builder
                    if workflow_builder.MARKER in markers or workflow_builder.TABLE in tables:
                        _need(markers.get(workflow_builder.MARKER)=="1" and workflow_builder.TABLE in tables,
                              "Restored workflow metadata schema missing or unsupported.")
                        fenced["quarantined_workflow_reviews"] = workflow_builder.quarantine_after_restore_in_transaction(conn)
                    from . import rule_resolver
                    if rule_resolver.MARKER in markers or any(t.startswith("rule_resolver_") for t in tables):
                        _need(markers.get(rule_resolver.MARKER) == "1" and rule_resolver.TABLES <= tables,
                              "Restored rule resolver schema missing or unsupported.")
                        fenced["quarantined_rule_bindings"] = rule_resolver.quarantine_after_restore_in_transaction(conn)
                    from . import rule_library, usage_normalization
                    if rule_library.MARKER in markers or tables.intersection(rule_library.TABLES):
                        _need(markers.get(rule_library.MARKER)=="1" and rule_library.TABLES<=tables,
                              "Restored rule library schema missing or unsupported.")
                        fenced["quarantined_rule_drafts"]=rule_library.quarantine_after_restore_in_transaction(conn)
                    if usage_normalization.MARKER in markers or tables.intersection(usage_normalization._TABLES):
                        _need(markers.get(usage_normalization.MARKER)=="2" and usage_normalization._TABLES<=tables,
                              "Restored usage schema missing or unsupported.")
                        fenced["quarantined_offline_billing_grants"]=usage_normalization.quarantine_after_restore_in_transaction(conn)
                    if revoke is not None:
                        _need(callable(revoke), "Invalid trusted restore fencing hook.")
                        revoke(conn)
                    _need(conn.in_transaction, "Restore fencing hook must not commit.")
                    conn.execute("INSERT OR REPLACE INTO meta(key,value) VALUES (?,?)",
                                 (RESTORE_STATE, "operator-review-required"))
                    _check(conn, deadline)
                    conn.commit()
                except BaseException:
                    conn.rollback()
                    raise
                _need(conn.execute("PRAGMA journal_mode=DELETE").fetchone()[0].lower() == "delete",
                      "Could not finalize restored SQLite file.")
                _check(conn, deadline)
            _need(os.listdir(str(dest)) == [DATABASE], "Restored database left unexpected files.")
            with _read_file(target_file) as f:
                os.fsync(f.fileno())
            size, digest = _hash(target_file, deadline=deadline)
            _sync_dir(dest)
            _sync_dir(dest.parent)
        return {"source_schema": manifest["schema_version"], "schema_version": core.SCHEMA_VERSION,
                "database": str(target_file), "bytes": size, "sha256": digest,
                "restore_state": "operator-review-required", **fenced}
    except sqlite3.DatabaseError:
        raise ValueError("SQLite restore, migration or integrity check failed.") from None
