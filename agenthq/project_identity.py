"""Project-specific display settings only; never permissions or execution."""
import hashlib
import re

from . import project_picker
from .workbench import Conflict

MARKER = "project-visual-identity/1"
TABLE = "project_visual_identity"
ICONS = ("folder","squares-four","robot","house","gauge","git-branch",
         "notebook","books","shield-check","users","target","archive")
COLORS = ("neutral","blue","teal","green","amber","rose","violet")
DEFAULT = {"icon":"folder","color":"neutral","revision":0,"available":True}


def _ready(conn):
    marker=conn.execute("SELECT value FROM meta WHERE key=?",(MARKER,)).fetchone()
    exists=conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(TABLE,)).fetchone()
    if bool(marker)!=bool(exists) or marker is not None and marker[0]!="1":
        raise ValueError("Project appearance store unavailable")
    return marker is not None


def _digest(token):
    if not isinstance(token,str) or not re.fullmatch(r"[a-f0-9]{32}",token):
        raise ValueError("Project registration unavailable")
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def _record(row):
    if row is None:
        return dict(DEFAULT)
    icon,color,revision=row["icon"],row["color"],row["revision"]
    if icon not in ICONS or color not in COLORS or type(revision) is not int or revision<1:
        raise ValueError("Invalid project appearance record")
    return {"icon":icon,"color":color,"revision":revision,"available":True}


def decorate(conn, projects):
    """Decorate the existing project snapshot under its read transaction."""
    try:
        ready=_ready(conn)
        records={row["project_id"]:row for row in conn.execute("SELECT * FROM project_visual_identity")} if ready else {}
    except ValueError:
        for project in projects:project["visual_identity"]=dict(DEFAULT,available=False)
        return
    for project in projects:
        try:
            row=records.get(project["id"])
            project["visual_identity"]=_record(row if row is not None and row["scope_digest"]==_digest(project["scope_token"]) else None)
        except ValueError:
            project["visual_identity"]=dict(DEFAULT,available=False)


def save(conn, project_id, scope_token, *, icon, color, expected_revision):
    if (type(icon) is not str or icon not in ICONS or type(color) is not str or color not in COLORS
            or type(expected_revision) is not int or not 0<=expected_revision<2**63-1):
        raise ValueError("Choose a bundled project icon and color")
    if conn.in_transaction:
        raise ValueError("Project appearance requires an independent write transaction")
    conn.execute("BEGIN IMMEDIATE")
    try:
        project_picker.require_scope(conn,project_id,scope_token)
        scope=_digest(scope_token)
        if not _ready(conn):
            conn.execute("""CREATE TABLE project_visual_identity(
                project_id INTEGER PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
                scope_digest TEXT NOT NULL, icon TEXT NOT NULL, color TEXT NOT NULL,
                revision INTEGER NOT NULL CHECK(revision>0))""")
            conn.execute("INSERT INTO meta(key,value) VALUES(?,?)",(MARKER,"1"))
        row=conn.execute("SELECT * FROM project_visual_identity WHERE project_id=? AND scope_digest=?",
                         (project_id,scope)).fetchone()
        current=_record(row)
        if current["revision"]!=expected_revision:
            raise Conflict("Project appearance changed. Refresh and choose again.")
        revision=expected_revision+1
        conn.execute("""INSERT INTO project_visual_identity(project_id,scope_digest,icon,color,revision) VALUES(?,?,?,?,?)
                     ON CONFLICT(project_id) DO UPDATE SET scope_digest=excluded.scope_digest,icon=excluded.icon,
                     color=excluded.color,revision=excluded.revision""",(project_id,scope,icon,color,revision))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return {"project_id":project_id,"visual_identity":{"icon":icon,"color":color,"revision":revision,"available":True}}
