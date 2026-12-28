# Local usage limits

The sidebar reports the percentage **remaining** (100 minus reported usage) for each available account window. Click the card for local reset times and the last observation. These numbers apply across projects. The dashboard checks for local updates every minute while visible. Samples older than 15 minutes are marked stale. Expired windows disappear.

## Connect from the sidebar

On first launch the dashboard checks for Codex and Claude executables or their local configuration and session directories. Choose **Connect Codex & Claude limits** under the usage card to enable both. When only one is detected, the button names that provider. Click the card to connect or disconnect each provider separately. No API key or terminal command is required.

Detection does not read session messages or change settings. The choice is saved for this OS user across projects in `~/.agent-hq/limit-connections.json`. This file can contain the previous Claude status line command for restoration. Keep it private. Usage can remain blank until the provider reports fresh data. The dashboard rechecks for new installations every minute while visible.

For managed launches, the optional environment variables `AGENTHQ_CODEX_LIMITS=1` and `AGENTHQ_CLAUDE_LIMITS=1` still enable reading local snapshots. They do not install a status line. Remove the corresponding variable to manage that connection in the dashboard.

## Codex

When usage is enabled, Agent HQ first requests the installed Codex app-server's official `account/rateLimits/read` account snapshot. Requests are limited to once per minute, have a bounded timeout, and use only the CLI's existing account context. This does not start a conversation, send prompts, request login or forward API keys. Only window duration, used percentage, reset and observation time are kept. If the read is unavailable or incomplete, Agent HQ uses the last known account snapshot and local event fallback. The sidebar ring represents the tighter current window: green at 50% or above, amber at 20–49%, red below 20%. Missing and entirely stale readings use a neutral outline. Stale values show an asterisk and their original observation time. No value is presented as current when it is stale.

For the local fallback, Agent HQ looks for Codex token-count events in the last MiB of up to six recently modified session files under `$CODEX_HOME/sessions` (default `~/.codex/sessions`) in the last three UTC date folders. It returns window durations, percentages and timestamps to the local UI. No messages or credentials are returned. This local event format may change, and the latest snapshot may reflect a previous account after a switch. If an event falls outside the scan window the tile can be empty.

## Claude Code

[Claude Code statusLine](https://code.claude.com/docs/en/statusline) can supply five-hour and seven-day usage when available on the current account. Connecting installs a local helper in `~/.agent-hq` and updates `statusLine` in Claude’s user settings (`CLAUDE_CONFIG_DIR` or `~/.claude`). Start a new Claude session to see updated usage. The helper stores only percentages and reset times in `~/.agent-hq/claude-limits.json`. If you already have a command, the helper passes the original input to it so it can keep displaying its own output.

Disconnecting restores the previous status line if it has not been edited since connection. Existing unrelated settings are preserved. Invalid settings files are left untouched. If an integration was installed manually, disconnecting stops Agent HQ from reading the snapshot but leaves the manual command in place.
