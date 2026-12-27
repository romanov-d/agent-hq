"""Local reviewed text-only community packages. No code, installs or network.

Digest integrity is not publisher/signature trust; declared capabilities are
never authority. The registry does not inject packages into model prompts.
"""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import time
from urllib.parse import urlsplit
import uuid

from . import dashboard_catalog, project_picker, workspace_context

SCHEMA = "agenthq.community-package/v1"
WORKFLOW_SCHEMA = "agenthq.community-workflow/v1"
MARKER = "community-registry/1"
TABLES = frozenset(("community_package_versions", "community_package_heads", "community_package_events"))
SLUG = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*\Z")
VERSION = re.compile(r"(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})\Z")
SHA = re.compile(r"[a-f0-9]{64}\Z")
GIT_SHA = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})\Z")
TOKEN = re.compile(r"[a-f0-9]{32}\Z")
LICENSES = frozenset(("MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC", "CC0-1.0", "MPL-2.0"))
CAPABILITIES = frozenset(("metadata:read", "artifact:read", "snapshot:read", "workflow:inspect", "workspace:read", "fixture:write"))
KINDS = frozenset(("skill", "workflow"))
MAX_MANIFEST = 32 * 1024
MAX_FILE_BYTES = 64 * 1024
MAX_TOTAL_BYTES = 256 * 1024
MAX_FILES = 16
MAX_PACKAGES = 128
MAX_STEPS = 24
MANIFEST_FIELDS = {"schema", "id", "kind", "publisher", "name", "version", "license", "provenance", "compatibility", "capabilities", "files", "manifest_digest"}
FILE_FIELDS = {"path", "bytes", "sha256"}


class CommunityRegistryError(ValueError):
    pass


def need(ok, message):
    if not ok:
        raise CommunityRegistryError(message)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def manifest_digest(manifest):
    return digest(canonical({k: v for k, v in manifest.items() if k != "manifest_digest"}))


def _pairs(pairs):
    value = {}
    for key, item in pairs:
        need(key not in value, "Duplicate package JSON key")
        value[key] = item
    return value


def _bad_constant(_):
    raise CommunityRegistryError("Nonfinite package JSON value")


def _parse(raw):
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=_bad_constant)
    except (UnicodeError, RecursionError, TypeError, json.JSONDecodeError, OverflowError):
        raise CommunityRegistryError("Invalid bounded package JSON") from None


def _slug(value):
    need(isinstance(value, str) and 1 <= len(value) <= 48 and SLUG.fullmatch(value), "Invalid lowercase publisher or package slug")
    need(not workspace_context._SECRET.search(value), "Possible credential material excluded from package identity")
    return value


def _version(value):
    need(isinstance(value, str) and VERSION.fullmatch(value), "Stable numeric semantic version required")
    return tuple(int(part) for part in value.split("."))


def _compatibility(manifest):
    # The installed HQ version is observed, not supplied by the package or
    # attacker. Unsupported/prerelease host versions fail closed for review.
    current = dashboard_catalog._version()
    if current is None or not VERSION.fullmatch(current):
        return False, "Installed HQ stable version unavailable", current
    compat = manifest["compatibility"]
    matches = _version(compat["min_hq"]) <= _version(current) < _version(compat["max_hq_exclusive"])
    return matches, None if matches else "Installed HQ version is outside declared supported range", current


def _text(value, limit, required=True):
    need(isinstance(value, str) and len(value.encode("utf-8")) <= limit
         and (not required or value.strip()) and all(c.isprintable() or c in "\r\n\t" for c in value), "Invalid or oversized package text")
    need(not workspace_context._SECRET.search(value), "Possible credential material excluded from package")
    return value


def _source(value):
    # Provenance only; never resolve, fetch, invoke or authenticate the URL.
    need(isinstance(value, str) and len(value) <= 300 and value.isascii(), "Expected a bounded declared HTTPS source URL")
    try:
        parsed = urlsplit(value)
        need(parsed.scheme == "https" and parsed.hostname and parsed.netloc == parsed.hostname and parsed.username is None and parsed.password is None
             and not parsed.query and not parsed.fragment and re.fullmatch(r"[a-z0-9.-]+", parsed.hostname)
             and re.fullmatch(r"/[A-Za-z0-9._/-]+", parsed.path) and all(part not in ("", ".", "..") for part in parsed.path[1:].split("/")),
             "Unsupported declared source URL")
    except ValueError as exc:
        if isinstance(exc, CommunityRegistryError):
            raise
        raise CommunityRegistryError("Invalid declared source URL") from None
    _text(value, 300)
    return value


