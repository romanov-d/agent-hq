# Workspace operations (local, explicit)

## Recipes

A recipe runs **trusted** committed Python scripts in a disposable local workspace. It is not a shell, container, VM or OS sandbox. It never uses the working tree, automatically installs dependencies, copies untracked .env files, uses a model, pushes code or launches anything from the dashboard. Tracked credential-like paths, symlinks, submodules, ambiguous filenames and oversized snapshots are refused. Review all committed source, including imported modules; exact bytes do not establish trust. The initial recipe grammar intentionally supports Python scripts only.

Create a JSON manifest for a canonical absolute Git root and full commit:

```json
{"schema":1,"repo":"/absolute/local/project","commit":"FULL_COMMIT_SHA","timeout_seconds":30,
 "stages":{"setup":["setup.py"],"build":["build.py"],"run":"server.py",
           "test":["test.py"],"archive":["archive.py"]}}
```

`setup`, `build`, and `archive` can be empty arrays; test must contain a script. Each script is exact committed bytes, checked again at launch. All stages must fit one bounded 1–60 second execution budget. The immutable snapshot uses existing Crash Lab limits (512 files, 16 MiB, 2 MiB per blob or the stricter runner limits). No shell strings and no arbitrary interpreter flags.

Run `bin/agent-hq recipe explain manifest.json`, inspect the commit, manifest, and script digests, then use `bin/agent-hq recipe run manifest.json --reviewed-digest DIGEST --allow-execute`. A changed plan rejects the approval. Review isn't an automatic permission; do not pipe a digest back from an unreviewed agent.

The run script must adopt the inherited, already-bound IPv4 loopback socket:

```python
import os, socket
listener = socket.socket(fileno=int(os.environ["AGENTHQ_RECIPE_LISTEN_FD"]))
# Attach this listening socket to your trusted HTTP server.
# Expose GET /health -> HTTP 200 after local initialization.
```

Each run gets an isolated temporary HOME, project projection, `AGENTHQ_RECIPE_DB`, unique port (`AGENTHQ_RECIPE_PORT`), and unique instance ID. It gets no inherited tokens or proxy settings. Other scripts receive the same port, loopback host, and DB path, not the socket FD. The test scripts must verify actual behavior; HTTP 200 is readiness only. The archive stage runs after the owned server is stopped and may validate final local state. After confirmed owned group cleanup and verified workspace identity, the retained archive is only the JSON stage-level report. Raw output, private local DB, generated files and source are removed. If any setup/build/run/test/archive child cannot be proven stopped through the owned-group fence, all subsequent stages are blocked, including archive, and the report explicitly returns `state=cleanup_uncertain`, `workspace_removed=false` and the exact retained private workspace path. No follow-up direct PID signal, group retry or automatic deletion is attempted. The operator must reconcile that one retained fixture before removal. A failed workspace-removal/changed-identity check also reports `workspace_removed=false`. Process ownership, FD handoff and bounded execution are not host isolation for arbitrary code. Detached descendants remain outside the cleanup guarantee; use trusted ordinary local servers.

The two-server regression is `python3 -m unittest discover -s tests -p test_recipe.py -v`. On a host that permits owned group stop, both synthetic servers expose their own SQLite marker and both ports close. On a host where the operating environment denies group stop, the tests require explicit cleanup uncertainty and a retained private fixture instead of accepting a false green recipe. Separate real finite, no-fork synthetic stages use a test-only natural-exit cleanup adapter to exercise the HTTP, digest, and later-stage uncertainty contracts without broad signals or indefinite fixture servers; this adapter is not production group-stop evidence.

## DAG schedules

This feature records schedule metadata and **never executes** a mission, dispatches workers, or installs a cron job. It accepts a reviewed existing DAG ID and exact digest from the planner. Use JSON or a restricted flat YAML mapping (`.yml` / `.yaml`): one unindented field per line, quoted strings, unquoted unsigned integers, optional whole-line comments. YAML aliases, tags, nested structures, and duplicate keys are not supported. Both formats resolve to the same reviewed digest. Use UTC seconds for the start and timestamps. Supported cron forms are `* * * * *`, `*/N * * * *` where N divides 60, and `M H * * *` for one daily time.

```json
{"schema":1,"key":"nightly","plan_id":1,"plan_digest":"FULL_SHA256",
 "cron":"0 3 * * *","start_at":1798761600,"grace_seconds":300,"max_attempts":2}
```

