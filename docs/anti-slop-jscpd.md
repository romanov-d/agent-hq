# Optional jscpd exact-token observations

The dependency-free Python AST detector in [Anti-Slop](anti-slop.md) remains the default. This independent optional adapter is a **candidate integration, not a verified external scanner**. It supports a narrowly reviewed local jscpd v5.4.4 native macOS executable; no binary is bundled, downloaded, installed or discovered from PATH. On the managed development Mac jscpd was absent and a trusted OS sandbox-exec baseline probe returned permission denied. Actual third-party CLI detection is therefore unverified; parser fixtures do not substitute for it. No unsandboxed fallback.

Upstream [release](https://github.com/kucherenko/jscpd/releases/tag/v5.4.4), exact source commit `e4d519b77fd3eac54a0167cf908c0afa317b85d7`, [MIT license](https://github.com/kucherenko/jscpd/blob/v5.4.4/LICENSE). Operator must explicitly verify artifact provenance/license/actual SHA-256 through the reviewed release or already trusted local package. A hash binds bytes, not the identity of their author or a source build attestation.

## Explicit local review

Choose exact registered repository scope, commit, tracked .py/.js/.ts files and allowlist. Save a reviewed policy file. The examples below are placeholders, not actual artifact checksums or project IDs.

```json
{
  "schema": "agenthq.jscpd-policy/1",
  "project_id": 1,
  "registration": {
    "project_id": 1,
    "registration_digest": "CURRENT_REGISTRATION_SHA256",
    "checkout_digest": "CURRENT_CHECKOUT_SHA256"
  },
  "commit": "FULL_COMMIT_OID",
  "paths": ["src/status.ts", "src/summary.ts"],
  "tool": {
    "path": "/canonical/path/to/already-reviewed-native-jscpd",
    "sha256": "REVIEWED_ARTIFACT_SHA256",
    "version": "5.4.4",
    "upstream_commit": "e4d519b77fd3eac54a0167cf908c0afa317b85d7"
  },
  "allowlist": []
}
```

Registration and exact policy file digest follow the same review process as the built-in detector. From that exact project's directory:

```sh
python3 -m agenthq.anti_slop_jscpd --workspace-db /absolute/workspace.sqlite \
  --policy /absolute/reviewed-policy.json --sha256 REVIEWED_FILE_SHA256
```

Without `--run-reviewed` the adapter only verifies selection/registration and reports unavailable / not_approved. It does not stage project source or run any scanner. Add `--run-reviewed` only after independently reviewing the installed binary and selected source. A binary outside Git working trees, canonical path, regular native file, secure ownership, file identity, exact bytes and version are required. The adapter refuses extended attributes rather than copy away OS quarantine/provenance; it never removes attributes, changes trust settings or suggests a bypass. The copy is private and transient. Nested macOS sandbox must successfully accept a strict profile before any source staging, with deny-default/network denial, bounded file access and fixed executable. On unsupported platforms or restricted managed executors, return unavailable. The adapter is intentionally not exposed through a browser-triggered action or MCP command.

Optional `--output /absolute/new-private-report-directory` stores only the typed report in a new private directory outside source repositories, as with the built-in detector. The workspace database is opened read-only. This is a separate `agenthq.jscpd-report/1` schema; there is no generic import, no durable v1 ledger compatibility and no automatic QA/release gate. A future integration needs an explicitly reviewed versioned projection.

## Coverage and evidence

- The adapter reads exact Git blobs, not current worktree files, Git filters/hooks/LFS or untracked sources. It rejects sensitive paths/content, symlinks, LFS pointers, hidden components, embedded jscpd ignore markers, non-UTF-8, invalid line endings, files beyond 48 KiB/5,000 lines and overall 384 KiB, at most twelve sources.
- Files use generated aliases in a private folder; no external filename from JSON is read. The only invocation is controlled empty configuration, exact-token weak mode (comments ignored, identifiers/literals retained), ≥5 lines and ≥50 tokens, JSON reporter, summary for full bounded selected file list, no baseline, similarity, semantic/provider, blame, history, remote profiles or installs. Bounded process time/output and file size; private environment and no network under the required sandbox.
- [Upstream JSON reporter](https://github.com/kucherenko/jscpd/blob/v5.4.4/rust/crates/cpd-reporter/src/json_reporter.rs#L40-L158) always includes source fragments. The adapter never returns raw fragments, diagnostics, raw path names, authors or raw JSON. It validates expected file aliases, bytes, source line/token counts, aggregate/format counts and clone ranges against exactly selected blobs; file count alone is insufficient. [Issue #1351](https://github.com/kucherenko/jscpd/issues/1351) documents historical silent skips; unknown/too-short files can still be skipped. Missing/partial coverage and diagnostics remain incomplete, known safe positives retained.
- Exact symmetric clone pairs deduplicate, each finding binds engine version/artifact digest, exact registration/commit/blob/path/line ranges and typed counts. The tool's claim is token candidate, not semantic equivalence, AI authorship, security defect or automatic edit. No upstream score is used. A reviewed allowlist entry uses rule `jscpd-exact-token-v1`, exact evidence SHA and a reason from built-in detector. It expires on changed commit, registration, tool identity or evidence.

A complete declared selection without unsuppressed findings exits 0; validated known candidates exit 1; unavailable or incomplete exits 2. A known-positive partial inspection remains a finding with coverage=false. Actual clean/finding results require an actual successful reviewed local CLI execution, not imported JSON or parser test. Historical results carry exact commit/current HEAD/stale labels. No release authorization.

## Verification and remaining gate

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p 'test_anti_slop*.py' -v
```

Tests use real disposable Git objects, actual built-in B/X/F/R results, actual unavailable optional CLI, saved private output and independent schema fixtures based on pinned upstream implementation. They cover multi-language pair identity and redaction, counts/missing/invalid source, policy and executable identity refusal, strict isolation contract and no fallback. They deliberately do not execute synthetic native bytes or jscpd. Next gate: use an already trusted/reviewed approved artifact, independently verify OS sandbox and tool version/provenance, run actual B/X/F/R plus .js/.ts fixtures, record version/digest/coverage/checksum and exact failures; do not advertise external detection before this gate.
