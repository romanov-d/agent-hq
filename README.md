<p align="center"><img src="docs/banner.png" alt="Agent HQ" width="100%"></p>

# Agent HQ

**Resume interrupted agent work. Verify the commit, not the agent's promise.**

Agent HQ is a local task queue and dashboard for Codex. Each attempt gets its own Git worktree. If a worker stops, another can start from its checkpoint. Returning successfully moves the task to **review**; only passing the declared checks on that exact commit marks it **verified**. No hosted account is needed for HQ itself.

## See it fail, recover, and pass

From a clean checkout, with Python 3.8+ and Git on macOS or Linux:

```bash
git clone https://github.com/romanov-d/agent-hq
cd agent-hq
python3 demo/mission_demo.py
```

The example intentionally interrupts a worker after its first edit. The next attempt inherits that edit but fails a real unit test. The third fixes it. Look for two different commit IDs in the evidence (exit codes 1 and 0), then the result of six concurrent workers claiming one job. The worker is a tiny **fixture**, not an AI model; the subprocesses, Git checkouts, SQLite claims, checks and timings are real. No sign-in, API calls or credentials. To inspect the result in the dashboard:

```bash
DEMO_DIR="$(mktemp -d)/run"
python3 demo/mission_demo.py --keep "$DEMO_DIR"
AGENTHQ_DB="$DEMO_DIR/missions.db" bin/agent-hq ui
```

![Three attempts for the counter task: interrupted, failed proof, verified](docs/img/mission-dark.png)

Actual local dashboard, fictional project and workers. The capture adds synthetic queue items to the single-task demo: two workers have valid leases and one lease has expired. A lease is not proof that its process is alive.

[Mobile/light mode](docs/img/mission-light.png) · [Recovery inspector](docs/img/mission-recovery.png) · [Worker claims](docs/img/mission-workers.png)

## Connect your own Codex CLI

