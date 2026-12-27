"""Recorded project knowledge, fenced worker messages, and a metadata-only run desk."""
import json
import re
import time
from urllib.parse import urlsplit

from agenthq import mission, run_monitor, review_git
from agenthq.workspace_context import (
    canonical, check_packet, packet_row, path_value, positive, read_file, repo,
    require, scope, text, write,
)
from agenthq.workbench import Conflict

RELATIONS = frozenset(("supports", "supersedes", "documents", "depends_on", "references"))
MESSAGE_KINDS = frozenset(("handoff", "question", "blocker"))
NODE_KINDS = frozenset(("decision", "wiki", "artifact"))


def generic_node_filter(conn, alias=""):
    """Typed incident events are accessed through their checked projection,
    never rendered as generic raw notes (including after a workspace restore).
    """
    require(alias in ("", "n.", "t."), "Unknown knowledge alias")
    typed = any(r[1] == "immune_fingerprint" for r in conn.execute("PRAGMA table_info(workspace_nodes)"))
    return " AND " + alias + "immune_fingerprint IS NULL" if typed else ""


def node(conn, pid, token, node_id):
    r = conn.execute("SELECT * FROM workspace_nodes WHERE id=? AND project_id=? AND scope_token=?" + generic_node_filter(conn),
                     (positive(node_id), pid, token)).fetchone()
    require(r is not None, "Knowledge record not in this project registration")
    return dict(r)


def public_node(row):
    d = {k: row[k] for k in ("id", "kind", "title", "body", "commit_sha", "created_at")}
    d["file"] = json.loads(row["file_json"]) if row["file_json"] else None
    d["origin"] = "operator_recorded"
    return d


def create_node(conn, pid, token, kind, title, body="", commit=None, file=None):
    row = scope(conn, pid, token)
    require(isinstance(kind, str) and kind in NODE_KINDS, "Unknown knowledge record kind")
    title, body = text(title, 256), text(body, 8192, required=False)
    artifact = None
    if kind == "artifact":
        root = repo(row)
        review_git.commit(root, commit)
        artifact, _ = read_file(root, commit, file, "allowed")
    else:
        require(commit is None and file is None, "A non-artifact record has no file or commit")
        require(bool(body), "Record the decision or wiki content")
    with write(conn):
        scope(conn, pid, token)
        n = conn.execute("""INSERT INTO workspace_nodes(project_id,scope_token,kind,title,body,file_json,commit_sha,created_at)
                            VALUES(?,?,?,?,?,?,?,?)""",
                         (pid, token, kind, title, body, canonical(artifact).decode() if artifact else None,
                          commit, time.time())).lastrowid
    return public_node(node(conn, pid, token, n))


def relation(conn, pid, token, source, target, verb):
    require(source != target and isinstance(verb, str) and verb in RELATIONS, "Choose an explicit relation between distinct records")
    with write(conn):
        scope(conn, pid, token)
        node(conn, pid, token, source)
        node(conn, pid, token, target)
        conn.execute("""INSERT INTO workspace_edges VALUES(?,?,?,?)
                        ON CONFLICT(from_id,to_id,relation) DO NOTHING""",
                     (source, target, verb, time.time()))
    return dict(from_id=source, to_id=target, relation=verb, origin="operator_recorded")


def graph(conn, pid, token):
    scope(conn, pid, token)
    ordinary = generic_node_filter(conn)
    rows = conn.execute("""SELECT * FROM workspace_nodes WHERE project_id=? AND scope_token=?"""
                        + ordinary + " ORDER BY id DESC LIMIT 200", (pid, token)).fetchall()
    ids = {x["id"] for x in rows}
    edges = [dict(r, origin="operator_recorded") for r in conn.execute(
        """SELECT e.* FROM workspace_edges e JOIN workspace_nodes n ON n.id=e.from_id
           JOIN workspace_nodes t ON t.id=e.to_id
           WHERE n.project_id=? AND n.scope_token=? AND t.project_id=? AND t.scope_token=?"""
           + generic_node_filter(conn, "n.") + generic_node_filter(conn, "t.")
           + " ORDER BY e.created_at DESC LIMIT 500", (pid, token, pid, token))
             if r["from_id"] in ids and r["to_id"] in ids]
    count = conn.execute("SELECT count(*) FROM workspace_nodes WHERE project_id=? AND scope_token=?" + generic_node_filter(conn), (pid, token)).fetchone()[0]
    return {"nodes": [public_node(r) for r in rows], "edges": edges, "total_nodes": count,
            "limited": count > len(rows) or len(edges) >= 500, "inferred_relations": "not_computed",
            "coverage": "recorded only; unrecorded dependencies are unknown"}


