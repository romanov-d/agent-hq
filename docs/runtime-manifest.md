# Local runtime approval manifest (#50)

**Implemented here:** a narrow, local, authenticated exact-plan approval record,
strict action/argument grammar, durable one-use fencing, revocation and cancel
state. This is a foundation, not a remote worker protocol or an operating-system
sandbox. It does not launch a tool, inspect a user's files, issue a network
request, grant credentials, authorize provider spend, or attest execution.

## Trust model

The coordinator must already know the selected, registered project and its
current scope token; exact queue job specification; independently verified
snapshot; enrolled worker identity and key fingerprint; and observed runtime
and toolchain. The plan binds these values. The caller must reconstruct them
from those authoritative sources, **never** from a worker submission, incoming
request, dashboard field or the old signed envelope. It cannot grant permissions
outside the project's rules and other operator consent. A signer cannot verify
that a worker actually used an approved runtime merely because its ID is signed.
The worker authentication, enforcement, limits and execution receipt remain
separate layers. New key/worker/runtime/toolchain, snapshot, job specification,
repository identity, pinned revision or action requires new review. A mutable
branch HEAD is not authoritative when a job is explicitly pinned to an old,
immutable revision; the coordinator must obtain the actual job's current pin.

`LocalAuthority` uses the Python standard library's HMAC-SHA256 with a 32-byte
secret generated independently by the trusted local coordinator (e.g.
`secrets.token_bytes(32)`). The signing/verifying secret never goes to the
worker, browser, manifest, SQLite, receipt or exported evidence. The authority
key ID uses a domain-separated HMAC fingerprint. This is a symmetric **local**
approval authenticator, not a publicly verifiable asymmetric digital signature,
identity certificate, off-host signing service or guarantee of non-repudiation.
The process holding the secret can issue valid HMACs; the independently stored
issuance digest must also match for acceptance. Other processes/users with
write access to the private coordinator database or signer are within the trust
boundary. Do not copy the signer's key or SQLite store to workers. The caller
must supply its own secure local key storage; no key is generated, read from
CLI arguments/environment, or persisted by this module. Lost/rotated keys make
old approvals unusable. A new key decision needs new review; revocation blocks
both outstanding and new approval for that key. The plan also binds a digest of its durable workspace database canonical path,
device and inode; a fresh-path restored database cannot consume prior approvals
even with the same authority key. Same-file rollback/restoration still requires
quarantining outstanding approvals and rotating the authority key, rather than
replaying old authorizations or treating restored nonce state as current.
The restoration transaction may call `quarantine_after_restore_in_transaction(conn)`
with `BEGIN IMMEDIATE` already held. It revokes outstanding issued and consumed
records, preserves the original issue/consumption timestamps and key revocations,
and returns the number revoked. This is not a request API.

No network/egress, process, memory/storage or host filesystem isolation is
established by an HMAC or a typed argv. `codex-start` records the known adapter's
canonical symbolic CLI invocation, not the actual discovery of a trusted
executable or permission to call a model. Native acceptance tests may execute
trusted project code with the operator's privileges; their existing explicit
runtime consent and exact snapshot/worktree checks still apply. The actual
runner must refuse unsupported capabilities/limits and perform each controlled
operation with the independently observed toolchain and exact arguments. It
must never run `argv` directly from this envelope or infer shell/runtime safety
from a receipt. Free-form shell, arbitrary commands and paths, interpreter
snippets, provider bypass flags, raw tokens, arbitrary network endpoints and
capability extras are not accepted by this version.

## Version 1 shape and API

Python module `agenthq.runtime_manifest`; no browser/HTTP endpoint, command or
remote agent is created here. `migrate(conn)` adds two namespaced tables on the
same private Agent HQ SQLite connection before opening a queue transaction;
no update to existing rows is performed. Schema version 1 only. Unknown fields,
malformed digests, duplicate JSON keys, unsafe action shapes and excessive
input sizes fail closed. Use `load(bytes)` for untrusted serialized envelope
input, not a permissive JSON decoder. `canonical()` is sorted-key, ASCII JSON,
compact separators, no NaN/infinity; SHA-256 has lowercase hex. Digest is a
review/concurrency binding, **not** by itself a human decision or signature.

