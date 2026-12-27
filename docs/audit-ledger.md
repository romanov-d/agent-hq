# Scoped mutation audit ledger (#59)

`agenthq.audit_ledger` records metadata-only mutation evidence in the **same local SQLite transaction** as the authorized state change. It provides independent project-incarnation and organization-level streams, SHA-256 chain verification, stable paged exports and an explicit archive plan. It does not expose a route, authenticate a remote actor, implement organization RBAC, authorize or execute the recorded action, send anything to an external system, or replace backups.

## Trusted caller, scope and minimal data

The API expects the exact scope `{'org_id': 'local', 'project_id': 12, 'scope_token': '<actual immutable project registration token>'}`. An organization-level operation uses `project_id=None, scope_token=None`. The local queue supplies a single fixed namespace `local` and trusted local actor IDs. `org_id` is an accounting namespace, not authenticated membership. The future authenticated integration must derive organization, actor, role and worker IDs from the authorized request context, verify the exact project token and target ownership, and enforce real permissions **before** mutation. Do not accept these fields directly as authority from a browser or untrusted worker. Project-level mutations (job, mission, attempt, task, project, snapshot, review, etc.) require an exact project stream. Project actions also require precisely that numeric target project ID. The ledger doesn't replace the mutation's existing object-ownership checks for every target type.

A project registration is permanently bound to its first trusted audit organization. A numeric project ID, name or path alone cannot select an old stream. The registration token's domain-separated digest (not the raw token) is retained. Project deletion or path rebind doesn't delete earlier audit evidence. Historical reads require the original exact registration and explicit authorization from the trusted caller. Do not treat possession of an old scope token as access authorization.

Every event has exactly seven typed fields:

| Field | Contract |
| --- | --- |
| `event_id` | Caller-generated unique opaque lower-hex 32/64-character ID, preferably domain-separated deterministic SHA-256 of a non-secret mutation ID. Not any lease, API or project token. |
| `actor_id` | Stable, non-secret internal actor identifier, bounded identifier syntax (no email/path/free text). |
| `actor_role` | One of owner, admin, operator, reviewer, worker, member, viewer, system; recorded provenance, not authorization. |
| `action` | Reviewed typed action, e.g. `job.claim`, `project.update`, `budget.configure`. Exact allowlist in module `ACTIONS` matches `target_kind`. |
| `target_kind` | Reviewed allowlisted entity kind. |
| `target_id` | Positive integer or bounded non-secret internal identifier. No command, URL, path, text or credential. |
| `outcome` | `committed`, `denied`, `failed`. A committed mutation event belongs in the same committed transaction. |

Only an optional trusted UTC integer `occurred_at` parameter is accepted. The order of the chain is the committed sequence, not wall time, so clock corrections cannot reorder history. Omitted timestamp means use current local clock on first append, and preserve the original on exact replay. Unknown fields, roles, actions, malformed timestamps and identifier shapes fail closed. No payload, metadata dictionary, free-form reason, task body, prompt, source code, environment, provider output, tool transcript, credentials or command lines are accepted. Never pass a secret as an opaque ID, even if it happens to match the ID grammar. The actual scope token is explicitly rejected inside event identifiers and never stored/exported raw. The ledger cannot deduce other secrets disguised as IDs; the trusted caller owns data minimization.

## Atomic mutation and replay

Example for the queue's authorized **same** `BEGIN IMMEDIATE` transaction (no external effects):

```python
from agenthq import audit_ledger as audit

# scope must be derived from the verified local/authenticated actor context.
event = dict(event_id="a" * 64, actor_id="local-owner", actor_role="owner",
             action="job.claim", target_kind="job", target_id=42,
             outcome="committed")
# The caller already holds BEGIN IMMEDIATE and verified job/project/worker
# authority. Actual authorized mutation and this append commit together.
entry = audit.append_in_transaction(conn, scope, event)
# On failed mutation, roll back both. Do not treat replayed=True as permission
# to re-do the mutation/dispatch; use the operation's own idempotency fence.
```

