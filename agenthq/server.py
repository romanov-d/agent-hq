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
import http.client
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer as _ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), ".."))
from agenthq import core, dashboard_catalog, workbench  # noqa: E402

# Only these shipped assets may be requested; no URL-to-filesystem mapping.
DASHBOARD_ASSETS = {
    "/assets/onboarding.js": ("onboarding.js", "text/javascript; charset=utf-8"),
    "/assets/onboarding.css": ("onboarding.css", "text/css; charset=utf-8"),
    "/assets/base.css": ("base.css", "text/css; charset=utf-8"),
    "/assets/missions.css": ("missions.css", "text/css; charset=utf-8"),
    "/assets/workstream.css": ("workstream.css", "text/css; charset=utf-8"),
    "/assets/workspace.css": ("workspace.css", "text/css; charset=utf-8"),
    "/assets/system.css": ("system.css", "text/css; charset=utf-8"),
    "/assets/pickers.css": ("pickers.css", "text/css; charset=utf-8"),
    "/assets/date-picker.css": ("date-picker.css", "text/css; charset=utf-8"),
    "/assets/review.css": ("review.css", "text/css; charset=utf-8"),
    "/assets/runtime.css": ("runtime.css", "text/css; charset=utf-8"),
    "/assets/runtime.js": ("runtime.js", "text/javascript; charset=utf-8"),
    "/assets/ecosystem.css": ("ecosystem.css", "text/css; charset=utf-8"),
    "/assets/ecosystem.js": ("ecosystem.js", "text/javascript; charset=utf-8"),
    "/assets/workflow-builder.css": ("workflow-builder.css", "text/css; charset=utf-8"),
    "/assets/workflow-builder.js": ("workflow-builder.js", "text/javascript; charset=utf-8"),
    "/assets/rules-library.css": ("rules-library.css", "text/css; charset=utf-8"),
    "/assets/rules-library.js": ("rules-library.js", "text/javascript; charset=utf-8"),
    "/assets/portfolio.css": ("portfolio.css", "text/css; charset=utf-8"),
    "/assets/portfolio.js": ("portfolio.js", "text/javascript; charset=utf-8"),
    "/assets/project-analytics.css": ("project-analytics.css", "text/css; charset=utf-8"),
    "/assets/project-analytics.js": ("project-analytics.js", "text/javascript; charset=utf-8"),
    "/assets/project-materials.css": ("project-materials.css", "text/css; charset=utf-8"),
    "/assets/project-materials.js": ("project-materials.js", "text/javascript; charset=utf-8"),
    "/assets/project-workspace.css": ("project-workspace.css", "text/css; charset=utf-8"),
    "/assets/project-workspace.js": ("project-workspace.js", "text/javascript; charset=utf-8"),
    "/assets/branding.css": ("branding.css", "text/css; charset=utf-8"),
    "/assets/branding.js": ("branding.js", "text/javascript; charset=utf-8"),
    "/assets/appearance.css": ("appearance.css", "text/css; charset=utf-8"),
    "/assets/appearance.js": ("appearance.js", "text/javascript; charset=utf-8"),
    "/assets/icons.js": ("icons.js", "text/javascript; charset=utf-8"),
    "/assets/shell.js": ("shell.js", "text/javascript; charset=utf-8"),
    "/assets/missions.js": ("missions.js", "text/javascript; charset=utf-8"),
    "/assets/overview.js": ("overview.js", "text/javascript; charset=utf-8"),
    "/assets/project-picker.js": ("project-picker.js", "text/javascript; charset=utf-8"),
    "/assets/date-picker.js": ("date-picker.js", "text/javascript; charset=utf-8"),
    "/assets/project-identity.js": ("project-identity.js", "text/javascript; charset=utf-8"),
    "/assets/project-identity.css": ("project-identity.css", "text/css; charset=utf-8"),
    "/assets/workstream.js": ("workstream.js", "text/javascript; charset=utf-8"),
    "/assets/workspace.js": ("workspace.js", "text/javascript; charset=utf-8"),
    "/assets/ledger.js": ("ledger.js", "text/javascript; charset=utf-8"),
    "/assets/collab.js": ("collab.js", "text/javascript; charset=utf-8"),
    "/assets/registry.js": ("registry.js", "text/javascript; charset=utf-8"),
    "/assets/system.js": ("system.js", "text/javascript; charset=utf-8"),
    "/assets/start.js": ("start.js", "text/javascript; charset=utf-8"),
    "/assets/brand.svg": ("brand.svg", "image/svg+xml; charset=utf-8"),
}
PORT = int(os.environ.get("AGENTHQ_PORT", 7788))


