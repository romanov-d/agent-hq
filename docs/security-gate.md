# Security Evidence Gate

Optional, operator-authorized local scanner observations for one exact Git commit.
This does not replace a professional security review. It reports what three
installed tools actually observed, including missing or incomplete checks, without
executing the repository's source or exporting raw findings.

## Run the synthetic reproduction

Install and review the tools separately, following their official instructions:
[Gitleaks](https://github.com/gitleaks/gitleaks),
[Semgrep Community Edition](https://docs.semgrep.dev/semgrep-ce-languages),
and [OSV-Scanner](https://google.github.io/osv-scanner/). Agent HQ does not
install or update them, download rules, or authenticate to a scanner service.

```bash
python3 demo/security_gate_demo.py --allow-execute
```

The deliberately fictional fixture creates three tiny disposable Git commits.
Its former value is an invented token matching the explicitly synthetic
Gitleaks sentinel; it is not a real credential. The first Python revision also
contains a harmless call to `eval('1+2')`, which is **never executed**.
The second revision removes those patterns and changes a pinned dependency
version to 2.32.5, which the measured advisory data still flags. The third uses
the [published Requests 2.33.0 release](https://pypi.org/project/requests/2.33.0/).
No dependency is installed. Actual tools scan the exact commits.

Supply a reviewed, separately obtained public OSV offline database if you want
the dependency observation:

```bash
python3 demo/security_gate_demo.py --allow-execute --osv-db /path/to/approved/public/cache
```

OSV's [documented offline cache structure](https://google.github.io/osv-scanner/usage/offline-mode/)
is `<cache>/osv-scalibr/<ecosystem>/all.zip`. Only explicitly supplied public
cache archives (regular files, bounded to 512 MiB total) are copied into a
temporary cache. There is no implicit discovery of the operator's caches,
no download, and no online dependency lookup. Without a local database, an
executed OSV scan can still enumerate packages but cannot establish advisory
coverage. Such a result is **NOT VERIFIED**, not zero vulnerabilities.

The demo exits 3 on incomplete observations, 1 if the final complete scan has
findings, or 0 if all final declared observations pass (2 for a fixture or input error). It also requires that
the two deliberate Gitleaks and Semgrep findings were detected and removed.
OSV's result depends on the supplied data; a version change is not automatically
proof of vulnerability remediation.

## Local CLI and Python API

```bash
bin/agent-hq security-gate run REPO REF --allow-execute \
  --osv-db /path/to/approved/public/cache --report NEW.json
```

The cache and new report path are optional. The CLI writes JSON to stdout and
optionally to a new exclusive owner-only file; it does not initialize the
Agent HQ database. Exit codes: 0 complete pass, 1 complete findings, 2 invalid
input or authorization/preflight error, 3 incomplete/not verified (positive
observed findings remain in the report).

The Python API is also available:

```python
from agenthq.security_gate import run_security_gate

report = run_security_gate(
    "/path/to/trusted/local/repo",
    "full-commit-sha",
    allow_execute=True,
    osv_db=None,  # optionally a reviewed local public cache
)
```

Without the explicit flag, even Git preflight does not execute. Local refs are
resolved to full commit SHAs; ambiguous names are rejected. Raw pinned Git blobs
are materialized in a fresh temporary directory without checking out the source
worktree, reading untracked files, invoking Git filters/hooks, or altering refs. Each scanner receives its own fresh copy of that snapshot.
The prototype inherits Crash Lab's snapshot restrictions (512 regular files,
16 MiB per revision, 2 MiB per blob; no symlinks or submodules).

The three scanner scopes are intentionally different:

- Gitleaks scans the pinned directory with its built-in rule configuration and
  the explicitly fictional demo sentinel, with full redaction and no repo
  suppression comments. A passing result means no findings under that
  configuration, not that every possible secret exists nowhere in history.
- Semgrep CE runs only the bundled, small, reviewed **Python** pattern rules
  for `eval`, `exec` and direct shell invocation. These are review prompts,
  not proof of exploitation or a comprehensive SAST audit. Only selected
  committed Python files are copied; missing target coverage or scanner errors
  invalidate the observation. Metrics and version checks are disabled and rules
  are local, not a registry or paid engine.
- OSV checks supported committed lockfiles against only supplied offline data
  using `--offline --no-resolve --all-packages`. A requirements export must
  contain simple pinned package/version entries; include paths, URLs and
  resolution directives are not interpreted. Both package coverage and the exact
  declared lockfile source set must be observed; missing databases or tool
  errors invalidate the verdict. The copied database archives' SHA-256 values
  are recorded, not their host paths. Database freshness is unverified.
  No results from a missing or stale database should be treated as a guarantee
  that a dependency is safe.

The JSON report includes the pinned source SHA, scanner version and SHA-256 of
the resolved scanner executable (for a launcher script, the launcher bytes,
not a checksum of every installed library), fixed-rule hashes where relevant,
scan status, known finding counts and bounded process evidence. OSV finding counts are advisory records (aliases may describe the same underlying issue), not unique vulnerabilities. Raw scanner
stdout/stderr, secrets, absolute host paths and source excerpts are not exported.
Scanner output is capped at 2 MiB, each scan at 35 seconds, and the complete
operation at 180 seconds. Timeouts, failed execution, invalid output or missing
coverage cannot grant a pass. A missing tool is also not verified.

| Status | Meaning |
| --- | --- |
| `pass` | One declared observation completed and returned no findings within its stated scope. |
| `findings` | An observation completed and reported findings; review separately. |
| `not_verified` | Missing, failed or incomplete observation; never infer safety. |

Aggregate `not_verified` takes precedence over findings, but positive observed
finding counts remain visible independently as `known_findings`. An unknown
finding count is `null`, never a deceptively green zero.

## Observed reproduction, no public cache supplied

Local Mac, Python 3.12, actual Gitleaks 8.30.1, Semgrep 1.187.0 and OSV-Scanner
2.7.1, initial and final synthetic commits:

| Check | Before | After |
| --- | --- | --- |
| Gitleaks | 1 finding, exit 23 | 0 findings, exit 0 |
| Semgrep CE | 1 finding, exit 1, 1/1 target | 0 findings, exit 0, 1/1 target |
| OSV, empty local cache | NOT VERIFIED, exit 127 | NOT VERIFIED, exit 127 |

OSV returned valid package JSON even with that missing-database error. The gate
explicitly rejects that false-green condition. The aggregate remains NOT VERIFIED.
The experiment does not establish a model benchmark, production safety, or
complete scanner coverage.

## Observed reproduction, reviewed public offline cache supplied

The actual PyPI public archive obtained from the [OSV project's documented
public database location](https://osv-vulnerabilities.storage.googleapis.com/PyPI/all.zip)
was 39,078,181 bytes with SHA-256
`03996596214eae6240aee6d6e4948b207a11cc332d65c62cbe020902b01c30a6`.
The download was performed separately with no project information, and its
published checksum was checked. The public data is not bundled or fetched by
the gate. Archive freshness for other dates is not established by this hash.

All three scanner commands completed locally with the recorded versions:

| Check | Initial 2.19.1 | Intermediate 2.32.5 | Final 2.33.0 |
| --- | ---: | ---: | ---: |
| Gitleaks | 1 | 0 | 0 |
| Semgrep CE | 1 | 0 | 0 |
| OSV advisory records | 10 | 2 | 0 |
| Known finding records | 12 | 2 | 0 |
| Aggregate | FINDINGS | FINDINGS | PASS |

Git source SHAs (synthetic): initial `7588a4dc9dfee777906d25c560176f269be3928c`,
intermediate `09bae15d7677345ca8204ade915baeed7d134677`, final
`31dd5ce5f0a5641c4d297365140dfb5acea51693`. Semgrep covered one of one selected
Python files, OSV one of one declared lockfile and one package in each revision.
The intermediate version change was not falsely accepted despite both source
scanners being green. The final zero means no records observed in this
particular public cache and the declared scan scopes, **not absolute security**,
a full dependency tree audit, an automatic fix, or a recommendation about an
actual production dependency.

## Trust boundary

The snapshot and reduced subprocess environment are not OS sandboxing or
physical network isolation. Trust the installed local binaries and their
dependencies, the selected local Git repository and explicitly supplied public
advisory archive. The runner requests no network services and does not execute
repository source, but it does not claim that a malicious scanner executable
could not read host resources. For adversarial/untrusted files, use a separate
restricted environment where filesystem/network access is enforced by the OS.

Official CLI behavior and flags: [Gitleaks command/configuration reference](https://github.com/gitleaks/gitleaks#usage),
[Semgrep CLI reference](https://docs.semgrep.dev/cli-reference/),
[OSV offline mode](https://google.github.io/osv-scanner/usage/offline-mode/)
and [OSV source scanning](https://google.github.io/osv-scanner/usage/scan-source).
