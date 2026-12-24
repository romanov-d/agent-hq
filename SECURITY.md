# Security

Run Agent HQ on a trusted local machine. The dashboard is designed for loopback, not a publicly exposed service. Keep the SQLite file private and back it up before migration. Do not store API keys or personal data in tasks or journal entries.

Mission runners isolate working files by Git worktree; they are not virtual machines. The operator must explicitly authorize the Codex launch and, separately, running acceptance checks against project code. Only run code and repositories you trust. Git checkpoints remain local; they are never pushed or merged into the primary branch by Agent HQ. Inspect changes and retained worktrees before publishing. A verified status is evidence that the specified checks ran on a particular commit, not a security guarantee.

Crash Lab is for trusted local repositories, manifests, smoke scripts and consumer adapters. Materializing exact Git blobs in a temporary directory, using a reduced environment and bounding execution are **not an OS sandbox**: the Python code can still read or write host files and access the network with the operator's permissions. Do not execute untrusted repository code or manifests, particularly in CI environments holding credentials. Review the pinned revisions and checks before explicitly authorizing `--allow-execute`. A passing matrix or checksum is not a security guarantee or authorization to deploy.

Keep credentials, tokens and personal or customer data out of case inputs, expected values, actual outputs and smoke scripts. Crash Lab includes case values and parsed adapter output in JSON and HTML reports; do not publish a report containing private data. Inspect and redact any report you are authorized to share.

Review local hooks and MCP tools before enabling them. To report a security issue, use GitHub's private security reporting feature if available, or open a minimal issue without secrets or exploit details to request a private contact.
