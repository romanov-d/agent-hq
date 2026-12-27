"""Import a reviewed, *local* provider fixture into an authorized team project.

This is an owner-local CLI, not a webhook, an authenticated remote delivery or a
provider API. Nothing dispatches a job or writes to any external service.
"""
import hmac
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from . import audit_ledger, integration_events, issue_bridge, team_access, team_review_stamp, team_cli_secrets
from .review_reports import canonical, digest


def _review(conn, credential, org, project, token, operation, delivery):
    if operation not in ('observe', 'apply-issue'):
        raise ValueError('unknown local operation')
    permission = 'provider.observe' if operation == 'observe' else 'provider.apply_issue'
    principal = team_access.authorize_in_transaction(
        conn, credential, org, permission, project_id=project, scope_token=token)
    event = integration_events.preview(conn, project, token, **delivery)
    if operation == 'apply-issue' and event['item']['kind'] != 'issue':
        raise ValueError('only an issue may create a board task')
    review = {'schema': 'team-provider/1', 'org_id': org, 'project_id': project,
              'actor_id': principal['actor_id'], 'role': principal['role'],
              'access_epoch': team_review_stamp.stamp(conn,principal,credential),
              'operation': operation, 'delivery': event}
    return review, digest(canonical(review))


def preview(conn, credential, org, project, token, operation, delivery):
    with team_access._snapshot(conn):
        review, sha = _review(conn, credential, org, project, token, operation, delivery)
        return {**review, 'review_digest': sha}


def apply(conn, credential, org, project, token, operation, delivery, review_digest, *, approve=False):
    if approve is not True or type(review_digest) is not str or not review_digest.isascii():
        raise ValueError('exact reviewed digest and explicit approval required')
    with team_access._write(conn):
        review, sha = _review(conn, credential, org, project, token, operation, delivery)
        if not hmac.compare_digest(sha, review_digest):
            raise ValueError('review changed')
        actor, role, exact = review['actor_id'], review['role'], review['delivery']
        receipt = integration_events._ingest_reviewed_in_transaction(
            conn, project, token, exact, org, actor, role)
        task = None
        if operation == 'apply-issue':
            item = integration_events._bridge_item(exact['item'])
            proposal_sha = digest(canonical({'origin': 'fixture', 'project_token': token, 'item': item}))
            task = issue_bridge.apply_issue_in_transaction(
                conn, project, token, receipt['proposal_id'], proposal_sha, True)
        scope = {'org_id': org, 'project_id': project, 'scope_token': token}
        # The deterministic review receipt links this exact actor, registration,
        # store, payload and chosen effect; identical retries do not append.
        verified = audit_ledger.append_in_transaction(conn, scope, {
            'event_id': sha, 'actor_id': actor, 'actor_role': role,
            'action': 'receipt.verify', 'target_kind': 'receipt',
            'target_id': receipt['receipt_id'], 'outcome': 'committed'})
        if task is not None and not task['duplicate']:
            audit_ledger.append_in_transaction(conn, scope, {
                'event_id': digest(canonical(['team-provider-task/1', sha, task['task_id']])),
                'actor_id': actor, 'actor_role': role, 'action': 'board_task.create',
                'target_kind': 'board_task', 'target_id': task['task_id'], 'outcome': 'committed'})
        return {'receipt': receipt, 'task': task, 'review_digest': sha,
                'replayed': verified['replayed'], 'external_write': False,
                'provider_authenticated': False, 'proof_verified': False}


def main(argv=None):
    p = team_cli_secrets.QuietParser(description=__doc__)
    p.add_argument('--db', required=True, help='existing absolute local workspace DB')
    p.add_argument('--org', required=True)
    p.add_argument('--project-id', type=int, required=True)
    team_cli_secrets.add_input_option(p)
    p.add_argument('--provider', choices=('github', 'gitlab', 'linear'), required=True)
    p.add_argument('--event', required=True)
    p.add_argument('--source', required=True)
    p.add_argument('--delivery-id', required=True)
    p.add_argument('--fixture', required=True, help='existing absolute local fixture path')
    p.add_argument('--operation', required=True, choices=('observe', 'apply-issue'))
    cmds = p.add_subparsers(dest='command', required=True)
    cmds.add_parser('preview')
    apply_args = cmds.add_parser('apply')
    apply_args.add_argument('--review-digest', required=True)
    apply_args.add_argument('--approve', action='store_true')
    a = p.parse_args(argv)
    try:
        db = Path(a.db)
        if not db.is_absolute() or not db.is_file() or str(db.resolve(strict=True)) != a.db:
            raise ValueError('existing workspace DB required')
        # Registration and bearer are read only through private terminal/pipe.
        token,credential=team_cli_secrets.read(pipe=a.secrets_stdin)
        delivery = {'provider': a.provider, 'event': a.event, 'source': a.source,
                    'delivery_id': a.delivery_id, 'raw': integration_events._read_fixture(a.fixture)}
        # core.connect() also runs setup/migrations; opening a team endpoint
        # must not initialize/migrate a workspace before validating authority.
        with closing(sqlite3.connect(db.as_uri() + '?mode=rw', uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute('PRAGMA foreign_keys=ON')
            args = (conn, credential, a.org, a.project_id, token, a.operation, delivery)
            result = (preview(*args) if a.command == 'preview'
                      else apply(*args, a.review_digest, approve=a.approve))
        print(json.dumps(result, sort_keys=True))
        return 0
    except (EOFError, OSError, ValueError, sqlite3.Error):
        print('Local team delivery denied; check scope, review and authorization.', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
