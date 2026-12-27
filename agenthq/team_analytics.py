"""Explicit team grants + scope-bound, comparable project analytics.

A trusted local Python caller, not an HTTP handler. A grant authorizes one
current registration, never arbitrary repository history or billing accounts.
No team-wide totals, project enumeration, credentials or writes.
"""
import argparse
import getpass
import json
from pathlib import Path
import re
import sqlite3
import sys
import time
import warnings

from . import project_analytics as analytics, team_access as access

SCHEMA = 'agenthq.team-analytics/v1'
MAX_PROJECTS = 8
MAX_HISTORY_ROWS = 12000
MAX_OUTPUT_ROWS = 48000


def _denied():
    return access.AccessDenied('Team analytics access denied.')


def _refs(project_refs):
    if type(project_refs) is not list or len(project_refs) > MAX_PROJECTS:
        raise ValueError('Select at most eight exact project registrations.')
    refs = {}
    for ref in project_refs:
        if (type(ref) is not dict or set(ref) != {'project_id','registration_digest'}
                or type(ref['project_id']) is not int or not 1 <= ref['project_id'] <= 2**63-1
                or type(ref['registration_digest']) is not str
                or not re.fullmatch(r'[a-f0-9]{64}',ref['registration_digest'])):
            raise ValueError('Expected project ID and exact registration digest.')
        pid,digest = ref['project_id'],ref['registration_digest']
        if pid in refs and refs[pid] != digest:
            raise _denied()
        refs[pid] = digest
    return refs


def _resolve(conn,credential,org_id,refs,now):
    """Resolve strictly local grants, with no ungranted registration output."""
    try:
        access.authorize_in_transaction(conn,credential,org_id,'org.read',now=now)
        resolved = {}
        for pid,digest in sorted(refs.items()):
            row = conn.execute('''SELECT r.scope_token
                FROM team_access_projects p JOIN projects r ON r.id=p.project_id
                WHERE p.org_id=? AND p.project_id=? AND p.registration_digest=?''',
                (org_id,pid,digest)).fetchone()
            if not row or not row['scope_token'] or access._project_digest(row['scope_token']) != digest:
                raise _denied()
            token = row['scope_token']
            access.authorize_in_transaction(conn,credential,org_id,'project.read',
                                            project_id=pid,scope_token=token,now=now)
            resolved[pid] = token
        return resolved
    except access.AccessDenied:
        # Identical missing/expired/foreign/stale/revoked response, no counts
        # or partial analytics from earlier selected authorized projects.
        raise _denied() from None


def _history_budget(conn,resolved):
    # Preflight before running the bounded bucket engine repeatedly. This is
    # a matching-row budget, not a latency guarantee. Some canonical sources
    # inspect older missions by project ID while proving bindings; their
    # counts are used only for the resource guard and never returned.
    remaining = MAX_HISTORY_ROWS
    for pid in resolved:
        queries = [
            ('SELECT 1 FROM missions WHERE project_id=?',(pid,)),
            ('SELECT 1 FROM mission_tasks t JOIN missions m ON m.id=t.mission_id WHERE m.project_id=?',(pid,)),
            ('SELECT 1 FROM mission_attempts a JOIN mission_tasks t ON t.id=a.task_id JOIN missions m ON m.id=t.mission_id WHERE m.project_id=?',(pid,)),
            ('SELECT 1 FROM mission_evidence v JOIN mission_attempts a ON a.id=v.attempt_id JOIN mission_tasks t ON t.id=a.task_id JOIN missions m ON m.id=t.mission_id WHERE m.project_id=?',(pid,)),
        ]
        for table in ('usage_v2_records','durable_jobs','remote_workers','remote_worker_offers'):
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone():
                queries.append(('SELECT 1 FROM '+table+' WHERE project_id=?',(pid,)))
        for sql,args in queries:
            count=conn.execute('SELECT COUNT(*) FROM ('+sql+' LIMIT ?)',(*args,remaining+1)).fetchone()[0]
            if count>remaining:
                raise ValueError('Analytics history limit; select fewer projects.')
            remaining-=count


