# Phase 0 review acceptance
Synthetic data only. No provider request, real project audit, real account, push, dependency installation or deployment. The proofs below are recorded by a local mission checker, not by reading the application's own success text.

| ID | Evidence / falsification |
|---|---|
| 11 | `test_exact_git_readiness_and_diff`: nine distinct categories; a README and test file are visible at the checkpoint; missing CI/build evidence is unknown. A blob or symbolic ref cannot pass for a commit. |
| 12 | `test_gate_requires_declared_checks_and_current_attempt`, `test_red_gate_wont_be_green`: real unittest through the existing mission proof harness; no policy, stale SHA and failed command cannot turn green. Outputs contain hashes and version, not logs. |
| 13 | `test_security_native_fixture_binding_and_forgery`, `test_visual_report_missing_document_is_rejected`, `test_native_crash_import_and_matrix_coverage`, `test_local_visual_capture_when_explicitly_requested`: digest/SHA mismatch, visual blob mismatch, missing matrix cell and synthetic provenance handled. Real native Crash Lab on synthetic code; real Chromium capture of Git HTML. Security input is a recorded fixture: no fresh third-party security scan claimed. |
| 14 | `test_recheck_exports_before_and_after_tampering`, `test_cli_and_dashboard`: actual CLI JSON, Markdown and HTML rendering; comparison against the trusted ledger plus a second clean worktree; changing the submitted verdict fails. |
| 15 | `test_exact_git_readiness_and_diff`, `test_note_exact_blob_and_no_transfer_or_export`: Git hunks/additions, before/after hashes, HTML escaping, private file omission, keyboard-opened diff and comments bound to exact checkpoint/blob/line. |
| UX-07 | Base/head visible; `Proof` and `Diff` anchors keep the exact attempt. Main dashboard opens the review in a separate tab and retains selected project/mission. Historical attempts do not satisfy the latest gate. |
| UX-08 | Two deliberately missing declared tools (security/visual) produce two unknown entries and an incomplete overall gate, despite a passing Python suite. Source/time/version shown where recorded; absent or legacy evidence is labeled unknown. Export JSON download matches the exact SHA and verdict on screen. |
| UX-12, D only | Desktop Chromium and WebKit, 320/390/768/1440, light/dark (16 combinations). Keyboard activates proof and file details. No horizontal overflow and no page errors; extra paths and query arguments refused. Other screens require coordinator integration. |

Commands: see [Review packet](../../review-packet.md#reproduce-the-synthetic-checks). Mobile WebKit is browser emulation, not an iPhone hardware run. Staged screenshots are genuine synthetic fixture screenshots, not production screens.
