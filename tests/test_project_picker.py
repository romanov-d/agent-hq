import contextlib
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from agenthq import core, doctor, project_picker, sandbox_store as sb, server


class LocalStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.db = self.root / "example.db"
        self.env = patch.dict(os.environ, {"HOME": str(self.root), "AGENTHQ_DB": str(self.db)})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.out = contextlib.redirect_stdout(io.StringIO())
        self.out.__enter__()
        self.addCleanup(self.out.__exit__, None, None, None)

    def test_import_only_explicit_git_roots_distinct_contexts(self):
        for parent in ("one", "two"):
            repo = self.root / parent / "shared-name"
            repo.mkdir(parents=True)
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            (repo/"README.md").write_text("private readme content")
        a = server.do_action({"action":"project_import","path":str(self.root/"one"/"shared-name")})
        b = server.do_action({"action":"project_import","path":str(self.root/"two"/"shared-name")})
        self.assertNotEqual(a["id"], b["id"])
        wanted=subprocess.check_output(["git","-C",str(self.root/"one"/"shared-name"),"symbolic-ref","--short","HEAD"],text=True).strip()
        self.assertEqual(server.do_action({"action":"project_context","id":a["id"],"project_token":a["scope_token"]}),{"id":a["id"],"scope_token":a["scope_token"],"branch":wanted})
        self.assertEqual(server.do_action({"action":"project_import","path":str(self.root/"one"/"shared-name")}),
                         {"id": a["id"], "scope_token": a["scope_token"], "existing": True})
        with contextlib.closing(core.connect()) as conn:
            core.add_task(conn, "Only B", b["id"])
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM tasks WHERE project_id=?", (a["id"],)).fetchone()[0],0)
            rows=conn.execute("SELECT slug,summary,note FROM projects ORDER BY id").fetchall()
            self.assertEqual(list(map(tuple,rows)), [("shared-name","",""),("shared-name-2","","")])
        for bad in (".", str(self.root), [], "", str(self.root/"one"/"shared-name"/".git")):
            with self.subTest(path=bad), self.assertRaises(ValueError):
                server.do_action({"action":"project_import","path":bad})
        with self.assertRaises(ValueError):
            server.do_action({"action":"project_import","path":str(self.root),"scan":True})

    def test_no_git_explicit_and_no_account_required(self):
        repo=self.root/"repo";(repo/".git").mkdir(parents=True)
        with patch("shutil.which",return_value=None), contextlib.closing(core.connect()) as conn:
            with self.assertRaisesRegex(ValueError,"Git is not installed"):
                project_picker.import_root(conn,str(repo))
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(doctor.run(conn),1)
            self.assertIn("Git not found",out.getvalue())
            self.assertIn("Codex CLI not found",out.getvalue())

    def test_roundtrip_migration_and_export_redaction(self):
        sb.init(str(self.db), True)
        with contextlib.closing(core.connect()) as conn, conn:
            conn.execute("UPDATE projects SET name='private customer', path='/private/path'")
            conn.execute("UPDATE tasks SET title='secret-placeholder',body='credential-placeholder'")
            conn.execute("UPDATE meta SET value='2' WHERE key='schema'")
        backup=self.root/"backup.db"; restored=self.root/"restored.db"; public=self.root/"stats.json"
        sb.snapshot(str(self.db),str(backup))
        sb.snapshot(str(backup),str(restored),restore=True)
        self.assertEqual(backup.stat().st_mode & 0o777,0o600)
        with contextlib.closing(sqlite3.connect(str(restored))) as conn:
            self.assertEqual(conn.execute("SELECT value FROM meta WHERE key='schema'").fetchone()[0],core.SCHEMA_VERSION)
            self.assertEqual(conn.execute("SELECT title FROM tasks").fetchall(),[("secret-placeholder",)])
        sb.export(str(self.db),str(public))
        data=public.read_text()
        self.assertEqual(json.loads(data)["task_counts"]["todo"],1)
        for word in ("secret-placeholder","private","credential-placeholder","example-project"):
            self.assertNotIn(word,data)
        with self.assertRaises(ValueError): sb.reset(str(self.db),"anything")
        sb.reset(str(restored),"RESET-SANDBOX")
        with contextlib.closing(sqlite3.connect(str(restored))) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0],0)
        with self.assertRaises(FileExistsError): sb.snapshot(str(backup),str(restored),True)

    def test_failed_migration_rolls_back_no_output(self):
        sb.init(str(self.db),True)
        with contextlib.closing(sqlite3.connect(str(self.db))) as conn,conn:
            conn.execute("UPDATE meta SET value='unknown' WHERE key='schema'")
        output=self.root/"invalid.db"
        with self.assertRaisesRegex(ValueError,"Unsupported"):
            sb.snapshot(str(self.db),str(output),restore=True)
        self.assertFalse(output.exists())
        with self.assertRaises(ValueError): sb.reset(str(self.db),"RESET-SANDBOX")
        with contextlib.closing(sqlite3.connect(str(self.db))) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0],1)

    def test_unmarked_real_store_not_modified_and_explicit_init_only(self):
        with contextlib.closing(core.connect()) as conn: core.add_task(conn,"Keep")
        for op in (lambda:sb.reset(str(self.db),"RESET-SANDBOX"),lambda:sb.export(str(self.db),str(self.root/"out")),
                   lambda:sb.snapshot(str(self.db),str(self.root/"b"))):
            with self.assertRaisesRegex(ValueError,"unmarked"):op()
        self.assertFalse((self.root/"out").exists())
        self.assertFalse((self.root/"b").exists())
        with self.assertRaises(FileExistsError):sb.init(str(self.db))
        with self.assertRaises(ValueError):sb.init("relative.db")
        with contextlib.closing(core.connect()) as conn:
            self.assertEqual(conn.execute("SELECT title FROM tasks").fetchall()[0][0],"Keep")

    def test_same_id_slug_and_root_replaced_token_fences_stale_context(self):
        from agenthq import workbench
        repo=self.root/"repo";subprocess.run(["git","init","-q",str(repo)],check=True)
        a=server.do_action({"action":"project_import","path":str(repo)})
        server.do_action({"action":"project_forget","id":a["id"],"project_token":a["scope_token"]})
        b=server.do_action({"action":"project_import","path":str(repo)})
        self.assertEqual(a["id"],b["id"])
        self.assertNotEqual(a["scope_token"],b["scope_token"])
        for request in ({"action":"project_context","id":b["id"]},
                        {"action":"project_forget","id":b["id"]},
                        {"action":"project_set","id":b["id"],"name":"Wrong"},
                        {"action":"task_add","project_id":b["id"],"title":"Wrong workspace"}):
            with self.assertRaises(workbench.Conflict):
                server.do_action({**request,"project_token":a["scope_token"]})
        with contextlib.closing(core.connect()) as conn:
            row=core.resolve_project(conn,b["id"])
            self.assertEqual(row["name"],"repo")
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0],0)
            core.set_project(conn,b["id"],name="Renamed")
            self.assertEqual(core.resolve_project(conn,b["id"])["scope_token"],b["scope_token"])
            core.set_project(conn,b["id"],path=str(self.root/"different"))
            self.assertNotEqual(core.resolve_project(conn,b["id"])["scope_token"],b["scope_token"])

    def test_scope_migration_is_additive_and_idempotent(self):
        # Exact pre-extension base: no DROP COLUMN (works with SQLite bundled with Python 3.8).
        with contextlib.closing(core._connect_base(str(self.db))) as conn:
            pid=core.register(conn,str(self.root/"old"))["id"];tid=core.add_task(conn,"Keep",pid)
        with contextlib.closing(core.connect()) as conn:
            token=core.resolve_project(conn,pid)["scope_token"]
            self.assertEqual(len(token),32)
            self.assertEqual(core.get_task(conn,tid)["title"],"Keep")
        with contextlib.closing(core.connect()) as conn:
            self.assertEqual(core.resolve_project(conn,pid)["scope_token"],token)
            second=core.register(conn,str(self.root/"another"))
            self.assertNotEqual(second["scope_token"],token)

    def test_cli_no_default_database_side_effect(self):
        sentinel=self.root/"not-opened.db"
        cli=Path(__file__).resolve().parents[1]/"bin"/"agent-hq"
        subprocess.run([str(cli),"sandbox","init","--db",str(self.db),"--example"],check=True,
                       capture_output=True,env={**os.environ,"AGENTHQ_DB":str(sentinel)})
        self.assertFalse(sentinel.exists())