def report(conn,credential,org_id,*,project_refs,preset='7d',start_utc=None,end_utc=None,catalog_digest=None):
    """Read authorized project snapshots at one observation, without combining.

    Use selectors from the local team workspace (ID + registration digest).
    All selected grants are resolved in one SQLite transaction before any
    analytics. Team members are authenticated via the existing credential
    boundary; an org-admin alone has no privilege to read other projects.
    Never expose this function through an untrusted dashboard/HTTP action.
    """
    refs = _refs(project_refs)
    # Unlike the owner analytics helper, never accept a caller's old read
    # snapshot. A previous transaction can retain a revoked grant in WAL.
    if conn.in_transaction:
        raise ValueError('Team analytics requires a fresh read snapshot.')
    if not refs and catalog_digest is not None:
        raise ValueError('Select a granted project to review analytics pricing.')
    with analytics._snapshot(conn):
        # Pin authorization and analytics to the same actual observation.
        # Caller cannot select historical liveness, bypass an expired credential
        # or carry an actor role assertion into this boundary.
        observed = time.time()
        resolved = _resolve(conn,credential,org_id,refs,int(observed))
        window = analytics._window(preset,start_utc,end_utc,int(observed))
        if catalog_digest is not None:
            analytics.tariff_catalog.get(conn,catalog_digest)
        _history_budget(conn,resolved)
        snapshots = [];remaining=MAX_OUTPUT_ROWS
        for pid,token in resolved.items():
            item=analytics.report(conn,pid,token,preset=preset,start_utc=start_utc,end_utc=end_utc,
                                  catalog_digest=catalog_digest,now=observed,team_safe=True)
            if item['window'] != window or item['observed_at'] != observed:
                raise ValueError('Analytics observation mismatch.')
            remaining-=len(item['rows'])
            if remaining<0:
                raise ValueError('Analytics output limit; narrow the selection or period.')
            snapshots.append({'project_id':pid,'registration_digest':refs[pid],'report':item})
        # Deliberate no aggregate arithmetic. Even projects with exact
        # distinct mission IDs can share workers, requests, and billing cohorts.
        return {'schema':SCHEMA,'scope':'authorized_selected_project_registrations_only',
                'observed_at':observed,'window':window,'projects':snapshots,
                'selected_projects':len(snapshots),
                'totals':None,
                'coverage':{'cross_project_aggregation':False,
                            'legacy_board_journal_sessions':'excluded_not_creation_bound',
                            'account_billing_and_legacy_usage_receipts':'excluded',
                            'reviewed_api_equivalent':'per_project_token_only_not_charge',
                            'authorization':'same_snapshot_local_team_grants',
                            'remote_authenticated_team_ui':False}}


class _PrivateArguments(argparse.ArgumentParser):
    def error(self,message):
        # argparse normally echoes unexpected options and rejected values.
        # Treat even accidentally supplied bearer material as sensitive.
        raise ValueError('Invalid team analytics arguments.')


def main(argv=None):
    parser=_PrivateArguments(prog='python3 -m agenthq.team_analytics',allow_abbrev=False,
                             description='Local, explicitly granted team analytics (read only)')
    parser.add_argument('--db',required=True,help='Explicit local database path (existing, read-only)')
    parser.add_argument('--org',required=True)
    parser.add_argument('--project-ref',action='append',required=True,metavar='ID:REGISTRATION_DIGEST')
    parser.add_argument('--preset',choices=(*analytics.PRESETS,'custom'),default='7d')
    parser.add_argument('--start-utc',type=int)
    parser.add_argument('--end-utc',type=int)
    parser.add_argument('--catalog-digest')
    # Never accept bearer credentials on the command line, in the environment,
    # or via an echoing terminal fallback. Use the one-time hidden prompt.
    try:
        args=parser.parse_args(argv)
        refs=[]
        for ref in args.project_ref:
            project_id,sep,digest=ref.partition(':')
            if not sep or not re.fullmatch(r'[1-9][0-9]{0,18}',project_id):
                raise ValueError('Invalid project reference')
            refs.append(dict(project_id=int(project_id),registration_digest=digest))
        if not sys.stdin.isatty():
            raise ValueError('An interactive private terminal is required.')
        with warnings.catch_warnings():
            warnings.simplefilter('error',getpass.GetPassWarning)
            credential=getpass.getpass('Team access credential (not echoed): ')
        uri=Path(args.db).expanduser().resolve(strict=True).as_uri()+'?mode=ro'
        conn=sqlite3.connect(uri,uri=True);conn.row_factory=sqlite3.Row
        try:
            conn.execute('PRAGMA query_only=ON')
            result=report(conn,credential,args.org,project_refs=refs,preset=args.preset,start_utc=args.start_utc,
                          end_utc=args.end_utc,catalog_digest=args.catalog_digest)
        finally:
            conn.close()
        print(json.dumps(result,allow_nan=False))
        return 0
    except (ValueError,OSError,EOFError,sqlite3.Error,getpass.GetPassWarning):
        # No access credential, local path, foreign org or SQL text in errors.
        print('Team analytics unavailable. Check project grants, period and local storage.',file=sys.stderr)
        return 1


if __name__=='__main__':
    sys.exit(main())
