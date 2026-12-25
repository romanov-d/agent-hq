<a name="agent-hq"></a>
<h1 align="center">Agent HQ</h1>
<p align="center"><strong>Keep the work. Prove what ships.</strong></p>
<p align="center">Free, open-source workspace for coding agents. Recover interrupted work and verify the exact commit before shipping.</p>
<p align="center">
  <a href="https://agent.atoms.solutions/#start"><img src="docs/brand/cta-install.png" alt="Install on Mac from source" width="204"></a>
  <a href="https://agent.atoms.solutions/"><img src="docs/brand/cta-website.png" alt="Visit the Agent HQ website" width="204"></a>
  <a href="https://github.com/romanov-d/agent-hq/releases"><img src="docs/brand/cta-releases.png" alt="View GitHub releases" width="204"></a>
</p>
<p align="center"><a href="https://agent.atoms.solutions/#start"><strong>Install from source</strong></a> · <a href="https://agent.atoms.solutions/">Website</a> · <a href="https://github.com/romanov-d/agent-hq/releases">Releases</a> · <a href="#quickstart">Quickstart</a> · <a href="#documentation">Docs</a> · <a href="LICENSE">MIT</a></p>
<p align="center"><img src="docs/brand/agent-hq-ascii-cover.png" alt="Agent HQ — Keep the work. Prove what ships." width="530"></p>

Agent HQ coordinates your coding work in a local workspace. Run tasks in isolated Git worktrees, recover from saved checkpoints, and keep independent verification evidence. Bring your own agent; the released native worker integration supports Codex CLI. No hosted account or provider key is required for the offline demos.

## A look at the next interface

**Development preview · not included in the public v0.6.0 source release.** Real captures of the redesigned workspace using illustrative data, not live agent activity.

![Agent HQ next interface — Overview](docs/img/overview-development-preview.png)

<table>
<tr>
<td width="50%"><a href="docs/img/project-workspace-development-preview.png"><img src="docs/img/project-workspace-development-preview.png" alt="Development preview: project workspace" width="100%"></a><br><strong>Project workspace</strong></td>
<td width="50%"><a href="docs/img/tasks-development-preview.png"><img src="docs/img/tasks-development-preview.png" alt="Development preview: task board" width="100%"></a><br><strong>Task board</strong></td>
</tr>
<tr>
<td><a href="docs/img/workstream-development-preview.png"><img src="docs/img/workstream-development-preview.png" alt="Development preview: workstream" width="100%"></a><br><strong>Workstream</strong></td>
<td><a href="docs/img/projects-development-preview.png"><img src="docs/img/projects-development-preview.png" alt="Development preview: project directory" width="100%"></a><br><strong>Projects</strong></td>
</tr>
</table>

[Light theme](docs/img/overview-light-development-preview.png) · [Capabilities preview](docs/img/capabilities-development-preview.png) · [Preview gallery](docs/development-preview.md) · [Screenshots of the current v0.6.0 release](docs/dashboard.md)

<a name="why-agent-hq-exists"></a>
<a name="what-the-system-consists-of"></a>

## What you can run today

<a name="what-it-does"></a>

Public v0.6.0 includes the following capabilities. The preview above is a separate development build.

| Capability | Why it matters |
| --- | --- |
| **Workspace** | Keep projects, tasks, recorded agent sessions, journal and decisions in a local SQLite ledger. |
| **Mission control** | Divide a goal into dependent tasks. Atomic claims and separate Git worktrees keep bounded parallel workers from taking the same task. |
| **Checkpoint recovery** | Requeue interrupted or failed attempts from their last saved Git commit, instead of starting over from the original checkout. |
| **Independent proof** | A worker's completion message is not proof. Run reviewed checks against the exact recorded commit and keep the evidence. |
| **Crash Lab** | Rehearse a library or API change against old and new downstream consumers. Find the actual failing input, response and Git revisions. |
| **Security & Visual Proof** | Optional local scanner observations and browser measurements. Missing or incomplete checks stay visible, never green by default. |
| **Skills & MCP** | Eight bundled workflow instructions, documented scoped MCP tools, optional reviewed browser MCP setup and illustrated local capabilities. |

