"""Opt-in single-owner private metadata access. Never opens a default HQ DB.

This is not team RBAC or worker authorization. A protected, separate policy
store pins one workspace file and explicitly granted project registrations.
All credentials are high-entropy opaque tokens. Store only domain-separated
hashes, never the token/CSRF plaintext, in the auth database.
"""
import argparse
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import stat
import sys
import time
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path


SCHEMA = 'private-owner/1'
CAPABILITY = 'project.metadata.read'
_NO_CSRF = object()
MAX_PROJECTS = 128
MAX_CREDENTIAL_TTL = 600
MAX_SESSION_TTL = 3600
TOKEN = re.compile(r'[A-Za-z0-9_-]{43}\Z')
SCOPE = re.compile(r'[a-f0-9]{32}\Z')
TASK_STATES = ('todo', 'doing', 'review', 'blocked', 'done', 'drop')
MISSION_STATES = ('queued', 'running', 'review', 'verified', 'interrupted', 'failed', 'blocked')
ATTEMPT_STATES = ('running', 'review', 'verified', 'interrupted', 'failed', 'blocked')
PROJECT_STATES = ('active', 'paused', 'done', 'archive')


class AccessError(Exception):
    """Fixed-purpose error; do not disclose the underlying store or query."""


class InvalidSession(AccessError):
    pass


class Forbidden(AccessError):
    pass


class MissingProject(AccessError):
    pass


def _token():
    return secrets.token_urlsafe(32)


def _digest(kind, value):
    if not isinstance(value, str) or not TOKEN.fullmatch(value):
        raise InvalidSession('Invalid credential')
    return hashlib.sha256((kind + '\0' + value).encode('ascii')).hexdigest()


def _ttl(value, maximum):
    if type(value) is not int or not 1 <= value <= maximum:
        raise ValueError('TTL must be a positive bounded integer')
    return value


def _id(value):
    if type(value) is not int or not 0 < value < 2**63:
        raise ValueError('Expected positive project ID')
    return value


def _absolute(value):
    path = Path(value)
    if not path.is_absolute():
        raise ValueError('All private access paths must be explicit and absolute')
    if path.is_symlink():
        raise ValueError('Symlink files are not allowed')
    return path.parent.resolve(strict=True) / path.name


def _private_parent(path):
    st = path.parent.stat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise ValueError('Use a directory owned by this user with mode 0700')


def private_file(value, *, private_parent=True):
    path = _absolute(value)
    if private_parent:
        _private_parent(path)
    st = path.lstat()
    if (not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid()
            or st.st_nlink != 1 or st.st_mode & 0o077):
        raise ValueError('Use a private, regular, owner-only file (mode 0600)')
    return path, st


@contextmanager
def _fresh_private(value):
    path = _absolute(value)
    _private_parent(path)
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        yield path, fd
    except BaseException:
        path.unlink()
        raise
    finally:
        os.close(fd)


def _write_credential(fd, value):
    data = (json.dumps({'credential': value}, separators=(',', ':')) + '\n').encode('ascii')
    with os.fdopen(os.dup(fd), 'wb') as out:
        out.write(data)
        out.flush()
        os.fsync(out.fileno())


def _identity(st):
    return '%d:%d' % (st.st_dev, st.st_ino)


def _private_db(value, mode):
    path, st = private_file(value)
    # SQLite's journal/WAL companions belong to the same trust boundary.
    for suffix in ('-wal', '-shm', '-journal'):
        companion = Path(str(path) + suffix)
        if companion.exists() or companion.is_symlink():
            private_file(companion)
    conn = sqlite3.connect(path.as_uri() + '?mode=' + mode, uri=True, timeout=3)
    try:
        if _identity(private_file(path)[1]) != _identity(st):
            raise AccessError('Store replaced')
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA trusted_schema=OFF')
        conn.execute('PRAGMA foreign_keys=ON')
        if mode == 'ro':
            conn.execute('PRAGMA query_only=ON')
        return conn, path, st
    except BaseException:
        conn.close()
        raise


def _workspace(conn):
    # Opening an old or unrelated SQLite file never implicitly initializes or migrates it.
    row = conn.execute("SELECT value FROM meta WHERE key='project-scope/1'").fetchone()
    if not row or row[0] != '1':
        raise AccessError('Workspace requires an existing project-scope migration')