1. `workflow explain schedule.json` validates the manifest against the registered plan and displays the schedule digest.
2. `workflow register schedule.json --reviewed-digest DIGEST` creates a **disabled** schedule, replaying the same registration idempotently.
3. `workflow preview ID --at UNIX_SECONDS` displays candidate due slots and missed range without modifying the ledger.
4. `workflow enable ID --reviewed-digest DIGEST` explicitly enables recording.
5. `workflow tick ID --reviewed-digest DIGEST` records due slots once using current UTC; later ticks summarize older elapsed schedule windows in bounded ranges with counts, including windows before recording was enabled. They are schedule slots, not proof that any workflow was actually started or failed. It can be manually called from an operator-managed local cron, no daemon or auto-start.
6. `workflow intent ID --slot SLOT --expected-attempts N --reviewed-digest DIGEST` records an explicit dry-run dispatch intent (not a completed run). Repeated stale counters and excessive attempts are rejected. Only due slots within the grace window accept intents.
7. `workflow history ID` lists the last 100 rows per type. `workflow disable ID --reviewed-digest DIGEST` turns off future recording. The history remains available even if a plan no longer matches.

Optional, local operating modes (never installed or started by the dashboard):

* `workflow watch ID --reviewed-digest DIGEST --ticks 5 --interval-seconds 10 --allow-watch` ticks in the foreground, then exits. Defaults to one tick; at most 60 ticks, 1–60 seconds apart. Disable the schedule to reject the next tick. Watching records due/missed slots, **not** jobs or success.
* For an enabled schedule, review one already-recorded UTC slot in `workflow history ID`. Select a ready task in the same DAG. Obtain the exact job digest with `durable --project-id PID --scope-token TOKEN plan MISSION TASK`. Then run `workflow enqueue ID --slot SLOT --reviewed-digest DIGEST --project-id PID --scope-token TOKEN --mission-id MISSION --task-id TASK --job-digest JOB_DIGEST --allow-submit`. This atomically consumes one attempt and queues one concrete job. A replay returns the same job, not a new attempt. New submissions outside the grace window, for exhausted slots or stale/foreign tasks are rejected. Inspect queue receipts in `workflow history ID`.
* To pre-arm one exact slot, use `workflow dispatch-slot` with the same arguments as `enqueue`, plus `--allow-watch --ticks 6 --interval-seconds 10`. It revalidates at enqueue time and exits with a JSON reason (`queued`, `already_recorded`, `poll_limit`, `window_elapsed`). No other slot, task, or built-in retry is authorized. Only `queued` with a job ID means a new submission; `already_recorded` returns the existing job state without requeueing it, even if it was cancelled by restore.
* Enqueueing does not run a provider, execute a command, create new DAGs, recreate completed tasks or retry them. Durable execution still requires its independent review and authorization. Scheduling here is not unattended execution of every node.

All writes are fenced by the reviewed schedule and current exact plan. Tick records no success or execution, and a missed run cannot be silently promoted to a successful workflow.

## Observed usage ledger

`usage contexts` lists the local project IDs and scope nonces without paths. `usage report --project-id ID --project-token TOKEN` reads current mission records, retry counts and observed complete worker runtime. Valid leases are not proof of process duration. Verified checkpoints are separate from human acceptance or merge. Human acceptance is read from the review gate for at most 500 current verified entries; all others stay unknown. Neither estimated savings nor invented usage is reported.

To optionally attach a normalized provider usage export, create JSON from the provider's recorded usage. Do not include raw transcript, prompts, cookies, keys, or payment identifiers. The receipt is identified by an opaque SHA-256 fingerprint; use the fingerprint of the original provider observation. Cached input tokens are a **subset** of the provider-reported total input token count; do not double count them. Cost is literal reported USD microdollars (millionths of USD), or null when absent.

```json
{"schema":1,"source":"normalized_provider_export","project_id":1,
 "project_token":"PROJECT_SCOPE_NONCE","records":[
   {"receipt_sha256":"RECEIPT_SHA256","provider":"openai","attempt_id":7,"reported_at":1798761600,
    "input_tokens":120,"output_tokens":30,"cached_input_tokens":null,"cost_usd_micros":null}]}
```

Use `usage explain export.json` to obtain the review digest without opening the Agent HQ database. After reviewing its content, `usage import export.json --reviewed-digest DIGEST` adds metadata only. Every attempt must belong to that exact project registration. Repeated identical receipts are skipped, conflicting identities reject the whole import. This is operator-imported data, not authenticated provider billing. No automatic transcript discovery or external API calls. Partial sums have receipt coverage; whole-account spend and total tokens stay null if completeness isn't independently known. A literal provider-reported zero is allowed, but missing cost never means zero.

When the native Codex CLI emits one valid `turn.completed` usage object, Agent HQ records only the bounded integer input/output counts and optional cached-input/reasoning-output subsets against its owned attempt. Missing, invalid, contradictory, repeated or stream-truncated terminal usage stays unknown. No text, tool arguments, session identifiers or unknown usage keys are included in the usage ledger. This is native CLI-reported metadata, not independently authenticated billing.

`native_reported` contains those terminal observations; `operator_import` contains explicit imported receipts. The existing `reported` field is an import-only compatibility alias. The ledger reports the union of attempts with observations and the overlap count, but never adds native and imported token or cost sums (an exported receipt may describe the same invocation). No token-derived price or total account spend is inferred.
