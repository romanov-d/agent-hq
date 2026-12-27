# Worker enrollment and metadata-only pull reservations (P2 / #45 foundation)

**This is not yet a remote execution service.** The module supplies a private,
transactional enrollment and pull protocol atop #44 durable jobs, #47 verified
committed-source snapshots, and #50 exact signed local approvals. It has no
HTTP listener, daemon, worker shell, provider connection, source transfer,
artifact upload, remote process termination, public bind, or automatic launch.
The existing local dashboard and native runner remain unchanged. The separate
#54 TLS owner metadata API remains a human-only API; never reuse an owner
session cookie for a worker or put the SQLite file on a worker host. No external
Linux/Mac machine, credentialed provider, container isolation or Xcode runtime
has been attested. Runtime/toolchain labels here are enrolled declarations, not
proof of what software a physical machine actually runs.

## Trust and data boundaries

- One private coordinator SQLite file on local disk, never shared across
  hosts. `remote_worker.migrate(conn)` is an explicit trusted owner operation;
  it prepares the queue/approval schemas and two additive tables
  (`remote_workers`, `remote_worker_offers`, marker `remote-workers/1`).
  Worker operations do not create or migrate arbitrary databases.
- One immutable worker ID, one explicit project registration (current scope
  nonce hashed, bound to this DB file identity), exact runtime ID and toolchain
  fingerprint; a bounded list of declared capabilities. Worker identity can
  never change its project/runtime/toolchain/capabilities or self-register a
  new ID through pull/heartbeat. Existing worker IDs cannot be reused after
  revocation. A fresh-path DB restore, replaced repository registration or
  revoked worker key fails authorization. The private control plane and local
  OS/service account are trusted; this is not protection against the host
  owner or a malicious process with direct access to the SQLite file.
- Short-lived one-use enrollment secret (256 random bits, default 300s, max
  600s); separate per-worker short-lived credential (256 random bits, default
  1800s, max 3600s) issued only by an exact successful enrollment. Store only
  domain-separated SHA-256 digests and a distinct worker key fingerprint,
  never raw enrollment or worker credentials. The key ID is a non-secret
  fingerprint, not an asymmetric public key. An already authorized TLS service
  must deliver credentials privately, never in URLs, CLI argv, logs, status,
  screenshots, or backups. The worker must protect its own local credential
  store. No implicit renewal; use a new reviewed enrollment after expiry or
  revocation.
- `capabilities` must be a nonempty distinct subset of `snapshot.read`,
  `proof.run`, `provider.codex` (the signed-plan grammar). They describe which
  reviewed plan labels may be included in a metadata offer. **None gives the
  remote worker execution permission here.** No command, provider flag, raw
  task text, private source path, approval authority key or snapshot bytes are
  present in a delivery. All delivered messages explicitly contain
  `execution_authorized: false`.
- The #50 approval remains genuinely signed by its separate local authority
  and recorded as `issued`. The offer requires actual `verify_issued`, not a
  SHA-shaped claim, and the coordinator supplies its independently rebuilt
  `current_plan`. The approval is **not consumed** by metadata delivery; any
  actual future execution needs the separate reviewed guard/consume, resource,
  snapshot/materialization and runtime enforcement gates. Do not copy the
  received envelope into the expected plan or treat a delivery as consent.
- Delivery HMAC-SHA256 uses a domain-separated key derived from the exact
  enrolled worker's secret. This authenticates metadata transport to that
  worker, not a second independent operator signature. A worker knows the
  symmetric key and could fabricate a MAC locally. The coordinator therefore
  also checks its exact once-issued envelope digest, sequence, active worker
  credential, project/store/repository identity, still-issued approval and
  durable queue reservation in **one transaction** before each heartbeat.
  No client-side signature, worker report, or heartbeat is evidence of execution.
  Later actual remote execution must retain independent local authority and
  verify runtime/OS isolation before dispatch. No custom encryption is used.

