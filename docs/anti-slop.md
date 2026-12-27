# Anti-Slop: deterministic static observations

Anti-Slop detects a small set of explicit, reproducible code-quality observations. It never infers who wrote the code, executes the selected source, judges appearance or style, modifies the checkout, or authorizes a release. The initial version supports selected committed Python files, not a whole-repository quality score or a replacement for tests, code review, or security scans.

## Exact policy

An audit selects an owner-registered project, its full Git commit, bounded relative tracked Python paths, rules, and optional reviewed exceptions. The caller must review the exact policy file and supply its SHA-256. A changed byte, workspace registration, or selected repository binding is refused.

Policy shape (the registration and commit below are placeholders; a real manifest must use current values):

```json
{
  "schema": "agenthq.slop-policy/1",
  "project_id": 1,
  "registration": {
    "project_id": 1,
    "registration_digest": "CURRENT_REGISTRATION_SHA256",
    "checkout_digest": "CURRENT_CHECKOUT_SHA256"
  },
  "commit": "FULL_COMMIT_OID",
  "paths": ["tooling/status_export.py"],
  "rules": ["python-exact-duplicate-v1"],
  "marker_paths": [],
  "allowlist": []
}
```

Local tools can obtain the registration metadata with `qa_receipts.registration(conn, project_id, scope_token)` and the explicitly selected commit from Git; never substitute a guessed digest. The registration pins the current workspace and checkout. The caller chooses exact paths, rather than automatically searching user projects. A manifest is a selection of static review scope, not permission to execute commands.

From the exact registered project directory, with the reviewed Agent HQ package on Python's module path:

```sh
python3 -m agenthq.anti_slop --workspace-db /absolute/workspace.sqlite \
  --policy /absolute/reviewed-policy.json --sha256 REVIEWED_FILE_SHA256
```

The command opens the existing workspace read-only, writes JSON to stdout, and exits 0 for a complete declared selection without unsuppressed findings, 1 for known unsuppressed findings, or 2 for incomplete/refused inspection. Explicit `--output /absolute/new-private-report-directory` also saves `report.json` in a newly created mode-0700 directory outside source repositories, without replacing an existing file. There is no default output directory or implicit registration.

The callable API is `anti_slop.audit(conn, pid, token, raw_policy_bytes, expected_policy_sha256)`. Use a workspace connection without an open transaction. It accepts the reviewed raw policy bytes, does not mutate the database, and returns a deterministic report for the same selected source/registration/policy and Python AST version.

## Optional project observation history

The plain audit remains read-only. To explicitly retain one actual audit of the reviewed **current HEAD** in the existing owner-controlled workspace, run the same command with `--record-reviewed` (omit `--output` when recording):

```sh
python3 -m agenthq.anti_slop --workspace-db /absolute/workspace.sqlite \
  --policy /absolute/reviewed-policy.json --sha256 REVIEWED_FILE_SHA256 --record-reviewed
```

This opt-in invokes the actual bounded audit once, verifies typed findings/coverage and the exact policy/report hashes, and rechecks the current project, checkout and HEAD before one SQLite transaction. There is no operation to import a caller-supplied report or manufacture a pass. Repeated identical observations deduplicate to their existing local record; the new invocation still performs the audit. The JSON result contains the actual report and its local observation ID, recording time and integrity digest; exit status follows that report. A historical policy can still be inspected with the read-only command, but must not be inserted as a current observation. Incomplete results remain incomplete and known findings remain findings.

The trusted local Python API is `anti_slop.record_audit(conn,pid,token,raw_policy,expected_policy_sha256,allow_record=True)`. The read-only projection is `anti_slop.project_reports(conn,pid,token,head)`: exact current registered HEAD versus archived older committed observations, bounded and typed, with source path/blob/line anchors, counts, coverage and observable truncation. It independently verifies the selected registration and HEAD and revalidates the stored report and record digests. A different project registration or a copied/restored workspace cannot reuse a stored report as current evidence. The latest six current and six historical records are returned; each displays at most eight finding groups and twenty-four anchors, with explicit truncation markers. The complete bounded report can be retained separately through the ordinary audit output workflow. Reading empty history does not create schema.

The additive observation store is separate from mission-bound QA receipts because the owner can audit a registered project without a mission attempt. It never grants proof, verification or release authority, is not a signature, and does not establish trust against a local database administrator. No raw source, AST dump, credential, policy prose or provider conversation is written. Local storage consumes one record per exact observed report digest, capped at 256 per registration. The application rejects partial/unknown observation schema and corrupt records, and does not relabel them green.

## Rules and evidence

- `python-exact-duplicate-v1`: compares module-level synchronous Python functions with at least three executable body statements and at least twenty syntax nodes. It ignores source coordinates and the leading docstring but keeps parameter structure, identifiers, literals, operators and all remaining body syntax. Exact structural duplicates form one finding with all occurrences; trivial functions, nested functions and async functions are outside this first rule. Identical syntax is a review candidate, **not** a claim of semantic equivalence, a runtime defect, or AI authorship.
- `declared-fixture-marker-v1`: explicit opt-in via `marker_paths`, a nonempty subset of the selected paths. Reports only a direct module-level simple assignment `HQ_FIXTURE_ONLY = True` on those paths. Comments, textual occurrences, nested branches and other values are not findings. This is a declared local policy convention, not a universal mock-data detector.

The report includes exact commit, blob object IDs, relative paths and line ranges, rule version, structural finding ID, evidence hash, and explicit coverage. It returns no source text or AST dumps. The body excluding `report_sha256` hashes to the report's declared digest under the same canonical JSON encoding used by the existing review tools. The hash is an integrity reference, not a signature or proof of separate runtime execution.

An exception can be reviewed as part of a new policy:

```json
{"rule":"python-exact-duplicate-v1","evidence_sha256":"EXACT_FINDING_EVIDENCE_SHA256","reason":"intentional_compatibility"}
```

Allowed reason codes are `intentional_compatibility`, `intentional_parallel_implementation`, and `intentional_fixture`. Exceptions pin the full observed evidence including commit, registration and source anchors. The finding remains visible as suppressed; another commit or changed evidence does not inherit suppression. The report lists unused exceptions. It does not silently rewrite source or change project rules.

## Limits

Up to twelve explicitly selected files, 48 KiB per source, 384 KiB total source bytes, 5000 AST nodes per file, depth 96, 128 eligible functions, 64 marker occurrences, 64 finding groups, 128 report anchors, 32 reviewed exceptions and a bounded local Git inspection deadline. Missing, unsafe, oversized, syntactically invalid and bounded-out source is reported as incomplete; known positive findings are retained. The selected scope is not a claim about all other files, unsupported languages or runtime behavior.

Only regular committed text objects are inspected. Git metadata and path guards are shared with project materials and the architecture map. Credential-like sources and sensitive paths are refused/excluded. No external tools, dependencies, worktree execution, network, automatic installation or model calls are required. Historical committed source is clearly labelled relative to the registered HEAD; the result remains supplemental regardless of status.

## Verification

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p 'test_anti_slop*.py' -v
```

The tests use disposable real Git repositories, actual explicit CLI calls, positive/negative structural checks, a manual X-to-F refactor, exact exception invalidation, stale registration, unsafe and oversized object refusal, resource bounds, and deterministic evidence. They do not execute the selected Python source.

## Optional reviewed multi-language engine

See [jscpd exact-token candidate adapter](anti-slop-jscpd.md). The optional external engine is not bundled and actual CLI execution remains unverified until a reviewed local artifact and isolation gate are available. The dependency-free AST rule and its observation ledger remain unchanged.