<a name="agent-support"></a>

Agent HQ's project state and evidence tools are agent-independent. Native execution is deliberately narrower: **Codex CLI** is the implemented worker, with lifecycle hooks and a managed local integration. Other agents can use the operator CLI and independent verification tools; their MCP clients, native workers and hooks are not verified integrations.

<a name="try-it-without-an-account"></a>

## Quickstart

**Source installation · macOS or Linux · Python 3.8+ and Git.** The Python core uses the standard library; optional browser/scanner tooling has its own prerequisites. No native installer is shipped in v0.6.0.

```bash
git clone --branch v0.6.0 https://github.com/romanov-d/agent-hq.git
cd agent-hq
test "$(git rev-parse HEAD)" = "1e36ca5737d5117e0a5f255910e6aa41f643cf5e" && \
  python3 demo/mission_demo.py && \
  python3 demo/crash_lab_demo.py
```

The commit check guards the pinned v0.6.0 examples; if it fails, stop and check the release. Both are real, local exercises with assertions, using handwritten synthetic workers and Git fixtures. No AI model, API calls or credentials are involved.

Open the dashboard in a **disposable** database. Choose an unused demo port (17788 below), different from any existing Agent HQ server:

```bash
DEMO_ROOT="$(mktemp -d)"
AGENTHQ_DB="$DEMO_ROOT/demo.db" python3 demo/seed.py
AGENTHQ_PORT=17788 AGENTHQ_DB="$DEMO_ROOT/demo.db" bin/agent-hq ui
```

