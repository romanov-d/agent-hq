# Local team analytics (#84/#85)

Read-only Python API for an authenticated, explicitly granted team selection.
It composes the same canonical [project analytics](project-analytics.md) dataset
used by the owner dashboard. This is **not** a remote team endpoint, SSO
integration, public dashboard, multi-tenant web deployment or a billing access
grant. It does not handle actual external worker/provider accounts. Use local
trusted code with an explicitly selected existing database.

## Exact scope and common period

```python
from agenthq import team_analytics

# The same exact ID + registration_digest selectors used by team_workspace.
# Obtain the credential and references from your local authorized team context.
snapshot = team_analytics.report(
    conn, credential, org_id, project_refs=authorized_selection, preset="30d"
)
for selected in snapshot["projects"]:
    report = selected["report"]
    table = [r for r in report["rows"] if r["scope"] == "period"]
    chart = [r for r in report["rows"] if r["scope"] == "bucket"]
    # report["csv"] is the same snapshot's exact rows, not another query.
```

The caller selects an explicit list of at most eight
`{"project_id": <positive integer>, "registration_digest": <64 lowercase hex>}`
references. An exact duplicate is deduplicated; conflicting references fail.
Selections are never replaced by names, paths or current numeric IDs alone.
Every selected grant and current active membership is checked in the same
SQLite snapshot before any analytics/history queries. The digest is a selector,
not an authentication secret. An org admin still needs a project grant.
Credentials, actor IDs and raw project scope tokens never leave the report.
A stale, revoked, expired, cross-organization or missing grant rejects the
entire request with no partial analytics or count of inaccessible projects.
The team entrypoint requires a fresh read transaction; a caller-owned open
snapshot is rejected before authorization. Otherwise a WAL reader can see
old membership after revocation. In-flight reads remain coherent at their
authorized observation; the next request is independently authorized.

Presets `7d`, `30d`, `90d` and custom integer UTC epoch `start_utc`,
`end_utc` have the same half-open interval semantics as individual analytics.
A single trusted fractional observation is captured for all selected projects;
the period ends at an integer UTC second. No public/caller time override. All
windows are identical; a mismatch fails closed. A reviewed local
`catalog_digest` may be selected explicitly for list-price estimates, not
automatic tariff download/review or account billing. Pricing selection is
rejected without at least one explicitly selected granted project.

## Scope of disclosed data

Granted project viewers, reviewers, operators and project admins may read
exact creation-bound operational metrics in their assigned project. A project
read grant does not authorize access to legacy board tasks, journal entries or
session associations; historical rows with only a reused numeric project ID
are excluded, including any count of withheld old registrations. No raw
names, paths, prompts, task/checkpoint text, source model labels, session IDs,
reviewers or comments are included.

The team projection intentionally omits billing account groups and even reads
no billing line/account tables. Legacy operator-imported usage receipts (including reported actual cost) are not read or disclosed. Coverage denominators explicitly exclude that source.
Reviewed API list-rate estimates remain explicitly token-only subsets,
not invoices or subscription charges. Disjoint receipt lanes, unknown values,
scope-bound proof/acceptance, observation-based runtime vs human time, and
exact CSV semantics remain the same as the individual report.

`projects` returns only the explicitly selected authorized references, each
with its own masked analytics report, including exact CSV and fingerprint.
`selected_projects` counts those successful selected references only.
`totals: null` is intentional: a team is not the sum of arbitrary scoped
projects. Workers, wall-clock intervals, requests and billing cohorts may
overlap. There is no cross-project token, time, concurrency, cost, ROI or
saved-hours claim. Team-wide metric attribution requires an additional
verified accounting and interval model. An empty selection is valid after
organization membership authentication; it returns no project data.

The API accepts at most 8 refs, up to 12,000 matching history/input records
conservatively budgeted before analysis, up to the existing per-project
24,000 output rows and 48,000 rows across the selected results. Exceeding
a limit fails closed without a partial report. These cardinality guards
are not a latency or database-query-plan guarantee. No storage migration,
credential issuance, account calls or background tasks occur.

## Local CLI

From the checkout, run

```sh
python3 -m agenthq.team_analytics --db /absolute/path/to/agent-hq.db \
  --org example --project-ref 1:REGISTRATION_DIGEST --preset 7d
```

Replace the example arguments with your existing authorized references.
The CLI prompts for the bearer credential without echoing it. Do not put
credentials in command-line args, environment variables, URLs or scripts.
Noninteractive input and echo fallback are rejected. The existing SQLite
database opens with `mode=ro` and `query_only`, without running migrations.
The CLI writes the full JSON report to stdout; treat it as sensitive
operational information and do not redirect it into shared/public logs or
publish it. Generic errors omit SQL, paths, credentials and other tenant
details. The CLI is a trusted local tool, not a way to delegate OS/DB access.

## Verification

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -W error::ResourceWarning -m unittest discover -s tests -p test_team_analytics.py -v
```

Temporary SQLite with two organizations, three synthetic projects and
overlapping confirmed intervals. Checks same-snapshot values and CSV,
deduplication, all four scoped roles, no organization-admin bypass, exact
selection failures before any analytics, scope/credential/member/grant
revocation, expiry, rebind with new admission and new grant, no old
registration metrics, no billing reads and no totals, history/output budgets,
fresh-snapshot enforcement, concurrent WAL grant revocation and existing
read-only CLI storage. The hidden CLI
prompt is mocked at its boundary for deterministic tests; no real credential,
remote transport or user data is used.
