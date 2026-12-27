# Exact committed-source snapshots (#47)

This is the bounded offline source snapshot component for a future remote job. It is not a full machine image, build system, job scheduler, approval service, network copy, sandbox, dependency installer or provider action. It adds no CLI/server routes or database tables. Use only a repository that the operator intentionally selected and reviewed for export. The archive contains its **committed source bytes**, so it must remain private and the caller must authorize any later transfer. A credential-pattern filter is conservative, not proof that source is safe to disclose.

## Local producer and remote consumer contract (Python API)

```python
from agenthq.workspace_snapshot import create_snapshot, verify_for_project, verify_snapshot, materialize_snapshot

# conn is the existing local HQ connection to an explicitly registered project.
# Full commit and project scope token come from the trusted selected record.
# These example paths are new absolute paths under a canonical existing parent.
manifest = create_snapshot(conn, project_id, scope_token, commit_sha,
                           "/tmp/private-job/source.zip", image_digest=None)
assert manifest["commit_sha"] == commit_sha
assert manifest["scope_token"] == scope_token
verified = verify_for_project(conn, project_id, scope_token,
                              "/tmp/private-job/source.zip",
                              expected_digest=manifest["manifest_digest"],
                              expected_commit_sha=commit_sha)
# Persist the verified digest / scope / commit / tree in the trusted job record.
# A remote worker must receive its expected values through that separately
# authenticated, authorized job transport, never learn them from the archive.
checked = verify_snapshot(archive_path, expected_digest=trusted_digest,
                          expected_scope_token=trusted_scope,
                          expected_commit_sha=trusted_commit)
receipt = materialize_snapshot(archive_path, new_private_destination,
                               expected_digest=trusted_digest,
                               expected_scope_token=trusted_scope,
                               expected_commit_sha=trusted_commit)
assert receipt["source_tree_verified"] is True
assert receipt["environment_reproduced"] is False
```

The producer must start without an open caller-owned SQLite transaction. Scope is checked against the selected current registration, and checked again inside a short `BEGIN IMMEDIATE` right before publication to fence a delete/rebind. `verify_for_project` checks current identity before and after verification; the consumer still must atomically bind verified evidence to its own job and check permissions at dispatch. A scope token is identity, not a credential. An archive cannot grant access, or provide its own trustworthy expected digest. Restore/revocation/approval generations are the caller's separate job/identity policy. Errors raise `SnapshotError` (a `ValueError`), or the existing project-scope `Conflict`/Git proof cancellation error. A failed operation must not enqueue execution.

## Format, admission and exact evidence

