"""Narrow exact-current-project local operator interface to incident memory."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import stat

from . import agent_cli, core, immune
from .agent_history_contract import IMMUNE_RECALL_FILTERS, IMMUNE_RECALL_LIMIT, IMMUNE_RECALL_STATES


def _receipt_args(parser):
    parser.add_argument("--attempt", type=int, required=True)
    parser.add_argument("--receipt-id", type=int, required=True)
    parser.add_argument("--receipt-sha256", required=True)
    parser.add_argument("--case", required=True)
    parser.add_argument("--step", required=True)


def _operation(parser, action):
    if action in ("review", "retire"):
        parser.add_argument("--fingerprint", required=True)
    if action in ("record", "review"):
        _receipt_args(parser)
    if action == "review":
        parser.add_argument("--artifact", type=int, help="existing exact repaired tracked-material node")
    if action == "retire":
        parser.add_argument("--reason", choices=immune.RETIRE_REASONS, required=True)


def configure(sub):
    group = sub.add_parser("immune", help="reviewed incident memory from existing local journey evidence")
    group.add_argument("--db", help="existing canonical owner workspace")
    ops = group.add_subparsers(dest="immune_op", required=True)
    p = ops.add_parser("list");p.add_argument("--limit", type=int, default=25)
    p = ops.add_parser("show");p.add_argument("--fingerprint", required=True)
    p = ops.add_parser("recall", help="read-only exact scoped historical incident references")
    for field in IMMUNE_RECALL_FILTERS:
        p.add_argument("--"+field)
    p.add_argument("--state", choices=IMMUNE_RECALL_STATES, default="reviewed")
    p.add_argument("--limit", type=int, default=IMMUNE_RECALL_LIMIT)
    p.add_argument("--expect-registration", help="exact prior project registration digest")
    inspect = ops.add_parser("inspect").add_subparsers(dest="immune_inspect", required=True)
    for action in ("record", "review", "retire"):
        p = inspect.add_parser(action);_operation(p, action)
        p = ops.add_parser(action);_operation(p, action)
        p.add_argument("--reviewed-digest", required=True)
        p.add_argument("--allow-owner", action="store_true")
    group.set_defaults(workspace_offline=dispatch)


def _selected(conn, cwd):
    root = agent_cli._selected_root(cwd, conn)
    return agent_cli._project(conn, root)


def _preview(conn, p, args, action):
    pid, token = p["id"], p["scope_token"]
    if action in ("record", "review"):
        ref = dict(attempt=args.attempt, receipt_id=args.receipt_id, receipt_sha256=args.receipt_sha256)
    if action == "record":
        return immune.preview_record(conn, pid, token, ref, args.case, args.step)
    if action == "review":
        return immune.preview_review(conn, pid, token, args.fingerprint, ref, args.case, args.step,
                                     artifact=args.artifact)
    return immune.preview_retire(conn, pid, token, args.fingerprint, args.reason)


def _observe(conn, cwd, args):
    p = _selected(conn, cwd)
    if args.immune_op in ("show", "list"):
        value = immune.listing(conn, p["id"], p["scope_token"], limit=getattr(args, "limit", 25),
                               fp=getattr(args, "fingerprint", None))
    else:
        value = _preview(conn, p, args, args.immune_inspect)
    immune.need(immune.scope(conn, p["id"], p["scope_token"]) == value["scope"], "Incident checkout changed")
    return dict(value, project={"id": p["id"], "registration_digest": agent_cli._registration_digest(conn, p)})


def _apply(db, cwd, args):
    path = Path(db).expanduser()
    try:
        immune.need(path.is_absolute() and path.resolve(strict=True) == path, "Existing canonical owner workspace required")
        st = path.lstat()
        immune.need(stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid() and st.st_nlink == 1,
                    "Existing owner workspace required")
        with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=.5)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            p = _selected(conn, cwd)
            before = agent_cli._registration_digest(conn, p)
            def rebuild():
                current = _selected(conn, cwd)
                immune.need(agent_cli._registration_digest(conn, current) == before,
                            "Current project changed; inspect again")
                return _preview(conn, current, args, args.immune_op)
            return immune._apply(conn, p["id"], p["scope_token"], rebuild, reviewed_digest=args.reviewed_digest,
                                allow_owner=args.allow_owner)
    except (sqlite3.Error, OSError):
        raise immune.ImmuneError("Existing workspace unavailable or busy") from None


def dispatch(args):
    immune.need(not getattr(args, "project", None) and not getattr(args, "actor", None),
                "Use the exact current project; do not override scope or actor")
    db, cwd = args.db or core.db_path(), Path.cwd()
    if args.immune_op == "recall":
        from . import immune_recall
        filters = {field:getattr(args,field) for field in IMMUNE_RECALL_FILTERS if getattr(args,field) is not None}
        value = immune_recall.read_recall(db,cwd,filters,state=args.state,limit=args.limit,
                                          expect_registration=args.expect_registration)
    elif args.immune_op in ("list", "show", "inspect"):
        value = agent_cli._read_scoped(db, cwd, lambda conn, where:_observe(conn, where, args))
    else:
        value = _apply(db, cwd, args)
    print(json.dumps(value, indent=2))
    return 0
