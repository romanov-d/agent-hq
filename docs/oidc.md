# OIDC / SSO boundary (roadmap #72)

**Status: reviewed local configuration and offline protocol exercises only. Real SSO is blocked.**

Agent HQ does not include a mature OIDC client/JOSE verifier in this candidate.
No external identity provider was provisioned or contacted. The audited local
Python environment contained generic cryptographic primitives, not an installed
OIDC client or JWT verification stack. Generic cryptography is not a substitute
for a reviewed protocol implementation. This module deliberately has no JWT
parsing or signature verification, discovery, network requests, IdP credentials,
login route, browser redirect, cookie, refresh token or session issuance. The
existing single-owner private TLS UI and local team authentication stay unchanged.

## Review and trust boundaries

| Layer | Current contract |
| --- | --- |
| Local admin | Existing `team_access` credential must authorize `members.manage` in the exact organization. Configuration, link, and revocation also require explicit approval and expected revisions. |
| Provider configuration | Exact issuer, client ID, registered redirect URI, authorization/token/JWKS endpoints, algorithm and named tenant/role claims; only declarative configuration. No discovery or network fetch. |
| Identity | An administrator reviews one explicit issuer/client/tenant/subject mapping into an **already active**, same-organization local member. An IdP email, name, or role cannot create an account, change a role, grant a project, or authenticate by itself. |
| Offline exercise | The existing local admin can prepare a short-lived, single-use fixture. A protected trusted in-process **test adapter** returns a normalized fixture claim subset. Agent HQ rechecks all policy values and current local membership. |
| Evidence | A successful exercise is labeled `fixture_only:true`, `authenticated:false`, `signature_verified:false`, `authorization_granted:false`, `credentials_issued:false`. It is not a login, bearer, session, or reusable proof. |

An injected callable is not evidence that cryptography has been performed. It
is a trusted test seam. Never accept a verifier, a fixture approval flag, a
clock override, arbitrary claims, or fixture output through HTTP or untrusted
application input. Never wire this module directly into an authentication
route. All `availability()` responses remain blocked for production, including
on a machine where a suitable library may later happen to be installed.

## Reviewed local policy

`agenthq.oidc_boundary.validate_policy(policy)` validates a narrow, versioned
configuration. For instance, this is a purely syntactic **non-live** specimen:

```json
{
  "schema": "agenthq.oidc-policy/v1",
  "issuer": "https://identity.example.test/tenant",
  "client_id": "hq-example",
  "authorization_endpoint": "https://identity.example.test/oauth/authorize",
  "token_endpoint": "https://identity.example.test/oauth/token",
  "jwks_uri": "https://identity.example.test/oauth/jwks.json",
  "redirect_uri": "https://hq.example.test/auth/callback",
  "id_token_alg": "RS256",
  "tenant_claim": "tenant_id",
  "tenant_value": "example-tenant",
  "role_claim": "hq_role",
  "role_map": {"staff": "viewer", "reviewers": "reviewer"}
}
```

- URLs must be exact canonical HTTPS DNS-name literals without credentials,
  queries, fragments, encoded aliases, unsafe path segments, or wildcard
  redirects. The three distinct provider endpoints must share the reviewed
  issuer origin. External endpoint origins and localhost/IP callbacks are not
  supported by this first web-client profile. This validates data; it does not
  establish endpoint ownership, certificate trust, or DNS safety.
- `id_token_alg` is pinned to one of `RS256` or `ES256` for the *future* verified
  profile. This label is not a signature check. Unsigned/HS tokens and arbitrary
  algorithm negotiation have no fixture acceptance path.
- Each local organization gets one reviewable provider policy. Even separate
  tenants cannot share an issuer/client pair between organizations in this
  conservative first profile. Provider role names map only to existing local
  roles (`viewer`, `reviewer`, `operator`, `admin`). Nothing changes team grants.
- Tenant and role claim names are distinct from reserved standard claim names.
  Subject is an exact stable issuer-local identifier, not email or display name.
  No client secret field is accepted. Additional unknown fields are rejected.

```python
from agenthq import oidc_boundary as oidc

# conn is a durable local Agent HQ store, and manager is an already authorized
# local admin credential. The policy object is explicitly reviewed first.
review = oidc.configure(conn, manager, org_id, policy,
                       expected_revision=0, approve=True)
# The local admin has separately verified the intended provider identity and
# confirms the existing active member. This function does not verify the IdP.
link = oidc.link_member(conn, manager, org_id, member_id,
                       approved_subject, "staff",
                       policy_revision=review["revision"],
                       expected_revision=0, approve=True)
```

`inspect_policy` is restricted to that organization's current administrator. A
configuration state of `reviewed` describes local approval only, not a live SSO
connection. Configuration mutations and link changes are transactional and use
parameterized SQL, exact revisions, and the existing scoped audit ledger
(`integration.configure` / `integration.revoke`). The audit target is a
configuration or subject digest, not a raw provider identifier or claim body.

`link_member` keeps a member/subject pair immutable within the local
organization. It records the approved local organization role and current
append-only team org-role evidence count. Changing a member's role and changing
it back does not resurrect the old identity review. An explicit fresh review is
required. No JIT provisioning, domain-based admission or group-based grant
exists. A changed provider identity that changes the subject hash requires a
new reviewed local member; the old subject cannot be silently reattached.

## Offline fixture state machine (internal tests only)

`begin_fixture(conn, credential, org_id, policy_revision=...,
fixture_only=True)` requires the local admin credential. It returns:

- `request`: hypothetical authorization-code parameters, exact redirect/client,
  OpenID scope, freshly generated state and nonce, and an S256 challenge;
- `local`: confidential code verifier and an independent 256-bit browser-context
  binding, intended for protected process memory only in this test harness;