Install and authenticate the official [Codex CLI](https://developers.openai.com/codex/cli/) separately. Keep this checkout in a stable location; the local MCP server and hooks refer to its files.

```bash
bin/agent-hq install
bin/agent-hq doctor
```

Review the local hooks in Codex using `/hooks` after restart. Start a new session in a repository. To remove this checkout's managed registrations use `bin/agent-hq uninstall`; this preserves the local database and unrelated config.

**Alternative: install the plugin and bundled skills.** If your Codex CLI supports local marketplaces, use this **instead of** the managed install, not in addition:

```bash
codex plugin marketplace add "$PWD"
codex plugin add agent-hq@agent-hq-local
```

Restart and review the hooks. The two routes register the same integration; using both can run hooks twice.

## Run a mission in a trusted project

Register the Git checkout with `bin/agent-hq p add /absolute/path/to/project`. Set `PROJECT` to that absolute path and `SLUG` to its registered project slug. Use the actual IDs printed by create/add for `MISSION` and `TASK` below.

```bash
bin/agent-hq -p "$SLUG" mission create 'Repair the failing regression'
bin/agent-hq -p "$SLUG" mission add "$MISSION" 'Fix the failing unit test' \
  --check '["python3","-m","unittest","discover","-s","tests"]'
bin/agent-hq -p "$SLUG" mission run "$MISSION" --owner dev-1 \
  --project-root "$PROJECT" --worktree-root "$HOME/agent-hq-worktrees" --allow-execute
bin/agent-hq -p "$SLUG" mission verify "$TASK" --allow-execute
bin/agent-hq -p "$SLUG" mission list "$MISSION"
```

Use a worktree root **outside** the project and reuse it across attempts. Real runs consume your own Codex quota. Commit your intended starting files first. The runner pins the project HEAD when a mission is first run, not when it is created. Independent first attempts then use that pinned base; later changes to your primary branch are not silently included. On a retry, the runner uses the **last saved checkpoint**, not the previous conversation or uncommitted edits from a killed process.

- **Dependencies:** add `--depends-on PREVIOUS_TASK_ID` to a new task. A prerequisite must be verified before the dependent task is claimable. Its verified changes are integrated in the dependent attempt's isolated checkout; conflicts block the attempt for inspection instead of being silently resolved. This does not merge back to your project's branch.
- **Recovery:** if a worker fails or is interrupted, inspect the checkpoint, then `bin/agent-hq -p "$SLUG" mission requeue "$TASK"` and run again. For a disappeared worker, wait for its lease to lapse, then use `bin/agent-hq -p "$SLUG" mission expire "$MISSION"` before requeue. An active lease is not taken away. No automatic push, merge to your main branch or infinite retries.
- **Proof:** inspect a trusted checkout before authorizing tests; a test in a repository is executable code. A passed check is evidence for that check and commit, not proof of overall correctness or a security audit. The checker supports Python unittest, Git whitespace checks and Node built-in tests (for example `["node","--test","tests/example.test.js"]` for a tracked test file). It does not install dependencies or execute arbitrary shell commands.
- **Performance:** the demo proves specific handoff and verification behavior locally. There is no model-backed speedup or cost benchmark in this release.

### Run several ready tasks

Start one local supervisor instead of launching one worker command per task:

```bash
bin/agent-hq -p "$SLUG" mission supervise "$MISSION" --owner team --workers 3 \
  --project-root "$PROJECT" --worktree-root "$HOME/agent-hq-worktrees" \
  --max-launches 6 --allow-execute
```

This authorizes up to three concurrent worker processes, not unlimited retries. Without `--allow-verify`, completed changes wait in review. Only add `--allow-verify` if you have already reviewed and trust the repository's checks. Decreasing the launch limit bounds attempts, not tokens or provider cost.

## What you get

- Persistent SQLite project memory, with a briefing at session start.
- Shared task board with subtasks, blockers, review states and atomic claims to prevent agents from claiming the same open task.
- Session and turn-scoped result journaling; repeated hook events are deduplicated.
- A local dashboard with projects, board/list, client pipeline, agent sessions and journal. Light and dark themes.
- A reusable seven-skill workflow for planning, debugging, review, UI, shipping, security and HQ coordination. See [skills](skills/); load the relevant skills in your agent environment.
- MCP tools and a CLI; no hosted service or database account required.

## How it works

```text
Codex sessions ── hooks ─────┐
               └─ MCP tools ─┼─ local SQLite ─ dashboard :7788
Other agents ──── CLI ───────┘
```

| Hook | Behavior |
|---|---|
| SessionStart | Registers the repository and supplies project briefing; resumes without duplicate session rows. |
| UserPromptSubmit | Supplies the project/session/turn context and a reminder to record work. |
| PostToolUse | Records deduplicated tool-event metadata, not content. |
| Stop | Reminds the agent after observed edits or sustained shell activity if no matching result exists. Optional blocking is explicit and bounded. |
| SessionEnd | Closes the session and removes temporary turn-event metadata. |

`task_claim` uses an atomic DB update; only one competing claimant succeeds. Use `log` with the exact project, session and turn IDs to record completed work.

```bash
bin/agent-hq t --help
bin/agent-hq t claim --help
bin/agent-hq log --help
```

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| AGENTHQ_DB | ~/.agent-hq/agent-hq.db | SQLite file |
| AGENTHQ_PORT | 7788 | Local dashboard |
| AGENTHQ_CODEX_STOP | remind | remind, block or off |
| AGENTHQ_AUTO_REGISTER | 1 | Set 0 to disable automatic registration |
| AGENTHQ_PROJECT_DIR | unset | Optional explicit default MCP project |

Codex session metrics are local counts, not billing estimates. Existing stores are migrated additively. The dashboard does not read chat transcripts; historical provider records remain separate from mission evidence. Projects with mission history cannot be forgotten or rebound to another directory; archive the project or register a separate one instead.

## Privacy and safety

The dashboard binds to loopback and rejects foreign Host headers and cross-site writes. Codex hooks store session/turn IDs, tool-event identifiers and tool categories; they do not save raw prompts, tool arguments, output, or read Codex chat transcripts. Explicit tasks and journal entries are stored locally; avoid secrets in them. Review hooks and MCP tools before granting access.

## Try it with fictional data

```bash
DEMO_DIR="$(mktemp -d)"
AGENTHQ_DB="$DEMO_DIR/demo.db" python3 demo/seed.py
AGENTHQ_DB="$DEMO_DIR/demo.db" bin/agent-hq ui
```

## Development

```bash
python3 -m unittest discover tests
```

See [contributing](CONTRIBUTING.md), [acceptance tests and measurement](docs/acceptance.md), [changelog](CHANGELOG.md), [credits](CONTRIBUTORS.md) and [security](SECURITY.md).

MIT
