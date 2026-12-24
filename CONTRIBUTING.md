# Contributing to Agent HQ

Run `python3 -m unittest discover -s tests -v` before opening a PR. Tests use Python's standard library and local Git. Contribute with fictional projects: don't commit a personal SQLite store, shell transcript, credential, or a screenshot of your working session.

**First change?** Try `python3 demo/mission_demo.py`, then follow one event from claim to verification. Report the first point where the workflow or language is unclear. Include your OS, Python/Git versions, steps, and the expected and observed task states. No API credentials are required.

**Changing a state transition?** Include a regression for the failure path, not just the successful run. Preserve existing databases. Keep project IDs, lease ownership, attempt IDs and exact checkpoint commits distinct. Do not equate exiting successfully with passing the project's checks.

**Changing integration?** Use temporary HOME/CODEX_HOME and a disposable Git repository. Document whether you used a CLI fixture, the real CLI with no model call, or a model-backed session. A fake JSONL response does not test authentication or the model.

**Changing the dashboard?** Test narrow and wide layouts, light and dark. Show the data you actually recorded and include the empty/error views. See [the acceptance matrix](docs/acceptance.md).

Keep public API changes small. Explain the problem, how you verified the fix and which checks you did not run. Security-sensitive reports belong in the channel in [SECURITY.md](SECURITY.md), not in public issues.
