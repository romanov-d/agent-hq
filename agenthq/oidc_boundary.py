"""Reviewed OIDC integration contract and offline callback fixture, NOT login.

No network/JOSE parser, no production verifier, no team credential creation,
no session or HTTP route. Only trusted in-process fixture verifiers can enter
this exercise; their output is not cryptographic evidence. Existing team
membership and explicit human-reviewed identity mapping remain authoritative.
"""
import base64
import hashlib
import hmac
import json
import re
import secrets
from urllib.parse import urlsplit

from . import runtime_manifest, team_access as team

SCHEMA = 'agenthq.oidc-policy/v1'
MARKER = 'oidc-boundary/1'
MAX_FLOW_TTL = 300
MAX_TOKEN_TTL = 900
MAX_SKEW = 30
MAX_PENDING = 16
POLICY_FIELDS = frozenset(('schema', 'issuer', 'client_id', 'authorization_endpoint',
                           'token_endpoint', 'jwks_uri', 'redirect_uri', 'id_token_alg',
                           'tenant_claim', 'tenant_value', 'role_claim', 'role_map'))
STANDARD_CLAIMS = frozenset(('iss', 'sub', 'aud', 'exp', 'iat', 'nonce', 'nbf', 'azp', 'auth_time',
                             'acr', 'amr', 'sid', 'at_hash', 'c_hash', 'email', 'email_verified',
                             'name', 'preferred_username', 'jti'))
_REQUIRED = frozenset(('iss', 'sub', 'aud', 'exp', 'iat', 'nonce'))
_OPTIONAL = frozenset(('nbf', 'azp'))
_TABLE_COLUMNS = {
    'oidc_boundary_policies': frozenset(('org_id', 'store_digest', 'policy_json', 'policy_digest',
                                          'issuer', 'client_id', 'revision', 'state', 'updated_at')),
    'oidc_boundary_links': frozenset(('org_id', 'subject_digest', 'member_id', 'local_role',
                                      'policy_revision', 'member_revision', 'revision', 'state', 'updated_at')),
    'oidc_boundary_flows': frozenset(('flow_id', 'org_id', 'policy_revision', 'state_digest', 'nonce_digest',
                                      'binding_digest', 'challenge', 'issued_at', 'expires_at', 'state',
                                      'member_id', 'subject_digest', 'link_revision', 'local_role', 'validated_at')),
}


class OidcDenied(ValueError):
    """Fixed reason only; never includes token, code, claim value or secret."""


def _need(value, reason='oidc_boundary_denied'):
    if not value:
        raise OidcDenied(reason)


def _int(value, minimum=0, maximum=team.MAX_TIMESTAMP):
    return type(value) is int and minimum <= value <= maximum


def _opaque(value, maximum=255):
    return type(value) is str and 0 < len(value) <= maximum and all(33 <= ord(c) <= 126 for c in value)


def _claim_name(value):
    return type(value) is str and re.fullmatch(r'[A-Za-z][A-Za-z0-9_.-]{0,63}', value) is not None and value not in STANDARD_CLAIMS


def _canonical(value):
    return json.dumps(value, ensure_ascii=True, separators=(',', ':'), sort_keys=True)


def _hash(kind, *values):
    return hashlib.sha256(_canonical([SCHEMA, kind, *values]).encode('ascii')).hexdigest()


def _same(a, b):
    return type(a) is str and type(b) is str and hmac.compare_digest(a, b)


def _url(value):
    """Deliberately narrow HTTPS web-client profile. Exact literal URLs only."""
    _need(_opaque(value, 2048) and '\\' not in value and '%' not in value and '?' not in value and '#' not in value,
          'invalid_https_url')
    try:
        parsed = urlsplit(value)
        host, port = parsed.hostname, parsed.port
        _need(parsed.scheme == 'https' and host and parsed.username is None and parsed.password is None,
              'invalid_https_url')
        # DNS names only; no IP literals, userinfo, trailing dot, case aliases or
        # implicit normalization. This validates data, it does not perform fetches.
        _need(re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+', host)
              and re.search(r'[a-z]', host.rsplit('.', 1)[-1]) and len(host) <= 253,
              'invalid_https_url')
        _need(port is None or 1 <= port <= 65535 and port != 443, 'invalid_https_url')
        netloc = host if port is None else host + ':' + str(port)
        _need(value == 'https://' + netloc + parsed.path and parsed.netloc == netloc and
              re.fullmatch(r'(?:/[A-Za-z0-9._~!$&\'()*+,;=:@-]*)*', parsed.path) and
              '//' not in parsed.path and not any(p in ('.', '..') for p in parsed.path.split('/')),
              'invalid_https_url')
        return 'https://' + netloc
    except (ValueError, UnicodeError):
        raise OidcDenied('invalid_https_url') from None


