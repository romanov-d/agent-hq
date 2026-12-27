# Extension SDK v1 — declarative manifest and permission review

Agent HQ's first extension contract is deliberately **data-only**. You can
validate a developer-supplied local package, see its exact source/artifact
inventory, inspect typed tool signatures, review a subset of its requested
capabilities for one registered project and revoke or inspect that review.
You cannot install, import, invoke or execute extension code from this SDK.
There is no dynamic loader, arbitrary script, interpreter, executable, shell,
network, MCP registration, provider credential or external marketplace route.
`execution_authorized` is always `false`. Actual third-party extension execution
remains blocked pending independently verified P2 runtime isolation and
separately approved runtime mediation. A passing schema, digest match or owner
review is not an OS sandbox, publisher identity verification or a completed
extension result.

## Manifest contract

The manifest is supplied explicitly as a JSON object or bounded UTF-8 bytes.
Strict `agenthq.extension/v1` schema, no extra keys, duplicate members or
floating-point JSON numbers. The `extension_id` is the composed manifest
`id = publisher/name` (lowercase slug; reserved `agenthq` namespace not accepted
for third-party extensions). The version is stable SemVer `x.y.z` with no
leading zeros, prerelease/build tags or automatic range resolution. SDK
`1.0.0` must be within inclusive `compatibility.min_sdk/max_sdk`, of the same
major. New schema/ABI versions fail closed until implemented. The small
`license` allowlist accepts declared common SPDX identifiers; the declaration
is not independent license verification or legal clearance. `provenance`
contains a declared full Git revision and an optional normalized HTTPS source
URL. Nothing follows or fetches that URL and no publisher/source-revision
signature, Git server or external identity is claimed verified. The exact
packaged source and artifact **bytes** are verified locally instead.

Required keys:

```json
{
  "schema": "agenthq.extension/v1",
  "publisher": "example",
  "name": "review-tools",
  "id": "example/review-tools",
  "version": "1.0.0",
  "license": "MIT",
  "provenance": { "source_url": null, "revision": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa" },
  "compatibility": { "min_sdk": "1.0.0", "max_sdk": "1.0.0" },
  "source": { "files": ["actual file descriptors here"], "sha256": "computed digest" },
  "artifacts": { "files": ["actual file descriptors here"], "sha256": "computed digest" },
  "permissions": ["metadata:read"],
  "tools": ["actual typed tool descriptors here"]
}
```

This abbreviated JSON illustrates shape, not an accepted manifest. Both source
and artifacts have nonempty sorted arrays of exact `{path,bytes,sha256}` file
pins, disjoint paths. `inventory_digest(files, group)` computes a domain-
separated SHA-256 over canonical sorted inventory (`group` must be `source` or
`artifacts`). The SDK recomputes both, verifies every listed file's exact SHA-256
and byte length, derives the manifest and bundle digests, and binds the exact
local directory identity separately. `manifest_digest(manifest)` is a
canonical domain-separated manifest hash; it isn't a trusted publisher
signature. An external registry can identify the release by this manifest hash,
but claiming publisher trust requires a separately verified upstream signature
and identity system. Neither is silently inferred from a URL, filename or hash.

The local bundle directory must be an explicit, canonical absolute POSIX path.
It contains exactly the declared source and artifact files (keep the manifest
input outside it unless deliberately listed as a non-self-referential artifact).
Paths use bounded ASCII components; traversal, aliases/case collisions,
symlinks, hardlinks, hidden paths, common credential names/extensions, archives,
nonregular files, unknown/extra files/dirs and owner/group/other write-safety
violations fail closed. Max 64 files total, 4 MiB each, 16 MiB total, 12 path
components, manifest/input/output JSON max 64 KiB. No archive extraction;
verification opens known directory-relative file descriptors with no-follow
flags, checks size/hash and file/directory identities before/after reads and
rechecks every observed identity. It never imports source or reads undeclared
entries. This is bounded inspection of trusted local ownership, not a way to
freeze a malicious host filesystem or replace immutable snapshot/runtime
security. Do not include real credentials, proprietary unrelated files or
sensitive data in extension packages. The name screening is not a full secret
scanner. Source contents (even executable-looking `.py`/`.js`/`.wasm`) are
hashed as inert bytes only; no binary is loaded.