```python
from agenthq import runtime_manifest as r

# All observations below are resolved by trusted coordinator code, not copied
# from request JSON. 'actor' below is the already authenticated local operator.
r.migrate(conn)
plan = r.build_plan(conn,
    project_id=registered_id, scope_token=current_scope_token,
    commit_sha=current_verified_snapshot_commit,
    spec_digest=current_durable_job_spec_digest,
    snapshot_manifest_digest=current_verified_snapshot_digest,
    worker_id=authenticated_worker_id, worker_key_id=enrolled_worker_key_sha256,
    runtime_id=observed_runtime_id, toolchain_id=observed_toolchain_sha256,
    actions=[{"kind":"proof", "cwd":".", "path":None,
              "argv":["git","diff","--check"]}],
    capabilities=["proof.run"],
    limits={"timeout_seconds":30,"max_output_bytes":65536,"max_actions":1})

# Review the complete plan with the operator first. Persist the exact reviewed
# digest in a local trusted review context; re-check current observations.
reviewed_digest = r.plan_digest(plan)
envelope = r.approve(conn, plan, reviewed_digest, authority=local_authority,
                     actor=authenticated_local_actor, allow_approve=True,
                     ttl_seconds=300)
```

The local caller sets `allow_approve=True` only for an explicit human decision
already authenticated and bound to that exact plan in its own trusted UI or
local command. This is intentionally not exposed as a user-settable HTTP bool.
The signed envelope has schema, scheme, authority key ID, authenticated actor,
random 256-bit nonce, whole-second issuance/expiry, exact plan digest, complete
plan and HMAC. `build_plan` does metadata-only Git inspection, verifies the
registered repository root and full commit/tree object, and binds canonical
root path/device/inode, project ID and SHA-256 of the current registration
nonce (not the raw token), and durable DB identity digest. The queue's `durable_jobs.spec_digest` and snapshot's
`manifest_digest` are supplied after independently validating their truth (e.g.
`workspace_snapshot.verify_for_project` with coordinator-persisted expected
values; ensure its tree and commit match the plan). The snapshot archive is not
validated merely by supplying a SHA-256-shaped value. The trusted coordinator
also obtains worker enrollment, runtime ID and measured toolchain fingerprint
from its own registry/runner. `worker_key_id` and `toolchain_id` are lowercase
64-hex SHA-256 identifiers; runtime/worker/actor are bounded identifiers. No
actual private keys are ever fields. The plan and envelope contain a private
absolute project path; keep them inside trusted service, never in public
screenshots, general telemetry or report exports.

Action requests have only `kind`, `cwd`, `path`, and ordered `argv`; the generated
plan additionally contains SHA-256 of canonical argv for each action. Only root
cwd `.` and the following narrow forms are supported:

| Kind | Capability | Allowed form |
|---|---|---|
| `blob-read` | `snapshot.read` | exact relative tracked regular blob path; `argv=[]` |
| `git-status` | `snapshot.read` | `git status --short` optionally `--branch` |
| `git-diff-stat` | `snapshot.read` | `git diff --no-ext-diff --no-textconv --stat` |
| `proof` | `proof.run` | `git diff --check`, known unittest syntax, `node --test` with explicit eligible relative tracked JS path arguments (runtime revalidates) |
| `codex-start` | `provider.codex` | canonical `codex exec --sandbox workspace-write --ephemeral --json`, optional validated `--model`, optional `--effort`, trailing stdin `-`; separate provider approval and actual adapter/executable identity mandatory |

Non-blob actions use `path=None`. These are logical action forms, **not** shell
commands. Git metadata inspection here uses fixed local read-only helpers; this
module performs none of the proposed actions. Exact action order and max count
are signed (1–16); capabilities must be precisely the required set. Timeout is
1–3600 s and output limit 1–16 MiB; the actual runner is responsible for making
those restrictions true and may impose tighter limits only by newly reviewing
the changed plan. This manifest does not declare CPU, memory, egress, storage,
model price or token enforcement. If these are needed the runner must have
separate, independently verified enforcement; no silent best effort. Expiry is
1–3600 s, checked against trusted server clock and again after Git inspection.
Clock overrides in API are for synthetic tests/trusted service clocks, never
request fields. Security assumes a trustworthy coordinator clock.

