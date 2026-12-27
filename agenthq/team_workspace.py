"""Read-only, authenticated local organization portfolio.

This is not an HTTP endpoint or a replacement for the owner dashboard.
Each query re-authenticates the bearer and resolves explicitly granted, exact
project registrations in one SQLite snapshot. One organization per request.
"""
import argparse
from contextlib import closing, contextmanager
import getpass
import json
from pathlib import Path
import re
import sqlite3
import sys
import time
import warnings

from . import portfolio, project_history, team_access as access

MAX_INVENTORY = 256
_DIGEST = re.compile(r'[a-f0-9]{64}\Z')


class WorkspaceDenied(access.AccessDenied):
    """Uniform denial, independent of whether a guessed project exists."""


class WorkspaceUnavailable(ValueError):
    """No partial report on invalid or excessive data."""


def _require(ok):
    if not ok:
        raise WorkspaceDenied('project scope unavailable')


@contextmanager
def _read(conn):
    # The credential, membership and role grants must be from the same
    # snapshot as the data. Never reuse a principal from a previous request.
    if conn.in_transaction:
        raise WorkspaceUnavailable('team workspace requires a fresh snapshot')
    conn.execute('BEGIN')
    try:
        yield
    finally:
        conn.rollback()


# Both immutable tenant bindings are checked, and only active grants held by
# the authenticated member are considered. A join to the current project row
# alone cannot establish that a registration is still live.
_GRANTED = '''
    SELECT t.project_id, t.registration_digest, p.scope_token, p.name, p.status
    FROM team_access_grants g
    JOIN team_access_projects t ON t.registration_digest=g.registration_digest
    JOIN team_access_project_ids owner ON owner.project_id=t.project_id
    JOIN projects p ON p.id=t.project_id
    WHERE g.member_id=? AND g.active=1 AND t.org_id=? AND owner.org_id=?
'''


def _auth(conn, credential, org_id, now):
    return access.authorize_in_transaction(conn, credential, org_id, 'org.read', now=now)


def _current(row):
    token = row['scope_token']
    return (type(token) is str and re.fullmatch(r'[a-f0-9]{32}', token) is not None
            and access._project_digest(token) == row['registration_digest'])


def _project_access(conn, credential, principal, row, now):
    _require(row is not None and _current(row))
    try:
        p = access.authorize_in_transaction(conn, credential, principal['org_id'],
                    'project.read', project_id=row['project_id'], scope_token=row['scope_token'], now=now)
        access.authorize_in_transaction(conn, credential, principal['org_id'],
                    'project.counts', project_id=row['project_id'], scope_token=row['scope_token'], now=now)
        _require(p['actor_id'] == principal['actor_id'] and p['registration_digest'] == row['registration_digest'])
    except access.AccessDenied:
        raise WorkspaceDenied('project scope unavailable') from None
    return p['role']


def _display(row, role):
    return {
        'project_id': row['project_id'],
        'registration_digest': row['registration_digest'],
        'name': project_history._preview(row['name'], 80) or f"Project #{row['project_id']}",
        'status': project_history._enum(row['status'], ('active', 'paused', 'done', 'archive')),
        'role': role,
    }


def authorized_projects(conn, credential, org_id):
    """List only the caller's exact, currently live project grants.

    The digest is a selector, NOT a credential. Raw registration tokens,
    expired grants, other tenants and ungranted project names are not exposed.
    Inventory intentionally fails closed above its bound, never truncates.
    """
    with _read(conn):
        now = int(time.time())
        principal = _auth(conn, credential, org_id, now)
        args = (principal['actor_id'], org_id, org_id, MAX_INVENTORY + 1)
        rows = conn.execute(_GRANTED + ' ORDER BY t.project_id, t.registration_digest LIMIT ?', args).fetchall()
        if len(rows) > MAX_INVENTORY:
            raise WorkspaceUnavailable('team inventory limit reached')
        items = []
        for row in rows:
            if not _current(row):
                continue
            items.append(_display(row, _project_access(conn, credential, principal, row, now)))
        return {'schema': 1, 'scope': 'authenticated_local_organization', 'org_id': org_id,
                'projects': items, 'maximum_selection': portfolio.MAX_PROJECTS}


def _selections(project_refs):
    _require(type(project_refs) is list and len(project_refs) <= portfolio.MAX_PROJECTS)
    refs = {}
    for ref in project_refs:
        _require(type(ref) is dict and set(ref) == {'project_id', 'registration_digest'})
        pid, digest = ref['project_id'], ref['registration_digest']
        _require(type(pid) is int and 0 < pid < 2**63 and type(digest) is str and _DIGEST.fullmatch(digest))
        _require(pid not in refs or refs[pid] == digest)
        refs[pid] = digest
    return refs


def _token_lane(lane):
    # Explicitly exclude legacy cost, account metadata and estimate/pricing
    # objects. Keep source-specific known subsets/missing counts; do not add
    # potentially overlapping lanes.
    return {key: lane[key] for key in (
        'receipts', 'attempts', 'time_basis', 'fields',
        'ambiguous_aggregate_attempts', 'excluded_overlapping_aggregate_receipts',
        'excluded_overlapping_domain_receipts', 'projects_with_receipts'
    ) if key in lane}


def _usage(value):
    out = {'native_reported': _token_lane(value['native_reported'])}
    for name in ('normalized_provider_export', 'synthetic_fixture'):
        out[name] = {lane: _token_lane(value[name][lane]) for lane in ('requests', 'attempt_aggregates')}
    return dict(out, coverage=value['coverage'], total_tokens=None, actual_billing=None,
                pricing='not_exposed_in_team_workspace')


