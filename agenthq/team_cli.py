"""Interactive owner-local CLI for authenticated, scoped team work. No network transport."""
import argparse
from contextlib import closing
import getpass
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys
import warnings

from . import core, team_access, team_coordination as coordination, team_ownership as ownership


class Usage(argparse.ArgumentParser):
    def error(self, message):
        # argparse otherwise echoes unrecognized arguments (possibly a pasted token).
        self.exit(2, "Invalid team command. Use --help. Credentials are prompted, never CLI options.\n")


def parser():
    p = Usage(prog="python3 -m agenthq.team_cli", allow_abbrev=False,
              description="Inspect or update an existing local team workspace")
    p.add_argument("--db", required=True, help="Existing private workspace SQLite file (absolute path)")
    p.add_argument("--org", required=True, help="Exact organization identifier")
    p.add_argument("--project", required=True, type=int, help="Exact registered project ID")
    actions = p.add_subparsers(dest="op", required=True)

    def command(name, *, write=False, cas=False, retry=False):
        a = actions.add_parser(name, allow_abbrev=False)
        a.set_defaults(write=write)
        if write:
            a.add_argument("--apply", required=True, action="store_true", help="Confirm this scoped change")
        if cas:
            a.add_argument("--revision", required=True, type=int, help="Expected current revision (0 if absent)")
        if retry:
            a.add_argument("--request-id", required=True, help="32 lowercase hex digits; retain for an exact retry")
        return a

    def assignment(a):
        group=a.add_mutually_exclusive_group(required=True)
        group.add_argument("--backup")
        group.add_argument("--no-backup",action="store_true")
        a.add_argument("--due-at",type=int,default=argparse.SUPPRESS,help="UTC Unix seconds; omit to retain current deadline")

    for op in ("tasks","reviews"):
        a = command(op)
        a.add_argument("--offset", type=int, default=0)
        a.add_argument("--limit", type=int, default=25)
    command("task").add_argument("task_id",type=int)
    a = command("assign-task",write=True,cas=True)
    a.add_argument("task_id",type=int); a.add_argument("owner_id"); assignment(a)
    command("review").add_argument("subject_id")
    command("prepare-review").add_argument("attempt_id",type=int)
    a = command("open-review",write=True,cas=True)
    a.add_argument("attempt_id",type=int); a.add_argument("--checkpoint",required=True)
    a.add_argument("--state-digest",required=True)
    a = command("assign-reviewer",write=True,cas=True)
    a.add_argument("subject_id"); a.add_argument("reviewer_id"); assignment(a)
    command("escalate",write=True,cas=True).add_argument("subject_id")
    a = command("availability",write=True,cas=True)
    group=a.add_mutually_exclusive_group(required=True)
    group.add_argument("--away-until",type=int)
    group.add_argument("--available",action="store_true")
    a = command("decide",write=True,cas=True)
    a.add_argument("subject_id"); a.add_argument("decision",choices=("accepted","changes"))
    a = command("inbox")
    a.add_argument("--kind",choices=sorted(coordination.KINDS)); a.add_argument("--mine",action="store_true")
    a.add_argument("--before"); a.add_argument("--limit",type=int,default=25)
    command("history").add_argument("item_id")
    a = command("share",write=True,retry=True)
    a.add_argument("kind",choices=sorted(coordination.KINDS))
    a.add_argument("--source-kind", choices=("task","worker_message","decision_node"), default="task")
    a.add_argument("--source-id", required=True, type=int); a.add_argument("--artifact-id",type=int)
    a.add_argument("--recipient"); a.add_argument("--record-intent",action="store_true",help="Record intent only; sends nothing")
    a = command("change",write=True,cas=True,retry=True)
    a.add_argument("item_id"); a.add_argument("action",choices=("acknowledge","resolve","reopen","withdraw","revise","assign"))
    a.add_argument("--recipient"); a.add_argument("--record-intent",action="store_true")
    command("preference")
    a = command("set-preference",write=True,cas=True,retry=True)
    a.add_argument("state",choices=("on","off"))
    return p


def _secret(label):
    # Fail closed instead of getpass's default echoed fallback for a pipe/non-TTY.
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        raise ValueError("An interactive terminal is required")
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        return getpass.getpass(label)