def search(conn, pid, token, query, packet_id=None):
    scope(conn, pid, token)
    q = text(query, 200).casefold()
    # Scan only explicit recorded text from this project, never the filesystem.
    # SQLite lower() is ASCII-only; compare with Unicode casefold in bounded batches.
    notes = []
    limit = 5000
    count = conn.execute("SELECT count(*) FROM workspace_nodes WHERE project_id=? AND scope_token=?" + generic_node_filter(conn), (pid, token)).fetchone()[0]
    for r in conn.execute("""SELECT * FROM workspace_nodes WHERE project_id=? AND scope_token=?"""
                          + generic_node_filter(conn) + " ORDER BY id DESC LIMIT ?", (pid, token, limit)):
        if q in (r["title"] + "\n" + r["body"]).casefold():
            notes.append({"id": r["id"], "title": r["title"], "kind": r["kind"], "origin": "recorded"})
            if len(notes) == 100:
                break
    matches, reviewed = [], 0
    if packet_id is not None:
        row = packet_row(conn, pid, token, packet_id)
        require(row["approved_at"] is not None, "Search only a reviewed, approved context packet")
        original = check_packet(conn, row)
        reviewed = len(original)
        for f in original:
            for n, line in enumerate(f["text"].splitlines(), 1):
                if q in line.casefold():
                    matches.append({"path": f["path"], "blob": f["blob"], "commit": row["commit_sha"], "line": n})
                    if len(matches) >= 100:
                        break
            if len(matches) >= 100:
                break
    return {"nodes": notes, "file_matches": matches, "files_reviewed": reviewed,
            "coverage": "only recorded knowledge and the explicitly selected approved packet; all other files unknown",
            "limited": count > limit or len(notes) >= 100 or len(matches) >= 100}


def owned_task(conn, pid, tid, lease_token):
    t = mission.get_task(conn, positive(tid))
    require(t["project_id"] == pid, "Task belongs to another project")
    a = mission._leased(conn, t["id"], lease_token)
    if a is None:
        raise Conflict("Lease expired or not owned by this worker")
    return t, a