def _relative(value):
    need(isinstance(value, str), "Invalid package path")
    if value in ("SKILL.md", "WORKFLOW.json", "LICENSE", "README.md"):
        return (value,)
    need(re.fullmatch(r"references/[a-z][a-z0-9-]{0,60}\.md", value) is not None, "Only named Markdown references and package documents are supported")
    return tuple(value.split("/"))


def _capabilities(value):
    need(isinstance(value, list) and len(value) <= len(CAPABILITIES) and all(isinstance(x, str) and x in CAPABILITIES for x in value)
         and value == sorted(set(value)), "Unsupported, duplicate or unsorted capability declaration")
    return value


def _ref(manifest):
    return manifest["kind"] + ":" + manifest["id"]


def _validate_manifest(value):
    need(isinstance(value, dict) and set(value) == MANIFEST_FIELDS and value["schema"] == SCHEMA, "Unsupported community package manifest shape")
    publisher, name = _slug(value["publisher"]), _slug(value["name"])
    need(value["id"] == publisher + "/" + name and isinstance(value["kind"], str) and value["kind"] in KINDS, "Package namespace, identity or kind mismatch")
    _version(value["version"])
    need(isinstance(value["license"], str) and value["license"] in LICENSES, "Unsupported declared SPDX license")
    prov = value["provenance"]
    need(isinstance(prov, dict) and set(prov) == {"source_url", "revision"} and isinstance(prov["revision"], str) and GIT_SHA.fullmatch(prov["revision"]),
         "Declared exact source revision required")
    _source(prov["source_url"])
    compat = value["compatibility"]
    need(isinstance(compat, dict) and set(compat) == {"min_hq", "max_hq_exclusive"}, "Unsupported HQ compatibility interval")
    need(_version(compat["min_hq"]) < _version(compat["max_hq_exclusive"]), "Empty or invalid HQ compatibility interval")
    _capabilities(value["capabilities"])
    entries = value["files"]
    need(isinstance(entries, list) and 2 <= len(entries) <= MAX_FILES, "Invalid bounded package file inventory")
    paths, total = [], 0
    for item in entries:
        need(isinstance(item, dict) and set(item) == FILE_FIELDS and type(item["bytes"]) is int and 0 < item["bytes"] <= MAX_FILE_BYTES
             and isinstance(item["sha256"], str) and SHA.fullmatch(item["sha256"]), "Invalid package file metadata")
        _relative(item["path"])
        paths.append(item["path"]); total += item["bytes"]
    need(paths == sorted(set(paths)) and total <= MAX_TOTAL_BYTES, "Duplicate, unsorted or oversized package inventory")
    required, forbidden = ("SKILL.md", "WORKFLOW.json") if value["kind"] == "skill" else ("WORKFLOW.json", "SKILL.md")
    need(required in paths and "LICENSE" in paths and forbidden not in paths, "Package must contain the declared kind and license text only")
    need(isinstance(value["manifest_digest"], str) and SHA.fullmatch(value["manifest_digest"]) and manifest_digest(value) == value["manifest_digest"],
         "Community package manifest digest mismatch")
    return value


def _skill(body, manifest):
    # A strict instruction-only subset of the Agent Skills file convention;
    # no YAML code, scripts, executable resource or allowed-tools metadata.
    lines = body.splitlines()
    need(lines and lines[0] == "---", "Skill requires simple Agent Skills frontmatter")
    try:
        end = lines.index("---", 1)
    except ValueError:
        raise CommunityRegistryError("Unclosed skill frontmatter") from None
    fields = {}
    for part in lines[1:end]:
        key, sep, value = part.partition(":")
        need(sep and key in ("name", "description", "license") and key not in fields and value.startswith(" ")
             and value.strip() and not value.strip().startswith(("!", "&", "*", ">", "|", "[", "{", "'", '"')), "Unsupported skill frontmatter field")
        fields[key] = value.strip()
    need(fields.keys() >= {"name", "description"} and fields["name"] == manifest["name"] and len(fields["description"].encode("utf-8")) <= 1024
         and fields.get("license", manifest["license"]) == manifest["license"] and "\n".join(lines[end + 1:]).strip(), "Invalid skill metadata or empty instructions")


