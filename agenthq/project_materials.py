"""Explicit tracked project materials and immutable local knowledge references.

No arbitrary host file reads, raw Git image delivery, repository writes,
agent authorization or execution. Lists are metadata only; each preview/pin
selects an exact committed blob in the registered repository.
"""
import json
import time
from pathlib import Path

from . import artifact_workbench as art, rule_library, workspace_context as ctx

MAX_FILES=200
MAX_REFS=100


def _file(row):
    path,mode,kind,blob=row
    suffix=Path(path).suffix.lower()
    generic=("source" if suffix in (".py",".js",".ts",".jsx",".tsx",".swift",".kt",".rs",".go",".c",".h",".cpp",".rb",".sh",".html",".css")
             else "configuration" if suffix in (".json",".yaml",".yml",".toml",".ini")
             else "text" if suffix in (".txt",".csv") else "file")
    return {"path":path,"kind":art._kind(path) or generic,"blob_oid":blob}


def _pin_public(row,head):
    if type(row["commit_sha"]) is not str or not art._SHA.fullmatch(row["commit_sha"]):
        return None
    try:
        file=json.loads(row["file_json"])
        if (type(file) is not dict or art._safe_path(file["path"])!=file["path"] or
                type(file["blob"]) is not str or not art._SHA.fullmatch(file["blob"]) or
                type(file["sha256"]) is not str or not art._HEX.fullmatch(file["sha256"]) or
                type(file["bytes"]) is not int or not 0<=file["bytes"]<=ctx.FILE_LIMIT):
            return None
        return {"id":row["id"],"path":file["path"],"blob_oid":file["blob"],"sha256":file["sha256"],
                "bytes":file["bytes"],"commit":row["commit_sha"],"current":row["commit_sha"]==head}
    except (ValueError,TypeError,KeyError):
        return None


def _refs(conn,pid,token,head):
    rows=conn.execute("""SELECT id,file_json,commit_sha FROM workspace_nodes
        WHERE project_id=? AND scope_token=? AND kind='artifact' ORDER BY id DESC LIMIT ?""",
        (pid,token,MAX_REFS+1)).fetchall()
    pins=[]
    for row in rows[:MAX_REFS]:
        item=_pin_public(row,head)
        if item is not None:pins.append(item)
    return pins,len(rows)>MAX_REFS


def list_materials(conn, project_id, scope_token):
    budget=art._budget()
    root,identity=art._scope(conn,project_id,scope_token,budget)
    head=art._head(root,budget)
    if head is None:
        raise ValueError("Current committed source unavailable")
    rows=art._tree(root,head,budget)
    files=[];excluded=0
    for row in rows:
        try:
            art._safe_path(row[0])
            if row[1] not in ("100644","100755") or row[2]!="blob":
                raise ValueError("Not a regular tracked blob")
            files.append(_file(row))
        except ValueError:
            excluded+=1
    # This is only a bounded rule/pin inventory, not a runtime activation.
    guidance=None
    try:
        rules=rule_library.list_library(conn,project_id,scope_token,limit=100)
        guidance={"enabled_skills":[r["name"] for r in rules["bundled"] if r["pin_state"]=="enabled"],
                  "drafts_listed":len(rules["drafts"]),"published_listed":sum(1 for v in rules["published"] if not v["archived"]),
                  "list_limit":100,"activation_verified":False}
    except ValueError:
        pass
    pins,pins_limited=_refs(conn,project_id,scope_token,head)
    info=art._revision(conn,project_id,scope_token,root,identity,head,budget)
    if info["stale"] is not False:
        raise ValueError("Project HEAD changed during listing")
    return {"project_id":project_id,**info,"files":files[:MAX_FILES],"file_count":len(files),
            "files_limited":len(files)>MAX_FILES,"excluded_count":excluded,"references":pins,
            "references_limited":pins_limited,"guidance":guidance,"uploads_supported":True,
            "photos":photos(conn,project_id,scope_token)}


def preview(conn, project_id, scope_token, commit, path, blob_oid):
    path=art._safe_path(path);art._id(commit);art._id(blob_oid)
    budget=art._budget();root,identity=art._scope(conn,project_id,scope_token,budget)
    art._commit(root,commit,budget)
    record=art._record(root,commit,path,budget)
    if record[3]!=blob_oid:
        raise ValueError("Selected material changed")
    kind=art._kind(path)
    if kind:
        raw=art._blob(root,record,budget,art.IMAGE_LIMIT if kind=="image" else art.TEXT_LIMIT)
        value=art._preview(raw,path,kind)
    else:
        raw=art._blob(root,record,budget,ctx.FILE_LIMIT)
        value={"format":"plain-text","text":art._text(raw,ctx.FILE_LIMIT)}
    info=art._revision(conn,project_id,scope_token,root,identity,commit,budget)
    can_pin=False
    if kind!="image" and len(raw)<=ctx.FILE_LIMIT and info["stale"] is False:
        try:
            ctx.text(art._text(raw,ctx.FILE_LIMIT),ctx.FILE_LIMIT,required=False)
            can_pin=True
        except ValueError:
            pass
    return {"project_id":project_id,**info,**_file(record),"bytes":len(raw),"sha256":art._hash(raw),
            "preview":value,"can_pin":can_pin}


