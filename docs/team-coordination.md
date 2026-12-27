# Shared handoffs, decisions and blockers (#87 local foundation)

This is a credential-backed **local** SQLite coordination layer using existing
`team_access` project grants. Not a real multi-user ingress, SSO, team chat,
cloud sync, execution endpoint, delivery service or public dashboard. No routes,
UI, provider calls, outbound notifications, account changes, or worker/issue
updates are added. Existing local `workspace_records` worker messages, decision
nodes, artifact metadata and task history are read as explicit references; they
are not overwritten, automatically published, or migrated into shared records.

## API

```python
from agenthq import team_coordination as coord

record = coord.create(conn, member_credential, org_id, project_id, scope_token,
    kind="handoff", source={"kind": "task", "id": task_id},
    title="Review needed", note="Inspect the recorded checkpoint",
    recipient_id=recipient_member_id, request_id=unique_opaque_request_hex,
    allow_share=True)
ack = coord.transition(conn, recipient_credential, org_id, project_id, scope_token,
    item_id=record["item_id"], expected_revision=record["revision"],
    action="acknowledge", request_id=another_opaque_request_hex, allow_change=True)
queue = coord.list_items(conn, member_credential, org_id, project_id, scope_token,
    kind="blocker", state="open", limit=25)
revisions = coord.history(conn, member_credential, org_id, project_id, scope_token,
    item_id=record["item_id"])
```

The caller must validate the user and retain their actual opaque credential
privately. Use the existing exact `team_access` org/project admission and grant
workflow, not a local collection label or numeric project ID as authority. Every
operation reauthenticates in its **own** `BEGIN IMMEDIATE` transaction (reads use
consistent read snapshot), evaluates live registration and role, and uses the
server-observed actual time. No cached principal, caller-supplied actor or
caller-supplied clock. No shared transaction wrapper exposed; do not invoke a
mutation inside a pre-existing transaction. Schema initialization only after
verified authority/explicit operation. Raw tokens and credentials never enter
this table or its audit records; internal notification and receipt metadata is
scoped to org/project/current registration/durable store. No implicit publication
from existing worker/knowledge data.

### Sharing and provenance

`kind`: `handoff`, `decision`, or `blocker`. `source` is a strictly typed pointer:

- `{kind:'task', id:MISSION_TASK_ID}` resolves the exact immutable mission
  creation-registration scope. Optional `artifact_id` references an existing
  recorded `workspace_nodes` artifact; it must match the source task's actual
  latest attempt checkpoint SHA, recorded artifact file metadata shape and
  source scope. No arbitrary path or untrusted artifact bytes read.
- `{kind:'worker_message', id:MESSAGE_ID}` resolves the existing exact scoped
  `workspace_messages` row; both sender and recipient mission tasks must have
  the immutable current registration binding and sender attempt must belong to
  sender. Existing artifact (if any) must match that recorded checkpoint.
- `{kind:'decision_node', id:DECISION_NODE_ID}` exact current scope, operator
  recorded decision node. No raw source content automatically shared.

A receipt binds source IDs, actual stored attempt/checkpoint, artifact reference
and an internal digest of observed metadata. Source provenance does not prove a
Git object, artifact bytes, worker liveness, source truth, task verification or
human acceptance. No source raw paths, file metadata, private message text,
private decision content, execution identifiers or lease handles returned. The
record's explicitly authored title/note are separate, bounded plain team text,
requiring `allow_share=True` or `allow_change=True`; this opt-in is the act of
sharing with current project-read members, not silently forwarding a private
note. Conservative secret/URL/absolute path checks are not complete DLP; caller
and author review text accordingly; render as plain text, never HTML.

`source.current_at_recording` is an observed source link (for an old worker
message, latest attempt may already differ). `source.source_current` is checked
on every returned revision against the actual recorded source metadata/attempt.
Deleted, changed, re-bound or stale checkpoint/source is historical (`false`),
not a silently revived proof. Recorded artifact metadata does not establish
content verification; `artifact_content_verified=false`. An acknowledgment
means the assigned member acknowledged shared text only, not a worker transition,
accepted result, proof, merge, or completion of the actual linked task.

### States, roles and revisions

| Type | Initial | Allowed transitions |
|---|---|---|
| handoff | pending | acknowledge by assigned current recipient only → acknowledged; author/admin withdraw → cancelled; author/admin revise pending text or assign a different currently granted recipient |
| decision | recorded | author/admin revise text as a new immutable revision; author/admin withdraw → withdrawn |
| blocker | open | author/responsible recipient/admin resolve → resolved, reopen → open; author/admin revise/assign or withdraw open → cancelled |