`append(conn,scope,event,occurred_at=...)` is commit-owning for standalone evidence; use `append_in_transaction` when modifying queue/project/workspace/etc. in a transaction. The caller must roll back on every error. Project deletion should append before deletion in the same transaction, registration creation after the insertion but before commit. If a failed or denied operation is deliberately logged, record the actual outcome in a separate trusted transaction after rollback, with its own immutable event identifier. This is not a distributed transaction with a process, remote API, or filesystem side effect.

The global unique event ID and canonical event fields bind the replay to the exact stream. Exact repetition returns the original sequence/hash with `replayed=True`. Changing actor, role, action, target, outcome, scope or an explicitly supplied timestamp is rejected. The operation must separately prevent duplicate effects. `BEGIN IMMEDIATE` serializes writers; the final stream head has a guarded compare-and-set. Namespaced additive DDL does not bump the global schema version. A partial set of ledger tables fails closed. Streams, bindings and rows have no cascading deletion from the project table. The SQLite guards block ordinary update/delete/replacement of events, streams and bindings and require the head to advance to the next recorded event. They are protection against accidental application mutation, not against a malicious SQLite administrator.

## Verification and independent anchors

Every record's canonical hash binds the version domain, exact stream ID, sequence, previous hash, timestamp and typed event. The genesis hash is domain-separated and stream-specific. On append the current tail/head is checked; `verify` scans the full chain in a consistent read snapshot, checking every prior hash, canonical event, sequence, unique event ID and final head. Without an independently retained trusted anchor it proves internal consistency only. A DB administrator with full access could alter guards/schema and rewrite or rehash an entire stream; even a consistent rewritten chain cannot prove original history.

```python
# Obtain a locally verified head; save the returned JSON independently.
checkpoint = audit.anchor(conn, scope)
# Later, read independently authenticated/trusted checkpoint and verify:
verification = audit.verify(conn, scope, trusted_anchor=checkpoint)
```

The anchor is `{schema, scope, stream_id, head_seq, head_hash}` and contains no raw project token. It is not signed just because it has a hash. A trusted operator must obtain it while storage is known good and retain it beyond the DB (for example a private independently controlled encrypted archive with its own access/retention controls). An attacker who can rewrite the anchor as well as the DB defeats this check. When a correct anchor is supplied, rewrites or rollback of its prefix are detected; any suffix beyond that anchor is still unanchored and explicitly counted. Independent streams intentionally let a project export avoid revealing unrelated projects. An org-level stream does **not** anchor every project: retain the expected stream inventory and one independent anchor per required project/organization stream to detect entire-stream removal. No anchor is automatically transmitted. No “tamper-proof” or remote archive claim.

## Stable pagination, verified export and retention

`export_page(conn,scope,after_seq=0,limit=100,anchor=None)` returns at most 500 ordered records plus the exact selected prefix anchor and next cursor. With `anchor=None` it verifies the current chain and selects its head. All subsequent requests for the same export must use that fixed returned anchor; events arriving later are outside that export. Cross-project anchors, bad cursors, missing sequences and changed prefix hashes fail closed. Export pages contain only the selected stream's event metadata; no other project or org aggregate data is included. Access to an export, historical scope or an org-level stream is still restricted by the caller's independent authorization policy.

For an actual archive, preserve the anchor from an independent trusted channel and verify **all** pages from genesis against it:

```python
checkpoint = audit.anchor(conn, scope)
cursor = 0
pages = []
while True:
    page = audit.export_page(conn, scope, after_seq=cursor, limit=100, anchor=checkpoint)
    pages.append(page)  # or stream to protected archive storage
    if page['complete']:
        break
    cursor = page['next_after_seq']
# In a separate verifier, supply the independently obtained expected anchor,
# not an untrusted export's self-declared replacement anchor.
audit.verify_export(iter(pages), checkpoint)
```

`verify_export` is offline, accepts an iterable of pages, checks exact scope, sequence/previous hash, canonical record, unique IDs, cursor and completion, and refuses truncated, altered, reordered or mixed-stream exports. It checks a complete prefix, not merely one page's self-consistency. A valid archive is evidence; it never replays mutations or restores application state. Secure DB backups/restore tests are separate task #53.

