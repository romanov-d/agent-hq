# Local runtime budgets (task #60)

`agenthq.runtime_budget` provides transactional local admission and accounting for trusted HQ workers. It is an additive SQLite foundation: no model calls, no payments, no price guessing, no automatic model upgrade/fallback, no changes to provider credentials, and no global schema version bump. It does **not** make a local dashboard safe to expose to the internet. Remote/organization authorization, worker authentication and provider-spend controls are separate work.

## Identity and policy

Use the existing project registration's `scope_token`, not its mutable name, path or recyclable numeric ID. Scope is the exact tuple `{org_id, project_id, scope_token, worker_id}`. In local single-owner queue mode, the trusted caller supplies the fixed `org_id='local'`; the namespace is accounting, **not an authenticated organization**. A trusted operator binds the project registration once with `bind_project(conn, scope)`. That registration cannot be reassigned to another organization namespace. The future authenticated caller must derive both namespace and worker identity from verified session/registration authority, never directly from browser input. Historical rows and receipts survive project deletion or path rebind.

The three cumulative limits apply simultaneously: organization across all its projects and workers; project across all its workers; worker across all projects in that organization. `configure(conn, scope, level, limits)` changes explicitly supplied limits, preserving the others. Levels are `org`, `project`, `worker`. Defaults are maximum 64, 64 and 1 held admissions respectively, and 86,400 seconds maximum reservation lifetime. Set `max_concurrent=0` to prevent admission. `max_duration_seconds` is 1–86,400. `max_cost_usd_micros` is an optional nonnegative **lifetime** admission/exposure cap, not a calendar-period budget or a provider-enforced spend limit. Explicit `None` clears that monetary cap; omitted limits are unchanged. Monetary caps and per-receipt amounts are bounded to 10^12 USD micros. No floating-point money is accepted.

The request includes `cpu_millis` and `memory_bytes` if desired, as advisory metadata only. Requests for `max_cpu_millis` or `max_memory_bytes` other than `None` fail closed: hard limits need an independently verified OS-backed executor. These fields do not make a worktree, timeout or Python process an OS sandbox.

## Optional local POSIX capability proof (not enabled for workers)

The separate owner-local `agenthq.local_resource_probe` tool measures limited
kernel capabilities with a fixed, trusted synthetic child. It never starts a
provider, runs user-selected code, reads workspace data, updates budgets,
changes a signed runtime manifest or installs a daemon.

```sh
python3 -m agenthq.local_resource_probe preview
python3 -m agenthq.local_resource_probe probe --reviewed-digest EXACT_PREVIEW_DIGEST --allow-probe
```

Optional `--cpu-seconds 1|2` and `--address-space-mib 32|64|128` go before the
subcommand and must be identical on preview and probe. JSON binds the exact
fixed bootstrap digest, CPU soft/hard bounds, address-space bytes and watchdog.
The subprocess is a private fixed Python interpreter invocation without a
threaded-parent preexec hook, arbitrary argv, project cwd, ambient credentials,
descendants or group signaling. Each child has an independent 8-second wall
watchdog. No external service is contacted.

* CPU: install and read back exact RLIMIT_CPU soft 1 (hard 2) seconds by
  default, set default SIGXCPU disposition, disable core dumps, and require
  actual SIGXCPU termination of the fixed busy-loop child. The result only
  demonstrates the **soft CPU-time limit** on that process; readback of the hard
  limit is not a demonstrated hard-limit kill. A watchdog kill, SIGKILL,
  unexplained exit or partial/mismatched receipt is not positive evidence.
* Memory: compare an unrestricted control mapping, exact hard/soft RLIMIT_AS
  installation/readback, a small legal mapping, and denial of a mapping
  larger than the cap (ENOMEM/MemoryError); anonymous maps are immediately
  closed without touching pages. A cap that cannot be installed, an
  unsuccessful control, or a cap that does not block the mapping is explicitly
  blocked; no fallback to advisory RSS/data or a weaker limit. Memory evidence
  is **virtual address-space** only, not physical RAM.