Create and changes except acknowledgment require `mission.write` (actual
project operator/admin). Acknowledgment requires current `project.read` and
exact recipient actor, not author or even unassigned admin. Role/grant and
recipient checks occur together with mutation, no cross-project/tenant/member
ID substitution. Notification preferences are self-only under project.read.
Recipient must be an active member of this org with an active current exact
project-read grant. Handoff requires a different recipient from author; blocker
can be assigned or unassigned. Revoked author/recipient cannot use old bearer or
cached grant; recorded text remains historical for other currently granted
project members, and active admin can act within transition rules. `revise`
takes both title/note, `assign` takes recipient_id and optional notify flag;
no unexpected fields on other operations. New source requires new shared item,
not rewrite of a source reference.

Every request has opaque 32-lowercase-hex `request_id` scoped to actor, org,
registration, store. Operation digest binds normalized exact fields. Same
request/operation replays the original immutable receipt *after* current
permission check; differing operation fails. New mutation requires exact
`expected_revision` equal current revision, serialized through transaction and
unique `(item_id,revision)`. Max 64 revisions per item; no last-writer-wins and
no automatic overwrite. Every revision commits canonical content, observed
actor and role, current store/scope, request+operation digest, previous receipt
hash and full provenance; append-only SQL constraints prevent ordinary update,
delete or replace. A typed `workspace.create/update` mutation in existing
project-scoped `audit_ledger` binds receipt digest and actor within same
transaction. Any audit failure rolls back new revision. History checks chain
and exact audit event+tail commitment; local `receipt_verified` does not mean
independent external attestation, cryptographic signature, or tamper-proof DB.
Full audit export/verification with independent trusted anchor remains existing
separate operation. Restored copy has different store identity; no automatic
inheritance of coordination records/preferences as fresh live authority. Old
records retained, existing `team_access` restore quarantine revokes inherited
credentials. Historical cross-store recovery/export requires separate reviewed
path; no hidden backfill.

### Notifications

```python
coord.set_notifications(conn, my_credential, org_id, project_id, scope_token,
    enabled=True, expected_revision=0, request_id=unique_opaque_request_hex,
    allow_change=True)
coord.notification_preference(conn, my_credential, org_id, project_id, scope_token)
```

Defaults disabled, per exact member/current registration/store, only member can
change own preference. `notify=True` on create/assign records a requested
intent and whether the intended current recipient opted in at recording time.
No external endpoints, addresses, payload, deliveries, retry queue, outbox or
notification service credentials. Even enabled intent reports `not_sent`.
Later opt-out/revocation doesn't rewrite historical receipt; never use historical
intent as authorization to send externally. New intent uses current preference
and membership grant. No separate fake actor or opt-in on behalf of another.

### Queue and receipts

`list_items` filters by type, valid state, `recipient_me=True` (authenticated
actor only), limit 1–50, `before` opaque item ID from this exact scope. Stable
lexicographic ID order, not invented chronological sorting. Max 2,000 created
items per exact project/store; no pruning. Bounded maximum 100 indexed item
selectors scanned per page; `next_before` may be non-null on a filtered empty
page, `complete=false` means keep reading. Pages are current snapshots, not a
frozen cross-request export; refresh on mutation. Preference receipts not
available in project listing/history, only own preference API. Each record
includes typed state, revision, receipt_digest, actor/author, current recipient
flag and safe provenance. No raw credential/source-private content or global
registry data. Current role verified in each scope operation; caller should not
expose these methods via legacy unscoped route or claim real company access.

UI vocabulary (when later integrated): `Handoffs`, `Decisions`, `Blockers`,
`Pending`, `Acknowledged`, `Open`, `Resolved`, `Withdrawn`, `Historical
source`, `Notification intent · not sent`. No pretend team members, green
verified task status from acknowledgment, fake delivery counter or tutorial
clutter. Existing #86 ownership/reviewer, P1 worker messages and other project
views stay unchanged. #88 actual auth/endpoint integration must independently
verify any exposed access; no provider credentials or modern IdP here.

## Verification

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p test_team_coordination.py -v
```

Disposable two-org/multi-project SQLite tests: project grant/foreign identities,
unbound legacy mission and exact rebind, source/recipient substitution, revoked
recipient and reassignment, revisions and stale CAS, duplicate replay and
conflicting operations, same-recipient-only acknowledgment, decision revision
history and blocker reopen/resolve, bounded queue filters, self-only notification
opt-in and later opt-out without outbound delivery, audit atomic rollback and
head rollback after hostile disposable-DB trigger bypass, ordinary immutable
SQL constraints, copy/restore store identity and team credential quarantine.
Actual disposable local Git repository records artifact through existing
workspace tool, worker message and same attempt checkpoint; changed checkpoint
marks historical and prevents fresh mismatched artifact share. Concurrency on
two independent SQLite connections exercises idempotency and stale revision.
No real provider, user account, network, external process or source repo read.
