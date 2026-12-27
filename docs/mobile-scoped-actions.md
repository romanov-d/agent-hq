# Local mobile actions · #56

Start the [loopback TLS mobile server](mobile-http.md) with both `--allow-mobile --allow-actions`. Without the second flag it stays read-only. Per-process signing material stays in memory; restarting the process invalidates outstanding grants. No public hosting, phone tunneling, shell or provider access.

1. Pair the selected device from the local owner and device pages. On the owner page choose **Delegate a reviewed action**, the project, paired device (ID suffix), and a job or task.
2. Review the exact operation. **Issue one-time grant** does not change a task or launch anything. Copy only to the selected device. The grant expires within 60 seconds, and never outlives either active session.
3. On the paired device use **Confirm an owner grant → Show action → Confirm action**. Playback of the same valid grant returns the prior receipt and cannot repeat the effect. Private action pages and grants are never in the offline cache; the app never automatically submits or retries an action.

| Action | Actual effect |
| --- | --- |
| Cancel job | The existing atomic durable cancellation. A dispatched job receives a cancellation request, not a claim that its process has stopped. |
| Requeue task | Returns the exact failed/interrupted/blocked task to the queue if the same attempt and definition are still current, budget remains and no durable job or uncertain cleanup owns it. Does not launch a worker. |
| Approve checkpoint | Records only the human approval for an already verified exact Git checkpoint, green proof and independent reviewer recommendation. Does not create proof, merge or deploy. Existing local reviewer labels are not enterprise identity verification. |

Owner cookie, CSRF and explicit confirmation are required to issue. Bound project registration, policy, device generation, owner session, exact reviews and expiry are rechecked at confirmation. The ledger records only a digest of the grant; mutation and receipt commit or roll back together. Revocation, project rebinding, device rotation, signer restart and stale reviews invalidate outstanding authority. Store the owner and device contexts separately. Explicitly copying a grant places it in the OS clipboard; do not use shared clipboard services. Physical iOS/Android and real network delivery are not exercised.

## Ordinary local browser coverage

The existing mobile endpoint keeps reviewed actions outside the static-only PWA
cache, consistent with the [Service Workers secure-context model](https://www.w3.org/TR/service-workers/).
The [Playwright emulation documentation](https://playwright.dev/docs/emulation)
distinguishes simulated viewport/touch from physical hardware. The independent
`test_mobile_actions` Chromium/WebKit cases use a real approved disposable Git
fixture, owner/device UI click paths for accept/requeue/cancel, and verify
persistent native state/three consumed grants after the browser closes. Run with
`AGENTHQ_TEST_MOBILE_UI=1` and a locally installed `PLAYWRIGHT_MODULE`.
No physical iPhone, Android installation or public-network claim follows.
