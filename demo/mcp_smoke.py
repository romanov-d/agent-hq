#!/usr/bin/env python3
"""Opt-in, model-free smoke test for separately installed pinned browser MCPs.

This test never installs packages, modifies MCP settings, or connects to an
existing browser profile. It executes reviewed local packages on a fixed local
fixture with dedicated temporary homes/profiles. Browser/network restrictions
are defense in depth, NOT a sandbox for untrusted third-party code or pages.
"""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import select
import shutil
import signal
import subprocess
import tempfile
import threading
import time


ROOT = Path(__file__).resolve().parents[1]
PROTOCOL = "2025-11-25"
PROOF = "LOCAL_MCP_PROOF_OK"
PAGE = b'''<!doctype html><html lang="en"><head><meta charset="utf-8">
<title>Agent HQ MCP fixture</title></head><body><main><h1>Agent HQ MCP fixture</h1>
<button id="verify" onclick="document.querySelector('#proof').textContent='LOCAL_MCP_PROOF_OK'">Verify local interaction</button>
<p id="proof" role="status">Waiting</p></main></body></html>'''
CHROME_FLAGS = ["--disable-background-networking", "--disable-component-update", "--disable-sync",
                "--no-first-run", "--no-default-browser-check"]
DEAD_PROXY = "http://127.0.0.1:9"
MAX_MESSAGE = 2 * 1024 * 1024


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        self.server.hits += 1
        data = PAGE if self.path == "/" else b""
        self.send_response(200 if self.path == "/" else 404)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; connect-src 'none'; base-uri 'none'")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class SmokeError(RuntimeError):
    pass


def require(condition, message):
    if not condition:
        raise SmokeError(message)


def _check_pins(prefix):
    pins = json.loads((ROOT / "toolchain/mcp-pins.json").read_text(encoding="utf-8"))["packages"]
    lock = json.loads((prefix / "package-lock.json").read_text(encoding="utf-8"))["packages"]
    modules = prefix / "node_modules"
    # This compares installed metadata and npm-lock integrity against reviewed
    # pins; npm validates archive checksums at installation. Not a file audit.
    for name, spec in pins.items():
        metadata = json.loads((modules / name / "package.json").read_text(encoding="utf-8"))
        recorded = lock.get("node_modules/" + name, {})
        require(metadata.get("name") == name and metadata.get("version") == spec["version"] and
                metadata.get("license") == spec["license"], "Unexpected installed identity for " + name)
        require(recorded.get("version") == spec["version"] and recorded.get("integrity") == spec["integrity"] and
                recorded.get("resolved") == spec["tarball"], "Unexpected npm lock pin for " + name)
    return modules, pins