## Trusted coordinator API

This Python API is for already-authorized **coordinator** code. `allow_enroll`,
`allow_offer`, `allow_withdraw`, `allow_revoke`, `actor` and `authority` are
trusted local decisions, not fields to accept from an unauthenticated request.
Worker-facing functions have no such authorization override. No CLI/HTTP adapter
is installed by this module.

### 1. Issue and enroll

```python
from agenthq import remote_worker as w
w.migrate(conn)
registration = w.issue_enrollment(conn, project_id, scope_token, 'linux-fixture-1',
    runtime_id='reviewed-runtime-name', toolchain_id=reviewed_toolchain_sha256,
    capabilities=['snapshot.read'], allow_enroll=True)
# Deliver registration.enrollment_token privately to precisely the selected worker.
# The service, after checking input shape/transport, calls:
worker = w.enroll(conn, registration['worker_id'], registration['enrollment_token'],
    runtime_id=registration['runtime_id'], toolchain_id=registration['toolchain_id'],
    capabilities=registration['declared_capabilities'])
```

The `registration` and `worker` dictionaries contain their respective raw one-
time token/credential exactly once. Never print or store the whole dictionary.
The credential is used only by the actual worker. Enrollment compares all
expected observations and the current scoped registration before atomic
consumption; wrong identity, capability, secret, scope, expiration and replay
are rejected. An ordinary `heartbeat_worker(conn, worker_id, credential)`
records coordinator observation of that identity, not a verified OS process or
native model session. `last_seen_at` must not be shown as proof of liveness.

### 2. Prepare a reviewed, exact metadata offer

Submit the job with the normal trusted #44 `durable_jobs.submit`, and bind it
to a verified snapshot and `runtime_manifest.build_plan` / `approve`. Use
worker registry's key ID, runtime ID and toolchain ID; use the actual durable
spec digest, verified #47 snapshot digest/Git commit/tree and independently
reviewed action definitions. Only initial dependency-free jobs are supported
by this foundation: a base snapshot is not the materialized retry checkpoint
or composed dependency workspace. No retry or dependent job is silently
substituted. Support for those is a later execution/materialization gate.

```python
offered = w.offer(conn, project_id, scope_token, durable_job_id, worker_id,
    snapshot_archive=verified_local_archive,
    expected_snapshot_digest=reviewed_snapshot_manifest_sha256,
    approval_envelope=signed_guard_envelope,
    current_plan=independently_rebuilt_current_plan,
    authority=local_authority, allow_offer=True)
```

`offer` checks actual local archive contents through
`workspace_snapshot.verify_for_project` (expected committed base and scoped
archive), the exact fresh durable spec, worker registration/declared capabilities,
repo metadata and the real D approval through `verify_issued`. It records only
bounded identity, hashes, numeric metadata and approval reference, not the raw
archive path or mutable action envelope. One open offer per exact job and per
worker; it expires no later than its credential or approval. A queued offer
is not an actual queue claim. If a local process legitimately claims/reviews
that task before remote pull, generation/state checks prevent the remote
reservation from stealing it. Snapshot bytes are verified at offer creation;
no archive is subsequently transferred by this layer. Reverify the exact archive
against its expected manifest at the future transfer/materialization boundary.

### 3. Pull and heartbeat

The authenticated worker requests its next **assigned** offer, never a project,
job ID, snapshot path or command of its own choice:

```python
delivery = w.pull(conn, worker_id, credential, lease_seconds=30)
# Worker-side: verify the bounded envelope, expected enrollment and current clock.
# This permits metadata parsing, NEVER execution.
if delivery is not None:
    observed = w.verify_delivery(delivery, credential, enrolled_worker_metadata,
                                 now=trusted_current_time)
    assert observed['execution_authorized'] is False
    # Coordinator renews one still-current delivery:
    renewed = w.heartbeat_job(conn, worker_id, credential, delivery,
                              lease_seconds=30)
```