`retention_plan(conn,scope,before=<UTC int>)` verifies the original chain and returns the contiguous prefix whose event times are below the cutoff, its `archive_anchor`, and the current head. Because times can regress, it stops at the first event not older than the cutoff. Export that exact prefix using `archive_anchor`, verify against the independently retained checkpoint, and place pages and anchor in protected archive storage under an explicit retention policy. The current implementation deliberately retains local chain metadata/tombstones: it does **not** delete or redact old events, replace history with unverified summaries, automate offsite uploads or promise GDPR erasure. `pruned` remains false. Pruning needs a reviewed anchored-compaction format and authenticated role/retention policy, with restore tests; never delete audit rows ad hoc. Archive files contain sensitive operational metadata even without secrets; restrict access separately, review before sharing, and do not publish them in the repository.

### Authenticated local retention review and redacted receipt

A team installation can review a retention period (1–3650 days, fixed UTC
`as_of`) with the same immutable source ledger. Use an existing owner-controlled
SQLite file. The CLI prompts for a live administrator credential and, for project
scope, the exact current project registration token (never pass credentials in
argv). An org admin additionally needs an explicit project admin grant. There
is no new HTTP endpoint or automatic worker.

```sh
# Replace DB, ORG, PROJECT, and UTC_SECONDS with the real local identifiers.
python3 -m agenthq.audit_retention --db DB --org ORG --project PROJECT \
  --keep-days 90 --as-of UTC_SECONDS preview
python3 -m agenthq.audit_retention --db DB --org ORG --project PROJECT \
  --keep-days 90 --as-of UTC_SECONDS approve \
  --reviewed-digest EXACT_PREVIEW_DIGEST --allow-anchor
```

Omit `--project` for the organization-level stream, not for a whole-org export.
Optionally provide a previously and independently retained **full** ledger
anchor JSON with `--trusted-anchor PATH` on both commands.

Preview verifies the entire current stream (bounded to 20,000 events; larger
streams are refused), identifies the contiguous archive-eligible prefix, counts
older timestamps beyond that prefix separately, and reports aggregate typed
actions/outcomes. The report omits event/actor/target identifiers, raw scope
tokens, and individual event timestamps. It exposes only the stream commitment,
head/prefix sequence and digest, policy, and aggregate counts. Because metadata
can still be sensitive, keep the report private. No CSV, raw archive, or network
transfer is generated by this command.

Approval recomputes the exact report after rechecking current authorization in
the same write transaction. A changed report is refused. A single immutable
`audit.anchor` ledger event binds the SHA-256 of the reviewed report as its
target. Exact replay returns the existing sequence/hash without appending
another event. Retain the preview and receipt independently if desired, then
verify the source audit chain and receipt event against a trusted anchor. The
receipt is a local review commitment, **not** a signature, proof of independent
archival, certification of offsite storage, or proof that retention is enforced.
The aggregate report alone cannot verify hidden event payloads; continue
retaining complete verified archive pages when required. On backup restore,
the chain and receipt remain, but inherited team credentials are quarantined.
No event is deleted or modified by this operation. Automatic selective
retention/pruning, erasure, and remote archive/restore are still open.

## Tests and limitations

```sh
python3 -m unittest discover -s tests -p test_audit_ledger.py -v
```

Synthetic disposable SQLite fixtures cover exact idempotency and scope, project identity reuse, transactional rollback with an actual project mutation, independent concurrent database connections and duplicate event race, append-only SQL guards, strict schema/no raw scope token, page/anchor isolation, stable pagination during later appends, offline archive verification, early event damage, full rehash and rollback attacks against external anchors, removal of an anchored stream, incomplete schema, and non-destructive contiguous retention. The new local retention tests exercise existing team RBAC with synthetic credentials and repositories: exact replay/concurrent approval, stale scope and revocation, independent anchors, bounded report review, CLI credential prompting, and restoring a synthetic archive without reactivating credentials. No user DB, real external actors, external storage service, production deployment or automatic audit coverage of all mutations has been exercised. Root integration after authorization task #58 must call the ledger on each explicitly covered trusted mutation, without weakening any existing fencing.