class Client:
    def __init__(self, command, home, env):
        self.log = (home / "stderr.log").open("w+b")
        self.proc = subprocess.Popen(command, cwd=home, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=self.log, start_new_session=True)
        self.buf = bytearray()
        self.counter = 0

    def _send(self, obj):
        self.proc.stdin.write(json.dumps(obj, allow_nan=False).encode("utf-8") + b"\n")
        self.proc.stdin.flush()

    def request(self, method, params, timeout=40):
        self.counter += 1
        request_id = self.counter
        self._send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        deadline = time.monotonic() + timeout
        while True:
            while b"\n" not in self.buf:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not select.select([self.proc.stdout], [], [], remaining)[0]:
                    raise SmokeError("Timed out waiting for " + method)
                chunk = os.read(self.proc.stdout.fileno(), 65536)
                require(chunk, "MCP process closed before replying to " + method)
                self.buf.extend(chunk)
                require(len(self.buf) <= MAX_MESSAGE, "MCP response exceeded smoke-test bound")
            line, _, tail = self.buf.partition(b"\n")
            self.buf[:] = tail
            response = json.loads(line)
            if response.get("id") == request_id:
                require("error" not in response, "MCP protocol error for " + method)
                return response["result"]
            if "method" in response and "id" in response:
                # Explicitly decline server-initiated requests; no sampling,
                # credentials, or filesystem roots exposed to this MCP client.
                self._send({"jsonrpc":"2.0", "id":response["id"], "error":{"code":-32601,"message":"Not supported in smoke client"}})

    def initialize(self):
        hello = self.request("initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                             "clientInfo": {"name": "Agent HQ MCP smoke", "version": "1.0.0"}})
        require(hello.get("protocolVersion") == PROTOCOL, "Unexpected negotiated MCP protocol")
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        response = self.request("tools/list", {})
        require(not response.get("nextCursor"), "Unexpected paginated tools list in pinned package")
        names = {tool["name"] for tool in response["tools"]}
        return hello.get("serverInfo", {}), names

    def call(self, name, args=None):
        result = self.request("tools/call", {"name": name, "arguments": args or {}})
        text = "\n".join(c.get("text", "") for c in result.get("content", []) if c.get("type") == "text")
        # Only the fixed synthetic page is ever open. Bound error diagnostics.
        require(not result.get("isError"), name + " failed: " + text[:350])
        return text

    def close(self):
        try:
            if not self.proc.stdin.closed:
                self.proc.stdin.close()
            try:
                self.proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                os.killpg(self.proc.pid, signal.SIGTERM)
                try:
                    self.proc.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    os.killpg(self.proc.pid, signal.SIGKILL)
                    self.proc.wait(timeout=4)
            # Clean up only our newly created process group, never named/shared browsers.
            try:
                os.killpg(self.proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        finally:
            self.proc.stdout.close()
            self.log.close()


def _environment(home):
    return {"PATH": os.defpath, "HOME": str(home), "TMPDIR": str(home) + os.sep,
            "XDG_CACHE_HOME": str(home), "CI": "1", "CHROME_DEVTOOLS_MCP_NO_USAGE_STATISTICS": "1",
            "CHROME_DEVTOOLS_MCP_NO_UPDATE_CHECKS": "1", "PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD": "1",
            "PUPPETEER_SKIP_DOWNLOAD": "1", "HTTP_PROXY": DEAD_PROXY, "HTTPS_PROXY": DEAD_PROXY,
            "ALL_PROXY": DEAD_PROXY, "NO_PROXY": "127.0.0.1,localhost"}


def _run_playwright(node, modules, chrome, home, url):
    entry = modules / "@playwright/mcp/cli.js"
    config = home / "config.json"
    config.write_text(json.dumps({"browser": {"launchOptions": {"args": CHROME_FLAGS},
                                               "contextOptions": {"serviceWorkers": "block"}}}), encoding="utf-8")
    flags = ["--isolated", "--headless", "--ignore-roots", "--browser", "chrome", "--executable-path", str(chrome),
             "--proxy-server", DEAD_PROXY, "--proxy-bypass", "127.0.0.1,localhost", "--allowed-origins", url.rstrip("/"),
             "--timeout-navigation", "10000", "--output-dir", str(home), "--config", str(config), "--no-webmcp"]
    client = Client([node, str(entry), *flags], home, _environment(home))
    try:
        info, tools = client.initialize()
        expected = {"browser_navigate", "browser_snapshot", "browser_click", "browser_evaluate", "browser_close"}
        require(expected <= tools, "Playwright MCP missing required tools")
        client.call("browser_navigate", {"url": url})
        require("Agent HQ MCP fixture" in client.call("browser_snapshot"), "Playwright snapshot did not capture fixture")
        client.call("browser_click", {"element": "Verify local interaction", "target": "#verify"})
        actual = client.call("browser_evaluate", {"function": "() => document.querySelector('#proof').textContent"})
        require(PROOF in actual, "Playwright did not observe the click result")
        resources = client.call("browser_evaluate", {"function": "() => performance.getEntriesByType('resource').every(entry => new URL(entry.name).origin === location.origin) ? 'LOCAL_RESOURCES_ONLY' : 'EXTERNAL_RESOURCE'"})
        require("LOCAL_RESOURCES_ONLY" in resources, "Playwright page had an external resource")
        client.call("browser_close")
        return {"server_info": info, "tools_listed": len(tools), "browser_interaction": "pass", "local_resources_only": True}
    finally:
        client.close()


def _run_devtools(node, modules, chrome, home, url):
    entry = modules / "chrome-devtools-mcp/out/Default/gen/src/bin/chrome-devtools-mcp.js"
    flags = ["--isolated", "--headless", "--no-usage-statistics", "--no-performance-crux", "--no-page-id-routing",
             "--executablePath", str(chrome), "--proxyServer=" + DEAD_PROXY, "--allowedUrlPattern=" + url + "*",
             *["--chromeArg=" + flag for flag in CHROME_FLAGS]]
    client = Client([node, str(entry), *flags], home, _environment(home))
    try:
        info, tools = client.initialize()
        expected = {"new_page", "take_snapshot", "click", "evaluate_script", "list_pages", "close_page"}
        require(expected <= tools, "Chrome DevTools MCP missing required tools")
        client.call("new_page", {"url": url, "isolatedContext": "agenthq-disposable", "timeout": 10000})
        snap = client.call("take_snapshot")
        require("Agent HQ MCP fixture" in snap, "DevTools snapshot did not capture fixture")
        match = re.search(r'uid=([\w_-]+) button "Verify local interaction"', snap)
        require(match, "DevTools snapshot did not expose the synthetic button")
        client.call("click", {"uid": match.group(1)})
        actual = client.call("evaluate_script", {"function": "() => document.querySelector('#proof').textContent"})
        require(PROOF in actual, "DevTools did not observe the click result")
        resources = client.call("evaluate_script", {"function": "() => performance.getEntriesByType('resource').every(entry => new URL(entry.name).origin === location.origin) ? 'LOCAL_RESOURCES_ONLY' : 'EXTERNAL_RESOURCE'"})
        require("LOCAL_RESOURCES_ONLY" in resources, "DevTools page had an external resource")
        # The dedicated browser is owned by this MCP process; stdin EOF closes it.
        return {"server_info": info, "tools_listed": len(tools), "browser_interaction": "pass", "local_resources_only": True}
    finally:
        client.close()


def run(prefix, chrome, node):
    modules, pins = _check_pins(prefix)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Fixture)
    server.hits = 0
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_port}/"
    try:
        with tempfile.TemporaryDirectory(prefix="agenthq-mcp-smoke-") as temporary:
            root = Path(temporary)
            playwright_home = root / "playwright"
            playwright_home.mkdir()
            devtools_home = root / "devtools"
            devtools_home.mkdir()
            pw = _run_playwright(node, modules, chrome, playwright_home, url)
            cd = _run_devtools(node, modules, chrome, devtools_home, url)
        require(server.hits >= 2, "Fixture did not receive both visits")
        return {"schema": 1, "source": "synthetic-local", "protocol": PROTOCOL,
                "packages": {name: pin["version"] for name, pin in pins.items()},
                "playwright_mcp": pw, "chrome_devtools_mcp": cd, "fixture_requests": server.hits,
                "model_calls": 0, "axe_core": "installed metadata and lock checked; see Visual Proof for axe execution"}
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prefix", type=Path, required=True, help="separate directory with reviewed pinned npm install")
    parser.add_argument("--chrome", type=Path, required=True, help="path to existing Chrome browser executable (not profile)")
    parser.add_argument("--allow-execute", action="store_true", required=True, help="authorize reviewed local packages to execute")
    args = parser.parse_args()
    if os.name != "posix":
        parser.error("this bounded subprocess smoke currently supports Unix-like hosts")
    node = shutil.which("node")
    if not node:
        parser.error("Node.js is required")
    try:
        chrome = args.chrome.expanduser().resolve(strict=True)
        require(chrome.is_file() and os.access(chrome, os.X_OK), "Chrome executable is unavailable")
        result = run(args.prefix.expanduser().resolve(strict=True), chrome, node)
        print(json.dumps(result, indent=2, allow_nan=False))
    except (OSError, ValueError, KeyError, TypeError, SmokeError, subprocess.SubprocessError) as exc:
        print(json.dumps({"status": "error", "reason": str(exc)[:500]}))
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
