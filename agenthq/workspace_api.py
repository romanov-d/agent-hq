"""Small strict dashboard API. Worker lease capabilities are deliberately excluded here."""
from agenthq import workspace_context as context, workspace_records as records, mission

_SCOPED = {"action", "project_id", "project_token"}
_ACTIONS = {
    "workspace_context_list": (set(), set()),
    "workspace_context_prepare": ({"commit", "budget", "files"}, set()),
    "workspace_context_review": ({"packet_id"}, set()),
    "workspace_context_approve": ({"packet_id", "digest"}, set()),
    "workspace_context_bind": ({"packet_id", "task_id"}, set()),
    "workspace_memory_graph": (set(), set()),
    "workspace_memory_add": ({"kind", "title", "body"}, {"commit", "file"}),
    "workspace_memory_link": ({"from_id", "to_id", "relation"}, set()),
    "workspace_memory_search": ({"query"}, {"packet_id"}),
    "workspace_handoffs": (set(), set()),
    "workspace_run_desk": (set(), {"task_id"}),
    "workspace_preview_register": ({"url", "label", "approved"}, set()),
    "workspace_preview_remove": (set(), set()),
}
ACTIONS = frozenset(_ACTIONS)


def dispatch(conn, a):
    action = a["action"]
    required, optional = _ACTIONS[action]
    context.require(_SCOPED | required <= set(a) <= _SCOPED | required | optional,
                    "Unexpected or missing workspace fields")
    pid, token = a["project_id"], a["project_token"]
    context.scope(conn, pid, token)
    args = (conn, pid, token)
    if action == "workspace_context_list":
        # No blob bytes, task bodies, grants, or raw logs in this automatic list.
        tasks = [dict(id=r["id"], title=r["title"], status=r["status"], mission_id=r["mission_id"], attempt_count=r["attempt_count"])
                 for r in conn.execute("""SELECT t.id,t.title,t.status,t.mission_id, (SELECT count(*) FROM mission_attempts a WHERE a.task_id=t.id) AS attempt_count FROM mission_tasks t
                                           JOIN missions m ON m.id=t.mission_id WHERE m.project_id=?
                                           ORDER BY t.id DESC LIMIT 200""", (pid,))]
        bindings = [dict(r) for r in conn.execute("""SELECT c.task_id,c.packet_id FROM workspace_task_context c
                                   JOIN workspace_packets p ON p.id=c.packet_id WHERE p.project_id=? AND p.scope_token=?""", (pid, token))]
        return {"packets": context.packets(*args), "tasks": tasks, "bindings": bindings}
    if action == "workspace_context_prepare":
        return {"packet": context.prepare(*args, a["commit"], a["budget"], a["files"])}
    if action == "workspace_context_review":
        return {"packet": context.review(*args, a["packet_id"])}
    if action == "workspace_context_approve":
        return {"packet": context.approve(*args, a["packet_id"], a["digest"])}
    if action == "workspace_context_bind":
        return context.bind(*args, a["packet_id"], a["task_id"])
    if action == "workspace_memory_graph":
        return records.graph(*args)
    if action == "workspace_memory_add":
        return {"node": records.create_node(*args, a["kind"], a["title"], a["body"], a.get("commit"), a.get("file"))}
    if action == "workspace_memory_link":
        return {"edge": records.relation(*args, a["from_id"], a["to_id"], a["relation"])}
    if action == "workspace_memory_search":
        return records.search(*args, a["query"], a.get("packet_id"))
    if action == "workspace_handoffs":
        return records.messages(*args)
    if action == "workspace_run_desk":
        return records.desk(*args, a.get("task_id"))
    if action == "workspace_preview_register":
        return {"preview": records.register_preview(*args, a["url"], a["label"], a["approved"])}
    if action == "workspace_preview_remove":
        return records.forget_preview(*args)
    raise ValueError("Unknown workspace action")
