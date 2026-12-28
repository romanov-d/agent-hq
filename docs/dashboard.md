# Dashboard

The dashboard is a local workspace. It is not a hosted account manager, model provider, or terminal execution endpoint. Open from a trusted checkout:

```sh
bin/agent-hq ui
```

To explore all views without touching your existing records, use the fictional seed data:

```sh
DEMO_ROOT="$(mktemp -d)"
AGENTHQ_DB="$DEMO_ROOT/demo.db" python3 demo/seed.py
AGENTHQ_DB="$DEMO_ROOT/demo.db" bin/agent-hq ui
```

Visit `http://127.0.0.1:7788`. The browser shows stored data and definitions returned by the local server. Screenshots below are actual captures with fictional workspace data; the separate historical compatibility report is explicitly labeled recorded evidence.

[Current 0.8 preview gallery](development-preview.md) uses fictional workspace and account quota data on the current interface. Historical P2/P3 and v0.6 screenshots are retained below for their specific measured scenarios; those captures are not the current layout.

## Workspace

| View | Role |
|---|---|
| Overview | Recorded mission verification, attention queue, project activity and recent sessions |
| Missions | Task queue, pinned checkpoints, attempts, recorded claims and independent test evidence |
| Projects | Registered local repositories, task statistics, journal and project details |
| [Portfolio](project-portfolio-ui.md) | Compare selected projects and browser-local collections without double-counting overlapping groups |
| Tasks | Editable board/list, filters, assignees, due dates, priorities and subtasks |
| Agents | Recorded session history, not active process monitoring, model access or billing |
| Journal | Recorded results, decisions, blockers and notes with project/kind filtering |
| Clients | Local deals and recorded payments, grouped by currency rather than adding incompatible currencies |

[Overview](img/overview-dark.png) · [Missions](img/mission-dark-public-v06.png) · [Projects](img/projects-light.png) · [Tasks](img/tasks-light.png) · [Agents](img/agents-light.png) · [Journal](img/journal-light.png) · [Clients](img/dashboard-clients-public-v06.png)

![Overview with project and activity details](img/overview-dark.png)

[Light view](img/overview-light.png) · [Historical v0.6 screenshot provenance](img/screenshots-v06.md)

### Mission control