def validate_policy(policy):
    _need(type(policy) is dict and set(policy) == POLICY_FIELDS and policy['schema'] == SCHEMA, 'invalid_policy')
    issuer_origin = _url(policy['issuer'])
    endpoints = [policy[k] for k in ('authorization_endpoint', 'token_endpoint', 'jwks_uri')]
    for value in endpoints:
        _need(_url(value) == issuer_origin and value != issuer_origin and value != policy['issuer'],
              'endpoint_outside_reviewed_issuer_origin')
    _need(len(set(endpoints)) == 3, 'ambiguous_endpoints')
    redirect_origin = _url(policy['redirect_uri'])
    _need(policy['redirect_uri'] != redirect_origin and policy['redirect_uri'] not in endpoints and
          policy['redirect_uri'] != policy['issuer'], 'invalid_redirect_uri')
    _need(_opaque(policy['client_id']) and policy['id_token_alg'] in ('RS256', 'ES256') and
          _claim_name(policy['tenant_claim']) and _claim_name(policy['role_claim']) and
          policy['tenant_claim'] != policy['role_claim'] and _opaque(policy['tenant_value']), 'invalid_policy')
    role_map = policy['role_map']
    _need(type(role_map) is dict and 1 <= len(role_map) <= 16 and
          all(_opaque(k, 128) and type(v) is str and v in team.ROLES for k, v in role_map.items()), 'invalid_role_map')
    return json.loads(_canonical(policy))


def availability():
    """Deliberately never infer production verification from installed primitives."""
    return {'state': 'blocked_missing_mature_oidc_adapter', 'production_login_available': False,
            'fixture_boundary_available': True, 'credentials_issued': False,
            'network_requests': False, 'authorization_granted': False}


def _ready(conn):
    marker = conn.execute('SELECT value FROM meta WHERE key=?', (MARKER,)).fetchone()
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND substr(name,1,14)='oidc_boundary_'")}
    _need((marker is None and not names) or (marker is not None and marker[0] == '1' and names == set(_TABLE_COLUMNS)),
          'oidc_store_invalid')
    if marker is not None:
        for table, columns in _TABLE_COLUMNS.items():
            _need({r[1] for r in conn.execute('PRAGMA table_info('+table+')')} == columns, 'oidc_store_invalid')
    return marker is not None


def _initialize(conn):
    _need(conn.in_transaction, 'transaction_required')
    if _ready(conn):
        return
    conn.execute('''CREATE TABLE oidc_boundary_policies(org_id TEXT PRIMARY KEY NOT NULL,
        store_digest TEXT NOT NULL, policy_json TEXT NOT NULL, policy_digest TEXT NOT NULL,
        issuer TEXT NOT NULL, client_id TEXT NOT NULL, revision INTEGER NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('reviewed','revoked')), updated_at INTEGER NOT NULL,
        UNIQUE(issuer,client_id)) WITHOUT ROWID''')
    conn.execute('''CREATE TABLE oidc_boundary_links(org_id TEXT NOT NULL REFERENCES oidc_boundary_policies(org_id),
        subject_digest TEXT NOT NULL, member_id TEXT NOT NULL REFERENCES team_access_members(member_id),
        local_role TEXT NOT NULL CHECK(local_role IN ('viewer','reviewer','operator','admin')),
        policy_revision INTEGER NOT NULL, member_revision INTEGER NOT NULL, revision INTEGER NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('reviewed','revoked')), updated_at INTEGER NOT NULL,
        PRIMARY KEY(org_id,subject_digest), UNIQUE(org_id,member_id)) WITHOUT ROWID''')
    conn.execute('''CREATE TABLE oidc_boundary_flows(flow_id TEXT PRIMARY KEY NOT NULL,
        org_id TEXT NOT NULL REFERENCES oidc_boundary_policies(org_id), policy_revision INTEGER NOT NULL,
        state_digest TEXT NOT NULL UNIQUE, nonce_digest TEXT NOT NULL, binding_digest TEXT NOT NULL,
        challenge TEXT NOT NULL, issued_at INTEGER NOT NULL, expires_at INTEGER NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('pending','consumed','validated','revoked')),
        member_id TEXT, subject_digest TEXT, link_revision INTEGER, local_role TEXT, validated_at INTEGER) WITHOUT ROWID''')
    conn.execute('CREATE INDEX oidc_boundary_flows_org ON oidc_boundary_flows(org_id,state,expires_at)')
    conn.execute('INSERT INTO meta(key,value) VALUES (?,?)', (MARKER, '1'))