- `flow_id` and expiry (up to five minutes), `production_login_available:false`.

These are **not a real login URL or credentials**. No request is made. Do not
log even fixture secrets, and do not render them as dashboard evidence. State,
nonce, binding, and subject are domain-separated SHA-256 digests in local
storage; raw verifier, authorization code, ID/access/refresh token, and raw
subject/claims are never stored. A subject hash is a pseudonymous local index,
not guaranteed anonymity for low-entropy identifiers. Backups and DB access
must still be restricted.

`complete_fixture` accepts an exact state, protected browser binding, code
verifier, opaque test code, exact redirect URI, and an injected trusted fixture
verifier. The callable receives only the reviewed policy and test exchange
parameters. It returns a fixture `{"algorithm": ..., "claims": {...}}` object.
It must not be a public hook, a JWT decoder, or a mechanism to verify itself.
The module does not claim that its callback is an actual IdP token exchange.

The state is consumed atomically before the fixture adapter is invoked. One of
six concurrent callback attempts wins; a failed/invalid verified callback is
also consumed. A wrong state/binding/verifier/redirect cannot consume the valid
flow. After the adapter returns, the current store identity, policy revision,
flow expiry, policy digest, local subject link, link revision, member state and
role are checked again. Any policy or link mutation that races the callback
invalidates pending flows. Unknown/missing claims, issuer, audience/authorized
party, expired/future timestamps, unexpected tenant/role, nonce mismatch, or
unmapped/disabled member are rejected. Only single exact audience is accepted
(string or singleton array); `azp`, if supplied, must equal the client. This is
strictly narrower than the general OIDC protocol.

`inspect_fixture` is a local-admin-only evidence read. It rechecks expiry,
policy/link revisions and active membership. The returned dictionary is data,
not an authentication input, and is rejected by `team_access.authorize`.
There is no code path in this module which inserts into the team credential,
membership, grant, or review-decision tables.

A local fixture verifier may raise an exception; the response is a fixed
`fixture_verifier_failed` reason, without propagating the provider-like text or
secret. The fixture counter limits pending flows per organization to 16. Expired
flow history older than one hour is pruned when beginning a new exercise; this
test registry is not an authoritative login audit.

## Revocation and restore

- `revoke_link` requires explicit admin approval, current policy/link revisions.
  It revokes that mapping, related validated evidence and pending exercises.
  The existing local member credential and project grants are separate and are
  not modified. To revoke the actual local account, use `team_access`.
- `revoke_policy` disables that review and all associated link/flow evidence.
  Reconfiguring increments the revision and invalidates previous mappings.
- The marker `meta['oidc-boundary/1'] == '1'` governs exactly three tables:
  `oidc_boundary_policies`, `oidc_boundary_links`, `oidc_boundary_flows`.
  A missing/wrong marker with tables, incomplete schema, or changed columns
  fails closed. The policy binds to the durable store identity. A copied store
  cannot silently reuse the original policy review.
- `quarantine_after_restore_in_transaction(conn, now=...)` is only for the
  trusted restored copy. It atomically and idempotently revokes inherited
  policy/link reviews and flow evidence, incrementing review revisions without
  reassigning identities. No original store or actual IdP is modified. Existing
  team credential quarantine remains necessary. The caller must abort restore
  on any error; this module exposes no restore UI or public route.

## Actual SSO still requires a separate integration gate

1. Pin and review a maintained OIDC/OAuth/JOSE client/library with a supported
   version and test it against a real local fixture authorization server. Reject
   unverified software/adapter availability. Use TLS verification, a reviewed
   exact issuer, strict metadata discovery/JWKS retrieval, algorithm allowlist,
   key selection/rotation, and protocol-library signature/token validation.
   Never implement custom JWT signature or key trust handling.
2. Implement a real authorization-code exchange with S256 PKCE, registered
   redirect, issuer/mix-up defenses, CSRF/session binding, exact token response
   validation, nonce/audience/expiration checks, one-use codes, and bounded
   failure/rate/timeout handling. Production callbacks must accept no fixture
   flags or injected verifiers. No redirect, network route, or remote login is
   currently implemented here.
3. Explicitly review the actual organization's issuer/client/tenant and stable
   subject mapping, including membership recovery, role changes, revocation,
   inability to self-elevate, key rotation and supported logout. Define secure
   server-side session binding to the existing current team grants. Session
   expiry, revocation, project roles, independent-review rules, and restore
   quarantine must be checked at every protected effect, not cached from login.
   No IdP-derived authority can override the existing team policy.
4. Provide a secure credential storage mechanism, dedicated private TLS host,
   safe proxy/session boundary, local owner recovery and independent negative
   cross-tenant/concurrency/restore tests. Test with an authorized real IdP
   deployment before presenting the feature as available.

## Verification

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p test_oidc_boundary.py -v
```

All tests use disposable local SQLite and synthetic claims. They exercise policy
schema, tenant and subject mapping, role/credential boundaries, cryptographic
random state/nonce and standard S256 challenge, callback binding/replay and
concurrency, malformed/expired/forged fixture claims, revocation during callback,
role downgrade-and-upgrade, expiry, no secret persistence, audit rollback and
restore copy quarantine. They do **not** validate a real login, a signed JWT, a
provider's network, or any production OIDC implementation.

Primary references for the later protocol integration:

- [OpenID Connect Core 1.0, authorization-code ID token validation §3.1.3.7](https://openid.net/specs/openid-connect-core-1_0.html#IDTokenValidation)
- [RFC 7636, Proof Key for Code Exchange, §4](https://datatracker.ietf.org/doc/html/rfc7636#section-4)
- [RFC 9700, OAuth 2.0 Security Best Current Practice, §§2.1 / 4.4](https://datatracker.ietf.org/doc/html/rfc9700)