* The child nonce and exact returned limit values are checked. Only actual
  kernel outcomes, not local receipt parsers or setrlimit readback alone,
  count. Reports intentionally say `worker_integration_enforced=false`,
  `physical_ram_enforced=false`, `process_tree_enforced=false` and
  `cpu_share_enforced=false`. Exit status is 1 if either requested capability
  remains blocked (including hosts where RLIMIT_AS cannot be installed).

On the tested Apple Silicon macOS host, a real fixed child terminated at
SIGXCPU following the 1-second soft limit. The same machine refused the
64 MiB RLIMIT_AS limit, so address-space enforcement remains **blocked**.
This capability proof is not a provider/worker integration result. CPU-time
limits do not enforce `max_cpu_millis` concurrency/share and RLIMIT_AS is not
a process-tree RAM limit. Existing runtime budget configuration continues
to reject non-null hard CPU/memory claims until a real authorized OS-backed
executor enforces matching semantics for the entire owned workload. Cgroup
or independently verified worker isolation enforcement remains separate.

Run the fixed synthetic proof and parser-failure controls:
`python3 -m unittest discover -s tests -p test_local_resource_probe.py -v`.

## Transaction and dispatch contract

The module uses public commit-owning APIs, or `*_in_transaction` counterparts on the **same SQLite connection** to a caller-held `BEGIN IMMEDIATE` transaction. Never dispatch on a provisional result until commit succeeds. Caller-owned transactions must roll back on errors and on any failed queue lease or reviewed-action check. All IDs, scope and request are exact. Local example (no model call, no actual process launch):

```python
from agenthq import runtime_budget as budget

scope = dict(org_id="local", project_id=1,
             scope_token="0" * 32, worker_id="local-worker-1")
# Illustrative token only: use the actual project registration.
request = dict(job_id=12, lease_generation=3,
               reviewed_digest="a" * 64, duration_seconds=180,
               billing_mode="local_no_api", estimated_cost_usd_micros=None,
               cpu_millis=1000, memory_bytes=256 * 1024 * 1024)
# The caller owns the queue's BEGIN IMMEDIATE and exact lease validation.
budget.bind_project_in_transaction(conn, scope)
budget.reserve_in_transaction(conn, scope, "job:12:3", request)
# Commit queue claim and reservation together. Later, in an independent
# BEGIN IMMEDIATE, revalidate the live queue generation/lease, reviewed plan,
# authority and exact action before calling:
start = budget.mark_started_in_transaction(conn, scope, "job:12:3", request["reviewed_digest"])
# Commit queue dispatch fence + budget transition. A replay has
# dispatch_permitted=False. Only first committed True is permission to proceed
# through the other executor/policy gates, not permission to run arbitrary code.
```

A stable reservation ID is permanently tied to the exact scope, job ID, lease generation and normalized request digest. A changed replay is rejected; an exact repeat is not a new reservation. Different IDs for the same project registration/job/generation are rejected. A newer generation cannot overlap an earlier held admission even on another worker. A stale generation cannot be admitted after a newer generation. Repeated `mark_started` calls never permit a second spawn. At dispatch, limits are rechecked; shrinking a cap before dispatch denies a now-over-limit start without silently changing the reviewed request.

The reserved lifetime starts at admission (including wait time). The first committed start returns UTC `deadline` and advisory integer `remaining_seconds`. The executor must recompute `deadline - time.time()` immediately before spawning the **trusted exact reviewed action**, fail closed if nonpositive, and enforce the smaller of this time and any existing per-action timeout with its monotonic timer. `now=` is only a trusted clock/test override. Clock regression observed in an active lifecycle requires stop, not extended time. This module never spawns, signals or reaps arbitrary PIDs. Do not mark an untrusted external run as stopped solely because a lease expired, a connection broke, the process ID disappeared from a database, or the coordinator restarted.

States and release:

| State | Slot held | Transition |
| --- | --- | --- |
| `reserved` | yes | First valid dispatch fence, cancel unstarted, or expire unstarted |
| `started` | yes | Trusted actual stop, or cancellation asks owned executor to stop |
| `stopping` | yes | Trusted actual stop only |
| `cancelled_unstarted` / `expired_unstarted` | no | Terminal tombstone; never dispatch |
| `settled` | no | Confirmed stop; exact cost receipt may arrive later |

