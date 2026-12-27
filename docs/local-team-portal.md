# Local team portal foundation (opt in)

This is the separate **local team API and optional read-only dashboard** (including a separate typed administration API), not a public hosted
team service or a full collaborative editor. Existing owner dashboard and terminal
workflows are unchanged. No external identity provider, OAuth, worker, remote
access, public proxy or chat/model dispatch is enabled here.

## Start from a private workspace

Use an existing, migrated owner workspace database in a directory owned by the
current OS user (0700); the SQLite file and any companions must be private
(0600). Use absolute paths. Never open an unfamiliar production database just
to try the commands: initialize a disposable workspace first. Trusted local
owner authority means ownership of that file, not a flag accepted over HTTP.

Provision once from the local terminal:

```sh
python3 -m agenthq.team_provision --db "$DB" --org engineering bootstrap \
  --owner-authorized --out "$PRIVATE_DIR/admin.json"
python3 -m agenthq.team_provision --db "$DB" --org engineering admit \
  --owner-authorized --project 1
```

The first command writes a new 0600 credential file, never the credential to
stdout. Admission prompts without echo for the administrator credential and
exact current project registration token. Admission does not grant project
rights. Use the existing `agenthq.team_admin` inspect/role/invite flows for
explicit project grants (including the administrator if they need data).

Start the separate service with a certificate trusted by your local client and
its private key. No host option, no system trust modification, no auto-start.

```sh
python3 -m agenthq.team_portal_server --enable-local-team --db "$DB" \
  --cert "$CERT" --key "$PRIVATE_KEY" --port 7790
```

The server binds `https://127.0.0.1:7790`, requires TLS 1.2+, and implements the
following typed endpoints. The client must verify the TLS certificate; do not
turn verification off. Run the same command with `--dashboard` to enable the built-in UI at
`https://127.0.0.1:7790/api/team/ui`. By default all UI paths remain disabled.
Team clients must not
place secrets in shell arguments, URLs, logs, localStorage or public files.

| Method | Path | JSON body / headers |
| --- | --- | --- |
| POST | `/api/team/login` | `org_id`, existing team `credential` |
| POST | `/api/team/activate` | `org_id`, one-time invitation as `credential` |
| POST | `/api/team/session` | empty; `X-HQ-Team-UI: 1` |
| GET | `/api/team/projects` | empty; returns current explicitly granted inventory |
| POST | `/api/team/report` | `project_refs` array of exact ID + registration digest, optional UTC window; `X-HQ-CSRF` |
| POST | `/api/team/members` | explicit administration `action` described below; `X-HQ-CSRF` |
| POST | `/api/team/brand` | explicit appearance `action` described below; `X-HQ-CSRF` |
| POST | `/api/team/logout` | empty; `X-HQ-CSRF` |

Every POST requires the exact same-origin `Origin` header; requests are bounded
and do not trust forwarding headers. Login yields an opaque `__Host-HQTeamSession`
Secure, HttpOnly, SameSite=Strict cookie plus a CSRF nonce. It never echoes the
team access credential. The in-memory session expires within 30 minutes and
cannot outlast its underlying access credential. Each data query revalidates
current membership and grants; owner-only project data, raw registration tokens,
repository paths and private billing are not returned. Empty selection is not
all projects. The existing scoped access/audit ledger is authoritative.

Existing team access credentials permit repeat sign-in until they expire or are
revoked. Local admin can create an invitation using `team_admin invite` or the explicit local members API. For
repeat sign-ins, consume that invitation through `team_admin activate` into a
private credential file, then use `/login`. Browser-only `/activate` consumes the
invitation and grants a single bounded session; it does not issue a reusable
browser credential. Logout revokes invitation-owned access; logout from an
existing credential ends only the browser session. For now, browser-only
activation has no account recovery/reissue flow. Restart clears memory-only
sessions; invitation-issued access then expires naturally, and no raw secret is
persisted by the portal. Explicit logout and normal member revocation are
recorded by the existing audit ledger; session timeout/server restart is not a
separate audit event. Already-started reads may finish before a subsequent
revocation; new requests are denied under revoked authority. Started browser
writes and explicit logout are locally ordered; the write transaction checks the
current administrator role and exact grants independently of the session.

