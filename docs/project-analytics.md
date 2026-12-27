# Project analytics: period and efficacy evidence (#84/#85)

**Local single-project analytical foundation.** It composes the existing exact
project history (#76), observed activity and runtime interval engine (#79/80),
and source-aware usage/pricing/billing receipt engine (#81–83). This is not a
new persistence store, provider-account connection, remote team dashboard,
measured ROI study, or production analytics release. The local dashboard exposes the report under **Projects → project → Analytics** using the same exact-registration action as the Python read contract. Team portfolios and team attribution
are separate work, not an arithmetic sum of these local reports.

## Local dashboard

Open a registered project and choose **Analytics**. Select 7, 30 or 90 trailing
days, or use **Custom** with an inclusive UTC end date (one day is allowed).
The actual server interval is always shown; future ends clip at observation.
Change **Metric** to compare the whole-period value with its UTC intervals.
Current stock and unallocated billing lines deliberately have no historical
chart. **Pricing catalog** can select a previously reviewed local tariff by
digest; the UI does not download or approve prices. Unknown is never zero.
**Export CSV** downloads all rows from the displayed snapshot, not just the
selected metric. It makes no request. Use **Refresh** to capture a new snapshot.
This is the loopback owner dashboard, not a public or multi-tenant report.

[Desktop screenshot](img/project-analytics-desktop.png) · [Mobile screenshot](img/project-analytics-mobile.png).
Both use the disposable timed fixture, not a user's account.

## Owner-local agent CLI

From the registered repository (or its non-repository subfolder), use the
same exact dashboard read model without opening the browser:

```sh
agent-hq agent analytics --preset 30d
agent-hq agent analytics --preset custom --start-utc 1798156800 --end-utc 1798243200
agent-hq agent analytics --preset 7d --format csv > project-analytics.csv
# Optional, select an already reviewed local catalog by its exact digest:
agent-hq agent analytics --catalog-digest REVIEWED_CATALOG_SHA256
```

The JSON envelope `agenthq.agent-analytics/v1` contains `project` with its
local registration digest and status, and `analytics` containing the **unaltered
project_analytics/v1 snapshot** (including exact rows, CSV, dataset digest and
coverage). `--expect-registration` accepts the digest from an earlier agent
brief, history or analytics read to fence a replacement project or restored
workspace. `--include-archived` explicitly permits only the selected archived
project; no other project can be implicitly included. `--db` selects an
existing canonical owner-local workspace; no scan, creation or migration.

`--format csv` prints only the CSV from that invocation's snapshot. If JSON
and CSV must have the **same observation**, use the `analytics.csv` string
already returned in JSON; running the command again creates a fresh read.
This owner-local report includes the same masked billing groups only where
already linked by the existing reviewed owner grant, no raw account IDs,
keys, native session identifiers or actual authenticated statement claims.
No price fetch, provider authentication, model execution or team credential
access is added. The historical `agent-hq usage report/import` commands
remain the separate legacy import/report contract, not the dashboard's
source-aware v2 report.

## One report → chart, table, and export

```python
from agenthq import project_analytics

snapshot = project_analytics.report(conn, project_id, scope_token, preset="30d")
rows = snapshot["rows"]
chart_rows = [r for r in rows if r["scope"] == "bucket"]
period_rows = [r for r in rows if r["scope"] == "period"]
current_rows = [r for r in rows if r["scope"] == "current"]
# Export the CSV from this *same* snapshot, without recomputing the table.
with open("project-analytics.csv", "w", encoding="utf-8", newline="") as f:
    f.write(snapshot["csv"])
```

`report(conn, project_id, scope_token, *, preset='7d', start_utc=None,
end_utc=None, catalog_digest=None, now=None)` requires the exact current local
project registration. `now` is a trusted internal test-clock argument,
**never a browser/API selector**. No persistence or background task occurs.
The report and all buckets run in one SQLite read snapshot. If the caller
already owns a transaction, it is retained and never committed or rolled back
by the analytics module. Scope is checked inside the transaction. Rebind/delete
or wrong project/token fails closed; raw identities are not an authorization
mechanism.

Report structure:

- `schema`, `project_ref` (masked durable registration reference), `observed_at`,
  `window` (selected preset, requested/effective UTC end, duration and clipping),
  `buckets` (index, exact start/end and partial flag), `bucket_width_seconds`;
- `rows`: canonical typed metric records, each with `scope` (`current`, `period`,
  `bucket`), `bucket` index/null, `start_utc`, `end_utc`, `metric`, `source`,
  `unit`, `aggregation`, `value` (integer, number, exact decimal string, or
  null), `known`, and optional fixed `note`. This is the **only** numeric
  projection for table, charts, and export;
- `csv`: corresponding row-for-row CSV, including the masked project reference
  and observation time; `dataset_digest`: fingerprint of the same snapshot rows
  and period, not an identity credential. Export the CSV stored alongside the
  displayed report rather than making an independent new query (which might
  observe changed project state);
- `billing_groups`: masked exact billing group refs with typed kind, unit,
  allocation and currency; `catalog`: optionally selected reviewed tariff
  reference (masked digest, review timestamp and entry count), not permission
  to call a provider; `coverage` and `consumer_contract` describe unknown and
  nonadditive values.

`null` means **unknown**. A recorded zero is a known zero. In CSV, unknown numeric
values are blank with `known=False`, never silently converted to zero. API list
rate **microUSD** estimates retain the normalized receipt engine's exact decimal
strings, rather than rounding each row or calculating the amount again. The
presentation layer formats them for display. Signed billing adjustments are
retained in their exact units. No aggregate fee or credit is attributed to a
particular accepted task unless such attribution is independently verified.

## UTC period and observations

Presets are exact trailing 7, 30 or 90 *24-hour* UTC intervals, ending at the
current observed integer second. Custom interval uses `preset='custom'` with
explicit integer UTC epoch-second `start_utc` and `end_utc`; start < end, include
start and exclude end. Future requested end is clipped at observation, and
future/empty start is rejected. No implicit local timezone or historical-live
state inference. The current stock and current heartbeat/lease checks retain
actual fractional observation time, preventing a valid ping during the present
partial second from being incorrectly excluded as future. The period cutoff is
integer seconds to match the canonical usage engine.

Bucket widths are one day for up to 31 days, seven days for up to 217 days, and
a bounded adaptive whole-day interval for longer ranges, with at most 32 buckets.
Boundaries align to UTC epoch multiples (seven-day interval is not an ISO week
identifier); label the exact interval with the returned starts/ends and partial
flag. All buckets are disjoint, cover the effective requested window exactly,
and use the same canonical source math. The full range is calculated from a
canonical whole-window report, **not** from adding chart buckets. The source
engines' own report windows/limits may reject oversized cohorts; an additional
output-row budget rejects oversized reports rather than truncating counts or
fabricating coverage. This first implementation recomputes canonical source
reports per bucket (bounded number), not a persistent analytics cache.

## Meaning of the metric families

| Family | What is measured | Limits |
| --- | --- | --- |
| `stock.*` from #76 | current board tasks, open/closed/dropped/done, exact mission tasks, attempts, proofs and current verified tasks | Current stock, not historical reconstructed stock; legacy board date fields have no reliable UTC offset. |
| `stock.*` from #79 | current valid claims, active managed attempts, current/possible orphan records | Current owned heartbeat/lease observations, not a census of humans, external workers, model subagents or past liveness. |
| `activity.*` | #79/80 canonical clipped confirmed owned process time (sum/union/peak/mean), starts, retry ordinals, open lower-bound to last ping | Peak/mean/distinct values are nonadditive; runtime is not model thinking, CPU, productive human time or elapsed time saved. Missing exit is not a confirmed completed interval. |
| `outcome.*` | dated stored proof records, known pass/fail, current verified proof recorded within period; current review-state human acceptance/requested changes with actual recorded timestamp | Historic proof is not necessarily current proof. A current accepted decision is not all historical acceptances, full product quality or a merge. Board UTC completion throughput stays unknown because legacy timestamps are naive. |
| `usage.*` | native reported, legacy operator import, normalized exact requests, attempt aggregates, and synthetic receipts, kept separate | Sources and cohorts can overlap. Token subset coverage and receipt counts are not all spend/tokens. Synthetic lane never appears as provider observed totals. |
| `api_equivalent.*` | explicit reviewed date/version tariff applied by #81–83 to exact eligible requests | Token-only API list-rate equivalent, not actual charge or subscription cost. Unknown/missing pricing stays null. |
| `billing.*` | provider-export and synthetic billing groups from exact reviewed local billing account authorization, per unit/currency/line kind/allocation | Not independently authenticated billing or account balance; overlapping and partial intervals handled by canonical source, no prorating, no cross-group or FX arithmetic. |
| `effectiveness.*` | possible claims needing baseline/cohort reconciliation | Unknown: rework seconds, worker time and cost per accepted task, comparable measured human baseline, saved hours, ROI. Retry count is a real ordinal, not proven rework. |

Human acceptance uses the existing `review_queue.acceptance` rule on exact current
mission registrations, latest checkpoint and review state (up to 500 latest
candidates; unchecked count is explicit). The additional date is read only from
the matching current immutable decision context. A review context/checkpoint
change invalidates old decisions; the historical proof record remains in proof
counts. Current accepted count cannot exceed current verified tasks. Current
requested changes are reported separately, including valid non-green review
states, without inventing whether rework actually occurred. `outcome` date-based
current-review counts are specifically labeled **presently current decision
recorded in period**, not reconstructed historical accepted work. A cap, missing
record, stale evidence or unknown timestamp cannot be interpreted as rejected
or accepted. No merge or comparative baseline is fabricated.

## What must never be added across buckets / sources

`aggregation` explains correct chart/summary semantics:

- `sum`: disjoint actual interval/record counts, subject to existing source
  millisecond display rounding; the whole period remains authoritative.
- `peak`, `ratio`, `distinct`, `stock`: never add across rows/buckets.
- `cohort_nonadditive` and `subset_nonadditive`: source-specific known subsets
  and unique attempt/coverage counts, not a cumulative project total.
- `period_only`: interval billing amount or coverage for the whole window only.
  Do not prorate revenue/fees/charges by days, infer FX or convert credits to USD.
- `unknown`: intentionally unavailable.

One receipt/attempt may be observed in native, legacy, provider request,
provider aggregate, and/or synthetic records. Do not combine source lanes.
Within a source, distinct accounts/issuer domains or several attempt-aggregate
receipts can make the *whole-window cohort* ambiguous even when each daily bin
looks unambiguous. For any such whole-window lane, all bucket numeric token/cost
subset values (and corresponding API equivalent estimate, if applicable) are
suppressed and marked `whole_window_overlap_ambiguous`. Coverage counts remain
visible and explicitly refer to that bucket's own cohort, not resolution of the
whole interval. The whole-window canonical source value remains unchanged,
including any unambiguous well-covered subset. This prevents a misleading
summable chart for a range whose actual total was excluded. Billing lines are
only reported for the whole period, since an invoice line crossing buckets
cannot be allocated without a separately verified allocation rule.

There is no global `total_cost` or `total_tokens` number, even when the report
happens to have one known source. The metric rows explicitly mark those totals
unknown. `coverage.usage_attempts_without_nonfixture_observation` and
`coverage.activity_denominator_all_scope_attempts` retain the canonical scopes
(all exact registration attempts, not the current-period claim cohort). Unknown
denominators and withheld legacy mission history are visible. A team portfolio
must separately establish membership, project uniqueness, overlap, attribution
and supported metrics; never sum this project report blindly for organizations.

## Privacy and export

The module consumes only selected numeric fields of the canonical A/B/C
reports. It does not expose their project IDs, registration tokens, attempt/task
IDs, local names, paths, prompts, bodies, command/results, worker/runtime/session
IDs, receipt/request/event/account hashes, provider account identifiers, model
labels, or human reviewer names/comments. `project_ref` hashes the exact durable
store+registration under a domain separator. Billing-group refs use that masked
scope and exact grouping; catalog references likewise are masked. Pseudonyms
allow matching within an authorized local report, but they are not anonymization
or cross-store identity. CSV cells are fixed metric/source vocabulary and typed
numeric values, not arbitrary supplied text; no freeform spreadsheet formula
input. The dataset is still sensitive operational data; do not make a public
or cross-organization export by default. Local team/remote authentication,
permissions, authorization, privacy, and file sharing stay separate gates.

No network, provider/billing API, key reads, account operations, priced calls,
repository contents, source scans, new database schema or mutations occur.

## Evidence

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p test_project_analytics.py -v
```

Offline synthetic SQLite fixtures with actual mission, proof, recorded review,
provider-run, receipt and billing table APIs. Source verification includes two
owned-interval metadata observations across UTC midnight (40 agent-seconds,
30 union wall-seconds, peak two), one retry, explicit current accepted and
requested changes, stale proof/acceptance rejection, a capped review check,
current-partial-second heartbeat, seven/30/90/custom and future-end clipping,
source-specific normalized/native/legacy usage, cross-day cohort ambiguity,
reviewed API-equivalent test rate, known zero and signed billing adjustment,
period-only billing spanning midnight, exact cell-by-cell CSV projection,
masked raw identifiers and no writes. Synthetic review packet inspection is a
fixture boundary; no real user acceptance, external worker process, provider
account, live bill, real productivity baseline, or merge is claimed by this
exercise.

Dashboard regression (optional local Playwright install, Chromium and WebKit):

```sh
PLAYWRIGHT_MODULE=/path/to/playwright node tests/project_analytics_browser.cjs
```

Starts the shipped `bin/agent-hq ui --no-open` on loopback using an isolated
temporary HOME and SQLite database with two fixed synthetic run intervals
(20 and 60 seconds). Tests actual project navigation and a scoped deep link,
the four period controls, unknown, recorded zero, current stock, exact download
bytes, invalidated registration, hover insets, themes and viewport overflow.