def _open(path, write):
    f = Path(path)
    if not f.is_absolute() or f.resolve(strict=True) != f:
        raise ValueError("Use a canonical absolute path to an existing workspace")
    parent=f.parent.stat()
    if parent.st_uid != os.geteuid() or parent.st_mode & 0o022:
        raise ValueError("Use an owner-controlled workspace directory")
    st=f.stat()
    if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid() or st.st_nlink != 1 or st.st_mode & 0o022:
        raise ValueError("Use an owner-controlled local workspace file")
    conn = sqlite3.connect(f.as_uri() + ("?mode=rw" if write else "?mode=ro"), uri=True, timeout=5)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        row=conn.execute("SELECT value FROM meta WHERE key='schema'").fetchone()
        if not row or row[0] != core.SCHEMA_VERSION:
            raise ValueError("Initialize or migrate the workspace separately")
        return conn
    except BaseException:
        conn.close()
        raise


def _dispatch(conn, args, credential, scope, prompt):
    target=(conn, credential, args.org, args.project, scope)
    # Check the project even before asking someone to type shareable content.
    principal=team_access.authorize(conn, credential, args.org, "project.read", project_id=args.project, scope_token=scope)
    op=args.op
    if op in ("tasks","reviews"):
        fn = ownership.list_tasks if op=="tasks" else ownership.review_assignments
        return fn(*target,limit=args.limit,offset=args.offset)
    if op=="task": return ownership.task_status(*target,args.task_id)
    due={"due_at":args.due_at} if hasattr(args,"due_at") else {}
    if op=="availability":
        return ownership.set_availability(*target,principal["actor_id"],away_until=args.away_until,
                                          expected_revision=args.revision,approve=args.apply)
    if op=="escalate":
        return ownership.escalate_review(*target,args.subject_id,expected_revision=args.revision,approve=args.apply)
    if op=="assign-task":
        return ownership.assign_task(*target,args.task_id,owner_id=args.owner_id,backup_id=args.backup,**due,
                                     expected_revision=args.revision,approve=args.apply)
    if op=="review": return ownership.review_status(*target,args.subject_id)
    if op=="prepare-review": return ownership.prepare_review(*target,args.attempt_id)
    if op=="open-review":
        return ownership.open_review(*target,args.attempt_id,checkpoint=args.checkpoint,state_digest=args.state_digest,
                                     expected_ownership_revision=args.revision,approve=args.apply)
    if op=="assign-reviewer":
        return ownership.assign_reviewer(*target,args.subject_id,reviewer_id=args.reviewer_id,backup_id=args.backup,**due,
                                         expected_revision=args.revision,approve=args.apply)
    if op=="decide":
        return ownership.decide(*target,args.subject_id,args.decision,expected_revision=args.revision,approve=args.apply)
    if op=="inbox":
        return coordination.list_items(*target,kind=args.kind,recipient_me=args.mine,before=args.before,limit=args.limit)
    if op=="history": return coordination.history(*target,item_id=args.item_id)
    if op=="share" or (op=="change" and args.action=="revise"):
        team_access.authorize(conn, credential, args.org, "mission.write", project_id=args.project, scope_token=scope)
        text=dict(title=prompt("Title shared with this project: "),note=prompt("Note shared with this project: "))
    else:
        text={}
    if op=="share":
        source=dict(kind=args.source_kind,id=args.source_id)
        if args.artifact_id is not None: source["artifact_id"]=args.artifact_id
        return coordination.create(*target,kind=args.kind,source=source,recipient_id=args.recipient,
                                   request_id=args.request_id,notify=args.record_intent,allow_share=args.apply,**text)
    if op=="change":
        return coordination.transition(*target,item_id=args.item_id,expected_revision=args.revision,action=args.action,
            request_id=args.request_id,recipient_id=args.recipient,notify=args.record_intent,allow_change=args.apply,**text)
    if op=="preference": return coordination.notification_preference(*target)
    if op=="set-preference":
        return coordination.set_notifications(*target,enabled=args.state=="on",expected_revision=args.revision,
                                              request_id=args.request_id,allow_change=args.apply)
    raise ValueError("Unsupported team operation")


def main(argv=None):
    args=parser().parse_args(argv)
    try:
        credential=_secret("Team access credential: ")
        scope=_secret("Project registration token: ")
        with closing(_open(args.db,args.write)) as conn:
            result=_dispatch(conn,args,credential,scope,_secret)
        # Emit one terminal-safe JSON document (ASCII escapes control characters).
        print(json.dumps(result,ensure_ascii=True,indent=2,allow_nan=False))
        return 0
    except (team_access.AccessDenied, coordination.CoordinationError) as exc:
        print(str(exc),file=sys.stderr)
    except (ValueError, OSError, sqlite3.Error, EOFError, KeyboardInterrupt, getpass.GetPassWarning):
        print("Team command refused. Check the local terminal, project, authority and revision.",file=sys.stderr)
    return 1


if __name__=="__main__":
    raise SystemExit(main())
