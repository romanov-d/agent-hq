# Project history and Summary (#76)

The local Project workspace has a shared read-only history model. It reads stored
SQLite records and avoids `core.state()`'s global dashboard limits (300 journal
rows, 200 sessions, and a 60-day completed-task window). It is not a new event
store, remote authorization API, transcript index, live agent probe, or billing
integration.

## API contract

```python
from agenthq import project_history

summary = project_history.summary(conn, project_id, scope_token)
first = project_history.page(conn, project_id, scope_token, "journal", limit=50,
                             filters={"start": "2025-01-01", "kind": "result"})
if first["next_cursor"]:
    second = project_history.page(conn, project_id, scope_token, "journal", limit=50,
            filters={"start": "2025-01-01", "kind": "result"}, cursor=first["next_cursor"])
```

Use the explicit selected registration nonce and project ID on every request.
The local server owns authentication/exposure boundaries. A project ID, nonce,
or cursor is **not** a user credential or a replacement for team authorization.
The module does not expose a route or change existing access policy.

Each `page` response contains `schema`, `project_id`, `stream`, `items`,
`total`, `limit`, `next_cursor`, normalized `filters`, `observed_at`,
`date_field`, `date_basis`, `order`, and `complete`. Default page size 50, maximum
100. No limit on the number of pages, and no global project-wide truncation.
`complete` means no next page of this particular unchanged matching projection.

| Stream | Source and date field | Selected metadata |
| --- | --- | --- |
| `tasks` | current `tasks.project_id`; `created_at` | ID, bounded title, board status, priority, due, same-project parent ID, revision, created/started/done timestamp |
| `journal` | current `entries.project_id`; `ts` | ID, typed kind/actor category, same-project task link, bounded preview or explicit `preview_withheld` |
| `sessions` | current `sessions.project_id`; `started_at` | local row ID, provider label, open/ended recorded state, archive/import flags, start/end; never assumes live process |
| `missions` | exact immutable creation-time mission binding; `created_at` | ID, bounded title, pinned Git SHA if present, stored status/counts using the existing mission proof predicate |
| `mission_tasks` | same bound mission; `created_at` | task/mission IDs, title, status, priority, latest attempt ID, `proof_current` |
| `runs` | attempt joined through task and exact bound mission; `created_at` | attempt/task/mission IDs, provider/role/requested model when recorded, checkpoint SHA, observed runtime start/ping/end/exit, lease expiry flag, current proof |
| `proofs` | evidence joined through actual attempt and bound mission; `created_at` | proof/attempt/task/mission IDs, pass/fail, SHA, checkpoint SHA, `current_verified`, `exact_review_packet` |
| `usage_imports` | legacy immutable imported receipt joined to same exact registration and bound attempt; `reported_at` | validated receipt metadata, attempt/mission IDs, nullable token/cost fields, explicitly not authenticated billing |
| `usage_native` | recorded native provider terminal observation on bound attempt; `recorded_at` | attempt/mission IDs, requested profile metadata, validated token subsets, cost unknown, no claimed billing |

`exact_review_packet` only indicates that the stored evidence SHA and the
attempt's recorded checkpoint SHA are valid and equal. It is not proof of a
currently available review artifact or an independently accepted/merged result.
The existing scoped verification/review APIs retain their own gates.

Filters apply **before** pagination and counts:

- `start`, `end`: optional ISO calendar days (`YYYY-MM-DD`), inclusive. Date
  fields are listed above. The three legacy date streams preserve recorded
  local-naive dates because their original timezone is not available; numeric
  mission/attempt/usage dates are UTC. Never reinterpret legacy timestamps as
  UTC. Unknown dates remain visible in all-time history and are not matched by a
  date range.
- `status`: stream-specific board/mission/run/session/proof state; `kind` only
  for the journal; `provider` only for the session/run/usage streams.
- `query`: searches displayed sanitized labels, IDs, SHA, provider/role/model
  and status only. It never searches hidden text, task bodies, provider-native
  session IDs, private source files or command outputs. Malformed filters and
  obvious path/credential queries are rejected; an exact full Git SHA is
  supported. Unknown fields and invalid dates are rejected rather than ignored.

IDs sort descending in recorded insertion order, with stable unique row keys.
Legacy usage imports sort by recorded time then provider/fingerprint (their
composite key is represented by a stable digest). Ordering is explicitly
recorded history order, not an assertion that the underlying work happened in
this chronological order. Date filters use the documented record timestamp.

## Snapshot consistency