def _project_scope(conn, project_id):
    row = conn.execute('SELECT scope_token FROM projects WHERE id=?', (project_id,)).fetchone()
    token = row[0] if row else None
    if not isinstance(token, str) or not SCOPE.fullmatch(token):
        return None
    return token


def _groups(conn, query, project_id, allowed):
    result = {key: 0 for key in allowed}
    for row in conn.execute(query, (project_id,)):
        if row[0] in result:
            result[row[0]] = int(row[1])
    return result


def _metadata(conn, project_id):
    """Counts and allowlisted status only; no free text, paths, secrets or actor names."""
    row = conn.execute('SELECT status FROM projects WHERE id=?', (project_id,)).fetchone()
    return {
        'project_id': project_id,
        'project_status': row[0] if row[0] in PROJECT_STATES else None,
        'tasks': _groups(conn, 'SELECT status,COUNT(*) FROM tasks WHERE project_id=? GROUP BY status',
                         project_id, TASK_STATES),
        'missions': conn.execute('SELECT COUNT(*) FROM missions WHERE project_id=?', (project_id,)).fetchone()[0],
        'mission_tasks': _groups(conn, '''SELECT t.status,COUNT(*) FROM mission_tasks t
            JOIN missions m ON m.id=t.mission_id WHERE m.project_id=? GROUP BY t.status''',
            project_id, MISSION_STATES),
        'attempts': _groups(conn, '''SELECT a.status,COUNT(*) FROM mission_attempts a
            JOIN mission_tasks t ON t.id=a.task_id JOIN missions m ON m.id=t.mission_id
            WHERE m.project_id=? GROUP BY a.status''', project_id, ATTEMPT_STATES),
    }


@dataclass(frozen=True)
class Principal:
    owner_id: str
    project_ids: tuple
    capability: str = CAPABILITY


