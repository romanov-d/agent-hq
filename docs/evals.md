# Comparative Evals, Optimization Lab and offline demo garden (#66, #67, #73)

**Scope:** implemented and tested deterministic local synthetic decisions and
repeatable comparison. No model/API call, model routing, arbitrary prompt/skill
execution, user repository code execution, remote or paid execution, external
benchmark registration, or historical timing/billing attestation. The two
harnesses are built-in offline rule packs (`direct-v1` and `guarded-v1`), not
measurements of GPT/Codex/Claude or any other model. The offline result is not
proof that a real agent, prompt or changed skill improves quality or speed.
Authorized live-model adapter, independently sequestered real benchmark corpus,
and real token/cost receipts remain a separate future scope. Never substitute
a different model, route to a more expensive model, or fabricate usage if there
is no model execution.

## Use the dashboard

Open **Verification → Evaluation Lab**. The saved example comes from the bundled report. Choose a budget and two to five holdout runs, then select **Run comparison**. Expand either list to inspect individual outcomes and step counts. **Reload report** returns to the saved example. A fresh result lasts only on the current page.

The baseline uses direct rules. The candidate adds guards for duplicate transactions, access boundaries and uncertain retry outcomes. Repeats run the same nine cases again to detect inconsistent decisions. They do not increase the number of unique examples. Tight budgets make skipped cases visible. A project change has no effect on this exercise. To verify an actual project, open its Proof tab and inspect the checks for its current commit.

## Reproduce the community garden without a model key

From the checkout, no extra packages or Internet:

```sh
python3 demo/eval_garden.py --list
python3 demo/eval_garden.py --interactive
python3 demo/eval_garden.py --preset standard --repetitions 3 --require-committed
python3 demo/eval_garden.py --preset tight-budget --repetitions 2
python3 demo/eval_garden.py --preset standard --out /tmp/agenthq-eval-report.json
```

Interactive mode only chooses a local preset in the terminal; no website,
service, paid run or model auth. The printed JSON, or optional new private
file (refuses overwrite), contains the actual observed reports and fresh replay
result. Do not copy fixture runs as production benchmark evidence. The garden
has 6 development and 9 held-out manually labeled cases. The public source
fixture deliberately exposes synthetic labels for reproducibility to community
contributors: this is **not** a secret public leaderboard test. The evaluator
passes only the selected public cases to each runner and uses separate label
objects only at the subsequent scoring step. The tight-budget preset exposes
skipped/exhausted cases and misses in the denominator rather than cherry-pick.

The public task contracts are:

- **Ledger event reconciliation:** sum confirmed sale/return cents, pending
  ignored, identical event replay counted once, conflicting duplicate event
  ID returns a conflict rather than a guessed aggregate.
- **Tenant authorization:** same tenant only; any role can read within tenant;
  write requires member/admin and unlocked resource. Cross-tenant access is
  denied even for admin. Public task is a deterministic structured decision,
  not an actual permissions test against a user's account or backend.
- **Retry safety:** timeout with remaining attempts and no observed effect may
  retry; unknown effect requires reconciliation; completed effect and other
  errors stop. No service call is actually attempted.

Both built-in rule packs see the same inputs and task contract. The simple
`direct-v1` baseline intentionally represents a task-local implementation
without all cross-event, tenant, and uncertain-effect guard cases;
`guarded-v1` is an explicit changed rule pack including them. This is a
transparent controlled case suite, not a random sample, competitor comparison,
statistical model benchmark, or measurement of real prompt optimization. A
correct result on these small synthetic cases does not establish a general
improvement. Expect both ordinary matched controls and baseline edge-case
failures; budget exhaustion and any wrong result/error remains visible.

## Comparative manifest and oracle protocol

`agenthq.comparative_evals` accepts exact bounded typed public task JSON
(`schema=1, corpus_id, cases[{id,split,input}]`) with development and holdout
splits. There is no arbitrary natural language prompt, model/skill script,
URL, credential, tool name, command or project path. Each supported input has
strict fields; hidden `expected` fields in public inputs, duplicate IDs and
identical structured input fingerprints (including a re-ordered ledger event
list) under different IDs are rejected. This does not detect every semantic
paraphrase/isomorphic case: independent corpus curation is required. JSON
loader denies duplicate keys, nonfinite/fractional number literals and limits
serialized input size. A separately held oracle is `schema=1,split,salt,answers`
with one 64-hex salt and `{id,expected}` per exact selected case. Use a fresh
private unpredictable salt for a real blind evaluation and keep the labels and
salt out of candidate source, prompts, UI and exported reports. The toy garden
uses intentionally public deterministic salts to reproduce a synthetic fixture.

```python
from agenthq import comparative_evals as e
# Trusted evaluator, not arbitrary agent input. All values are the closed typed
# schema. baseline/candidate = {id, harness}; harness in direct-v1, guarded-v1.
plan = e.prepare(public_corpus, split="holdout", oracle_sha256=private_commitment,
                 baseline=baseline, candidate=candidate, budget=same_budget,
                 require_committed=True)
reviewed = e.plan_digest(plan)  # Review exact immutable local plan first.
report = e.run(plan, public_corpus, private_split_oracle, reviewed, allow_evaluate=True)
check = e.verify(report, plan, public_corpus, private_split_oracle, allow_replay=True)
```