def _workflow(body, manifest):
    # A description/checklist DAG, not executable recipes, command strings,
    # scripts, schedules, model prompts/automatic handoff or tool invocations.
    doc = _parse(body.encode("utf-8"))
    need(isinstance(doc, dict) and set(doc) == {"schema", "name", "steps"} and doc["schema"] == WORKFLOW_SCHEMA and doc["name"] == manifest["name"],
         "Unsupported community workflow document")
    steps = doc["steps"]
    need(isinstance(steps, list) and 1 <= len(steps) <= MAX_STEPS, "Invalid workflow step count")
    graph = {}
    for step in steps:
        need(isinstance(step, dict) and set(step) == {"id", "kind", "description", "depends_on", "capabilities"}
             and step["kind"] in ("checklist", "review", "handoff"), "Unsupported workflow step fields or executable kind")
        key = _slug(step["id"])
        need(key not in graph, "Duplicate workflow step")
        _text(step["description"], 1024)
        deps = step["depends_on"]
        need(isinstance(deps, list) and len(deps) < MAX_STEPS and all(isinstance(d, str) and SLUG.fullmatch(d) for d in deps)
             and deps == sorted(set(deps)) and key not in deps, "Invalid workflow dependencies")
        need(set(_capabilities(step["capabilities"])) <= set(manifest["capabilities"]), "Workflow declares undeclared package capability")
        graph[key] = set(deps)
    need(all(deps <= graph.keys() for deps in graph.values()), "Missing workflow dependency")
    remaining = dict(graph)
    done = set()
    while remaining:
        ready = {k for k, deps in remaining.items() if deps <= done}
        need(ready, "Workflow contains dependency cycle")
        done.update(ready)
        remaining = {k: deps for k, deps in remaining.items() if k not in done}


def _validate_contents(manifest, texts):
    need(isinstance(texts, dict) and set(texts) == {f["path"] for f in manifest["files"]}, "Community package content inventory mismatch")
    for row in manifest["files"]:
        text = _text(texts[row["path"]], MAX_FILE_BYTES)
        raw = text.encode("utf-8")
        need(len(raw) == row["bytes"] and digest(raw) == row["sha256"], "Community package file digest mismatch")
    if manifest["kind"] == "skill":
        _skill(texts["SKILL.md"], manifest)
    else:
        _workflow(texts["WORKFLOW.json"], manifest)
    return texts


def _key(st):
    return (st.st_dev, st.st_ino, st.st_size, st.st_mode, st.st_nlink, st.st_mtime_ns, st.st_ctime_ns)


@contextmanager
def _root_fd(path):
    try:
        path = Path(path)
        need(path.is_absolute() and path.anchor == os.path.sep and path.resolve(strict=True) == path and path.is_dir(), "Choose one canonical local package directory")
    except (ValueError, TypeError, OSError, RuntimeError) as exc:
        if isinstance(exc, CommunityRegistryError):
            raise
        raise CommunityRegistryError("Local package directory unavailable") from None
    fd = None
    try:
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        fd = os.open(path.anchor, flags)
        for bit in path.parts[1:]:
            nxt = os.open(bit, flags, dir_fd=fd)
            os.close(fd); fd = nxt
    except OSError:
        if fd is not None:
            os.close(fd)
        raise CommunityRegistryError("Local package directory changed or contains a symlink") from None
    try:
        yield fd
    finally:
        os.close(fd)


@contextmanager
def _parent(root, pieces):
    fd = os.dup(root)
    try:
        for bit in pieces:
            nxt = os.open(bit, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd); fd = nxt
        yield fd
    except OSError:
        raise CommunityRegistryError("Local package path changed or is linked") from None
    finally:
        os.close(fd)


def _read(root, parts, limit):
    with _parent(root, parts[:-1]) as parent:
        try:
            fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
            with os.fdopen(fd, "rb") as stream:
                st = os.fstat(stream.fileno())
                need(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and not st.st_mode & 0o111 and 0 < st.st_size <= limit,
                     "Package entry must be bounded regular nonexecutable text, not linked")
                raw = stream.read(limit + 1)
                need(len(raw) == st.st_size and _key(os.fstat(stream.fileno())) == _key(st)
                     and _key(os.stat(parts[-1], dir_fd=parent, follow_symlinks=False)) == _key(st), "Package entry changed while reading")
                return raw
        except OSError:
            raise CommunityRegistryError("Package entry missing, linked or changed") from None


