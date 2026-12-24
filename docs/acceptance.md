# Mission acceptance matrix

These are release gates, not a claim that every OS, editor or model has already been tested.

| Gate | Evidence to collect | Failure that matters |
|---|---|---|
| Two or more workers ask for one job together | Separate SQLite connections; one attempt and one winner | Duplicate claims or stuck worker |
| Interrupted work survives | Stop a worker, inspect its tracked change, explicitly requeue; successor starts at the saved commit | Silent restart from original project HEAD |
| A model's answer is not proof | Stage an incorrect change and run a real failing unit test | Green dashboard after a red check |
| Fixed revision verifies | Retry, run the same check, inspect evidence and match it to the new commit | Old proof applied to a different revision |
| Project is not overwritten | Compare original repository HEAD and tracked files before/after | Demo or runner modified the user's current branch |
| Dependencies and lease expiry | Dependency is not claimable until verified; expired owners cannot write authoritative state | An abandoned worker overrides new work |
| Install/uninstall | Start with unrelated hook and MCP entries in temporary config; repeat install/uninstall | Lost config or duplicate hooks |
| Parallel supervision | Bounded number of launches, opt-in verification, separate worktrees and one pinned mission base | Duplicate jobs, silent requeue or parentless dependent task |
| Node proof | Tracked Node built-in test passes; empty/skip-only/failing suite does not | Treating an empty file wrapper or zero checks as proof |
| Visibility | Test empty state and populated snapshot; review status/evidence at phone width | Stale event count or self-reported completion shown as verification |

## Commands

- `python3 -m unittest discover -s tests -v` runs the offline regression suite. Install Node 24 to include Node proof checks (the CI matrix does so); without Node those cases are skipped.
- `python3 demo/mission_demo.py` runs the synthetic mission and emits JSON from observed state, Git revisions and subprocess test results. It requires no API key or Codex account.
- Run a separately authorized **real** Codex smoke against a disposable repository to test your installed version and model permissions. Successful offline checks do not prove this works in your environment.

## Measuring a benefit

The synthetic trace measures coordination correctness, not developer productivity or model quality. For a comparison, prepare the same base commit, task, tests, model, reasoning level and token cap. Randomize baseline/HQ ordering; reset the fixture for each run. Record failures as failures, including timeouts and abandoned runs. Publish per-run pass/fail, wall time, tool calls and available usage; label missing measurements. Only claim comparative results from actual paired trials. Do not substitute fixture timings, commits, generated screenshots or local stars for adoption.
