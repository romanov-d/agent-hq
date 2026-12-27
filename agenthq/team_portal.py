"""Opt-in local team TLS boundary; no owner routes, external IdP or public ingress.

Browser cookies are independent opaque in-process handles. Team access
credentials never become browser cookies or JSON response values. A newly issued
one-time invitation is delivered only on explicit admin creation. Domain authority is
rechecked from the existing team ledger for every operation.
"""
from contextlib import closing, contextmanager, nullcontext
from dataclasses import dataclass, field
import hmac
import math
import sqlite3
import threading
import time

from . import private_access as private, team_access as access, team_workspace

MAX_SESSIONS = 128
MAX_SESSION_TTL = 1800


@dataclass(frozen=True)
class _Session:
    org: str
    credential: str = field(repr=False)
    csrf: str = field(repr=False)
    issued: int
    expires: int
    deadline: float
    invitation_owned: bool


class PortalAccess:
    def __init__(self, workspace, *, session_ttl=MAX_SESSION_TTL):
        self.ttl = private._ttl(session_ttl, MAX_SESSION_TTL)
        path, st = private.private_file(workspace)
        self.path, self.identity = path, private._identity(st)
        self._sessions = {}
        self._lock = threading.RLock()
        self._closed = False
        self.check_workspace()

    @contextmanager
    def _open(self, mode='ro'):
        conn, _, st = private._private_db(self.path, mode)
        with closing(conn):
            if private._identity(st) != self.identity:
                raise private.AccessError('Team workspace replaced')
            private._workspace(conn)
            if not access._exists(conn):
                raise private.AccessError('Team workspace not provisioned')
            yield conn

    def check_workspace(self):
        if self._closed:
            raise private.AccessError('Team portal closed')
        with self._open():
            pass

    def close(self):
        with self._lock:
            self._closed = True
            self._sessions.clear()

    def _purge(self, now):
        elapsed = time.monotonic()
        for key, session in list(self._sessions.items()):
            if not session.issued <= now < session.expires or elapsed >= session.deadline:
                del self._sessions[key]

    def login(self, org, credential, *, invitation=False):
        if type(invitation) is not bool:
            raise ValueError('Invalid login kind')
        try:
            with self._lock:
                if self._closed:
                    raise private.AccessError('Team portal closed')
                now = access._now(None)
                started = time.monotonic()
                self._purge(now)
                if len(self._sessions) >= MAX_SESSIONS:
                    raise private.AccessError('Local team session capacity reached')
                handle, csrf = private._token(), private._token()
                key = private._digest('team-browser-session', handle)
                if key in self._sessions:
                    raise private.AccessError('Session handle collision')
                with self._open('rw') as conn, access._write(conn):
                    if invitation:
                        # One-time activation and its existing audit event are atomic.
                        result = access.activate_in_transaction(conn, org, credential,
                                                                ttl_seconds=self.ttl, now=now)
                        credential = result['credential']
                        expiry = result['expires_at']
                    else:
                        p = access.authorize_in_transaction(conn, credential, org, 'org.read', now=now)
                        row = conn.execute('SELECT expires_at FROM team_access_credentials WHERE token_digest=?',
                                           (access._token_hash('access', credential),)).fetchone()
                        expiry = min(now + self.ttl, row['expires_at'])
                        access._emit(conn, access._scope(org), p['actor_id'], p['role'],
                                     'session.start', 'session', p['actor_id'], now)
                    self_session = _Session(org, credential, csrf, now, expiry, started + (expiry-now), invitation)
                self._sessions[key] = self_session
                return handle, csrf, expiry-now
        except access.AccessDenied:
            raise private.InvalidSession('Invalid team credential') from None

    def _lookup(self, handle, csrf=None, *, mutation=False):
        key = private._digest('team-browser-session', handle)
        now = access._now(None)
        with self._lock:
            self._purge(now)
            session = self._sessions.get(key)
            if session is None:
                raise private.InvalidSession('Invalid team session')
            if mutation and (type(csrf) is not str or not private.TOKEN.fullmatch(csrf)
                             or not hmac.compare_digest(session.csrf, csrf)):
                raise private.Forbidden('Missing current team CSRF')
            return key, session

    @contextmanager
    def scoped_session(self, handle, *, csrf=None, mutation=False, mode='ro'):
        """Internal adapter seam; domain functions MUST reauthorize in their transaction.

        Only transport code has raw authority. Never serialize the returned tuple.
        An already-started SQLite snapshot may finish before a subsequent revoke.
        """
        if type(mutation) is not bool or mode not in ('ro', 'rw') or (mode == 'rw' and not mutation):
            raise ValueError('Explicit team mutation authority required')
        # Browser-session logout and a started write have one local order.
        # The domain still checks current membership/grants inside its own write
        # transaction, including admin role revoked by a separate terminal.
        with self._lock if mode == 'rw' else nullcontext():
            key, session = self._lookup(handle, csrf, mutation=mutation)
            with self._open(mode) as conn:
                try:
                    access.authorize(conn, session.credential, session.org, 'org.read')
                except access.AccessDenied:
                    with self._lock:
                        self._sessions.pop(key, None)
                    raise private.InvalidSession('Invalid team session') from None
                yield conn, session.org, session.credential

    def session_info(self, handle):
        _, session = self._lookup(handle)
        with self.scoped_session(handle) as (conn, org, credential):
            p = access.authorize(conn, credential, org, 'org.read')
            return {'org_id': org, 'member_id': p['actor_id'], 'org_role': p['org_role'],
                    'csrf': session.csrf, 'expires_in': max(0, min(session.expires-access._now(None),
                         math.ceil(session.deadline-time.monotonic())))}

    def projects(self, handle):
        with self.scoped_session(handle) as (conn, org, credential):
            return team_workspace.authorized_projects(conn, credential, org)

    def report(self, handle, csrf, refs, *, start_utc=None, end_utc=None):
        with self.scoped_session(handle, csrf=csrf, mutation=True) as (conn, org, credential):
            result = team_workspace.report(conn, credential, org, project_refs=refs,
                                           start_utc=start_utc, end_utc=end_utc)
            # This adapter actually verifies local browser-session authority; the
            # underlying team_workspace CLI remains transport-neutral.
            result['coverage']['browser_session_supported'] = True
            return result

    def members(self, handle, csrf, value):
        from . import team_portal_management as management
        action = management.operation(value,management.MEMBER_ACTIONS)
        mode = 'rw' if action in management.MEMBER_WRITES else 'ro'
        with self.scoped_session(handle,csrf=csrf,mutation=True,mode=mode) as (conn,org,credential):
            return management.members(conn,credential,org,value)

    def brand(self, handle, csrf, value):
        from . import team_portal_management as management
        action = management.operation(value,management.BRAND_ACTIONS)
        mode = 'rw' if action == 'apply' else 'ro'
        with self.scoped_session(handle,csrf=csrf,mutation=True,mode=mode) as (conn,org,credential):
            return management.brand(conn,credential,org,value)

    def logout(self, handle, csrf):
        key, session = self._lookup(handle, csrf, mutation=True)
        with self._lock:
            if self._sessions.get(key) is not session:
                raise private.InvalidSession('Invalid team session')
            # End only the browser session. Invitation-owned bearer has no other
            # consumer and is revoked; a pre-existing terminal credential is not.
            with self._open('rw') as conn, access._write(conn):
                now = access._now(None)
                try:
                    p = access.authorize_in_transaction(conn, session.credential, session.org, 'org.read', now=now)
                except access.AccessDenied:
                    self._sessions.pop(key, None)
                    raise private.InvalidSession('Invalid team session') from None
                if session.invitation_owned:
                    conn.execute('UPDATE team_access_credentials SET revoked_at=? WHERE token_digest=?',
                                 (now, access._token_hash('access', session.credential)))
                    op = 'session.revoke'
                else:
                    op = 'session.end'
                access._emit(conn, access._scope(session.org), p['actor_id'], p['role'],
                             op, 'session', p['actor_id'], now)
            del self._sessions[key]
            return {'ok': True}