def _layout(root, paths):
    expected = {"manifest.json", *(p for p in paths if "/" not in p)}
    refs = {p.split("/")[1] for p in paths if "/" in p}
    if refs:
        expected.add("references")

    def entries(fd, names, ref_dir=False):
        found = set()
        with os.scandir(fd) as listing:
            for entry in listing:
                need(entry.name in names and entry.name not in found, "Package contains unlisted entry; nothing followed or installed")
                st = entry.stat(follow_symlinks=False)
                if ref_dir and entry.name == "references":
                    need(stat.S_ISDIR(st.st_mode), "Package references must be an ordinary directory")
                else:
                    need(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and not st.st_mode & 0o111, "Package contains executable, linked or nonregular entry")
                found.add(entry.name)
        need(found == names, "Package file inventory is incomplete")
    try:
        entries(root, expected, ref_dir=bool(refs))
        if refs:
            with _parent(root, ("references",)) as directory:
                entries(directory, refs)
    except OSError:
        raise CommunityRegistryError("Package directory layout changed") from None


def _read_package(path):
    with _root_fd(path) as root:
        raw = _read(root, ("manifest.json",), MAX_MANIFEST)
        manifest = _validate_manifest(_parse(raw))
        # Also bound canonical form on storage, not just pretty JSON input.
        need(len(canonical(manifest)) <= MAX_MANIFEST, "Package canonical manifest exceeds budget")
        paths = [f["path"] for f in manifest["files"]]
        _layout(root, paths)
        texts = {}
        for row in manifest["files"]:
            data = _read(root, _relative(row["path"]), MAX_FILE_BYTES)
            need(len(data) == row["bytes"] and digest(data) == row["sha256"], "Community package file digest mismatch")
            try:
                texts[row["path"]] = data.decode("utf-8")
            except UnicodeError:
                raise CommunityRegistryError("Only UTF-8 package text is supported") from None
        _layout(root, paths)
        need(_read(root, ("manifest.json",), MAX_MANIFEST) == raw, "Community manifest changed while inspecting")
        return manifest, _validate_contents(manifest, texts)


def _claims():
    return {"integrity_verified": True, "publisher_verified": False, "signature_verified": False,
            "provenance_status": "declared_unverified", "capabilities_granted": [], "execution": "none",
            "content_authority": "untrusted_reviewed_reference_only"}


def inspect_package(path):
    """Explicit local package preview. No SQLite write, network or installation."""
    manifest, texts = _read_package(path)
    compatible, reason, current = _compatibility(manifest)
    return {"ref": _ref(manifest), "manifest": manifest, "files": texts,
            "compatible": compatible, "compatibility_reason": reason, "installed_hq_version": current, **_claims()}


def _scope(conn, project_id, token):
    need(isinstance(token, str) and TOKEN.fullmatch(token), "Expected current project scope token")
    return project_picker.require_scope(conn, project_id, token)


def _ready(conn):
    marker = conn.execute("SELECT value FROM meta WHERE key=?", (MARKER,)).fetchone()
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    found = TABLES & tables
    if marker is None and not found:
        return False
    need(marker is not None and marker[0] == "1" and found == TABLES, "Community registry schema marker/table mismatch")
    return True


def _ensure(conn):
    if _ready(conn):
        return
    need(conn.in_transaction, "Community registry migration requires transaction")
    statements = (
        """CREATE TABLE community_package_versions (
            id INTEGER PRIMARY KEY AUTOINCREMENT, project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            scope_token TEXT NOT NULL, ref TEXT NOT NULL, version TEXT NOT NULL, manifest_digest TEXT NOT NULL,
            manifest_json TEXT NOT NULL, contents_json TEXT NOT NULL,
            state TEXT NOT NULL CHECK(state IN ('staged','reviewed','revoked')), revision TEXT NOT NULL,
            created_at INTEGER NOT NULL, reviewed_by TEXT, reviewed_at INTEGER, revoked_reason TEXT, revoked_at INTEGER,
            UNIQUE(project_id,scope_token,ref,version))""",
        """CREATE TABLE community_package_heads (
            project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE, scope_token TEXT NOT NULL,
            ref TEXT NOT NULL, version_id INTEGER REFERENCES community_package_versions(id) ON DELETE SET NULL,
            highest_version TEXT NOT NULL, revision TEXT NOT NULL, PRIMARY KEY(project_id,scope_token,ref))""",
        """CREATE TABLE community_package_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT, project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            scope_token TEXT NOT NULL, ref TEXT NOT NULL, version TEXT NOT NULL, manifest_digest TEXT NOT NULL,
            action TEXT NOT NULL, at INTEGER NOT NULL, actor_label TEXT NOT NULL)""",
    )
    for statement in statements:
        conn.execute(statement)
    conn.execute("INSERT INTO meta(key,value) VALUES(?, '1')", (MARKER,))


