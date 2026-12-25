"""Local dashboard server for Agent HQ. Standard library only.

Binds to 127.0.0.1. Writes require the X-AgentHQ header, which a cross-site page
cannot send without a preflight this server never approves, and the Host header
must be local, which blocks DNS-rebinding tricks.
"""
import json
import os
import re
from contextlib import closing
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), ".."))
from agenthq import core, dashboard_catalog, workbench  # noqa: E402

# Only these shipped assets may be requested; no URL-to-filesystem mapping.
DASHBOARD_ASSETS = {
    "/assets/base.css": ("base.css", "text/css; charset=utf-8"),
    "/assets/missions.css": ("missions.css", "text/css; charset=utf-8"),
    "/assets/workspace.css": ("workspace.css", "text/css; charset=utf-8"),
    "/assets/system.css": ("system.css", "text/css; charset=utf-8"),
    "/assets/icons.js": ("icons.js", "text/javascript; charset=utf-8"),
    "/assets/shell.js": ("shell.js", "text/javascript; charset=utf-8"),
    "/assets/missions.js": ("missions.js", "text/javascript; charset=utf-8"),
    "/assets/overview.js": ("overview.js", "text/javascript; charset=utf-8"),
    "/assets/project-picker.js": ("project-picker.js", "text/javascript; charset=utf-8"),
    "/assets/workspace.js": ("workspace.js", "text/javascript; charset=utf-8"),
    "/assets/ledger.js": ("ledger.js", "text/javascript; charset=utf-8"),
    "/assets/registry.js": ("registry.js", "text/javascript; charset=utf-8"),
    "/assets/system.js": ("system.js", "text/javascript; charset=utf-8"),
    "/assets/start.js": ("start.js", "text/javascript; charset=utf-8"),
    "/assets/brand.svg": ("brand.svg", "image/svg+xml; charset=utf-8"),
}
PORT = int(os.environ.get("AGENTHQ_PORT", 7788))


def dashboard_missions(conn):
    """The browser gets operational metadata, never input prompts, tokens, argv or logs."""
    from agenthq import mission, run_monitor

    snapshot = mission.snapshot(conn)
    def pick(row, *keys):
        return {key: row.get(key) for key in keys}

    tasks = []
    for row in snapshot["tasks"]:
        task = pick(row, "id", "mission_id", "title", "status", "priority",
                    "current_attempt_id", "attempt_count", "max_attempts", "depends_on", "lease_expired", "proof_current")
        task["check_count"] = len(row.get("checks") or [])
        tasks.append(task)
    attempts = []
    for row in snapshot["attempts"]:
        item = pick(row, "id", "mission_id", "task_id", "owner", "status", "checkpoint_sha",
                    "lease_expires_at", "lease_expired", "created_at", "runtime")
        # No private absolute paths or session ids in the dashboard payload.
        item["worktree_name"] = os.path.basename((row.get("worktree") or "").rstrip("/"))
        attempts.append(item)
    evidence = []
    for row in snapshot["evidence"]:
        item = pick(row, "id", "mission_id", "task_id", "attempt_id", "sha", "passed", "created_at")
        item["results"] = []
        for result in row.get("results", []):
            details = pick(result, "exit_code", "duration_ms", "timed_out", "output_truncated")
            argv = result.get("argv") or []
            details["label"] = {"git": "Git check", "python3": "Python check", "python": "Python check", "node": "Node tests"
                                }.get(argv[0] if argv else "", "Check")
            item["results"].append(details)
        evidence.append(item)
    events = [run_monitor.clean_event(row) for row in snapshot["events"]]
    return {
        "missions": [pick(r, "id", "project_id", "title", "status", "task_count", "verified_count")
                     for r in snapshot["missions"]],
        "tasks": tasks, "attempts": attempts, "evidence": evidence,
        "events": events,
        "observed_at": time.time(),
    }


def do_action(a):
    if not isinstance(a, dict):
        raise ValueError("expected an action object")
    with closing(core.connect()) as conn:
        return _apply_action(conn, a)


