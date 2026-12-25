# Exact-checkpoint review
Start with a mission that has a pinned base and a checkpoint. In **Missions → Task inspector → Attempt → Review packet & diff**, compare the two full Git IDs. The browser only accepts a numeric attempt ID from the local database. No free-form repository or file path is accepted from a browser. The view and the command line read the same packet. No new daemon or account is needed.

## Five jobs

1. **11 · Readiness.** `bin/agent-hq review readiness /path/to/project FULL_SHA` inspects committed files for nine signals: build, tests, documentation, environment, security, CI, dependencies, license and contribution guidance. Each observation cites up to five blob IDs and a next step. A manifest is not a successful build. Missing signals and unexecuted commands stay unknown; there is no percentage score.
2. **12 · Evidence Gate.** `bin/agent-hq review declare 7 --require security --require visual` pins the acceptance requirements for attempt 7, in addition to its task's already declared checks. No optional gates? Explicitly use `review declare 7`. The current exact checkpoint, verified task attempt, whole declared check plan and all required witnessed artifacts must agree. No policy, missing evidence, old attempts and manual imports cannot pass. A failed result stays red. This does not change task state, merge or deploy. A green packet is not a general security or production guarantee.
3. **13 · Native reports.** `review import 7 security scan.json --checkpoint FULL_SHA --sha256 RAW_FILE_SHA256` checks the digest and the source revision. Visual imports also require `--document ui/index.html --screenshot actual.png`; HTML bytes must match a blob at the checkpoint. Crash imports require the producer's base/head pair and complete reported matrix. Use `--fixture` for fabricated data; Crash Lab's synthetic marker is honored automatically. Reports without execution provenance are labeled operator imports, never a green gate. Only sanitized summaries and hashes go into SQLite. A digest is not a signature.
4. **14 · Export.** `review export 7 --format json > review.json`. Use `markdown` or `html` for PRs. All formats preserve the same packet digest and redacted record. No stdout/stderr, CLI arguments, raw reports, local notes, case inputs, screenshots, code hunks or absolute project paths are exported. Relative tracked filenames, blob IDs and check hashes are visible; review those before sharing. `review verify 7 review.json --repo /path/to/clean-checkout` compares the original trusted ledger and both Git objects in another checkout. The checkout needs both exact commits. Not an independently signed attestation for a third party without the ledger. An exact match does not turn a red/incomplete packet green. Export/verify exit 0 only for a passing gate.
5. **15 · Diff & notes.** Expand a changed file for add/delete counts, before/after blob IDs and unified hunks. Binary, credential-like and oversized patches are marked or truncated, not a reason to consider a change clean. Local display may contain private source: do not expose this service publicly. `review note 7 --head FULL_SHA --path file.py --blob BLOB_SHA --line 3 --message 'Check this boundary'` binds a note to one exact revision. It cannot be placed on stale selections, silently moved to another blob, or exported.

## Optional local executions

Imported artifacts are useful when inspecting third-party reports but cannot satisfy an execution requirement. To witness real execution explicitly:
- `review collect 7 security --osv-db OFFLINE_CACHE --allow-execute` uses installed Gitleaks, Semgrep, OSV and offline databases. Unavailable scanners are incomplete, not clean.
- `review collect 7 crash --manifest REVIEWED_MANIFEST.json --allow-execute` invokes existing Crash Lab. It executes trusted repository scripts as the operator **without an OS sandbox**. The report must match this producer's exact base/head; a red matrix fails. A synthetic report never promotes a real mission.
- `review collect 7 visual --document ui/index.html --manifest VIEWPORT.json --allow-execute` serves only the exact committed self-contained HTML on temporary loopback and runs the existing Visual Proof runner. The manifest's URL is replaced; no live application URL is requested. Example `{"schema":1,"browser":"chromium","width":390,"height":844,"theme":"dark"}`. No external assets or baseline files are supported in this collection mode. Installed browser dependencies are required. For dynamic applications use a native visual report as advisory material; a matching entry document alone does not establish a deployed bundle's entire provenance.

Only trusted local code and explicitly installed tools should run. Nothing is installed automatically; no credentials, uploads or remote agents are required. A bound attachment cannot be silently replaced: use a new attempt to re-run with different evidence. Plan hashes describe the task check commands; command output is never stored in the packet.

## Reproduce the synthetic checks

```sh
python3 -m unittest discover -s tests -p test_review_packet.py -v
# Set PLAYWRIGHT_MODULE to your reviewed local Playwright installation
AGENTHQ_TEST_REVIEW_VISUAL=1 python3 -m unittest discover -s tests -p test_review_packet.py -v
node tests/review_browser.cjs /existing/private/screenshot-directory
```

[Desktop packet](examples/review/packet-chromium.png) · [Mobile packet](examples/review/packet-webkit.png) · [Desktop diff](examples/review/diff-chromium.png) · [Mobile diff](examples/review/diff-webkit.png). These screenshots are synthetic. They show passing task checks with a two missing required security/visual artifacts, so the review gate is correctly **incomplete**.