Missions separate a task's status, an individual attempt's checkpoint and the independent evidence on that exact commit. Historical passes are audit history, not current proof; exported handoffs preserve the raw result and mark `historical` / `proof_current` explicitly. Mission verification covers declared task checks, not optional Review Packet security, visual and crash requirements. See [the review packet](review-packet.md). An expired lease can be recorded as interrupted. A valid lease is not proof that the worker is still running. Requeue never launches a new worker. Start a trusted run or verification explicitly with the CLI from your chosen project; the [README](../README.md#run-a-mission) includes the commands.

![Mission control with the synthetic recovery example](img/mission-dark-public-v06.png)

The historical mission screenshots use disposable fictional queue and lease records and a real toy Git checkpoint. No worker was launched and no passing check is recorded in these captures. Separately, the measured recovery demo has one interrupted attempt, a failed check on the next commit, and verified evidence on the corrected commit. [Light view](img/mission-light-public-v06.png) · [Recovery inspector](img/mission-recovery-public-v06.png) · [Previously recorded worker claims](img/mission-workers-v06.png) · [Mobile view](img/mission-mobile-light-public-v06.png).

### Project scope

Register a project from its Git root with `agent-hq p add .` or use `bin/agent-hq p add /absolute/path/to/project` from an Agent HQ checkout. Projects are identified by their registered path and slug. Opening a project's details shows related work and its task board; the browser is not a picker for browsing arbitrary host folders. In the CLI, use `-p SLUG` to select the intended registered project.

![Projects](img/projects-light.png)

![Task board](img/tasks-light.png)

[Client pipeline](img/dashboard-clients-public-v06.png) · [Recorded agent sessions](img/agents-light.png) · [Journal](img/journal-light.png)

## Tools

| View | What is actually exposed |
|---|---|
| Capabilities | A map of the local runtime, actual bundled MCP tool declarations and lifecycle hook definitions |
| Skills | Bundled guidance files, with readable instructions and scoped registry metadata |
| Access | Local presence checks for Python, Git, the SQLite database, Codex CLI on the server PATH and the managed installer receipt |
| Crash Lab | A recorded historical MarkupSafe/Jinja compatibility report, with inspectable matrix cells and observed input/expected/output values |
| Security Gate | Recorded actual scanner observations against synthetic pinned commits, including evidence of findings and incomplete status |
| Visual Proof | Recorded synthetic Chromium/WebKit before/after browser measurements and pixel comparison evidence |

[Capabilities](img/capabilities-light.png) · [Skills](img/dashboard-skills-public-v06.png) · [Access](img/dashboard-access-public-v06.png) · [Crash Lab](img/dashboard-crash-lab-public-v06.png)

![Capabilities map and integration surfaces](img/capabilities-light.png)

![Bundled skills reader](img/dashboard-skills-public-v06.png)

### Access and execution

Neither a CLI executable nor an installer receipt proves sign-in, authorization, a subscription, active MCP connection or model quota. Codex may be installed separately as a desktop app even when the binary is absent from the dashboard server's PATH. Agent HQ does not provide Google or GitHub account connectors or a credential manager. Use `bin/agent-hq doctor`, review your own Codex setup, and authorize only the local integration you trust.

![Access diagnostics](img/dashboard-access-public-v06.png)

### Crash Lab

The dashboard only displays the checked-in historical MarkupSafe/Jinja example. Selecting a result cell inspects its measured evidence; it does not select a project for live execution, launch a test, or provide arbitrary filesystem access. The report's packaged bytes are verified against an expected digest before the local catalog exposes them. For your own compatibility case, prepare a manifest and run the [explicit CLI command](crash-lab.md#describe-your-own-compatibility-case) in a trusted local environment.

![Recorded historical release rehearsal](img/dashboard-crash-lab-public-v06.png)

The historical report records three passing combinations and one mismatch for a single declared rendering case. [Full report](examples/jinja-markupsafe/report.json) · [Pinned source provenance](examples/jinja-markupsafe/provenance.json) · [Reproduction guide](crash-lab.md#reproduce-a-historical-release-regression).

### Security Gate and Visual Proof

The optional toolchain views display recorded synthetic observations, not a fresh scan or browser run. The Security Gate view lets you inspect the scoped statuses/findings from Gitleaks, Semgrep and OSV-Scanner and the checks' pinned revisions. Visual Proof presents measured browser behavior and screenshot evidence. Access also lists locally detected optional executables and reviewed MCP readiness evidence; it does not infer a live MCP connection or model permission.

![Recorded Security Gate results](img/dashboard-security-gate-public-v06.png)

![Recorded Visual Proof results](img/dashboard-visual-proof-public-v06.png)

The browser may copy commands for review but never executes them. Run the separate [Security Gate CLI](security-gate.md), [Visual Proof CLI](visual-proof.md) and, if desired, the [manual browser MCP smoke](toolchain-mcp.md) in a trusted, isolated environment. The optional packages are not installed or configured by the dashboard.

## Engineering (P3 candidate)

These are actual local read surfaces using a synthetic workspace produced by `demo/ecosystem_demo.py`, not mocked counters or remote provider access.

![Local workflow builder with actual scoped package references and reviewed draft](img/dashboard-workflow-p3.png)

![Measured historical deterministic evaluation garden](img/dashboard-evaluation-p3.png)

[Mobile source-linked artifacts](img/dashboard-artifacts-mobile-p3.png). The editor validates current package references and the DAG but never installs or executes a third-party package. Evaluation displays exact measured offline rule results with unknown provider cost, not generic model improvements. Proof exchange, routing, release and delivery receipts retain explicit source and authority boundaries.

## Visual system

Agent HQ uses tonal surfaces, a cobalt accent, an original Interlock mark and locally bundled [Phosphor Bold](https://github.com/phosphor-icons/core) icons. [Brand assets and MIT notice](brand/README.md).
