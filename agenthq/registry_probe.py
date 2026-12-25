"""Explicit, metadata-only MCP discovery. No tools/call, redirects, SSE or arbitrary commands."""
import http.client
import json
from pathlib import Path
import re
import socket
import threading
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit

from . import core, registry

VERSION = "2025-03-26"
LIMIT = 64 * 1024
INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
    "protocolVersion": VERSION, "capabilities": {}, "clientInfo": {"name": "agent-hq-registry", "version": "1.0.0"}}}
READY = {"jsonrpc": "2.0", "method": "notifications/initialized"}
LIST = {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}


def _result(raw, request_id):
    val = registry.packaged._strict_object(raw)
    if (not val or val.get("jsonrpc") != "2.0" or type(val.get("id")) is not int or
            val["id"] != request_id or "error" in val or not isinstance(val.get("result"), dict)):
        raise ValueError("invalid MCP discovery response")
    return val["result"]


def _check_init(raw):
    obj = _result(raw, 1)
    caps, peer = obj.get("capabilities"), obj.get("serverInfo")
    if (obj.get("protocolVersion") != VERSION or not isinstance(caps, dict)
            or not isinstance(caps.get("tools"), dict) or not isinstance(peer, dict)
            or not all(isinstance(peer.get(k), str) and 0 < len(peer[k]) <= 128 for k in ("name", "version"))):
        raise ValueError("peer did not negotiate the supported tools protocol")


def _tool_names(raw):
    obj = _result(raw, 2)
    tools = obj.get("tools")
    if not isinstance(tools, list) or len(tools) > 256 or "nextCursor" in obj:
        raise ValueError("invalid or paginated tool catalog (not recorded)")
    names = [t.get("name") if isinstance(t, dict) else None for t in tools]
    if (any(not isinstance(n, str) or not re.fullmatch(r"[a-zA-Z0-9._-]{1,64}", n) for n in names)
            or len(set(names)) != len(names)):
        raise ValueError("unrecognized tool identifiers")
    return sorted(names)


def _stdio(source_digest):
    """Only our checked-in Python server, no user command, env, model, hooks or DB operations."""
    files, actual = registry.stdio_sources()
    if actual != source_digest:
        raise ValueError("bundled MCP source changed after review")
    with tempfile.TemporaryDirectory() as work:
        package = Path(work) / "agenthq"
        package.mkdir()
        for name, data in files.items():
            (package / name).write_bytes(data)
        result = subprocess.run([sys.executable, "-I", "-B", str(package / "mcp_server.py")], input=b"".join(
            json.dumps(m).encode() + b"\n" for m in (INIT, READY, LIST)), capture_output=True,
            cwd=work, env={"HOME": work, "AGENTHQ_DB": str(Path(work) / "fixture.db")},
            timeout=5, check=False)
    if result.returncode or len(result.stdout) > LIMIT:
        raise ValueError("bundled stdio discovery failed")
    lines = result.stdout.splitlines()
    if len(lines) != 2:
        raise ValueError("unexpected stdio response count")
    _check_init(lines[0])
    return _tool_names(lines[1])


def _http(address):
    port = urlsplit(registry.endpoint(address)).port
    session = None

    def send(message, initialized=False):
        nonlocal session
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
        # A socket timeout alone allows a peer to dribble bytes indefinitely.
        timer = None
        try:
            conn.connect()
            sock = conn.sock
            def expire():
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            timer = threading.Timer(3.0, expire)
            timer.daemon = True
            timer.start()
            headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
            if initialized:
                headers["MCP-Protocol-Version"] = VERSION
            if session:
                headers["Mcp-Session-Id"] = session
            conn.request("POST", "/mcp", json.dumps(message).encode(), headers)
            resp = conn.getresponse()
            if "id" not in message and resp.status == 202:
                return None
            if resp.status != 200 or resp.getheader("Content-Type", "").split(";")[0].strip() != "application/json":
                raise ValueError("expected MCP JSON response; redirects, auth and SSE are not followed")
            if message.get("id") == 1 and resp.getheader("Mcp-Session-Id") is not None:
                token = resp.getheader("Mcp-Session-Id")
                if not re.fullmatch(r"[!-~]{1,192}", token):
                    raise ValueError("invalid MCP session id")
                session = token
            data = resp.read(LIMIT + 1)
            if len(data) > LIMIT:
                raise ValueError("catalog response exceeds size limit")
            return data
        finally:
            if timer is not None:
                timer.cancel()
            conn.close()

    _check_init(send(INIT))
    if send(READY, True) is not None:
        raise ValueError("peer did not acknowledge the notification")
    return _tool_names(send(LIST, True))


def probe(conn, project, ref, approve, project_token=None):
    if approve is not True:
        raise ValueError("discovery requires --approve-listing")
    item = next((x for x in registry.inspect(conn, project, expected_token=project_token)["entries"] if x["ref"] == ref), None)
    if not item or item["kind"] != "mcp" or item["status"] != "enabled":
        raise ValueError("pin and enable a reviewed project profile first")
    try:
        names = _stdio(item["source_sha256"]) if item["transport"] == "stdio" else _http(item["endpoint"])
    except (OSError, http.client.HTTPException, subprocess.SubprocessError) as exc:
        raise ValueError("MCP discovery failed; no tool call or successful observation recorded") from exc
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        registry._project(conn, project, project_token)
        cur = conn.execute("""UPDATE registry_pins SET listed_at=?, tools=?
            WHERE project_id=? AND project_token=? AND ref=? AND enabled=1 AND revision=?""",
                           (core.now(), json.dumps(names), project, project_token, ref, item["revision"]))
        if cur.rowcount != 1:
            raise ValueError("profile changed during discovery; result discarded")
    return {"tool_names": names, "observation": "initialize + tools/list", "tool_executed": False}
