"""Owner-local retention reviews. Preserve the original append-only ledger.

A reviewed digest is committed to the scoped audit chain. The exported report
is aggregate metadata, NOT a replacement for a complete verifiable archive.
No pruning, provider/network access or offsite storage is performed here.
"""
import argparse
from contextlib import closing
import json
import sqlite3
import sys

from . import audit_ledger as audit, team_access as team, team_cli

SCHEMA = 'agenthq.audit-retention/v1'
MAX_EVENTS = 20000
MAX_KEEP_DAYS = 3650


def _authorize(conn, credential, scope, now):
    # An org admin must explicitly also have project-specific audit authority.
    # Team's project admission never implicitly grants access to project data.
    normalized = audit._scope(scope)
    principal = team.authorize_in_transaction(conn, credential, scope['org_id'], 'org.audit.read', now=now)
    if scope['project_id'] is not None:
        principal = team.authorize_in_transaction(conn, credential, scope['org_id'], 'audit.read',
            project_id=scope['project_id'], scope_token=scope['scope_token'], now=now)
    audit._bound(conn, scope, normalized, live=True)
    return principal, normalized


def _policy(keep_days, as_of, now):
    audit.need(audit._int(keep_days, 1, MAX_KEEP_DAYS), 'invalid retention days')
    audit.need(audit._int(as_of, 0, now), 'invalid reviewed UTC clock')
    return {'keep_days': keep_days, 'as_of': as_of, 'cutoff': max(0, as_of - keep_days*86400)}


def _verify(conn, normalized, trusted_anchor):
    stream = audit._stream_id(normalized)
    # Cap both declared head and actual count, even if damaged DB metadata
    # understates size. Larger ledgers use ordinary paged archival tooling.
    head, _ = audit._head(conn, normalized)
    audit.need(head <= MAX_EVENTS, 'retention review exceeds local audit event limit')
    if audit._exists(conn):
        n = conn.execute("""SELECT COUNT(*) FROM (SELECT 1 FROM audit_ledger_events
            WHERE stream_id=? LIMIT ?)""", (stream, MAX_EVENTS+1)).fetchone()[0]
        audit.need(n <= MAX_EVENTS, 'retention review exceeds local audit event limit')
    return audit._full_verify(conn, normalized, trusted_anchor)


def _report(conn, normalized, policy, trusted_anchor):
    verified = _verify(conn, normalized, trusted_anchor)
    stream = audit._stream_id(normalized)
    eligible, old, prefix_hash = 0, 0, audit._genesis(stream)
    prefix_open = True
    types, outcomes = {}, {}
    if audit._exists(conn):
        for row in conn.execute("""SELECT seq,occurred_at,event_hash,event_json FROM audit_ledger_events
            WHERE stream_id=? ORDER BY seq""", (stream,)):
            if row['occurred_at'] >= policy['cutoff']:
                prefix_open = False
                continue
            old += 1
            if prefix_open:
                eligible = row['seq']
                prefix_hash = row['event_hash']
                event = json.loads(row['event_json'])
                kind, outcome = event['action'], event['outcome']
                types[kind] = types.get(kind, 0) + 1
                outcomes[outcome] = outcomes.get(outcome, 0) + 1
    head = verified['anchor']
    anchored = verified['externally_anchored_through']
    # Stream identity is a digest, not an organization name/project identifier.
    # All aggregates are typed enums; omit actor / target / event IDs and times.
    report = {'schema': SCHEMA, 'stream_commitment': stream, 'policy': policy,
        'head': {'seq': head['head_seq'], 'hash': head['head_hash']},
        'archive_prefix': {'seq': eligible, 'hash': prefix_hash},
        'counts': {'eligible_prefix': eligible, 'older_after_prefix': old-eligible,
                   'not_older': head['head_seq']-old},
        'prefix_by_action': types, 'prefix_by_outcome': outcomes,
        'externally_anchored_through': anchored,
        'retention_enforced': False, 'pruned': False, 'offsite_verified': False,
        'mode': 'aggregate-review-only', 'tamper_proof': False}
    return {'report': report, 'review_digest': audit._hash([SCHEMA, 'review', report])}


def preview(conn, credential, scope, *, keep_days, as_of, trusted_anchor=None, now=None):
    """Read-only, bounded, scope-fenced report. No raw ledger records emitted."""
    now = team._now(now)
    policy = _policy(keep_days, as_of, now)
    with audit._snapshot(conn):
        _, normalized = _authorize(conn, credential, scope, now)
        return _report(conn, normalized, policy, trusted_anchor)


