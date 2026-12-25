# Disposable local store

No account or network is needed after obtaining the checkout. Python 3.8+ and Git are the prerequisites for full offline checks. The provider CLI and a configured model account are optional: their absence does not prevent exploring a local ledger. Doctor checks a local MCP handshake, not model authentication. None of these commands installs software or calls a model.

```sh
ROOT="$(mktemp -d)"
bin/agent-hq sandbox init --db "$ROOT/hq.db" --example
AGENTHQ_DB="$ROOT/hq.db" bin/agent-hq doctor
AGENTHQ_DB="$ROOT/hq.db" bin/agent-hq ui
```

Omit `--example` for the real empty state. Use an alternate `ui --port 7799` if another dashboard occupies 7788. Quit the dashboard before resetting. The following commands require absolute paths and refuse to read an unmarked store or overwrite output files. Ordinary personal stores have no sandbox marker. Example data are fictional; use only synthetic data in the sandbox.

```sh
bin/agent-hq sandbox backup  --db "$ROOT/hq.db" --out "$ROOT/private.db"
bin/agent-hq sandbox export  --db "$ROOT/hq.db" --out "$ROOT/counts.json"
bin/agent-hq sandbox restore --db "$ROOT/private.db" --out "$ROOT/restored.db"
bin/agent-hq sandbox reset   --db "$ROOT/hq.db" --confirm RESET-SANDBOX
```

Backup is a **private** full SQLite snapshot, including tasks, free text and stored paths. It is not safe to publish. Restore opens a new path and applies supported migrations without modifying the original. The public-facing export is intentionally not restorable: it contains only project totals and task counts for allowlisted statuses. It cannot include prompts, names, credentials or paths. Restore only locally created backups you trust. Reset removes workspace records; it never deletes repository files.
