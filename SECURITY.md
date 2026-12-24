# Security

Run Agent HQ on a trusted local machine. The dashboard is designed for loopback, not a publicly exposed service. Keep the SQLite file private and back it up before migration. Do not store API keys or personal data in tasks or journal entries.

Mission runners isolate working files by Git worktree; they are not virtual machines. The operator must explicitly authorize the Codex launch and, separately, running acceptance checks against project code. Only run code and repositories you trust. Git checkpoints remain local; they are never pushed or merged into the primary branch by Agent HQ. Inspect changes and retained worktrees before publishing. A verified status is evidence that the specified checks ran on a particular commit, not a security guarantee.

Review local hooks and MCP tools before enabling them. To report a security issue, use GitHub's private security reporting feature if available, or open a minimal issue without secrets or exploit details to request a private contact.
