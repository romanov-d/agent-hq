"""Opt-in disposable local stores. No operation ever falls back to AGENTHQ_DB."""
import json
import os
import shlex
import sqlite3
import stat
from contextlib import closing, contextmanager
from pathlib import Path

from agenthq import core

MARK = "disposable-synthetic-v1"


def explicit(path):
    if not path or not os.path.isabs(path) or os.path.realpath(path) == os.path.realpath(
            os.path.expanduser("~/.agent-hq/agent-hq.db")):
        raise ValueError("Supply an absolute disposable database path, not the default store.")
    path = Path(path)
    if path.is_symlink():
        raise ValueError("Choose a regular file, not a symlink.")
    return path


@contextmanager
def fresh(path):
    path = explicit(path)
    # O_EXCL rejects existing files, including links. Leave existing paths untouched.
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(fd)
    try:
        yield path
    except BaseException:
        path.unlink()
        raise


def marked(conn):
    try:
        row = conn.execute("SELECT value FROM meta WHERE key='sandbox_kind'").fetchone()
    except sqlite3.DatabaseError as exc:
        raise ValueError("Not an Agent HQ synthetic sandbox.") from exc
    if not row or row[0] != MARK:
        raise ValueError("Refusing to operate on an unmarked store. Use 'sandbox init' with a new path.")


@contextmanager
def source(path, writable=False):
    path = explicit(path)
    st = path.stat()
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        raise ValueError("Choose a regular non-linked sandbox database.")
    with closing(sqlite3.connect(path.as_uri() + ("?mode=rw" if writable else "?mode=ro"), uri=True,
                                 timeout=5)) as conn:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA trusted_schema=OFF")
        marked(conn)
        yield conn


def init(path, example=False):
    with fresh(path) as dest, closing(core.connect(str(dest))) as conn, conn:
        conn.execute("INSERT INTO meta(key,value) VALUES('sandbox_kind',?)", (MARK,))
        if example:
            pid = conn.execute("INSERT INTO projects(slug,name,created_at,updated_at) VALUES(?,?,?,?)",
                               ("example-project", "Example project", core.now(), core.now())).lastrowid
            core.add_task(conn, "Review the example change", pid)
    print("Synthetic sandbox created. Offline dashboard (stop with Ctrl+C):")
    print("AGENTHQ_DB=%s bin/agent-hq ui" % shlex.quote(str(dest)))


def snapshot(path, output, restore=False):
    with source(path) as src, fresh(output) as dest:
        with closing(sqlite3.connect(str(dest))) as target:
            src.backup(target)
            if target.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise ValueError("Backup integrity check failed.")
        if restore:
            with closing(core.connect(str(dest))) as target:
                marked(target)
                if target.execute("PRAGMA foreign_key_check").fetchone():
                    raise ValueError("Restored database failed reference checks.")
    print("Restored full workspace into a new sandbox." if restore else
          "Private full SQLite backup (includes free text and stored paths); do not share.")
    print("Source: %s\nDestination: %s" % (path, output))


def export(path, output):
    # This is intentionally a different format than a full backup: zero free text or identifiers.
    states = ("todo", "doing", "blocked", "review", "done", "drop")
    with source(path) as conn, conn:
        conn.execute("BEGIN")
        counts = {s: conn.execute("SELECT COUNT(*) FROM tasks WHERE status=?", (s,)).fetchone()[0] for s in states}
        data = {"format": "agent-hq-sandbox-counts-v1", "projects": conn.execute(
            "SELECT COUNT(*) FROM projects").fetchone()[0], "task_counts": counts}
    with fresh(output) as dest:
        dest.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print("Exported aggregate counts only. No names, paths, prompts, identities or credentials.")
    print("Source: %s\nDestination: %s" % (path, output))


def reset(path, confirmation):
    if confirmation != "RESET-SANDBOX":
        raise ValueError("Reset requires --confirm RESET-SANDBOX. Keep a private backup first.")
    # SQLite's backup API replaces the marked destination in a transaction. The new
    # empty store gets the current schema from core, including new additive migrations.
    with source(path, True) as dest, closing(core.connect(":memory:")) as clean:
        schema = dest.execute("SELECT value FROM meta WHERE key='schema'").fetchone()
        if not schema or schema[0] != core.SCHEMA_VERSION:
            raise ValueError("This sandbox has a different schema; restore/migrate a copy before reset.")
        with clean:
            clean.execute("INSERT INTO meta(key,value) VALUES('sandbox_kind',?)", (MARK,))
        clean.backup(dest)
    print("Reset synthetic sandbox: %s. All workspace records removed; repository files were not touched." % path)


def configure(sub):
    sb = sub.add_parser("sandbox", help="explicit offline synthetic store; never defaults to a personal DB")
    cmds = sb.add_subparsers(dest="sandbox_action", required=True)
    for name in ("init", "backup", "restore", "export", "reset"):
        p = cmds.add_parser(name)
        p.add_argument("--db", required=True, help="absolute synthetic DB path (source for backup/restore)")
        if name in ("backup", "restore", "export"):
            p.add_argument("--out", required=True, help="new, nonexisting absolute output path")
        if name == "init":
            p.add_argument("--example", action="store_true", help="add one labeled fictional project and task")
        if name == "reset":
            p.add_argument("--confirm", required=True, choices=["RESET-SANDBOX"])
        p.set_defaults(fn=dispatch)


def dispatch(_conn, args):
    op = args.sandbox_action
    try:
        if op == "init":
            return init(args.db, args.example)
        if op == "export":
            return export(args.db, args.out)
        if op == "reset":
            return reset(args.db, args.confirm)
        return snapshot(args.db, args.out, restore=(op == "restore"))
    except sqlite3.DatabaseError as exc:
        raise ValueError("SQLite operation failed: %s" % exc) from exc
