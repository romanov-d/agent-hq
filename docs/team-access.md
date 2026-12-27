# Local authenticated team access (#58)

`agenthq.team_access` provides the separately testable local multi-organization authorization core. It does not expose a server route, change the existing single-owner dashboard, implement login UI or OIDC, configure network listeners, or make the legacy dashboard safe to publish. Actual authenticated HTTP/session/SSO integration (#72), remote worker identity, and reviewed audit wiring for all existing mutations remain separate. Use only a trusted local process and disposable test database until that boundary is implemented.

## Explicit trust boundaries

- A trusted local **owner** explicitly bootstraps a new organization and first admin via `bootstrap(conn, org_id, owner_authorized=True)`. Existing organizations cannot be bootstrapped again. The boolean is a required explicit assertion in the trusted local owner operation, **not an authorization token** or an HTTP form parameter. Never expose it to an unauthenticated route. There is no implicit owner/admin bypass of project membership or other tenants.
- New project admission requires both the current authenticated organization admin and separate explicit trusted local-owner authorization. `register_project(conn, admin_credential, org_id, project_id, scope_token, owner_authorized=True)` binds the exact live registration. A project ID or repository path alone is insufficient. New projects do not implicitly grant any member access, including the registering organization admin. Grant access explicitly afterward.
- The DB stores a domain-separated digest of the immutable project-registration token and persistent numeric-ID tenant ownership. A registration/ID bound to a tenant cannot be reassigned to another tenant, even after project deletion/recycled ID/path change. Same-org re-registration requires new explicit owner admission and new explicit grants. Old grants and invitations do not follow a replacement. This deliberately forbids cross-tenant transfer rather than accidentally exposing legacy project rows; build a separate reviewed transfer/migration workflow if needed. Project registrations with an earlier audit stream bound to another namespace cannot be silently reassigned either.
- The core hashes 256-bit random opaque invitation and access credentials using domain-separated SHA-256. It stores only credential digests, membership IDs, times and states; no email/login password, access-token plaintext, external API key, raw scope token, task body or transcript in team tables/audit. The one-time returned credential or invitation must be handed to its intended recipient privately. Never log the full return object, paste bearer keys in tasks or screenshots, put them in environment URLs, or persist plaintext credentials in browser local storage. A trusted local caller must verify recipient identity before handoff. This prototype does not implement a real external IdP, account recovery, rate limiting, MFA, cookies/CSRF or TLS transport.

## Separate organization and project roles

Every member has a declared organization role. `admin` can administer that organization (invite, revoke, change org roles, grant project roles, owner-approved project registration, organization counts and organization audit verification). Other organization roles have only `org.read` for their own authenticated context. This is independent of explicitly scoped project grants. Organization administration is not project data access. A project-only admin cannot administer organization memberships or register another tenant's project. Organization admin downgrade does not silently remove separately granted project roles; revoke the grant or membership too if intended.

| Project role | Permissions within exact registered project |
| --- | --- |
| viewer | `project.read`, `project.counts` |
| reviewer | viewer plus `review.read`, `review.decide` (independent author required) |
| operator | viewer plus `mission.write`, `job.enqueue`, `job.dispatch`, `job.cancel`, `review.submit` |
| admin | viewer, reviewer and operator capabilities plus `project.configure`, `policy.configure`, `budget.configure`, `audit.read`; still no self-review or implicit tenant-wide access |

These are typed authorization decisions, not implementations of the authorized operation. Project read permission requires every downstream query to be constrained to the exact authorized project. It does not authorize returning the broad legacy dashboard state or credentials. Unknown permissions, missing grants, malformed/expired/revoked credentials, cross-org/project lookup, stale registration and mismatch all fail closed. No client-provided actor or role is accepted as evidence.

## Local operations

The existing [team admin CLI](team-admin-cli.md) lists members, changes or revokes organization and project roles with exact reviewed revisions, and issues or activates one-time invitations without exposing secrets in command arguments or output. It uses the existing authenticated administrator/member authority, never a browser-supplied actor. For task/review collaboration use [team work CLI](team-work-cli.md). Local-only; remote browser administration and identity-provider deployment are separate work.

## Invitation and credential lifecycle

Illustrative actions from a trusted local caller (tokens and real IDs intentionally not hardcoded):

```python
from agenthq import team_access as teams

# Owner-only bootstrap once; securely retain result['credential'] privately.
result = teams.bootstrap(conn, 'example-org', owner_authorized=True)
# Owner explicitly approves admitting a live registration, and caller verifies
# authenticated org admin. No implicit project grants are created.
teams.register_project(conn, result['credential'], 'example-org', pid, scope_token,
                       owner_authorized=True)
teams.change_project_role(conn, result['credential'], 'example-org', pid, scope_token,
                          result['member_id'], 'admin')
# Org invite, with immutable initial per-project role grants. The returned
# invitation is presented privately to the intended member; never log it.
invitation = teams.invite(conn, result['credential'], 'example-org', 'viewer',
    project_grants=[{'project_id': pid, 'scope_token': scope_token, 'role': 'reviewer'}])
# Recipient activates one time, getting their own separate opaque credential.
recipient = teams.activate(conn, 'example-org', invitation['invitation'])
```

Invitations default to one hour, bounded to 7 days; access credentials default to 24 hours, bounded to 30 days. Expiry is strict (`issued_at <= now < expires_at`), and the injected `now=` test/trusted clock override is not caller-controlled HTTP data. Activation is an atomic one-use transition; wrong organization, replaced-project invitation, expired/used token or revoked membership cannot activate. Pending invitations have fixed roles and initial grants; revoke and issue a new invitation if those need to change. Active members' grants and org role can be changed by an authenticated org admin, effective on the next authorization in the same mutation transaction. Member revocation invalidates all existing access and pending invitations and keeps the tombstone. No stale principal dictionary can be reused as authentication.

`rotate_access(conn, credential, org_id, ttl_seconds=...)` atomically revokes the old access token and returns a fresh one. `revoke_access` logs out that token. Revoking or demoting the last active org admin member is denied; concurrency uses `BEGIN IMMEDIATE` so two concurrent demotions cannot remove both admins. Lost or expired credentials cannot be recovered through a token guess or a second bootstrap. This intentionally narrow local core lacks account recovery/login refresh; ensure a trusted admin remains with a usable credential, and build authenticated account recovery/IdP before production. An explicit logout/expiration could otherwise leave a local prototype without a usable admin credential.

## Authorization and current operation fencing

```python
# Read-only permission check from an actual bearer credential; returned identity
# is derived from the DB, not an authority that may be cached for later writes.
principal = teams.authorize(conn, recipient['credential'], 'example-org',
                            'project.counts', project_id=pid, scope_token=scope_token)
counts = teams.project_counts(conn, recipient['credential'], 'example-org', pid, scope_token)
# For a real authorized SQLite mutation, the caller owns BEGIN IMMEDIATE and
# verifies permissions, exact object ownership and operation-specific lease/
# reviewed action fencing in the SAME transaction:
principal = teams.authorize_in_transaction(conn, credential, 'example-org',
                    'job.enqueue', project_id=pid, scope_token=scope_token)
# Write only the authorized object within this exact scope; append appropriate
# audit evidence using verified principal['actor_id'] / principal['role'].
# Commit together; rollback on any error. Never perform arbitrary side effects.
```

Write-oriented team APIs have explicit commit-owning wrappers; `bootstrap_in_transaction`, `register_project_in_transaction`, `invite_in_transaction`, `activate_in_transaction`, `change_org_role_in_transaction`, `change_project_role_in_transaction`, `revoke_member_in_transaction`, `submit_review_in_transaction` and `decide_review_in_transaction` join a trusted caller's same SQLite write transaction. Caller-owned transactions must hold `BEGIN IMMEDIATE` for mutations and roll back on every failure. A successful read permission check outside a later write transaction cannot protect against intervening revoke, role changes or project rebind. Authenticate again within the write transaction. No authorization caching, URL/actor claims, raw token in principal output or global dashboard data return.

`project_counts` is a consistent snapshot returning only counts from the exact attested mission creation registration (missions, mission tasks, attempts) and exact team review registration (subjects/decisions). Legacy or rebound missions are excluded, never inferred from the numeric project ID. The ordinary board has no historical registration attestation; `counts.board_tasks` is therefore `null` (unavailable, not zero), even for a newly admitted project. `coverage` declares these limitations. The solo local-owner board is unchanged. `org_counts` is admin-only and returns only membership state counts and live registered project count for the authenticated organization. No project names, paths, task text, member lists, credentials or other tenants' aggregates are returned. This is not a general analytics implementation or a shortcut to expose the legacy unscoped API.

## Independent review and atomic audit

The synthetic authorization proof for review is not the existing mission proof workflow. `submit_review` requires `review.submit` and binds an immutable subject ID (positive integer or non-secret 32/40/64 lowercase hex identifier, never raw credential or registration token) to the authenticated author in the exact project. `review.decide` requires a previously recorded exact subject and a different authenticated member ID, even for an admin. `decide_review` records one immutable accepted/changes decision and rejects altered/duplicate decisions by a different actor. Promotion of a submitter to admin cannot make self-review valid. Real integration must bind the submitter from the trusted actual reviewed checkpoint/operation and enforce existing proof/version fencing; a distinct synthetic member is not proof of two distinct humans or of a passed test. Do not equate this local review record with merge or production acceptance.

Organization creation, invitation, activation, session rotation/revocation, project registration, membership/role/grant changes and independent review actions append `audit_ledger` mutation evidence in the **same SQLite transaction**. Current actor and effective role come from credential-backed authorization (or explicit trusted local owner bootstrap) and not a client assertion. If the audit append fails, the whole role mutation rolls back. Role transitions also retain nonsecret typed previous/new roles and a random evidence nonce keyed to a domain-separated role-event ID committed into the audit hash chain. `verify_role_history(conn,credential,org_id,project_id=...,scope_token=...,trusted_anchor=...)` requires exact org/project audit permission, verifies the ledger and confirms every marked role-event commitment, rejects missing/altered/orphaned role evidence, returns only count/verification status. The independently preserved audit anchor is still required to detect an administrator rewriting the entire DB. Audit storage is not tamper-proof and no offsite backup is made by this module. Role-history and registration immutability guards are protection against accidental ordinary SQL mutation; a DB owner can alter schema.

No tokens are in audit events. There is no automatic external logging, sharing, mail or provider call. If future HTTP middleware logs request headers, disable bearer-token logging there independently. Never expose audit stream exports directly from an unauthenticated or legacy broad-state route; use #59's scoped export under verified permissions. Existing queue/runner/audit paths are not automatically protected by this new module until integrated. A real networked deployment remains explicitly blocked pending identity/session/transport/rate-limit/endpoint integration and independent penetration tests.

## Verification

```sh
python3 -m unittest discover -s tests -p test_team_access.py -v
python3 -m unittest discover -s tests -p test_audit_ledger.py -v
```

Disposable SQLite fixtures exercise two organizations × two projects × all four roles and all typed role permissions; deny cross-tenant project/member guesses and project-only-admin escalation; owner-only registration/bootstrap; current authorization after downgrade, grant removal, credential rotation and membership revoke; one-use invitation/expiration, stale scope/ID reuse and last-admin races on independent connections; self-review denial after promotion; raw credential/scope-token exclusion from team storage and audit exports; atomic mutation rollback on audit failure, role-transition hash commitment and exact aggregate counts. No real user DB, OIDC/SSO, network traffic, externally authenticated identities, server route or public exposure is exercised or claimed.

## Restore quarantine

A trusted backup/restore caller invokes quarantine_after_restore_in_transaction(conn) **inside the new isolated copy's restore transaction**, before making that copy available. Never call it on the live source. It recognizes the complete exact team table group and expected column names; absent team state is a no-op, partial/unknown team schema or missing audit prerequisite fails closed. It revokes all inherited unrevoked access credentials and unconsumed/unrevoked invitations, including expired ones, verifies update counts and that no inherited authority remains, preserves consumed invitations, members, roles, project grants, review records and role/audit history. One backup.restore audit event per affected organization is appended under the dedicated trusted restore-local-system actor with role system, not a member identity. Repeated quarantine is idempotent and produces no duplicate event. The caller must roll back and keep the copy unavailable on any failure. A restored copy is intentionally inaccessible through old credentials; explicit reviewed owner re-enrollment/recovery is separate and not silently invented by the restore path.
