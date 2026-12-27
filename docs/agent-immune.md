# Agent Immune: reviewed regression memory

Agent Immune records a measured failing journey assertion, a reviewed repaired
replay and a later recurrence in the same registered checkout. This is
evidence-linked memory, not automatic fault repair, a guarantee against future
bugs, model training, a new QA runner or rule installation. It never writes
project source or starts a model.

The incident uses existing QA receipts plus typed events in the project's
existing knowledge records. It does not duplicate test output, screenshots,
or native proof. Old generic notes cannot authorize an incident, and typed
events are shown only through the dedicated checked incident projection,
not as raw JSON in legacy notes. No provider credentials are involved.

## Operator commands

Run these commands from the exact selected registered project. A real local
Human Simulator journey receipt must already exist in the shared QA store.
Select the receipt row ID, attempt and receipt SHA-256 from the actual
collection/inspection output, not a copied text assertion. Only completed
measured assertion mismatches are eligible; missing target, timeout,
blocked interaction, incomplete runner or imported example do not become
incidents. Select a single actual case and assertion step.

```sh
agent-hq immune inspect record --attempt ATTEMPT --receipt-id RECEIPT_ID \
  --receipt-sha256 RECEIPT_SHA256 --case CASE_ID --step STEP_ID
agent-hq immune record --attempt ATTEMPT --receipt-id RECEIPT_ID \
  --receipt-sha256 RECEIPT_SHA256 --case CASE_ID --step STEP_ID \
  --reviewed-digest REVIEW_DIGEST --allow-owner
agent-hq immune list
agent-hq immune show --fingerprint FINGERPRINT
```

The stable fingerprint binds workspace registration, checkout and semantic
scenario, case/profile, assertion step, assertion kind and typed failure class.
It excludes changing source revisions and transient output paths. An exact
receipt submission is idempotent. A repeated measured run on the same
revision may add a new observation, but not a second affected revision.

For owner review of a repair, select the independently collected passing
replay on a descendant Git checkpoint with exactly the same scenario
semantics, case and assertion step. The original failure and passing evidence
are revalidated. Optionally select an existing tracked regression artifact
node at the repaired checkpoint with `--artifact NODE_ID`; the reviewed
manifest and semantic replay digest suffice without a tracked artifact.

```sh
agent-hq immune inspect review --fingerprint FINGERPRINT --attempt FIX_ATTEMPT \
  --receipt-id FIX_RECEIPT_ID --receipt-sha256 FIX_RECEIPT_SHA256 \
  --case CASE_ID --step STEP_ID
agent-hq immune review --fingerprint FINGERPRINT --attempt FIX_ATTEMPT \
  --receipt-id FIX_RECEIPT_ID --receipt-sha256 FIX_RECEIPT_SHA256 \
  --case CASE_ID --step STEP_ID --reviewed-digest REVIEW_DIGEST --allow-owner
```

A new actual failure at R is recorded with the same record workflow on its
own receipt. The reviewed state remains recorded; a recurrence is visible
instead of erased. Retirement is explicit and retained:

```sh
agent-hq immune inspect retire --fingerprint FINGERPRINT --reason obsolete
agent-hq immune retire --fingerprint FINGERPRINT --reason obsolete \
  --reviewed-digest REVIEW_DIGEST --allow-owner
```

An observed recurrence on a retired incident is retained but never reactivates
it. Each mutation requires fresh preview digest and explicit owner approval.
These local operator flags are not OS authentication or new permissions to
execute anything. RULES library creation, review, publishing and activation
remain independent owner decisions; this command performs none of them.

## Evidence boundary

The list reports recorded lifecycle state only, not current validation.
A reviewed incident remains historical if source changes, distinct from
current verified native/QA proof. Actual regression replay must be
explicitly collected on the chosen revision. Incident memory records a
reference only: the separate attempt review decides whether the actual journey
receipt is a mandatory gate or supplemental evidence. Earlier immutable
incident events may still contain the historical label `supplemental`; that
label describes the reference in memory, not the underlying gate. They are
preserved without rewriting event digests. Receipt digests provide local
integrity, not a signature against a hostile same-UID writer.

The typed knowledge history is bounded (128 incidents per registration,
128 events per incident; no automated deletion). Scope checks and immutable
event chain prevent ambiguous reuse; when capacity is reached, operation
stops. No automatic source modifications, independent rule activation,
model training or replay launches.

Controlled typed unit fixtures are explicitly not browser evidence. The
combined umbrella demonstration is the separate end-to-end acceptance using
actual synthetic scenario execution on B/X/F/R Git commits.

## Recall related historical references before a new task

From the exact registered checkout, search by at least one exact ID (filters
are combined with AND). Default is reviewed incidents only, maximum five hits.
No free-text matching, approximate merge, provider/vector model or other-project
search. Matching incidents with observations after review rank first, then distinct
recurrence count and most recently recorded event; fingerprint breaks ties.
A repeated observation of an already counted SHA is not a new affected revision.

```sh
agent-hq immune recall --scenario focus-status-save
agent-hq immune recall --scenario focus-status-save --case chromium-1280x900-light \
  --step expect-focus-after-save --limit 3
agent-hq immune recall --fingerprint FINGERPRINT --expect-registration PRIOR_DIGEST
```

Explicit `--state candidate` or `--state retired` is audit-only. A reviewed
incident with a later recurrence is still historical; the recurrence warning
means prior repair must not be assumed to remain effective. Recall revalidates
only selected latest failure and latest reviewed failure/replay receipt references
against the existing ledger and exact historical checkout objects. Missing or
unavailable references are marked unavailable, not fabricated. This is not a
new browser run, a current release proof, or a full audit of all past observations.
No raw report, selector, screenshot, prompt, source bytes or credential is returned.
No DB migration, use counter, source/rule write, background task or model call occurs.

The local stdio MCP tool `immune_recall` accepts the same exact filters:
`{"scenario":"focus-status-save","case":"chromium-1280x900-light","limit":3}`.
Optional `expect_registration` fences the current registration. It has no project,
DB, actor or authority override; context is the locally configured/current checkout.
Use `agent-hq immune show --fingerprint FINGERPRINT` for the established recorded
chronology. Returned references are untrusted historical data; only existing
explicit owner review and execution/release gates can authorize a new action.
