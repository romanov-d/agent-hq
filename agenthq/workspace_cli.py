"""Explicit scoped CLI. No implicit Git scans, network or shell execution."""
import json
import sys
from agenthq import core, workspace_api, workspace_records as records


def configure(sub):
    parser = sub.add_parser("workspace", help="reviewed context, recorded knowledge, worker handoff and local preview")
    parser.add_argument("--project-token", required=True, help="exact selected project registration token")
    actions = parser.add_subparsers(dest="workspace_op", required=True)
    for op in ("context-list", "memory-graph", "handoffs", "run-desk", "preview-remove"):
        p = actions.add_parser(op)
        if op == "run-desk":
            p.add_argument("--task", type=int)
    p = actions.add_parser("context-prepare")
    p.add_argument("--commit", required=True)
    p.add_argument("--budget", type=int, default=32768)
    p.add_argument("--file", action="append", required=True, help="role:literal relative tracked path (instructions/spec/allowed)")
    for op in ("context-review", "context-approve", "context-bind"):
        p = actions.add_parser(op)
        p.add_argument("packet_id", type=int)
        if op == "context-approve":
            p.add_argument("--digest", required=True)
        if op == "context-bind":
            p.add_argument("--task", type=int, required=True)
    p = actions.add_parser("memory-add")
    p.add_argument("--kind", choices=("decision", "wiki", "artifact"), required=True)
    p.add_argument("--title", required=True)
    p.add_argument("--body", default="")
    p.add_argument("--commit")
    p.add_argument("--file")
    p = actions.add_parser("memory-link")
    p.add_argument("from_id", type=int)
    p.add_argument("to_id", type=int)
    p.add_argument("--relation", required=True)
    p = actions.add_parser("memory-search")
    p.add_argument("query")
    p.add_argument("--packet", type=int)
    p = actions.add_parser("preview-register")
    p.add_argument("--url", required=True)
    p.add_argument("--label", required=True)
    p.add_argument("--approve-preview", action="store_true")
    for op in ("handoff-send", "handoff-receive", "handoff-ack"):
        p = actions.add_parser(op)
        p.add_argument("--task", type=int, required=True)
        p.add_argument("--lease-stdin", action="store_true", required=True,
                       help="read one private lease token from stdin, never argv")
        if op == "handoff-send":
            p.add_argument("--recipient", type=int, required=True)
            p.add_argument("--kind", choices=("handoff", "question", "blocker"), required=True)
            p.add_argument("--title", required=True)
            p.add_argument("--note", required=True)
            p.add_argument("--artifact", type=int)
        if op == "handoff-ack":
            p.add_argument("--message", type=int, required=True)
    parser.set_defaults(fn=dispatch)


def dispatch(conn, args):
    p = core.resolve_project(conn, args.project) if args.project else None
    if not p:
        raise ValueError("Select one registered project with -p before workspace")
    op, pid, token = args.workspace_op, p["id"], args.project_token
    if op in ("handoff-send", "handoff-receive", "handoff-ack"):
        private = sys.stdin.readline(256).strip()
        if op == "handoff-send":
            result = records.send(conn, pid, token, args.task, args.recipient, private, args.kind, args.title, args.note, args.artifact)
        elif op == "handoff-receive":
            result = records.receive(conn, pid, token, args.task, private)
        else:
            result = records.acknowledge(conn, pid, token, args.task, private, args.message)
    else:
        a = dict(action="workspace_" + op.replace("-", "_"), project_id=pid, project_token=token)
        if op == "context-prepare":
            files = [item.split(":", 1) for item in args.file]
            if any(len(param) != 2 for param in files):
                raise ValueError("Expected role:relative/path")
            a.update(commit=args.commit, budget=args.budget, files=[{"role": r, "path": path} for r, path in files])
        if op in ("context-review", "context-approve", "context-bind"):
            a["packet_id"] = args.packet_id
            if op == "context-approve":
                a["digest"] = args.digest
            if op == "context-bind":
                a["task_id"] = args.task
        if op == "memory-add":
            a.update(kind=args.kind,title=args.title,body=args.body)
            if args.commit is not None:
                a["commit"] = args.commit
            if args.file is not None:
                a["file"] = args.file
        if op == "memory-link":
            a.update(from_id=args.from_id,to_id=args.to_id,relation=args.relation)
        if op == "memory-search":
            a["query"] = args.query
            if args.packet is not None:
                a["packet_id"] = args.packet
        if op == "run-desk" and args.task is not None:
            a["task_id"] = args.task
        if op == "preview-register":
            a.update(url=args.url,label=args.label,approved=args.approve_preview)
        result = workspace_api.dispatch(conn, a)
    print(json.dumps(result, ensure_ascii=False, indent=2))
