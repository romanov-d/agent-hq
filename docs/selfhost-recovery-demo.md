# Local recovery drill

Run this from a clean reviewed Git checkout using Python/Git/OpenSSL already
installed. The drill creates a synthetic Git repository, a new owner-only
SQLite workspace, and locally generated one-day test TLS credentials. It never
opens the normal workspace, launches an agent or installs dependencies.

```sh
python3 -I -B demo/selfhost_recovery_demo.py \
  --out /absolute/private/new-recovery-proof --allow-local-fixture
```

Optional actual visual checks (locally installed Chromium via Playwright):

```sh
python3 -I -B demo/selfhost_recovery_demo.py \
  --out /absolute/private/new-recovery-proof-with-screens --allow-local-fixture \
  --playwright-module /absolute/local/node_modules/playwright \
  --browser-cache /absolute/local/ms-playwright
```

No existing output is overwritten; choose an empty new path outside the source.
A disposable local service starts with its actual CLI entry point, registers
real dashboard task/Journal/mission changes, stops and starts again against the
same database. Separate verified TLS owner service and read-only mobile service
are exercised with a real one-time pairing; physical-device installation and
external network are not involved. A committed synthetic lease (not a running
process), scoped team authority and active paired device remain at snapshot.
The existing `selfhost backup`, `verify` and `restore --allow-restore` CLI
commands create and verify the SQLite archive and restore into a fresh path.
The original workspace and archive hashes are checked, mission lease becomes
interrupted, prior team and mobile credentials are quarantined. The checkpoint
SHA and journal remain. Fresh owner authority reads only the restored workspace;
the restore still requires operator review, with no automatic worker/process
activation. All owned services stop; synthetic DBs and TLS keys are removed with
the drill's temporary directory. Each actual browser view is confined to its
one local origin and uses only the ephemeral certificate's exact SPKI pin.

The retained `receipt.json` records exact source and fixture Git SHAs, observed
local routes, service lifecycle, archive hash/size, elapsed backup/restore time,
quarantine metadata and screenshot hashes if requested. No credentials, cookie,
private paths, raw DB or TLS key are retained. The receipt is written only on
observed success and does not change `selfhost readiness`'s conservative runtime
flags. A failing command produces a nonzero exit; do not treat a partial output
folder as successful evidence.

See [self-hosting](self-hosting.md), [private access](private-access.md) and
[mobile status](mobile-http.md). External encrypted destination and recovery,
Docker, Linux/other host, real mobile PWA, remote workers, live provider auth
and SSO remain independent gates. Restic/Litestream are possible optional
reviewed external backup adapters, not installed or used here. Restoring a raw
replicated live SQLite file never replaces HQ's semantic authority quarantine.
