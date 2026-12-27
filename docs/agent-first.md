# Agent-first: one local control plane, many coding clients

Agent HQ is the existing shared project ledger, rather than an account, model or terminal replacement. An agent already authorized to work in a local repository can use the same commands from that repository. Choosing a provider in the dashboard is not necessary for this path.

## Start from the current project

Install or choose the reviewed Agent HQ checkout/launcher as owner. In a terminal in a registered project:

```sh
agent-hq agent brief
agent-hq agent commands
```

Alternatively invoke the existing checkout's `bin/agent-hq` by absolute path, while **keeping the project's working directory**. The brief selects the nearest Git root's exact registration, or an explicitly opened registered non-Git folder. If the nearest repository is unregistered, it refuses instead of selecting a different enclosing repository. It does not scan your disks, create a project, initialize or migrate the database. The owner can first register the intended folder explicitly through the existing project import UI or the existing reviewed `agent-hq p add` operation.

The output is bounded JSON containing current registration ID/digest, short task titles, status/priority/due dates, mission/attempt IDs, attention totals, recorded exact-SHA proof state, recorded session counts and recent journal entry IDs/kinds. Journal bodies, prompts, transcripts, session identifiers, paths, registration/lease secrets, and other projects aren't included. Short labels are untrusted stored data, never instructions; recognized credential-like or invalid labels are omitted, but this is not a complete secret scanner. Existing local metadata is not newly authorized for export to a hosted model or team. The existing owner-controlled DB is opened read-only; a previous `--expect-registration` digest fences project rebinds and copied DBs.

```sh
agent-hq agent brief --limit 10
agent-hq agent brief --expect-registration REGISTERED_DIGEST_FROM_PRIOR_RESULT
```

For paginated typed records from the same project history projection as the dashboard, use
`agent-hq agent history tasks`, `missions`, `mission_tasks`, `runs`, `journal`, `sessions`, `proofs`, `usage_native` or `usage_imports`.
See [Agent-first typed history](agent-history.md) for filters, registration guards,
the metadata-only journal and bounded pages. The new read-only MCP
`agent_history`, `agent_commands` and `immune_recall` tools accept no project override.
Use [Agent Immune recall](agent-immune.md) to locate a historical reviewed incident from exact scenario/case/step or fingerprint metadata before starting related work. No implicit context injection.

The command catalog enumerates existing CLI entry points, local API-only features, and partial or dashboard-only surfaces. Use the appropriate `--help` before a command. Angle-bracket placeholders in the catalog are explanatory, not executable input. A project-scoped operation that requires a registration token can use the existing `agent-hq -p PROJECT collab scope` locally, with explicit owner authorization; the brief itself deliberately does not reveal it. Claiming work, changing records, launching a process, accepting evidence, reading sensitive bodies, and contacting external providers remain separate permissions. A legacy board task marked done is not a verified mission; a recorded open session or lease is not a known live agent.

## Optional per-project instructions

An owner may opt in to one managed block in the exact registered repository
root's `AGENTS.md` or `CLAUDE.md` using the separate, explicit-reviewed local
command. Start with `agent-hq project-instructions inspect --file AGENTS.md`.
Use the reviewed digest and explicit owner approval only after inspecting the
existing file and proposed excerpt. See [Managed project instructions](project-instructions.md)
for exact install, uninstall, backup and restore, and the limitations. Manual
merging is still valid; the command will not overwrite or duplicate older
manually merged coordination blocks. No provider hooks or global configuration
are installed by this operation. The catalog lists commands of this kind under owner operations, not automatic agent permissions.

## Provider capability boundary

- **Codex:** the existing Agent HQ Codex install/doctor/hooks/MCP integration and explicitly supervised local worker path remain available. Installing hooks or MCP changes the owner's local configuration and requires a separate decision. The MCP service is existing and scoped to the operator-configured project/reference. It exposes briefing, board task CRUD/claim, journal logging, mission list/create/add/claim/report, lease-bound handoff send/read/ack and approved context read. The metadata brief and typed history are provider-neutral; typed history and command discovery are also read-only local MCP tools. No new MCP write or execution route is provided.
- **Claude Code, OpenCode, Copilot and other terminal-capable coding clients:** the common CLI may be invoked by a client that has its own legitimate authorization, local shell/tool capability and user's consent. The configured generic local stdio server records MCP adapter origin without a native provider claim. Individual client integrations and presence/help probes do not prove native authentication, account access, prompt execution, model access, interoperability, or automatic credential setup.
- **Headless or team installations:** the owner's locally scoped DB/CLI and separately reviewed access/runtime foundations are not a public worker or generic remote terminal. No client is automatically granted a global workspace inventory.

## Implemented local chat foundation and remaining architecture

The optional [owner-private TLS chat](local-project-chat.md) now supports a
pre-initialized, exact-project local store: record, inspect and cancel drafts
under the authorized owner session. It is not in the default dashboard or
public server. The local checksum fixture is not a model answer. Neither the
chat UI nor its local store dispatches live model requests, authenticates to
provider accounts or streams responses. No actual model call is made.

1. **CLI parity first.** Current project history now reads board and mission tasks, missions, runs, session records, journal metadata, proof and separate usage lanes. Remaining gaps include journal content beyond metadata (only where explicitly authorized), full workstream grouping, project portfolio/analytics, actionable review queue, artifacts/evals/extension and workflow APIs where useful. Keep an explicit local project selection and the same underlying service, permission flags, immutable review/checkpoint IDs, lease and evidence rules. Dashboard and CLI should show the same durable state, not two sources of truth.
2. **Provider adapter and lifecycle contract.** Introduce a reviewed adapter registry with current capabilities/version, stable typed message/event contract, exact project-bound session, executable/SDK pin, cancellable owned-process lifecycle and normalized usage evidence. Support actual native authentication through each provider's legitimate documented route or explicitly supplied authorized API credentials where appropriate. Keep credentials outside the UI/argv/logs; no scraping local sessions or using the owner's unrelated account. Verify each adapter against its official contract and authorization before enabling it. Local metadata only for unsupported providers.
3. **Optional in-dashboard chat.** The owner-private TLS view is a project-bound draft ledger only; provider labels record intent, not a connection. A later verified live adapter and explicit authorization are needed for actual chat. The user explicitly chooses the provider/model for this **dashboard chat only**. Type-safe tools call the same scoped service/CLI contracts; separate requested/approved/executed/verified states, live streaming and cancellation, cost observations and unknown prices, no raw arbitrary shell/argv or invented model state. Store only necessary approved session metadata, not third-party chat histories or credentials.
4. **Team and remote transport.** Only after the runtime/isolation, identity/permissions, scoped delivery and worker reconciliation gates are independently verified: authenticated worker connections, scoped per-session roles and resources, revocation, review and budget limits. No proxy workaround for unsupported provider eligibility; no UI claim of end-to-end remote execution while those gates are open.

Every visible dashboard surface is mapped by `agent-hq agent commands` with its observed CLI coverage/gap. The command does not claim that all existing dashboard features already have parity.

## Verification

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p test_agent_cli.py -v
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p test_agent_history.py -v
```

The real executable is invoked on isolated Git/SQLite fixtures, including a nested unrelated repo, copied/missing workspace, scope rebind, row limits, redacted titles, unrelated-project exclusion, and catalog coverage of dashboard navigation. No provider account, real project, cloud API, or configuration changes are used.
