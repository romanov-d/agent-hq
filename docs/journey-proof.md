# Explicit typed browser journey proof

A **native mission check** and a **composite review gate** are distinct.
Existing mission verification is unchanged. The optional Browser matrix
receipt is still supplemental; it is not a user-journey acceptance proof.
A journey becomes a required composite review/release condition only on an
explicit local reviewed declaration for the exact current checkpoint.

Use a registered disposable or trusted local static Git fixture and review the
portable journey manifest and its exact outer wrapper. The wrapper has schema
`agenthq.qa.journey-run/1`, exact base/head full Git SHAs, project_id, exact
current registration_digest and the reviewed `journey` inner object.
Hash the exact wrapper bytes using SHA-256. No remote websites, accounts,
credentials, arbitrary browser evaluation, or live model requests are used.

On the exact current review checkpoint, **before native verification**:

```sh
agent-hq review declare ATTEMPT --require journey --journey-manifest FILE --sha256 HASH
agent-hq qa collect ATTEMPT journey FILE --sha256 HASH --output NEW_DIRECTORY --allow-execute --bind-gate
agent-hq -p PROJECT mission verify TASK --allow-execute
agent-hq review export ATTEMPT
```

The existing native proof still must pass. A complete actual local journey
pass can bind only to the same declared scenario, approved manifest digest,
exact registration/checkout/base/head and latest attempt. A measured bound
failure is immutable; a later run cannot replace it. Missing runtime,
unconfirmed cleanup, incomplete or stale evidence never satisfies the gate.
Incomplete runs remain supplemental. Omitting `--bind-gate` explicitly
collects supplemental evidence only, even when it passes. A retry in the
same task must declare a fresh exact-attempt manifest with the same portable
scenario; a different scenario requires a new task. Generic import or
manual attachment cannot satisfy this typed requirement.

The journey is stored once in the existing QA receipts ledger. The existing
review attachment records only an exact row/digest reference and reviewed
policy identity. The review packet rechecks typed result and exact Git
source on read, independent of bounded supplemental history. No raw target
values, credentials or model prompts are copied from the approved scenario.
The manifest and screenshot/report files remain local approved artifacts.
The digest is local integrity, not a signature or proof against a hostile
actor with the same OS account.

Composite review/acceptance, signed quality evidence and local release
graph inspection refuse missing, stale or failed required journey proof.
Required proof is checked even when an optional human-acceptance flag is
false, and an exact candidate release graph cannot omit the known mandatory
task in favor of a different native-green task. Native-only legacy DAG
semantics are unchanged; no new general dependency scheduler is asserted.
A passing packet or release graph inspection still never authorizes deploying,
merging, publishing or spending. Unknown evidence is not green.

The real browser acceptance test in `tests/test_journey_gate.py` requires
explicit `AGENTHQ_TEST_JOURNEY_GATE=1` and the existing reviewed installed
browser tools. It runs only disposable local fixtures. Native-only tests of
declaration and refusal do not simulate browser results as observed proof.
