<p align="center"><img src="docs/brand/agent-hq-ascii-cover.png" alt="Agent HQ" width="100%"></p>

# Agent HQ

**Keep the work. Prove what ships.**

Agent HQ is an open-source, local-first control plane for coding agents. It makes two difficult parts of agent-assisted development inspectable: continuing interrupted coding work from committed checkpoints, and checking whether a new library or API revision actually works with its downstream consumers.

It runs on your machine and in your Git repositories. The local dashboard, project ledger, verification tools and core demos require no hosted HQ account or model API key. Codex CLI is the currently implemented native worker and lifecycle integration; the underlying evidence workflows are independent of the coding agent. An optional toolchain adds exercised local security scanners, browser checks and reviewed browser MCP integration.

[Quickstart](#try-it-without-an-account) · [Agent support](#agent-support) · [Connect an agent](#connect-your-own-codex-cli) · [Run a mission](#run-a-mission) · [Crash Lab](#rehearse-a-breaking-release) · [Security & visual checks](#check-security-and-ui-with-real-tools) · [Dashboard gallery](docs/dashboard.md) · [Architecture](docs/architecture.md)

![Agent HQ overview: a local view of missions, project activity and recorded work](docs/img/dashboard-overview-v06.png)

*Actual dashboard with fictional projects, example task records and synthetic mission state. The UI is not a model benchmark, live process monitor, or hosted account manager.*

## Why Agent HQ exists

An agent can stop halfway through a change. Another agent needs to know what survives, which task it owns, and what actually passed. A library can pass its own tests but break consumers that have not upgraded yet.

| Instead of | Agent HQ records |
|---|---|
| Reconstructing partial work from chat | A Git checkpoint and a scoped handoff for a new attempt |
| Agents competing for or overwriting the same task | Atomic claims, bounded workers and separate Git worktrees |
| Treating an agent's “done” as a passing result | Review state, an explicit check plan, and evidence bound to the exact commit |
| Assuming a green library is a safe release | Producer/consumer compatibility results for declared inputs and pinned Git revisions |
| Treating a screenshot or scanner summary as proof | Optional real local scanner observations and browser measurements, with incomplete checks kept visible |

## Try it without an account

Use Python 3.8+ and Git on macOS or Linux. Agent HQ itself uses the Python standard library. Node 24 is optional for the Node proof checks (included in CI). Clone this repository, then run either demo:

```bash
git clone https://github.com/romanov-d/agent-hq
cd agent-hq
python3 demo/mission_demo.py
python3 demo/crash_lab_demo.py
```

Both demos are local, executable exercises rather than prerecorded output. They use fictional input and handwritten workers or variants; no AI model, API calls or credentials are involved. They assert the outcomes themselves and fail if those outcomes change.

To explore the actual dashboard in a separate disposable database:

```bash
DEMO_ROOT="$(mktemp -d)"
AGENTHQ_DB="$DEMO_ROOT/demo.db" python3 demo/seed.py
AGENTHQ_DB="$DEMO_ROOT/demo.db" bin/agent-hq ui
```

Open [http://127.0.0.1:7788](http://127.0.0.1:7788). For the interruption/recovery demo's measured attempt history instead of the fictional dashboard data, use the [mission demo instructions](#inspect-the-recovery-demo).

For a blank store or a one-task offline example, after downloading the checkout:

```bash
ROOT="$(mktemp -d)"
bin/agent-hq sandbox init --db "$ROOT/hq.db" --example
AGENTHQ_DB="$ROOT/hq.db" bin/agent-hq doctor
AGENTHQ_DB="$ROOT/hq.db" bin/agent-hq ui
```

Open **Projects → Import repository** and paste one absolute Git root. Nothing in your home directory is scanned. Search with `/`, move between focused project cards with the arrow keys and press Enter to inspect a project. Its details include **Add favorite**, **Project link**, and **Open board** for project-specific tasks. [Private sandbox backup, restore, export and reset](docs/sandbox.md).

## From project to verified change

1. Open a local Git project explicitly. The [workspace and attention inbox](docs/workbench.md) show real task, session, and review states; completed work is distinct from verified work.
2. Run an authorized mission using the current native Codex adapter. The [run inspector](docs/run-inspector.md) separates lease validity, observed heartbeat, past attempts and recovery; it does not pretend an unobserved process is alive.
3. Inspect the exact Git checkpoint with [repository readiness and Review Packet](docs/review-packet.md). Independently collect or inspect the declared evidence, compare base/head, and export a portable review. Missing, stale or imported-but-not-witnessed evidence does not pass.
4. Review the [project skills and MCP registry](docs/project-registry.md) before enabling a pin. Listing tools does not execute them. Use [policy explain](docs/policy.md) for a local dry-run of a structured action; it is not execution enforcement or an OS sandbox.
5. Keep a separate [disposable sandbox backup](docs/sandbox.md) for local demos. Do not expose the loopback dashboard publicly.

The [74-task roadmap](docs/roadmap/BACKLOG-74.md) tracks work in four phases, including explicit UX acceptance. It describes both shipped and planned work, with status per task.

## What the system consists of

```text
                      YOUR MACHINE
    +----------------------+  +----------------------+
    | Coding agent session |  | Developer terminal   |
    | Codex adapter + skills|  | agent-hq CLI         |
    +----+-------------+---+  +-----------+----------+
         |             |                  |
      lifecycle    scoped MCP      project operations
        hooks        tools                |
         |             |                  |
         +-------------+------------------+
                       |
                       v
        +----------------------------------+
        | Local SQLite ledger              |
        | projects / tasks / journal       |
        | missions / attempts / proof       |
        +----------------+-----------------+
                         |
                     JSON state
                         |
                         v
        +----------------------------------+
        | Local dashboard :7788            |
        | inspect / organize / requeue     |
        | tools / skills / access catalog  |
        +----------------------------------+

    EXPLICIT CLI EXECUTION (separate from dashboard controls)

    mission run / supervise  ---> native worker (currently Codex CLI)
                              ---> isolated Git worktrees
    mission verify           ---> exact-commit check runner
    crash-lab run            ---> pinned snapshots + probes
                             ---> JSON / standalone HTML report
    security-gate run         ---> local scanner evidence (optional)
    visual-proof run          ---> real browser measurements (optional)
```

Mission launches and independent verification are operator-authorized CLI operations. Crash Lab is a separate runner for compatibility evidence; it does not depend on the mission database. The dashboard can organize project records and requeue mission tasks, but it does not run code, grant model access or execute browser-selected files.

| Component | What it does |
|---|---|
| [Mission control](docs/architecture.md#mission-runtime) | Dependent task queue, current recorded claims, worktree checkpoints, retries and evidence |
| [Crash Lab](docs/crash-lab.md) | Rehearses a producer release against old and new consumer revisions and returns the exact failing input and output |
| [Security Gate](docs/security-gate.md) | Optional scoped observations from real Gitleaks, Semgrep CE and OSV-Scanner on a pinned Git commit |
| [Visual Proof](docs/visual-proof.md) | Optional actual browser screenshots, measured layout/keyboard checks, accessibility and pixel comparison |
| [Workspace](docs/dashboard.md#workspace) | Persistent projects, board/list tasks, journal, recorded sessions, deals and recorded payments |
| [Capabilities & access](docs/dashboard.md#tools) | Actual packaged MCP tools, hooks, local presence checks and recorded historical compatibility evidence |
| [Eight bundled skills](#skills) | Workflow guidance from task planning and debugging through review, security and release rehearsal |

See the [component architecture and execution boundaries](docs/architecture.md) for the module-level map.

## Agent support

Agent HQ separates project state and verification from the agent that writes the code. Native execution support is deliberately narrower than that architecture.

| Workflow | Support today |
|---|---|
| Local project ledger, tasks, journal, mission records, dashboard | Independent of the model or agent; use the local CLI |
| Crash Lab, exact-commit check runner, Security Gate and Visual Proof | Independent local tooling; no model account required |
| Codex CLI | Native worker launches, lifecycle hooks, installation, scoped MCP tools and isolated worktrees |
| Other MCP-capable coding agents (for example Claude Code, Cursor or OpenCode) | The local stdio server exposes documented MCP tools. These clients have not been tested; the current integration records MCP actors as Codex. There are no native hooks or supervised workers for them |
| Other command-line agents | No native execution adapter yet; use the local CLI and verification tooling separately |

The dashboard does not connect to a model provider or grant a model subscription. Future adapters should preserve explicit execution authorization, isolated worktrees, checkpoints, and exact-commit verification.

## Connect your own Codex CLI

Install and authenticate the official [Codex CLI](https://developers.openai.com/codex/cli/) separately. Keep the cloned Agent HQ repository in a stable location because the local MCP server and hooks refer to its files.

**Option A: managed installation** (from the Agent HQ checkout):

```bash
bin/agent-hq install
bin/agent-hq doctor
```

Restart Codex, review the local hooks with `/hooks`, and enable only the integration you trust. To remove Agent HQ's managed registrations use `bin/agent-hq uninstall`; this keeps the local database and unrelated config.

**Option B: local marketplace plugin**, if supported by your Codex CLI. Use this *instead* of Option A; installing both can run hooks twice.

```bash
codex plugin marketplace add "$PWD"
codex plugin add agent-hq@agent-hq-local
```

Restart and review the hooks. The dashboard's Access page reports only local executable/receipt presence. `doctor` checks the local MCP handshake, not authentication, model quotas or permission to launch jobs.

### Point Agent HQ at a project

From the Agent HQ checkout, save the CLI path and register your actual trusted Git root:

```bash
HQ="$PWD/bin/agent-hq"
PROJECT="/absolute/path/to/your/repository"
"$HQ" p add "$PROJECT"
```

The command returns the project's slug and registered path. Use that slug below (`-p SLUG`) to select the project explicitly. Open a Codex session from the project directory; the SessionStart hook supplies its project briefing. MCP tools use that explicit project slug (or an operator-bound project when configured). The local ledger records tasks, results and decisions so the next session has a starting point.

```bash
cd "$PROJECT"
codex
```

## Run a mission

A *mission* is a goal with task dependencies and recorded checks. A task may have several attempts; an attempt's committed checkpoint and its verified evidence are different things.

```text
                +-----------+
                |  QUEUED   | <--------------------+
                +-----+-----+                      |
                      | atomic claim               | explicit
                      v                            | requeue
                +-----------+                      |
                |  RUNNING  | -- interrupted ------+
                | worktree  | -- blocked / failed -+
                +-----+-----+                      |
                      | committed checkpoint       |
                      v                            |
                +-----------+       failed check   |
                |  REVIEW   | ---------------------+
                +-----+-----+
                      | authorized checks pass
                      v on the recorded commit
                +-----------+
                | VERIFIED  |
                +-----------+
```

Commit the intended starting files first. The runner pins project HEAD on the first run, not when the mission is created. Set `SLUG` to the registered project slug and use the actual IDs printed by the `create` and `add` commands for `MISSION` and `TASK`.

```bash
"$HQ" -p "$SLUG" mission create 'Repair the failing regression'
"$HQ" -p "$SLUG" mission add "$MISSION" 'Fix the failing unit test' \
  --check '["python3","-m","unittest","discover","-s","tests"]'
"$HQ" -p "$SLUG" mission run "$MISSION" --owner dev-1 \
  --project-root "$PROJECT" --worktree-root "$HOME/agent-hq-worktrees" \
  --allow-execute
"$HQ" -p "$SLUG" mission verify "$TASK" --allow-execute
"$HQ" -p "$SLUG" mission list "$MISSION"
```

Real runs consume your own Codex quota. Keep the worktree root **outside** the project and reuse it across attempts. Inspect the checks and repositories before authorizing runtime execution; this example requires a tracked Python unittest suite.

### Run independent tasks in parallel

```bash
"$HQ" -p "$SLUG" mission supervise "$MISSION" --owner team --workers 3 \
  --project-root "$PROJECT" --worktree-root "$HOME/agent-hq-worktrees" \
  --max-launches 6 --allow-execute
```

The supervisor supports up to six workers. A launch limit bounds attempts, not tokens or provider cost. Each ready task receives one fenced lease and a separate worktree. Add `--depends-on PREVIOUS_TASK_ID` when creating a dependent task. Its prerequisite must be verified; verified dependencies are integrated in the dependent checkout, and conflicts block the attempt for inspection instead of being silently resolved.

Without `--allow-verify`, attempts stop in review. Only add that flag after reviewing and trusting the required checks. A valid lease is not proof of process liveness. If a disappeared worker's lease expires, `mission expire "$MISSION"` records interruption; `mission requeue "$TASK"` makes an eligible task claimable again, without starting it. No infinite retries, automatic push or merge into the project's primary branch.

On retry, a new attempt starts from the task's **last saved commit**, not its original chat or unsaved process state. A killed process may leave uncommitted edits outside the recorded checkpoint. The checker supports tracked Python unittests, Git whitespace checks and Node built-in tests; it does not install dependencies or provide a general shell endpoint. A green check attests to that plan and commit, not total correctness or security.

### Inspect the recovery demo

```bash
DEMO_DIR="$(mktemp -d)/run"
python3 demo/mission_demo.py --keep "$DEMO_DIR"
AGENTHQ_DB="$DEMO_DIR/missions.db" bin/agent-hq ui
```

The first synthetic worker is interrupted, the second fails a real unittest, and the third verifies on a different commit. The same demo separately checks a race between six workers claiming one task. The measured outcome is a coordination check, not an AI model performance result.

[Mission dashboard](docs/img/mission-dark-v06.png) · [Light view](docs/img/mission-light-v06.png) · [Recovery inspector](docs/img/mission-recovery-v06.png) · [Worker claims](docs/img/mission-workers-v06.png)

## Rehearse a breaking release

A producer passes its own smoke tests, but its latest response shape is incompatible with a downstream checkout. Testing old/new combinations also catches a migrated consumer that cannot roll back to the old producer.

```text
                       PINNED PRODUCER REVISIONS
                    old          candidate       compatible
                  +-------------+-------------+-------------+
 Old checkout     |    PASS     |  MISMATCH   |    PASS     |
                  +-------------+-------------+-------------+
 New checkout     |  MISMATCH   |    PASS     |    PASS     |
                  +-------------+-------------+-------------+

 A failed cell has actual input, expected output, observed result
 and the producer/consumer commit SHAs. A passing cell is measured
 evidence for that case, not a universal compatibility guarantee.
```

The synthetic demo actually executes all declared combinations, including an unaffected reporting consumer as a control. All three producer smoke tests pass. Across the two consumers, it measures **10 passing and 2 incompatible combinations**, no execution errors. The candidate breaks the old checkout; the compatible revision restores both versions. Both variants are handwritten, not AI-generated fixes.

![Crash Lab compatibility matrix from the synthetic release demo](docs/img/crash-lab-v06.png)

[Inspect the actual counterexample and both passing remedies](docs/img/crash-lab-remedies-v06.png).

Keep the demo outputs for independent review:

```bash
DEMO_ROOT="$(mktemp -d)/run"
python3 demo/crash_lab_demo.py --keep "$DEMO_ROOT"
```

For your own trusted repositories, describe old and candidate producer versions, consumer revisions, Python adapters and contractual examples in a [manifest](docs/crash-lab.md#describe-your-own-compatibility-case). A proposed compatible revision or migrated consumer is optional. Crash Lab does not fabricate a fix or change your code.

```bash
bin/agent-hq crash-lab run release.json --allow-execute \
  --report release-result.json --html release-result.html
```

CLI exit codes: `0` all declared checks pass, `1` measured mismatch, `2` execution/input/authorization error. No output file is overwritten.

**Historical case, not a simulation:** the optional rehearsal of the MarkupSafe `soft_unicode` import failure against Jinja uses pinned genuine upstream source with additive local test probes. It measured three passing combinations and one expected mismatch for a single benign rendering case; both producer smoke checks passed. This is not a security or full-release evaluation.

[Reproduction guide](docs/crash-lab.md#reproduce-a-historical-release-regression) · [Historical matrix](docs/img/crash-lab-history-v06.png) · [Recorded JSON report](docs/examples/jinja-markupsafe/report.json) · [Source provenance](docs/examples/jinja-markupsafe/provenance.json)

## Check security and UI with real tools

The optional toolchain is separate from the Python core. Installing Agent HQ does **not** install scanners, browsers, packages, browser MCP servers or account integrations. Review the upstream tools and their licenses, install them separately, and opt in to executing trusted local code. Missing or incomplete checks are not a pass.

### Security Gate · review one exact commit

Run reviewed local Gitleaks, Semgrep Community Edition and OSV-Scanner against a pinned Git snapshot. The checks use fixed local commands: secret-pattern matches, a narrow Python source rule set, and supported dependency manifests with supplied offline advisory data. No repository code is executed; patterns and advisory matches are review observations, not proof of exploitation or a full audit.

```bash
bin/agent-hq security-gate run /path/to/trusted/repo FULL_COMMIT_SHA \
  --osv-db /path/to/approved/public/cache --report security-result.json \
  --allow-execute
```

The command writes sanitized JSON to stdout and optionally to a **new private** report file. Without a reviewed offline OSV database, dependency coverage is unverified. Exit `0` is a scoped pass, `1` complete findings, `2` invalid input or missing consent, `3` incomplete (known findings remain in the report). A passing observation does not authorize release or replace manual security review.

The [actual synthetic scanner exercise](docs/security-gate.md) caught both fictional source patterns and public dependency advisories. Removing the source patterns still left dependency findings, which an additional measured candidate resolved against the same reviewed public cache. See [scanner setup](docs/scanner-setup.md) for precise tool versions, cache scope and commands.

### Visual Proof · measure the rendered interface

Use an existing, reviewed local Node.js and Playwright installation with the browser engines already available. Prepare an explicit [visual manifest](docs/visual-proof.md) for a trusted disposable `http://127.0.0.1:PORT/path` fixture. It selects a browser, viewport, theme, field size threshold, optional keyboard step, accessibility check and reviewed baseline PNG. The runner captures actual screenshots and reports layout, keyboard focus, browser errors and pixel comparison evidence. `axe-core` and `pngjs` are optional locally supplied packages.

```bash
export PLAYWRIGHT_MODULE=/absolute/path/to/node_modules/playwright
bin/agent-hq visual-proof run visual-proof.json \
  --output NEW_DIRECTORY --allow-execute
```

`NEW_DIRECTORY` must not exist. Exit `0` means the declared checks passed, `1` a measured failure, `2` input/consent/setup error, `3` incomplete. The console returns structured status; inspect `report.json`, `actual.png` and optional `diff.png`. The [real two-browser synthetic demonstration](docs/visual-proof.md) detected short fields, overflow and incorrect keyboard focus before the repair, then measured the corrected values in both Chromium and WebKit. It is not a native-device test, complete accessibility audit or visual approval.

### Browser MCPs · opt in separately

Agent HQ ships reviewed pins and a manual [browser MCP setup and smoke test](docs/toolchain-mcp.md) for Playwright MCP and Chrome DevTools MCP. The smoke runs the separately installed upstream servers against a disposable loopback fixture: negotiation, actual tool listing, navigation, a click and DOM verification. It requires a reviewed local npm prefix and installed Chrome executable:

```bash
python3 demo/mcp_smoke.py --prefix /path/to/reviewed/npm-prefix \
  --chrome /path/to/existing/chrome --allow-execute
```

Installing Agent HQ does not register these MCPs, download packages, use an existing personal browser profile or invoke a model. After reviewing the setup and successful smoke, the operator may manually configure the desired servers in a compatible MCP client; the documented example targets Codex. The local dashboard shows packaged definitions, local evidence and recorded synthetic runs, never live connected permission or automatic remote execution.

## Skills

Agent HQ ships thirteen reusable workflow instructions. [Project registry](docs/project-registry.md) pins exact policy + content, and exports only explicitly enabled instructions. The Skills page displays the bundled text; reading it does not activate a skill or establish that a model followed it. Use the relevant skill with your coding agent. Native managed installation currently targets Codex.

| Skill | When to use |
|---|---|
| [agent-hq](skills/agent-hq/SKILL.md) | Register work, keep a project briefing, record handoff results and coordinate missions |
| [spec-first](skills/spec-first/SKILL.md) | Define expected behavior and acceptance criteria before implementation |
| [debug-loop](skills/debug-loop/SKILL.md) | Reproduce and isolate a defect, then verify the repair |
| [review-before-done](skills/review-before-done/SKILL.md) | Review the actual change and evidence before declaring completion |
| [ui-design](skills/ui-design/SKILL.md) | Build coherent, responsive interfaces with inspected UI states |
| [security-pass](skills/security-pass/SKILL.md) | Review trust boundaries, credentials, permissions and external inputs |
| [ship-checklist](skills/ship-checklist/SKILL.md) | Verify release prerequisites and the intended deployment boundary |
| [crash-lab](skills/crash-lab/SKILL.md) | Rehearse interface changes across pinned Git revisions |
| [frontend-state](skills/frontend-state/SKILL.md) | Check out-of-order UI updates and focus |
| [backend-contract](skills/backend-contract/SKILL.md) | Check retry, rejection and persistence |
| [architecture-boundary](skills/architecture-boundary/SKILL.md) | Test a dependency boundary |
| [docs-replay](skills/docs-replay/SKILL.md) | Replay a quickstart without hidden context |
| [performance-budget](skills/performance-budget/SKILL.md) | Measure a fixed workload against a declared budget |

The UI-design and security-pass skills describe evidence-based reviews, screenshot/interaction checks, trust boundaries and optional tooling. The optional CLI gates above execute separately reviewed local tools when authorized. Skills do not install scanners, browser services, design connectors or additional packages.

The tool registry in the dashboard lists the actual packaged MCP definitions; its Access page distinguishes installed evidence from unverified capability. [See the dashboard guide](docs/dashboard.md#tools) and [technical architecture](docs/architecture.md#codex-integration).

## Configuration and trust

| Environment variable | Default | Meaning |
|---|---|---|
| `AGENTHQ_DB` | `~/.agent-hq/agent-hq.db` | Local SQLite file |
| `AGENTHQ_PORT` | `7788` | Loopback dashboard port |
| `AGENTHQ_CODEX_STOP` | `remind` | `remind`, `block` or `off` |
| `AGENTHQ_AUTO_REGISTER` | `1` | `0` disables automatic project registration |
| `AGENTHQ_PROJECT_DIR` | unset | Optional explicit default MCP project |
| `AGENTHQ_TRANSCRIPTS` | unset | Optional normalized usage-export glob, explicitly supplied by the operator |
| `AGENTHQ_PRICES` | unset | Optional explicit USD/million-token rate file |

For an optional local estimate from **your own normalized historical usage exports**, supply both the export glob and pricing file explicitly. No rate is bundled, unknown or incomplete rates remain unpriced, and any known-price subtotal is not live billing. The dashboard does not scan transcripts or infer spending from sessions.

```bash
bin/agent-hq cost --transcripts '/path/to/usage/*.jsonl' \
  --pricing /path/to/explicit-rates.json --days 30
```

Agent HQ binds its dashboard to loopback and rejects foreign Host headers and cross-site writes. Hooks store event metadata, not raw prompts, tool arguments, output or chat transcripts. Explicit project tasks and journals are stored locally; avoid secrets in them. Existing databases migrate additively. Projects with mission history cannot be forgotten or rebound to another directory; archive them or register a new project instead.

**Git worktrees and materialized snapshots are not OS sandboxes.** Mission checks and Crash Lab adapters are executable, trusted local code. They can access host files and the network with your permissions. Review and explicitly authorize execution. Agent HQ does not fetch remote dependencies or install packages for you. Optional scanners, browser tools and local fixtures are also trusted executable code; their offline and loopback guards are not OS sandboxes. Crash Lab and visual reports may contain case values or screenshots; do not publish personal data or secrets. See [SECURITY.md](SECURITY.md) for the full trust boundary.

## Contribute

Start with a reproducible failure: a stopped worker, a stale checkpoint, a red test or a broken mixed-version API contract. Bring the smallest licensed, trusted reproduction that demonstrates the issue. No model-backed speedup, adoption or cost benchmark is claimed here.

```bash
python3 -m unittest discover -s tests -v
```

[Contribution guide](CONTRIBUTING.md) · [Acceptance tests and measurement](docs/acceptance.md) · [Changelog](CHANGELOG.md) · [Credits](CONTRIBUTORS.md) · [Brand assets & icon attribution](docs/brand/README.md)

[MIT License](LICENSE)