class ThreadingHTTPServer(_ThreadingHTTPServer):
    # Older Python defaults queue just five connections. Allow parallel
    # dashboard tabs to request their local assets without losing connections.
    request_queue_size = max(128, _ThreadingHTTPServer.request_queue_size)


def dashboard_missions(conn):
    """The browser gets operational metadata, never input prompts, tokens, argv or logs."""
    from agenthq import mission, run_monitor, providers, planner

    snapshot = mission.snapshot(conn)
    def pick(row, *keys):
        return {key: row.get(key) for key in keys}

    tasks = []
    for row in snapshot["tasks"]:
        task = pick(row, "id", "mission_id", "title", "status", "priority",
                    "current_attempt_id", "attempt_count", "max_attempts", "depends_on", "lease_expired", "proof_current")
        task["check_count"] = len(row.get("checks") or [])
        task["provider_profile"]=providers.public_profile(row.get("provider_profile"))
        tasks.append(task)
    attempts = []
    for row in snapshot["attempts"]:
        item = pick(row, "id", "mission_id", "task_id", "owner", "status", "checkpoint_sha",
                    "lease_expires_at", "lease_expired", "created_at", "runtime")
        # No private absolute paths or session ids in the dashboard payload.
        item["provider_run"]=providers.run_public(conn,row["id"])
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
    project_tokens = {r["id"]:r["scope_token"] for r in conn.execute("SELECT id,scope_token FROM projects")}
    missions = []
    for row in snapshot["missions"]:
        item = pick(row, "id", "project_id", "title", "status", "task_count", "verified_count")
        token = project_tokens.get(item["project_id"])
        item["editable"] = bool(token and mission._attestation_binding_current(conn,item["id"],item["project_id"],token)
                                and not planner.owns_mission(conn,item["id"]))
        missions.append(item)
    return {
        "missions": missions,
        "tasks": tasks, "attempts": attempts, "evidence": evidence,
        "events": events,
        "plans": planner.list_summaries(conn),
        "observed_at": time.time(),
    }


def do_action(a):
    if not isinstance(a, dict):
        raise ValueError("expected an action object")
    if a.get("action")=="project_choose_folder":
        if set(a)!={"action"}:raise ValueError("No folder picker parameters are accepted.")
        from agenthq import native_folder_picker
        return native_folder_picker.choose_folder()
    with closing(core.connect()) as conn:
        return _apply_action(conn, a)


