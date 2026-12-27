# Local project QA
Agent HQ creates concrete checks and records observations. It does not claim that a build passed because a manifest, test file, screenshot or runner exists. Keep repository code, manifests and tools trusted. These executions are not OS sandboxes. Project code and reviewed scripts may access files or network as their operator. No tool is installed automatically.

## 33 · Propose and approve tests
```sh
agent-hq qa plan /path/to/repository FULL_BASE_SHA > plan.json
shasum -a 256 plan.json
# Read and approve the exact file first; this only queues an ordinary mission task.
agent-hq qa apply-plan MISSION_ID plan.json --sha256 REVIEWED_DIGEST --title "Verify native checks"
# Run / checkpoint / review the task using the usual mission workflow.
agent-hq mission verify TASK_ID --allow-execute
```
A plan proposes patch whitespace, conventional Python unittest discovery and explicit native Node test paths. It names exact tracked evidence blobs, labels unrecognized stacks unknown and does not infer a passing test, npm script or pytest configuration. Review suitability before approval; edit unsuitable checks through ordinary mission task creation rather than treating a changed plan as an approved generated plan. The exact-SHA plan is regenerated on application and rejected if modified. Separate explicit execution consent remains mandatory.

## 34–37 · Collect real scoped local evidence
An attempt with a pinned mission base and committed checkpoint is required. Each approved manifest names those **full SHA values**. Choose a new private output directory; only sanitized results, digests and tool metadata enter the local ledger. All runs require the exact digest from the reviewed manifest; executable checks additionally require `--allow-execute`.

```sh
shasum -a 256 manifest.json
agent-hq qa collect ATTEMPT_ID browser manifest.json --sha256 REVIEWED_DIGEST \
  --output /path/to/new-private-directory --allow-execute
agent-hq qa inspect ATTEMPT_ID
```

Open the normal exact checkpoint Review Packet and choose **QA**. The inspector groups real evidence and readiness receipts for that selected attempt; no browser action starts a command. The packet exports their summaries too. They remain supplemental: a green browser or synthetic HTTP receipt alone does not satisfy the mission Evidence Gate. Native security/crash can additionally attach to an already declared requirement with the separate `--bind-gate` flag.

### Browser QA (34)
```json
{
  "schema": "agenthq.qa.browser-run/1",
  "base": "FULL_BASE_SHA",
  "head": "FULL_HEAD_SHA",
  "browser": {
    "schema": "agenthq.qa.browser/1",
    "entry": "public/index.html",
    "files": ["public/index.html", "public/app.css", "public/app.js"],
    "matrix": [
      {"browser": "chromium", "width": 390, "height": 844, "theme": "light"},
      {"browser": "webkit", "width": 320, "height": 700, "theme": "dark"}
    ]
  }
}
```
The browser tool serves only reviewed ordinary committed blobs on an ephemeral loopback port, exactly the declared file list at each revision. Both revisions must contain that list; a dynamic application, external URL, credentialed service, build command, production data or physical phone is not represented by this tool. It inherits the existing Visual Proof guard and available local Playwright/axe-core installation. It runs the same matrix on both commits (layout, input height, browser incidents and requested axe accessibility); captures actual PNGs and native reports; includes hashes, exact commit and blob provenance. A screenshot digest difference alone is not a pass/fail visual judgement. Missing tooling or incomplete baseline/candidate is incomplete, observed failures are not green.

### HTTP API contract (35)
Use `qa collect ATTEMPT_ID api ...` with a disposable trusted local fixture (not production):
```json
{
  "schema": "agenthq.qa.api-run/1",
  "base": "FULL_BASE_SHA",
  "head": "FULL_HEAD_SHA",
  "contract": {
    "schema": "agenthq.qa.api/1",
    "source": "synthetic_fixture",
    "origin": "http://127.0.0.1:41234",
    "cases": [
      {"id":"status", "method":"GET", "path":"/parcel/status", "status":200, "json":{"state":"in_transit"}},
      {"id":"health", "method":"HEAD", "path":"/health", "status":204}
    ]
  }
}
```
Direct loopback GET/HEAD only, no redirects, proxy, cookies, credentials, query tokens or external origins. Strict JSON type/value comparison detects e.g. integer vs boolean mismatch. Status, digest and actual response length are kept, not response body. The running service's build is not source-attested; this receipt is explicitly a supplemental local runtime observation. Use only a trusted read-only disposable service whose GET routes do not mutate data.

### Security CI (36)
```json
{"schema":"agenthq.qa.security/1","base":"FULL_BASE_SHA","head":"FULL_HEAD_SHA","osv_db":"/reviewed/local/advisory/cache"}
```
Use `qa collect ATTEMPT_ID security ...`. Omit `osv_db` when unavailable. It uses the existing real Gitleaks / Semgrep / OSV scanner proof and pinned Git extraction. Known positive findings stay failed even if other scanners could not verify; a missing offline advisory cache is incomplete coverage, never proof of no vulnerabilities. The runner reports actual scanner versions and evidence on the exact revision. It does not install scanners or download caches.