def _policy_row(conn, org, *, active=True, expected_revision=None):
    _need(_ready(conn), 'policy_not_reviewed')
    row = conn.execute('SELECT * FROM oidc_boundary_policies WHERE org_id=?', (org,)).fetchone()
    _need(row is not None, 'policy_not_reviewed')
    if active:
        _need(row['state'] == 'reviewed' and _same(row['store_digest'], runtime_manifest._store_identity(conn)), 'policy_not_reviewed')
    if expected_revision is not None:
        _need(_int(expected_revision, 1, 2**63-2) and row['revision'] == expected_revision, 'stale_policy_revision')
    try:
        policy = validate_policy(json.loads(row['policy_json']))
    except (ValueError, TypeError):
        raise OidcDenied('oidc_store_invalid') from None
    _need(_same(row['policy_digest'], _hash('policy', policy)) and row['issuer'] == policy['issuer'] and
          row['client_id'] == policy['client_id'], 'oidc_store_invalid')
    return row, policy


def _admin(conn, credential, org, now):
    return team.authorize_in_transaction(conn, credential, org, 'members.manage', now=now)


def _emit(conn, org, actor, action, target, now):
    team._emit(conn, team._scope(org), actor['actor_id'], actor['role'], action, 'integration', target, now)


def _revision(value):
    _need(_int(value, 0, 2**63-2), 'invalid_revision')
    return value


def configure(conn, credential, org_id, policy, *, expected_revision, approve=False, now=None):
    """Review config explicitly as current org admin; NEVER enable login."""
    _need(approve is True, 'explicit_policy_review_required')
    org, now = team._org(org_id), team._now(now)
    expected_revision = _revision(expected_revision)
    policy = validate_policy(policy)
    digest = _hash('policy', policy)
    with team._write(conn):
        actor = _admin(conn, credential, org, now)
        _initialize(conn)
        row = conn.execute('SELECT revision FROM oidc_boundary_policies WHERE org_id=?', (org,)).fetchone()
        _need((row['revision'] if row else 0) == expected_revision, 'stale_policy_revision')
        # Disallow sharing issuer/client across local orgs in this first profile,
        # even across different tenant claims. Avoid ambiguous provider audience.
        _need(not conn.execute('SELECT 1 FROM oidc_boundary_policies WHERE issuer=? AND client_id=? AND org_id<>?',
                               (policy['issuer'], policy['client_id'], org)).fetchone(), 'issuer_client_owned_by_other_org')
        revision = expected_revision + 1
        conn.execute('''INSERT INTO oidc_boundary_policies VALUES (?,?,?,?,?,?,?,?,?)
            ON CONFLICT(org_id) DO UPDATE SET store_digest=excluded.store_digest,policy_json=excluded.policy_json,
            policy_digest=excluded.policy_digest,issuer=excluded.issuer,client_id=excluded.client_id,
            revision=excluded.revision,state=excluded.state,updated_at=excluded.updated_at''',
                     (org, runtime_manifest._store_identity(conn), _canonical(policy), digest, policy['issuer'],
                      policy['client_id'], revision, 'reviewed', now))
        conn.execute("UPDATE oidc_boundary_links SET state='revoked',revision=revision+1,updated_at=? WHERE org_id=? AND state='reviewed'", (now, org))
        conn.execute("UPDATE oidc_boundary_flows SET state='revoked' WHERE org_id=? AND state IN ('pending','consumed','validated')", (org,))
        _emit(conn, org, actor, 'integration.configure', digest, now)
        return dict(availability(), org_id=org, revision=revision, policy_digest=digest, policy_state='reviewed')