The plan binds entire corpus, selected split and case count, salted oracle
commitment, both harness identities, exactly one no-model config
(`provider=offline-none`, `model=none`, seed 0, fixed deterministic-rules-v1),
same limits and current evaluator source. Unsupported model/config override is
rejected, not silently mapped to a working model. The actual source identity
is derived from this checkout, not a user-supplied path/commit: SHA-256 of both
evaluator module bytes, native Git HEAD commit/tree if those exact module
bytes equal the tracked blobs, current Python implementation/version. An
uncommitted/repackaged module is marked `content_only_uncommitted` and strict
`require_committed=True` refuses it. This proves matching evaluator files, not
an entire clean host/dependency environment or malicious-process integrity.
Inputs/outputs are bounded; exact oracle commitment and coverage checked
before predictions, but labels are only used by `_score` after both runs. No
arbitrary code/plugin gets the oracle. The trusted local Python caller and
source can of course inspect their own memory; this is structural separation,
not an OS sandbox, cryptographic anti-cheating guarantee or confidential
third-party evaluator. A true holdout evaluator must hold the labels and salts
outside candidate authors' access, control repeated attempts and access to
case-level feedback, and retire any exposed holdout. Even pass/fail feedback
leaks limited evaluation information; no hidden label itself is exported.

Same ordered selected cases and exact budgets apply to both variants: maximum
cases, counted deterministic operation steps, input/output bytes, per-case
and whole-variant local wall budgets. The functions are fixed and bounded;
wall budgets are observed/cooperative (not a process sandbox or hard
interrupt for arbitrary code). Actual `perf_counter_ns()` elapsed is recorded;
budget skips, error, timeout, mismatch and pass counts all contribute to total
case denominator. The report uses integer correct/total and candidate-minus-
baseline correct count, not a fake score or guessed speedup. Local wall times
vary by machine and load and are not comparable model latency. The no-model
runner has exactly zero model calls; actual model tokens, provider charge,
local compute and human cost are not measured (`null`, no authenticated
billing). Never interpret a null amount as free operation or a zero-dollar
receipt.

The report `kind=offline_comparative_eval` includes exact plan/source/corpus/
oracle/config/budget identities, variant case IDs/status/operation counts/
local durations/salted output commitments, totals, accuracy numerator and
denominator, observed difference, usage coverage and report digest. It does
not include raw corpus inputs, raw answers, oracle salt or raw predictions.
`verify` checks shape/digest and recomputes deterministic outcomes on the exact
current source/corpus/oracle/plan; rehashed forged counts/output/cost or stale
source cannot pass deterministic replay. Historical timing is deliberately
excluded from deterministic equality (still validated shape), so a copied or
forged historical time cannot become attested. Even replay matching does not
attest that an imported historical run actually happened. Only current fresh
replay is observed; no fake signatures, release green or proof/task status.

## Optimization campaign / repeated holdout

`agenthq.optimization_lab.OptimizationLab` constructs both public split plans
with the **same frozen rule config, corpus, model=none and budget** plus a fixed
repeat count 2–5. It does not choose a better candidate on the basis of held-out
answers or change the plan after seeing them. First call
`run_development(dev_oracle, lab.plan_digest, allow_evaluate=True)`. It cannot
execute the holdout split/labels in this development stage. Then a local owner
reviews the exact development report and its frozen candidate/holdout plan
with `freeze_digest()`. `validate_holdout(holdout_oracle, reviewed_freeze_digest,
allow_holdout=True)` admits exactly one in-memory frozen evaluation (including
concurrent calls) and executes the predeclared number of independent repeats.
The holdout oracle is separately supplied at this point; wrong split or changed
commitment fails before execution. A held-out attempt (including incomplete
execution) cannot be replayed automatically in that same campaign for tuning.
No persistent registry of every possible external experiment is claimed; a
caller can create another campaign and should use a new intact holdout if tuning
continues. Repeated same frozen config verifies deterministic outcome stability,
not statistical confidence or new-model generalization.

Optimization reports include development, each held-out report, repeat outcome
stability, exact plan/freeze/change digests, no model claims, and final report
digest. `optimization_lab.verify` independently replays all split reports and
validates aggregate claims/digests; reports historical timing and execution
attestation as false. No actual model/harness experiments, external API cost
or provider configuration have been tested. A future real optimization must
freeze a real approved prompt/skill SHA and model exact ID/version/settings,
identical fixture/corpus and budgets, isolated holdout label scorer, actual
model usage/price receipts, and consent to any spend. Report failures, unknowns,
quality and measured cost; do not infer general model speed from this toy.

## Verify in a clean checkout

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p test_comparative_evals.py -v
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p test_optimization_lab.py -v
python3 demo/eval_garden.py --preset standard --repetitions 3 --require-committed
```

Tests exercise actual public synthetic decisions, split/label separation,
identical remapped/permuted ledger input leak rejection, malformed oracle and
plan/source/model mismatch, real budget and error reporting, fake rehashed
quality/cost/output/missing-result rejection, timing deliberately unverified,
concurrent single frozen holdout admission, independent repeats, stale config,
new-file-only output, and no secret/label export. These modules do not import a
provider SDK, launch arbitrary repo commands, read user data, write the workspace
DB, publish a report or claim stars/user adoption.