The optional dashboard supports existing-credential sign-in, one-time invitation
activation, current scoped project selection, known 7/30/90-day observed
activity reports, refresh and confirmed sign-out. No private data is stored in
browser storage. Workspace details are cleared on observed authority changes,
offline or hidden state; refresh revalidates the current membership and grants.
It displays current project counts separately from interval observations. It does
not combine source-specific tokens or show private billing. Use the existing
terminal administration flows or typed local administration API to create invitations, modify roles and revoke
access. Management and shared appearance controls are API-only here; no member/task/review editing, SSO, tenant-custom appearance UI or remote
account management is connected to the optional dashboard.

This is a trusted local machine service, not an isolation boundary from another
process with the same OS identity. Loopback cookies are host-scoped, not
port-scoped; do not run untrusted services or expose the interface via tunneling
or reverse proxy. No SSO, hosted multi-tenancy, team management UI, persistent
browser sessions, user recovery, shared-source browsing or deployment is claimed.


## Explicit administration API (local only)

Every request is made by the current authenticated browser session with the
exact same-origin `Origin` and current `X-HQ-CSRF`. An admin is determined by
current organization membership, never by a request-supplied actor, organization
or authority. There is no separate permission store. All role/project updates
and their immutable audit evidence use the existing native transaction. The
terminal path remains available, including initial owner admission.

`POST /api/team/members` is organization-admin-only and accepts one action:

| Action | Required input beyond `action` | Optional input |
| --- | --- | --- |
| `list` | none | `after` member ID, `limit` (1–100), `project_ref` |
| `inspect` | `member_id` | `project_ref` |
| `invite` | `role`, `apply: true` | `project_grants`, `ttl_seconds` (default 3600, up to 7 days) |
| `set-org-role` | `member_id`, `revision`, `role`, `apply: true` | none |
| `set-project-role` | `member_id`, `revision`, `role`, `project_ref`, `apply: true` | none |
| `remove-project-role` | `member_id`, `revision`, `project_ref`, `apply: true` | none |
| `revoke-member` | `member_id`, `revision`, `apply: true` | none |

Role values: `viewer`, `reviewer`, `operator`, `admin`. `project_ref` is
`{ "project_id": ID, "registration_digest": DIGEST }`, obtained through the
live granted inventory (initial administrator project access can be granted
via the existing terminal path). A project grant entry uses those same keys
plus its independent project `role`. The server resolves the raw scope token
inside the same transaction, checks exact tenant-owned current registration,
and never sends it to the client. Admitting a project still does not grant
implicit access to its data. Role changes use the current `inspect` revision;
revoke-member revokes pending invitations or active member credentials and
preserves the role history. The last active administrator cannot be removed.
A stale revision receives HTTP 409; inspect and explicitly review again.

An invite response alone contains the newly issued one-time `invitation`
secret and `delivery: copy_once`. Deliver it only to the intended member; the
server stores only its hash, and roster/inspect expose lifecycle timestamps and
status, never the invitation or hash. No email or outbound communication is
sent. Keep that value only transiently; do not put it in a URL, logs or browser
storage. If delivery/response is lost, inspect and revoke the pending member
before creating a replacement; never automatically retry an invitation write.
Revoking a pending member revokes its invitation; revoking an active member
revokes its access. Browser-only activation still has no recovery/reissue path.

`POST /api/team/brand` uses the existing versioned local shared appearance:

| Action | Input beyond `action` | Authority |
| --- | --- | --- |
| `view` | none | any current organization member |
| `preview` | `expected_revision`, `theme`, `brand` | organization admin |
| `apply` | same three fields, `reviewed_digest`, `apply: true` | organization admin |

View returns current revision and normalized defaults; preview returns a
canonical `proposal` and `reviewed_digest` without committing. Apply validates
the exact digest, revision and current admin in the existing update transaction.
A stale edit receives HTTP 409. Setting both theme and brand to `null` is an
explicit reset. Existing `agenthq.appearance/v1` palette/contrast rules and
`agenthq.branding/v1` bounded title, metadata-free canonical PNG logo/banner
validation are unchanged. No external image URL is fetched, no personal
appearance or policy is modified. `local_shared_defaults_available` describes
read/write access to the shared local revision, not remote synchronization.
The optional dashboard does not render custom brand imagery or provide editor
controls yet. This API has no SSO, public ingress or hosted account claims.
