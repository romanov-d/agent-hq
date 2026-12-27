# Provider adapters and task profiles

No Agent HQ account, API key, model download or sign-in is performed by these commands.

```sh
bin/agent-hq providers list
bin/agent-hq providers probe codex
# Explicit trusted installed CLI also accepted (for example a bundled CLI):
bin/agent-hq providers probe codex --binary /absolute/path/to/codex
bin/agent-hq doctor
```

Presence on PATH is just an observation. Probe invokes only the selected executable's version and help commands, in an isolated scratch home without the user's credential/environment configuration. Capability flags are observations about that CLI, not evidence that a specific account or model accepts them. Never point a probe at an untrusted executable. There is no automatic login, external installation, subscription check, paid test or credential discovery.

Provider coverage:

| Runtime | Implemented | Independently verified |
|---|---|---|
| Codex | Native adapter with stdin-only prompt, workspace-write, ephemeral JSONL, bounded event decoding, isolated process cancellation and Git-checkpoint retries | Official bundled CLI version/help; deterministic process fixtures. Account/model launch not tested |
| OpenCode | PATH and explicit runtime metadata probe | Native launch disabled pending independent installed-runtime test and review of permissions |
| Claude Code | PATH and explicit runtime metadata probe | Native launch disabled; own authorized account required |
| GitHub Copilot CLI | PATH and explicit runtime metadata probe | Native launch disabled pending independent validation |
| ACP | v1 conversation contract, negotiation, session ID, checkpoint recovery, prompt/cancel, permission rejection and host callback rejection | Actual stdio protocol fixture; no installed ACP server or live model test |

A non-enabled adapter always blocks with a specific explanation. It never silently switches to Codex or a different account. A Git worktree is not an OS sandbox; authorize only trusted local repositories. ACP does not magically sandbox an independently privileged process.

## Explicit local runtime authority

`mission run` or `mission supervise --allow-execute` explicitly authorizes the reviewed current-project launch with the owner's own selected trusted local Codex CLI. It may consume that account's quota. The CLI must be authenticated separately by its owner; Agent HQ does not open, inspect, copy or rotate its credentials. The account session and path-only configuration (including CODEX_HOME) are delegated to that CLI. HQ does **not** forward ambient OPENAI_API_KEY, CODEX_API_KEY, arbitrary environment variables, or proxy credentials into either the provider process or local Git checkpoint commands. Configure the trusted CLI's own login; do not paste keys in task profiles, prompts, files, or dashboard. Real external providers and the secret-registry's synthetic grant lane are not silently substituted for that login. This is an environment boundary, not a filesystem/network sandbox for arbitrary executables or their plugins.

A typed runtime contract binds each launch's explicit authorization, local transport, credential-source policy, time limit and stdout byte limit. Its public metadata exposes no paths, key material, prompt or raw process output. All unsigned launches have a fixed 16 MiB stdout limit; signed launches keep their explicitly approved bound (at most 16 MiB). Model tokens/cost are not bounded by stdout or wall-clock, and actual account/model access and billing stay unverified. Cancellation/timeout uses the existing owned-child lifecycle; unconfirmed cleanup retains the attempt for reconciliation rather than claiming success or retrying. This contract does not create an account permission by itself: the runner also checks immutable mission registration/current scope before claim, immediately before spawn and during renewal. Legacy missions with no creation-time registration binding require a new reviewed current-project mission before native launch.

The exact built-in cooperative demo is a separate no-model fixture with a disposable scratch home and no delegated account. Its cancellation receipt is a synthetic process observation, not support for provider-specific native cancellation or a model usage receipt. All automated tests described here use explicit offline process fixtures; no real-provider authentication, budget debit or model call is tested.


## Example task profile

```sh
bin/agent-hq -p my-project mission add 1 'Test the selected feature' \
   --provider codex --role tester --model YOUR_MODEL_ID --effort high \
   --check '["python3","-m","unittest"]'
```

Model/effort are optional, not defaulted to a bundled model; the adapter checks the runtime's actual help flags before applying overrides. The role is an HQ task hint, not a provider permission or a native identity. Unsupported options fail closed. No arbitrary command-line options, permission overrides or secret fields are supported. Existing tasks without a profile keep the default Codex profile.

Profile validation/read/store is available to the planner through `providers.validate_profile(value)`, `providers.read_profile(conn, task_id)` and `providers.store_profile(conn, task_id, value)`. Store in the mission creation transaction; a saved task profile is immutable. The schema migration is namespaced and additive.

## Runtime metadata and evidence

The adapter reports only a native session identifier in the private SQLite ledger, a bounded event count, terminal-event presence and a fixed diagnostic category. Browser payloads expose a yes/no session observation instead of the native ID. Prompts go via stdin; returned agent prose, commands and provider error strings are not retained. The ID is neither the HQ task/attempt ID nor the Git checkpoint. An ephemeral retry starts a fresh session in a new attempt worktree based on its fenced checkpoint; it does not resume a provider's chat transcript from another worktree. A successful process or completed provider turn never proves the task.

Codex JSONL failures may provide only English text. Fixed labels such as possible authentication/rate limit are **diagnostic suggestions**, not a verified billing/auth result. A typed error, when present, is reported as the provider's report. No automatic retry occurs.

References: [Codex CLI non-interactive mode](https://developers.openai.com/codex/noninteractive/), [Codex CLI flags](https://developers.openai.com/codex/cli/reference/), [Codex upstream event types](https://github.com/openai/codex/blob/main/sdk/typescript/src/events.ts), [OpenCode CLI](https://opencode.ai/docs/cli/commands/), [Claude Code CLI](https://code.claude.com/docs/en/cli-reference), [Copilot CLI](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-command-reference), [ACP v1 protocol](https://agentclientprotocol.com/protocol/v1/overview).
