"""Bounded, exact committed-source snapshot. No checkout, filters or execution.

The manifest is authenticated only by an expected digest from a trusted caller.
A matching Git tree is not a build, runtime, image or commit-signature proof.
"""
import contextlib
import hashlib
import json
import os
import platform
from pathlib import Path
import re
import stat
import struct
import sys
import time
import unicodedata
import uuid
import zipfile

from . import project_picker, proof, review_git

SCHEMA = "agenthq.workspace-snapshot/v1"
MAX_FILES = 1024
MAX_FILE_BYTES = 4 * 1024 * 1024
MAX_TREE_BYTES = 64 * 1024 * 1024
MAX_MANIFEST_BYTES = 1024 * 1024
MAX_CENTRAL_BYTES = 2 * 1024 * 1024
MAX_ARCHIVE_BYTES = MAX_TREE_BYTES + MAX_MANIFEST_BYTES + 2 * MAX_CENTRAL_BYTES
MAX_PATH_BYTES = 512
MAX_SECONDS = 120
HEX = re.compile(r"[a-f0-9]{64}\Z")
TOKEN = re.compile(r"[a-f0-9]{32}\Z")
IMAGE = re.compile(r"sha256:[a-f0-9]{64}\Z")
_DENIED_NAME = re.compile(r"(?:^|[.-])(?:credentials?|secrets?|tokens?|passwords?)(?:[.-]|$)", re.I)
# Conservative ASCII-pattern screening, including inside binary blobs. Not a
# general secret scanner, and not a promise that an arbitrary repo is safe.
_SECRET = re.compile(
    rb"-----BEGIN (?:[A-Z ]*PRIVATE KEY|PGP PRIVATE KEY BLOCK)-----|"
    rb"\b(?:sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
    rb"AKIA[A-Z0-9]{16}|xox[baprs]-[A-Za-z0-9-]{15,})\b|"
    rb"\b(?:api[_-]?key|client[_-]?secret|access[_-]?token|password)\s*[:=]\s*['\"][^'\"\r\n]{12,}['\"]|"
    rb"\bBearer\s+[A-Za-z0-9_.-]{24,}", re.I)
_DENIED_PARTS = frozenset((".git", ".ssh", ".aws", ".kube", ".gnupg", ".azure", ".agenthq", ".agent-hq",
                           ".codex", ".claude", ".npmrc", ".netrc", ".pypirc", "auth.json", "credentials.json",
                           "id_rsa", "id_ed25519", ".ds_store", "node_modules", ".venv", "__pycache__"))
_DENIED_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".jks", ".keystore", ".db", ".sqlite", ".sqlite3",
                    ".zip", ".tar", ".tgz", ".gz", ".bz2", ".7z", ".rar")
_PIN_FILES = {
    ".tool-versions": "runtime", ".python-version": "runtime", ".node-version": "runtime", ".nvmrc": "runtime",
    "rust-toolchain": "runtime", "rust-toolchain.toml": "runtime", "go.mod": "dependency-manifest",
    "cargo.toml": "dependency-manifest", "cargo.lock": "dependency-lock", "package.json": "dependency-manifest",
    "package-lock.json": "dependency-lock", "npm-shrinkwrap.json": "dependency-lock", "pnpm-lock.yaml": "dependency-lock",
    "yarn.lock": "dependency-lock", "bun.lock": "dependency-lock", "bun.lockb": "dependency-lock",
    "pyproject.toml": "dependency-manifest", "poetry.lock": "dependency-lock", "uv.lock": "dependency-lock", "pipfile.lock": "dependency-lock",
    "requirements.txt": "dependency-manifest", "go.sum": "dependency-checksums", "gemfile.lock": "dependency-lock",
    "composer.lock": "dependency-lock", "dockerfile": "container-recipe", "containerfile": "container-recipe",
}
_MANIFEST_KEYS = {"schema", "project_id", "scope_token", "commit_sha", "tree_oid", "object_format", "files", "pin_files",
                  "toolchain", "image_digest", "image_status", "total_bytes", "manifest_digest"}
_FILE_KEYS = {"path", "mode", "git_oid", "bytes", "sha256"}
_TOOLCHAIN_KEYS = {"git", "python", "python_implementation", "platform", "architecture"}
_ZIP_DATE = (1980, 1, 1, 0, 0, 0)


class SnapshotError(ValueError):
    """Snapshot unavailable; do not dispatch or claim reproduction."""


def require(condition, message):
    if not condition:
        raise SnapshotError(message)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _digest(raw):
    return hashlib.sha256(raw).hexdigest()


def _manifest_digest(manifest):
    return _digest(canonical({k: v for k, v in manifest.items() if k != "manifest_digest"}))


def _oid(raw, kind, object_format):
    return hashlib.new(object_format, kind.encode("ascii") + b" " + str(len(raw)).encode("ascii") + b"\x00" + raw).hexdigest()


def _is_oid(value, object_format):
    length = {"sha1": 40, "sha256": 64}.get(object_format, 0)
    return isinstance(value, str) and len(value) == length and bool(re.fullmatch(r"[a-f0-9]+", value))