def report(conn, credential, org_id, *, project_refs, start_utc=None, end_utc=None):
    """Explicit selection; [] is empty, never an implicit all-projects report.

    No collections, arbitrary tenant filter, catalog selection, owner grant,
    private history, or billing details are accepted. Uses the same portfolio
    read model as the owner screen, but only AFTER every grant is validated.
    """
    with _read(conn):
        now = int(time.time())
        principal = _auth(conn, credential, org_id, now)
        refs = _selections(project_refs)
        selected = {}
        for pid, digest in sorted(refs.items()):
            row = conn.execute(_GRANTED + ' AND t.project_id=? AND t.registration_digest=?',
                (principal['actor_id'], org_id, org_id, pid, digest)).fetchone()
            role = _project_access(conn, credential, principal, row, now)
            selected[pid] = (row, role)
        # Read only the already-authorized exact registrations, in the same
        # snapshot. Duplicate refs have been normalized before aggregation.
        try:
            result = portfolio.report(conn, projects=[
                {'project_id': pid, 'scope_token': row['scope_token']}
                for pid, (row, _) in selected.items()
            ], start_utc=start_utc, end_utc=end_utc, timezone_name='UTC', team_safe=True)
        except (ValueError, RuntimeError, sqlite3.Error):
            raise WorkspaceUnavailable('team report unavailable; narrow the selection or time window') from None
        if (result['selected_project_ids'] != list(selected)
                or [r['project']['project_id'] for r in result['projects']] != list(selected)
                or result['total']['project_count'] != len(selected)):
            raise WorkspaceUnavailable('team report scope unavailable')
        projects = []
        for item in result['projects']:
            pid = item['project']['project_id']
            row, role = selected[pid]
            projects.append(dict(project=_display(row, role), counts=item['counts'],
                live=item['live'], time=item['time'], usage=_usage(item['usage']), coverage=item['coverage']))
        total = result['total']
        return {
            'schema': 1, 'scope': 'authenticated_local_organization',
            'org_id': org_id, 'window': result['window'],
            'selected_project_ids': result['selected_project_ids'], 'projects': projects,
            'total': {'project_count': total['project_count'], 'counts': total['counts'],
                      'live': total['live'], 'time': total['time'], 'usage': _usage(total['usage'])},
            'coverage': {
                'membership_verified': True, 'explicit_project_grants_verified': True,
                'grand_total': 'unique_selected_registrations_once',
                'historical_registrations_excluded': True, 'usage_sources_combined': False,
                'billing_excluded': True, 'legacy_receipts_excluded': True,
                'subteams_supported': False,
                'remote_identity_verified': False, 'browser_session_supported': False,
            },
        }


@contextmanager
def _readonly(path):
    # Do not call core.connect(): a read operation must not initialize/migrate
    # the owner store. Require an explicit existing path, no URI flags from
    # caller, no implicit current-project discovery or network.
    file = Path(path).expanduser().resolve(strict=True)
    if not file.is_file():
        raise WorkspaceUnavailable('team database unavailable')
    with closing(sqlite3.connect(file.as_uri() + '?mode=ro', uri=True, timeout=5)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA query_only=ON')
        yield conn


def _selection_argument(value):
    parts = value.split(':', 1)
    if (len(parts) != 2 or not re.fullmatch(r'[1-9][0-9]{0,18}', parts[0])
            or int(parts[0]) >= 2**63 or not _DIGEST.fullmatch(parts[1])):
        raise argparse.ArgumentTypeError('expected ID:REGISTRATION_DIGEST')
    return {'project_id': int(parts[0]), 'registration_digest': parts[1]}


class _QuietParser(argparse.ArgumentParser):
    """Never echo a pasted credential accidentally supplied as a CLI argument."""
    def __init__(self, *args, **kwargs):
        kwargs['allow_abbrev'] = False
        super().__init__(*args, **kwargs)

    def error(self, message):
        self.exit(2, 'team workspace: invalid arguments; see --help\n')


def main(argv=None):
    parser = _QuietParser(description='Trusted local, read-only authenticated organization workspace')
    parser.add_argument('--database', required=True, help='existing local database (opened read-only)')
    parser.add_argument('--org', required=True, help='one organization identifier')
    actions = parser.add_subparsers(dest='action', required=True, parser_class=_QuietParser)
    actions.add_parser('projects', help='list exact project grants for this credential')
    view = actions.add_parser('report', help='report explicitly selected project registrations')
    scope = view.add_mutually_exclusive_group(required=True)
    scope.add_argument('--project', action='append', type=_selection_argument, help='ID:REGISTRATION_DIGEST from projects; repeat up to 20')
    scope.add_argument('--empty', action='store_true', help='intentionally empty report')
    view.add_argument('--days', type=int, choices=(7, 30, 90), default=7)
    args = parser.parse_args(argv)
    try:
        # Never accept credentials in argv/env/files, and fail instead of
        # using getpass's echoing fallback on an unattended shell.
        if not sys.stdin.isatty():
            raise WorkspaceUnavailable('an interactive terminal is required for the access credential')
        with warnings.catch_warnings():
            warnings.simplefilter('error', getpass.GetPassWarning)
            credential = getpass.getpass('Team access credential: ')
        with _readonly(args.database) as conn:
            if args.action == 'projects':
                result = authorized_projects(conn, credential, args.org)
            else:
                result = report(conn, credential, args.org, project_refs=args.project or [],
                                start_utc=int(time.time()) - args.days * 86400)
        print(json.dumps(result, indent=2, ensure_ascii=True, allow_nan=False))
        return 0
    except (ValueError, OSError, sqlite3.Error, EOFError, getpass.GetPassWarning):
        # No traceback, raw path, token, member id or SQLite diagnostic in
        # process output; owner-side diagnostics must use the trusted API.
        print('team workspace: access denied or report unavailable', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
