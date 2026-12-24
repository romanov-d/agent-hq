# Visual Proof (experimental local tool)

Visual Proof captures actual browser screenshots, measured layout/keyboard checks and optional accessibility and pixel-difference evidence. It does not evaluate visual taste or use a model. It is an optional toolchain alongside Agent HQ; the core Python dashboard does not require Node, Playwright, or a new hosted account.

## Run the experiment

Use Node.js 20+ and a trusted, locally available Playwright package with Chromium/WebKit already installed. No dependency is downloaded by Visual Proof. Pin dependency and browser versions in the project that runs tests, or explicitly point to the installed package:

```sh
export PLAYWRIGHT_MODULE=/absolute/path/to/node_modules/playwright
node demo/visual_proof_demo.cjs NEW_DIRECTORY --allow-execute
```

The command writes only to a new directory and starts a disposable loopback HTTP server. The first page intentionally contains horizontal overflow, short form fields, an unlabeled input and an incorrect Tab sequence. The second fixes them. The demo asserts the observed red and green results in **both** browsers; no private data, external page or model is involved. Keyboard testing checks one actual focus transition between text inputs (not general keyboard accessibility). Browser profiles are fresh process-local contexts, not the user's browser.

Optional: supply pinned local `axe-core` and `pngjs` packages to run the extra checks (no CDN or package installation):

```sh
export AXE_CORE_MODULE=/absolute/path/to/node_modules/axe-core
export PNGJS_MODULE=/absolute/path/to/node_modules/pngjs
node demo/visual_proof_demo.cjs ANOTHER_NEW_DIRECTORY --allow-execute --axe --diff
```

The demo uses its generated green fixture as the comparison baseline. The `--diff` run verifies unchanged output in the same environment and a detected regression against that baseline. This is a controlled synthetic exercise, not a claim that a real project's design has been approved.

## Check your own trusted local fixture

Create a manifest, for example `visual-proof.json`:

```json
{
  "schema": 1,
  "url": "http://127.0.0.1:8080/settings",
  "browser": "chromium",
  "width": 390,
  "height": 844,
  "theme": "light",
  "min_input_height": 40,
  "keyboard": {"start": "#display-name", "expected": "#workspace", "key": "Tab"},
  "axe": true
}
```

`keyboard`, `axe`, `min_input_height` and `baseline` are optional. `keyboard.key` is restricted to `Tab`, `Shift+Tab` or `Escape`; selectors are explicit and a passing transition checks real browser focus. Input height is measured for visible enabled standard text inputs, selects and textareas; it is not the size of every control or a WCAG requirement. Defaults are 40 CSS pixels at widths ≤800 and 32 otherwise. Viewport width is 320–1920 CSS pixels, height 320–1800; theme must be `light` or `dark`, browser `chromium` or `webkit`.

```sh
bin/agent-hq visual-proof run visual-proof.json --output NEW_DIRECTORY --allow-execute
```

The CLI delegates to the checked-in local `toolchain/visual-proof.cjs` runner using the installed Node.js executable, without a shell or creating an Agent HQ database. It neither installs dependencies nor opens a hosted account. The equivalent direct invocation is `node toolchain/visual-proof.cjs --manifest visual-proof.json --output NEW_DIRECTORY --allow-execute`.

Output `report.json` records browser/version, viewport, reduced motion, actual loopback URL, manifest SHA-256, main document response SHA-256, measured overflow/field heights, keyboard result, counts of request failures/HTTP errors/console errors/page exceptions and SHA-256 of `actual.png`. It deliberately omits console messages, request URLs, field values and selector details. Screenshot bytes can still contain anything displayed by the page: use synthetic fixtures and inspect artifacts before sharing them. Timezone UTC, locale en-US, device scale 1, reduced motion and screenshot animation/caret handling improve repeatability. They cannot guarantee identical rendering across machines or nondeterministic applications.

Use a new output directory for each experiment. To compare with an **already reviewed and approved** PNG, set `"baseline": "./approved.png"` (absolute path or relative to the manifest). Visual Proof reads it without modifying it. With `pngjs` available it compares decoded RGBA values exactly, reports changed-pixel count/fraction, and saves `diff.png` with highlighted changes and a SHA-256. A size mismatch is a failed comparison with both dimensions reported, not an invented ratio. If the decoder is unavailable, the check reports `unsupported`; it never simulates a pass. Review the baseline/current/diff rather than automatically replacing an approved baseline. Pixel differences alone cannot establish visual quality, and no new baseline is promoted by this tool.

With `axe: true` and a trusted local axe-core package, WCAG-tagged automated checks execute on the rendered page. The report lists rule IDs, severity, node counts, incomplete checks and the number of passing rules; no DOM snippet or private content is copied to the report. An accessibility `pass` means this scan returned no violations, not that all WCAG criteria were met. Missing axe-core, an unavailable requested check, or execution failures are explicit, not green.

Exit codes: `0` declared checks passed (unrequested checks remain unrequested); `1` measured failure; `2` setup/manifest/permission error; `3` incomplete execution or requested check unavailable. When a report contains mixed results, inspect individual statuses; an incomplete run may also contain measured failures.

## Scope and limitations

- Execute only after explicitly trusting the disposable local page, its code, content, and optional installed packages. The runner is **not an OS/network sandbox**. Never point it at production/customer data, credentials, the personal browser profile or an untrusted local app.
- Requires an explicit unprivileged `http://127.0.0.1:PORT/path` without credentials/query parameters. Do not put secrets in paths or fragments. The fresh browser context intercepts HTTP requests, permits only same-origin GET/HEAD and blocks redirects, external requests, WebSocket connections and service workers. These are best-effort browser guards, not guarantees against hostile code or every browser side channel; loopback GETs themselves can have application side effects.
- The document hash identifies the observed main response, not the entire deployed site, all dependent resources, or an authenticated Git commit. The report does not attest that a particular revision was served, or sign its evidence. Record the trusted server's checkout/build separately when using this in a release review.
- Chromium and WebKit automation is not physical iPhone Safari or proof of native UI behavior. Pixel equivalence, narrow overflow checks and automated axe results cannot prove design quality, all flows or readiness. Review actual screenshots, manual accessibility, keyboard behavior and device tests separately.

Run the test suite without a browser package for setup/validation tests, or with an explicitly configured local package to additionally exercise the real Chromium boundary checks:

```sh
node --test tests/test_visual_proof.cjs
```

See the [Playwright visual comparison documentation](https://playwright.dev/docs/test-snapshots) and [Playwright accessibility testing guide](https://playwright.dev/docs/accessibility-testing) for established visual regression and a11y workflows.