def _apply_action(conn, a):
    act = a.get("action")
    if act == "board_edit":
        return workbench.edit_task(conn, a)
    if act in ("session_list", "session_import", "session_export", "session_edit"):
        return workbench.session_action(conn, a)
    if act in ("registry_inspect", "registry_change"):
        from agenthq import registry
        if act == "registry_change":
            return registry.for_dashboard(conn, a)
        if set(a) != {"action", "project_id", "project_token"}:
            raise ValueError("unexpected registry fields")
        return registry.inspect(conn, a["project_id"], expected_token=a["project_token"])
    if act == "mission_requeue":
        if (set(a) not in ({"action", "task_id"}, {"action", "task_id", "attempt_id"})
                or ("attempt_id" in a and (type(a["attempt_id"]) is not int or not 0 < a["attempt_id"] < 2**63))
                or type(a["task_id"]) is not int
                or not 0 < a["task_id"] < 2**63):
            raise ValueError("expected one positive integer task_id")
        from agenthq import mission
        mission.requeue(conn, a["task_id"], expected_attempt=a.get("attempt_id"))
        return {"task_id": a["task_id"]}
    pid = lambda: a.get("project_id") or None
    if act == "task_add":
        fenced = bool(pid()) and "project_token" in a
        if fenced:
            conn.execute("BEGIN IMMEDIATE")
        try:
            if fenced:
                from agenthq.project_picker import require_scope
                require_scope(conn, pid(), a["project_token"])
            return {"id": core.add_task(conn, a["title"], pid(), a.get("parent_id"),
                                        int(a.get("priority", 2)), a.get("due") or None,
                                        a.get("assignee", ""), a.get("body", ""), "me",
                                        a.get("status", "todo"))}
        except BaseException:
            if fenced:
                conn.rollback()
            raise
    if act == "task_set":
        if "project_id" in a:
            raise ValueError("Use revision-fenced board_edit to change a task project")
        fields = {k: v for k, v in a.items() if k in core.TASK_FIELDS}
        return {"task": core.set_task(conn, int(a["id"]), **fields)}
    if act == "log":
        return {"id": core.log(conn, a["text"], a.get("kind", "note"), pid(), a.get("task_id"))}
    if act == "project_context":
        if set(a) != {"action", "id", "project_token"}:
            raise ValueError("Expected one project ID and scope token.")
        from agenthq.project_picker import selected_context
        return selected_context(conn, a["id"], a["project_token"])
    if act == "project_import":
        if set(a) != {"action", "path"}:
            raise ValueError("Expected one explicit repository path.")
        from agenthq.project_picker import import_root
        return import_root(conn, a["path"])
    if act == "project_set":
        fields = {k: v for k, v in a.items() if k in core.PROJECT_FIELDS}
        core.set_project(conn, int(a["id"]), expected_scope_token=a.get("project_token"), **fields)
        return {}
    if act == "project_forget":
        core.forget_project(conn, int(a["id"]), expected_scope_token=a.get("project_token"))
        return {}
    if act == "deal_add":
        return {"id": core.add_deal(conn, a["client"], a.get("amount", 0), a.get("title", ""),
                                    a.get("stage", "lead"), pid(), a.get("currency", "USD"),
                                    a.get("next_action", ""), a.get("next_at") or None)}
    if act == "deal_set":
        fields = {k: v for k, v in a.items() if k in core.DEAL_FIELDS}
        core.set_deal(conn, int(a["id"]), **fields)
        return {}
    if act == "deal_delete":
        core.delete_deal(conn, int(a["id"]))
        return {}
    if act == "pay":
        core.pay(conn, int(a["id"]), float(a["amount"]), a.get("note", ""))
        return {}
    raise ValueError(f"unknown action {act}")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' "
                         "'unsafe-inline'; script-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                         "object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        self.end_headers()
        self.wfile.write(data)

    def _host_ok(self):
        hosts = self.headers.get_all("Host") or []
        if len(hosts) != 1:
            return False
        return bool(re.fullmatch(r"(?:localhost|127\.0\.0\.1|\[::1\])(?::[0-9]{1,5})?", hosts[0]))

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, {"error": "forbidden host"})
        path = self.path.split("?")[0]
        review = re.fullmatch(r"/review/([1-9][0-9]{0,17})(/packet\.json)?", path)
        if review and self.path == path:
            from agenthq.review_ui import dashboard
            try:
                with closing(core.connect()) as conn:
                    conn.execute("BEGIN")
                    if review.group(2):
                        from agenthq.review_packet import packet
                        return self._send(200, packet(conn, int(review.group(1))))
                    content = dashboard(conn, int(review.group(1)))
                return self._send(200, content, "text/html; charset=utf-8")
            except (ValueError, OSError):
                return self._send(404, {"error":"Exact review checkpoint or evidence unavailable"})
        if path == "/api/state":
            with closing(core.connect()) as conn:
                # One read transaction pins mission counts, evidence and events to the same snapshot.
                conn.execute("BEGIN")
                from agenthq.project_picker import ui_scope
                st = core.state(conn)
                st["project_picker_scope"] = ui_scope()
                st["mission_control"] = dashboard_missions(conn)
            st["capabilities"] = dashboard_catalog.snapshot(db_read=True)
            return self._send(200, st)
        handoff = re.fullmatch(r"/api/handoff/([1-9][0-9]{0,17})/([1-9][0-9]{0,17})", path)
        if handoff:
            from agenthq import run_monitor
            try:
                with closing(core.connect()) as conn:
                    conn.execute("BEGIN")
                    data = run_monitor.handoff(conn, *map(int, handoff.groups()))
                return self._send(200, data)
            except ValueError:
                return self._send(404, {"error": "run not found"})
        if path in ("/", "/index.html"):
            page = dashboard_catalog.read_packaged(("agenthq", "dashboard.html"), 512 * 1024)
            if page is not None:
                return self._send(200, page, "text/html; charset=utf-8")
        if path in DASHBOARD_ASSETS:
            filename, ctype = DASHBOARD_ASSETS[path]
            asset = dashboard_catalog.read_packaged(("agenthq", "dashboard", filename),
                                                     512 * 1024)
            if asset is not None:
                return self._send(200, asset, ctype)
        self._send(404, {"error": "not found"})

    def do_POST(self):
        if not self._host_ok() or self.headers.get("X-AgentHQ") != "1":
            return self._send(403, {"error": "forbidden"})
        origin = self.headers.get("Origin")
        if ((origin is not None and origin != "http://" + self.headers["Host"])
                or self.headers.get("Sec-Fetch-Site") == "cross-site"):
            return self._send(403, {"error": "forbidden origin"})
        if self.path != "/api/action":
            return self._send(404, {"error": "not found"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n < 0:
                return self._send(400, {"error": "invalid length"})
            if n > 1_000_000:
                return self._send(413, {"error": "too large"})
            payload = json.loads(self.rfile.read(n) or b"{}")
            self._send(200, dict({"ok": True}, **do_action(payload)))
        except workbench.Conflict as e:
            self._send(409, {"error": str(e)})
        except (ValueError, KeyError) as e:
            self._send(400, {"error": str(e)})


def running(port=PORT):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=1) as r:
            return r.status == 200
    except Exception:
        return False


def serve(port=PORT, open_browser=True):
    url = f"http://localhost:{port}"
    if running(port):
        print(f"Agent HQ is already running at {url}")
        if open_browser:
            webbrowser.open(url)
        return
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"Agent HQ dashboard: {url}  (Ctrl+C to stop)")
    if open_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


def ensure_running(port=PORT):
    """Start the dashboard in a detached process if it is not up. Returns a message with the URL."""
    url = f"http://localhost:{port}"
    if running(port):
        return f"Dashboard is running at {url}"
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", port)) == 0:
            return f"Port {port} is taken by another program. Set AGENTHQ_PORT and try again."
    cli = os.path.join(os.path.dirname(core.HERE), "bin", "agent-hq")
    subprocess.Popen([sys.executable, cli, "ui", "--no-open", "--port", str(port)],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     stdin=subprocess.DEVNULL, start_new_session=True)
    for _ in range(30):
        if running(port):
            return f"Dashboard started at {url}"
        time.sleep(0.1)
    return f"Dashboard is starting at {url}"


if __name__ == "__main__":
    serve(int(sys.argv[1]) if len(sys.argv) > 1 else PORT)