def _receipt_id(stream, actor, digest, policy, trusted_anchor):
    # Team role-history evidence reserves a prefix. Never collide with it.
    return '6175646974727631'+audit._hash([SCHEMA, 'review-receipt', stream, actor, digest, policy, trusted_anchor])[16:]


def approve(conn, credential, scope, *, keep_days, as_of, reviewed_digest,
            allow_anchor=False, trusted_anchor=None, now=None):
    """Record the exact report digest in the append-only audit chain.

    The local trusted owner explicitly permits anchoring; authenticated admin
    authority is rechecked in the write transaction. Replaying the exact
    commitment returns the original receipt, not another mutation.
    """
    audit.need(allow_anchor is True, 'explicit local retention review approval required')
    audit.need(audit._hex(reviewed_digest), 'expected exact reviewed report digest')
    now = team._now(now)
    policy = _policy(keep_days, as_of, now)
    with audit._write(conn):
        principal, normalized = _authorize(conn, credential, scope, now)
        stream = audit._stream_id(normalized)
        actor = principal['actor_id']
        event_id = _receipt_id(stream, actor, reviewed_digest, policy, trusted_anchor)
        event = {'event_id': event_id, 'actor_id': actor, 'actor_role': principal['role'],
                 'action': 'audit.anchor', 'target_kind': 'audit', 'target_id': reviewed_digest,
                 'outcome': 'committed'}
        prior = None
        if audit._exists(conn):
            prior = conn.execute('SELECT * FROM audit_ledger_events WHERE event_id=?',(event_id,)).fetchone()
        if prior:
            # This is a receipt lookup, not new approval or archive execution.
            audit.need(prior['stream_id']==stream and prior['event_json']==audit._canonical(event),
                       'review receipt identity changed')
            _verify(conn, normalized, trusted_anchor)
            seq, receipt_hash, replayed = prior['seq'], prior['event_hash'], True
        else:
            result = _report(conn, normalized, policy, trusted_anchor)
            audit.need(result['review_digest']==reviewed_digest, 'retention report changed after review')
            audit.need(result['report']['head']['seq'] < MAX_EVENTS,
                       'retention receipt would exceed local audit event limit')
            attached = audit.append_in_transaction(conn, scope, event, occurred_at=now)
            seq, receipt_hash, replayed = attached['seq'], attached['event_hash'], attached['replayed']
        return {'schema':SCHEMA, 'mode':'redacted-policy-review-receipt',
                'stream_commitment':stream, 'review_digest':reviewed_digest,
                'receipt_seq':seq, 'receipt_hash':receipt_hash, 'replayed':replayed,
                'retention_enforced':False, 'pruned':False, 'offsite_verified':False}


def main(argv=None):
    """Existing workspace only. Credentials prompted, never printed or passed as argv."""
    p = team_cli.Usage(prog='python3 -m agenthq.audit_retention', allow_abbrev=False)
    p.add_argument('--db', required=True, help='absolute path to existing private workspace')
    p.add_argument('--org', required=True)
    p.add_argument('--project', type=int)
    p.add_argument('--keep-days', required=True, type=int)
    p.add_argument('--as-of', required=True, type=int, help='fixed UTC seconds used in review')
    p.add_argument('--trusted-anchor', help='independently retained audit anchor JSON file (optional)')
    cmds = p.add_subparsers(dest='op', required=True)
    cmds.add_parser('preview', allow_abbrev=False)
    a = cmds.add_parser('approve', allow_abbrev=False)
    a.add_argument('--reviewed-digest', required=True)
    a.add_argument('--allow-anchor', required=True, action='store_true')
    args=p.parse_args(argv)
    try:
        from .review_reports import load, read
        expected = None if args.trusted_anchor is None else load(read(args.trusted_anchor, 65536))
        credential = team_cli._secret('Team access credential: ')
        token = team_cli._secret('Project registration token: ') if args.project is not None else None
        scope = {'org_id':args.org, 'project_id':args.project, 'scope_token':token}
        with closing(team_cli._open(args.db,args.op=='approve')) as conn:
            kw=dict(keep_days=args.keep_days,as_of=args.as_of,trusted_anchor=expected)
            if args.op=='preview':
                value=preview(conn,credential,scope,**kw)
            else:
                value=approve(conn,credential,scope,reviewed_digest=args.reviewed_digest,allow_anchor=args.allow_anchor,**kw)
        print(json.dumps(value,ensure_ascii=True,indent=2,allow_nan=False))
        return 0
    except (ValueError,OSError,sqlite3.Error,EOFError,KeyboardInterrupt,Warning):
        print('Retention review refused. Check exact scope, authority, local clock and review digest.',file=sys.stderr)
        return 1


if __name__=='__main__':
    raise SystemExit(main())