def revoke_policy(conn, credential, org_id, *, expected_revision, approve=False, now=None):
    _need(approve is True, 'explicit_policy_review_required')
    org, now = team._org(org_id), team._now(now)
    _require_policy_revision(expected_revision)
    with team._write(conn):
        actor = _admin(conn, credential, org, now)
        row, _ = _policy_row(conn, org, expected_revision=expected_revision)
        conn.execute("UPDATE oidc_boundary_policies SET state='revoked',revision=revision+1,updated_at=? WHERE org_id=?", (now, org))
        conn.execute("UPDATE oidc_boundary_links SET state='revoked',revision=revision+1,updated_at=? WHERE org_id=? AND state='reviewed'", (now, org))
        conn.execute("UPDATE oidc_boundary_flows SET state='revoked' WHERE org_id=? AND state IN ('pending','consumed','validated')", (org,))
        _emit(conn, org, actor, 'integration.revoke', row['policy_digest'], now)
        return dict(availability(), org_id=org, revision=row['revision']+1, policy_state='revoked')


def inspect_policy(conn, credential, org_id, *, now=None):
    org, now = team._org(org_id), team._now(now)
    with team._snapshot(conn):
        _admin(conn, credential, org, now)
        if not _ready(conn) or not conn.execute('SELECT 1 FROM oidc_boundary_policies WHERE org_id=?', (org,)).fetchone():
            return dict(availability(), org_id=org, revision=0, policy_state='unconfigured')
        row, policy = _policy_row(conn, org, active=False)
        state = row['state'] if _same(row['store_digest'], runtime_manifest._store_identity(conn)) else 'stale_store'
        return dict(availability(), org_id=org, revision=row['revision'], policy_state=state,
                    policy_digest=row['policy_digest'], policy=policy)


def _subject_hash(policy, subject):
    _need(_opaque(subject), 'invalid_subject')
    return _hash('subject', policy['issuer'], policy['client_id'], policy['tenant_claim'], policy['tenant_value'], subject)


def _member_revision(conn, org, member_id):
    # The existing append-only team role evidence records org-role changes.
    # A downgrade and upgrade back must not silently resurrect an old link.
    return conn.execute('''SELECT COUNT(*) FROM team_access_role_history
        WHERE org_id=? AND member_id=? AND registration_digest IS NULL''', (org, member_id)).fetchone()[0]


def _require_policy_revision(value):
    _need(_int(value, 1, 2**63-2), 'invalid_revision')


def link_member(conn, credential, org_id, member_id, subject, external_role, *, policy_revision,
                expected_revision, approve=False, now=None):
    """Explicitly map an existing active member; immutable identity pair, no JIT."""
    _need(approve is True, 'explicit_link_review_required')
    org, now = team._org(org_id), team._now(now)
    _revision(expected_revision)
    _require_policy_revision(policy_revision)
    with team._write(conn):
        actor = _admin(conn, credential, org, now)
        row, policy = _policy_row(conn, org, expected_revision=policy_revision)
        member = team._membership(conn, org, member_id, active=True)
        _need(_opaque(external_role, 128) and policy['role_map'].get(external_role) == member['org_role'], 'role_not_reviewed')
        digest = _subject_hash(policy, subject)
        link = conn.execute('SELECT * FROM oidc_boundary_links WHERE org_id=? AND subject_digest=?', (org, digest)).fetchone()
        _need(not link or link['member_id'] == member_id, 'subject_already_bound')
        _need(not conn.execute('SELECT 1 FROM oidc_boundary_links WHERE org_id=? AND member_id=? AND subject_digest<>?',
                               (org, member_id, digest)).fetchone(), 'member_already_bound')
        _need((link['revision'] if link else 0) == expected_revision, 'stale_link_revision')
        conn.execute('''INSERT INTO oidc_boundary_links VALUES (?,?,?,?,?,?,?,?,?)
             ON CONFLICT(org_id,subject_digest) DO UPDATE SET local_role=excluded.local_role,
             policy_revision=excluded.policy_revision,member_revision=excluded.member_revision,revision=excluded.revision,state=excluded.state,updated_at=excluded.updated_at''',
                     (org, digest, member_id, member['org_role'], row['revision'], _member_revision(conn,org,member_id), expected_revision+1, 'reviewed', now))
        conn.execute("UPDATE oidc_boundary_flows SET state='revoked' WHERE org_id=? AND (state IN ('pending','consumed') OR (state='validated' AND member_id=?))", (org,member_id))
        _emit(conn, org, actor, 'integration.configure', digest, now)
        return dict(availability(), org_id=org, member_id=member_id, subject_digest=digest,
                    revision=expected_revision+1, local_role=member['org_role'], link_state='reviewed')


