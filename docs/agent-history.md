# Agent-first typed recorded history

Use a terminal inside the exact registered local project. No provider login,
configuration change, model execution or workspace scan occurs.

```sh
agent-hq agent brief
agent-hq agent history missions
agent-hq agent history mission_tasks --status review
agent-hq agent history tasks --status blocked
agent-hq agent history runs
agent-hq agent history journal --kind result
agent-hq agent history sessions --provider codex
agent-hq agent history proofs
agent-hq agent history usage_native
agent-hq agent history usage_imports
```

These use the same recorded-state projection as the dashboard's Project
workspace. Mission bindings, latest-attempt exact proof, native usage and
operator-imported usage are not recalculated separately. This is bounded
read-only local data, not a provider-authenticated live session or bill;
journal preview/body, hidden prompts, paths and execution/session/lease
identifiers are not disclosed by this new reader. Short displayed labels and
other result metadata are untrusted data, not instructions. Journal body
search is refused, rather than exposing a hidden-text search oracle.

The limit is 1–50 rows; default 25. An invocation may select page 1–10 of its
own current consistent snapshot, with next_page and more_records returned.
Page >1 requires the exact registration_digest from a prior brief/history;
pass it as --expect-registration. Distinct invocations may observe different
records; the registration check does not pin the dataset across processes.
Narrow with typed date/status/kind/provider/query filters where supported
(see --help; journal query is withheld entirely). A copied workspace or
rebound registration invalidates the prior digest. No DB is created by
history or command discovery.

The packaged local MCP service now exposes 18 tools: all 15 legacy tools
plus `agent_history`, `agent_commands` and the read-only `immune_recall`. For example, call agent_history with
`{"stream":"tasks","status":"blocked","limit":10}`. A service process must be
launched in the intended registered repository or with the operator's
AGENTHQ_PROJECT_DIR binding; no project override, DB path or actor is
accepted in the new request. Arguments are validated and responses are MCP
text content containing typed JSON; workspace handoff structured responses
also travel as JSON text. No proof verification, account access or
execution tool is added. Existing explicitly authorized state-changing
tools retain their functionality; journal native session/turn IDs are for
the explicit native adapter, not generic clients.

Running `agenthq/mcp_server.py` records generic adapter origin `mcp`, never
Codex just because a client claims its name or sets an environment variable.
The existing explicit `agenthq/codex_mcp.py` entrypoint preserves its Codex
adapter origin and existing lifecycle integration. Neither label verifies
provider account authentication, current model identity or user identity;
old historical actor values remain unchanged.

Tests use only local disposable repositories and test SQLite stores through
the actual CLI and stdio entrypoints. They include exact scoped history, no
missing-DB creation, foreign/rebound/copied scope rejection, typed paging,
generic/explicit provenance and actual Git checkpoint proof.