The equivalent intended transport is worker-initiated outbound TLS to an
explicitly authorized coordinator. The eventual service must authenticate each
request, verify server identity, bound message/connection/credential attempts,
redact errors, reject extra fields and forward only these typed arguments. Use
`load` for strict bounded JSON (reject duplicate fields and invalid numbers).
Do not publish legacy server ports or forward old dashboard actions. This
module does not currently provide that service or install a worker process.

The signed envelope includes schema/purpose, exact offer ID, monotonic delivery
sequence, enrolled worker ID/key ID, project ID/scope digest, runtime/toolchain,
reviewed capability labels, job ID, durable generation, durable spec digest,
snapshot manifest digest, committed Git SHA and tree OID, signed plan digest,
issued/expiry time, `execution_authorized:false` and MAC. No raw scope nonce,
queue lease token, approval signature, authority key or worker secret is inside
the envelope. The coordinator acquires the normal #44 lease but discards the
raw durable lease token without ever giving it to the worker. It retains only
the queue lease digest as the exact reservation fence; the worker's metadata
credential is not the durable native execution capability.

Each pull atomically checks current scope, credential, fresh reviewed job,
repository identity, approval receipt/expiry/revocation and the previously
approved queue generation, then claims **one** job in `claim_in_transaction`.
It can be delivered once, without launching or binding a native mission attempt.
A lost reply is not automatically redelivered. A successful heartbeat replaces
its issued-delivery digest with a new sequence/MAC and renews only the same
never-dispatched `leased` queue row, bounded by the original offer/approval/
credential expiry and 2–60 second lease. Old sequences, altered validly MACed
messages, stale queue generation/digest, expired delivery, revoked approval/key,
unknown worker, and project/DB replacement fail closed. Keep clocks trustworthy;
expiration uses the durable coordinator's wall/monotonic safeguards and worker
checks use their trusted wall clock. Session revocation takes effect on further
requests; an already returned metadata packet cannot be erased remotely.

Expired reservation is not an executing process or verified result. An operator
can explicitly recover the queue's expired never-effected reservation, withdraw
its historical offer, and review a new offer at the current generation. A
local queue claim, mission attempt, independent verification, review acceptance,
model spend or production side effect is neither invoked nor authorized here.

## Withdraw, revoke, restore

```python
w.withdraw(conn, project_id, scope_token, offer_id, allow_withdraw=True)
w.revoke(conn, project_id, scope_token, worker_id,
         actor='authenticated-local-owner', allow_revoke=True)
```

Withdraw cancels only the exact still-owned metadata-only lease (or closes an
unclaimed offer) and clears the delivery fence. It never cancels a different
worker's lease or marks an already dispatched process stopped. Explicit worker
revocation atomically clears pending and active credential digests, closes
outstanding offers, revokes the worker-key fingerprint in the #50 guard and
cancels its matching still-leased never-effected reservation. A cancelled queue
job needs its own explicit reviewed reopen/reconciliation. Expired or replaced
worker scope already denies new authentication; revocation cannot reach into an
untrusted/offline worker or promise a running application is killed. Actual
remote effect cancellation/receipt, job completion and sandbox proofs are not
part of this foundation.

A fresh restored DB fails the private store identity fence even before additional
quarantine. Backup restore integration should call
`quarantine_after_restore_in_transaction(conn)` along with the queue/approval
quarantine hooks in the caller's single restore transaction to revoke all copied
workers, erase operational credential digests and close outstanding offers.
Do not restore active auth state or automatically re-enroll workers.

## Verification

`PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p test_remote_worker.py -v`

