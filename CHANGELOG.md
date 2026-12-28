# Changelog

## 0.8.0 — development preview (unreleased)

- Redesign the sidebar, project workspace, overview, task board and list with consistent project scopes and status counts, including children.
- Add a project task board, project history and cached read-only project views; keep all existing task actions and revision checks.
- Add explicit local agent setup for supported Codex CLI installations, project instructions, and optional usage-limit connections. Existing provider configuration is preserved.
- Search pages, projects and tasks with Cmd/Ctrl+K. Switch board and list density, scan color-coded statuses and review grouped overview metrics.
- Keep the installer script pinned to the latest published stable source. Review native packaging on each target platform before publishing desktop binaries.


## 0.7.1 — 2026-12-28

- Verify macOS process group membership before reaping an exiting proof worker. Preserve deadline errors when cleanup is uncertain.
- Start the loopback TLS server without requiring reverse DNS.
- Allow parallel browser tabs to load dashboard assets without overflowing the default HTTP connection backlog.
- Restore non-reaping child observation on macOS builds without Python’s os.waitid binding. Keep ownership checks in place before signaling a process group.
- Handle signal exits, terminal status codes and plan inspection on Python 3.8.
- Run CI with a private copy of Python and checkpoint SQLite fixture writes before checking database integrity.

## 0.7.0 — 2026-12-27

- Open the local browser dashboard with `python3 -I bin/agent-hq ui` or the macOS source launcher.
- Inspect Human Simulator, Agent Proof, Agent Immune and Anti-Slop evidence in Projects → Proof. Crash Lab follows the selected project, including supported linked Git worktrees.
- Run Evaluation Lab locally on 15 synthetic cases. Compare two rule sets, inspect failures and repeat the holdout checks without a model key.
- Attach screenshots to project materials, review workflow drafts and explore 13 updated skills.
- Improve process cleanup checks on macOS and preserve errors when group ownership cannot be confirmed.

Before upgrading, stop writers and test a restore of your database and project images using the [backup guide](docs/self-hosting.md). Native installers are outside this source release.

## 0.6.0 — 2026-12-25

- Add optional Security Gate with actual, scoped Gitleaks, Semgrep CE and OSV-Scanner observations against pinned Git snapshots; incomplete scans do not pass.
- Add Visual Proof for measured layout, keyboard, accessibility and screenshot comparison using local Playwright.
- Add reviewed optional Playwright and Chrome DevTools MCP smoke tests and explicit manual setup guidance.
- Add Security Gate and Visual Proof dashboard views with bundled synthetic evidence, plus tool readiness and version details. The dashboard neither installs nor launches scanners or MCP servers.

## 0.5.0 — 2026-12-25

- Redesign all eleven local dashboard views with responsive navigation, tonal surfaces, original Interlock identity and locally bundled Phosphor Bold icons.
- Add a read-only catalog of bundled tools, skills and hooks, local presence checks, and an interactive view of the recorded Crash Lab historical example.
- Preserve explicit CLI execution gates and local-only dashboard; distinguish local checks and stored records from connected permissions or live processes.
- Strengthen bundled security-pass and UI-design workflows with evidence-based acceptance and optional tooling guidance.
- Replace obsolete provider-specific pricing defaults with opt-in normalized historical estimates; existing records and Git history remain intact.
- Refresh the repository documentation, architecture diagrams, dashboard screenshots and original brand assets.

## 0.4.0 — 2026-12-25

- Add Crash Lab to rehearse pinned producer and consumer revisions against explicit compatibility cases, including mixed-version combinations.
- Report expected and actual results with JSON and self-contained HTML output; distinguish contract mismatches from execution errors.
- Add a dedicated Crash Lab skill for creating explicit contracts, inspecting execution evidence and rehearsing a reviewed fix.
- Demonstrate a synthetic release regression and a compatible variant using local Git and executable checks; run the demo in offline CI.
- Add an optional local-source historical rehearsal of the MarkupSafe/Jinja import regression using explicitly retrieved, pinned tags. No model-backed benchmark results.

## 0.3.0 — 2026-12-25

- Track missions, dependencies, fenced leases, per-attempt checkpoints and exact-commit check results in SQLite.
- Run a Codex task in a separate Git worktree. Explicitly requeue failed/interrupted attempts from their last checkpoint.
- Distinguish work submitted for review from work independently verified by local checks.
- Pin the initial project revision, inherit verified dependencies, and supervise a bounded pool of workers. Verification remains a separate opt-in.
- Verify tracked Node built-in tests, Python unittests or Git whitespace checks without a general shell endpoint.
- Inspect mission progress and evidence in the local dashboard. Use the CLI to authorize worker execution and verification.
- Add a no-account, reproducible interruption/recovery demo, contention check and offline CI matrix.
- Harden local HTTP response framing and subprocess cancellation on macOS.

## 0.2.0

- Codex-first setup with local MCP adapter and session/turn-aware hooks.
- Additive migration of existing SQLite stores; retain legacy session history.
- Atomic task claims and consistent project scoping.
- Deduplicate tool events without storing raw prompts or tool outputs.
- Default Stop reminders with optional bounded blocking.
- Codex session dashboard, neutral teal visual identity and refreshed screenshots.
- Tests for migration, claims, hook lifecycle, scoping and privacy.
