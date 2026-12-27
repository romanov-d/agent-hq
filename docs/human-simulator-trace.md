# Private Human Simulator trace

The existing Human Simulator journey and required proof gate are unchanged. A reviewed local static fixture can optionally produce an actual Playwright trace for debugging. Use synthetic input and a self-contained fixture only. DOM snapshots, screenshots, action logs and network resources may contain sensitive content, even with source-file capture disabled. Never attach these ZIPs to public issues, commit them, or send them to a model. This is not a new verification bar or a release authorization.

1. Review the exact journey manifest and SHA-256. Use an existing selected registration and current attempt. Choose a new output directory inside an existing owner-only directory outside any Git repository (`mkdir -m 700`).
2. Explicitly collect the private trace (never binds the required gate):

```sh
bin/agent-hq qa trace ATTEMPT MANIFEST --sha256 REVIEWED_MANIFEST_SHA256 \
  --output /absolute/private-parent/new-observation --allow-execute --allow-private-trace
```

3. `trace-receipt.json` records actual engine/version and SHA-256/size of every retained native trace, linked to the exact recorded supplemental journey receipt. `recorded` means trace artifact available, **not** that the journey passed. Each trace uses a new local browser/context; retained ZIPs are capped at 16 MiB per case with bounded member/expanded metadata, a temporary-directory monitor and the existing owned runner timeout. Temporary monitoring is not a hard OS disk quota. No additional capture occurs by default. Recheck local bytes and ledger binding before viewing:

```sh
bin/agent-hq qa trace-check /absolute/private-parent/new-observation \
  --receipt-sha256 TRACE_RECEIPT_SHA256
```

4. Select one recorded relative file listed in the checked receipt, e.g. `candidate/case-01/trace.zip`. Use your reviewed installed Playwright CLI's native local viewer (no package download or remote URL):

```sh
node /path/to/installed/playwright/cli.js show-trace /absolute/private-parent/new-observation/candidate/case-01/trace.zip
```

The viewer is a separate local user action, not an HQ server route or upload. Preserve the private directory's permissions. Unknown/missing trace evidence remains incomplete. The raw trace never appears in HQ's database, project dashboard or review export. Playwright context tracing does not itself record all assertions; the existing typed journey result is the measured assertion evidence. For an explicitly required journey use the existing `review declare` and `qa collect ... --bind-gate` on the exact approved manifest, separately.

Upstream: [Playwright Trace Viewer](https://playwright.dev/docs/trace-viewer), [Tracing API](https://playwright.dev/docs/api/class-tracing), [license](https://github.com/microsoft/playwright/blob/v1.65.2/LICENSE), [trace privacy discussion](https://github.com/microsoft/playwright/issues/19992).