def revoke_link(conn, credential, org_id, member_id, *, policy_revision, expected_revision, approve=False, now=None):
    _need(approve is True, 'explicit_link_review_required')
    org, now = team._org(org_id), team._now(now)
    _revision(expected_revision)
    _require_policy_revision(policy_revision)
    with team._write(conn):
        actor = _admin(conn, credential, org, now)
        _policy_row(conn, org, expected_revision=policy_revision)
        team._membership(conn, org, member_id)
        link = conn.execute('SELECT * FROM oidc_boundary_links WHERE org_id=? AND member_id=?', (org, member_id)).fetchone()
        _need(link and link['state'] == 'reviewed' and link['revision'] == expected_revision, 'stale_link_revision')
        conn.execute("UPDATE oidc_boundary_links SET state='revoked',revision=revision+1,updated_at=? WHERE org_id=? AND member_id=?", (now, org, member_id))
        conn.execute("UPDATE oidc_boundary_flows SET state='revoked' WHERE org_id=? AND (state IN ('pending','consumed') OR (state='validated' AND member_id=?))", (org, member_id))
        _emit(conn, org, actor, 'integration.revoke', link['subject_digest'], now)
        return dict(availability(), org_id=org, member_id=member_id, revision=expected_revision+1, link_state='revoked')


def _fresh():
    return secrets.token_urlsafe(32)


def _check_secret(value):
    _need(type(value) is str and re.fullmatch(r'[A-Za-z0-9_-]{43}', value) is not None, 'invalid_fixture_flow')


def _challenge(verifier):
    _check_secret(verifier)
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode('ascii')).digest()).decode('ascii').rstrip('=')


def begin_fixture(conn, credential, org_id, *, policy_revision, fixture_only=False, ttl_seconds=MAX_FLOW_TTL, now=None):
    """Local admin exercise; never start an external login or return a login URL."""
    _need(fixture_only is True, 'production_oidc_unavailable')
    org, now = team._org(org_id), team._now(now)
    _require_policy_revision(policy_revision)
    expiry = team._expiry(now, ttl_seconds, MAX_FLOW_TTL)
    state, nonce, verifier, binding = (_fresh() for _ in range(4))
    challenge, flow_id = _challenge(verifier), secrets.token_hex(16)
    with team._write(conn):
        _admin(conn, credential, org, now)
        row, policy = _policy_row(conn, org, expected_revision=policy_revision)
        # Bounded retention; expired flow IDs cannot be replayed if absent.
        conn.execute('DELETE FROM oidc_boundary_flows WHERE org_id=? AND expires_at<=?', (org, max(0, now-3600)))
        count = conn.execute("SELECT COUNT(*) FROM oidc_boundary_flows WHERE org_id=? AND state='pending' AND expires_at>?", (org, now)).fetchone()[0]
        _need(count < MAX_PENDING, 'too_many_pending_flows')
        conn.execute('''INSERT INTO oidc_boundary_flows VALUES (?,?,?,?,?,?,?,?,?,?,NULL,NULL,NULL,NULL,NULL)''',
                     (flow_id, org, row['revision'], _hash('state',state), _hash('nonce',nonce),
                      _hash('browser-binding',binding), challenge, now, expiry, 'pending'))
    # Separate hypothetical front-channel parameters from secrets explicitly
    # kept in protected process memory. NO redirect or token exchange occurs.
    return dict(availability(), org_id=org, flow_id=flow_id, expires_at=expiry,
                fixture_only=True, request={'response_type':'code', 'scope':'openid', 'client_id':policy['client_id'],
                    'redirect_uri':policy['redirect_uri'], 'state':state, 'nonce':nonce,
                    'code_challenge':challenge, 'code_challenge_method':'S256'},
                local={'code_verifier':verifier, 'browser_binding':binding})