A read transaction protects each summary/page request, without persistent writes
or a lock carried across requests. The cursor is versioned, bounded, and MACed
with an ephemeral process-local key. It is bound to the exact durable store
identity, project nonce/ID, stream, normalized filters, page size, first-page
observation clock, a digest of the ordered matching records, and the last row
key. On each continuation the matching scoped projection is recomputed.

This prevents mismatched filters, foreign scope/store/stream, fabricated cursor
positions, and silently skipped/de-duplicated rows when matching records change.
A conflicting continuation raises a refresh error; restart pagination at the
first page. A process restart invalidates old cursors as well (the project URL
still identifies its selected registration). Same-projection changes in another
project do not invalidate this cursor. The cursor is an opaque local pagination
mechanism, not a bearer grant. This implementation scans the matching scoped
projection on each page to detect drift, retaining only a bounded page in memory
(except the existing mission summary projection). It prioritizes correctness and
safe consistency over an indexed server-side persisted snapshot. Very large
histories may later benefit from an independently reviewed indexed versioned
read model; this does not justify silently imposing the old global cap.

## Summary and truthful counters

`summary()` returns the selected project metadata, `counts`, `tasks_by_status`,
`mission_tasks_by_status`, up to eight prioritized open `attention` tasks,
latest five journal/run records in `recent_activity`, `observed_at`, and
coverage. Counts and page rows use the same source projections and scope rules.
Board `open_tasks`, `closed_tasks`, `overdue_tasks`, `root_tasks`, and `subtasks`
are derived from those board records, with a same-project relationship check.
Overdue means an open task due before today's local recorded date; missing due
dates are not overdue. `closed_tasks` includes done and dropped tasks, not just
completed work. Mission counts are separate from board-task counts.

`current_verified_tasks` uses the existing latest-attempt/checkpoint evidence
predicate and is checked against the number of current proof rows. It is not
human acceptance, merge, production status, or a fresh execution proof. Those
values remain unknown here. Native runtime observations and lease flags are
metadata: a recent ping is not a live process query, and session `open` is not
agent liveness. Time unions/peak/concurrency and full source-aware usage/cost
math use their dedicated metrics lanes. The two usage history streams expose
only legacy receipt and native observations; they do not add overlapping tokens,
infer price, convert currencies, compute API-equivalent or claim a real bill.

## Scope and sensitive content

- Exact current project nonce and durable DB identity are checked inside the
  same read transaction. Rebind/deletion/reuse invalidates old scope/cursor.
  Normal path rebind for a project with associated history must require a new
  explicit registration; the existing core guard is separate from this module.
- Existing board/journal/session data predates durable per-record registration
  bindings; this is explicitly reported as `current_project_association_only`.
  Old rows cannot be retrospectively attested to their original repository.
  Historical cross-project parent/task links are withheld, without silently
  modifying or deleting old records.
- Mission history is stricter: only current exact creation-time mission
  attestations qualify. Legacy unbound or old rebind missions and their
  attempts, evidence, and usage are withheld, with an explicit count, not
  re-attested or reclaimed on read. No legacy history is deleted or reparented.
- Local owner-maintained labels and journal previews are bounded plain text.
  The full bounded input is conservatively screened for recognizable secret,
  credential, private path, URL, identity, control characters, multiline dump,
  or long opaque-token patterns. Suspicious labels are replaced by typed fallback
  or null, suspicious journal previews are withheld. This is a conservative
  heuristic, **not DLP**, and cannot guarantee that arbitrary plaintext is not
  sensitive. These previews are only for the owner-local dashboard, not for
  public/team exports. Existing local details and future remote routes need
  their own explicit reviewed access/data minimization.
- Raw task bodies, prompts/transcripts, native session/turn IDs, working
  directories, repository/worktree paths, worker/lease/runtime handles,
  command arguments/results, output/log text, raw receipt bodies, and provider
  options are never returned by this model. No Git or filesystem content read,
  network access, migrations, live provider calls, or background tasks occur.

## Verification

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p test_project_history.py -v
```

Synthetic fixture: two similarly named projects with disjoint history, one
including 335 journal rows, 225 sessions, and 75 closed tasks over 75 recorded
days, plus a larger other-project history. Includes actual mission/task/attempt
metadata, historical proof and separate observed usage, withheld legacy mission,
page traversal and date/tie filters, stale/malformed/foreign/cross-DB cursor,
forged cursor MAC, delete/recreate and rebind, secret/path/foreign-link
withholding, no search oracle, proof drift, unknown/empty and read-only checks.
No actual model or provider account was used, and no production data is part of
these tests.
