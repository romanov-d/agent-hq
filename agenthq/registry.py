"""Reviewed, project-local skill pins and MCP profiles. Nothing here executes tools."""
import hashlib
import json
import re
import uuid
from urllib.parse import urlsplit

from . import dashboard_catalog as packaged

MANIFEST = ("toolchain", "registry.json")
SCOPES = {"workspace:read", "metadata:read", "fixture:write"}
KINDS = {"skill", "mcp"}
UNSET = object()
OPS = {"pin", "enable", "disable", "uninstall"}
SHA = re.compile(r"[0-9a-f]{64}")
SEMVER = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")
ID = re.compile(r"[a-z][a-z0-9-]{0,40}")


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _json(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def stdio_sources():
    # Fixed import closure for initialize/tools/list only. No plugin discovery.
    files = {name: packaged.read_packaged(("agenthq", name), 256 * 1024)
             for name in ("__init__.py", "core.py", "mcp_server.py")}
    if any(data is None for data in files.values()):
        raise ValueError("bundled MCP source unavailable")
    return files, _digest(_json({name: _digest(data) for name, data in files.items()}).encode())


def catalog(include_instructions=False):
    """Only exact bundled bytes can be pinned; no dynamically discovered files."""
    doc = packaged._strict_object(packaged.read_packaged(MANIFEST, 32768))
    if not doc or type(doc.get("schema")) is not int or doc.get("schema") != 1 or not isinstance(doc.get("skills"), dict):
        raise ValueError("reviewed manifest unavailable")
    result = {}
    for name in packaged.SKILLS:
        item = doc["skills"].get(name)
        if not isinstance(item, dict) or set(item) != {"version", "license", "scopes", "content_sha256", "track"}:
            raise ValueError("invalid skill manifest")
        if (not SEMVER.fullmatch(str(item["version"])) or item["license"] != "MIT"
                or not isinstance(item["scopes"], list) or not item["scopes"]
                or any(not isinstance(s, str) or s not in SCOPES for s in item["scopes"])
                or not SHA.fullmatch(str(item["content_sha256"])) or not ID.fullmatch(str(item["track"]))):
            raise ValueError("invalid skill policy")
        raw = packaged.read_packaged(("skills", name, "SKILL.md"), 16384)
        if raw is None or _digest(raw) != item["content_sha256"]:
            raise ValueError("bundled skill failed integrity check: " + name)
        policy = dict(item, name=name, kind="skill")
        record = dict(policy, sha256=_digest(_json(policy).encode()))
        if include_instructions:
            text = raw.decode("utf-8").split("\n---\n", 1)
            if len(text) != 2:
                raise ValueError("invalid skill document")
            record["instructions"] = text[1].strip()
        result["skill:" + name] = record
    if set(doc["skills"]) != set(packaged.SKILLS):
        raise ValueError("unexpected skill manifest entry")
    for name, transport, scopes in [("agent-hq", "stdio", ["metadata:read"]),
                                     ("loopback-http", "http", ["metadata:read"])]:
        policy = {"version": "1.0.0", "kind": "mcp", "name": name, "transport": transport,
                  "scopes": scopes, "license": "MIT", "track": "discovery"}
        if transport == "stdio":
            policy["source_sha256"] = stdio_sources()[1]
        result["mcp:" + name] = dict(policy, sha256=_digest(_json(policy).encode()))
    return result


def endpoint(value):
    """Only the fixed endpoint on explicit numeric IPv4 loopback, without secrets."""
    if not isinstance(value, str) or not re.fullmatch(r"http://127\.0\.0\.1:[1-9][0-9]{0,4}/mcp", value):
        raise ValueError("expected http://127.0.0.1:PORT/mcp")
    port = urlsplit(value).port
    if not port or port < 1024:
        raise ValueError("use a nonprivileged local MCP port")
    return value


def _project(conn, project):
    if type(project) is not int or not 0 < project < 2**63 or not conn.execute(
            "SELECT 1 FROM projects WHERE id=?", (project,)).fetchone():
        raise ValueError("select a registered project")


def _exists(conn):
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='registry_pins'").fetchone())


def _rows(conn, project):
    if not _exists(conn):
        return {}
    rows = conn.execute("SELECT * FROM registry_pins WHERE project_id=? ORDER BY ref", (project,))
    return {r["ref"]: dict(r) for r in rows}


def inspect(conn, project, include_instructions=False):
    _project(conn, project)
    pins = _rows(conn, project)
    entries = []
    for ref, item in catalog(include_instructions).items():
        row = pins.get(ref) or {}
        same = row.get("digest") == item["sha256"] and row.get("version") == item["version"]
        state = ("stale" if not same else "enabled" if row["enabled"] else "disabled") if row else "not pinned"
        record = {"ref": ref, "status": state, "endpoint": row.get("endpoint", ""),
                  "observed_tools": [], "listed_at": None, "revision": row.get("revision"), **item}
        if same and row.get("listed_at"):
            record.update(observed_tools=json.loads(row["tools"]), listed_at=row["listed_at"])
        entries.append(record)
    return {"project_id": project, "entries": entries}


def change(conn, project, ref, op, version, digest, address="", expected_revision=UNSET):
    _project(conn, project)
    if not isinstance(ref, str) or not isinstance(op, str) or op not in OPS or not isinstance(address, str):
        raise ValueError("invalid registry action")
    item = catalog().get(ref)
    if not item or version != item["version"] or digest != item["sha256"]:
        raise ValueError("unknown or changed pin; inspect and review again")
    address = endpoint(address) if op == "pin" and item.get("transport") == "http" else address
    if address and (op != "pin" or item.get("transport") != "http"):
        raise ValueError("this action does not accept an endpoint")
    # Lazy additive table: read-only discovery does not write or migrate a project.
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("""CREATE TABLE IF NOT EXISTS registry_pins (
            project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            ref TEXT NOT NULL, version TEXT NOT NULL, digest TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 0, endpoint TEXT NOT NULL DEFAULT '',
            revision TEXT NOT NULL, listed_at TEXT, tools TEXT NOT NULL DEFAULT '[]', PRIMARY KEY(project_id,ref))""")
        old = _rows(conn, project).get(ref)
        if expected_revision is not UNSET and expected_revision != (old or {}).get("revision"):
            raise ValueError("project pin changed; review again")
        if op == "pin":
            if old and (old["version"], old["digest"], old["endpoint"]) == (version, digest, address):
                return {"changed": False}
            conn.execute("INSERT OR REPLACE INTO registry_pins(project_id,ref,version,digest,endpoint,revision) VALUES(?,?,?,?,?,?)",
                         (project, ref, version, digest, address, uuid.uuid4().hex))
        elif op == "uninstall":
            if not old:
                return {"changed": False}
            conn.execute("DELETE FROM registry_pins WHERE project_id=? AND ref=?", (project, ref))
        elif not old or (old["version"], old["digest"]) != (version, digest):
            raise ValueError("pin the reviewed version first")
        else:
            if bool(old["enabled"]) == (op == "enable"):
                return {"changed": False}
            conn.execute("UPDATE registry_pins SET enabled=?,revision=?,listed_at=NULL,tools='[]' WHERE project_id=? AND ref=?",
                         (int(op == "enable"), uuid.uuid4().hex, project, ref))
    return {"changed": True}


def for_dashboard(conn, payload):
    if set(payload) != {"action", "project_id", "ref", "operation", "version", "sha256", "endpoint", "expected_revision"}:
        raise ValueError("unexpected registry fields")
    return change(conn, payload["project_id"], payload["ref"], payload["operation"], payload["version"],
                  payload["sha256"], payload["endpoint"], payload["expected_revision"])
