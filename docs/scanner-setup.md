# Local security scanner setup

Agent HQ can collect bounded security observations from a pinned, trusted local Git revision. The scanners are optional executables; installing Agent HQ does not install them or send a project to a hosted scanner. A passing result means the **declared checks** found no results in their measured scope. It is not a pentest, certification, or proof that the application is safe.

## Choose tools deliberately

| Tool | Purpose | License / limitations |
| --- | --- | --- |
| [Gitleaks](https://github.com/gitleaks/gitleaks) | Detect secret patterns in source. | MIT. A match is not proof of a functioning credential. The gate inspects pinned directory bytes, not all Git history or untracked files. |
| [Semgrep Community Edition](https://github.com/semgrep/semgrep) | Review source with local, narrowly defined static rules. | LGPL-2.1 engine; [maintained rules have separate restricted licensing](https://semgrep.dev/legal/rules-license/). HQ uses only its own small rule set, not a bundled registry. |
| [OSV-Scanner](https://github.com/google/osv-scanner) | Match resolved dependency versions with known advisories. | Apache-2.0. Requires explicit offline data; cache freshness, supported manifests and scope limit results. Full offline mode skips call analysis. |

Only install a tool after reviewing its official release, platform support, license and advisories. Verify the executable or image digest and expected provenance; a mutable `latest` tag is not a trust anchor. Keep tools separate from the source under review, use an isolated runner with no unrelated credentials, and restrict network access with OS-level controls where available. Offline flags reduce intended network activity but do not sandbox a compromised executable. No installer is run by the gate.

The local Mac readiness exercise used versions **Gitleaks 8.30.1**, **Semgrep CE 1.187.0**, and **OSV-Scanner 2.7.1** (`osv-scalibr` 0.5.3). No real user project or real credential was scanned. These are observed versions for reproducibility, not a universal version recommendation.

Check the versions of the vetted installed tools in a local terminal:

```sh
gitleaks version
SEMGREP_SEND_METRICS=off SEMGREP_ENABLE_VERSION_CHECK=false \
  semgrep scan --metrics=off --disable-version-check --version
osv-scanner --version
```

Semgrep's plain `--version` can perform an update check; use the explicit disabled flags above. On the tested macOS package, a public CA bundle (`SSL_CERT_FILE=/etc/ssl/cert.pem`) and writable isolated `HOME` and `TMPDIR` were needed. Do not copy a user's own environment variables, private CA keys or credentials into the runner. The approved commands below are examples for **synthetic fixtures only**; an audit of a real repository requires its own scope and execution authorization.

## Offline OSV advisory data

Read the upstream [offline mode guide](https://google.github.io/osv-scanner/usage/offline-mode/). OSV-Scanner v2 uses this cache layout; keep the archive zipped, do not extract it into the repository:

```text
<private approved cache>/
  osv-scalibr/
    PyPI/all.zip
    npm/all.zip
    ...
```

Obtain only the public database for an explicitly selected ecosystem from the official OSV bucket, not a project-derived online query. Before downloading, verify size and source. For example, an independently authorized PyPI database retrieval can use the following (choose a new path; no credentials; direct HTTPS only):

```sh
url='https://osv-vulnerabilities.storage.googleapis.com/PyPI/all.zip'
: "${CACHE:?choose a new private cache directory first}"
curl -q -fsSI --proto '=https' --max-time 12 "$url"
# After confirming the Content-Length is acceptable, create a private cache:
umask 077
mkdir -p "$CACHE/osv-scalibr/PyPI"
test ! -e "$CACHE/osv-scalibr/PyPI/all.zip" || exit 1
curl -q -fsS --proto '=https' --max-time 120 --max-filesize 60000000 \
  "$url" -o "$CACHE/osv-scalibr/PyPI/all.zip"
wc -c "$CACHE/osv-scalibr/PyPI/all.zip"
shasum -a 256 "$CACHE/osv-scalibr/PyPI/all.zip"
```

Set `CACHE` yourself to a private, approved, newly created cache directory before using the example. Compare byte count with the public object metadata, record retrieval date, public Last-Modified/ETag and recorded SHA-256, and check any available upstream integrity/provenance information. A hash binds the bytes that were used; it does not independently establish the identity or freshness of the publisher. Do not treat a partial, corrupt, missing or stale cache as a clean scan. Other ecosystems can be much larger, so measure before downloading. The gate does not fetch advisory data itself.

When running the scanner directly, use **full** offline mode, not merely `--offline-vulnerabilities`, and disable transitive resolution. Use an explicit trusted configuration and lockfile rather than a whole home directory. For an isolated synthetic PyPI fixture with a single exact dependency:

```sh
OSV_SCANNER_LOCAL_DB_CACHE_DIRECTORY="$CACHE" \
  osv-scanner scan source --offline --no-resolve --all-packages --format=json \
  --verbosity error --config "$FIXTURE/empty-reviewed.toml" \
  --lockfile "$FIXTURE/requirements.txt"
```

The synthetic example file contains one exact pinned line, `requests==2.19.1` (or `requests==2.33.0` for the measured fixed variant); the reviewed config file is empty. Do not add `--download-offline-databases`, call-analysis, auto-fix, install/build commands, or a remote dependency resolution mode to the actual audit. Inspect every requested lockfile's coverage, recognized package versions, advisory IDs, cache hashes and scan exit status. Missing coverage remains unverified even when another file had valid results.

## What the real readiness tests established

These runs were against disposable fictional text and source files, in an isolated HOME/TMPDIR. No hosted project scan, real user repo, or secret was used. The only scanner data retrieved from the network was the official public PyPI advisory archive; no project dependency information was transmitted for that download. The output shown in the table is a **summary of actual observations**, not a simulated scanner result. The SDK/tooling uses strict structured output; a report may look valid even when execution failed.

| Test | Actual observed status | Evidence |
| --- | --- | --- |
| Gitleaks, harmless fixture | Exit 0 | JSON array `[]`. |
| Gitleaks, custom fictional sentinel with built-in rules extended | Exit 1 | Exactly one synthetic detection; `Secret`/`Match` redacted; full fake token absent from stdout/stderr. |
| Semgrep CE, reviewed custom fictional rule; harmless source | Exit 0 | Empty results/errors, target present in `paths.scanned`. |
| Semgrep CE, same rule; matching synthetic source | Exit 1 with `--error` | One result, no errors, exact target in scanned paths. |
| Semgrep CE, deliberately malformed synthetic YAML rule | Exit 7 | Valid JSON with errors and empty scanned paths; not a pass. |
| OSV, deliberately empty offline cache; exact synthetic `requests==2.19.1` | Exit 127 | JSON still contained the package and no advisories; stderr reported missing PyPI DB/extraction failure. **Not verified**, never a clean scan. |
| OSV, verified public cache; exact synthetic `requests==2.19.1` | Exit 1 | Recognized a single PyPI package, 10 advisory records, no stderr (~1.48s). Some IDs are aliases; do not report 10 unique vulnerabilities. |
| OSV, same cache; `requests==2.32.5` | Exit 1 | Two advisory records (`PYSEC-2026-2275`, `GHSA-gc5v-m9x4-r6x2`), both with affected range fixed at 2.33.0. Upgrading to a newer version alone did not establish a pass. |
| OSV, same cache; `requests==2.33.0` | Exit 0 | Recognized one PyPI package and lockfile, zero advisory records, no stderr (~1.48s). Limited to this cache and exact fixture. |

Observed public PyPI archive for the genuine run: `39,078,181` bytes; Last-Modified `2026-12-24T21:48:37Z`; ETag `94e14d41789f388763e41dd1100eb402`; SHA-256 `03996596214eae6240aee6d6e4948b207a11cc332d65c62cbe020902b01c30a6`; downloaded-byte MD5 matched GCS metadata. A network timeout left a partial archive, so only the remaining bytes were resumed conditional on the original ETag, and the final total, MD5 and zip directory were checked before use. The scanner read the complete zip offline. This data snapshot is not embedded in HQ and may age; do not extrapolate its results to later dependency versions or other ecosystems.

For the Gitleaks test, the custom reviewed configuration included `[extend] useDefault = true` and a made-up sentinel rule. The direct command used `--config`, an explicit empty ignore file (`--gitleaks-ignore-path`), `--ignore-gitleaks-allow`, `--redact=100`, `--report-format=json`, `--report-path=-`, `--no-banner`, `--no-color`, `--timeout=15`, `--exit-code=1` and only the disposable fixture directory. When consuming JSON, discard raw rule match/secret content and independently sanitize errors. In the gate's dedicated wrapper, use its configured finding exit code rather than assuming Gitleaks' default.

For Semgrep CE, the independently written fictional rule and two tiny Python files were scanned with:

```sh
SEMGREP_SEND_METRICS=off SEMGREP_ENABLE_VERSION_CHECK=false \
  semgrep scan --config "$FIXTURE/reviewed-rules.yml" --metrics=off \
  --disable-version-check --json --error --strict --disable-nosem \
  --no-git-ignore "$FIXTURE/source"
```

Never download rules automatically (`--config auto` or a registry URL), and do not accept project-controlled ignore files or inline suppressions as approval. A direct scan of a folder can miss paths; compare exact expected files with reported coverage. Use controlled synthetic positive and negative tests of rules instead of claiming language-wide SAST coverage from three starter rules.

## Triage and next steps

- **Pass:** the declared check ran on the expected revision, configuration and measured files/packages, returned a valid structured result, and reported no findings. It is not a universal release approval.
- **Findings:** completed scan produced one or more matching observations. Establish actual severity/reachability, impact and confidence through source review and authorized local synthetic tests. Never classify or disclose a live secret just from scanner output.
- **Not verified:** missing tool, missing/partial/stale database, inaccessible/unsupported input, ignored/skipped scope, execution error/timeout, malformed output, or inconsistent result/exit status. An empty-looking JSON result is insufficient. Report findings from other completed checks even when the overall gate remains unverified.

Use the [`security-pass` skill](../skills/security-pass/SKILL.md) for threat modeling, authentication/authorization, input handling, CI/CD, AI-agent/MCP boundaries and independent remediation checks. For an accepted fix, repeat applicable checks on the exact new commit, preserve a meaningful negative/positive control, and document residual risks. Keep reports local and redacted. Do not upload SARIF, enable remote MCP tools, rotate keys or deploy automatically.

References: [Gitleaks upstream](https://github.com/gitleaks/gitleaks), [OSV offline guide](https://google.github.io/osv-scanner/usage/offline-mode/), [Semgrep local CE customization and exit behavior](https://docs.semgrep.dev/customize-semgrep-ce), [Semgrep metrics](https://docs.semgrep.dev/metrics), [Semgrep licensing](https://docs.semgrep.dev/licensing), [OWASP ASVS](https://owasp.org/projects/asvs), [verification of agent execution evidence](https://cheatsheetseries.owasp.org/cheatsheets/Verifying_Third_Party_Agent_Execution_Evidence_Cheat_Sheet.html), [SLSA verification](https://slsa.dev/spec/v1.2/verifying-artifacts).
