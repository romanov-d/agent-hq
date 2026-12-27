# Safe check planning

Use `agenthq.safe_check_catalog.catalog()` for the supported playbooks and targets. All 23 playbooks and 61 published gates have an explicit typed planning adapter. They cover native/mobile, web, backend, data, integrations, AI, desktop, CLI, SDK, Telegram, infrastructure, browser extensions and language-only projects.

From an already authorized local coordinator:

```python
from agenthq import safe_check_catalog

review = safe_check_catalog.plan(
    conn, project_id, scope_token, exact_commit_sha,
    pack="mobile-ios",
    target="ios-simulator",
    component_root="ios",
)
```

The coordinator supplies the existing project registration token; never include it in public output. Explicit pack, target and committed component root are mandatory. The observed stack does not select a release scheme, device, endpoint, real customer account or distribution channel. A nested selection must be an actual source root at that commit. Scope and Git metadata are checked again at the end; a historical SHA stays visibly stale. The plan digest commits to the exact Git, registration, playbook, target and observation metadata. It is not a signed approval.

The status vocabulary is deliberately narrow:

- **present**: matching committed declaration/presence signal, or executable name found on the current PATH when optional `probe_local_tools=True`. Neither proves a valid build, executable identity, dependency cache or SDK.
- **missing**: no matching declaration in a complete supported scan, no executable found on the current PATH, or Xcode unavailable on a non-macOS host. It does not prove a tool is absent everywhere.
- **unverified**: manual selection or incomplete source evidence, tool not inspected, or the required runtime/test/contract evidence not yet observed.
- **human**: an independent review, physical device action, external account check or release decision remains necessary.

Command suggestions are fixed allowlisted version-probe metadata only. They're not automatically safe to execute: review canonical binary and arguments separately. For tools with potentially effectful version queries (Flutter/Terraform), no command is offered. The planner never runs a probe, build, test, package script, network call, deploy, store upload, SDK installer or provider turn. Python/Node test planning points to the existing `agenthq.qa_plan.generate` workflow; this catalog does not duplicate it or accept arbitrary arguments.

There is no native-device, simulator, signed artifact, installed SDK, runtime, real provider or actual release verification here. Readiness always remains false. The exact proof and independent release gates must be assessed separately.

## Local terminal

Use an existing registered owner-local workspace; the CLI will not create a database or run migrations:

```sh
python3 -m agenthq.safe_check_catalog \
  --db /absolute/path/to/workspace.db --project 7 \
  --commit FULL_COMMIT_SHA --pack mobile-ios \
  --target ios-simulator --component ios
```

Enter the existing project registration token at the hidden terminal prompt. No token argument, environment variable, piped input or execution flag is accepted. The SQLite connection is read-only. Unknown/foreign registrations and unavailable objects are refused; stale historical commits are inspectable but are marked stale. Use `--probe-local-tools` only to look up names on PATH. This interface is for the local OS owner, not a remote authentication boundary.

For the curated list only, use `python3 -m agenthq.safe_check_catalog catalog`. This prints the supported target/gate metadata without opening any workspace or prompting for a registration.

Expo is planned only for native iOS/Android: the pinned runtime/channel/OTA gates refer to a compatible existing native binary, not a web app. Flutter web uses browser and web-asset evidence; native signing/device verification belongs to separately selected native targets. Flutter desktop calls for evidence on that specific OS, not a mobile device or another OS. The source playbook text and digest remain unchanged; target-specific check interpretation is versioned in the adapter.