def _validate_expected(expected_digest, expected_scope_token, expected_commit_sha):
    require(isinstance(expected_digest, str) and HEX.fullmatch(expected_digest), "Expected trusted manifest SHA-256 required")
    require(isinstance(expected_scope_token, str) and TOKEN.fullmatch(expected_scope_token), "Expected current project scope required")
    require(isinstance(expected_commit_sha, str) and review_git.SHA.fullmatch(expected_commit_sha), "Expected full Git commit required")


def _safe_path(value):
    require(isinstance(value, str) and value and len(value.encode("utf-8")) <= MAX_PATH_BYTES and not value.startswith("/"),
            "Unsupported snapshot path")
    require(not _SECRET.search(value.encode("utf-8")), "Possible credential material in snapshot path")
    bits = value.split("/")
    require(len(bits) <= 48, "Snapshot path nesting exceeds limit")
    for bit in bits:
        require(bit and bit not in (".", "..") and len(bit.encode("utf-8")) <= 128 and unicodedata.normalize("NFC", bit) == bit
                and bit == bit.strip() and not bit.endswith(".") and all(c.isprintable() and c not in '<>:"\\|?*' for c in bit),
                "Unsafe or nonportable snapshot path")
        low = bit.casefold()
        require(low not in _DENIED_PARTS and not low.startswith((".env", "id_rsa", "id_ed25519"))
                and not low.endswith(_DENIED_SUFFIXES) and not _DENIED_NAME.search(low), "Sensitive or unsupported snapshot path")
        # Avoid cross-filesystem device names and aliases.
        require(not re.fullmatch(r"(?:con|prn|aux|nul|com[1-9]|lpt[1-9])", low.split(".", 1)[0]), "Nonportable snapshot path")
    return tuple(bits)


def _path_set(paths):
    aliases, leaves = {}, set()
    for path in paths:
        bits = _safe_path(path)
        require(bits not in leaves, "Duplicate snapshot path")
        leaves.add(bits)
        for count in range(1, len(bits) + 1):
            prefix = bits[:count]
            key = tuple(unicodedata.normalize("NFC", bit).casefold() for bit in prefix)
            require(aliases.setdefault(key, prefix) == prefix, "Case or Unicode snapshot path alias")
    for bits in leaves:
        require(not any(bits[:i] in leaves for i in range(1, len(bits))), "Snapshot file-directory collision")


def _tree_oid(files, object_format):
    """Rebuild the Git tree object from portable path, mode and blob hash.

    Tree names compare as name plus '/' for directories and NUL for blobs.
    No Git process needed and no original commit history copied.
    """
    root = {}
    for f in files:
        bits = _safe_path(f["path"])
        node = root
        for bit in bits[:-1]:
            child = node.setdefault(bit.encode("utf-8"), {})
            require(isinstance(child, dict), "Snapshot tree collision")
            node = child
        leaf = bits[-1].encode("utf-8")
        require(leaf not in node, "Duplicate snapshot tree path")
        node[leaf] = (f["mode"], f["git_oid"])

    def walk(node):
        records = []
        for name, value in sorted(node.items(), key=lambda it: it[0] + (b"/" if isinstance(it[1], dict) else b"\0")):
            if isinstance(value, dict):
                mode, oid = "40000", walk(value)
            else:
                mode, oid = value
            records.append(mode.encode("ascii") + b" " + name + b"\0" + bytes.fromhex(oid))
        return _oid(b"".join(records), "tree", object_format)
    return walk(root)


def _pins(files):
    out = []
    for f in files:
        kind = _PIN_FILES.get(f["path"].rsplit("/", 1)[-1].lower())
        if kind:
            out.append({"path": f["path"], "kind": kind, "git_oid": f["git_oid"], "sha256": f["sha256"]})
    return out


def _git_env():
    env = proof._env("/nonexistent-agenthq-snapshot-home")
    env["GIT_NO_LAZY_FETCH"] = "1"
    return env


def _git(repo, budget, *args, limit=proof._GIT_LIMIT):
    # Only fixed metadata and raw object forms are called below. No checkout,
    # show filters, arbitrary argv, config-only commands or network protocol.
    result, output = proof._run(proof._git_argv(*args), repo, _git_env(), 10, limit, retain=True, budget=budget, separate_stderr=True)
    require(result["passed"], "Local Git snapshot inspection failed or exceeded its limit")
    return output


def _toolchain(repo=None, budget=None, required=False):
    git_version = None
    if proof.git_available():
        try:
            raw = _git(repo or Path("/"), budget or proof._Budget(), "--version", limit=512)
            git_version = raw.decode("ascii").strip()
            require(re.fullmatch(r"git version [0-9][ -~]{0,100}", git_version), "Unrecognized Git version")
        except (ValueError, UnicodeError, OSError):
            if required:
                raise SnapshotError("Could not observe local Git version") from None
            git_version = None
    require(not required or git_version is not None, "Git is required for snapshot creation")
    return {"git": git_version, "python": ".".join(map(str, sys.version_info[:3])), "python_implementation": platform.python_implementation(),
            "platform": platform.system(), "architecture": platform.machine()}


