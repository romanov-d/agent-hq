# Project registry acceptance record

Isolated fixture on macOS/arm64, 2026-12-25. This is a historical run, not a live account, model run, performance SLA or certification. Fixtures contained fictional projects Alpha/Beta only. No package install, hosted model, cloud account or external service was used.

| Acceptance | Actual exercise | Result |
| --- | --- | --- |
| #16 · skill pin | CLI under temporary HOME inspected exact policy and source; pin/enable exported the workflow only for A; disable removed it from effective context; uninstall removed the project row, not the bundled file. | Passed, including disk reopen, isolation, duplicate pin, stale review, altered scopes/content. |
| #17 · curated pack | Thirteen MIT workflows shipped. Eight named disciplines were exercised against the registry change itself: render/geometry (design), delayed response (frontend), idempotency (backend), negative and positive checks (QA), rejected inputs (security), forbidden domain imports (architecture), CLI replay (docs), measured inspect workload (performance). | The tests ran. No claim that a model read or autonomously followed a skill. [Measured samples](latency.json). |
| #18 · MCP registry | Local bundled stdio process advertised `briefing`; HTTP JSON fixture returned `fixture_list` after real initialize, initialized and tools/list with session correlation. Unknown URL, stale pin or missing manual consent rejected. | Tool names and observation time stored only in the enabled project; no tools/call, no server credentials. |
| UX-09 | Project, source, permission request, version, enabled state, verified listing time, advertised names and lack of execution appeared separately. Each write required a specific review and confirmation. | Passed in synthetic Skills and Access views. |
| UX-12 | Two engines × four widths × light/dark. Pin → keyboard confirm → enable → switch projects while a prior response was delayed → unpin; cancel an HTTP change, reject an invalid endpoint. | 16 configurations; no uncaught page errors or tested horizontal overflow. All used a synthetic local DB. Not a physical-phone test. |

![A reviewed skill pinned and enabled for a synthetic project in the desktop dashboard](workflow-pin.png)

![A loopback HTTP profile, not yet pinned or verified, in mobile WebKit](mcp-profile.png)

## Reproduce

- `python3 -B -m unittest discover -s tests -p test_registry.py` for component, storage, CLI, transport and failure tests.
- `python3 -B demo/registry_bench.py` for 30 warm observations of reading one project and a negative budget control. The prior declared smoke threshold is intentionally generous; timing is nonportable.
- With existing Playwright, Chromium and WebKit installed, `node demo/registry_smoke.cjs /tmp/registry-proof`. Each viewport gets its own fresh browser; only the local test origin is allowed. Output has a Skills and an Access screenshot per configuration.
- The HTTP registry intentionally supports only bounded JSON discovery on trusted local endpoints. Off-device services, SSE, multi-page enumeration, authenticated connections, actual tool execution, provider-side activation and live integrations were not tested or claimed.