## Typed tool signatures and capabilities

`tool_contracts()` returns a defensive copy of the supported native metadata
operation declarations. Each tool must have exactly:

```python
{
    'name': 'project-counts',  # unique lowercase slug within this manifest
    'operation': 'project.counts',
    **extension_sdk.tool_contracts()['project.counts'],
}
```

The `permissions`, `input_schema` and `output_schema` must equal the host's
fixed operation contract exactly, including closed object shape, all required
fields, typed integers/booleans/enum strings/full SHA formats, max sizes and
`additionalProperties: false`. Tool names and permission declarations must be
unique and sorted. The manifest's permissions are exactly the union of its
tools' permissions (no hidden extra capability).

| Operation | Exactly declared permission | Typed input | Typed candidate output |
|---|---|---|---|
| `project.counts` | `metadata:read` | `{section: tasks\|missions\|attempts}` | `{count: nonnegative integer}` |
| `artifact.inspect` | `artifact:read` | `{sha256: full SHA-256}` of a declared artifact | `{sha256: SHA-256, bytes: bounded integer}` |
| `snapshot.describe` | `snapshot:read` | `{commit_sha: full Git OID}` | `{manifest_sha256: SHA-256, files: bounded integer}` |
| `workflow.inspect` | `workflow:inspect` | `{workflow_sha256: SHA-256}` | `{valid: boolean}` |

These are **typed metadata contracts**, not callable tool implementations. No
operations described by a manifest are run. `validate_invocation` checks only
its typed shape, exact review/project scope and pinned local release bytes;
artifact inputs additionally must name a real declared content hash. For the
snapshot/workflow forms this is shape checking, not evidence that the specified
project resource exists or was inspected. `validate_output` checks candidate
output shape only: it never treats caller-provided output as actual evidence or
successful execution. The inspected `signature_digest` binds each full tool
contract including permissions and input/output signature. Adding a host
operation or new capability requires a new reviewed SDK contract, not an
extension-defined regex, broad file path, shell argv or arbitrary JSON Schema.

## Project-local review and revocation

Use an initialized private local workspace DB and an explicit current project
registration. The following Python API is for trusted operator/coordinator
code; flags are the local owner's explicit decision, not remotely supplied
booleans. It does not expose a server or any new action in the legacy dashboard.

```python
from agenthq import extension_sdk as e
# manifest or raw_manifest is the explicit reviewed local manifest;
# bundle is its exact private local directory, not downloaded or auto-discovered.
inspection = e.inspect_bundle(raw_manifest, bundle)
prepared = e.prepare_review(conn, project_id, scope_token, raw_manifest, bundle,
                             selected_tools=['project-counts'])
# Inspect the actual manifest, provenance, source/artifact digest, tool list,
# compatibility and permissions first; never pipe a digest back from an
# unreviewed agent as approval. Local owner explicitly confirms that exact plan.
reviewed = e.approve(conn, project_id, scope_token, raw_manifest, bundle,
                     selected_tools=['project-counts'],
                     reviewed_digest=prepared['review_digest'], allow_approve=True)

# Validate an inert typed call, no actual project read or dispatch:
result = e.validate_invocation(conn, project_id, scope_token, raw_manifest, bundle,
                               'project-counts', {'section': 'tasks'},
                               expected_revision=reviewed['revision'])
assert result['input_shape_valid'] and not result['executed']
assert result['execution_authorized'] is False
```

