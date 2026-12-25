"""agent-hq doctor: is the installation actually working? Hooks are silent by nature, so check."""
import json
import os
import shutil
import subprocess
import sys

from agenthq import core


def run(conn):
    ok = True

    def line(passed, what, hint=""):
        nonlocal ok
        ok = ok and passed is not False
        mark = {True: "ok  ", False: "FAIL", None: "warn"}[passed]
        print(f"[{mark}] {what}" + (f"\n       {hint}" if hint and passed is not True else ""))

    line(sys.version_info >= (3, 8), f"Python {sys.version.split()[0]}", "Python 3.8+ is required")
    git = shutil.which("git")
    line(bool(git), "Git found" if git else "Git not found; repository imports and Git proofs unavailable",
         "Install Git yourself, then run doctor again; no downloads were attempted.")
    line(True, f"Database {core.db_path()}")
    n = conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0]
    line(True if n else None, f"{n} projects tracked",
         "" if n else "Choose Projects → Import repository and enter one Git root; no home scan is needed")

    last = conn.execute("SELECT started_at,provider FROM sessions ORDER BY id DESC LIMIT 1").fetchone()
    line(True if last else None,
         f"Hooks fired, last {last[1]} session started {last[0]}" if last else "No sessions recorded yet",
         "" if last else "Start a Codex session with hooks enabled, then re-run doctor")

    srv = os.path.join(core.HERE, "codex_mcp.py")
    try:
        msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize",
                 "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                            "clientInfo": {"name": "doctor", "version": "0"}}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}]
        out = subprocess.run([sys.executable, srv], input="\n".join(json.dumps(m) for m in msgs),
                             capture_output=True, text=True, timeout=10).stdout
        tools = json.loads(out.strip().splitlines()[-1])["result"]["tools"]
        line(True, f"MCP server answers, {len(tools)} tools")
    except Exception as e:
        line(False, "MCP server did not answer", str(e)[:200])

    from agenthq import codex_install
    codex = shutil.which("codex")
    line(True if codex else None, "Codex CLI found" if codex else "Codex CLI not found; mission run unavailable")
    home = os.path.expanduser(os.environ.get("CODEX_HOME") or "~/.codex")
    receipt = os.path.isfile(os.path.join(home, codex_install.RECEIPT))
    line(True if receipt else None, "Codex installation receipt found" if receipt else
         "No installer receipt (plugin/manual install also supported; run agent-hq install for managed setup)")
    print("\nThis diagnostic checks the local MCP handshake, not model access, trust, billing, or mission proof.")
    print("\nAll good." if ok else "\nSomething is off, see FAIL lines above.")
    return 0 if ok else 1
