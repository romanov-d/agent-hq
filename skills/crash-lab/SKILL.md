---
name: crash-lab
description: Rehearse a change to a shared API or library against its downstream consumers, including a partial rollout, migration, or rollback. Use when a producer passes its own tests but consumer compatibility is uncertain, or when the user asks for an executable compatibility matrix across local Git revisions.
---

# Crash Lab

A passing producer test is not evidence that an existing consumer still works.
Use Crash Lab to compare declared behavior across exact local Git revisions and
produce a repeatable, evidence-backed report. See `docs/crash-lab.md` in the
Agent HQ checkout for the v1 manifest specification, adapter examples and limits.

## Prepare a reviewed contract

1. Identify the producer repository and its old release (`base`) and proposed
   release (`head`). Identify the downstream consumers and their current (`base`)
   revisions. Use full commit SHAs from local Git; do not fetch or update refs.
2. Select a small, meaningful set of consumer operations. Determine inputs and
   expected outputs from the agreed specification or a reviewed baseline, not
   from the proposed producer implementation. Ask about ambiguous behavior.
   Include a reportedly affected behavior and, where possible, an unchanged
   control. Never change expectations just to turn a mismatch green.
3. Prepare one tracked Python smoke script per producer, at the same relative
   path in all its tested revisions. Prepare one small tracked Python adapter
   per consumer, also at the same relative path in each tested revision. The
   adapter receives the producer snapshot path as `sys.argv[1]`, one JSON input
   on stdin, and emits exactly one JSON value on stdout. Exercise actual consumer
   logic against that producer snapshot, not an installed copy or a hardcoded
   answer. Uncommitted scripts are not included in the comparison.
4. Create a version-1 JSON manifest: `schema: 1`, `title`, `producer` with local
   `repo`, `variants` (`base`, `head`, optional `compatible`) and `smoke`, and
   `consumers`, each with `name`, local `repo`, `variants` (`base`, optional
   `head`), `adapter` and `cases` (`id`, `input`, `expected`). Relative repo paths
   are resolved from the manifest directory. Use `source: "synthetic"` only for
   fictional examples; real project cases are `local`. Keep secrets, private
   customer data and production connections out of manifests and probes.

## Measure only with authorization

The operator must review and trust the manifest, pinned repository code and
checks, then explicitly authorize execution. `--allow-execute` is that execution
flag; do not add it by default, bypass it through another tool, or infer approval
from an instruction to draft a manifest. Local snapshots and a reduced process
environment are not a security sandbox: Python probes can access host files and
network with the operator's permissions. Do not execute untrusted repository code
or manifests. Do not fetch, install dependencies, deploy, push, access external
services or open production data while composing or running a rehearsal.

After authorization, use the installed CLI (or `bin/agent-hq` from its checkout):

```bash
agent-hq crash-lab run release.json --allow-execute \
  --report release-result.json --html release-result.html
```

Choose new, distinct output paths with existing parent directories. The command
prints JSON even if a measured mismatch occurs. Exit `0` means all declared
checks and comparisons passed; `1` means at least one measured mismatch with no
execution error; `2` means an error, invalid input or missing authorization.
An execution error is not a consumer mismatch or a verified success.

## Inspect, repair and repeat

- Inspect the manifest hash, exact producer and consumer SHAs, producer smoke
  verdicts, rows, per-case expected and actual parsed values, and execution
  evidence. Report the failing combination and smallest **declared** failing
  input. Do not claim automatic discovery or global minimization of inputs.
- If an unchanged consumer fails against a candidate, propose a compatible
  producer revision that preserves the required contract. Separately propose a
  migrated consumer if appropriate. Keep the original revisions and assertions.
  Implement only authorized changes in isolated branches/checkouts; do not merge.
- Add the separately reviewed, committed `compatible` producer or `head` consumer
  revision to the manifest. Rehearse the same inputs again with the same execution
  gate and inspect all results, including the rollback combination. Never treat a
  model's proposed fix as verified before measuring it.
- Summarize the exact checked revisions, smoke results, passing combinations,
  mismatch counterexamples, errors, untested behavior and proposed rollout
  options. A green matrix covers only the declared probes; it does not prove
  general equivalence, security, arbitrary production compatibility or authorize
  a release. Review and redact reports before any authorized sharing.