`prepare_review` reads a scoped snapshot, never initializes a store or grants
anything; it returns an ephemeral plan with exact current registration and DB
identity, package manifest/source/artifact/bundle digests, private root identity
hash, SDK/version, selected tools, least required permission list and expected
review revision. `approve` recomputes the plan and verifies actual bytes again
inside the same write transaction. Comparing a digest to itself, old revision,
replayed review, changed tool signature/content/version/registration/store or
changed bundle directory cannot create a reviewed pin. Explicit approval of a
new exact review is always required. Within a project registration, a
previously recorded version cannot silently acquire a different manifest hash;
change the package version and review its new bytes. Move the same bytes to a
new local directory only with a fresh review. Version history survives revoke.

`status(conn,pid,scope_token,extension_id)` and
`list_reviews(conn,pid,scope_token,limit=100)` are bounded scoped read-only
metadata projections (recorded reviewed/revoked/stale-store/stale-SDK state,
exact digests/version/revision, selected tool names and permissions, no source
text, absolute root paths or raw scope tokens). A `reviewed` row describes a
recorded human metadata review, **not** freshly verified bundle installation,
current availability or actual execution. Fresh `inspect_bundle` or validated
invocation rechecks the bytes. The SDK never activates a pin automatically or
mints an actual worker/OS capability. Stored records are revalidated on list/status, review/revoke and invocation:
reconstruct the exact original canonical review plan (prior revision is
`revision-1` for reviewed, `revision-2` for revoked), compare its original
review digest, require the retained exact manifest version pin and matching
local audit approval; a later recorded disable cannot be rolled back into a
reviewed state by editing the row. Invocation also derives the exact union of
permissions from the selected tools in the verified manifest. Restore preserves
the original stored identities and approval digest, so revoked records remain
readable without re-authorizing them. Corrupt stored metadata fails closed;
these local consistency checks are not a guarantee against an OS owner who
can replace the entire database and audit history. Review and revoke append typed local
registry audit records in the same commit, using a local OS owner actor (not
remote identity or externally authenticated publisher). Approval is a private
local reviewed digest plus trusted owner decision and ledger CAS, not an
external signer or a substitute for runtime-manifest authorization.

```python
revoked = e.revoke(conn, project_id, scope_token, reviewed['extension_id'],
                   expected_revision=reviewed['revision'], allow_revoke=True)
```

Revocation increments the revision and invalidates subsequent validation;
concurrent validation is serialized with revoke through the same SQLite
transaction lock. There is no process to kill and no effect to roll back.
Validation itself changes no project/registry records; repeated validation is
inert. It cannot grant an executing plugin a token for later use.

### Restore and future integration

Persistence consists only of additive `extension-sdk/1` marker/tables
`extension_sdk_reviews` and `extension_sdk_versions`, created on explicit
approval. Marker/table mismatch or unsupported marker version fails closed.
Keep the local DB private. Fresh-path restore invalidates the inherited store
identity, even with copied review rows. Trusted restore must also invoke
`quarantine_after_restore_in_transaction(conn)` inside its existing write
transaction; it preserves version/pin history, idempotently marks inherited
review records revoked, increments revisions and never executes anything.
Re-review package bytes and new store/project identity before a new metadata
pin; no automatic recovery of authority. The #62 community package catalog is
separate (provenance/license/skills-workflow metadata), not an implicit #61
extension grant. #74 may reuse these inspect/review/revoke/typed DAG metadata
contracts once its own reviewed recipe and permission validation is complete.
Do not register executable third-party packages, activate marketplace tools or
publish a remote endpoint until isolation and actual runtime enforcement are
independently proven.

## Verification

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p test_extension_sdk.py -v
```

Synthetic local files with an intentionally unexecuted interpreter-looking
fixture, real SHA-256 byte hashing, regular-file/inventory/mode/path/link
negative tests, concurrent edits, strict schema/SDK/version/capability/tool
signature checks, typed call and candidate output tests, per-project scope
rebind and copied-DB restore, version reuse denial, explicit review/revoke,
six concurrent replay attempts with one committed audit, atomic rollback on
audit failure and idempotent restore quarantine. No package execution,
installation, remote downloads, provider calls, model credentials, OS isolation
or publisher signature verification is exercised or claimed.