def _checked_claims(result, policy, flow, now):
    # This is NOT a JOSE parser or verifier. A trusted fixture adapter returns
    # only a normalized ID-token claim subset + its fixture algorithm label.
    _need(type(result) is dict and set(result) == {'algorithm', 'claims'} and
          result['algorithm'] == policy['id_token_alg'], 'fixture_claims_invalid')
    claims = result['claims']
    required = _REQUIRED | {policy['tenant_claim'], policy['role_claim']}
    _need(type(claims) is dict and required <= set(claims) <= required | _OPTIONAL, 'fixture_claims_invalid')
    _need(claims['iss'] == policy['issuer'] and (claims['aud'] == policy['client_id'] or
          type(claims['aud']) is list and claims['aud'] == [policy['client_id']]) and
          ('azp' not in claims or claims['azp'] == policy['client_id']), 'fixture_claims_invalid')
    _need(_opaque(claims['sub']) and claims[policy['tenant_claim']] == policy['tenant_value'] and
          _opaque(claims[policy['role_claim']], 128), 'fixture_claims_invalid')
    role = policy['role_map'].get(claims[policy['role_claim']])
    _need(role in team.ROLES, 'fixture_claims_invalid')
    nonce, iat, exp = claims['nonce'], claims['iat'], claims['exp']
    _check_secret(nonce)
    _need(_same(_hash('nonce', nonce), flow['nonce_digest']) and _int(iat) and _int(exp) and
          flow['issued_at']-MAX_SKEW <= iat <= now+MAX_SKEW and now < exp and iat < exp <= iat+MAX_TOKEN_TTL and
          ('nbf' not in claims or _int(claims['nbf']) and claims['nbf'] <= now and claims['nbf'] < exp), 'fixture_claims_invalid')
    return _subject_hash(policy, claims['sub']), role, exp


def _current_link(conn, org, subject_digest, policy_revision, role):
    link = conn.execute('SELECT * FROM oidc_boundary_links WHERE org_id=? AND subject_digest=?', (org, subject_digest)).fetchone()
    _need(link and link['state'] == 'reviewed' and link['policy_revision'] == policy_revision and
          link['local_role'] == role, 'identity_not_reviewed')
    member = team._membership(conn, org, link['member_id'], active=True)
    _need(member['org_role'] == role and link['member_revision'] == _member_revision(conn,org,link['member_id']), 'identity_not_reviewed')
    return link