def _repo_row(conn, project_id, scope_token):
    row = project_picker.require_scope(conn, project_id, scope_token)
    require(isinstance(row["path"], str) and row["path"], "Registered Git root required")
    root = Path(row["path"])
    try:
        require(root.is_absolute() and root.resolve(strict=True) == root and str(root) == row["path"] and root.is_dir(),
                "Registered Git root changed")
        require((root / ".git").exists() and not (root / ".git").is_symlink(), "Registered Git root unavailable")
        identity = root.stat()
    except (OSError, RuntimeError):
        raise SnapshotError("Registered Git root unavailable") from None
    return root, (identity.st_dev, identity.st_ino)


def _lines(raw):
    if not raw:
        return []
    require(raw.endswith(b"\0"), "Incomplete Git metadata")
    parts = raw[:-1].split(b"\0")
    require(len(parts) <= MAX_FILES, "Snapshot file count exceeds limit")
    return parts


def _records(repo, commit, object_format, budget):
    require(_is_oid(commit, object_format), "Expected full Git commit")
    require(_git(repo, budget, "cat-file", "-t", commit) == b"commit\n", "Snapshot object is not a Git commit")
    tree = _git(repo, budget, "rev-parse", "--verify", "--end-of-options", commit + "^{tree}").decode("ascii").strip()
    require(_is_oid(tree, object_format), "Invalid source Git tree")
    records = []
    for raw in _lines(_git(repo, budget, "ls-tree", "-r", "-z", "--full-tree", commit)):
        try:
            meta, rawpath = raw.split(b"\t", 1)
            mode, kind, oid = meta.decode("ascii").split(" ")
            path = rawpath.decode("utf-8")
        except (ValueError, UnicodeError):
            raise SnapshotError("Invalid source Git tree metadata") from None
        require(mode in ("100644", "100755") and kind == "blob" and _is_oid(oid, object_format),
                "Git symlink, submodule or nonregular object excluded")
        records.append({"path": path, "mode": mode, "git_oid": oid})
    records.sort(key=lambda f: f["path"].encode("utf-8"))
    _path_set([f["path"] for f in records])
    require(_tree_oid(records, object_format) == tree, "Git tree contains unsupported metadata or empty subtrees")
    return tree, records


def _index_records(repo, object_format, budget):
    records = []
    for raw in _lines(_git(repo, budget, "ls-files", "--stage", "-z")):
        try:
            meta, rawpath = raw.split(b"\t", 1)
            mode, oid, stage = meta.decode("ascii").split(" ")
            path = rawpath.decode("utf-8")
        except (ValueError, UnicodeError):
            raise SnapshotError("Invalid source index metadata") from None
        require(stage == "0" and mode in ("100644", "100755") and _is_oid(oid, object_format), "Source index is dirty or unsupported")
        records.append({"path": path, "mode": mode, "git_oid": oid})
    records.sort(key=lambda f: f["path"].encode("utf-8"))
    _path_set([f["path"] for f in records])
    return records


def _stat_key(value):
    return (value.st_dev, value.st_ino, value.st_mode, value.st_size, value.st_mtime_ns, value.st_ctime_ns, value.st_nlink)


@contextlib.contextmanager
def _open_dir(path):
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = None
    # Walk from the filesystem root with no-follow at every component, not
    # merely the final directory. Reject a raced ancestor symlink as well.
    try:
        path = Path(path)
        require(path.is_absolute() and path.anchor == os.path.sep, "Canonical absolute directory required")
        fd = os.open(path.anchor, flags)
        for bit in path.parts[1:]:
            nxt = os.open(bit, flags, dir_fd=fd)
            os.close(fd)
            fd = nxt
    except OSError:
        if fd is not None:
            os.close(fd)
        raise SnapshotError("Canonical directory unavailable") from None
    try:
        yield fd
    finally:
        os.close(fd)