- Schema `agenthq.workspace-snapshot/v1`. Digest=`sha256(canonical JSON of the manifest without manifest_digest)`, sorted keys, compact UTF-8, strict no duplicates/nonfinite values. This binds project ID/scope token, full commit SHA, Git tree object ID and SHA-1/SHA-256 object format, sorted relative path+mode+Git blob ID+byte count+SHA-256 entries, total bytes, pin-file digests, observed toolchain metadata, optional image pin and its state. No absolute host paths, Git history, commit author/message, environment values, runtime logs, repository remote credentials or host process data in the manifest.
- Producer resolves the requested commit and tree using bounded local Git metadata/raw object operations only. The selected worktree must be clean against its actual HEAD, even when exporting a historical commit. Compare stage-zero index and raw bytes/mode of tracked regular files to Git blob IDs with descriptor-relative, no-follow reads. Check no untracked nonempty entries **including ignored ones**; do not read untracked files. Git `status`, checkout, filters, smudge/clean, repo hooks and package scripts are not invoked. A checkout with CRLF/filter/sparse transformations or expected ignored build dependencies may be refused: use a clean, intentionally selected isolated checkout, do not delete user files. Reject changed mode/content/index, stale scope/registration, Git symlink/gitlink/nonregular object, hard-linked working file, traversal, case/Unicode aliases and nonportable paths. Source paths and flags are constrained and no missing objects are fetched. Snapshot is explicit commit content, not a snapshot of unsaved changes.
- Refuse rather than silently omit any tracked sensitive/nonportable path (e.g. `.env*`, credential-like paths, archive/database/key files, `node_modules`, private state folders) or recognized credential pattern in raw exported blob bytes. False positives possible; never copy a suspect tree to make the check pass. This does not detect every secret, encoded private material or customer data. A human must review intended source transport. Never include a real user database or authentication files as “environment.”
- Stable ZIP_STORED container: `manifest.json` then `files/<relative path>` in exact manifest order. No compression/encrypted entry, symlink, extra entry, duplicate, data descriptor, path traversal, comments, ZIP64 or appended data. One bounded regular archive file (no symlink/hardlink), strict manifest and archive metadata, verify ZIP CRC, SHA-256, native Git blob hashes and reconstructed Git tree digest from bytes. Bounds: 1024 files, 4 MiB/file, 64 MiB total source, 1 MiB manifest, 2 MiB central directory, capped archive size, 120s local Git/worktree budget. Empty root tree is representable; Git empty subtrees that cannot be represented by the leaf-only format fail closed. Producer self-verifies a private temporary file before publication; writes fresh archive with exclusive atomic hard-link publication under held canonical parent descriptor, never overwrites. The destination must be outside source checkout. File is fsync'd before publication; caller may reverify presence after crash/restart rather than assume durability.
- Consumer checks the complete archive against expected values *before* opening a new destination directory. Creates a fresh private (0700) root, descriptor-relative no-follow subdirectories and exclusive regular files with original 0644/0755 mode, never executes them. Recheck all emitted file hashes/modes and exact directory layout; no Git history or repository config. `source_tree_verified=true` means source bytes/modes produced the exact manifest tree at verification time. An unexpected concurrent mutation prevents receipt, and cleanup only attempts to remove the exact created regular files/empty owned directories; unrelated contents remain untouched. Existing destination is rejected, not removed. There is no isolation against a malicious same-UID process modifying a workspace later; runtime sandbox/auth must enforce that independently (#48–52).

Git commit SHA/tree mapping is observed by the producer at creation and anchored to the trusted manifest digest. Consumer recomputes the whole Git object tree from file blobs but cannot independently reconstruct or attest the commit object, ancestry, author or signature without history (intentionally not included). It verifies content and trust binding, not repository ownership or publisher authenticity. Optional image pin accepts only `sha256:<64 lowercase hex>` and records `declared_not_observed`, or `null`/`not_declared`. No image is pulled, built, inspected, authenticated or launched. `pin_files` lists bounded observed committed dependency-lock/runtime/container recipe/document metadata and hashes; it never parses lockfile claims as proof of resolved deps or actual installed runtimes. `toolchain` observes Git version, Python version/implementation, platform and architecture on the producer. Consumer separately observes those fields; `observed_toolchain_match` compares *only* those fields or is null if Git unavailable. Every receipt keeps `image_verified=false`, `environment_reproduced=false`, `execution_verified=false`: no implication that a build/test or other runtime can be reproduced without independent evidence.

## Isolated acceptance

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p test_workspace_snapshot.py -v
```

Tests create disposable Git/SQLite fixtures and one independent source-only materialized directory. Its actual `git init` / `git add` / `git write-tree` must match original Git tree; a repeated snapshot produces the same digest and ZIP bytes. A historical commit exports pinned objects rather than current files. SHA-256 repository check is conditional on local Git support. Negative fixtures exercise dirty staged/unstaged changes, ignored/untracked paths, no Git clean-filter execution, private paths/content, symlink/Gitlink, unsafe/colliding paths, size caps, corrupted/traversal/duplicate/symlink/compressed ZIPs, edited tree digest, wrong/stale commit/digest/scope, same-ID registration replacement and rebind during publication, existing paths and unexpected materialization entry. No customer data, network requests, installed dependency changes, model/provider calls, builds or actual remote services participate. Cross-host reproducibility of complete runtime remains **unverified** until separately executed and evidenced on a provisioned authorized worker with pinned environment (#45/#48–50).

### Guard a native runner-owned Git checkout

When a trusted dispatcher already created a native, separately authorized **owned** worktree, it can also prove that its actual checkout matches the reviewed source snapshot before process spawn:

```python
from agenthq.workspace_snapshot import verify_checkout

checkout_receipt = verify_checkout(owned_worktree, checked,
    expected_digest=trusted_digest,
    expected_scope_token=trusted_scope,
    expected_commit_sha=trusted_commit,
    expected_root_identity=(recorded_st_dev, recorded_st_ino))
```

This path validates the canonical reviewed manifest again and matches native Git HEAD, object format, index/tree, each raw regular file's Git blob and SHA-256, size and executable bit, and absence of untracked entries. The optional identity must be the previously trusted owned root's filesystem identity, not supplied by an untrusted request. No checkout or process execution occurs, and a later same-UID modification remains outside this point-in-time check. Native worktree ownership, lease, exact policy/approval, snapshot file verification, restricted environment and runtime guard are still mandatory separately. The regression creates a real synthetic detached worktree, verifies it, Then denies stale identity, same-size content mutation, untracked entries, and a forged SHA-256 in a self-rehashed manifest even when the Git tree is unchanged. No raw secrets in the manifest or credential-shaped filenames are permitted by the known-pattern filter.

Integrated CLI: `bin/agent-hq snapshot --scope-token TOKEN --commit SHA create --project-id ID --out /absolute/new.zip`; record exact `manifest_digest`. `verify --archive ... --expected-digest DIGEST` and `materialize --archive ... --expected-digest DIGEST --out /absolute/new-dir --allow-materialize` are offline commands. No provider, package installs or image execution.
