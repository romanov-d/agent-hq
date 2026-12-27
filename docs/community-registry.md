# Community skills and workflows (#62)

Local reviewed **text-only package registry**, scoped to an explicitly registered repository. This extends the reviewed packaged workflow concept in [Project skills and MCP profiles](project-registry.md) without replacing the bundled registry or minting any extension/MCP/model authorization. No network catalog, external installer, source clone, execution, automatic prompt injection, shell, schedule, executable plugin, archive extraction, secret export, public publishing or vulnerability-feed integration. `active`/`effective` means only a locally selected reviewed **reference**. It does not mean installed, enabled in a provider, verified publisher, granted tool, or executed. The independent extension SDK (#61) and runtime isolation/permissions are separate security boundaries.

## Portable local package

Select one canonical absolute existing directory, not a zip or arbitrary file list. Format `agenthq.community-package/v1`:

```json
{
  "schema": "agenthq.community-package/v1",
  "id": "example-team/review-change",
  "kind": "skill",
  "publisher": "example-team",
  "name": "review-change",
  "version": "1.0.0",
  "license": "MIT",
  "provenance": {"source_url": "https://example.invalid/team/package", "revision": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},
  "compatibility": {"min_hq": "0.6.0", "max_hq_exclusive": "1.0.0"},
  "capabilities": ["metadata:read"],
  "files": [
    {"path": "LICENSE", "bytes": 1, "sha256": "<exact SHA-256 of actual license bytes>"},
    {"path": "SKILL.md", "bytes": 1, "sha256": "<exact SHA-256 of actual skill bytes>"}
  ],
  "manifest_digest": "<SHA-256 of canonical manifest without this field>"
}
```

This is format illustration; placeholders are deliberately not a valid or verified package. `publisher/name/id` use lowercase slugs, stable numeric SemVer (`major.minor.patch` with no leading zero, pre-release or build metadata in this first format), declared HTTPS source URL with no credentials/query/fragment and full Git revision. No source URL is fetched, resolved or trusted; a revision and a digest do not prove ownership or signature. Licensing is declared, common SPDX identifiers admitted (MIT, Apache-2.0, BSD-2/3-Clause, ISC, CC0-1.0, MPL-2.0) with an exact human-reviewable `LICENSE` text file. The registry does not certify the license terms, compliance or authenticity. Claimed signature fields are not supported in this format; inspect states `publisher_verified=false`, `signature_verified=false`, `provenance_status=declared_unverified`. Publisher attestation, authenticated distribution and vulnerability feeds need independent verified integrations and approval; manual scoped revocation supports a local security decision today.

File list must be sorted by path, with exact byte lengths and SHA-256. Canonical serialization is `community_registry.canonical` (sorted keys, compact UTF-8 JSON, no duplicate keys/nonfinite values); `manifest_digest(manifest)` excludes only `manifest_digest` itself. Recompute file hashes from real bytes, then compute manifest digest. Input manifest may be pretty JSON; stored bytes are canonical. Compatibility is inclusive `min_hq`/exclusive `max_hq_exclusive`, checked against the observed installed HQ stable version, not package claim or user-provided override. Unavailable/incompatible host version blocks review and activation, and makes previously selected references **not effective**. Closed, sorted capability declarations use common SDK/registry names `metadata:read`, `artifact:read`, `snapshot:read`, `workflow:inspect`, `workspace:read`, `fixture:write`; they are visible for review and grant nothing. `capabilities_granted=[]` always. No extension authority inferred from common names.

Package directory contains exactly:

- `manifest.json` and UTF-8 `LICENSE` (required).
- `SKILL.md` if `kind=skill`, or `WORKFLOW.json` if `kind=workflow` (exclusive).
- Optional `README.md` and bounded `references/<lowercase-hyphen-name>.md` files.

`SKILL.md` follows an instruction-only subset of the [open Agent Skills standard](https://agentskills.io/specification): simple frontmatter `name`, `description`, optional `license`, then nonempty Markdown body. Names/license must match the package. YAML tags, extension fields, `allowed-tools`, scripts, binary assets, executables and unknown entries are not supported. Text remains untrusted even after review; no Markdown rendered as arbitrary HTML or attached to a model automatically by this module. `WORKFLOW.json` is a data-only description DAG (schema `agenthq.community-workflow/v1`, matching `name`, bounded `steps`; step `{id,kind,description,depends_on,capabilities}`, kinds `checklist`, `review`, `handoff`). Dependencies must exist, unique sorted and acyclic. Step capability declarations must be subset of package declarations. This is not a recipe/command runner, schedule, automation or arbitrary extension network action; no mapping to live executor without a separate reviewed adapter.

Bounds: 16 files, up to 64 KiB each / 256 KiB combined, 32 KiB manifest, 24 DAG steps and 128 package versions per project registration. Open each path component descriptor-relative without following symlinks; reject executable files, hard links and nonregular entries, any unlisted or missing file, path traversal, invalid names/UTF-8, duplicate JSON keys, unknown fields, known credential patterns and file/digest/layout changes. No secret detector can certify arbitrary text; never stage actual secrets/private customer data, and treat references as potentially hostile. Only validated exact source bytes are copied into a bounded local SQLite text record, never installed into `.agents`, application plugins, global skills, provider configs or project Git. File modification after staging cannot alter reviewed bytes or package version.

## Local lifecycle API

`inspect_package(path)` is a read-only explicit local preview; it returns `manifest` and exact `files`, source declarations, compatibility, integrity status and unverified-trust flags. It performs no DB write. The following calls operate on an existing local HQ connection (`conn`) with explicit current project registration ID/token. Token is an identity marker, not a credential. Local labels are not authenticated human identities; external callers still need the trusted access/scope policy and approval layer. No call is a tool permission or publish authorization.

```python
from agenthq import community_registry as community

preview = community.inspect_package(explicit_local_package_directory)
staged = community.stage_package(conn, project_id, scope_token,
    explicit_local_package_directory,
    expected_digest=preview["manifest"]["manifest_digest"], approve=True)
# Human inspects stored text, source, declared license and capability requests.
exact = community.inspect_version(conn, project_id, scope_token,
    staged["ref"], staged["version"])
reviewed = community.review_package(conn, project_id, scope_token,
    exact["ref"], exact["version"], expected_digest=exact["manifest_digest"],
    expected_revision=exact["revision"], reviewer="local-reviewer-label", approve=True)
# Separate activation review; exact CAS of the current selection (including None).
active = community.activate_package(conn, project_id, scope_token,
    reviewed["ref"], reviewed["version"], expected_digest=reviewed["manifest_digest"],
    expected_revision=reviewed["revision"], expected_head_revision=reviewed["head_revision"], approve=True)
assert active["effective"] and active["execution"] == "none" and active["capabilities_granted"] == []
summary = community.list_packages(conn, project_id, scope_token)  # metadata only
```

Each explicit mutation has a local write transaction with project registration scope recheck. Staging requires the previewed exact digest: path substitution or changed bytes cannot silently enter the approved package. Reuse an identical staged version idempotently; if bytes/provenance/capabilities differ, choose a new version. Review is separate from stage and activation, tied to the exact immutable manifest and version revision. Version state `staged`, `reviewed`, or `revoked`; active selection is a separate pointer with revision. A prior active version remains selected while a newer one is being staged/reviewed. Switch to reviewed compatible *newer* version by exact current head CAS; no downgrade, even after deactivate/revoke or restore. Registry checks its local activation history and head version floor for mismatch. `deactivate_package(conn, project_id, scope_token, ref, expected_digest=..., expected_head_revision=..., approve=True)` clears the selection, rotates head, retains history and review. `revoke_package(conn, project_id, scope_token, ref, version, expected_digest=..., expected_revision=..., reason=..., approve=True)` irreversibly marks that exact scoped version revoked and atomically clears it if selected. A manually reported vulnerability/update reason can be recorded; no automatic fetching or claims about vulnerability absence. Reimport of same revoked bytes never unrevokes; use a different higher-reviewed version. `list_history(..., limit=100)` reports recorded local lifecycle events/actor labels, not authenticated audit/signatures.

`list_packages` returns scope, installed version, `packages` (ref/id/name/publisher/version/kind, manifest digest, provenance and license, compatibility/capability declarations, state, revisions, review/revoke metadata, `active`, `effective`, trusted-status flags) and `heads` (ref, revision, active digest/version, highest version). No raw text until explicit `inspect_version`. Every selected row is revalidated against stored manifest/data, state and exact scope. A corrupt/unavailable version, marker, referenced head or project identity fails closed rather than returning a fake active package. Neither method triggers migration on an empty store. `active` may remain selected while `effective=false` after an unsupported HQ version change; re-review a compatible revision, do not claim installed integration.

## Optional detached Ed25519 verification and reviewed local import

The original digest-only registry remains available and does not claim signer trust. For separately reviewed packages, the local coordinator can use `agenthq.community_signatures` to verify a detached Ed25519 signature using an independently selected local public key and explicitly pinned policy. **Never take the trusted key, fingerprint, allowed publisher, revocation status, or approval from the package itself.** A matching key fingerprint proves only possession of the pinned signing key, not a provider's real-world identity or the accuracy of a source URL/license.

An independent signer signs the exact bytes returned by `signing_bytes(manifest,key_id)`: domain separator `AgentHQ/community-package-signature/v1\0` and canonical JSON body from `signature_body(manifest,key_id)`, covering schema, publisher, package kind/id reference, version, manifest digest (which covers the inventory of file hashes), and pinned canonical Ed25519 SPKI SHA-256 key ID. The SDK does not sign or generate publisher keys. The detached envelope is `{"body": <exact body>, "signature": "<128 lowercase hex characters>"}`, supplied outside the package directory. This is a strict protocol, not a claim that existing marketplace/Git signatures conform to it.

The trusted operator supplies an independently verified local regular public key file and exact policy:

```json
{
  "schema":"agenthq.community-publisher-policy/v1",
  "publisher":"example-team",
  "key_id":"<independently pinned SPKI SHA-256 fingerprint>",
  "key_revoked":false,
  "revoked_manifest_digests":[]
}
```

Revoked manifest digests must be unique sorted SHA-256 strings; the supplied revocation list is limited to 256. A revoked key, listed digest, wrong publisher, unknown envelope fields, wrong key, changed file, incorrect signature, stale review or unavailable Ed25519 runtime refuses import. Verification uses the existing bounded local OpenSSL Ed25519 helper with a private temporary directory; no private key or external lookup is used by import.

From the trusted local coordinator (not a browser/worker/model endpoint), with a durable selected workspace connection, explicit project ID/token, reviewed package path, envelope, trusted public key and policy:

1. Call `prepare_signed_import(conn, pid, token, path, envelope, public_key, policy)`. Inspect the complete returned manifest, contents, compatibility and cryptographic verification receipt. The review digest binds this exact scope and workspace DB identity, current package version revision if present, signed envelope and pinned policy. No registry write or activation.
2. After explicitly approving that exact review, call `stage_signed_package(conn, pid, token, path, envelope, public_key, policy, reviewed_digest=review["review_digest"], approve=True)`. It revalidates exact bytes and cryptographic evidence, rechecks scope/review inside the registry write transaction, and stores only the immutable inspected snapshot. It never activates or executes; a previously active matching reference is unchanged.
3. Use the existing explicit local package review/activation APIs as before. `revoke_package` irreversibly revokes the selected version and clears an active pointer if necessary; a locally revoked version cannot be signed-imported again. A separately supplied changed policy rejects subsequent signature verification; if an existing active version is affected, explicitly revoke it through the registry. There is no feed, automatic revocation, or new persistent signer authorization.

The result's `verification.signature_verified` is a point-in-time receipt against the caller's local pin. Normal persisted package metadata retains `publisher_verified=false` and `signature_verified=false` (no current signer verification claimed). History records only a `signed-import-checked` event with the local review digest, not public key material or signature; it is an audit label rather than cryptographic trust persistence. Keep the signature and current independently vetted policy outside this registry for later re-verification. Backup or copy cannot provide current external trust or execution authority.

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p test_community_signatures.py -v
```

These tests use genuine disposable Ed25519 keys to verify import, forgery, wrong-key/publisher/manifest, local policy and package revocation, digest/revision mismatches and project/DB-copy isolation. No third-party publisher was validated.

## Restore quarantine

Lazy additive marker `community-registry/1`, tables `community_package_versions`, `community_package_heads`, `community_package_events`. No global schema-version bump. An official verified-copy restoration must call `quarantine_after_restore_in_transaction(conn)` **inside its caller-owned restore transaction** when marker/tables exist (incomplete marker/table set fails closed). Clears all selected heads, rotates head and all nonrevoked version revisions, resets nonrevoked versions to staged with no active review, retains immutable bytes/provenance, revocation history and version floors. It neither commits nor executes, calls tools, or installs anything; returns fenced record count. New explicit review and activation are necessary in the restored store. Direct copying a SQLite file is not a trusted restoration or activation permission; this package reference registry grants no authority even if a DB is copied. The parent integrates the hook into the common restore workflow; it must not be bypassed for an official backup restore.

## Acceptance and honest gaps

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p test_community_registry.py -v
```

Real disposable local package files and two registered Git/SQLite fixtures test inspection/stage/review/activate, exact pinned text after source edits, idempotency, update head CAS and monotonic version floor, explicit revoke, scope isolation/rebind, manifest and stored byte integrity, malformed/unknown manifest/source/license/signature/capability, command-bearing or cyclic workflow documents, unsafe package layouts and credential paths/text, compatibility, restore quarantine transaction and partially missing schema. Actual no execution/install/network/model effects in this fixture. External publisher identity, independent external signature provenance/source availability, global revocation/vulnerability feed, marketplace downloads, arbitrary Agent Skills executable resources, provider-native installation and full team-level approval identity remain unverified/unimplemented; don't market local metadata approval as these capabilities.