## Queue and effect fencing

`verify_issued` checks the same exact current context and issued signature/status
for a separate metadata-only delivery or reservation without consuming it.
An observation cannot authorize a launch: the later effect must independently
rebuild the current inputs and atomically consume in its queue fence.

Use `verify_and_consume` in the same SQLite write transaction as the queue's
claim/effect fence (or with `in_transaction=False` for the standalone synthetic
flow). Always rebuild `current_plan` from authoritative **current** sources;
never reuse the signed plan as its own expected value. Before work, verify the
materialized exact snapshot/runtime under the worker's ownership. A receipt
contains only consumed nonce, plan digest and `executed=False`; it is not a
returned process handle or completed job.

```python
# Prepare schema earlier. Consume and the actual queue fence are atomic. On any
# failure, caller rolls back both; never launch on an exception or an
# uncommitted transaction. Choose exact existing C queue CAS operations here.
conn.execute("BEGIN IMMEDIATE")
try:
    # Rebuild current_plan from current verified job/snapshot/worker observations.
    consumed = r.verify_and_consume(conn, envelope, current_plan,
                                    authority=local_authority,
                                    in_transaction=True)
    # Durable queue compare-and-set claim/effect fence for this same job.
    # Abort/raise if ownership/lease/attempt changed; rollback below.
    conn.commit()
except BaseException:
    conn.rollback()
    raise
```

`in_transaction=True` requires the caller's existing `BEGIN IMMEDIATE`; Python's
SQLite API cannot determine whether a caller actually obtained an immediate
vs deferred lock. It must be on the very same connection. Conditional update
`WHERE state='issued'` and unique nonce allow exactly one committed consumption.
Crash after consumption or uncertain effect is **not** a reason to reuse a
nonce; inspect the durable job and seek new review. A valid HMAC not recorded
in this store is refused. `revalidate_consumed` checks that the committed
approval is still current, not expired/revoked/cancelled, before the next
controlled action/effect fence, and is not another claim or grant to replay.
The caller must fence each execution/owned process precisely and cannot use it
to launch additional work. Revocations are serialized with consumption. If an
effect is already running, the owner must stop its owned process using the
runner's cancellation mechanism; these methods do not kill processes, and
there is no guarantee of retroactive revocation of a completed effect.

`cancel(conn, nonce, actor=..., allow_manage=True)` and `revoke(...)` stop
further use, including pre-effect revalidation of consumed approvals.
`revoke_key(conn, kind="worker"|"authority", key_id=..., actor=...,
allow_manage=True)` permanently blocks that key and invalidates outstanding and
new approvals bound to it. Management actor/decision is likewise trusted local
context, not request data. `status` returns recorded lifecycle state plus
expiry/key-revocation observations and `execution=not_attested`; it does not
validate project/snapshot/worker scope, carry raw plan/actor, or prove a worker
ran. There is deliberately no authorization based on status alone. Queue and
process cancellation, credentials, actual enforcement, release permissions and
proof/verification remain separate.

## Local verification and limitations

`PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p test_runtime_manifest.py -v`
uses only fictional local Git repositories and SQLite stores. It verifies an
actual independent HMAC computation; tampered fields/key and valid HMAC without
recorded issue; changed reviewed/expected plan, argv/path/commit/root and
registry scope; fresh-path restored database; changed job/snapshot/worker/key/runtime/toolchain/limits;
closed action grammar and strict JSON; expiry (including during inspection);
revocation and cancellation; six concurrent independent database connections
with one committed consume; and caller-owned queue-fence commit/rollback. The
queue-fence unit fixture is a synthetic table, not a production runner or full
C queue integration. Tests do not call a model, remote worker, real snapshot
service, real credentials or network. End-to-end native integration, actual
worker authentication and enforcement of isolation/egress/limits separately
require tested runtime and explicit consent; absent those, report UNKNOWN or
BLOCKED rather than remote-ready, sandboxed or verified.
