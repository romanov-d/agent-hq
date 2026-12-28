"""Explicit, metadata-only local project import. Never reads repository source or remotes."""
import hashlib
import os
import shutil
import subprocess

from agenthq import core


MARKER = "project-scope/1"


def migrate(conn):
    """Durable per-registration nonce; IDs, paths and slugs alone can be reused."""
    def ready():
        return conn.execute("SELECT 1 FROM meta WHERE key=?", (MARKER,)).fetchone()
    if ready():
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        if not ready():
            conn.execute("ALTER TABLE projects ADD COLUMN scope_token TEXT")
            conn.execute("UPDATE projects SET scope_token=lower(hex(randomblob(16)))")
            conn.execute("CREATE UNIQUE INDEX project_scope_unique ON projects(scope_token)")
            conn.execute("""CREATE TRIGGER project_scope_insert AFTER INSERT ON projects
                         BEGIN UPDATE projects SET scope_token=lower(hex(randomblob(16))) WHERE id=NEW.id; END""")
            # A deliberate repository rebind invalidates prior selections and review packets.
            conn.execute("""CREATE TRIGGER project_scope_rebind AFTER UPDATE OF path ON projects
                         WHEN NEW.path IS NOT OLD.path
                         BEGIN UPDATE projects SET scope_token=lower(hex(randomblob(16))) WHERE id=NEW.id; END""")
            conn.execute("INSERT INTO meta(key,value) VALUES(?, '1')", (MARKER,))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def require_scope(conn, pid, token):
    from agenthq.workbench import Conflict
    if type(pid) is not int or not 0 < pid < 2**63:
        raise ValueError("Expected one positive project ID.")
    row = conn.execute("SELECT id,path,scope_token FROM projects WHERE id=?", (pid,)).fetchone()
    if not row or not isinstance(token, str) or not token or row["scope_token"] != token:
        raise Conflict("Project was replaced or removed. Select the repository again.")
    return row


def ui_scope():
    path = os.path.realpath(core.db_path())
    st = os.stat(path)
    return hashlib.sha256(("%s:%s:%s" % (path, st.st_dev, st.st_ino)).encode()).hexdigest()[:24]


def _git(path, *args):
    # Native/package mode must use the same verified Git as execution and
    # review. Only the source checkout may discover Git on the caller's PATH.
    from agenthq import bundled_git
    runtime=bundled_git.resolve()
    exe=runtime.binary if runtime is not None else shutil.which("git")
    if not exe:
        raise ValueError("Git is not installed. Install Git to inspect this repository.")
    try:
        return subprocess.run([exe, "-C", path, *args], stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5,
                              env=bundled_git.environment({**({"SystemRoot":os.environ["SystemRoot"]} if os.name=="nt" else {}), "PATH": os.defpath, "GIT_CONFIG_NOSYSTEM": "1",
                                   "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0"},runtime))
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError("Git could not inspect the selected folder.") from exc


def selected_context(conn, pid, scope_token):
    if type(pid) is not int or not 0 < pid < 2**63:
        raise ValueError("Expected one positive project ID.")
    row = require_scope(conn,pid,scope_token)
    path=row["path"]
    result={"id":pid,"scope_token":scope_token,"branch":None}
    if not path or not os.path.isabs(path) or not os.path.exists(os.path.join(path,".git")):
        return result
    try:
        # Metadata only, never detects other repositories or runs user code.
        check = _git(path, "rev-parse", "--show-toplevel")
        if check.returncode or os.path.realpath(os.fsdecode(check.stdout.rstrip(b"\n"))) != os.path.realpath(path):
            return result
        r = _git(path, "symbolic-ref", "--short", "--quiet", "HEAD")
        if r.returncode==0:
            branch=r.stdout.decode("utf-8","replace").strip()
            result["branch"]=branch[:180] if branch and not any(ord(ch)<32 for ch in branch) else None
        elif r.returncode==1:
            result["branch"]="detached HEAD"
    except ValueError:
        pass
    return result


def import_root(conn, value):
    if (not isinstance(value, str) or not os.path.isabs(value) or len(value) > 4096
            or any(ord(char) < 32 for char in value)):
        raise ValueError("Paste the absolute path to one local Git repository root.")
    path = os.path.realpath(value)
    if path == os.path.sep or not os.path.isdir(path) or not os.path.exists(os.path.join(path, ".git")):
        raise ValueError("Choose the repository root itself (the folder containing .git).")
    p = _git(path, "rev-parse", "--show-toplevel")
    if p.returncode or os.path.realpath(os.fsdecode(p.stdout.rstrip(b"\n"))) != path:
        raise ValueError("The selected folder is not an accessible Git worktree root.")
    # Keep path lookup, collision suffix and insertion in one transaction on double submit.
    conn.execute("BEGIN IMMEDIATE")
    with conn:
        row = conn.execute("SELECT id,scope_token FROM projects WHERE path=?", (path,)).fetchone()
        if row:
            return {"id": row[0], "scope_token": row[1], "existing": True}
        name = os.path.basename(path)
        base = slug = core.slugify(name)
        i = 1
        while conn.execute("SELECT 1 FROM projects WHERE slug=?", (slug,)).fetchone():
            i += 1
            slug = "%s-%d" % (base, i)
        cur = conn.execute("INSERT INTO projects(slug,name,path,created_at,updated_at) VALUES(?,?,?,?,?)",
                           (slug, name, path, core.now(), core.now()))
        row=conn.execute("SELECT scope_token FROM projects WHERE id=?", (cur.lastrowid,)).fetchone()
        return {"id": cur.lastrowid, "scope_token": row[0], "existing": False}
