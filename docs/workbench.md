# Local workbench

The overview inbox links the recorded reason directly to its task or attempt. An expired lease is not a stopped process. A task in review is awaiting verification, not approval to execute: there is no persisted approval queue in this version. Running workers with a recorded stale heartbeat are listed separately from expired leases.

Mission progress counts distinct tasks with passing evidence for the latest attempt and its exact checkpoint SHA. An ordinary board task marked Done does not count. Historical checks remain inspectable but never unlock a dependency after its proof becomes stale.

The task board stores due dates, priorities, owners, review status and comma-separated tags (up to eight). Search includes tags. Drag, status edits and drawer changes carry the last observed revision. If another actor has changed the record, the dashboard returns a conflict and refreshes instead of overwriting it. Atomic worker claims are separate from manually assigning an owner.

Under Agents, search, filter and group the ledger by workstream. Archive and restore affect visibility, not worker processes. Export writes the current page (up to 100 metadata records). The portable identity is a provider and a random record key, not a local database ID or provider login. Import validates the whole bundle before writing, skips duplicate identities, and does not change existing records. Imports are historical: they cannot open a worker session. Project paths, local project associations, provider session IDs, prompts, output, transcripts and credentials are not export fields. Workstream labels are user-supplied; review them before sharing.

Maintenance: the additive workbench migration runs once on first connection. Run `python3 -m unittest discover -s tests -p test_workbench.py -v` for storage and consistency checks. With Playwright and its Chromium and WebKit already installed, `node tests/workbench_browser/run.cjs` creates a synthetic SQLite database and temporary loopback server and saves screenshots to the printed temporary directory. It does not read the normal Agent HQ database or call a model.
