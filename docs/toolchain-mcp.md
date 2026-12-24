# Optional browser MCP toolchain

Agent HQ's existing local core does not need Node, a browser or these MCPs. These are separately installed **upstream** tools for opted-in web development diagnostics; installing Agent HQ does not download them, add them to a client, or access an existing browser session. They are not a claim that Agent HQ can automatically fix a bug or that a model has used the tools.

## Reviewed pins

Package | Exact version | Upstream / license | Intended use
--- | --- | --- | ---
`@playwright/mcp` | `0.0.88` | [Microsoft Playwright MCP](https://github.com/microsoft/playwright-mcp), Apache-2.0 | Browser navigation, accessibility snapshots, interactions and screenshots
`chrome-devtools-mcp` | `1.17.0` | [Chrome DevTools MCP](https://github.com/ChromeDevTools/chrome-devtools-mcp), BSD-3-Clause | Browser diagnostics, DOM and network/console inspection
`axe-core` | `4.14.1` | [Deque axe-core](https://github.com/dequelabs/axe-core), MPL-2.0 | Optional deterministic accessibility checks in [Visual Proof](visual-proof.md), not itself an MCP server

The exact npm registry tarballs, SHA-512 npm integrity values and Playwright's transitive runtime pins are recorded in [`toolchain/mcp-pins.json`](../toolchain/mcp-pins.json). The selected Playwright MCP pulls **`playwright` and `playwright-core` 1.67.0-alpha-2026-12-17**: this is a prerelease runtime dependency of that published MCP package, not the stable Playwright browser-test version you may already have elsewhere. Review dependencies and their upstream licenses before execution. These pins are a tested snapshot, not an instruction to keep running old software indefinitely; review updates explicitly.

## Local install, only if you choose

Requires an existing compatible Node/npm and Chrome executable. The smoke below was tested with Node 25.9.0, Chrome 159.0.8154.113 and macOS. Chrome DevTools' origin allowlist flag requires Chrome 149 or later. No browser is downloaded by these steps.

From a shell, create a private disposable directory. This example contacts only the official npm registry for package metadata and archives, does not read your ordinary npm configuration, and disables package scripts and automatic browser downloads:

```sh
PREFIX="$(mktemp -d "${TMPDIR:-/tmp}/agenthq-mcp.XXXXXXXX")"
printf '%s\n' '{"name":"agenthq-disposable-mcp-smoke","version":"0.0.0","private":true}' > "$PREFIX/package.json"
: > "$PREFIX/user.npmrc"
: > "$PREFIX/global.npmrc"
(
  cd "$PREFIX" || exit 1
  env -i PATH="$PATH" HOME="$PREFIX" \
    NPM_CONFIG_USERCONFIG="$PREFIX/user.npmrc" \
    NPM_CONFIG_GLOBALCONFIG="$PREFIX/global.npmrc" \
    NPM_CONFIG_CACHE="$PREFIX/npm-cache" \
    NPM_CONFIG_REGISTRY=https://registry.npmjs.org/ \
    PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 PUPPETEER_SKIP_DOWNLOAD=true \
    npm install --ignore-scripts --no-audit --no-fund --save-exact --omit=optional \
      @playwright/mcp@0.0.88 chrome-devtools-mcp@1.17.0 axe-core@4.14.1
)
printf 'Local tool prefix: %s\n' "$PREFIX"
```

Keep the generated `package-lock.json`; the smoke checks identity, version, license and recorded integrity against the reviewed pins. npm checks downloaded archive integrity; matching metadata is not a full supply-chain or installed-file audit. Never commit `node_modules`, personal browser profiles, caches, or credentials into your project. Never globally install these tools as a side effect of the Agent HQ workflow.

## Actually verify both MCP servers

From the Agent HQ repository root, after reviewing the fetched packages:

```sh
python3 demo/mcp_smoke.py \
  --prefix "$PREFIX" \
  --chrome '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' \
  --allow-execute
```

Replace the Chrome executable with your machine's existing trusted binary if needed. The smoke currently supports Unix-like hosts. It runs each server as a fresh stdio process, with a temporary home and isolated headless Chrome profile; it does not open your regular Chrome windows or use remote debugging attachment. It negotiates MCP `2025-11-25`, actually requests `tools/list`, navigates to a generated loopback-only HTML fixture, snapshots it, clicks a real button and reads `LOCAL_MCP_PROOF_OK` from the DOM. It confirms the page's observed resources are same-origin. A closed proxy plus loopback bypass, origin restrictions, no third-party page resources, disabled background network flags and Chrome DevTools telemetry/CrUX/update checks reduce unintended traffic. These defenses are **not** an OS-level network or filesystem sandbox. Run reviewed code only in an appropriately isolated environment.

Observed on the tested pins:

- Playwright MCP: 25 tools listed, local navigation/snapshot/click/DOM verification passed. Its server identifies its Playwright runtime version, not the npm MCP package version.
- Chrome DevTools MCP: 38 tools listed, local navigation/snapshot/click/DOM verification passed.
- Both observed local resources only; fixture received two page requests. No model calls, accounts or real-profile attachment. No test-profile processes remained after the run. `axe-core` package metadata and lock were checked; see Visual Proof for actual axe rule execution.

The counts are observations of these versions, not promises of future catalog sizes. Missing binaries, wrong pins, protocol errors, incompatible Chrome or failed interactions give a nonzero exit; a successful handshake alone does not count as a browser test.

## Optional, manual Codex registration

Do **not** auto-add these servers. After the smoke and source review, the user may adapt the following local-only project-scoped configuration, following [Codex's MCP documentation](https://developers.openai.com/codex/mcp). Keep the config private if absolute paths reveal your environment. Use the actual installed executable paths; create separate new private working/home directories for the two servers. Choose your own trusted development server port replacing `49380` everywhere. The executable examples assume macOS. Do not copy credentials or existing browser storage into either server home.

For Playwright, write an optional `playwright-local.json` in its review directory to limit startup features:

```json
{
  "browser": {
    "launchOptions": {"args": ["--disable-background-networking", "--disable-component-update", "--disable-sync", "--no-first-run", "--no-default-browser-check"]},
    "contextOptions": {"serviceWorkers": "block"}
  }
}
```

Example `[mcp_servers.*]` blocks, for manual review and opt-in (replace every `/absolute/...` placeholder):

```toml
[mcp_servers.hq-playwright-local]
command = "/absolute/node"
cwd = "/absolute/new-playwright-home"
args = ["/absolute/prefix/node_modules/@playwright/mcp/cli.js", "--isolated", "--headless", "--ignore-roots", "--browser", "chrome", "--executable-path", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "--allowed-origins", "http://127.0.0.1:49380", "--proxy-server", "http://127.0.0.1:9", "--proxy-bypass", "127.0.0.1,localhost", "--no-webmcp", "--config", "/absolute/new-playwright-home/playwright-local.json"]
required = false
default_tools_approval_mode = "prompt"
enabled_tools = ["browser_navigate", "browser_snapshot", "browser_click", "browser_console_messages", "browser_network_requests", "browser_take_screenshot", "browser_close"]
env_vars = []
[mcp_servers.hq-playwright-local.env]
HOME = "/absolute/new-playwright-home"
TMPDIR = "/absolute/new-playwright-home/"
CI = "1"

[mcp_servers.hq-devtools-local]
command = "/absolute/node"
cwd = "/absolute/new-devtools-home"
args = ["/absolute/prefix/node_modules/chrome-devtools-mcp/out/Default/gen/src/bin/chrome-devtools-mcp.js", "--isolated", "--headless", "--executablePath", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "--no-usage-statistics", "--no-performance-crux", "--no-page-id-routing", "--allowedUrlPattern=http://127.0.0.1:49380/*", "--proxyServer=http://127.0.0.1:9", "--chromeArg=--disable-background-networking", "--chromeArg=--disable-component-update", "--chromeArg=--disable-sync", "--chromeArg=--no-first-run", "--chromeArg=--no-default-browser-check"]
required = false
default_tools_approval_mode = "prompt"
enabled_tools = ["new_page", "take_snapshot", "click", "list_console_messages", "list_network_requests", "take_screenshot", "list_pages", "close_page"]
env_vars = []
[mcp_servers.hq-devtools-local.env]
HOME = "/absolute/new-devtools-home"
TMPDIR = "/absolute/new-devtools-home/"
CI = "1"
CHROME_DEVTOOLS_MCP_NO_USAGE_STATISTICS = "1"
CHROME_DEVTOOLS_MCP_NO_UPDATE_CHECKS = "1"
```

The client config is an example, not a test of a signed-in Codex session. It deliberately omits unsafe arbitrary code-evaluation, file upload and remote/network tools; tools exposed by a more permissive configuration are powerful. Review your client's effective permissions and environment. Playwright documents that its origin restriction does not enforce redirects or constitute a security boundary. Do not enable extension/auto-connect, attach a real Chrome profile, pass storage state, grant blanket filesystem access, or disable browser sandbox protections. For optional Chrome DevTools analytics and update settings, see its [privacy section](https://github.com/ChromeDevTools/chrome-devtools-mcp#usage-statistics). No account or API key is required to run the synthetic smoke.