class Access:
    """Explicit private owner store. Each request dispatches under one auth transaction.

    This class is trusted server-side code, not an unrestricted DB API for clients.
    Only stable project scope matches enter Principal.project_ids. A session is
    an opaque bearer secret until expiry/revocation, not a proof of worker consent.
    """
    def __init__(self, path, *, session_ttl=1800, clock=time.time):
        self.path, st = private_file(path)
        self.identity = _identity(st)
        self.session_ttl = _ttl(session_ttl, MAX_SESSION_TTL)
        self.clock = clock
        with self._auth() as conn:
            self._config(conn)

    def check_workspace(self):
        with self._auth() as conn:
            with self._read_workspace(self._config(conn)) as workspace:
                _workspace(workspace)

    @contextmanager
    def _auth(self):
        conn, _, st = _private_db(self.path, 'rw')
        with closing(conn):
            if _identity(st) != self.identity:
                raise AccessError('Auth store replaced')
            row = conn.execute("SELECT value FROM access_meta WHERE key='schema'").fetchone()
            if not row or row[0] != SCHEMA:
                raise AccessError('Unrecognized auth store')
            with conn:
                conn.execute('BEGIN IMMEDIATE')
                yield conn

    @staticmethod
    def _config(conn):
        row = conn.execute('SELECT * FROM owner_policy WHERE singleton=1').fetchone()
        if not row:
            raise AccessError('No owner policy')
        return row

    @contextmanager
    def _read_workspace(self, cfg):
        try:
            conn, path, st = _private_db(cfg['workspace_path'], 'ro')
        except (OSError, ValueError, sqlite3.Error) as exc:
            raise AccessError('Workspace unavailable') from exc
        with closing(conn):
            if _identity(st) != cfg['workspace_identity'] or str(path) != cfg['workspace_path']:
                raise AccessError('Workspace replaced; explicitly provision a new policy')
            conn.execute('BEGIN')
            yield conn

    @classmethod
    def provision(cls, path, workspace_path, project_ids, credential_out, *,
                  credential_ttl=300, clock=time.time):
        ttl = _ttl(credential_ttl, MAX_CREDENTIAL_TTL)
        ids = tuple(_id(x) for x in project_ids)
        if not ids or len(ids) != len(set(ids)) or len(ids) > MAX_PROJECTS:
            raise ValueError('Select 1–128 distinct registered projects')
        workspace_conn, workspace_path, st = _private_db(workspace_path, 'ro')
        with closing(workspace_conn):
            _workspace(workspace_conn)
            workspace_conn.execute('BEGIN')
            scopes = [(p, _project_scope(workspace_conn, p)) for p in ids]
            if any(not scope for _, scope in scopes):
                raise ValueError('Grant only existing registered projects')
        # Exclusive outputs; never overwrite existing credentials or an existing HQ DB.
        with _fresh_private(path) as (auth_path, _), _fresh_private(credential_out) as (_, fd):
            with closing(sqlite3.connect(str(auth_path))) as conn, conn:
                conn.executescript('''
                  CREATE TABLE access_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
                  CREATE TABLE owner_policy(singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                    owner_id TEXT NOT NULL, workspace_path TEXT NOT NULL, workspace_identity TEXT NOT NULL);
                  CREATE TABLE project_grants(project_id INTEGER PRIMARY KEY, scope_token TEXT NOT NULL);
                  CREATE TABLE pending_credential(singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                    digest TEXT NOT NULL, issued_at REAL NOT NULL, expires_at REAL NOT NULL);
                  CREATE TABLE owner_sessions(digest TEXT PRIMARY KEY, csrf_digest TEXT NOT NULL,
                    issued_at REAL NOT NULL, expires_at REAL NOT NULL);
                ''')
                conn.execute('INSERT INTO access_meta VALUES(?,?)', ('schema', SCHEMA))
                conn.execute('INSERT INTO owner_policy VALUES(1,?,?,?)',
                             (secrets.token_hex(16), str(workspace_path), _identity(st)))
                conn.executemany('INSERT INTO project_grants VALUES(?,?)', scopes)
                credential = _token()
                now = clock()
                conn.execute('INSERT INTO pending_credential VALUES(1,?,?,?)',
                             (_digest('credential', credential), now, now + ttl))
                _write_credential(fd, credential)
        return cls(auth_path, clock=clock)

    def issue(self, credential_out, *, credential_ttl=300):
        """Issue replaces the pending one-time credential AND revokes all old sessions."""
        ttl = _ttl(credential_ttl, MAX_CREDENTIAL_TTL)
        with _fresh_private(credential_out) as (_, fd), self._auth() as conn:
            credential = _token()
            conn.execute('DELETE FROM owner_sessions')
            conn.execute('DELETE FROM pending_credential')
            now = self.clock()
            conn.execute('INSERT INTO pending_credential VALUES(1,?,?,?)',
                         (_digest('credential', credential), now, now + ttl))
            _write_credential(fd, credential)

    def revoke(self):
        """Invalidate all pending credentials and sessions; safe to repeat."""
        with self._auth() as conn:
            conn.execute('DELETE FROM owner_sessions')
            conn.execute('DELETE FROM pending_credential')

    def login(self, credential):
        digest = _digest('credential', credential)
        with self._auth() as conn:
            row = conn.execute('SELECT digest,issued_at,expires_at FROM pending_credential WHERE singleton=1').fetchone()
            # Login consumes exactly one token, serialized even under concurrent replay.
            now = self.clock()
            if not row or not hmac.compare_digest(digest, row['digest']) or not row['issued_at'] <= now < row['expires_at']:
                raise InvalidSession('Invalid or expired credential')
            with self._read_workspace(self._config(conn)) as workspace:
                _workspace(workspace)
            conn.execute('DELETE FROM pending_credential WHERE singleton=1')
            conn.execute('DELETE FROM owner_sessions WHERE expires_at<=?', (now,))
            # Provision/issue invalidate all preceding sessions; this path must not allow
            # multiple active sessions or continuation of a restored credential.
            conn.execute('DELETE FROM owner_sessions')
            session, csrf = _token(), _token()
            conn.execute('INSERT INTO owner_sessions VALUES(?,?,?,?)',
                         (_digest('session', session), _digest('csrf', csrf), now, now + self.session_ttl))
            return session, csrf, self.session_ttl

    def _session(self, conn, session):
        digest = _digest('session', session)
        row = conn.execute('SELECT issued_at,expires_at,csrf_digest FROM owner_sessions WHERE digest=?', (digest,)).fetchone()
        if not row or not row['issued_at'] <= self.clock() < row['expires_at']:
            raise InvalidSession('Invalid or expired session')
        return digest, row

    def refresh_csrf(self, session):
        """Rotate only CSRF for an existing authenticated owner UI session."""
        with self._auth() as conn:
            digest, _ = self._session(conn, session)
            with self._read_workspace(self._config(conn)) as workspace:
                _workspace(workspace)
            csrf = _token()
            conn.execute('UPDATE owner_sessions SET csrf_digest=? WHERE digest=?', (_digest('csrf',csrf),digest))
            return csrf

    def logout(self, session, csrf):
        with self._auth() as conn:
            digest, row = self._session(conn, session)
            try:
                valid = hmac.compare_digest(_digest('csrf', csrf), row['csrf_digest'])
            except InvalidSession:
                valid = False
            if not valid:
                raise Forbidden('Invalid CSRF token')
            conn.execute('DELETE FROM owner_sessions WHERE digest=?', (digest,))

    @contextmanager
    def authorized(self, session, *, project_id=None, csrf=_NO_CSRF):
        """Internal auth-first transaction and read-only workspace snapshot.

        Holding the auth transaction through the scoped query linearizes the read
        relative to revocation/rotation. No raw connections leave the HTTP service.
        """
        with self._auth() as conn:
            _, row = self._session(conn, session)
            if csrf is not _NO_CSRF:
                try:
                    valid = hmac.compare_digest(_digest('csrf', csrf), row['csrf_digest'])
                except InvalidSession:
                    valid = False
                if not valid:
                    raise Forbidden('Invalid CSRF token')
            config = self._config(conn)
            with self._read_workspace(config) as workspace:
                _workspace(workspace)
                projects = tuple(row[0] for row in conn.execute(
                    'SELECT project_id,scope_token FROM project_grants ORDER BY project_id')
                    if hmac.compare_digest(_project_scope(workspace, row[0]) or '', row[1]))
                if project_id is not None and _id(project_id) not in projects:
                    raise MissingProject('Project unavailable')
                yield Principal(config['owner_id'], projects), workspace

    def projects(self, session, project_id=None):
        with self.authorized(session, project_id=project_id) as (principal, conn):
            if project_id is not None:
                return _metadata(conn, project_id)
            return {'projects': [_metadata(conn, p) for p in principal.project_ids]}

    def jobs(self, session, project_id):
        """Bounded read-only project ledger; no spec, names, raw trace or keys."""
        from . import durable_jobs
        with self.authorized(session, project_id=project_id) as (_, conn):
            scope = _project_scope(conn, project_id)
            if not durable_jobs._ready(conn):
                return {'project_id':project_id,'jobs':[],'more':False}
            rows=conn.execute("""SELECT id,state,cancel_requested_at FROM durable_jobs
                  WHERE project_id=? AND scope_digest=? ORDER BY id DESC LIMIT 26""",
                  (project_id,hashlib.sha256(scope.encode('utf-8')).hexdigest())).fetchall()
            states=('queued','leased','dispatched','uncertain','completed','failed','blocked','interrupted','cancelled')
            return {'project_id':project_id,'jobs':[
                {'id':r['id'],'state':r['state'] if r['state'] in states else 'unknown',
                 'cancel_requested':r['cancel_requested_at'] is not None} for r in rows[:25]],'more':len(rows)>25}


