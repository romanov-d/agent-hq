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
AGENTHQ_DB="$DEMO_DIR/missions.db" AGENTHQ_TRANSCRIPTS="$DEMO_DIR/no-transcripts/*.jsonl" bin/agent-hq ui
```

![Local project overview, fictional data](docs/overview.png)

## Connect your own Codex CLI

Install and authenticate the official [Codex CLI](https://developers.openai.com/codex/cli/) separately. Keep this checkout in a stable location; the local MCP server and hooks refer to its files.

```bash
bin/agent-hq install
bin/agent-hq doctor
```

Review and trust the local hooks using Codex's hook controls. Start a new session in a repository. To remove this checkout's registrations, use `bin/agent-hq uninstall`. Existing projects and the local database are not removed. A desktop plugin import is separate from the CLI workflow.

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

Use a worktree root **outside** the project. Real runs consume your own Codex quota. Inspect the changes before authorizing tests; a test in a repository is executable code. A passed check is evidence for that check, not a safety guarantee or an automatic merge. The initial checker supports a limited set of Python unittest and Git whitespace checks, not arbitrary build systems. On failure or interruption, inspect the saved attempt, explicitly `mission requeue "$TASK"`, then run again. Recovery restores a Git checkpoint, not a chat transcript. Worktrees are retained for review; there is no automatic push or merge.

## What you get

- Persistent SQLite project memory, with a briefing at session start.
- Shared task board with subtasks, blockers, review states and atomic claims to prevent agents from claiming the same open task.
- Session and turn-scoped result journaling; repeated hook events are deduplicated.
- A local dashboard with projects, board/list, client pipeline, agent sessions and journal. Light and dark themes.
- A reusable seven-skill workflow for planning, debugging, review, UI, shipping, security and HQ coordination. See [skills](skills/); load the relevant skills in your agent environment.
- MCP tools and a CLI; no hosted service or database account required.

| Projects | Tasks |
|---|---|
| ![Projects](docs/projects.png) | ![Tasks](docs/tasks.png) |
| ![Agents](docs/agents.png) | ![Clients](docs/clients.png) |

Screenshots use fictional data.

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

Codex session metrics are local counts, not billing estimates. Existing stores are migrated additively. Historical provider records and any legacy cost estimates remain separate from mission evidence.

## Privacy and safety

The dashboard binds to loopback and rejects foreign Host headers and cross-site writes. Codex hooks store session/turn IDs, tool-event identifiers and tool categories; they do not save raw prompts, tool arguments, output, or read Codex chat transcripts. Explicit tasks and journal entries are stored locally; avoid secrets in them. Review hooks and MCP tools before granting access.

## Try it with fictional data

```bash
DEMO_DIR="$(mktemp -d)"
AGENTHQ_DB="$DEMO_DIR/demo.db" python3 demo/seed.py
AGENTHQ_DB="$DEMO_DIR/demo.db" AGENTHQ_TRANSCRIPTS="$DEMO_DIR/none/*.jsonl" bin/agent-hq ui
```

## Development

```bash
python3 -m unittest discover tests
```

See [contributing](CONTRIBUTING.md), [acceptance tests and measurement](docs/acceptance.md), [changelog](CHANGELOG.md), [credits](CONTRIBUTORS.md) and [security](SECURITY.md).

MIT
