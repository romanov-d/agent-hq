# Crash Lab

**A green library may still break its consumers. Rehearse a release before shipping it.**

Tests within a producer repository are not necessarily tests of every downstream consumer. A contract change can pass the library's tests but fail in an app that has not upgraded yet. The reverse can happen during rollback: a migrated app calls the previous release. Crash Lab runs explicit consumer cases against both stages of a rollout, on pinned local Git revisions. The result is a reproducible compatibility report, not a release authorization.

## Run the fictional release

From the Agent HQ checkout, with Git and Python 3.8+ on macOS or Linux:

```bash
python3 demo/crash_lab_demo.py
```

The demo builds three disposable Git repositories: a parcel-quote library and two consumers, checkout and reporting. No customer data, payments, remote repositories, account, model inference, or external dependencies are used. The variants are handwritten fixtures; the smoke tests and consumer adapters actually execute against the respective commit snapshots.

The producer's old release returned `total_cents`. The breaking candidate moves that amount to `totals.payable_cents`. Its smoke test checks the new shape successfully, but the old checkout still needs the old field. A migrated checkout supports the new shape and cannot use the old release. A separate compatible library revision exposes both fields, leaving the amount unchanged. Reporting uses a different, unchanged function as a control.

Expected checkout results of the bundled demo (these are assertions checked by its execution):

| Producer revision | Old checkout (`base`) | Migrated checkout (`head`) |
|---|---|---|
| `base` | Pass | Mismatch |
| `head` | Mismatch | Pass |
| `compatible` | Pass | Pass |

All producer smoke checks and all reporting combinations are expected to pass. The small cart has a subtotal of 250 cents and a 399-cent delivery fee. A compatible response produces the expected charge of 649 cents. A larger declared cart checks the free-delivery branch. The candidate must not be described as safe merely because its own smoke test is green.

The demo exits successfully only if its assertions hold, including the intentional mismatches. To keep the inputs and results for independent inspection:

```bash
DEMO_ROOT="$(mktemp -d)/run"
python3 demo/crash_lab_demo.py --keep "$DEMO_ROOT"
```

Open `report.html` within that directory in your browser and inspect `report.json` and `manifest.json`. The HTML report is self-contained and does not request external assets. Re-run the same manifest with a new pair of output paths:

```bash
bin/agent-hq crash-lab run "$DEMO_ROOT/manifest.json" --allow-execute \
  --report "$DEMO_ROOT/rerun.json" --html "$DEMO_ROOT/rerun.html"
```

This matrix command exits **1** because the matrix deliberately includes incompatible combinations. The demo command instead succeeds if it observes exactly its expected regression and passing cases. A different result is something to investigate; do not ignore the exit code in an actual release gate. The report must be regenerated to evaluate a different revision or contract.

## Reproduce a historical release regression

