# First run and agent setup

Agent HQ is local-first. The dashboard, project ledger and offline verification
tools work without signing in to a model provider. Use only a reviewed
installation and your own trusted local agents.

## Connect from the dashboard

On a fresh profile, the **Agent setup** dialog can identify local providers
without enabling them. Skip it at any time and reopen it from **Settings → Agent setup**.
Existing connections and registrations do not trigger another setup prompt.

- **Codex MCP & hooks:** available to the macOS/Linux source installation with
  the installed Codex CLI. Review and confirm the exact setup action. Restart
  Codex and explicitly review/authorize its hooks in `/hooks`; Agent HQ cannot
  grant that trust or authenticate an account for you. The source checkout must
  remain at the location used to install its MCP and hooks.
- **Usage limits:** opt in separately for each provider. Codex reads its
  official app-server account snapshot using the CLI's existing authorized
  account context, with a local bounded event fallback. No model turn is sent.
  The UI shows **remaining** quota, not amount spent; old observations are
  asterisked with their original report/reset times, and unknown values are
  not turned into numbers. [Usage data and privacy](usage-limits.md).
- **Project memory:** after registering a Git project, select exactly that
  project and `AGENTS.md` or `CLAUDE.md`. Review the managed excerpt before
  confirming. The existing instruction text is preserved. The same setup can
  remove that owned block without deleting unrelated rules. For exact restore
  of a previous file image see [Managed project instructions](project-instructions.md).
- **Autostart:** not enabled by agent setup. Desktop launch/login integration
  depends on the installation; no universal login-item or autostart support
  is promised.

A reviewed action expires and cannot be replayed. A changed configuration or
project requires a new review. The dashboard reports each requested capability
separately rather than claiming success after a partial error. Unrelated MCP
registrations or later user edits are not replaced. Disconnect usage in the
usage card or agent setup. Use the same source location to remove its owned MCP
or hooks, or use the documented `agent-hq uninstall` command.

## Provider and platform boundaries

Agent detection is not authentication. Agent HQ does not collect API keys or
supply model access. The Codex CLI must be installed separately, including
through a supported ChatGPT desktop bundle if present. The account read is
optional and may fail when the CLI or account does not expose usage.

Claude detection and its optional [statusLine](https://code.claude.com/docs/en/statusline)
usage helper are distinct from a native Claude worker or a managed Claude MCP/hook
installation. If supported by Claude, the helper reports account-window data
and preserves/restores an existing status line; a live Claude account is not
part of the verification claim. Generic local MCP and manual setup are
documented separately. Never infer a provider connection or quota from detection.

macOS and Linux source setup supports the CLI and project instruction
workflows. Desktop packages focus on opening the local workspace; the bundled
GUI does not install native workers or globally configure MCP/hooks. For those
operations use the source checkout. The core supports Python 3.8+, but Python
3.11+ is recommended for the GUI's safe inspection of existing Codex TOML.
When the configuration cannot be verified, the UI leaves it alone.

Native packaging and provider support are separate release checks. An ad-hoc
signed or unsigned Mac package is not notarized. Do not lower operating-system
security to open an unverified download. Build from reviewed source or choose
an independently verified published package when available.

## Privacy and rollback

Setup is restricted to the local workspace. It does not open a model
conversation, attach account credentials to tasks, install a CLI, or write
global config unless the owner explicitly approves the applicable integration.
Detection may inspect local file existence and the installed provider's
configuration to avoid overwriting manual entries; configuration contents
are not returned to the dashboard. The usage helper returns only window
duration, remaining/used percentage, reset and observation time to the local
UI, and does not forward account identifiers or keys. Account-usage requests
are performed by the provider CLI, not a second embedded login flow.