@contextmanager
def _write(conn):
    need(not conn.in_transaction, "Community registry requires no pending caller transaction")
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


@contextmanager
def _read_tx(conn):
    own = not conn.in_transaction
    if own:
        conn.execute("BEGIN")
    try:
        yield
    finally:
        if own:
            conn.rollback()


def _now():
    return int(time.time())


def _revision():
    return uuid.uuid4().hex


def _event(conn, project_id, token, manifest, action, actor="local-operator"):
    conn.execute("""INSERT INTO community_package_events(project_id,scope_token,ref,version,manifest_digest,action,at,actor_label)
        VALUES(?,?,?,?,?,?,?,?)""", (project_id, token, _ref(manifest), manifest["version"], manifest["manifest_digest"], action, _now(), actor))


def _record(conn, project_id, token, ref, version):
    need(_ready(conn), "Community package not staged")
    need(isinstance(ref, str) and isinstance(version, str), "Invalid package version selector")
    _version(version)
    row = conn.execute("SELECT * FROM community_package_versions WHERE project_id=? AND scope_token=? AND ref=? AND version=?",
                       (project_id, token, ref, version)).fetchone()
    need(row is not None, "Community package version not found in current project scope")
    return row


def _decode(row):
    need(isinstance(row["manifest_json"], str) and len(row["manifest_json"].encode("utf-8")) <= MAX_MANIFEST
         and isinstance(row["contents_json"], str) and len(row["contents_json"].encode("utf-8")) <= 2 * MAX_TOTAL_BYTES + 4096,
         "Stored community package exceeds budget")
    raw_manifest, raw_texts = row["manifest_json"].encode("utf-8"), row["contents_json"].encode("utf-8")
    manifest, texts = _validate_manifest(_parse(raw_manifest)), _parse(raw_texts)
    need(canonical(manifest) == raw_manifest and canonical(texts) == raw_texts and _ref(manifest) == row["ref"]
         and manifest["version"] == row["version"] and manifest["manifest_digest"] == row["manifest_digest"], "Stored community registry manifest identity mismatch")
    _validate_contents(manifest, texts)
    need(row["state"] in ("staged", "reviewed", "revoked") and isinstance(row["revision"], str) and TOKEN.fullmatch(row["revision"]), "Unsupported package state or revision")
    reviewed = row["reviewed_by"] is not None or row["reviewed_at"] is not None
    if reviewed:
        need(isinstance(row["reviewed_by"], str) and row["reviewed_by"] and type(row["reviewed_at"]) is int, "Incomplete package review record")
        _text(row["reviewed_by"], 96)
    need(not (row["state"] == "staged" and reviewed) and not (row["state"] == "reviewed" and not reviewed),
         "Package state conflicts with review record")
    if row["state"] == "revoked":
        need(isinstance(row["revoked_reason"], str) and row["revoked_reason"] and type(row["revoked_at"]) is int, "Missing package revocation record")
        _text(row["revoked_reason"], 512)
    else:
        need(row["revoked_reason"] is None and row["revoked_at"] is None, "Package state conflicts with revocation record")
    return manifest, texts


