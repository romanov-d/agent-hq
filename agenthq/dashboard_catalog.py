"""Read-only inventory of shipped Agent HQ capabilities, not user permissions.

No model calls, subprocesses, private config/session reads, or dynamic discovery.
A local executable or installer receipt is a presence check, never proof that
Codex can run, that MCP is connected, or that a user granted access.
"""
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys

from . import codex_install, mcp_server


ROOT = Path(__file__).resolve().parents[1]
SKILLS = ("agent-hq", "crash-lab", "debug-loop", "review-before-done",
          "security-pass", "ship-checklist", "spec-first", "ui-design")
# Review and update this digest alongside deliberate changes to the historical
# example. A modified/replaced artifact is not silently described as checked in.
HISTORICAL_REPORT_SHA256 = "11da596451b8498ca55fc2b242c0bdd89b971b50b2d69c66eb4d687ca313001b"
HISTORICAL_REPORT = ("docs", "examples", "jinja-markupsafe", "report.json")


def read_packaged(parts, limit):
    """Bounded read of regular files in this checkout, refusing symlink traversal.

    Callers supply fixed package-relative components only. Directory-relative
    opens prevent a symlink substitution between the checks and the read.
    """
    if not parts or any(not part or part in (".", "..") or "/" in part
                        or "\\" in part or "\x00" in part for part in parts):
        return None
    try:
        # The supported CLI systems are macOS/Linux. Fail closed if safe
        # directory-relative opens are not available.
        directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        file_flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        with ExitStack() as cleanup:
            fd = os.open(ROOT, directory_flags)
            cleanup.callback(os.close, fd)
            for part in parts[:-1]:
                fd = os.open(part, directory_flags, dir_fd=fd)
                cleanup.callback(os.close, fd)
            file_fd = os.open(parts[-1], file_flags, dir_fd=fd)
            cleanup.callback(os.close, file_fd)
            info = os.fstat(file_fd)
            if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
                return None
            with os.fdopen(file_fd, "rb", closefd=False) as handle:
                data = handle.read(limit + 1)
            return data if len(data) <= limit else None
    except (OSError, ValueError, AttributeError, NotImplementedError):
        return None


def _json(parts, limit):
    raw = read_packaged(parts, limit)
    if raw is None:
        return None
    try:
        value = json.loads(raw.decode("utf-8"))
        return value if isinstance(value, dict) else None
    except (UnicodeError, ValueError, RecursionError):
        return None


def _version():
    plugin = _json(("plugin.json",), 16 * 1024)
    version = plugin.get("version") if plugin else None
    if isinstance(version, str) and len(version) <= 64 and re.fullmatch(
            r"[0-9]+\.[0-9]+\.[0-9]+(?:[-+][A-Za-z0-9.-]+)*", version):
        return version
    return None


def _skills():
    catalog = []
    for name in SKILLS:
        raw = read_packaged(("skills", name, "SKILL.md"), 16 * 1024)
        if raw is None:
            continue
        try:
            lines = raw.decode("utf-8").splitlines()
        except UnicodeError:
            continue
        if not lines or lines[0] != "---":
            continue
        try:
            end = lines.index("---", 1)
        except ValueError:
            continue
        attributes = {}
        for line in lines[1:end]:
            key, sep, value = line.partition(":")
            if not sep or key not in ("name", "description") or key in attributes:
                # Shipped skills use a tiny, intentionally strict subset of
                # frontmatter; do not make a general-purpose YAML parser.
                attributes = {}
                break
            attributes[key] = value.strip()
        description = attributes.get("description", "")
        if attributes.get("name") != name or not 1 <= len(description) <= 2048:
            continue
        catalog.append({"name": name, "description": description,
                        "content": "\n".join(lines[end + 1:]).strip(),
                        "status": "bundled"})
    return catalog


def _hooks():
    doc = _json(("hooks", "codex-hooks.json"), 32 * 1024)
    hooks = doc.get("hooks") if doc else None
    return [name for name in codex_install.EVENTS
            if isinstance(hooks, dict) and isinstance(hooks.get(name), list)
            and hooks[name]]


def _receipt_present():
    # Presence only: never open, parse, resolve or disclose the receipt path.
    home = Path(os.path.expanduser(os.environ.get("CODEX_HOME") or "~/.codex"))
    try:
        return stat.S_ISREG((home / codex_install.RECEIPT).lstat().st_mode)
    except OSError:
        return False


def _crash_lab():
    result = {"available": False, "provenance": "checked-in historical example",
              "runtime_run": False, "artifact_sha256": None, "report": None}
    raw = read_packaged(HISTORICAL_REPORT, 64 * 1024)
    if raw is None or hashlib.sha256(raw).hexdigest() != HISTORICAL_REPORT_SHA256:
        return result
    # The exact reviewed artifact is the only allowed report source; do not
    # search a workspace, an output directory or an environment variable.
    report = json.loads(raw.decode("utf-8"))
    result.update(available=True, artifact_sha256=HISTORICAL_REPORT_SHA256,
                  report={key: report[key] for key in
                          ("schema", "title", "source", "manifest_sha256",
                           "producer_checks", "rows")})
    return result


def snapshot(*, db_read=False):
    """Return local package metadata and non-sensitive presence observations."""
    return {
        "version": _version(),
        "skills": _skills(),
        "tools": [{"name": t["name"], "description": t["description"]}
                  for t in mcp_server.TOOLS],
        "hooks": _hooks(),
        "checks": {
            "codex_cli": shutil.which("codex") is not None,
            "managed_receipt": _receipt_present(),
            "git": shutil.which("git") is not None,
            "python": sys.version_info >= (3, 8),
            "db": db_read is True,
            "model_access": "unverified",
        },
        "crash_lab": _crash_lab(),
    }
