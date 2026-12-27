# Agent Proof · in-toto JSON interoperability preview

Agent HQ can project its existing exact current **local** proof and reviewed
QA receipts into standard in-toto JSON statements. This does not produce a new
proof, signature, DSSE envelope, SLSA level, benchmark score, release approval,
compliance certificate or authorization to execute a model. The output is
explicitly **unsigned**, scoped to an owner-selected existing workspace and
registered repository. No third-party dependency is needed or installed.

## Export from the current registered repository

```sh
python3 -m agenthq.proof_interop --db /absolute/private/workspace.sqlite --attempt 12 > proof-projection.json
# Optional independent evidence identity from an earlier local proof inspection:
python3 -m agenthq.proof_interop --db /absolute/private/workspace.sqlite --attempt 12 --expect-evidence REVIEWED_EVIDENCE_SHA256
```

Run with the checkout or installed Agent HQ Python module on the Python import
path; the current directory must resolve to the exact registered repo. An
optional `--expect-registration` is the prior agent brief/history registration
digest. Archived projects require `--include-archived`. This is a read of an
existing canonical owner-local DB; no implicit initialization/registration,
no arbitrary project selection, no authentication endpoint, no team access.
The existing private proof plugin and signed native format are unchanged.

The `agenthq.proof-interoperability/v1` wrapper explicitly identifies the
unsigned JSON transport, point-in-time source/packet/evidence hashes and
measured coverage. `statements` contains individual unmodified-format
in-toto Statement/v1 JSON objects for independent parsing. Extract the list
items for an interoperable consumer; **do not** send the wrapper as a DSSE
payload or call these signed attestations. A successful CLI exit means the
projection was inspected, *not* that any test passed. No statement is emitted
for an incomplete suite and no positive SVR is emitted for incomplete/red
composite proof or an unverified required journey.

## Exact subject, configuration, and bounded cohort

- The Statement subject's `gitCommit` is the actual tested current attempt
  commit. The separate wrapper `source_manifest` SHA-256 identifies the
  canonical `agenthq.source-digest/v1` manifest; it is **not** a tarball or
  executable artifact digest and is not mislabeled as the same Git object.
  The existing proof subject and packet digests are canonical body fingerprints
  (without their own digest fields), not raw output file hashes.
- Native Test Result v0.1 represents the existing declared-check invocation
  plan, identified by its canonical SHA-256. Stable ordinal names identify
  observed checks, not internal unittest case IDs. The full planned count
  and observed/measured counts are retained in the wrapper. A completed
  direct exit (with existing exact output receipt, without timeout/truncation)
  can be measured. A short-circuited native suite with unstarted checks,
  timeout, missing completion or old unqualified evidence is incomplete and
  has no Test Result statement. A completed single or final failing check
  is FAILED, not a model-quality or infrastructure diagnosis.
- Required Human Simulator journey Test Result v0.1 represents the exact
  **candidate** browser-case matrix, not a mixture with the baseline source.
  The manifest and semantic scenario SHA-256 identify configuration. Only the
  exact typed local receipt bound to this review requirement is read; an
  arbitrary optional/older receipt is never substituted. Baseline and
  candidate coverage remain separate. An observed failing case may have
  further not-run steps; those counts remain explicit, never assumed tested.
- Positive SVR v0.2 is derived from the same existing exact source/current
  native proof and passing review packet. The versioned local verifier URI
  describes this projection implementation, **not an authenticated signing
  identity**. Its properties use the Agent HQ namespace and record only
  known local passing observations (required journey and recorded human
  acceptance only when actually present). No SLSA properties are asserted.
- The bounded schema validator is a strict, deliberate subset of the upstream
  JSON schema with exact field types, nonempty named measured outcomes,
  disjoint test lists, compatible result enum, typed SHA-256/Git descriptors
  and explicit SVR policy array/timestamp. It is not a full in-toto schema
  or trust verifier; it never resolves resource URIs. Signed DSSE would need
  an explicit separately reviewed transport, independent trust/expiry and
  revocation. HQ's existing Ed25519 signature covers a different message and
  cannot be copied to DSSE.

## Verification and attribution

Vendor-free original adapter based on [in-toto Attestation Framework at
`e3812a5945cb419e3829a416ea7fbed3e725bae2`](https://github.com/in-toto/attestation/tree/e3812a5945cb419e3829a416ea7fbed3e725bae2/spec)
([Apache-2.0](https://github.com/in-toto/attestation/blob/e3812a5945cb419e3829a416ea7fbed3e725bae2/LICENSE)),
[Statement/v1](https://github.com/in-toto/attestation/blob/e3812a5945cb419e3829a416ea7fbed3e725bae2/spec/v1/statement.md),
[Test Result v0.1](https://github.com/in-toto/attestation/blob/e3812a5945cb419e3829a416ea7fbed3e725bae2/spec/predicates/test-result.md),
[SVR v0.2](https://github.com/in-toto/attestation/blob/e3812a5945cb419e3829a416ea7fbed3e725bae2/spec/predicates/svr.md).
SVR upstream generated protobuf v0.1 is not assumed to be the v0.2 JSON spec.
No upstream source, library, code or test dataset redistributed. The pure
validator exercises synthetic examples following the published JSON patterns;
local tests use actual registered Git/SQLite native proof and optional existing
Focus Status B/X/F/R fixture across local Chromium/WebKit. The fixture evaluates
real deterministic interactions, not a live agent or an external benchmark.

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p test_proof_interop.py -v
# Optional: exact clean source Git checkout and already installed local tools
AGENTHQ_TEST_PROOF_INTEROP=1 PLAYWRIGHT_MODULE=/absolute/reviewed/playwright \
PLAYWRIGHT_BROWSERS_PATH=/absolute/reviewed/browser-cache \
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p test_proof_interop.py -v
```