def _head(conn, project_id, token, ref):
    if not _ready(conn):
        return None, None
    head = conn.execute("SELECT * FROM community_package_heads WHERE project_id=? AND scope_token=? AND ref=?", (project_id, token, ref)).fetchone()
    history = conn.execute("""SELECT DISTINCT version,manifest_digest FROM community_package_events
        WHERE project_id=? AND scope_token=? AND ref=? AND action='activated' LIMIT ?""", (project_id, token, ref, MAX_PACKAGES + 1)).fetchall()
    if head is None:
        need(not history, "Community active pointer and activation history mismatch")
        return None, None
    need(isinstance(head["revision"], str) and TOKEN.fullmatch(head["revision"]) and 1 <= len(history) <= MAX_PACKAGES,
         "Invalid community active revision or activation history")
    _version(head["highest_version"])
    highest = max(history, key=lambda row: _version(row["version"]))
    need(head["highest_version"] == highest["version"], "Community package version floor differs from activation history")
    known = {row["version"]: row["manifest_digest"] for row in conn.execute(
        "SELECT version,manifest_digest FROM community_package_versions WHERE project_id=? AND scope_token=? AND ref=?",
        (project_id, token, ref))}
    need(all(known.get(row["version"]) == row["manifest_digest"] for row in history),
         "Community activation history points to unknown version")
    # The version floor alone cannot distinguish an active version from a
    # deliberately deactivated one. The last pointer transition must agree
    # with the stored head. A revocation of an older (inactive) version does
    # not affect the current reference; a restore explicitly clears it.
    transition = conn.execute("""SELECT version,manifest_digest,action FROM community_package_events
        WHERE project_id=? AND scope_token=? AND ref=? AND
        (action IN ('activated','deactivated','restore-quarantined') OR (action='revoked' AND version=?))
        ORDER BY id DESC LIMIT 1""", (project_id, token, ref, head["highest_version"])).fetchone()
    need(transition is not None and transition["version"] == highest["version"] and
         transition["manifest_digest"] == highest["manifest_digest"] and
         (head["version_id"] is not None) == (transition["action"] == "activated"),
         "Community active pointer differs from latest lifecycle transition")
    active = None
    if head["version_id"] is not None:
        active = conn.execute("SELECT * FROM community_package_versions WHERE id=? AND project_id=? AND scope_token=? AND ref=?",
                              (head["version_id"], project_id, token, ref)).fetchone()
        need(active is not None and active["state"] == "reviewed" and active["version"] == head["highest_version"], "Stale, revoked or cross-scope active community package")
        _decode(active)
    return head, active


def _metadata(conn, row):
    manifest, _ = _decode(row)
    head, active = _head(conn, row["project_id"], row["scope_token"], row["ref"])
    selected = active is not None and active["id"] == row["id"]
    compatible, reason, _ = _compatibility(manifest)
    return {**{k: manifest[k] for k in ("id", "kind", "publisher", "name", "version", "manifest_digest", "license", "provenance", "compatibility", "capabilities")},
            "ref": row["ref"], "state": row["state"], "revision": row["revision"], "created_at": row["created_at"],
            "reviewed_by": row["reviewed_by"], "reviewed_at": row["reviewed_at"], "revoked_reason": row["revoked_reason"], "revoked_at": row["revoked_at"],
            "active": selected, "effective": selected and compatible, "head_revision": head["revision"] if head else None,
            "active_digest": active["manifest_digest"] if active else None, "compatible": compatible, "compatibility_reason": reason, **_claims()}


def list_packages(conn, project_id, scope_token):
    """Scoped read-only metadata, no content and no migration on empty store."""
    with _read_tx(conn):
        _scope(conn, project_id, scope_token)
        result = {"project_id": project_id, "scope_token": scope_token, "packages": [], "heads": [], "installed_hq_version": dashboard_catalog._version()}
        if not _ready(conn):
            return result
        rows = conn.execute("SELECT * FROM community_package_versions WHERE project_id=? AND scope_token=? ORDER BY ref,version", (project_id, scope_token)).fetchall()
        need(len(rows) <= MAX_PACKAGES, "Community project package count exceeds budget")
        result["packages"] = [_metadata(conn, row) for row in rows]
        for entry in conn.execute("SELECT ref FROM community_package_heads WHERE project_id=? AND scope_token=? ORDER BY ref", (project_id, scope_token)):
            head, active = _head(conn, project_id, scope_token, entry["ref"])
            result["heads"].append({"ref": entry["ref"], "revision": head["revision"], "active_digest": active["manifest_digest"] if active else None,
                                    "active_version": active["version"] if active else None, "highest_version": head["highest_version"]})
        return result


def inspect_version(conn, project_id, scope_token, ref, version):
    """Inspect exact stored, integrity-checked package text for human review."""
    with _read_tx(conn):
        _scope(conn, project_id, scope_token)
        row = _record(conn, project_id, scope_token, ref, version)
        manifest, texts = _decode(row)
        return dict(_metadata(conn, row), manifest=manifest, files=texts)


def _expected(row, expected_digest, expected_revision):
    need(isinstance(expected_digest, str) and SHA.fullmatch(expected_digest) and row["manifest_digest"] == expected_digest
         and isinstance(expected_revision, str) and TOKEN.fullmatch(expected_revision) and row["revision"] == expected_revision,
         "Community package review/version revision changed; inspect again")
    return _decode(row)[0]


