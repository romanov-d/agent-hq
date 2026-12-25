# Project skills and MCP profiles

Agent HQ stores a registry per **explicitly selected registered project** in its local SQLite database. Nothing is enabled or installed on first inspection. Skills are MIT-licensed instructions, not executable packages; a scope is a declaration for review, not an operating-system permission. Removing a pin affects only this project and leaves the bundled file and other projects intact.

## Operator quickstart

Use a project slug or ID from `agent-hq p ls`. The policy fingerprint binds the requested scopes, license, version, name and content hash; changing those invalidates the old pin. The commands below assume a previously registered project named `example`. `registry inspect` shows the exact version, SHA-256, license, instructions, scope and current status. Review them before copying the three values (version, policy fingerprint and project token).

```sh
agent-hq -p example registry list
agent-hq -p example registry inspect skill:backend-contract
agent-hq -p example registry pin skill:backend-contract --version VERSION --sha256 HASH --project-token TOKEN
agent-hq -p example registry enable skill:backend-contract --version VERSION --sha256 HASH --project-token TOKEN
agent-hq -p example registry context
agent-hq -p example registry disable skill:backend-contract --version VERSION --sha256 HASH --project-token TOKEN
agent-hq -p example registry uninstall skill:backend-contract --version VERSION --sha256 HASH --project-token TOKEN
```

`context` exports the actual instructions of enabled, digest-matching skills only. A CLI consumer can use this JSON as reviewed context. Agent HQ does **not** silently install instructions in any provider, launch a model, or claim a provider read them. New or changed versions must be pinned explicitly; a replaced pin starts disabled. A content digest detects drift; it does not authenticate the publisher. In the dashboard open **Skills → Project workflow pins** or **Access → Project MCP profiles**, select a project, inspect an item, then confirm a change. The display is scoped to the named project. Project identity is carried into the database transaction so a stale review cannot configure a replacement row, even if its ID and slug are reused. Rebinding a project to another path invalidates the effective pins until explicitly reviewed again. The token is an identity marker, not a credential.

## Manual MCP discovery

Two reviewed profiles are included. `mcp:agent-hq` points at this checkout's fixed Python stdio server. Discovery stages only its reviewed metadata-serving Python files in a temporary directory, verifies their combined fingerprint, and uses an isolated Python process. This reduces accidental exposure; it is not an OS sandbox. `mcp:loopback-http` accepts only `http://127.0.0.1:PORT/mcp` on an explicit nonprivileged port. The pin identifies the profile policy, not the identity or code of an HTTP peer. Only use a trusted loopback service. No arbitrary commands, arguments, URLs, credentials, login or install scripts are accepted. To replace the HTTP endpoint, inspect it and pin again from the CLI; the replacement starts disabled.

```sh
agent-hq -p example registry inspect mcp:loopback-http
agent-hq -p example registry pin mcp:loopback-http --version VERSION --sha256 HASH --project-token TOKEN --endpoint http://127.0.0.1:8765/mcp
agent-hq -p example registry enable mcp:loopback-http --version VERSION --sha256 HASH --project-token TOKEN
agent-hq -p example registry probe mcp:loopback-http --project-token TOKEN --approve-listing
```

The operator-only CLI negotiates MCP, sends the initialized notification and requests `tools/list`. It persists only validated tool names and the successful observation time. No tool is invoked. Name lists can be stale and do not certify permissions, safety or server liveness. Disable/remove clears the profile's list. The local HTTP probe handles one bounded JSON page of protocol 2025-03-26. Remote endpoints, auth, SSE and pagination are deliberately unsupported; no redirects are followed. See the [MCP transport specification](https://modelcontextprotocol.io/specification/2025-03-26/basic/transports). Existing optional browser MCP packages have a [separate opt-in smoke test](toolchain-mcp.md); a package pin or executable on PATH is not a successful handshake.

## Curated workflow acceptance

| Domain | Workflow | Evidence to collect |
| --- | --- | --- |
| Design | ui-design | Wide/narrow light/dark screenshots of an interactive state; keyboard and overflow observations. |
| Frontend | frontend-state | Late first response cannot replace the second project. |
| Backend | backend-contract | Retried pin leaves one record; a stale review cannot change it. |
| QA | review-before-done | Capture one expected rejection, one success and the actual commands. |
| Security | security-pass | Unknown profiles and credential-bearing or non-loopback URLs rejected; inspection never spawns or connects. |
| Architecture | architecture-boundary | Transport cannot be imported by the storage module or dispatched as a dashboard action. |
| Docs | docs-replay | Replay pin, enable, export context, disable and remove under a temporary HOME. |
| Performance | performance-budget | Measure read-only inspect on a fixed fixture; publish distribution, environment and limits, not a production claim. |

Main regression suite: `python3 -B -m unittest discover -s tests -p test_registry.py`. For visual/interaction proof with already installed Playwright and browsers: `node demo/registry_smoke.cjs /tmp/registry-proof`. Set `AGENTHQ_PLAYWRIGHT` to an existing Playwright module if needed; the fixture blocks external browser requests. Run `python3 -B demo/registry_bench.py` for the declared-budget measurement. See [the synthetic acceptance evidence](examples/project-registry/README.md). All examples use disposable synthetic projects. No paid tool or live model is part of these checks.