def _apply_action(conn, a):
    act = a.get("action")
    if isinstance(act, str) and act.startswith("collab_"):
        from agenthq import collab_ui
        return collab_ui.action(conn,a)
    if isinstance(act, str) and act.startswith("workspace_"):
        from agenthq import workspace_api
        if act in workspace_api.ACTIONS:
            return workspace_api.dispatch(conn, a)
        raise ValueError("Unknown workspace action")
    if isinstance(act, str) and act.startswith("p3_"):
        from agenthq import p3_ui
        if act == "p3_run_garden":
            if set(a) != {"action", "preset", "repetitions"} or a["preset"] not in ("standard", "tight-budget"):
                raise ValueError("Invalid offline comparison")
            if type(a["repetitions"]) is not int or not 2 <= a["repetitions"] <= 5:
                raise ValueError("Choose two to five repetitions")
            from demo.eval_garden import garden
            data = garden(preset=a["preset"], repetitions=a["repetitions"])
            return p3_ui.garden_summary(data, fresh=True)
        if act=="p3_eval_garden":return p3_ui.eval_garden(a)
        return p3_ui.action(conn,a)
    if act in ("photo_add", "photo_view", "photo_remove"):
        from agenthq import project_materials
        return project_materials.photo_action(conn,a)
    if act in ("project_materials_list", "project_materials_preview", "project_materials_pin"):
        fields={"action","project_id","project_token"}
        if act!="project_materials_list":fields|={"commit","path","blob_oid"}
        if act=="project_materials_pin":fields|={"reviewed_sha256","confirm"}
        if set(a)!=fields:raise ValueError("Unexpected project material fields")
        from agenthq import project_materials
        scope=(conn,a["project_id"],a["project_token"])
        if act=="project_materials_list":return project_materials.list_materials(*scope)
        target=(a["commit"],a["path"],a["blob_oid"])
        if act=="project_materials_preview":return project_materials.preview(*scope,*target)
        return project_materials.pin(*scope,*target,a["reviewed_sha256"],confirm=a["confirm"])
    if act == "project_visual_set":
        if set(a) != {"action", "project_id", "project_token", "icon", "color", "expected_revision"}:
            raise ValueError("Unexpected project appearance fields")
        from agenthq import project_identity
        return project_identity.save(conn,a["project_id"],a["project_token"],icon=a["icon"],color=a["color"],expected_revision=a["expected_revision"])
    if act == "selfhost_mode_readiness":
        if set(a) != {"action", "mode"} or type(a["mode"]) is not str:
            raise ValueError("Select one deployment target")
        from agenthq import selfhost_readiness
        # The browser can select an intent, never a database pathname, bundle,
        # network binding, provider account, permission, or timeout.
        db = next(row[2] for row in conn.execute("PRAGMA database_list") if row[1] == "main")
        if not db:
            raise ValueError("Readiness requires the current durable workspace")
        return selfhost_readiness.report(db, mode=a["mode"])
    if act in ("workflow_import_json","workflow_dry_run","workflow_schedule_catalog",
               "workflow_schedule_review","workflow_schedule_save","workflow_schedule_inspect"):
        from agenthq import workflow_workspace
        return workflow_workspace.action(conn,a)
    if act == "workflow_save_draft":
        if set(a) != {"action", "project_id", "project_token", "workflow", "expected_revision", "reviewed_digest"}:
            raise ValueError("unexpected workflow draft fields")
        from agenthq import workflow_builder
        return workflow_builder.save_draft(conn, a["project_id"], a["project_token"], a["workflow"],
                                           expected_revision=a["expected_revision"], reviewed_digest=a["reviewed_digest"])
    if act in ("workflow_marketplace","workflow_review"):
        fields={"action","project_id","project_token"}|({"workflow"} if act=="workflow_review" else set())
        if set(a)!=fields:raise ValueError("unexpected workflow read fields")
        from agenthq import workflow_builder
        if act=="workflow_marketplace":return workflow_builder.marketplace(conn,a["project_id"],a["project_token"])
        return workflow_builder.review_workflow(conn,a["project_id"],a["project_token"],a["workflow"])
    if act in ("project_history_summary", "project_history_page", "project_runtime_report"):
        required={"action", "project_id", "project_token"}
        allowed=required | ({"stream", "cursor", "limit", "filters"} if act=="project_history_page" else
                            {"start_utc", "end_utc", "timezone_name"} if act=="project_runtime_report" else set())
        if act=="project_history_page": required=required|{"stream"}
        if not required<=set(a)<=allowed:
            raise ValueError("unexpected project report fields")
        if act=="project_runtime_report":
            from agenthq import project_activity_metrics
            return project_activity_metrics.report(conn,a["project_id"],a["project_token"],**{k:a[k] for k in ("start_utc","end_utc","timezone_name") if k in a})
        from agenthq import project_history
        if act=="project_history_summary": return project_history.summary(conn,a["project_id"],a["project_token"])
        return project_history.page(conn,a["project_id"],a["project_token"],a["stream"],**{k:a[k] for k in ("cursor","limit","filters") if k in a})
    if act=="project_usage_report":
        required={"action","project_id","project_token"}
        allowed=required|{"start_at","end_at","catalog_digest"}
        if not required<=set(a)<=allowed: raise ValueError("unexpected usage report fields")
        from agenthq import usage_normalization
        return usage_normalization.report(conn,a["project_id"],a["project_token"],**{k:a[k] for k in ("start_at","end_at","catalog_digest") if k in a})
    if isinstance(act,str) and (act.startswith("rule_library_") or act=="stack_detect"):
        from agenthq import rule_library_ui
        return rule_library_ui.action(conn,a)
    if act=="project_analytics_report":
        required={"action","project_id","project_token"};allowed=required|{"preset","start_utc","end_utc","catalog_digest"}
        if not required<=set(a)<=allowed: raise ValueError("unexpected project analytics fields")
        from agenthq import project_analytics
        return project_analytics.report(conn,a["project_id"],a["project_token"],**{k:a[k] for k in allowed-required if k in a})
    if act=="project_portfolio_report":
        required={"action","projects"};allowed=required|{"collections","collection_ids","project_ids","start_utc","end_utc","timezone_name","catalog_digest"}
        if not required<=set(a)<=allowed: raise ValueError("unexpected portfolio fields")
        from agenthq import portfolio
        return portfolio.report(conn,**{k:v for k,v in a.items() if k!="action"})
    if act == "p2_inspect":
        if set(a) != {"action","project_id","project_token"}:
            raise ValueError("unexpected P2 scope fields")
        from agenthq import p2_status
        return p2_status.inspect(conn,a["project_id"],a["project_token"])
    if act == "board_edit":
        return workbench.edit_task(conn, a)
    if act == "board_move":
        return workbench.move_task(conn, a)
    if act in ("session_list", "session_import", "session_export", "session_edit"):
        return workbench.session_action(conn, a)
    if act in ("registry_inspect", "registry_change"):
        from agenthq import registry
        if act == "registry_change":
            return registry.for_dashboard(conn, a)
        if set(a) != {"action", "project_id", "project_token"}:
            raise ValueError("unexpected registry fields")
        return registry.inspect(conn, a["project_id"], expected_token=a["project_token"])
    if act in ("mission_create", "mission_task_add"):
        fields = {"action", "project_id", "project_token", "title"}
        if act == "mission_task_add":
            fields |= {"mission_id", "body", "git_whitespace_check"}
        if set(a) != fields or type(a["project_id"]) is not int or not 0 < a["project_id"] < 2**63 or not isinstance(a["project_token"],str) or not a["project_token"]:
            raise ValueError("Select an exact registered project.")
        from agenthq import mission
        if act == "mission_create":
            row = mission.create_mission(conn, a["project_id"], a["title"], expected_scope_token=a["project_token"])
            return {"id": row["id"], "project_id": a["project_id"], "execution": "not_started"}
        if type(a["mission_id"]) is not int or not 0 < a["mission_id"] < 2**63 or type(a["git_whitespace_check"]) is not bool:
            raise ValueError("Expected one mission and fixed check selection.")
        checks = [{"argv":["git","diff","--check"]}] if a["git_whitespace_check"] else []
        task = mission.add_task(conn, a["mission_id"], a["title"], body=a["body"], checks=checks,
                                expected_project=(a["project_id"], a["project_token"]))
        return {"id": task["id"], "mission_id": a["mission_id"], "execution": "not_started"}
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
        from agenthq import deal_workspace
        return deal_workspace.add(conn,a)
    if act == "deal_link":
        from agenthq import deal_workspace
        return deal_workspace.link(conn,a)
    if act == "deal_set":
        fields = {k: v for k, v in a.items() if k in core.DEAL_FIELDS}
        if "project_id" in fields:
            # Legacy no-op unlinked edits remain compatible; actual link
            # changes require both exact project registrations via deal_link.
            old=conn.execute("SELECT project_id FROM deals WHERE id=?",(a["id"],)).fetchone()
            if not old or old[0] is not None or fields["project_id"] not in (None,""):
                raise ValueError("Use deal_link to change the project association")
            fields.pop("project_id")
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
        if path == "/api/onboarding":
            if self.headers.get("X-AgentHQ") != "1" or self.client_address[0] not in ("127.0.0.1", "::1"):
                return self._send(403, {"error":"Local setup only"})
            from agenthq import onboarding
            try:
                return self._send(200, dict(onboarding.status(), projects=onboarding.projects()))
            except (OSError, ValueError):
                return self._send(409, {"error":"Local setup unavailable"})
        if path in ("/api/limits", "/api/limits/setup"):
            if self.headers.get("X-AgentHQ") != "1":
                return self._send(403, {"error":"forbidden"})
            from agenthq import limits, limit_setup
            if path == "/api/limits/setup":
                try:
                    return self._send(200, limit_setup.status())
                except (OSError, ValueError):
                    return self._send(409, {"error":"Cannot read local usage preferences."})
            return self._send(200, limits.snapshot())
        if path == "/api/health":
            return self._send(200, {"service":"agent-hq", "protocol":1})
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
                from agenthq import project_identity
                project_identity.decorate(conn,st["projects"])
                st["project_picker_scope"] = ui_scope()
                st["mission_control"] = dashboard_missions(conn)
                from agenthq import overview_metrics
                st["overview_metrics"] = overview_metrics.report(conn, today=st["today"])
            from agenthq import native_folder_picker
            st["project_native_picker"] = native_folder_picker.available()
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
        if self.path not in ("/api/action", "/api/limits/setup", "/api/onboarding"):
            return self._send(404, {"error": "not found"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n < 0:
                return self._send(400, {"error": "invalid length"})
            if n > 1_000_000:
                return self._send(413, {"error": "too large"})
            payload = json.loads(self.rfile.read(n) or b"{}")
            if self.path == "/api/onboarding":
                if origin != "http://" + self.headers["Host"] or self.client_address[0] not in ("127.0.0.1", "::1"):
                    return self._send(403, {"error":"Local setup only"})
                from agenthq import onboarding
                try:
                    return self._send(200, onboarding.action(payload))
                except (ValueError, OSError):
                    return self._send(409, {"error":"Setup changed or unavailable. Review again."})
            if self.path == "/api/limits/setup":
                from agenthq import limit_setup
                try:
                    return self._send(200, limit_setup.configure(payload))
                except (OSError, ValueError):
                    return self._send(409, {"error":"Could not update local settings. Check file permissions and Claude status line settings."})
            self._send(200, dict({"ok": True}, **do_action(payload)))
        except workbench.Conflict as e:
            self._send(409, {"error": str(e)})
        except (ValueError, KeyError) as e:
            self._send(400, {"error": str(e)})


def running(port=PORT):
    """Probe only the loopback dashboard. No proxy, redirects or user records."""
    client = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
    try:
        client.request("GET", "/api/health")
        response = client.getresponse()
        return (response.status == 200 and response.getheader("Content-Type","").startswith("application/json")
                and json.loads(response.read(256)) == {"service":"agent-hq", "protocol":1})
    except (OSError, ValueError, http.client.HTTPException):
        return False
    finally:
        client.close()


def serve(port=PORT, open_browser=True):
    url = f"http://127.0.0.1:{port}"
    if running(port):
        print(f"Agent HQ is already running at {url}")
        if open_browser:
            webbrowser.open(url)
        return
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    except OSError as exc:
        raise SystemExit(f"Cannot open the local dashboard on port {port}. "
                         "Close the previous server or choose another port with ui --port.") from exc
    print(f"Agent HQ dashboard: {url}  (Ctrl+C to stop)")
    if open_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


def ensure_running(port=PORT):
    """Start the dashboard in a detached process if it is not up. Returns a message with the URL."""
    url = f"http://127.0.0.1:{port}"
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