def _approved(value):
    need(value is True, "Explicit local package operation approval required")


def stage_package(conn, project_id, scope_token, path, *, expected_digest, approve=False):
    """Store reviewed-by-digest immutable text as *staged*, never active."""
    _approved(approve)
    _scope(conn, project_id, scope_token)
    need(isinstance(expected_digest, str) and SHA.fullmatch(expected_digest), "Expected inspected manifest digest required")
    manifest, texts = _read_package(path)
    need(manifest["manifest_digest"] == expected_digest, "Package changed since inspection")
    with _write(conn):
        return _stage_snapshot(conn, project_id, scope_token, manifest, texts)


def _stage_snapshot(conn, project_id, scope_token, manifest, texts):
    """Stage exactly the already inspected in-memory snapshot, inside a transaction."""
    need(conn.in_transaction, "Community package staging transaction required")
    manifest = _validate_manifest(manifest)
    _validate_contents(manifest, texts)
    expected_digest = manifest["manifest_digest"]
    _scope(conn, project_id, scope_token)
    _ensure(conn)
    ref, version = _ref(manifest), manifest["version"]
    row = conn.execute("SELECT * FROM community_package_versions WHERE project_id=? AND scope_token=? AND ref=? AND version=?",
                       (project_id, scope_token, ref, version)).fetchone()
    if row:
        _decode(row)
        need(row["manifest_digest"] == expected_digest, "Package version is immutable; choose a different version")
    else:
        count = conn.execute("SELECT COUNT(*) FROM community_package_versions WHERE project_id=? AND scope_token=?", (project_id, scope_token)).fetchone()[0]
        need(count < MAX_PACKAGES, "Community project package count exceeds budget")
        conn.execute("""INSERT INTO community_package_versions(project_id,scope_token,ref,version,manifest_digest,manifest_json,contents_json,state,revision,created_at)
            VALUES(?,?,?,?,?,?,?,'staged',?,?)""", (project_id, scope_token, ref, version, expected_digest, canonical(manifest).decode("utf-8"),
                                                    canonical(texts).decode("utf-8"), _revision(), _now()))
        _event(conn, project_id, scope_token, manifest, "staged")
    return _metadata(conn, _record(conn, project_id, scope_token, ref, version))


def review_package(conn, project_id, scope_token, ref, version, *, expected_digest, expected_revision, reviewer, approve=False):
    _approved(approve)
    _text(reviewer, 96)
    need(reviewer == reviewer.strip(), "Review label must be bounded nonempty text")
    with _write(conn):
        _scope(conn, project_id, scope_token)
        row = _record(conn, project_id, scope_token, ref, version)
        manifest = _expected(row, expected_digest, expected_revision)
        need(row["state"] == "staged", "Only a staged version can be reviewed; revoked versions cannot be recovered")
        compatible, reason, _ = _compatibility(manifest)
        need(compatible, reason)
        conn.execute("UPDATE community_package_versions SET state='reviewed', revision=?, reviewed_by=?, reviewed_at=? WHERE id=?",
                     (_revision(), reviewer, _now(), row["id"]))
        _event(conn, project_id, scope_token, manifest, "reviewed", reviewer)
        return _metadata(conn, _record(conn, project_id, scope_token, ref, version))


def activate_package(conn, project_id, scope_token, ref, version, *, expected_digest, expected_revision, expected_head_revision, approve=False):
    """Explicit reviewed pointer advance; digest and head CAS, no downgrade."""
    _approved(approve)
    with _write(conn):
        _scope(conn, project_id, scope_token)
        row = _record(conn, project_id, scope_token, ref, version)
        manifest = _expected(row, expected_digest, expected_revision)
        need(row["state"] == "reviewed", "Community package requires explicit review; revoked version cannot activate")
        compatible, reason, _ = _compatibility(manifest)
        need(compatible, reason)
        head, active = _head(conn, project_id, scope_token, ref)
        need(expected_head_revision == (head["revision"] if head else None), "Community active pointer changed; inspect again")
        if head:
            need(_version(version) >= _version(head["highest_version"]), "Community package downgrade not supported")
            if active is not None and row["id"] == active["id"]:
                return _metadata(conn, row)
            conn.execute("UPDATE community_package_heads SET version_id=?,highest_version=?,revision=? WHERE project_id=? AND scope_token=? AND ref=?",
                         (row["id"], version, _revision(), project_id, scope_token, ref))
        else:
            conn.execute("INSERT INTO community_package_heads(project_id,scope_token,ref,version_id,highest_version,revision) VALUES(?,?,?,?,?,?)",
                         (project_id, scope_token, ref, row["id"], version, _revision()))
        _event(conn, project_id, scope_token, manifest, "activated")
        return _metadata(conn, row)


