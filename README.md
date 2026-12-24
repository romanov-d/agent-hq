<p align="center"><img src="docs/banner.png" alt="Agent HQ" width="100%"></p>

# Agent HQ

**Persistent project memory, task coordination and a local dashboard for Codex.**

Give coding agents the context of earlier sessions without copying conversation histories into prompts. Keep a shared record of tasks, decisions, blockers and shipped work across projects.

![Agent HQ overview](docs/overview.png)

## Install for Codex

Requires Python 3.8+ and a Codex CLI installation with MCP and hooks support (macOS, Linux, or WSL).

```bash
git clone https://github.com/romanov-d/agent-hq
cd agent-hq
codex mcp add agent-hq -- python3 "$PWD/agenthq/codex_mcp.py"
bin/agent-hq codex-hooks > /tmp/agent-hq-hooks.json
```

Merge the generated hook entries into `~/.codex/hooks.json` (or your configured `CODEX_HOME`); preserve existing entries. Review and trust the local hooks using Codex's hook controls. Start a new session in a repository. The MCP tools take an explicit project slug (or a configured `AGENTHQ_PROJECT_DIR`); the session briefing includes this slug and the session/turn IDs.

The root plugin manifest is provided for compatible Codex plugin hosts. The CLI MCP registration and hook protocol are tested; the desktop plugin installation has not been validated.

```bash
bin/agent-hq scan --add
bin/agent-hq ui
bin/agent-hq doctor
```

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

Codex session metrics are local counts, not billing estimates. Optional historical Claude Code integrations remain compatible with existing installations; see the [legacy hooks](hooks/hooks.json) and [.claude-plugin](.claude-plugin/). Legacy cost estimates are separately labeled.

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

See [changelog](CHANGELOG.md), [credits](CONTRIBUTORS.md) and [security](SECURITY.md).

MIT