The synthetic demo is offline and ships with no external source. A separate, optional source-based rehearsal was also verified locally (Python 3.15.2): [MarkupSafe 2.1.0 removed `soft_unicode`](https://markupsafe.palletsprojects.com/en/stable/changes/#version-2-1-0), causing the import failure discussed in [Jinja issue #1596](https://github.com/pallets/jinja/issues/1596). MarkupSafe's escape operation still passes its smoke checks. However, an older Jinja imports the removed symbol; the newer Jinja can render the same fixed template with both tested MarkupSafe versions.

Observed historical matrix (one declared rendering case, not a complete library test suite):

| MarkupSafe | Jinja 2.11.3 | Jinja 3.1.6 |
|---|---|---|
| 2.0.1 | Pass | Pass |
| 2.1.0 | Mismatch: `markupsafe.soft_unicode` absent | Pass |

The fixture checks the benign input `{"name":"A&B"}`. Expected output is `{"rendered":"Invoice for A&amp;B"}`; the measured failing combination produced `{"error":"ImportError","missing_symbol":"markupsafe.soft_unicode"}`. The adapter catches only that historical import failure; unrelated execution failures count as errors.

Historical releases are **not a production or security recommendation**. This optional example uses the genuine upstream source with one additive test probe on each pinned revision and no changes to upstream code. It does not install wheels, compile accelerators, run either project's full test suite or audit its security. Exercise the reviewed source only in an appropriately isolated environment. The local runner itself is not a security sandbox.

If you choose to retrieve the four public tags, first create separate local Git repositories and explicitly fetch from the upstream projects. This setup step requires network access; the subsequent historical rehearsal and regular Crash Lab runner do not fetch remote data or install anything. Review the upstream source and licenses before proceeding.

```bash
HISTORY_ROOT="$(mktemp -d)"
git init "$HISTORY_ROOT/markupsafe"
git -C "$HISTORY_ROOT/markupsafe" fetch --depth=1 --no-tags \
  https://github.com/pallets/markupsafe.git \
  refs/tags/2.0.1:refs/tags/2.0.1 refs/tags/2.1.0:refs/tags/2.1.0
git init "$HISTORY_ROOT/jinja"
git -C "$HISTORY_ROOT/jinja" fetch --depth=1 --no-tags \
  https://github.com/pallets/jinja.git \
  refs/tags/2.11.3:refs/tags/2.11.3 refs/tags/3.1.6:refs/tags/3.1.6

python3 demo/crash_lab_history.py prepare \
  --markupsafe-repo "$HISTORY_ROOT/markupsafe" \
  --jinja-repo "$HISTORY_ROOT/jinja" \
  --output "$HISTORY_ROOT/rehearsal"
```

`prepare` copies already-fetched Git tags locally, verifies upstream commit IDs, adds the probes in separate repositories and records the exact source provenance in `provenance.json`. It does not execute the probes. Inspect that file, the source, probes, upstream license files and `manifest.json`. Only after reviewing and trusting them:

```bash
python3 demo/crash_lab_history.py verify "$HISTORY_ROOT/rehearsal" --allow-execute
```

The verification command succeeds only if both producer smokes and the expected four matrix outcomes are independently observed, including the deliberate historical mismatch. The report and the Python/runtime record are stored in `report.json` and `execution.json`. For the generic JSON/HTML matrix CLI, use new output paths; exit 1 is expected for the measured historical mismatch. The historical example is optional and is not fetched or run by the default CI workflow.

Actual macOS/Python 3.12 evidence from an independent run: [report](examples/jinja-markupsafe/report.json) · [upstream provenance](examples/jinja-markupsafe/provenance.json) · [manifest](examples/jinja-markupsafe/manifest.json) · [execution metadata](examples/jinja-markupsafe/execution.json). The manifest requires the separately prepared source snapshots; it is not a standalone runnable fixture. A separate Python 3.15 run reproduced the same categorical outcomes.

## Describe your own compatibility case

Start with your own small, trusted repositories and the old and candidate producer revisions. You do not need a proposed fix or migrated consumer to detect a regression:

- Producer `base` is the old release and `head` the candidate (both required). Add `compatible` later when an existing revision is ready to test against the same contracts. Crash Lab does not write or discover a fix.
- Consumer `base` is its current revision (required). Add `head` when a migrated revision is ready. Rerun the same cases without rewriting their expected results to test the rollout and rollback combinations.
- A producer smoke script exists at the same tracked path in every producer revision. It should assert the behaviors the producer promises and exit 0 only on success.
- Every consumer supplies a small tracked Python adapter, at the same relative path in both revisions. Keep old and new adapters consistent with the operations your real consumers perform. The engine executes the adapter with the consumer snapshot as its working directory, the producer snapshot's absolute directory as its first command-line argument (`sys.argv[1]`), one declared JSON input on stdin and exactly one JSON value on stdout. Import the library from that producer snapshot, not an installed copy. Use that result to represent what the consumer actually observes, rather than returning a hardcoded expected answer.
- Cases describe contractual outcomes independently of the candidate. A candidate may produce a valid JSON error object to represent consumer failure; compare it to the contract instead of treating a traceback as a mismatch. Review the adapter and expected values before execution.

The following illustrative manifest shows all optional variants; for detection only, omit `compatible` and each consumer `head`. Replace its paths and local Git tag names with yours. Use full commit SHAs where possible for repeatability. `source` labels the provenance of the scenario (`local` by default, `synthetic` for a fictional fixture). It is a label, not a certification.

```json
{
  "schema": 1,
  "source": "local",
  "title": "Parcel quote contract compatibility",
  "producer": {
    "repo": "producer",
    "variants": {
      "base": "release-old",
      "head": "release-next",
      "compatible": "release-compatible"
    },
    "smoke": "smoke.py"
  },
  "consumers": [
    {
      "name": "checkout",
      "repo": "checkout",
      "variants": {"base": "checkout-old", "head": "checkout-migrated"},
      "adapter": "check.py",
      "cases": [
        {
          "id": "single-item",
          "input": {"items": [{"quantity": 1, "unit_cents": 250}]},
          "expected": {"charged_cents": 649, "currency": "USD"}
        }
      ]
    }
  ]
}
```

Repository paths point to local Git roots and resolve relative to the manifest's directory (absolute paths also work). Only committed files at the specified refs are materialized. An uncommitted fix or an unrelated change in your working directory does not become part of the proof. If you use mutable refs, each invocation resolves them again; the report records the full SHAs so you can pin and reproduce the run. Resolve ambiguity about the intended version before trusting or sharing results.

For working code and a complete manifest generator, see [the bundled fixture](../demo/crash_lab_fixture.py). Run your manifest locally:

```bash
bin/agent-hq crash-lab run release.json --allow-execute \
  --report release-result.json --html release-result.html
```

The command writes JSON to stdout and optionally to the new `--report` file. The optional `--html` file is a human-readable report. The output files must be distinct, not already exist, and have existing parent directories. Passing `--allow-execute` only authorizes this invocation; running a matrix does not require the mission database, Codex or a model key.

## Interpret the matrix

A report records the manifest's SHA-256, full Git commit SHAs, producer smoke checks, every producer/consumer row and every declared input, expected value and actual parsed value. Execution evidence includes exit status, duration, observed output byte counts and digests; raw console logs are not exported. A compatible revision or migrated consumer is not presumed correct: its own measured outcomes must support that conclusion.

| CLI exit | Meaning |
|---|---|
| `0` | All declared smoke checks and case comparisons passed. |
| `1` | At least one measured mismatch, without execution errors. |
| `2` | Execution error, invalid input/report, or missing permission. No positive compatibility verdict follows. |

Each consumer is evaluated against every declared producer and consumer revision combination. The JSON comparison is exact and recursive; for example, `1`, `1.0`, `true` and `"1"` are distinct. Invalid JSON, timeouts, output overflow or a nonzero process exit are errors, never successful results or ordinary disagreements. An error takes precedence over a mismatch in a row. A shown counterexample is the smallest **declared** mismatching input by canonical JSON byte size, with deterministic tie-breaking; this is not automatic input generation, exhaustive search or global minimization.

## Scope and trust boundary

Crash Lab is for small compatibility cases. The starter engine accepts at most four consumers, twelve declared cases per consumer, 96 adapter executions per matrix, a 256 KiB manifest and 64 KiB canonical JSON per input or expected value. Repository snapshots are limited to 512 regular Git files and 16 MiB per revision (2 MiB per blob). Python probes are bounded to five seconds each and 128 KiB combined stdout/stderr, with a 180-second overall run budget. These are implementation limits, not security controls. The engine uses Python's standard library and local snapshots, rejects tracked symbolic links and submodules, and does not fetch, install dependencies, deploy or push. Tests requiring package installations, large repositories, a network service or full containerized environments are not supported by this starter runner.

**Inspect and trust the manifest, pinned producer and consumer code, and checks before execution.** Materialized Git snapshots and a reduced process environment are not an OS sandbox. Python code can still read or write host files and access the network with the operator's permissions; a malicious adapter can lie about its output. Never execute another person's manifest automatically, especially in CI with secrets. Do not put secrets or personal or customer data into case inputs, expected values or actual outputs. Reports contain declared input, expected and actual parsed values: review and redact them before sharing. Do not publish JSON or HTML containing private user data. Neither checksums nor passing declared comparisons are a security audit, digital signature, guarantee of state isolation or proof of general compatibility. No model capability, productivity or failure-prevention benchmark is implied by the demo.

## Contribute a real, reproducible case

A useful first contribution is a documented breaking change in a repository you maintain, or a small reproduction whose source license permits redistribution. Keep unlicensed source, private history, credentials and real customer data out of the PR. Before submitting:

1. Pin the exact producer and consumer revisions; record the source and license. Use a minimal self-contained reproduction if a full repository does not fit the runner.
2. Provide an old-consumer/old-producer case that passes and a candidate combination that exposes the issue. Include a passing unrelated behavior as a control where feasible.
3. Add a compatible revision or migrated consumer to the same matrix. Keep the original assertion, rather than changing the expected result to hide a failure. Include negative or error cases where relevant.
4. Provide one reproduction command, the actual observed matrix and the expected versus actual counterexample. State Python/Git versions, environment and limits, what the report does not verify, and whether the change is synthetic or from the cited incident. Treat any model-backed result as a separate experiment with its model, settings, budgets and source revisions recorded.

Follow [the contribution guide](../CONTRIBUTING.md) and ask for review before a contributor-supplied executable example is run. Existing tools cover related territory: [Pact's compatibility matrix](https://docs.pact.io/pact_broker/can_i_deploy) checks versioned consumer/provider contracts for deployments; [Harbor](https://docs.harborframework.com/tasks/overview) provides sandboxed task verification for evaluating agents. Crash Lab is a small local rehearsal for explicit Git revision combinations and does not replace either framework or claim a broader novelty.
