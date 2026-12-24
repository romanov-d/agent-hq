# Architecture

Agent HQ's core execution paths share an operator-controlled local CLI, not an agent's promise or the browser's privileges. Mission coordination persists in SQLite; Crash Lab emits independent JSON and HTML evidence. Neither the ledger nor the proof tooling chooses a model provider or creates a hosted account. The native worker launch currently invokes the operator’s separately configured Codex CLI.

## Component map

```text
                  +------------------------------+
                  |    Coding agent session       |
                  | native adapter: Codex today   |
                  +-------+------------------+----+
                          |                  |
                  lifecycle hooks         stdio MCP
                    hooks/codex.py      mcp_server.py
                          |                  |
                          v                  v
           +-----------------------------------------------+
           |  core.py + mission.py / schema.sql            |
           |  metadata, task claims, leases, checkpoints,  |
           |  journal, dependencies and verification       |
           +------------------------+----------------------+
                                    |
                           local SQLite store
                                    |
                       +------------+-----------+
                       |                        |
               CLI project actions      HTTP :7788 (loopback)
                bin/agent-hq                 server.py
                                                 |
                                        dashboard + catalog

                 SEPARATE OPERATOR EXECUTION PATHS

  bin/agent-hq
       |
       +-- mission run ---------> runner.py --> codex exec
       |                                       in own worktree
       +-- mission supervise ---> supervisor.py --> bounded workers
       |
       +-- mission verify ------> proof.py --> tracked checks
       |                                       on recorded commit
       |
       +-- crash-lab run --------> crash_lab.py --> Python probes
                                                 on pinned snapshots
                                                  |
                                                  v
                                          JSON + HTML report
       |
       +-- security-gate run ----> security_gate.py --> reviewed scanners
       |                                             (local Git snapshot)
       +-- visual-proof run -----> visual-proof.cjs --> local browser fixture
                                      optional toolchain, explicit opt-in
```

The local dashboard does not start the worker/proof/Crash Lab or optional scanner/browser processes depicted below the execution boundary. Metadata tools cannot submit an authoritative passing proof; the internal checker's persistence path verifies the current attempt and SHA and records its results.

| Files | Responsibilities |
|---|---|
| `agenthq/core.py`, `schema.sql` | Project registry, SQLite migrations, task claims, journal, sessions and business records |
| `agenthq/mission.py` | Mission task dependencies, fenced leases, attempts, checkpoint metadata and evidence records |
| `agenthq/runner.py`, `supervisor.py` | Explicit Codex launches, pinned bases, worktrees, checkpoints, timeouts and bounded concurrency |
| `agenthq/proof.py` | Independent, explicitly authorized local check execution on the recorded commit |
| `agenthq/crash_lab.py`, `crash_report.py` | Pinned producer/consumer materialization, bounded Python checks, structured results and offline report rendering |
| `agenthq/security_gate.py`, `toolchain/visual-proof.cjs` | Optional scoped scanner observations and real browser proof, independent of the HQ database; explicitly authorized local execution |
| `toolchain/mcp-pins.json`, `demo/mcp_smoke.py` | Reviewed optional tool pins and separate manually invoked local MCP handshake/browser interaction smoke |
| `agenthq/codex_install.py`, `codex_mcp.py`, `mcp_server.py`, `hooks/` | Managed install, local stdio MCP, packaged Codex lifecycle hooks |
| `agenthq/server.py`, `dashboard_catalog.py`, `dashboard/` | Loopback HTTP dashboard, allowed metadata actions, packaged tool/skill inventory and recorded historical report |
| `skills/` | Bundled guidance files; not additional host permissions |
| `demo/`, `tests/` | Synthetic execution fixtures, historical source reproduction and regression checks |

## Agent integration boundary

The local ledger, dashboard, mission records, exact-commit proof runner, Crash Lab, Security Gate and Visual Proof are agent-independent. They operate on explicit project paths, Git revisions and local tools. The stdio MCP server exposes project-scoped tools using the MCP protocol, but protocol availability is not evidence that every MCP client has been tested. Its current MCP actor attribution is Codex-specific, so manual connection from another client is not verified support. Only Codex CLI currently has managed installation, lifecycle hooks and a native supervised worker launch. Other coding agents can use the operator CLI and independent verification workflows; native adapters and client-specific setup are not implemented or validated.

## Codex integration

The official Codex CLI is installed and authenticated separately. Choose managed install or local plugin installation, never both. `bin/agent-hq doctor` checks the local MCP handshake; a receipt or hook declaration is not proof that Codex used it or that a model call would succeed.

The project registry maps a local path to a stable slug. Run `bin/agent-hq p add /absolute/path/to/project` from Agent HQ, then open Codex in that checkout. The normal session hook finds or registers the repository. The stdio MCP tools take a project slug or ID explicitly unless the operator binds the project. This prevents a tool request from silently selecting another project. Use `-p SLUG` when targeting one registered project in the CLI.

| Lifecycle hook | Recorded or supplied behavior |
|---|---|
| `SessionStart` | Register/resume project and supply its briefing; deduplicate session records |
| `UserPromptSubmit` | Supply project, session and turn context; remind the agent to track work |
| `PostToolUse` | Deduplicate observed event metadata, not argument or output content |
| `Stop` | Remind after observed edits or sustained shell activity if no result is recorded; explicit bounded blocking is optional |
| `SessionEnd` | Close the record and remove temporary turn-event metadata |