def complete_fixture(conn, org_id, *, state, browser_binding, code_verifier, code, redirect_uri,
                     fixture_only=False, trusted_fixture_verifier=None, now=None):
    """One-use offline exercise with trusted injected test adapter. NEVER authenticate.

    Callbacks must not deserialize or choose the verifier from client data.
    Unexpected verifier failure consumes the legitimate flow. No code/token or
    third-party error is persisted or attached to error messages.
    """
    _need(fixture_only is True and callable(trusted_fixture_verifier), 'production_oidc_unavailable')
    org, start = team._org(org_id), team._now(now)
    _check_secret(state); _check_secret(browser_binding)
    expected_challenge = _challenge(code_verifier)
    _need(_opaque(code, 2048), 'invalid_fixture_flow')
    state_digest = _hash('state', state)
    with team._write(conn):
        row, policy = _policy_row(conn, org)
        flow = conn.execute('SELECT * FROM oidc_boundary_flows WHERE org_id=? AND state_digest=?', (org, state_digest)).fetchone()
        _need(flow and flow['state'] == 'pending' and flow['policy_revision'] == row['revision'] and
              flow['issued_at'] <= start < flow['expires_at'] and redirect_uri == policy['redirect_uri'] and
              _same(flow['binding_digest'], _hash('browser-binding', browser_binding)) and
              _same(flow['challenge'], expected_challenge), 'invalid_fixture_flow')
        _need(conn.execute("UPDATE oidc_boundary_flows SET state='consumed' WHERE flow_id=? AND state='pending'", (flow['flow_id'],)).rowcount == 1,
              'invalid_fixture_flow')
        policy_revision, policy_digest = row['revision'], row['policy_digest']
    # No write lock while the protected *offline fixture* adapter is called.
    # It cannot be provided over the network. The public contract remains
    # blocked until a recognized adapter handles TLS/JOSE/discovery/exchange.
    try:
        result = trusted_fixture_verifier(policy=json.loads(_canonical(policy)), code=code,
                                          code_verifier=code_verifier, redirect_uri=redirect_uri)
    except Exception:
        raise OidcDenied('fixture_verifier_failed') from None
    finished = team._now(now)
    with team._write(conn):
        row, policy = _policy_row(conn, org, expected_revision=policy_revision)
        current = conn.execute('SELECT * FROM oidc_boundary_flows WHERE flow_id=? AND org_id=?', (flow['flow_id'], org)).fetchone()
        _need(_same(row['policy_digest'],policy_digest) and current and current['state'] == 'consumed' and
              current['policy_revision'] == row['revision'] and start <= finished < current['expires_at'], 'invalid_fixture_flow')
        digest, role, exp = _checked_claims(result, policy, current, finished)
        link = _current_link(conn,org,digest,policy_revision,role)
        expiry = min(exp,current['expires_at'])
        conn.execute("""UPDATE oidc_boundary_flows SET state='validated',member_id=?,subject_digest=?,link_revision=?,
                     local_role=?,validated_at=?,expires_at=? WHERE flow_id=? AND state='consumed'""",
                     (link['member_id'],digest,link['revision'],role,finished,expiry,flow['flow_id']))
        return dict(availability(), org_id=org, flow_id=flow['flow_id'], fixture_state='validated', fixture_only=True,
                    member_id=link['member_id'], local_role=role, expires_at=expiry, authenticated=False,
                    signature_verified=False)


def inspect_fixture(conn, credential, org_id, flow_id, *, now=None):
    """Admin-only fixture evidence read; returned data confers no authority."""
    org, now = team._org(org_id), team._now(now)
    _need(type(flow_id) is str and re.fullmatch(r'[a-f0-9]{32}',flow_id), 'invalid_fixture_flow')
    with team._snapshot(conn):
        _admin(conn, credential, org, now)
        row, _ = _policy_row(conn, org)
        flow = conn.execute('SELECT * FROM oidc_boundary_flows WHERE org_id=? AND flow_id=?', (org,flow_id)).fetchone()
        _need(flow and flow['policy_revision'] == row['revision'] and flow['issued_at'] <= now < flow['expires_at'], 'invalid_fixture_flow')
        _need(flow['state'] == 'validated' and flow['validated_at'] <= now, 'invalid_fixture_flow')
        link = _current_link(conn, org,flow['subject_digest'],row['revision'],flow['local_role'])
        _need(link['revision'] == flow['link_revision'] and link['member_id'] == flow['member_id'], 'identity_not_reviewed')
        return dict(availability(),org_id=org,flow_id=flow_id,fixture_state='validated',fixture_only=True,
                    member_id=flow['member_id'],local_role=flow['local_role'],expires_at=flow['expires_at'],
                    authenticated=False,signature_verified=False)


def quarantine_after_restore_in_transaction(conn, *, now=None):
    """Trusted copy only: revoke all inherited reviews and pending evidence."""
    _need(conn.in_transaction, 'transaction_required')
    if not _ready(conn):
        return {'present': False, 'policies_revoked':0, 'links_revoked':0, 'flows_revoked':0}
    now = team._now(now)
    policies = conn.execute("UPDATE oidc_boundary_policies SET state='revoked',revision=revision+1,updated_at=? WHERE state='reviewed'", (now,)).rowcount
    links = conn.execute("UPDATE oidc_boundary_links SET state='revoked',revision=revision+1,updated_at=? WHERE state='reviewed'", (now,)).rowcount
    flows = conn.execute("UPDATE oidc_boundary_flows SET state='revoked' WHERE state<>'revoked'").rowcount
    return {'present':True,'policies_revoked':policies,'links_revoked':links,'flows_revoked':flows}