`cancel_in_transaction` releases only a provably unstarted reservation. An already dispatched run becomes `stopping` with `stop_required`. `expire_in_transaction` reaps elapsed **unstarted** reservations and returns overdue/regressed/stopping dispatched records. A queue supervisor must ask the real owned executor to stop them. No elapsed lease/restart releases a dispatched slot. Call `settle_in_transaction(conn,scope,reservation_id,outcome,receipt=None)` after verified local process termination. The permitted terminal outcomes are `completed`, `failed`, `cancelled`, `timed_out`; they are execution outcomes, not mission proof or human acceptance.

If dispatch/termination cannot be proven after a crash, retain the slot and surface the uncertainty. Remote worker stop acknowledgement and durable process supervision require separately verified integrations. A configured budget cannot be claimed enforced on a runner which fails to bind its exact lease/dispatch and observe actual stop. Historical scope may settle the exact original stopped run after a project rebind, but cannot start new work.

## USD-micros evidence and limits

- `local_no_api` is only for trusted local execution known to make no metered model requests; it accepts no estimate or paid receipt. Never use it just because the user has a subscription.
- `metered_api` optionally carries a positive estimate in USD micros. The estimate is provisional exposure reserved for admission, not actual cost or a guarantee of upstream dollars. Missing estimate remains unknown.
- `subscription` and `unknown` may not be assigned hypothetical API cost as actual spend. Their exposure is unknown. A configured monetary cap fails closed on unknown priced work or unresolved prior unknown costs. Lowering a cap does not rewrite receipts or automatically cancel already dispatched work.
- The cap calculation is **observed receipt subtotal + held estimates**, with unknown exposure blocking admission. Even a failed or cancelled dispatched run may have accrued cost. On settlement without exact cost the reservation is terminal, but monetary uncertainty remains; an earlier estimate stays visible until reconciled with its exact receipt. A receipt above the estimate is recorded as-is (even if it exceeds the cap), and subsequent admission fails closed. This is prevention of over-admission, not hard provider spend enforcement.
- Optional receipt has exactly `{provider, receipt_sha256, source, cost_usd_micros}`. Provider is canonical lowercase identifier, receipt fingerprint is SHA-256, source is `provider_reported` or `operator_imported`, amount is explicit nonnegative integer USD micros. Trusted normalization must bind the receipt to that exact reservation, not attach provider-wide/account aggregates or duplicate session/child usage. Receipt uniqueness is global per provider/fingerprint and settlement is immutable. A repeat with identical normalized evidence is idempotent; another source/amount/receipt on an already settled reservation and a receipt reused across runs are denied. A late exact known receipt, including explicit zero, may complete previously missing cost. The module does not authenticate provider exports; receipt provenance is not proof of an invoice.
- `summary(conn,scope)` separates estimated exposure, observed cost (null if none known), provider-reported vs operator-imported counts/subtotals, unknown reservations and remaining admission allowance (null if no cap/unknown; negative if over cap). All amounts are exact integer micros. It is a consistent local snapshot, not per-request or period analytics. No inferred saved cost, subscription cost allocation, or current-list-price reconstruction.

The summary exposes org-wide counts only to its trusted internal caller. Do not route it wholesale to project viewers; eventual authenticated org/project/worker role checks must precede all reads and changes. `status`/`expire` do not expose raw registration tokens or receipt fingerprints. The ledger contains metadata and costs, not prompts, transcripts, API keys or personal information. Keep the DB private, back it up, and retain tombstones. Compaction, archive-period limits, remote billing receipts and distributed queue coordination are intentionally out of scope.

## Verification

```sh
python3 -m unittest discover -s tests -p test_runtime_budget.py -v
```

The tests use disposable local SQLite DBs and competing independent connections, no model/API calls. Cover admission races separately for concurrent slots and estimated exposure, immutable request/receipt replay, malformed/overflow amounts, explicit zero vs unknown, pre-dispatch deadline/tightened policy, restart/expiry/cancellation, stop-required holding, job generation and project incarnation reuse, exact worker/project/organization scope, late receipt, over-cap actual observations, caller transaction rollback and unsupported hard resource enforcement. Real process-limit enforcement is a separate queue/runner integration check; do not interpret this accounting test suite as evidence of actual OS signals, remote shutdown, authenticated invoices or a paid provider budget limit.
