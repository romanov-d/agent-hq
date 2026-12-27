# Optional VM runtime preflight (#49)

**Status: BLOCKED for actual VM-backed execution.** This module implements a
strict, reviewed VM intent, independently observed committed-source snapshot
and optional local image content verification, and fail-closed capability and
review gates. It does not implement a hypervisor adapter, boot a guest, create
or stop an instance, execute code inside a guest or delete a VM. There is no
claimed filesystem/process/network isolation, actual CPU/RAM/disk enforcement,
cleanup result, guest proof, VM identity or execution readiness.

## Actual host observation (25 December 2026)

Read-only `agenthq.vm_runtime.capabilities()` on the available Mac reported
Darwin arm64. macOS version observed separately was 27.0 (`sw_vers`). The system
Virtualization.framework directory is present; Hypervisor.framework and the
Swift launcher are also present. The fixed `sysctl kern.hv_support` requested
kernel metadata but was denied (`Operation not permitted`), so support is
**unknown**, not known unsupported. No Tart, Lima, or QEMU executable was found
in the fixed system search locations. Docker Desktop is present, but that is
not evidence of an available dedicated VM adapter; Docker/container execution
is separately scoped. No authorized synthetic boot image or guest is present
in this task. No user VM configuration, registry, disks, VM names, credentials
or guest files were accessed; no `list`/status command, VM launch, download or
provider/network call was made.

`capabilities()` checks fixed system install-path CLI name presence and local
framework/architecture/kernel metadata. It executes **only** the fixed,
2-second Apple kernel metadata query on Darwin, not the detected binaries. A
binary/framework presence, or even a kernel hypervisor-support response, is
not boot success, provider entitlement, guest availability, sandbox policy or
permission to launch. On every platform `adapter_implemented`,
`actual_launch_verified`, `isolation_verified`, and `network_none_verified`
are false until a real adapter is implemented and independently tested.

## Local intent

An explicit trusted caller supplies the registered project scope token, exact
snapshot path, an optional **explicitly selected local image file** and two
existing controlled, separate host directories. No path is discovered by
scanning the user's filesystem or received from an unverified VM worker.

```python
from agenthq import vm_runtime

request = {
    "schema": 1,
    "project_id": selected_project_id,
    "commit_sha": full_exact_git_commit,
    "snapshot_manifest_digest": independently_verified_B_manifest_digest,
    "provider": "apple-vz",  # or tart, lima, qemu; metadata only
    "image_digest": "sha256:" + independently_pinned_image_sha256,
    "image_format": "raw-file",  # or qcow2-file; declared only
    "limits": {
        "vcpus": 2, "memory_mib": 2048, "disk_mib": 8192,
        "deadline_seconds": 120, "max_proof_bytes": 65536,
    },
    "network": "none", "host_mounts": [], "secrets": [], "clipboard": False,
    "destroy_policy": "always-owned-instance",
}
intent = vm_runtime.prepare(conn, request, scope_token=current_registration_token,
                            snapshot_archive=approved_source_archive,
                            image_path=approved_local_image_file_or_none,
                            disposable_root=owned_empty_job_root,
                            proof_root=owned_separate_proof_root)

# Review the complete exact plan in trusted local context; don't use the digest
# as a substitute for operator permission. No action is created by prepare().
plan = intent.plan
review_digest = intent.plan_digest
intent.status  # blocked, with observed-vs-unobserved distinctions

# Even with explicit review, this version cannot boot an unimplemented adapter.
result = intent.attempt(conn, review_digest, allow_execute=True)
assert result["state"] == "blocked" and not result["executed"]
```

The closed request schema excludes any extra field, arbitrary executable or
shell argv, external image URLs/tags, broad host mounts, secrets, clipboard,
network alternatives and retention policy that leaves a guest running. CPU
1–16 vCPUs, memory 512–32768 MiB, disk 1024–131072 MiB, deadline 1–3600 s and
proof 1–16 MiB are bounded integer **proposed limits**, not measured capacity
or enforcement. No guest networking is proposed (`none`), but not claimed
verified. The image pin is lowercase SHA-256, not a mutable provider name. B's
actual independently verified source snapshot must have that same declared
image digest and exact registered scope/commit/native Git tree. Its declaration
is not an image observation. The optional local image file is separately hashed
as a bounded regular non-linked local file, checked before/after read, size no
larger than 16 GiB and the declared disk byte limit. A stream budget of 30 s is
checked during reads; this is **not** a hard OS I/O deadline on an unavailable
mount. A missing path is never auto-discovered or downloaded. A matching file
hash records content identity only; image format, boot configuration, virtual
disk size, attestation, artifact origin, hidden guest credentials and OS
bootability are not verified. The tiny image fixture in the tests is
intentionally nonbootable.

