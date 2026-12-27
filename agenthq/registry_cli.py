"""Project-bound operator commands; compatible with Python 3.8."""
import json
from . import core, registry


def configure(sub):
    area = sub.add_parser("registry", help="review project skill pins and metadata-only MCP profiles")
    commands = area.add_subparsers(dest="registry_op", required=True)
    for op in ("list", "inspect", "context", "pin", "enable", "disable", "uninstall", "probe"):
        p = commands.add_parser(op)
        if op not in ("list", "context"):
            p.add_argument("ref", help="skill:NAME or mcp:NAME")
        if op in registry.OPS or op == "probe":
            p.add_argument("--project-token", required=True, help="identity from the reviewed registry item")
        if op in registry.OPS:
            p.add_argument("--version", required=True)
            p.add_argument("--sha256", required=True)
        if op == "pin":
            p.add_argument("--endpoint", default="")
        if op == "probe":
            p.add_argument("--approve-listing", action="store_true")
        p.set_defaults(fn=run)


def run(conn, args):
    if args.project and args.project.isdigit() and (len(args.project) > 19 or int(args.project) >= 2**63):
        raise ValueError("invalid project id")
    p = core.resolve_project(conn, args.project) if args.project else None
    if not p:
        raise ValueError("use -p PROJECT before registry; no implicit selection")
    project, op = p["id"], args.registry_op
    reviewed_token = getattr(args, "project_token", p["scope_token"])
    if reviewed_token != p["scope_token"]:
        raise ValueError("project identity changed; select and inspect again")
    rows = registry.inspect(conn, project, include_instructions=op in ("inspect", "context"),
                            expected_token=reviewed_token)["entries"]
    ref = getattr(args, "ref", None)
    item = next((x for x in rows if x["ref"] == ref), None)
    if ref and not item:
        raise ValueError("unknown registry item")
    if op == "list":
        out = rows
    elif op in ("inspect", "context"):
        out = item if op == "inspect" else [
            x for x in rows if x["kind"] == "skill" and x["status"] == "enabled"]
    elif op == "probe":
        from .registry_probe import probe
        out = probe(conn, project, ref, args.approve_listing, reviewed_token)
    else:
        out = registry.change(conn, project, ref, op, args.version, args.sha256, getattr(args, "endpoint", ""), expected_revision=item["revision"],
                              project_token=reviewed_token)
    print(json.dumps(out, indent=2))