def send(conn, pid, project_token, sender_task, recipient_task, lease_token, kind, title, note, artifact_id=None):
    require(sender_task != recipient_task and isinstance(kind, str) and kind in MESSAGE_KINDS,
            "Choose a message type and a different recipient task")
    title, note = text(title, 256), text(note, 4096)
    with write(conn):
        scope(conn, pid, project_token)
        t, a = owned_task(conn, pid, sender_task, lease_token)
        r = mission.get_task(conn, positive(recipient_task))
        require(r["project_id"] == pid, "Recipient must belong to this project")
        if artifact_id is not None:
            art = node(conn, pid, project_token, artifact_id)
            require(art["kind"] == "artifact" and a["checkpoint_sha"]
                    and art["commit_sha"] == a["checkpoint_sha"], "Artifact must reference the sender's recorded checkpoint")
        n = conn.execute("SELECT count(*) FROM workspace_messages WHERE sender_task=?", (sender_task,)).fetchone()[0]
        require(n < 1000, "Sender task message limit reached")
        mid = conn.execute("""INSERT INTO workspace_messages(project_id,scope_token,sender_task,sender_attempt,recipient_task,
                              kind,title,note,artifact_id,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                           (pid, project_token, t["id"], a["id"], r["id"], kind, title, note, artifact_id,
                            time.time())).lastrowid
    return {"id": mid, "recipient_task": recipient_task, "status": "recorded_not_executed"}


def public_message(row):
    keys = ("id", "sender_task", "sender_attempt", "recipient_task", "kind", "title", "note", "artifact_id",
            "created_at", "acknowledged_attempt", "acknowledged_at")
    return {k: row[k] for k in keys}


def messages(conn, pid, token, recipient=None):
    scope(conn, pid, token)
    args = [pid, token]
    sql = " FROM workspace_messages WHERE project_id=? AND scope_token=?"
    if recipient is not None:
        sql += " AND recipient_task=?"
        args.append(positive(recipient))
    counts = conn.execute("SELECT count(*),sum(CASE WHEN acknowledged_at IS NULL THEN 1 ELSE 0 END)"+sql,args).fetchone()
    result = [public_message(r) for r in conn.execute("SELECT *"+sql +
              " ORDER BY (acknowledged_at IS NULL) DESC,id DESC LIMIT 200", args)]
    return {"messages": result, "total": counts[0], "pending": counts[1] or 0, "limited": counts[0] > len(result),
            "notice": "Worker-reported data only. No commands, permissions or task transitions are inferred."}


def receive(conn, pid, token, task_id, lease_token):
    # A worker may inspect only its own inbox with a current lease.
    with write(conn):
        scope(conn, pid, token)
        owned_task(conn, pid, task_id, lease_token)
        return messages(conn, pid, token, task_id)


def acknowledge(conn, pid, token, task_id, lease_token, message_id):
    with write(conn):
        scope(conn, pid, token)
        _, a = owned_task(conn, pid, task_id, lease_token)
        r = conn.execute("""SELECT id,acknowledged_attempt FROM workspace_messages
                            WHERE id=? AND project_id=? AND scope_token=? AND recipient_task=?""",
                         (positive(message_id), pid, token, task_id)).fetchone()
        require(r is not None, "Message not addressed to this task")
        if r["acknowledged_attempt"] is None:
            conn.execute("UPDATE workspace_messages SET acknowledged_attempt=?,acknowledged_at=? WHERE id=?",
                         (a["id"], time.time(), message_id))
    return {"id": message_id, "status": "acknowledged_not_verified"}


_PREVIEW_PATH = re.compile(r"/[A-Za-z0-9._/-]*\Z")


def preview_url(value):
    require(isinstance(value, str) and 1 <= len(value) <= 512 and value.isascii()
            and all(c.isprintable() for c in value) and "?" not in value and "#" not in value, "Expected an exact local preview URL")
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        raise ValueError("Invalid preview URL") from None
    require(parts.scheme == "http" and parts.hostname == "127.0.0.1"
            and port is not None and 1024 <= port <= 65535
            and parts.netloc == "127.0.0.1:" + str(port) and not parts.query and not parts.fragment
            and _PREVIEW_PATH.fullmatch(parts.path or "/")
            and all(x not in (".", "..") for x in parts.path.split("/")),
            "Use http://127.0.0.1:PORT/path with an explicit unprivileged port and no credentials, query or fragment")
    return "http://127.0.0.1:" + str(port) + (parts.path or "/")


def register_preview(conn, pid, token, value, label, approved):
    require(approved is True, "Explicitly approve the selected trusted local preview URL")
    value, label = preview_url(value), text(label, 100)
    with write(conn):
        scope(conn, pid, token)
        conn.execute("""INSERT INTO workspace_previews VALUES(?,?,?,?,?)
                        ON CONFLICT(project_id) DO UPDATE SET scope_token=excluded.scope_token,
                        url=excluded.url,label=excluded.label,reviewed_at=excluded.reviewed_at""",
                     (pid, token, value, label, time.time()))
    return preview(conn, pid, token)


def forget_preview(conn, pid, token):
    with write(conn):
        scope(conn, pid, token)
        conn.execute("DELETE FROM workspace_previews WHERE project_id=? AND scope_token=?", (pid, token))
    return {"removed": True}


def preview(conn, pid, token):
    scope(conn, pid, token)
    r = conn.execute("SELECT url,label,reviewed_at FROM workspace_previews WHERE project_id=? AND scope_token=?",
                     (pid, token)).fetchone()
    if not r:
        return None
    return dict(r, url=preview_url(r["url"]), status="registered_not_checked")


def desk(conn, pid, token, task_id=None):
    # Explicit bounded database metadata only. Never read a terminal transcript, stdout, or paths.
    scope(conn, pid, token)
    args = [pid]
    filt = "m.project_id=?"
    if task_id is not None:
        positive(task_id)
        require(mission.get_task(conn, task_id)["project_id"] == pid, "Task belongs to another project")
        filt += " AND e.task_id=?"
        args.append(task_id)
    events = []
    for r in conn.execute("""SELECT e.* FROM mission_events e JOIN missions m ON m.id=e.mission_id WHERE """ + filt +
                          " ORDER BY e.id DESC LIMIT 100", args):
        row = dict(r)
        row["metadata"] = json.loads(row.pop("metadata_json"))
        events.append(run_monitor.clean_event(row))
    sql = """SELECT a.id AS attempt_id,t.id AS task_id,e.sha,e.passed,e.results_json,e.created_at
             FROM mission_evidence e JOIN mission_attempts a ON a.id=e.attempt_id
             JOIN mission_tasks t ON t.id=a.task_id JOIN missions m ON m.id=t.mission_id WHERE m.project_id=?"""
    proof_args = [pid]
    if task_id is not None:
        sql += " AND t.id=?"
        proof_args.append(task_id)
    checks = []
    for r in conn.execute(sql + " ORDER BY e.id DESC LIMIT 50", proof_args):
        result = {k: r[k] for k in ("attempt_id", "task_id", "sha", "created_at")}
        result["passed"] = bool(r["passed"])
        result["checks"] = [{k: c.get(k) for k in ("exit_code", "duration_ms", "timed_out", "output_truncated")}
                            for c in json.loads(r["results_json"])]
        checks.append(result)
    return {"events": events, "proof": checks, "preview": preview(conn, pid, token),
            "terminal": "recorded_events_only", "liveness": "not_checked", "raw_output": "not_collected"}
