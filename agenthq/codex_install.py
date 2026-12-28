"""Install ONLY this checkout's Codex MCP server and hook groups, never user data."""
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
NAME = "agent-hq"
EVENTS = ("SessionStart", "SessionEnd", "UserPromptSubmit", "PostToolUse", "Stop")
RECEIPT = "agent-hq-install.json"


def hook_config():
    command = "python3 " + shlex.quote(str(ROOT / "hooks/codex.py"))
    return {"hooks": {e: [{"hooks": [{"type": "command", "command": command, "timeout": 3 if e == "SessionEnd" else 15}]}]
                      for e in EVENTS}}


def _get(path, default):
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError(f"Refusing non-regular file: {path.name}")
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, UnicodeError) as exc:
        raise ValueError(f"Invalid JSON in {path.name}; no changes made") from exc


def _write(path, obj):
    with tempfile.NamedTemporaryFile("w", dir=str(path.parent), encoding="utf-8", delete=False) as out:
        file = Path(out.name)
        try:
            if path.exists():
                os.fchmod(out.fileno(), path.stat().st_mode & 0o777)
            json.dump(obj, out, ensure_ascii=False, indent=2)
            out.write("\n")
            out.flush()
            os.fsync(out.fileno())
            os.replace(str(file), str(path))
        finally:
            if file.exists():
                file.unlink()


def executable():
    path = shutil.which("codex")
    if path:
        return path
    if os.name == "posix":
        # Official per-user CLI installs may not be visible to a GUI's PATH.
        candidate = Path.home()/".local/bin/codex"
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    if sys.platform == "darwin":
        candidate = Path("/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex")
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def _codex(home, *args):
    exe = executable()
    if not exe:
        raise ValueError("Install the Codex CLI first; no MCP changes made.")
    # Run outside the user's current project so per-project MCP settings do not
    # masquerade as registrations owned by this global installer.
    try:
        r = subprocess.run([exe, "mcp", *args], cwd=str(home), timeout=15, capture_output=True,
                           text=True, env=dict(os.environ, CODEX_HOME=str(home)))
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError("Could not run 'codex mcp'; check the Codex installation.") from exc
    if r.returncode:
        # Never echo unrelated config or stderr (may contain user data).
        raise ValueError(f"'codex mcp {args[0]}' failed (exit {r.returncode}); check 'codex mcp --help'.")
    return r.stdout


def _registered(home):
    rows = json.loads(_codex(home, "list", "--json"))
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError("Unrecognized Codex MCP list response; left unchanged.")
    if any(row.get("name") == NAME for row in rows):
        return json.loads(_codex(home, "get", NAME, "--json"))
    return None


def _sha(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def _ours(server):
    t = server.get("transport", {})
    return (t.get("type") == "stdio" and t.get("command") in ("python3", sys.executable)
            and t.get("args") == [str(ROOT / "agenthq/codex_mcp.py")])


def configure(uninstall=False):
    import fcntl  # Only the macOS/Linux CLI manages Codex registrations.
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser().resolve()
    if uninstall and not home.exists():
        return "Not installed by Agent HQ. Nothing changed."
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Lock directory inode, not a removable lockfile. Serializes our installs on macOS/Linux.
    fd = os.open(str(home), os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        return _locked(home, uninstall)
    finally:
        os.close(fd)


def _locked(home, remove):
    hookpath, recpath = home / "hooks.json", home / RECEIPT
    # Codex writes its own config; do not ask it to follow a symlink.
    cfg = home / "config.toml"
    if cfg.is_symlink() or (cfg.exists() and not cfg.is_file()):
        raise ValueError("Refusing non-regular config.toml")
    receipt = _get(recpath, None)
    if remove and receipt is None:
        return "No Agent HQ install receipt. Left existing configuration and database untouched."
    if receipt is not None and (not isinstance(receipt, dict) or receipt.get("v") != 1
        or receipt.get("root") != str(ROOT) or not isinstance(receipt.get("hooks"), list)
        or not all(e in EVENTS for e in receipt["hooks"])):
        raise ValueError("Unrecognized or different-checkout Agent HQ install receipt; left unchanged.")
    if receipt is None:
        receipt = {"v": 1, "root": str(ROOT), "hooks": [], "mcp": None,
                   "created_hooks_file": not hookpath.exists()}
    data = _get(hookpath, {})
    if not isinstance(data, dict) or not isinstance(data.get("hooks", {}), dict):
        raise ValueError("Unsupported hooks.json format; existing configuration was not changed.")
    receipt.setdefault("created_hooks_key", "hooks" not in data)
    hooks = data.setdefault("hooks", {})
    if any(not isinstance(hooks.get(event, []), list) for event in EVENTS):
        raise ValueError("Unsupported hook list; existing configuration was not changed.")
    templates = hook_config()["hooks"]
    server = _registered(home)
    if not remove and server is not None and (not _ours(server) or
            (receipt["mcp"] and receipt["mcp"] != _sha(server))):
        raise ValueError("An existing or edited MCP server is named agent-hq. No changes made.")
    if remove:
        changed = False
        for event in receipt["hooks"]:
            if event in hooks and templates[event][0] in hooks[event]:
                hooks[event].remove(templates[event][0])
                # Keep preexisting empty arrays and all unrelated hooks.
                if not hooks[event] and event in receipt.get("created_events", []):
                    del hooks[event]
                changed = True
        if changed:
            if receipt["created_hooks_file"] and data == {"hooks": {}}:
                hookpath.unlink()
            else:
                if not hooks and receipt.get("created_hooks_key"):
                    data.pop("hooks")
                _write(hookpath, data)
        kept = bool(server and receipt["mcp"] and _sha(server) != receipt["mcp"])
        if server and receipt["mcp"] and not kept:
            _codex(home, "remove", NAME)
        recpath.unlink()
        return ("Uninstalled owned entries; preserved an edited MCP registration." if kept else
                "Uninstalled owned entries. Project data and unrelated settings were untouched.")

    for event, groups in templates.items():
        if event not in hooks:
            receipt.setdefault("created_events", []).append(event)
        entries = hooks.setdefault(event, [])
        # An existing equivalent command (manual v0.2 install included) belongs to its owner.
        own_command = groups[0]["hooks"][0]["command"]
        equivalent = any(isinstance(g, dict) and isinstance(g.get("hooks"), list) and
                         any(isinstance(h, dict) and h.get("command") == own_command for h in g["hooks"])
                         for g in entries)
        if not equivalent:
            entries.append(groups[0])
            if event not in receipt["hooks"]:
                receipt["hooks"].append(event)
    if server is None:
        _codex(home, "add", NAME, "--", "python3", str(ROOT / "agenthq/codex_mcp.py"))
        server = _registered(home)
        if not server or not _ours(server):
            raise ValueError("Codex did not report this checkout's stdio server. Check 'codex mcp list'.")
        receipt["mcp"] = _sha(server)
    # Write the ownership receipt before hooks so partial IO failures are reversible by uninstall.
    _write(recpath, receipt)
    if _get(hookpath, None) != data:
        _write(hookpath, data)
    return "Codex MCP and hooks configured. Restart Codex; review these hooks in /hooks before trusting them."