def main(argv=None):
    ap = argparse.ArgumentParser(description='Explicit local provisioning of private owner access; no network calls')
    commands = ap.add_subparsers(dest='command', required=True)
    for command in ('provision', 'issue', 'revoke'):
        sub = commands.add_parser(command)
        sub.add_argument('--auth-db', required=True)
        if command in ('provision', 'issue'):
            sub.add_argument('--credential-out', required=True)
            sub.add_argument('--credential-ttl', type=int, default=300)
        if command == 'provision':
            sub.add_argument('--workspace-db', required=True)
            sub.add_argument('--project-id', type=int, action='append', required=True)
    args = ap.parse_args(argv)
    try:
        if args.command == 'provision':
            Access.provision(args.auth_db, args.workspace_db, args.project_id, args.credential_out,
                             credential_ttl=args.credential_ttl)
        else:
            access = Access(args.auth_db)
            if args.command == 'issue':
                access.issue(args.credential_out, credential_ttl=args.credential_ttl)
            else:
                access.revoke()
        print('Private owner access revoked.' if args.command == 'revoke' else
              'One-time credential written to the explicitly selected private file. Never share it.')
        return 0
    except (AccessError, OSError, ValueError, sqlite3.Error):
        # Do not echo paths, arguments, credentials or low-level exceptions.
        print('Private access operation failed; check explicit file permissions, policy and schema.', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
