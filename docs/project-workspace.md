# Scoped project workspace (#75/#77)

Projects open a complete internal page, not a drawer. Seven tabs share the same exact registration: Summary, Tasks, Journal, Runs, Proof, Usage, Settings. Existing task-board, journal, mission, review and settings actions are linked to their actual handlers when the corresponding records are loaded and scoped. Historical records remain readable without pretending to be actionable.

## Routing and scope

`projectWorkspaceURL(id, token, tab)` returns `/?open=project%3A<ID>&project=<registration>&tab=<tab>#projects`; the token is the existing 32-hex project registration, not a credential. `projectWorkspaceLocation()` recognizes this route and returns `{id,token,tab,valid}`. Old scoped project links without a tab open Summary. Missing or stale registration does not silently select the current project. `ProjectWorkspace()` renders `<hq-project-workspace>`. The shell provides `navigateProjectWorkspace(id,token,tab)` and `leaveProjectWorkspace()` and routes browser popstate/refresh; no separate server mutations are added. Existing quick detail drawer is available from Settings, and Appearance remains personal/global.

All reads use `/api/action` with `X-AgentHQ` and the selected project id/registration. `project_history_summary` supplies aggregate counts and bounded previews. `project_history_page` provides scoped keyset history with stream, limit, cursor and filters: tasks, journal, runs, missions, mission tasks, sessions, exact proofs and usage receipts. It can reach records outside the recent global state cache. Task and mission shortcuts require exactly matching records; evidence/diff links require a valid checkpoint. Cursor drift offers a first-page reload; rebind invalidates the page. Tab/stream history, filters, scroll and pagination are kept in per-registration in-memory view state for Back; browser reload preserves exact registration and tab and starts first page. Late responses are ignored after route/scope change, or abort/disconnect. Data is text-rendered, without injected source HTML.

## Runtime and usage

`project_runtime_report` supplies observed managed attempts, claims, summed ended agent-seconds, union elapsed and concurrency, separately from unknown remote activity. It reports its exact UTC window and coverage. `project_usage_report` supplies separated native, legacy, provider-export and synthetic receipts, request/aggregate lanes, known subsets and missing counts. Overlaps/ambiguous receipts withheld by the backend are explicit. API-equivalent estimates are not bills; unpriced remains unknown. Billing exports remain unauthenticated, broken down by issuer/account digest prefix, kind, currency/unit and allocation. No UI-side token/cost totals or price guesses. Usage and time dates are UTC [start, end exclusive]; history dates use the read-model's stated basis. Empty sources are collapsed and unknown metrics stay distinct from zero.

## Verification

The disposable browser fixture starts a localhost server with the real `project_history`, `project_activity_metrics`, `usage_normalization` read models against synthetic SQLite data. It simulates the shell's route setters and action handlers only; its test-only drift/rebind endpoints are not application routes. Run within the integrated repository with an installed Playwright and its Chromium + WebKit browsers:

```
PLAYWRIGHT_MODULE=/absolute/path/to/playwright node tests/project_workspace_browser.cjs
```

Optional `PROJECT_WORKSPACE_SCREENSHOTS=/absolute/output/dir` saves previews. `AGENTHQ_EXTRA_PATHS` is a lane-development-only import path for parallel read-model source; omit it in the integrated checkout. Test matrix covers 7 tabs × 4 widths (320/390/768/1440) × 2 themes × 2 engines, scoped history >300 entries, actionable exact proofs, status/runtime/usage labels, no document overflow, 8px minimum horizontal action padding, 44px mobile targets, filtered/paginated history, Back, refresh, old links, wrong registration, cursor drift and project rebind. Shell integration still requires its own regression gate.


### Project appearance

Click the folder badge on a project card or in the project workspace header.
Pick a bundled Phosphor icon and one of the fixed color choices, then **Save**.
**Cancel** leaves the record unchanged; **Reset** selects the default folder/
graphite combination (saved only on confirmation). The badge is also reflected
in the current project selector and task-board picker. No arbitrary SVG, file,
URL or color/style payload is accepted.

The dashboard stores these display-only preferences in SQLite with the exact
current project registration and a revision fence. A second window cannot
silently overwrite a newer saved preference. Deleting or rebinding a
registration does not inherit its former appearance. The narrow loopback
action `project_visual_set` accepts only project ID, current project token,
a bundled icon/color pair, and the expected appearance revision. It does not
change the repository, project execution or permissions. Preferences remain in
the local workspace backup as ordinary non-authority metadata.

Tests: `python3 -m unittest discover -s tests -p 'test_project_identity.py'`
and `PLAYWRIGHT_MODULE=/path/to/playwright node tests/project_identity_browser.cjs`
use disposable registered projects, actual SQLite, and the real packaged
dashboard. They check reload, per-project isolation, rebind, stale/concurrent
updates, reset, card/header/task-board picker consistency and mobile overflow.


### Materials tab

Open a registered Git project's **Materials** tab to inspect its current commit.
The bounded metadata list enumerates up to 200 safe regular tracked paths from
that exact tree. It excludes linked, untracked, credential-like and unsupported
paths. No working-tree traversal, file upload or arbitrary URL/file access occurs.

Select a tracked row to explicitly preview the selected path, full commit and
exact blob. Supported Markdown, diagrams and canvas primitives use the same
inert artifact preview as Artifacts. Other bounded UTF-8 text uses plain text;
image formats expose header metadata only, not pixels or downloaded content.
Files that fail size, encoding, conservative credential or parser checks are
unavailable for preview. **Copy reference** produces a local commit:path
reference, not a public URL.

After reviewing a current safe text blob, **Pin exact reference** validates the
selected registration, HEAD, literal path, blob ID and reviewed content digest
again in the local writer transaction. It records one idempotent metadata-only
artifact reference in the existing scoped workspace knowledge store, without
copying source or changing Git. References stay attached to their exact commit;
older pins are marked historical rather than silently moved to HEAD. Pinning
does not activate instructions or grant execution. Project guidance shows
actual local skill pin and bounded rule-library inventory counts, not provider
authorization.

Verification: `python3 -m unittest discover -s tests -p 'test_project_materials.py'`
and `PLAYWRIGHT_MODULE=/path/to/playwright node tests/project_materials_browser.cjs`
use disposable real repositories. They check current and historical commits,
scope/path/blob and sensitive text exclusion, pin/reload/idempotency, the actual
workspace knowledge record, and browser previews in Chromium/WebKit.