def pin(conn, project_id, scope_token, commit, path, blob_oid, reviewed_sha256, *, confirm):
    if confirm is not True or type(reviewed_sha256) is not str or not art._HEX.fullmatch(reviewed_sha256):
        raise ValueError("Explicit exact-blob reference confirmation required")
    path=art._safe_path(path);art._id(commit);art._id(blob_oid)
    with ctx.write(conn):
        budget=art._budget();root,identity=art._scope(conn,project_id,scope_token,budget)
        art._commit(root,commit,budget)
        record=art._record(root,commit,path,budget)
        if record[3]!=blob_oid or art._kind(path)=="image":
            raise ValueError("Only unchanged tracked text materials can be pinned")
        raw=art._blob(root,record,budget,ctx.FILE_LIMIT)
        if art._hash(raw)!=reviewed_sha256:
            raise ValueError("Material digest changed")
        ctx.text(art._text(raw,ctx.FILE_LIMIT),ctx.FILE_LIMIT,required=False)
        if art._kind(path):
            art._preview(raw,path,art._kind(path))
        info=art._revision(conn,project_id,scope_token,root,identity,commit,budget)
        if info["stale"] is not False:
            raise ValueError("Material changed; refresh current HEAD before pinning")
        # Reuse the exact existing workspace knowledge-reference schema. Never
        # save user-supplied file content or alter Git. Idempotent for same blob.
        file=ctx.canonical({"path":path,"role":"allowed","blob":blob_oid,"bytes":len(raw),"sha256":reviewed_sha256}).decode()
        row=conn.execute("""SELECT id,file_json,commit_sha FROM workspace_nodes
            WHERE project_id=? AND scope_token=? AND kind='artifact' AND commit_sha=? AND file_json=?""",
            (project_id,scope_token,commit,file)).fetchone()
        created=row is None
        if created:
            ident=conn.execute("""INSERT INTO workspace_nodes(project_id,scope_token,kind,title,body,file_json,commit_sha,created_at)
                VALUES(?,?, 'artifact',?, '', ?, ?, ?)""",(project_id,scope_token,"Tracked material",file,commit,time.time())).lastrowid
            row=conn.execute("SELECT id,file_json,commit_sha FROM workspace_nodes WHERE id=?",(ident,)).fetchone()
        public=_pin_public(row,commit)
        if not public:
            raise ValueError("Material reference unavailable")
    return {"project_id":project_id,"reference":public,"created":created,"repository_written":False,"execution_authorized":False}


def photos(conn, pid, token):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='project_photos'").fetchone():
        return []
    return [dict(row) for row in conn.execute(
        """SELECT digest,width,height,length(png) AS bytes FROM project_photos
           WHERE project_id=? AND scope_token=? ORDER BY rowid DESC LIMIT 20""", (pid,token))]


def photo_action(conn, a):
    """Local dashboard only. Never include these bytes in workspace references."""
    import base64
    import hashlib

    action = a["action"]
    fields = {"photo_add": {"png","confirm"}, "photo_view": {"digest"},
              "photo_remove": {"digest","confirm"}}[action]
    if set(a) != fields | {"action","project_id","project_token"} or a.get("confirm", True) is not True:
        raise ValueError("Unexpected photo fields or missing confirmation")
    pid, token = a["project_id"], a["project_token"]
    with ctx.write(conn):
        art._scope(conn,pid,token,art._budget())
        rows = photos(conn,pid,token)
        if action == "photo_add":
            if not isinstance(a["png"],str) or len(a["png"]) > 800000:
                raise ValueError("Photo too large")
            raw = base64.b64decode(a["png"],validate=True)
            meta = art._image(raw,"attachment.png")
            digest = hashlib.sha256(raw).hexdigest()
            if max(meta["width"],meta["height"]) > 1600 or len(rows) >= 20:
                raise ValueError("Project photo limit reached")
            conn.execute("""CREATE TABLE IF NOT EXISTS project_photos(
                project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                scope_token TEXT NOT NULL, digest TEXT NOT NULL, width INTEGER NOT NULL,
                height INTEGER NOT NULL, png BLOB NOT NULL,
                UNIQUE(project_id,scope_token,digest))""")
            conn.execute("INSERT OR IGNORE INTO project_photos VALUES(?,?,?,?,?,?)",
                         (pid,token,digest,meta["width"],meta["height"],raw))
        else:
            digest = a["digest"]
            if not any(row["digest"] == digest for row in rows):
                raise ValueError("Photo unavailable")
            where = " WHERE project_id=? AND scope_token=? AND digest=?"
            args = (pid,token,digest)
            if action == "photo_view":
                raw = conn.execute("SELECT png FROM project_photos"+where,args).fetchone()[0]
                if hashlib.sha256(raw).hexdigest() != digest:
                    raise ValueError("Photo changed")
                return {"project_id":pid,"digest":digest,"png":base64.b64encode(raw).decode("ascii")}
            conn.execute("DELETE FROM project_photos"+where,args)
        return {"project_id":pid,"digest":digest,"repository_written":False}