Visit [http://127.0.0.1:17788](http://127.0.0.1:17788). If that port is occupied, choose another unused port — do not adopt or stop an existing server. Stop the demo server you launched with `Ctrl+C`.

## From interrupted work to verified changes

```text
QUEUED -> RUNNING -> REVIEW -- independent checks pass --> VERIFIED
   ^         |          |
   |         |          +---- checks fail ---+
   |         +--------------- interrupted ---+
   +--------- explicit retry from saved checkpoint
```

The recovery demo exercises an interrupted attempt, a failing unit test, and a subsequent verified commit. It also checks that six simultaneous claimants produce exactly one winner. These are reproducible coordination checks, not a model benchmark.

[Recovery inspector in the current v0.6.0 release](docs/img/mission-recovery-public-v06.png) — synthetic expired lease and pending evidence.

[Mission overview](docs/img/mission-dark-public-v06.png) · [Light mode](docs/img/mission-light-public-v06.png) · [Previously recorded worker-claims screenshot](docs/img/mission-workers-v06.png) · [Mobile view](docs/img/mission-mobile-light-public-v06.png)

<a name="inspect-the-recovery-demo"></a>

Run the demo with `--keep` to inspect the measured history rather than illustrative records, using another unused port (17789 below):

```bash
DEMO_DIR="$(mktemp -d)/run"
python3 demo/mission_demo.py --keep "$DEMO_DIR"
AGENTHQ_PORT=17789 AGENTHQ_DB="$DEMO_DIR/missions.db" bin/agent-hq ui
```

Visit [http://127.0.0.1:17789](http://127.0.0.1:17789) or your selected unused port.

A task's recorded checkpoint, its current lease and its passing proof are different things. An expired lease is not proof that a process stopped. A passing check applies only to its recorded commit and check plan. Worktree changes are never automatically pushed or merged into your primary branch.

<a name="connect-your-own-codex-cli"></a>

## Connect your coding agent

Install and authenticate your own official [Codex CLI](https://developers.openai.com/codex/cli/) separately. From a stable Agent HQ checkout:

```bash
bin/agent-hq install
bin/agent-hq doctor
```

Restart Codex, review `/hooks`, and enable only the integration you trust. Alternatively, if supported by your Codex CLI, use the local plugin marketplace instead of managed installation:

```bash
codex plugin marketplace add "$PWD"
codex plugin add agent-hq@agent-hq-local
```

Use one installation method, not both. `bin/agent-hq uninstall` removes managed registrations without deleting your local database or unrelated settings. `doctor` checks a local MCP handshake, not account authentication, available credits or model access.

### Point Agent HQ at a project

Register your trusted Git project:

```bash
HQ="$PWD/bin/agent-hq"
PROJECT="/absolute/path/to/your/repository"
"$HQ" p add "$PROJECT"
cd "$PROJECT"
codex
```

The returned slug selects the correct scope. Codex lifecycle hooks record session metadata and the briefing helps the next session understand prior work. Review the [integration architecture](docs/architecture.md#codex-integration) and [dashboard guide](docs/dashboard.md) for the actual tool definitions and access observations.

## Run a mission

Commit the intended starting files first. Set `SLUG` to the project slug, then use the actual `MISSION` and `TASK` IDs printed by the create/add commands. This example uses a tracked Python unittest suite:

```bash
"$HQ" -p "$SLUG" mission create 'Repair the failing regression'
"$HQ" -p "$SLUG" mission add "$MISSION" 'Fix the failing unit test' \
  --check '["python3","-m","unittest","discover","-s","tests"]'
"$HQ" -p "$SLUG" mission run "$MISSION" --owner dev-1 \
  --project-root "$PROJECT" --worktree-root "$HOME/agent-hq-worktrees" \
  --allow-execute
"$HQ" -p "$SLUG" mission verify "$TASK" --allow-execute
```

### Run independent tasks in parallel

```bash
"$HQ" -p "$SLUG" mission supervise "$MISSION" --owner team --workers 3 \
  --project-root "$PROJECT" --worktree-root "$HOME/agent-hq-worktrees" \
  --max-launches 6 --allow-execute
```

The supervisor supports up to six workers. A launch limit bounds attempts, not provider tokens or cost. `--allow-verify` is a separate authorization. A dependent task needs its prerequisite verified; conflicts require inspection. Explicit requeue makes an eligible task claimable again without starting it. Review every repository and command, keep worktrees outside the project, and inspect the resulting commits. Real Codex runs consume your own provider quota; Agent HQ does not supply a model subscription. Real account/model access is not established by the offline tests.

The local dashboard can organize records and requeue tasks. Worker launches, independent checks and compatibility probes are explicitly authorized CLI operations, not a browser shell or an automatic execution service.

<a name="rehearse-a-breaking-release"></a>

## Crash Lab

**A green producer does not mean a safe release.** Test old and new combinations before changing a contract that downstream code depends on.

| Consumer | Old producer | Candidate | Compatible revision |
| --- | --- | --- | --- |
| Old checkout | PASS | MISMATCH | PASS |
| New checkout | MISMATCH | PASS | PASS |

The offline demo exercises two consumer projects and pinned producer revisions. It observes three passing producer smoke checks, ten passing combinations and two intended incompatibilities. Each mismatch includes expected and actual output plus the relevant commit SHAs. A compatible handwritten revision restores both checkout combinations; it is not an AI-generated fix.

[Crash Lab in the current v0.6.0 dashboard](docs/img/dashboard-crash-lab-public-v06.png)

[Previously recorded synthetic compatibility matrix](docs/img/crash-lab-v06.png)

[Inspect counterexamples and measured remedies](docs/img/crash-lab-remedies-v06.png) · [Historical MarkupSafe/Jinja reproduction](docs/crash-lab.md#reproduce-a-historical-release-regression) · [Recorded historical report](docs/examples/jinja-markupsafe/report.json)

For your own trusted repositories, define an explicit [compatibility manifest](docs/crash-lab.md#describe-your-own-compatibility-case), then run:

```bash
bin/agent-hq crash-lab run release.json --allow-execute \
  --report release-result.json --html release-result.html
```

The JSON and self-contained HTML reports distinguish measured mismatches from setup or execution errors; no existing output file is overwritten. Crash Lab does not modify your source code or establish universal compatibility.

<a name="check-security-and-ui-with-real-tools"></a>

## More than a task board

<a name="security-gate--review-one-exact-commit"></a>

- **Security Gate:** optional Gitleaks, Semgrep CE and OSV-Scanner observations against a reviewed pinned Git snapshot. Results include incomplete coverage. [Setup and evidence](docs/security-gate.md) · [Scanner prerequisites](docs/scanner-setup.md)
<a name="visual-proof--measure-the-rendered-interface"></a>

- **Visual Proof:** locally installed Playwright measures rendering, layout, keyboard focus, optional accessibility checks and screenshot differences. [Actual synthetic browser exercise and setup](docs/visual-proof.md)
<a name="browser-mcps--opt-in-separately"></a>

- **Browser MCPs:** separately installed and reviewed Playwright MCP and Chrome DevTools MCP with an actual disposable local-fixture smoke test. [Manual setup](docs/toolchain-mcp.md)
<a name="skills"></a>

- **Eight skills:** task tracking, spec-first implementation, debug loop, review-before-done, UI design, security pass, ship checklist and Crash Lab. [Browse skills](skills/). Guidance is not a permission grant, automated installation or proof a model followed it.

[Current release capability inventory](docs/img/dashboard-capabilities-public-v06.png)

[Full dashboard gallery](docs/dashboard.md) · [Screenshot provenance](docs/img/screenshots-v06.md) · [Security Gate](docs/img/dashboard-security-gate-public-v06.png) · [Visual Proof](docs/img/dashboard-visual-proof-public-v06.png)

## Documentation

| Guide | Contents |
| --- | --- |
| [Architecture](docs/architecture.md) | Local ledger, mission state, Codex hooks/MCP and explicit execution boundaries. |
| [Dashboard](docs/dashboard.md) | Projects, journal, mission control, skills, access and gallery. |
| [Crash Lab](docs/crash-lab.md) | Compatibility cases, manifests, reports and actual historical reproduction. |
| [Security Gate](docs/security-gate.md) · [Visual Proof](docs/visual-proof.md) | Optional evidence tools and their limits. |
| [Acceptance](docs/acceptance.md) | Reproducible checks, proof boundaries and how to measure results. |
| [Changelog](CHANGELOG.md) · [Releases](https://github.com/romanov-d/agent-hq/releases) | Version history and available source releases. |

<a name="configuration-and-trust"></a>

The default local database is `~/.agent-hq/agent-hq.db`; `AGENTHQ_DB` selects another SQLite file and `AGENTHQ_PORT` selects the dashboard port. `AGENTHQ_CODEX_STOP` controls reminders (`remind`, `block`, `off`); `AGENTHQ_AUTO_REGISTER=0` disables automatic project registration, and `AGENTHQ_PROJECT_DIR` selects an optional default MCP scope. Historical usage estimates require explicit normalized exports (`AGENTHQ_TRANSCRIPTS`) and rates (`AGENTHQ_PRICES`); they are not live provider billing.

## Security and privacy

Agent HQ is built for a **trusted local machine**. The dashboard binds to loopback, not a public service. Lifecycle hooks retain event metadata, not raw prompts or tool output. Review project records and reports before sharing; keep credentials and personal data out of them. Only execute repositories, checks, adapters and tools you trust.

**Git worktrees and materialized snapshots are not OS sandboxes.** They do not isolate all host files or network access. A passing proof is scoped evidence, not a security certification. Read [SECURITY.md](SECURITY.md) before enabling execution or MCP tools. Missing scanner coverage never counts as a pass.

## Contribute

Try the demos, identify a real failure, or bring a small reproducible compatibility case. Feature requests and reproducible bugs are welcome in [GitHub Issues](https://github.com/romanov-d/agent-hq/issues). To run the offline regression suite:

```bash
python3 -m unittest discover -s tests -v
```

Node 24 is optional for the included Node proof cases, as used in CI. [Contribution guide](CONTRIBUTING.md) · [Security reporting](SECURITY.md) · [Credits and history](CONTRIBUTORS.md) · [Brand & icon attribution](docs/brand/README.md)

Maintained by [Denis Romanov](https://github.com/romanov-d). Released under the [MIT License](LICENSE).
