"""Exact access incarnation for reviewed local mutations.

Call only inside the authorization/mutation transaction with a principal from
team_access. A remove/regrant ABA (even within one second), org role change,
or credential rotation changes the opaque commitment. Never expose the raw
credential, its storage digest or the individual role history.
"""
from . import team_access
from .review_reports import canonical, digest
import re


def stamp(conn, principal, credential):
    if not conn.in_transaction:
        raise ValueError('caller-owned authorization transaction required')
    rows=conn.execute('SELECT event_id FROM team_access_role_history WHERE org_id=? AND member_id=? AND '
                      '(registration_digest IS NULL OR registration_digest=?) ORDER BY event_id LIMIT 4097',
                      (principal['org_id'],principal['actor_id'],principal['registration_digest'])).fetchall()
    if len(rows)>4096 or not all(re.fullmatch(r'[a-f0-9]{64}',r[0]) for r in rows):
        raise ValueError('role history review limit')
    return digest(canonical(['team-review-epoch/1',principal['actor_id'],principal['role'],principal['org_role'],
                             team_access._token_hash('access',credential),[r[0] for r in rows]]))
