"""Read-only inventory of shipped Agent HQ capabilities, not user permissions.

No model calls, subprocesses, private config/session reads, or dynamic discovery.
A local executable or installer receipt is a presence check, never proof that
Codex can run, that MCP is connected, or that a user granted access.
"""
from contextlib import ExitStack
import base64
import binascii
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
SKILLS = ('agent-hq', 'architecture-boundary', 'backend-contract', 'crash-lab', 'debug-loop', 'docs-replay', 'frontend-state', 'performance-budget', 'review-before-done', 'security-pass', 'ship-checklist', 'spec-first', 'ui-design')
# Review and update this digest alongside deliberate changes to the historical
# example. A modified/replaced artifact is not silently described as checked in.
HISTORICAL_REPORT_SHA256 = "11da596451b8498ca55fc2b242c0bdd89b971b50b2d69c66eb4d687ca313001b"
HISTORICAL_REPORT = ("docs", "examples", "jinja-markupsafe", "report.json")
TOOLCHAIN_PINS = ("toolchain", "mcp-pins.json")
TOOLCHAIN_EVIDENCE = ("docs", "examples", "toolchain", "evidence.json")
# Review and update this digest alongside deliberate changes to the bundled
# synthetic evidence. Altered or missing artifacts fail closed.
TOOLCHAIN_EVIDENCE_SHA256 = "531c840b7184e3824278b09306abcd0ebfa29874661504babafc6a86466c1f28"
TOOLCHAIN_EVIDENCE_LIMIT = 256 * 1024
TOOLCHAIN_SCANNERS = (("Gitleaks", "gitleaks"), ("OSV-Scanner", "osv-scanner"),
                      ("Semgrep", "semgrep"))
_MCP_PACKAGES = ("@playwright/mcp", "chrome-devtools-mcp")
# The manifest also records runtime dependencies; only the two actual MCP
# server packages are surfaced as MCP pins. These are never installation or
# connection observations.
_PIN_PACKAGES = {
    "@playwright/mcp": ("Apache-2.0", "https://github.com/microsoft/playwright-mcp"),
    "chrome-devtools-mcp": ("BSD-3-Clause", "https://github.com/ChromeDevTools/chrome-devtools-mcp"),
    "axe-core": ("MPL-2.0", "https://github.com/dequelabs/axe-core"),
    "playwright": ("Apache-2.0", "https://github.com/microsoft/playwright"),
    "playwright-core": ("Apache-2.0", "https://github.com/microsoft/playwright"),
}
_NPM_REGISTRY = "https://registry.npmjs.org/"


def read_packaged(parts, limit):
    """Bounded read of regular files in this checkout, refusing symlink traversal.

    Callers supply fixed package-relative components only. Directory-relative
    opens prevent a symlink substitution between the checks and the read.
    """
    if not parts or any(not part or part in (".", "..") or "/" in part
                        or "\\" in part or "\x00" in part for part in parts):
        return None
    if getattr(sys, "frozen", False):
        from hq_embedded import ASSETS
        data = ASSETS.get(tuple(parts))
        return data if data is not None and len(data) <= limit else None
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


def _strict_object(raw):
    """Strict UTF-8 JSON object; reject duplicate keys and nonfinite values."""
    if raw is None:
        return None

    def pairs(items):
        result = {}
        for name, value in items:
            if name in result:
                raise ValueError("duplicate key")
            result[name] = value
        return result

    def nonfinite(_value):
        raise ValueError("nonfinite number")

    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=pairs,
                          parse_constant=nonfinite)
        # JSON may parse a very large exponent into infinity as well.
        json.dumps(data, allow_nan=False)
        return data if isinstance(data, dict) else None
    except (UnicodeError, ValueError, RecursionError):
        return None


def _valid_pin(name, record):
    if not isinstance(record, dict) or set(record) != {
            "version", "license", "repository", "tarball", "integrity"}:
        return False
    version = record["version"]
    if (not isinstance(version, str) or len(version) > 64
            or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:[-+][A-Za-z0-9.-]+)*", version)):
        return False
    license_id, repository = _PIN_PACKAGES[name]
    tarball = _NPM_REGISTRY + name + "/-/" + name.rsplit("/", 1)[-1] + "-" + version + ".tgz"
    if (record["license"] != license_id or record["repository"] != repository
            or record["tarball"] != tarball):
        return False
    integrity = record["integrity"]
    if not isinstance(integrity, str) or not re.fullmatch(r"sha512-[A-Za-z0-9+/]{86}==", integrity):
        return False
    try:
        return len(base64.b64decode(integrity[7:], validate=True)) == 64
    except (ValueError, binascii.Error):
        return False


def _mcp_pins():
    manifest = _strict_object(read_packaged(TOOLCHAIN_PINS, 16 * 1024))
    if (manifest is None or set(manifest) != {"schema", "registry", "packages"}
            or type(manifest["schema"]) is not int or manifest["schema"] != 1
            or manifest["registry"] != _NPM_REGISTRY):
        return []
    packages = manifest["packages"]
    if (not isinstance(packages, dict) or set(packages) != set(_PIN_PACKAGES)
            or not all(_valid_pin(name, packages[name]) for name in _PIN_PACKAGES)):
        return []
    return [{"name": name, "version": packages[name]["version"],
             "license": packages[name]["license"]} for name in _MCP_PACKAGES]


def _toolchain_evidence():
    result = {"available": False, "source": "bundled synthetic example",
              "report": None, "artifact_sha256": None}
    raw = read_packaged(TOOLCHAIN_EVIDENCE, TOOLCHAIN_EVIDENCE_LIMIT)
    if raw is None or hashlib.sha256(raw).hexdigest() != TOOLCHAIN_EVIDENCE_SHA256:
        return result
    # Only the exact reviewed artifact is eligible. No discovery, user path,
    # current scan, or external access. Evidence remains synthetic and local.
    data = _strict_object(raw)
    if (data is not None and set(data) == {"schema", "source", "security", "visual", "mcp"}
            and type(data["schema"]) is int and data["schema"] == 1
            and data["source"] == result["source"]
            and all(isinstance(data[key], dict) for key in ("security", "visual", "mcp"))
            and type(data["mcp"].get("model_calls")) is int and data["mcp"]["model_calls"] == 0):
        result.update(available=True, report=data, artifact_sha256=TOOLCHAIN_EVIDENCE_SHA256)
    return result


def _toolchain():
    return {"scanners": [{"name": label, "detected": shutil.which(command) is not None}
                         for label, command in TOOLCHAIN_SCANNERS],
            "node_detected": shutil.which("node") is not None,
            "mcp_pins": _mcp_pins(), "evidence": _toolchain_evidence()}


def snapshot(*, db_read=False):
    """Return local package metadata and non-sensitive presence observations."""
    from agenthq import providers, oidc_boundary
    return {
        "providers":providers.availability(),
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
            "oidc": oidc_boundary.availability(),
        },
        "crash_lab": _crash_lab(),
        "toolchain": _toolchain(),
    }