The packaged MCP definitions cover project briefing, normal tasks and claims, journal entries, mission listing/creation, adding tasks with named check presets, manual mission claims and non-success handoffs. They do not execute Codex workers, verify commits, or grant access to external accounts. Inspect the actual definitions in [Capabilities](dashboard.md#tools). Use the operator CLI for worker execution and independent checks.

## Mission runtime

```text
 Project HEAD pinned at first run: A

 +---------------------+
 | Attempt #1          |
 | A --> B             |  Interrupted; B saved
 +----------+----------+
            |
     explicit requeue from B
            v
 +---------------------+
 | Attempt #2          |
 | B --> C             |  Review; real check fails
 +----------+----------+
            |
     explicit requeue from C
            v
 +---------------------+
 | Attempt #3          |
 | C --> D             |  Review; real check passes
 +----------+----------+
            |
            v
       VERIFIED @ D
```

The diagram illustrates the synthetic mission demo. Every attempt has a separate owner, private expiring lease and checkpoint identity. Claims happen in a write transaction and only ready tasks are eligible. Dependencies must be verified; the runner integrates their committed changes into the dependent worktree, stopping on conflicts. An interrupted or failed task must be requeued explicitly and stay within the attempt limit. Requeue changes metadata; it never starts a process.

A successful worker returns its checkpoint for review. The checker independently verifies the current attempt and its exact recorded SHA before persisting a passing or failing result. A failure remains visible; evidence belongs to the attempt, not the next commit. If an owner disappears, its expired lease is fenced from writing authoritative state. The supervisor can run up to six concurrent workers with a bounded launch count; it does not guarantee a live process, model availability, token budget or completed mission.

For validation and limits, see the [acceptance matrix](acceptance.md) and [README](../README.md#run-a-mission).

## Crash Lab execution

```text
    release.json
    | producer refs + smoke script
    | consumer refs + adapter scripts
    | input + independently declared expected output
    v
 +-----------------------+
 | resolve & pin locally |
 +-----------+-----------+
             |
             v
 +-----------------------+
 | materialize Git blobs |   no checkout of source HEAD,
 | per declared variant  |   no uncommitted source files
 +-----------+-----------+
             |
             v
 +-----------------------+
 | each producer smoke   |
 | each consumer/producer|
 | combination + cases   |
 +-----------+-----------+
             |
             v
 +-----------------------+
 | pass / mismatch/error |
 | exact SHAs, observed  |
 | values, execution     |
 | evidence              |
 +-----------+-----------+
             |
             v
         JSON / HTML
```

Crash Lab uses pinned Git blobs from local repositories and fresh temporary copies per probe. It does not install dependencies or generate a fix. Manifest and process limits bound the work and reports distinguish a contractual mismatch from an execution error. An optional compatible producer or migrated consumer must be prepared before the subsequent measurement; the original expected contract remains unchanged.

[Full manifest schema and trust boundary](crash-lab.md) · [Historical source and report](examples/jinja-markupsafe/provenance.json).

## Optional security and visual evidence

```text
 Pinned Git commit                    Local loopback fixture
         |                                     |
  materialized snapshot                explicit visual manifest
         |                                     |
  fixed local scanners                Node + installed Playwright
         |                                     |
  Gitleaks / Semgrep / OSV             Chromium or WebKit context
         |                                     |
  scoped pass/findings/incomplete     screenshots + layout/focus/axe
         |                                     |
  sanitized JSON report               JSON + PNG evidence
```

Security Gate observes the bytes at a pinned commit with three separately installed local scanners. The Semgrep rules are deliberately narrow; OSV reads only the operator-approved offline cache. Its aggregate verdict is incomplete if any required check cannot establish coverage, even when other scanners observed findings. It never grants a release authorization. Visual Proof uses an explicit bounded loopback fixture, reviewed locally installed packages, a fresh browser context and declared measured checks. The actual main document response hash is measured but is not an authenticated Git-commit attestation. Both commands bypass the HQ database and require explicit consent; the browser dashboard does not invoke them.

See the [Security Gate](security-gate.md), [Visual Proof](visual-proof.md), [reviewed scanner setup](scanner-setup.md) and [optional browser MCP toolchain](toolchain-mcp.md). The optional MCP smoke is separately invoked against a synthetic loopback fixture; published pin metadata and successful local interactions do not prove an active MCP connection for the operator's Codex session.

## Data and trust boundaries

The local SQLite database preserves supplied tasks and journal entries, project metadata, session records and mission evidence. Hook event data excludes raw prompts, tool arguments, tool output and conversation transcripts. The dashboard catalog reads a fixed bounded set of packaged skill/tool metadata and the verified checked-in historical report, not arbitrary local instruction files or provider configuration.

The operator controls checkout access and explicit execution flags. A Git worktree or temporary materialized snapshot is not an OS sandbox: trusted code can access host files and networks as that user. The dashboard binds to loopback and guards host/cross-site writes; keep it private. Avoid secrets in journal entries, case input/output or any public report. Historical source and synthetic examples demonstrate narrow observed cases, not security guarantees or universal model reliability. See [SECURITY.md](../SECURITY.md).

### Optional usage-cost estimate

The `cost` CLI is a local, opt-in estimate from operator-supplied normalized usage exports. It does not discover private logs or query any provider. Provide a JSONL file glob and a JSON rates document (`--transcripts`, `--pricing`, or the corresponding environment variables). Each usage observation uses its timestamp, working directory, unique message ID, model identifier and explicit non-overlapping token buckets (`input_tokens`, `output_tokens`, `cache_read_input_tokens`, `cache_creation_input_tokens`). The rate document contains a `models` object keyed by model name, each value mapping one or more of those buckets to a nonnegative USD-per-million-token rate. Supply your actual pricing; the packaged rate template is empty. Duplicate observations are deduplicated and unknown or partially priced observations remain unpriced. A reported known-price subtotal is not actual billing, nor a total when observations remain unpriced. This optional CLI path is separate from dashboard session history.