The synthetic fixtures use actual Git, committed source archive and signed
approval/queue stores. Tests check exact HMAC binding, tampered archive/digest/
approval, validly MACed but unissued delivery, unknown or cross-worker credential,
wrong project and replaced/reused registration/store, explicit local consent,
real short expiry, concurrent enroll/pull/heartbeat one-use CAS, approval revoke
and consumption elsewhere, revoke mid-lease, lost delivery/reviewed re-offer,
no-effect cancellation and no raw durable lease/prompt/path in metadata. One
fixture runs a real ephemeral TLS endpoint on `127.0.0.1` with an OpenSSL-generated
test certificate and independent local Python client processes verifying that
certificate. Four concurrent enrollment requests, four pulls and four heartbeat
requests each have exactly one winning authorization/reservation; revoke rejects
a subsequent old packet. The fixture endpoint exists **only in the test**. No
machine outside loopback, actual provider credential, paid model call, source
execution, external service, real worker runtime isolation or deployment has
been tested or claimed.
## Independently recomputed local fixture receipt

The optional `agenthq.remote_receipts` lane is a deliberately narrow local fixture, **not** remote execution. It demonstrates two separately checkable steps: a selected local worker fixture verifies the exact metadata delivery and hashes reviewed snapshot bytes; the trusted coordinator independently recomputes the same deterministic checksum from its independently selected snapshot. There is no materialization, project code, arbitrary shell, provider, VM, background task, public endpoint, or automatic source/credential transport.

Use an already enrolled worker, actual signed approved offer, exact outstanding pull delivery, and the independently owner-selected local snapshot archive. The reviewed delivery must contain `snapshot.read`. In a trusted local test context only, invoke:

```python
from agenthq import remote_receipts as rr
receipt = rr.produce_local_fixture_receipt(
    delivery, credential, expected_worker, local_reviewed_archive,
    expected_scope_token=local_project_registration_token,
    allow_local_fixture=True,
)
observation = rr.verify_local_fixture_receipt(
    conn, worker_id, credential, delivery, receipt,
    coordinator_reviewed_archive,
    approval_envelope=original_approved_envelope,
    current_plan=independently_rederived_plan,
    authority=local_approval_authority, allow_local_fixture=True,
)
```

The independently selected archive path and local project registration token are supplied *only* in the trusted local fixture. They must never be passed through untrusted request payloads or disclosable logs, and this API does not alter the documented metadata-only remote transport. The snapshot decoder verifies canonical ZIP structure, precise blob hashes, exact expected manifest, project scope, commit and Git tree on an open no-follow file descriptor. This fixture additionally limits the archive to 8 MiB, source to 4 MiB, and 128 files. It frames the canonical file labels and actual verified source bytes into SHA-256 with the fixed `AgentHQ/local-worker-snapshot-content/v1\0` domain separator.

The receipt contains only the exact delivery digest, fixed purpose and schema, deterministic file count/bytes/checksum, `execution_authorized:false`, and a worker-keyed domain-separated HMAC. No raw path, text, credential, token, task, command, proof output, or approval authority key is returned. The coordinator checks the MAC, independently authenticates the worker/current exact issued delivery digest, lease/generation/sequence, still-issued signed approval against its current expected plan, current project/repository and exact snapshot, then independently recomputes and compares the checksum and rechecks freshness. Wrong inputs, forgery even with a valid worker MAC, changed scope/archive/approval, heartbeat-rotated delivery, revoked worker/approval, and expired lease all fail closed. No arbitrary worker result can change job state.

This is a reproducible observation of **matching checksum bits**, not authenticated evidence that a remote process, sandbox or reviewed command ran. A worker knows the HMAC key and could fabricate matching bits. Matching observations can be repeated under the same current lease without any side effect or completion count; no durable receipt ledger or signature trust is introduced. The coordinator advances only its existing defensive clock checks, never renews the lease, consumes approval, accepts proof, or creates a mission attempt. The delivery and observation retain `execution_authorized:false`; physical remote worker/runtime execution, dispatch, secure snapshot transport and independent runtime proof remain open.

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p test_remote_receipts.py -v
```

The test uses a real separate local fixture Python process with a synthetic Git ZIP passed via trusted local stdin metadata, and an independent coordinator check, not a mocked success response.
