# Flagship demo: one measured regression

Agent HQ's local fixture ties the Human Simulator, independent review proof, incident history and deterministic duplicate-code observation to a single disposable project. It is not a model benchmark, production test, native installer, or live provider session.

From a **fresh reviewed Git checkout** of Agent HQ, with trusted local Python, Git, Node, Playwright and its Chromium/WebKit browsers already installed:

```sh
python3 -I -B demo/flagship_demo.py --out /absolute/path/to/NEW_DIRECTORY \
  --allow-local-fixture \
  --node /absolute/path/to/node \
  --playwright-module /absolute/path/to/node_modules/playwright \
  --browser-cache /absolute/path/to/ms-playwright
```

The existing `PLAYWRIGHT_MODULE` and `PLAYWRIGHT_BROWSERS_PATH` environment variables can instead identify the reviewed local browser inputs. The command does not download tools, install packages, read account credentials, start remote services or run an AI model. It uses a fresh local fixture environment, an explicitly new output directory outside the source checkout, a new Git repository, new HQ worktrees and a separate SQLite ledger. Only the deliberately authored synthetic fixture code and exact declared static browser bundle run. This does not claim general-purpose OS isolation for arbitrary code.

## What the receipt must show

| Revision | Native shared state test | Actual Chromium / WebKit status assertion | Exact duplicate finding | Incident |
|---|---|---|---|---|
| B | pass | pass | 0 | none |
| X | fail | fail: Save leaves previous status | 1 | candidate |
| F | pass | pass | 0 | reviewed repair |
| R | fail | same measured assertion failure | 0 | recurrence of the same incident |

One unchanged regression test and one unchanged user journey are used across four actual committed revisions. These are deliberately authored fixture revisions, not events attributed to AI. A separate HQ mission native check is executed against each exact worktree; the composite review additionally binds the actual journey receipt. The wrapper only records the expected demonstration outcomes if both lanes agree: failed X/R are **not** release-approved. Incident review does not activate a rule, patch source or guarantee prevention of future faults. Static finding is exact duplicate code, not AI-authorship detection.

## Inspect the real outputs

- `generated/fixture-receipt.json`: the actual generator's Git identities and independent local Node/Python test exits and output digests.
- `revision-B/`, `revision-X/`, `revision-F/`, `revision-R/`: each manifest, actual journey reports and screenshots for baseline/candidate Chromium and WebKit, composite review packet, static report, and incident snapshots where present.
- `workspace.sqlite`, `worktrees/`: private synthetic HQ ledger and exact checkout evidence.
- `summary.json`: success only after the wrapper observed all expected outcomes. It links exact source and fixture SHAs, verification attempts, receipt/report digests, measured steps and recurrence. Output file hashes and logical module receipt digests are shown separately.

Exit 0 means the expected demonstration observations matched; it does not mean every fixture version passed. Exit 1 means an observation contradicts the expected matrix. Exit 3 means unavailable or incomplete local evidence; no unobserved action is marked verified. Argument usage failures are exit 2. Use a new directory for each run. Keep output local; it is not part of the source distribution.

These browser and native checks require the local Git checkout and the local tooling above. Inclusion in a source archive is not evidence that an archive without Git metadata can run the demo, or that a native app is signed, installed or supported on other hosts. No real user project, model account, provider tokens or billing are required.
