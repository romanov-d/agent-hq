# Self-hosting: private workspace backup, restore and release packaging

This is the foundation for owner-operated installs (roadmap #53). The ordinary
dashboard still binds to IPv4 loopback on port 7788 and is **not** an
authenticated internet service. The optional isolated container has NO network
and NO published port. The separate private-access service is a loopback TLS
metadata API, not a public multi-tenant web app. Never publish the legacy
dashboard, attach a Docker socket, host root or a reverse proxy to it.

## Requirements and status

- A reviewed Agent HQ checkout, Python 3.8+ on macOS/Linux, and an owner-controlled
  directory for private data. SQLite is the local source of truth.
- Optional Docker Compose packaging is a local, non-root, metadata-only
  deployment foundation. It does not install Git, provider CLIs, scanners,
  models, third-party tools or production credentials. Those dependencies and
  real execution have independent approval and readiness gates.
- Compose configuration was parsed using Docker Compose v5.0.1. The Docker
  daemon was unavailable on the test host; **container build/start, upgrade,
  mounted-volume behavior and healthcheck are not runtime-verified yet**. No
  image download/build/container start was attempted. Native backup validation
  used only disposable databases and synthetic attempts. All 15 focused tests
  passed with queue, approval and private-auth modules present. Standalone
  backup tests also ran on Python 3.12 and the host interpreter; Python 3.8
  syntax was checked, not executed on a 3.8 interpreter.

## Private archive boundaries

A backup is one new directory (0700), containing a snapshot
`workspace.sqlite3` (0600) and `manifest.json` (0600). The manifest records a
format version, SQLite application schema marker, UTC creation time, byte count
and SHA-256 of the completed database. It contains no source path or access key.
SQLite's online backup API includes committed WAL data, not uncommitted changes.
The archive is standalone (no WAL/SHM sidecars); its integrity and foreign-key
relationships are checked. Always use trusted private archives: the digest
detects corruption, NOT a malicious party that can rewrite both files. Do not
open arbitrary external SQLite files, add extension code, or treat a backup as
an authenticated package.

The full database may contain private task bodies, stored paths, historical
observations, project registrations and other operational metadata. It is not
a redacted export. Keep it access-restricted; encrypt off-host copies with a
separately managed encryption key. The archive intentionally does not collect
Git worktrees/repositories, generated files, environment files, model/SSH/API
credentials, OS keychain, TLS certificates, auth database or separate policy
signing key. Review and back up those independently using owner-approved
procedures. Losing the host without an external copy is NOT a backup strategy.

## Native backup and restore, without a running container

Use an absolute, explicitly chosen existing workspace DB and an absolute,
nonexisting archive directory in a private, trusted parent:

```sh
# Substitute your own paths; never run examples blindly against real data.
cd /absolute/reviewed/agent-hq
umask 077
DB=/absolute/private/agent-hq/workspace.sqlite3
BUNDLE=/absolute/private/archive/hq-2026-12-25
python3 -c 'from agenthq.selfhost_backup import create_backup; import sys; print(create_backup(sys.argv[1], sys.argv[2]))' "$DB" "$BUNDLE"
python3 -c 'from agenthq.selfhost_backup import inspect_backup; import sys; print(inspect_backup(sys.argv[1]))' "$BUNDLE"
```

The Python API above is the stable packaging interface. A release can provide
an equivalent CLI wrapper; the explicit paths and behavior are the same.
A backup can be taken while SQLite is active. For a release/rollback
checkpoint, stop the relevant owner-controlled services and workers first so
the retained archive is a deliberate consistent cutover point. Never copy just
a live database file with a file manager; doing so may omit committed WAL pages.
Reject incomplete archives, unexpected sidecars, links, nonprivate archive
directories and unsupported schema versions. A failed operation does not
replace an existing archive.

Restore into a **new directory**, never onto a live path:

```sh
RESTORE=/absolute/private/restore-hq-2026-12-25
python3 -c 'from agenthq.selfhost_backup import restore_backup; import sys; print(restore_backup(sys.argv[1], sys.argv[2]))' "$BUNDLE" "$RESTORE"
```

The verified copied bytes are opened only after size/digest checks. Supported
base schema markers are 1–4 in this build; migrations run against the fresh
copy, with integrity/reference checks again. Existing destination paths,
symlinks and unsupported versions are refused. The original source and archive
remain unchanged. Restore can fail closed if a newer authority module is absent.

Restore is **not service activation**:

1. Previously running mission attempts transition to interrupted; their lease
   credentials are cleared. Exact checkpoint and completed proof records are
   preserved. Incomplete runtime handles are removed rather than manufacturing
   a process exit; historical runtime events remain. Open session ledger entries
   are historical records, not authorization or evidence of live processes.
2. Schedules are restored disabled. If durable queue state is present, the
   matching queue module must quarantine it transactionally: queued/leased
   jobs become cancelled; dispatched or uncertain jobs remain uncertain,
   generations advance and leases are fenced. Do not auto-retry a job that may
   already have produced side effects. Pending plan/recipe/intent records are
   review data, not permission to execute.
3. Runtime approval records in a restored copy are revoked by the matching
   policy module transaction; if that module cannot fence the recorded authority,
   restoration refuses to complete. Re-review precise manifests and use freshly provisioned
   authority after cutover. Policy signing material is separate. This does not
   revoke a worker/process against the old source path: stop that service
   separately and reconcile effects before activating any successor.
4. The restored workspace contains an operator-review marker
   (`selfhost_restore_state=operator-review-required`); the marker is for
   explicit operational handoff, not a substitute for runtime authorization.
   Review registrations and repository paths on the destination host.
   Worktree/checkpoint paths may be missing or point elsewhere; restore did
   not recreate files. Confirm relevant repository/snapshot/proof identity;
   historical success does not prove a new environment.
5. The private TLS service's auth DB is separate and bound to the workspace
   path/device/inode and project identity. Do not copy it with the workspace;
   do not reuse old cookies/credentials or TLS private keys. Provision fresh
   private authority only after review. If switching service ownership, revoke
   the old credential store deliberately after stopping the old service; a
   test restore does not imply revoking the source service.
6. Start the new installation only with its explicit workspace path and
   approved credentials. No automatic change to `AGENTHQ_DB`, daemon
   restart, active symlink, remote worker, provider session or deployment.

### Private-access metadata service (separate #54 scope)

After verifying the corresponding module is present in the integrated build
and completing restore review, use an owner-only directory and a fresh
auth DB and credential output. Supply locally generated/approved TLS
certificate and private key by file path; never pass a signing key or
credential value through command arguments, environment variables, logs or
issue trackers.

```sh
# Existing authorized private directory, reviewed project ID and TLS files.
# These variable values are paths only, never secrets.
AUTH=/absolute/private/new-auth.sqlite3
DB=/absolute/private/restore-hq-2026-12-25/workspace.sqlite3
CREDENTIAL_FILE=/absolute/private/new-one-time-credential
CERT=/absolute/private/loopback-cert.pem
KEY=/absolute/private/loopback-key.pem
python3 -m agenthq.private_access provision --auth-db "$AUTH" --workspace-db "$DB" \
  --project-id 1 --credential-out "$CREDENTIAL_FILE"
python3 -m agenthq.private_server --auth-db "$AUTH" --cert "$CERT" --key "$KEY" --port 7789
```

Pick the real authorized project ID(s), not the example ID. The credential
is written once to the owner-only file; do not print or share it. This server
is intentionally IPv4 loopback only; certificate verification must remain
enabled for the client and the certificate must be valid for its exact local
origin. Do not use blanket certificate trust exceptions. Use
`python3 -m agenthq.private_access revoke --auth-db "$AUTH"` only when
intentionally revoking that access store. A new/authenticated session does
not authorize runtime execution. See the #54 module documentation and
readiness gates for its protocol; do not expose the old dashboard via this or
another unauthenticated service.

## Optional Compose package, no published interface

Review `deployment/Dockerfile` and `deployment/compose.yaml`. The latter
uses `network_mode: none`, no `ports`, no host mounts, no provider credentials,
`pull_policy: never`, UID/GID 10001, read-only root filesystem, separate
persistent workspace and archive volumes, no added capabilities or
Docker socket, and memory/CPU/PID/tempfs limits. It uses a container-loopback
health probe only. It cannot reach the internet or the host's repository
folders. The old dashboard binds inside the isolated container and cannot be
opened directly from a host browser. Container `exec` is the package smoke/admin
surface; a genuinely shared authenticated host service is a separate project.
This limitation is deliberate; do not "fix" it with `0.0.0.0`, host networking
or port publishing.

To build after an explicit review on an isolated Docker host:

- Select a reviewed, locally available **digest-pinned** Debian-based Python
  image (e.g. approved Python 3.12 slim) already loaded into the isolated
  engine; record its digest and immutable ID. A Docker client alone is
  insufficient. Do not pull images or share host credentials implicitly.
- Build from an allowlisted Git archive of a known commit, not a working
  directory or `COPY .`. The archive below contains only tracked package files
  and reviewed bundled evidence; verify the commit before building.
- Docker `--network=none` restricts build RUN networking, not necessarily
  base-image resolution; ensure the builder itself is offline/no-fetch and
  the reviewed base exists. If unavailable, stop and provision separately.
  Do not claim a successful build unless it actually completed.

```sh
# PLACEHOLDER values; existing verified local image, checked-out reviewed SHA.
BASE_IMAGE='python:3.12-slim@sha256:REPLACE_WITH_REVIEWED_DIGEST'
REVISION=REVIEWED_FULL_COMMIT_SHA
export AGENTHQ_IMAGE="agent-hq-selfhost:$REVISION"
docker image inspect "$BASE_IMAGE" >/dev/null || exit 1
git archive --format=tar "$REVISION" agenthq bin/agent-hq skills hooks .agents \
  docs/examples/jinja-markupsafe docs/examples/toolchain toolchain \
  plugin.json mcp.json LICENSE CONTRIBUTORS.md deployment/Dockerfile |
  docker build --network=none --pull=false -f deployment/Dockerfile \
    --build-arg BASE_IMAGE="$BASE_IMAGE" --build-arg SOURCE_REVISION="$REVISION" \
    -t "$AGENTHQ_IMAGE" -
docker image inspect "$AGENTHQ_IMAGE"
```

Use a previously unused Compose project name (example below), never an
existing user/service deployment. Verify config's security contract first;
do not change network mode, privileges or mounts. For clean installation
create the isolated service from the built local image only after review.

```sh
STUDIO=agenthq-private-test
docker compose -p "$STUDIO" -f deployment/compose.yaml config
docker compose -p "$STUDIO" -f deployment/compose.yaml up -d --no-build --pull never
docker compose -p "$STUDIO" -f deployment/compose.yaml ps
docker compose -p "$STUDIO" -f deployment/compose.yaml exec -T workspace id
docker compose -p "$STUDIO" -f deployment/compose.yaml exec -T workspace python3 -c \
  'import http.client; c=http.client.HTTPConnection("127.0.0.1",7788,timeout=3); c.request("GET","/api/state"); r=c.getresponse(); print(r.status); assert r.status==200; c.close()'
```

New named volumes need UID/GID 10001 ownership. The image pre-creates those
directories; verify permissions if an engine/volume driver behaves
differently. Do not switch to root or chmod world-writable to work around
failure. The container runs only the local metadata dashboard, not a worker.
Its health result is not proof of provider access, runtime policy enforcement
or remote identity.

Back up inside the container to a new name (separate named archive volume),
verify, and copy the private archive to approved encrypted off-host storage
using owner-authorized file tools. Preserve private permissions. An archives
volume on the same host is not an off-host backup:

```sh
docker compose -p "$STUDIO" -f deployment/compose.yaml exec -T workspace \
  python3 -c 'from agenthq.selfhost_backup import create_backup; import sys; print(create_backup(sys.argv[1],sys.argv[2]))' \
  /var/lib/agenthq/workspace.sqlite3 /var/lib/agenthq-archives/cutover-001
docker compose -p "$STUDIO" -f deployment/compose.yaml exec -T workspace \
  python3 -c 'from agenthq.selfhost_backup import inspect_backup; import sys; print(inspect_backup(sys.argv[1]))' \
  /var/lib/agenthq-archives/cutover-001
```

For a disposable rehearsal, `restore_backup` creates a **different**
directory in a private volume (example `/var/lib/agenthq-archives/rehearsal-001`).
It does not modify the Compose service's live DB. Stop only the newly created
project after validation. Do not remove persistent volumes as "cleanup";
retain images/data intentionally, and never run an indiscriminate Docker
prune or `down -v`.

## Upgrades and rollback

1. Record the current reviewed source revision/image ID, database schema,
   workspace location, project registration and authority associations.
   Stop the relevant service/job/worker before the cutover. Make and verify
   the private archive, then retain it off-host before changing anything.
2. Rehearse restore with the candidate version in an entirely fresh
   directory/volume. Verify migration from backup schema, record counts,
   key tasks/journal/current & historical proof links, disabled schedules,
   revoked leases/approval state and blocked/uncertain jobs; authenticate
   with a fresh separate test authority. Never point the candidate at old
   live state first. Check that the old image/checkpoint can restore its
   compatible copy as well.
3. Run focused synthetic unit tests, local browser/health and actual
   owner-authorized operational smoke. For Compose additionally validate
   UID, persistence after restart, no external interface/published port,
   no outbound network, read-only root and capped resources. Missing
   Docker daemon/network/source prerequisites remain blocked, not pass.
4. Only after approval, use the candidate revision with the reviewed
   **new** workspace file and new private credential store. A Compose
   volume/path switch needs an explicit reviewed deployment manifest and
   provisioning; the default manifest does not silently swap live state.
   Keep the original application/image and archived DB.
5. If cutover fails, stop candidate and restore the retained compatible
   archive into another fresh directory with the earlier revision (fresh
   authority again). Do not downgrade an already migrated live DB, overwrite
   either copy or re-enable restored schedules automatically. If users/jobs
   changed candidate data after cutover, reconcile their durable effects and
   data first; rolling back to the old snapshot may otherwise lose subsequent
   work or duplicate side effects. Never resume uncertain jobs blindly.

The tests cover actual local SQLite behavior, schema, integrity, digests,
transaction-owned fencing, and restore safety against disposable data. They
are not a substitute for remote multi-user, OS isolation or disaster recovery
acceptance. Off-host copy policy, real TLS/client validation, hosted service
exposure and Docker runtime acceptance remain explicit prerequisites.

Equivalent reviewed offline CLI: `bin/agent-hq selfhost backup --db /absolute/private/workspace.db --out /absolute/private/new-bundle`, `bin/agent-hq selfhost verify --bundle ...`, `bin/agent-hq selfhost restore --bundle ... --out /absolute/private/new-restore --allow-restore`. No defaults, never overwrites source/live DB. Actual local CLI fixture tested. Docker daemon/live packaging remains separately unverified.

## Deployment readiness and team rollout (P4)

From an exact reviewed checkout, select **one existing workspace DB**. The preflight does not create data, open ports, install tools, read credentials or launch workers. It reports private-storage and SQLite integrity/schema checks, restore-review state, shared provider-catalog PATH presence (no provider executables launched), and optional backup integrity; no filesystem paths or private project data are printed. SQLite may use its normal WAL/SHM companion files inside the private directory. Use trusted local storage. The diagnostic never checks saved provider credentials.

Treat the JSON as a prerequisite report, not a release authorization: `local_ready` means the local host/storage/database prerequisites only, `mode_prerequisites_ready` additionally requires the selected mode and any requested backup integrity check, `blocking_prerequisites` identifies unmet conditions, and `remaining_runtime_checks` lists evidence still to obtain. `mode_runtime_ready`, `network_boundary_verified`, and `agent_execution_verified` deliberately remain false even with all local prerequisites present. A provider binary's presence, adapter support, account/model access and permission to execute are separate states.

```sh
bin/agent-hq selfhost readiness --db /absolute/private/workspace.db --mode solo
bin/agent-hq selfhost readiness --db /absolute/private/workspace.db --mode private --bundle /absolute/private/backup
```

Modes and rollout:

| Mode | Verified boundary | What remains for deployment |
| --- | --- | --- |
| Solo | Trusted local loopback dashboard; Python/Git and private SQLite preflight | Local service smoke; never publish raw port |
| Private | Separate loopback TLS owner metadata service; follow [private-access](private-access.md) | Explicit owner setup and TLS client verification on intended host; SSH tunnel is a transport, not team authentication |
| Team | Local scoped role/permission foundations, see [team-access](team-access.md) | Actual identity/SSO, authenticated ingress, role revocation and tenant isolation acceptance on intended deployment; not ready just because CLI is installed |

On an approved dedicated host, install a reviewed release into a separate directory and initialize a disposable workspace first. **Never use the implicit default workspace during a smoke test.** Explicitly use the same new path in both the preflight and local service. Choose an unused loopback port (17788 below); run the following from the reviewed checkout:

```sh
umask 077
ROOT="$(mktemp -d)"
bin/agent-hq sandbox init --db "$ROOT/workspace.db" --example
bin/agent-hq selfhost readiness --db "$ROOT/workspace.db" --mode solo
AGENTHQ_DB="$ROOT/workspace.db" bin/agent-hq ui --port 17788 --no-open
```

The local owner can check `http://127.0.0.1:17788/` on that host. Confirm the fictional example project, never any actual project data, is shown; stop the server with Ctrl+C. Choose another unused port if already occupied. No worker is launched by this smoke test. For a **trusted single owner** using SSH to their own host, an explicit port-forward could expose only that private loopback to their own client, not a public listener; use the TLS owner metadata API for network-facing functionality and do not treat tunnel access as RBAC. No cloud host, credentials or tunnel is configured by the readiness command. macOS/Xcode/physical iOS signing and testing remain on an authorized Mac worker, not a Linux server; an Xcode CLI path alone is not proof of usable SDK or signing.

For upgrade/rollback: record the exact release SHA and tool versions, stop authorized workers/schedules, create a private committed SQLite backup with `bin/agent-hq selfhost backup --db ... --out ...`, verify it via `selfhost verify --bundle ...`, transfer an encrypted copy to an independently authorized off-host store, restore into a **fresh** path with `selfhost restore --bundle ... --out ... --allow-restore`. Re-run readiness; restored authority remains revoked, fresh review and appropriate credentials are required. No deletion, retention expiry, automatic rollout or external transfer is enabled by these commands. Record backup and restore checks plus restore-review state with the release revision; an integrity-passing archive does not prove it is off-host or satisfy any SLA. Review retention on the independently approved storage backend.

P4 local tests verify the readiness command and actual disposable restore, including rule-draft CAS invalidation and offline billing revoke. A production installation, external storage transfer, actual private remote login, Docker daemon or team ingress remains unverified until separately tested. Do not equate binary presence with agent availability or permissions.


### Access settings on the local dashboard (deployment intent)

Open **Tools → Access → Deployment target**. Choose Solo, Private remote, or
Team. The selection is retained only in the present browser's local preferences
for this workspace identity (not a login, environment, ACL, server-side setting,
or enabled deployment). **Refresh readiness** runs the existing redacted,
read-only self-host diagnostic on the server's currently selected workspace.
The browser cannot supply a database pathname, archive path, credentials, timeout,
or permission and cannot start services or open ports. Selecting a target never
creates a token, changes RBAC, changes network binding, launches an agent,
or installs anything. If the diagnostic is unavailable, readiness is unknown.

The panel differentiates local prerequisites from independent runtime checks,
and shows explicit blockers and unresolved tests. Only PATH detection and the
adapter capability contract are reported for providers; neither detection nor
a native adapter establishes actual authorization, model access, quota or
successful execution. Private TLS/client authentication, team ingress/revocation,
remote restore, and a genuinely authorized provider run require independently
observed acceptance. A passing local prerequisite report is not a deployed
service or an SLA. Use the existing owner CLI (above) to check an explicitly
selected backup bundle, which is not exposed to the browser.

Tests: `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p 'test_mode_readiness.py'`
and `PLAYWRIGHT_MODULE=/path/to/playwright node tests/mode_readiness_browser.cjs`
exercise the exact real dashboard/API on a disposable SQLite file; no external
requests, provider execution, or database writes. Browser matrix covers Chromium
and WebKit at 390px and 1440px, persistence across reload, stale responses,
database permission blockers, and failed diagnostics. Provider PATH detection
uses synthetic sentinel executables that must not run.
