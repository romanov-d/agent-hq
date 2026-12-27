# Review, provider records and AutoWiki

All three features use the selected project's immutable scope token and local SQLite store. The dashboard's **Review & Docs** view exposes local actions only. No command in this module merges or pushes Git, opens a remote issue or pull request, changes provider credentials, installs tools, calls a model, or publishes documentation.

## Review and repair

1. A worker records its normal exact-checkpoint handoff.
2. Run authorized local acceptance checks and collect the pinned evidence packet using the existing [Review packet](review-packet.md) workflow.
3. In Review & Docs open that current attempt, inspect its exact packet and record an independent reviewer recommendation. This can record the result of a separate AI reviewer, but the registry does not launch a reviewer model or cryptographically authenticate its identity.
4. A distinct human operator label records acceptance or changes against that same evidence context. Acceptance requires a passing packet, an accepting recommendation, and current local proof. The worker label cannot review or accept its own checkpoint.
5. For a human changes decision, explicitly queue a repair. The original attempt and evidence remain immutable. The new attempt starts from the preserved checkpoint under the existing runner. A used downstream dependency or exhausted attempt limit blocks this repair and requires a separate integration plan.

Recorded local operator approval is not authentication, external merge authorization or evidence of merge. Automated mission verification continues to represent actual local checks, and optional human acceptance is tracked separately. Replacing a project registration, changing its path, superseding an attempt or changing evidence invalidates the effective decision.

```sh
agent-hq -p example collab scope
agent-hq -p example collab --project-token TOKEN queue
agent-hq -p example collab --project-token TOKEN review ATTEMPT
agent-hq -p example collab --project-token TOKEN recommend ATTEMPT --actor-name reviewer --decision accept --comment 'Reviewed exact diff' --packet-sha PACKET --state-digest STATE --approve
agent-hq -p example collab --project-token TOKEN human ATTEMPT --actor-name operator --decision accept --comment 'Reviewed requirements and evidence' --packet-sha PACKET --state-digest STATE --approve
```

To repair, record a human `changes` decision instead and use `collab --project-token TOKEN repair ATTEMPT --state-digest STATE --approve`. Use the current values returned by inspection, not placeholders from this guide.

## Provider imports and local proposals

The dashboard stages offline JSON fixtures, displays the normalized source data and requires confirmation to import an issue-reference task. It also exposes a local PR proposal form and a CI event observation form. External descriptions are untrusted data; they are not instructions. An imported task has a reference to its staged record rather than a copied external prompt. Repeat imports of the same provider issue in a project link to the original task; they do not silently overwrite it.

The **optional CLI connector** reads one explicit GitHub issue or PR, GitLab issue or MR, or Linear issue. It uses only these fixed HTTPS API hosts, a bounded response, no redirect, no model, and a token supplied by an authorized operator through the environment: `AGENTHQ_GITHUB_TOKEN`, `AGENTHQ_GITLAB_TOKEN`, or `AGENTHQ_LINEAR_TOKEN`. Use a least-privilege read token scoped to the intended repository. No token is saved to a provider record; redact credentials in issue descriptions before importing. A GitHub pull read also requests one bounded check-runs page for the returned exact head SHA. GitLab displays pipeline status only when the returned head pipeline binds to the same SHA. Linear uses a static issue query, not arbitrary GraphQL. Provider checks are advisory metadata, never local mission proof.

```sh
# Offline synthetic fixture; no network.
agent-hq -p example collab --project-token TOKEN fixture github example/repo 7 --file synthetic.json --approve
agent-hq -p example collab --project-token TOKEN providers
agent-hq -p example collab --project-token TOKEN import-issue PROPOSAL_ID --sha256 REVIEWED_DIGEST --approve

# Optional authorized external read; not part of offline test suite.
agent-hq -p example collab --project-token TOKEN provider-read github example/repo 7 --kind issue --approve
agent-hq -p example collab --project-token TOKEN provider-read gitlab group/project 8 --kind pull --approve
agent-hq -p example collab --project-token TOKEN provider-read linear - ABC-9 --approve

# Typed local draft; no GitHub/GitLab PR is created.
agent-hq -p example collab --project-token TOKEN draft github example/repo --base main --head candidate --revision COMMIT --title 'Draft title' --body 'Reviewed proposal' --approve

# A trusted local CI wrapper can record a bounded event with a unique event ID.
agent-hq -p example collab --project-token TOKEN ci-event github example-event COMMIT passed --approve
```

CI events are operator-imported observations, not authenticated provider webhooks. A repeated event ID must carry identical content. No public webhook listener, OAuth registration, automatic issue synchronization, external write or live-service authentication has been tested. Source fixture records are labeled **fixture**; the CLI's actual network-read path uses a separate origin. The tested adapter contract uses mocks, never actual credentials.

API sources: [GitHub REST issues](https://docs.github.com/en/rest/issues/issues), [GitHub check runs](https://docs.github.com/en/rest/checks/runs), [GitLab issues](https://docs.gitlab.com/api/issues/), [GitLab merge requests](https://docs.gitlab.com/api/merge_requests/), [Linear GraphQL](https://linear.app/developers/graphql).

## AutoWiki and documentation drift

Inspect full Git commit hashes from the registered canonical repository, not the uncommitted working copy. The Python AST index emits public top-level functions/classes and public methods, with committed source path, line number, blob hash and signature digest. Markdown can declare references in plain text or comments, for example:

```
agenthq:symbol api.py::calculate
agenthq:symbol api.py::Service.fetch
```

A missing/changed signature, removed marker or unresolved candidate reference requires review. No references means unindexed, and skipped/budgeted/unsupported source yields a partial report. This initial index covers Python and explicit Markdown markers, not semantic prose validation or all language ecosystems. It never imports or executes repository code, modifies docs, writes files automatically, or claims deployment status.

```sh
agent-hq -p example collab --project-token TOKEN docs BASE_SHA HEAD_SHA
agent-hq -p example collab --project-token TOKEN docs BASE_SHA HEAD_SHA --markdown
```

The Markdown output is a local AutoWiki for the named exact commit; relative source links must be viewed against that commit. Review before publishing anything.

## Reproduce

```sh
python3 -B -m unittest discover -s tests -p test_collab.py -v
PLAYWRIGHT_MODULE=/path/to/existing/playwright node demo/collab_browser.cjs /tmp/agenthq-collab-proof
```

The browser smoke starts disposable local Git and SQLite fixtures, executes actual local acceptance proof, records distinct synthetic reviewer/operator decisions, imports a fixture issue, stages a local PR proposal, records a CI observation and detects a real committed API signature change. It blocks nonlocal requests. No real accounts, tokens, external networks or model calls participate.


[Review screenshot](examples/collaboration/review-desktop.png) · [Provider fixture screenshot](examples/collaboration/provider-mobile.png) · [Docs drift screenshot](examples/collaboration/docs-desktop.png). Screenshots show synthetic local data.