@contextlib.contextmanager
def _parent_fd(root_fd, bits, create=False):
    fd = os.dup(root_fd)
    try:
        for bit in bits:
            if create:
                try:
                    os.mkdir(bit, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
            nxt = os.open(bit, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = nxt
        yield fd
    except OSError:
        raise SnapshotError("Snapshot path collision or filesystem changed") from None
    finally:
        os.close(fd)


def _worktree_blob(root_fd, f, object_format, budget):
    bits = _safe_path(f["path"])
    with _parent_fd(root_fd, bits[:-1]) as parent:
        try:
            fd = os.open(bits[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        except OSError:
            raise SnapshotError("Tracked worktree entry changed or is not regular") from None
        try:
            with os.fdopen(fd, "rb") as handle:
                st = os.fstat(handle.fileno())
                require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and 0 <= st.st_size <= MAX_FILE_BYTES,
                        "Tracked worktree entry is nonregular, linked or oversized")
                require(bool(st.st_mode & stat.S_IXUSR) == (f["mode"] == "100755"), "Source worktree executable mode changed")
                digest = hashlib.new(object_format, b"blob " + str(st.st_size).encode("ascii") + b"\0")
                sha256 = hashlib.sha256() if "sha256" in f else None
                require(sha256 is None or f["bytes"] == st.st_size, "Worktree snapshot file size changed")
                read = 0
                while True:
                    budget.check()
                    chunk = handle.read(65536)
                    if not chunk:
                        break
                    read += len(chunk)
                    require(read <= st.st_size, "Source worktree file changed while checking")
                    digest.update(chunk)
                    if sha256 is not None:
                        sha256.update(chunk)
                require(read == st.st_size and _stat_key(os.fstat(handle.fileno())) == _stat_key(st)
                        and _stat_key(os.stat(bits[-1], dir_fd=parent, follow_symlinks=False)) == _stat_key(st)
                        and digest.hexdigest() == f["git_oid"]
                        and (sha256 is None or sha256.hexdigest() == f["sha256"]), "Source worktree is dirty or changed while checking")
                return read
        except OSError:
            raise SnapshotError("Tracked worktree entry changed while checking") from None


def _clean(repo, identity, object_format, budget, *, expected_files=None, expected_head=None):
    """Raw content/index comparison, avoiding Git status/clean filters.

    It checks the current HEAD even when the requested export is historical.
    All nonempty untracked entries (including ignored files) fail closed.
    """
    require(_git(repo, budget, "rev-parse", "--show-toplevel") == os.fsencode(repo) + b"\n", "Expected exact registered Git root")
    head = _git(repo, budget, "rev-parse", "--verify", "HEAD").decode("ascii").strip()
    require(expected_head is None or head == expected_head, "Worktree HEAD differs from the verified snapshot commit")
    _, expected = _records(repo, head, object_format, budget)
    if expected_files is not None:
        require(expected == [{k: f[k] for k in ("path", "mode", "git_oid")} for f in expected_files],
                "Worktree Git tree differs from the verified snapshot manifest")
    require(_index_records(repo, object_format, budget) == expected, "Source index is dirty or unsupported")
    require(not _git(repo, budget, "ls-files", "--others", "--directory", "--no-empty-directory", "-z"),
            "Source worktree contains untracked entries; use a clean isolated checkout")
    total = 0
    with _open_dir(repo) as root_fd:
        st = os.fstat(root_fd)
        require((st.st_dev, st.st_ino) == identity, "Registered Git root changed")
        for f in expected if expected_files is None else expected_files:
            total += _worktree_blob(root_fd, f, object_format, budget)
            require(total <= MAX_TREE_BYTES, "Source worktree exceeds snapshot size limit")
    require(_git(repo, budget, "rev-parse", "--verify", "HEAD").decode("ascii").strip() == head
            and _index_records(repo, object_format, budget) == expected
            and not _git(repo, budget, "ls-files", "--others", "--directory", "--no-empty-directory", "-z"),
            "Source worktree changed while checking")
    return head


def _contents(repo, records, object_format, budget):
    data, files, total = {}, [], 0
    for f in records:
        raw = _git(repo, budget, "cat-file", "blob", f["git_oid"], limit=MAX_FILE_BYTES)
        require(len(raw) <= MAX_FILE_BYTES and _oid(raw, "blob", object_format) == f["git_oid"], "Source Git blob altered or oversized")
        require(not _SECRET.search(raw), "Possible credential material in committed source; snapshot refused")
        total += len(raw)
        require(total <= MAX_TREE_BYTES, "Snapshot total source size exceeds limit")
        data[f["path"]] = raw
        files.append(dict(f, bytes=len(raw), sha256=_digest(raw)))
    return files, data, total


def _target(value):
    # A caller explicitly selects one new file/directory under a canonical
    # existing parent. Never resolve a symlink to an unintended target.
    try:
        path = Path(value)
    except (TypeError, ValueError):
        raise SnapshotError("Expected canonical absolute snapshot path") from None
    require(path.is_absolute() and path.name not in ("", ".", "..") and path.name == path.name.strip()
            and all(c.isprintable() for c in str(path)) and len(os.fsencode(path)) <= 4096,
            "Expected canonical absolute snapshot path")
    try:
        require(path.parent.resolve(strict=True) == path.parent and path.parent.is_dir(), "Snapshot parent must be canonical and existing")
    except (OSError, RuntimeError):
        raise SnapshotError("Snapshot parent unavailable") from None
    return path


def _zip_info(name, permission):
    info = zipfile.ZipInfo(name, date_time=_ZIP_DATE)
    info.create_system = 3
    info.compress_type = zipfile.ZIP_STORED
    info.external_attr = (stat.S_IFREG | permission) << 16
    return info


def _publish(conn, project_id, scope_token, repo, identity, archive, manifest, data, expected_head, budget):
    raw_manifest = canonical(manifest)
    require(len(raw_manifest) <= MAX_MANIFEST_BYTES, "Snapshot manifest exceeds size limit")
    require(not conn.in_transaction, "Snapshot publication requires no pending database transaction")
    with _open_dir(archive.parent) as parent:
        tmp = ".agenthq-snapshot-" + uuid.uuid4().hex + ".tmp"
        own_tmp = False
        try:
            fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_RDWR | os.O_NOFOLLOW, 0o600, dir_fd=parent)
            own_tmp = True
            with os.fdopen(fd, "w+b") as handle:
                with zipfile.ZipFile(handle, "w", allowZip64=False) as out:
                    out.writestr(_zip_info("manifest.json", 0o600), raw_manifest)
                    for f in manifest["files"]:
                        budget.check()
                        out.writestr(_zip_info("files/" + f["path"], int(f["mode"], 8) & 0o777), data[f["path"]])
                handle.flush()
                os.fsync(handle.fileno())
                require(os.fstat(handle.fileno()).st_size <= MAX_ARCHIVE_BYTES, "Snapshot archive exceeds size limit")
                handle.seek(0)
                checked, _ = _read_archive(handle, manifest["manifest_digest"], scope_token, manifest["commit_sha"])
                require(checked == manifest, "Snapshot self-verification failed")
            # Recheck source and scope immediately before publishing an
            # already verified archive. No DB mutation; hold the write lock
            # only to exclude a concurrent project deletion/rebind at publish.
            require(_clean(repo, identity, manifest["object_format"], budget) == expected_head,
                    "Source worktree changed during snapshot creation")
            conn.execute("BEGIN IMMEDIATE")
            try:
                require(_repo_row(conn, project_id, scope_token) == (repo, identity), "Project registration changed during snapshot creation")
                os.link(tmp, archive.name, src_dir_fd=parent, dst_dir_fd=parent, follow_symlinks=False)
            finally:
                conn.rollback()
        except FileExistsError:
            raise SnapshotError("Snapshot destination already exists; nothing overwritten") from None
        except OSError:
            raise SnapshotError("Snapshot archive could not be published") from None
        finally:
            if own_tmp:
                os.unlink(tmp, dir_fd=parent)


def create_snapshot(conn, project_id, scope_token, commit_sha, archive_path, *, image_digest=None):
    """Create a fresh local ZIP with exact committed-source manifest and blobs.

    Source must be a clean registered Git worktree; historical commit export
    is supported but no Git history or untracked contents are exported.
    """
    require(isinstance(scope_token, str) and TOKEN.fullmatch(scope_token), "Current project scope required")
    require(isinstance(commit_sha, str) and review_git.SHA.fullmatch(commit_sha), "Full Git commit required")
    require(image_digest is None or isinstance(image_digest, str) and IMAGE.fullmatch(image_digest), "Image pin must be an explicit sha256 digest or null")
    require(not conn.in_transaction, "Snapshot creation requires no pending database transaction")
    repo, identity = _repo_row(conn, project_id, scope_token)
    archive = _target(archive_path)
    require(repo not in archive.parents and archive != repo, "Snapshot archive must stay outside the source repository")
    require(not os.path.lexists(archive), "Snapshot destination already exists; nothing overwritten")
    budget = proof._Budget(deadline=time.monotonic() + MAX_SECONDS)
    object_format = _git(repo, budget, "rev-parse", "--show-object-format").decode("ascii").strip()
    require(object_format in ("sha1", "sha256") and _is_oid(commit_sha, object_format), "Unsupported Git object format or commit")
    toolchain = _toolchain(repo, budget, required=True)
    head = _clean(repo, identity, object_format, budget)
    tree, records = _records(repo, commit_sha, object_format, budget)
    files, data, total = _contents(repo, records, object_format, budget)
    manifest = {"schema": SCHEMA, "project_id": project_id, "scope_token": scope_token, "commit_sha": commit_sha,
                "tree_oid": tree, "object_format": object_format, "files": files, "pin_files": _pins(files),
                "toolchain": toolchain, "image_digest": image_digest,
                "image_status": "declared_not_observed" if image_digest else "not_declared", "total_bytes": total}
    manifest["manifest_digest"] = _manifest_digest(manifest)
    _publish(conn, project_id, scope_token, repo, identity, archive, manifest, data, head, budget)
    return manifest


def _object_pairs(pairs):
    value = {}
    for name, item in pairs:
        require(name not in value, "Duplicate manifest object key")
        value[name] = item
    return value


def _reject_constant(_):
    raise SnapshotError("Nonfinite manifest value")


def _validate_manifest(raw, expected_digest, expected_scope_token, expected_commit_sha):
    try:
        manifest = json.loads(raw.decode("utf-8"), object_pairs_hook=_object_pairs, parse_constant=_reject_constant)
        require(isinstance(manifest, dict) and set(manifest) == _MANIFEST_KEYS and manifest["schema"] == SCHEMA, "Unsupported snapshot manifest shape")
        require(canonical(manifest) == raw, "Snapshot manifest must be canonical JSON")
        require(manifest["manifest_digest"] == expected_digest and _manifest_digest(manifest) == expected_digest, "Snapshot manifest digest mismatch")
        require(manifest["scope_token"] == expected_scope_token and manifest["commit_sha"] == expected_commit_sha,
                "Snapshot project or commit does not match the reviewed job")
        require(type(manifest["project_id"]) is int and 0 < manifest["project_id"] < 2**63, "Invalid snapshot project ID")
        object_format = manifest["object_format"]
        require(isinstance(object_format, str) and object_format in ("sha1", "sha256") and _is_oid(manifest["commit_sha"], object_format)
                and _is_oid(manifest["tree_oid"], object_format), "Invalid manifest Git object format")
        files = manifest["files"]
        require(isinstance(files, list) and len(files) <= MAX_FILES, "Snapshot file count exceeds limit")
        total = 0
        for f in files:
            require(isinstance(f, dict) and set(f) == _FILE_KEYS and f["mode"] in ("100644", "100755") and _is_oid(f["git_oid"], object_format)
                    and type(f["bytes"]) is int and 0 <= f["bytes"] <= MAX_FILE_BYTES and isinstance(f["sha256"], str) and HEX.fullmatch(f["sha256"]),
                    "Invalid snapshot file manifest entry")
            _safe_path(f["path"])
            total += f["bytes"]
        _path_set([f["path"] for f in files])
        require([f["path"] for f in files] == sorted((f["path"] for f in files), key=lambda p: p.encode("utf-8")), "Snapshot manifest file order is not canonical")
        require(total <= MAX_TREE_BYTES and type(manifest["total_bytes"]) is int and manifest["total_bytes"] == total,
                "Snapshot file size budget mismatch")
        require(manifest["pin_files"] == _pins(files), "Snapshot pin-file metadata mismatch")
        require(_tree_oid(files, object_format) == manifest["tree_oid"], "Snapshot Git tree digest mismatch")
        tools = manifest["toolchain"]
        require(isinstance(tools, dict) and set(tools) == _TOOLCHAIN_KEYS and all(isinstance(v, str) and 1 <= len(v) <= 128 and all(c.isprintable() for c in v) for v in tools.values())
                and re.fullmatch(r"git version [0-9][ -~]{0,100}", tools["git"]) and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", tools["python"]),
                "Invalid snapshot toolchain evidence")
        image = manifest["image_digest"]
        require((image is None and manifest["image_status"] == "not_declared") or
                (isinstance(image, str) and IMAGE.fullmatch(image) and manifest["image_status"] == "declared_not_observed"),
                "Invalid snapshot image pin/state")
        return manifest
    except (UnicodeError, RecursionError, TypeError, KeyError, json.JSONDecodeError, OverflowError):
        raise SnapshotError("Invalid bounded snapshot manifest") from None


def _read_archive(handle, expected_digest, expected_scope_token, expected_commit_sha):
    _validate_expected(expected_digest, expected_scope_token, expected_commit_sha)
    st = os.fstat(handle.fileno())
    require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and 22 <= st.st_size <= MAX_ARCHIVE_BYTES, "Snapshot archive must be one bounded regular file")
    try:
        # Validate ZIP end-of-central-directory before zipfile reads a central
        # directory. ZIP64, comments, multiple disks, leading/trailing data and
        # large metadata are not needed for this bounded format.
        handle.seek(-22, os.SEEK_END)
        sig, disk, cd_disk, count_disk, count, cd_size, cd_offset, comment_len = struct.unpack("<4s4H2LH", handle.read(22))
        require(sig == b"PK\x05\x06" and disk == cd_disk == comment_len == 0 and count == count_disk
                and 1 <= count <= MAX_FILES + 1 and cd_size <= MAX_CENTRAL_BYTES and cd_offset + cd_size == st.st_size - 22,
                "Unsupported or corrupt snapshot ZIP directory")
        handle.seek(0)
        require(handle.read(4) == b"PK\x03\x04", "Invalid snapshot ZIP prefix")
        with zipfile.ZipFile(handle, "r", allowZip64=False) as archive:
            infos = archive.infolist()
            require(len(infos) == count and not archive.comment and archive.start_dir == cd_offset,
                    "Snapshot archive directory mismatch")
            require(infos[0].filename == "manifest.json" and infos[0].file_size <= MAX_MANIFEST_BYTES, "Missing or oversized snapshot manifest")
            names, offset = set(), 0
            for info in infos:
                require(info.filename == info.orig_filename and info.filename not in names and info.header_offset == offset
                        and info.create_system == 3 and info.compress_type == zipfile.ZIP_STORED and info.file_size == info.compress_size
                        and info.flag_bits in (0, 0x800) and not info.extra and not info.comment and info.date_time == _ZIP_DATE
                        and stat.S_ISREG(info.external_attr >> 16), "Unsafe or noncanonical snapshot ZIP entry")
                limit = MAX_MANIFEST_BYTES if info.filename == "manifest.json" else MAX_FILE_BYTES
                require(0 <= info.file_size <= limit, "Snapshot archive entry exceeds size limit")
                names.add(info.filename)
                # Fixed local headers, no data descriptor. Include only exact
                # ZIP_STORED bytes; zipfile validates name and CRC when opened.
                offset += 30 + len(info.filename.encode("utf-8")) + info.file_size
            require(offset == cd_offset, "Unexpected snapshot ZIP entry structure")
            with archive.open(infos[0], "r") as stream:
                raw_manifest = stream.read(MAX_MANIFEST_BYTES + 1)
            require(len(raw_manifest) == infos[0].file_size and (infos[0].external_attr >> 16) == (stat.S_IFREG | 0o600),
                    "Invalid snapshot manifest ZIP metadata")
            manifest = _validate_manifest(raw_manifest, expected_digest, expected_scope_token, expected_commit_sha)
            files = manifest["files"]
            require([info.filename for info in infos] == ["manifest.json"] + ["files/" + f["path"] for f in files],
                    "Snapshot archive contains missing, unlisted or reordered source entries")
            data = {}
            for f, info in zip(files, infos[1:]):
                require(info.file_size == f["bytes"] and (info.external_attr >> 16) == (stat.S_IFREG | (int(f["mode"], 8) & 0o777)),
                        "Snapshot source mode or size mismatch")
                with archive.open(info, "r") as stream:
                    raw = stream.read(MAX_FILE_BYTES + 1)
                require(len(raw) == f["bytes"] and _digest(raw) == f["sha256"]
                        and _oid(raw, "blob", manifest["object_format"]) == f["git_oid"], "Snapshot source content digest mismatch")
                require(not _SECRET.search(raw), "Possible credential material in snapshot; verification refused")
                data[f["path"]] = raw
        require(_stat_key(os.fstat(handle.fileno())) == _stat_key(st), "Snapshot archive changed while reading")
        return manifest, data
    except (OSError, ValueError, UnicodeError, EOFError, RuntimeError, NotImplementedError, struct.error, zipfile.BadZipFile) as exc:
        if isinstance(exc, SnapshotError):
            raise
        raise SnapshotError("Corrupt or unsupported snapshot archive") from None


def _load_archive(archive_path, expected_digest, expected_scope_token, expected_commit_sha):
    _validate_expected(expected_digest, expected_scope_token, expected_commit_sha)
    archive = _target(archive_path)
    with _open_dir(archive.parent) as parent:
        try:
            fd = os.open(archive.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
            with os.fdopen(fd, "rb") as handle:
                return _read_archive(handle, expected_digest, expected_scope_token, expected_commit_sha)
        except OSError:
            raise SnapshotError("Snapshot archive unavailable") from None


def verify_snapshot(archive_path, *, expected_digest, expected_scope_token, expected_commit_sha):
    """Verify expected trusted manifest/commit/scope and all source/tree bytes."""
    manifest, _ = _load_archive(archive_path, expected_digest, expected_scope_token, expected_commit_sha)
    return manifest


def verify_for_project(conn, project_id, scope_token, archive_path, *, expected_digest, expected_commit_sha):
    """Local scope recheck. Caller must bind verified receipt to job atomically."""
    initial = _repo_row(conn, project_id, scope_token)
    manifest = verify_snapshot(archive_path, expected_digest=expected_digest, expected_scope_token=scope_token,
                               expected_commit_sha=expected_commit_sha)
    require(manifest["project_id"] == project_id and _repo_row(conn, project_id, scope_token) == initial,
            "Snapshot project registration changed")
    return manifest


def verify_checkout(worktree, manifest, *, expected_digest, expected_scope_token, expected_commit_sha, expected_root_identity=None):
    """Verify an already owned, clean native Git worktree before dispatch.

    Callers must establish ownership/lease/authorization separately. No
    checkout or execution is performed. Expected values are trusted job
    metadata, not request-provided values. This is a point-in-time proof;
    it does not prevent same-UID mutation following return.
    """
    _validate_expected(expected_digest, expected_scope_token, expected_commit_sha)
    try:
        raw = canonical(manifest)
    except (ValueError, TypeError, RecursionError, UnicodeError, OverflowError):
        raise SnapshotError("Invalid reviewed snapshot manifest") from None
    require(len(raw) <= MAX_MANIFEST_BYTES, "Snapshot manifest exceeds size limit")
    checked = _validate_manifest(raw, expected_digest, expected_scope_token, expected_commit_sha)
    path = _target(worktree)
    try:
        require(path.resolve(strict=True) == path and path.is_dir() and (path / ".git").exists()
                and not (path / ".git").is_symlink(), "Expected canonical native Git worktree")
        st = path.stat()
    except (OSError, RuntimeError):
        raise SnapshotError("Native Git worktree unavailable") from None
    identity = (st.st_dev, st.st_ino)
    require(expected_root_identity is None or isinstance(expected_root_identity, (tuple, list))
            and len(expected_root_identity) == 2 and all(type(x) is int for x in expected_root_identity)
            and tuple(expected_root_identity) == identity, "Owned worktree identity changed")
    budget = proof._Budget(deadline=time.monotonic() + MAX_SECONDS)
    require(_git(path, budget, "rev-parse", "--show-object-format").decode("ascii").strip() == checked["object_format"],
            "Worktree Git object format differs from snapshot")
    _clean(path, identity, checked["object_format"], budget,
           expected_files=checked["files"], expected_head=checked["commit_sha"])
    with _open_dir(path) as fd:
        final = os.fstat(fd)
        require((final.st_dev, final.st_ino) == identity, "Owned worktree identity changed")
    return {"schema": SCHEMA, "project_id": checked["project_id"], "scope_token": checked["scope_token"],
            "commit_sha": checked["commit_sha"], "tree_oid": checked["tree_oid"], "manifest_digest": checked["manifest_digest"],
            "file_count": len(checked["files"]), "total_bytes": checked["total_bytes"], "source_tree_verified": True,
            "image_digest": checked["image_digest"], "image_verified": False, "environment_reproduced": False, "execution_verified": False}


def _directory_entries(root_fd, paths):
    """Check the fresh output contains *only* expected files and directories.

    Never descend into an unexpected path or read its contents.
    """
    expected = {}
    for path in paths:
        bits = _safe_path(path)
        node = expected
        for bit in bits[:-1]:
            node = node.setdefault(bit, {})
        node[bits[-1]] = None

    def compare(fd, node):
        require(set(os.listdir(fd)) == set(node), "Materialization contains an unexpected or missing entry")
        for name, child in node.items():
            st = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if child is None:
                require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1, "Materialized nonregular or linked file")
            else:
                require(stat.S_ISDIR(st.st_mode), "Materialized nonregular directory")
                nxt = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                try:
                    require((st.st_dev, st.st_ino) == (os.fstat(nxt).st_dev, os.fstat(nxt).st_ino), "Materialized directory changed")
                    compare(nxt, child)
                finally:
                    os.close(nxt)
    compare(root_fd, expected)


def _cleanup_created(root_fd, written, paths):
    """Best-effort removal of exact created regular files under held root FD.

    Never traverse or delete unexpected contents; leave a partial private
    directory if a concurrent change prevents cleanup.
    """
    for bits, identity in reversed(written):
        try:
            with _parent_fd(root_fd, bits[:-1]) as parent:
                st = os.stat(bits[-1], dir_fd=parent, follow_symlinks=False)
                if (st.st_dev, st.st_ino) == identity and stat.S_ISREG(st.st_mode):
                    os.unlink(bits[-1], dir_fd=parent)
        except (OSError, SnapshotError):
            pass
    directories = {bits[:i] for bits in map(_safe_path, paths) for i in range(1, len(bits))}
    for bits in sorted(directories, key=lambda x: (len(x), x), reverse=True):
        try:
            with _parent_fd(root_fd, bits[:-1]) as parent:
                os.rmdir(bits[-1], dir_fd=parent)
        except (OSError, SnapshotError):
            pass


def materialize_snapshot(archive_path, destination, *, expected_digest, expected_scope_token, expected_commit_sha):
    """Recreate only verified source bytes in one new private directory.

    No Git checkout, importing contents, installing or invoking source code.
    Source archive is verified fully *before* destination creation.
    """
    manifest, data = _load_archive(archive_path, expected_digest, expected_scope_token, expected_commit_sha)
    out = _target(destination)
    require(not os.path.lexists(out), "Snapshot materialization destination already exists")
    with _open_dir(out.parent) as parent:
        created = False
        root_fd = None
        written = []
        paths = [f["path"] for f in manifest["files"]]
        try:
            os.mkdir(out.name, 0o700, dir_fd=parent)
            created = True
            root_fd = os.open(out.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            for f in manifest["files"]:
                bits = _safe_path(f["path"])
                with _parent_fd(root_fd, bits[:-1], create=True) as entry_parent:
                    fd = os.open(bits[-1], os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                 int(f["mode"], 8) & 0o777, dir_fd=entry_parent)
                    with os.fdopen(fd, "wb") as handle:
                        identity = os.fstat(handle.fileno())
                        written.append((bits, (identity.st_dev, identity.st_ino)))
                        handle.write(data[f["path"]])
                        handle.flush()
                        os.fchmod(handle.fileno(), int(f["mode"], 8) & 0o777)
            # Re-read emitted bytes without filters, and verify emitted modes
            # and the full new directory layout, including absence of extras.
            _directory_entries(root_fd, paths)
            budget = proof._Budget(deadline=time.monotonic() + MAX_SECONDS)
            require(sum(_worktree_blob(root_fd, f, manifest["object_format"], budget) for f in manifest["files"]) == manifest["total_bytes"],
                    "Materialized source verification failed")
            _directory_entries(root_fd, paths)
            root_now, root_open = os.stat(out.name, dir_fd=parent, follow_symlinks=False), os.fstat(root_fd)
            require((root_now.st_dev, root_now.st_ino) == (root_open.st_dev, root_open.st_ino), "Materialization destination changed")
        except (OSError, ValueError):
            # Only cleanup the exact directory created by this invocation.
            # Never recursively remove a substituted path or existing location.
            if created and root_fd is not None:
                try:
                    root_now, root_open = os.stat(out.name, dir_fd=parent, follow_symlinks=False), os.fstat(root_fd)
                    if (root_now.st_dev, root_now.st_ino) == (root_open.st_dev, root_open.st_ino):
                        _cleanup_created(root_fd, written, paths)
                        check = os.stat(out.name, dir_fd=parent, follow_symlinks=False)
                        if (check.st_dev, check.st_ino) == (root_open.st_dev, root_open.st_ino):
                            os.rmdir(out.name, dir_fd=parent)
                except (OSError, SnapshotError):
                    pass
            raise SnapshotError("Snapshot materialization failed; no verified receipt") from None
        finally:
            if root_fd is not None:
                os.close(root_fd)
    observed = _toolchain()
    matches = all(observed[k] == manifest["toolchain"][k] for k in _TOOLCHAIN_KEYS) if observed["git"] else None
    return {"schema": SCHEMA, "project_id": manifest["project_id"], "scope_token": manifest["scope_token"],
            "commit_sha": manifest["commit_sha"], "tree_oid": manifest["tree_oid"], "manifest_digest": manifest["manifest_digest"],
            "file_count": len(manifest["files"]), "total_bytes": manifest["total_bytes"], "source_tree_verified": True,
            "source_toolchain": manifest["toolchain"], "materializer_toolchain": observed, "observed_toolchain_match": matches,
            "image_digest": manifest["image_digest"], "image_verified": False, "environment_reproduced": False, "execution_verified": False}