The exact plan binds current scope hash (not raw registration token), project
root identity, exact B manifest digest/tree, snapshot and image file identity
and observed image hash, both separate directory identities and path boundaries,
generated `planned_instance_id`, closed capability/limits and lifecycle
contract, current host metadata. The digest covers all of those. The random
planned ID is only an intent label under the selected roots; it is **not** a
provider resource ID, created directory, lease, or assertion of ownership.
Both intended target locations must not already exist. Caller receives a copy
of the plan; state stays private. The plan includes private path identities,
so keep it in trusted service rather than public exports/UI traces. The returned
blocked status contains no file paths, raw token, raw image contents, credentials
or fabricated resource identity. Revise any changed plan and get new review;
`attempt` re-observes live source/image/root/capability identity from trusted
inputs, not from a submitted plan. It never uses a stale digest or a metadata
presence result as permission. A failed gate returns an explicit reason;
without explicit execution review the result is also blocked. It does not
consume a signed approval/budget reservation or take a queue claim because no
actual effect is supported. A future adapter must bind the full VM plan to a
new signed approved capability (current local Codex approval does not grant
VM execution) and the existing exact job/lease/admission gates.

## Required lifecycle before a VM executor can be enabled

The following is an explicit reviewed policy/acceptance contract, **not an
implemented runtime**. The preflight records policy and rejects overlapping
source, proof, image and disposable roots, linked files, root alias identities,
changed source/image/roots or occupied generated targets. It never creates or
deletes the target. An actual future adapter must satisfy all of the below on a
preexisting specifically authorized disposable fixture guest/image:

1. Authenticate a supported native provider, image boot configuration, resource
   and network isolation features. Verify real image digest and all companion
   boot metadata; no mutable provider tag/host image name or inherited config.
   Refuse unsupported OS/arch/provider/limits, default networking, uncontrolled
   shell/VM options, host mounts, shared clipboard/USB, agent forwarding,
   credentials, arbitrary host integration or hidden fallback to native runner.
2. Reserve exactly one fresh VM/clone from immutable base with per-job storage,
   CPU/RAM/disk/time limits. Obtain **actual** opaque provider identity and a
   durable owner binding (job/attempt/generation/plan digest). Validate the
   exact owner on every operation. A name/prefix alone never authorizes
   `delete`, no selection from personal VM listings, and no existing VM reuse.
3. Transfer committed B snapshot into disposable guest using a narrowly
   approved mechanism without a shared host mount. Verify actual guest source
   bytes, controlling commands, resource settings and network disabled; test
   negative host path/network/credential access and resource/deadline limits
   without touching personal or production data. Any missing coverage is
   unknown, not pass. Use reviewed local acceptance tests only, no API spend.
4. Observe actual exit/cancel/timeout/failure. Stop and destroy the exact owned
   per-job VM/clone in every terminal path, leaving base immutable. A crash or
   uncertain cleanup quarantines that owner binding; never auto-reuse or claim
   deletion from a timeout. No generic fleet cleanup or deletion by path.
5. Retain only bounded, validated/redacted proof artifacts on the separate host
   proof root. Use digest/source/job/runtime/limits provenance; no raw guest
   secrets or broad disk copy. A retained proof file is not a shared mount.
   Prove the guest/clone no longer exists while independent proof survives; do
   not fabricate a `destroyed` flag or proof receipt if cleanup isn't observed.

`attempt()` intentionally has no bootstrap, execution, lifecycle or deletion
fallback. `vm_allocated=false`, `actual_vm_identity=null`, `destroyed=null`,
`proof_retained=false`, `network_none_enforced=false` and
`resource_limits_enforced=false` are the truthful outcomes for this foundation.
No runtime proof or task verified status follows from reviewing this intention.

## Verification

`PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p test_vm_runtime.py -v`
uses actual temporary Git/SQLite/snapshot fixtures and a tiny nonbootable byte
file, with no network/provider calls, no installed tools executed other than
local Git/kernel metadata, no guest or fake runtime. It checks matching
source/tree/hash, image contents and pin, strict limits/unknown fields,
unsupported access, no implicit approval, image/source/repository change,
symlink/hardlink/overlapping roots, collision preservation, separate proof
root and stale review. A clearly labeled mocked tool-presence observation is
only a negative test that presence cannot turn into execution verification.
Real VM boot, isolation, resource enforcement, cancellation/destroy and
retained proof remain BLOCKED pending an available approved fixture runtime
and actual adapter/evidence.