### Compatibility CI (37)
Use `qa collect ATTEMPT_ID crash ...`, wrapping a reviewed [native Crash Lab manifest](crash-lab.md):
```json
{
  "schema":"agenthq.qa.crash/1",
  "base":"FULL_BASE_SHA",
  "head":"FULL_HEAD_SHA",
  "manifest":{
    "schema":1,"title":"Compatibility against pinned consumer","source":"synthetic",
    "producer":{"repo":"/local/producer","variants":{"base":"FULL_BASE_SHA","head":"FULL_HEAD_SHA"},"smoke":"smoke.py"},
    "consumers":[{"name":"consumer","repo":"/local/consumer","variants":{"base":"FULL_CONSUMER_SHA"},"adapter":"adapter.py",
      "cases":[{"id":"stable","input":{},"expected":{"value":1}}]}]
  }
}
```
All repo locations are explicit local absolute paths and variants full Git commit IDs. The producer must match the attempt's registered project/base/head. Existing native matrix checks run actual reviewed trusted Python scripts in temporary snapshots; a mismatch is red. Native reports may contain synthetic inputs and observed values; store them in the private output directory and inspect before sharing. Only the sanitized receipt (case/matrix summary and digest) enters the ledger. Synthetic sources are labeled, including when attached to a native Evidence Gate.

## 42 · Readiness fixes, before and after
```sh
agent-hq qa readiness /path/to/repository FULL_BASE_SHA FULL_HEAD_SHA
```
For a mission receipt, use `qa collect ATTEMPT_ID readiness ...` with
`{"schema":"agenthq.qa.readiness-run/1","base":"FULL_BASE_SHA","head":"FULL_HEAD_SHA"}`.
This mode compares the identical nine-category rules and needs reviewed digest but no execution permission. Added/lost signals are explicit and a fix queue retains unresolved evidence. For build/tests/security/CI, a newly observed config file is still not evidence of execution. No invented efficacy or readiness score.

A receipt is tied to the exact attempt and both commits. If the selection changes, the CLI refuses gate binding. All receipt hashes are reproducible from the canonical redacted record. The dashboard visits no external website.

## Verification
```sh
python3 -m unittest discover -s tests -p test_project_qa.py -v
# Explicitly opt into real locally installed tools and synthetic browser fixtures:
AGENTHQ_TEST_QA_BROWSER=1 AGENTHQ_TEST_QA_SCANNERS=1 python3 -m unittest discover -s tests -p test_project_qa.py -v
node tests/project_qa_ui.cjs /existing/private/captures
```
Set `PLAYWRIGHT_MODULE` and `AXE_CORE_MODULE` to reviewed installed local package paths if not discoverable normally. No package fetching is required. See [synthetic acceptance and screenshots](examples/project-qa/acceptance.md).


## Local evidence readiness

The review dashboard shows a separate exact-attempt projection of witnessed declared evidence and supplemental receipts. Run:

```sh
AGENTHQ_DB=/path/to/project.db bin/agent-hq review release-readiness ATTEMPT_ID
```

This read-only report references the unchanged v1 evidence packet SHA-256 and adds its own digest. It never changes the packet, reviewer decision, attestation, or task state. The latest 20 receipt details are a bounded view; if any history is omitted the projection is incomplete, not green. A visible failing receipt stays red even after a pass. Observations and fixture checks remain supplemental. Human release approval, real device/remote runtime checks, and deployment are separate, and no release or upload is authorized by this view.


### Project verification dashboard

Crash Lab, Security Gate and Visual Proof open on the selected registered
project. The read-only local API shows only structured, integrity-checked
`agenthq.qa.receipt/2` evidence for that registration, durable SQLite store,
checkout identity, current **committed HEAD**, and latest eligible attempt. It
never asserts coverage of uncommitted changes. Registration is captured before
approved collection and checked again inside the receipt write transaction;
HEAD and registration are checked again after the dashboard read. Replaced
registrations or restored copies do not inherit current evidence.

Use `agent-hq qa collect ATTEMPT_ID KIND MANIFEST --sha256 REVIEWED_SHA256
--output NEW_DIRECTORY --allow-execute` with a reviewed exact-checkpoint
manifest, explicit local consent, and trusted files/tools. The panel displays
available checkpoint IDs and the CLI invocation but cannot execute checks.
`crash` shows declared compatibility outcomes and redacted per-cell/producers’ smoke results; `security` shows measured
findings, coverage and declared scanner outcomes (missing offline advisory
coverage remains incomplete); `browser` shows baseline/candidate viewport
observations and screenshot SHA-256 references. Raw report bodies and file
paths are not exposed by the project report API. Standalone CLI files are not
silently ingested. Browser QA receipts remain supplemental; `--bind-gate`
accepts only already-declared native security/crash requirements. Native test
verification, supplemental evidence, independent attestation, physical-device
or deployed-runtime verification and release authorization are separate facts.

Same-registration results for other revisions or superseded attempts appear
only under **Archived project reports**. Older v1 receipts remain accessible
in their explicit attempt packets, but cannot establish current project
registration and are not exposed in the project report list. Invalid and
foreign-registration records are excluded; the read window and display counts
are bounded and truncation is disclosed. Bundled historical compatibility,
scanner and browser examples remain separate under **Archived example** and
never describe the selected project.

Independent local fixture acceptance:

```sh
python3 -m unittest discover -s tests -p test_qa_project_projection.py -v
# Requires reviewed, locally installed browser and scanner tools; no network install.
AGENTHQ_TEST_QA_BROWSER=1 AGENTHQ_TEST_QA_BROWSER_UI=1 AGENTHQ_TEST_QA_SCANNERS=1 \
  python3 -m unittest discover -s tests -p test_qa_project_projection.py -v
node tests/verification_project_browser.cjs
```

The fixture checks distinct Git checkpoints: native failure and real browser
layout failure, repaired native and browser pass, then reintroduced regression
failure; it exercises scoped report selection, archives, tampering, restored
store identity and registration change. Synthetic compatibility matrices are
explicitly labeled; the offline scanner test without advisory data is not green.