def deactivate_package(conn, project_id, scope_token, ref, *, expected_digest, expected_head_revision, approve=False):
    _approved(approve)
    with _write(conn):
        _scope(conn, project_id, scope_token)
        head, active = _head(conn, project_id, scope_token, ref)
        need(head is not None and active is not None and head["revision"] == expected_head_revision and active["manifest_digest"] == expected_digest,
             "Community active pointer changed; inspect again")
        manifest, _ = _decode(active)
        conn.execute("UPDATE community_package_heads SET version_id=NULL,revision=? WHERE project_id=? AND scope_token=? AND ref=?",
                     (_revision(), project_id, scope_token, ref))
        _event(conn, project_id, scope_token, manifest, "deactivated")
        return _metadata(conn, active)


def revoke_package(conn, project_id, scope_token, ref, version, *, expected_digest, expected_revision, reason, approve=False):
    """Irreversible local version revocation; explicit security/update reason."""
    _approved(approve)
    predicate = _text(reason, 512)
    with _write(conn):
        _scope(conn, project_id, scope_token)
        row = _record(conn, project_id, scope_token, ref, version)
        manifest = _expected(row, expected_digest, expected_revision)
        need(row["state"] != "revoked", "Package version already revoked; cannot recover it")
        head, active = _head(conn, project_id, scope_token, ref)
        if active is not None and active["id"] == row["id"]:
            conn.execute("UPDATE community_package_heads SET version_id=NULL,revision=? WHERE project_id=? AND scope_token=? AND ref=?",
                         (_revision(), project_id, scope_token, ref))
        conn.execute("UPDATE community_package_versions SET state='revoked',revision=?,revoked_reason=?,revoked_at=? WHERE id=?",
                     (_revision(), predicate, _now(), row["id"]))
        _event(conn, project_id, scope_token, manifest, "revoked")
        return _metadata(conn, _record(conn, project_id, scope_token, ref, version))


def list_history(conn, project_id, scope_token, *, limit=100):
    """Recorded local lifecycle labels, not authenticated human identities."""
    need(type(limit) is int and 1 <= limit <= 256, "Expected bounded event history limit")
    with _read_tx(conn):
        _scope(conn, project_id, scope_token)
        if not _ready(conn):
            return []
        return [dict(row) for row in conn.execute("""SELECT ref,version,manifest_digest,action,at,actor_label FROM community_package_events
              WHERE project_id=? AND scope_token=? ORDER BY id DESC LIMIT ?""", (project_id, scope_token, limit))]


def quarantine_after_restore_in_transaction(conn):
    """Caller-owned verified-copy restore fence; no commit/IO or activation.

    Clear every active pointer, rotate revisions, require new human review of
    restored nonrevoked content. Preserve revoked versions, digest provenance,
    event history, and monotonic version floors. No external authority here.
    """
    need(conn.in_transaction, "Community registry restore transaction required")
    if not _ready(conn):
        return 0
    # Record the restore transition for every active reference before the
    # caller's transaction clears it. Otherwise a lost or corrupted pointer
    # is indistinguishable from deliberate restore quarantine on later reads.
    pointers = conn.execute("SELECT project_id,scope_token,ref FROM community_package_heads").fetchall()
    for pointer in pointers:
        _, active = _head(conn, pointer["project_id"], pointer["scope_token"], pointer["ref"])
        if active is not None:
            manifest, _ = _decode(active)
            _event(conn, pointer["project_id"], pointer["scope_token"], manifest, "restore-quarantined", "restore-fence")
    heads = conn.execute("UPDATE community_package_heads SET version_id=NULL,revision=lower(hex(randomblob(16)))").rowcount
    versions = conn.execute("""UPDATE community_package_versions SET state='staged', revision=lower(hex(randomblob(16))),
                             reviewed_by=NULL, reviewed_at=NULL WHERE state!='revoked'""").rowcount
    # The restore workflow records the fenced count alongside its other
    # authority invalidations; no package content materialization needed.
    return heads + versions
