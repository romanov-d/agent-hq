"""Actual CLI on disposable owner workspaces and Git projects only."""
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from agenthq import core

ROOT = Path(__file__).resolve().parents[1]
GROUP = "project-instructions"


class ManagedInstructions(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        self.db = self.home / "db.sqlite"
        self.conn = core.connect(str(self.db))
        self.addCleanup(self.conn.close)
        self.env = dict(PATH=os.environ.get("PATH", os.defpath), HOME=str(self.home), AGENTHQ_DB=str(self.db),
                        CODEX_HOME=str(self.home / ".codex"), PYTHONDONTWRITEBYTECODE="1",
                        GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        self.repo = self.make_repo("p")
        self.a = core.register(self.conn, str(self.repo))
        self.target = self.repo / "AGENTS.md"
        self.cli = [sys.executable, str(ROOT / "bin" / "agent-hq")]
        self.other = self.make_repo("q")
        core.register(self.conn, str(self.other))

    def make_repo(self, name):
        repo = self.root / name
        repo.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(repo)], check=True, env=self.env)
        return repo

    def run_cli(self, *args, cwd=None, db=None):
        env = dict(self.env, AGENTHQ_DB=str(db or self.db))
        return subprocess.run(self.cli + [GROUP, *args], cwd=cwd or self.repo,
                              env=env, capture_output=True, text=True, timeout=15)

    def json_call(self, *args, **kw):
        r = self.run_cli(*args, **kw)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def inspect(self, op="install", name="AGENTS.md", *extra):
        return self.json_call("inspect", "--file", name, "--operation", op, *extra)

    def apply(self, op, receipt, name="AGENTS.md", *extra):
        return self.json_call(op, "--file", name, "--reviewed-digest", receipt["review_digest"],
                              "--allow-owner", *extra)

    def test_owner_review_install_uninstall_idempotence_and_no_private_text(self):
        initial = b"# PRIVATE-USER-POLICY\r\n\r\nPreserve trailing space  "
        self.target.write_bytes(initial)
        self.target.chmod(0o640)
        # Flush registration writes before comparing the main file. A later
        # connection may otherwise checkpoint the pre-existing WAL on close.
        self.assertEqual(self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0], 0)
        before_db = self.db.read_bytes()
        plan = self.inspect()
        self.assertNotIn("PRIVATE-USER-POLICY", json.dumps(plan))
        self.assertEqual(self.target.read_bytes(), initial)
        self.assertNotEqual(self.run_cli("install", "--file", "AGENTS.md", "--reviewed-digest", plan["review_digest"]).returncode, 0)
        self.assertEqual(self.target.read_bytes(), initial)
        result = self.apply("install", plan)
        self.assertTrue(result["changed"])
        self.assertTrue(self.target.read_bytes().startswith(initial))
        managed = self.target.read_bytes()
        self.assertEqual(self.target.stat().st_mode & 0o777, 0o640)
        self.assertIn(b"agent-hq agent brief", managed)
        again = self.apply("install", self.inspect())
        self.assertFalse(again["changed"])
        self.assertEqual(self.target.read_bytes(), managed)
        # User may add text AFTER the managed block: remove only our bytes.
        self.target.write_bytes(managed + b"\r\n# User additions\r\n")
        self.assertTrue(self.apply("uninstall", self.inspect("uninstall"))["changed"])
        self.assertEqual(self.target.read_bytes(), initial+b"\r\n# User additions\r\n")
        self.assertFalse(self.apply("uninstall", self.inspect("uninstall"))["changed"])
        self.assertEqual(before_db, self.db.read_bytes())
        self.assertFalse((self.home / ".codex").exists())
        self.assertFalse((self.other / "AGENTS.md").exists())

    def test_new_file_round_trip_and_exact_restore(self):
        self.assertFalse(self.target.exists())
        receipt = self.apply("install", self.inspect())
        self.assertTrue(self.target.is_file())
        backup = receipt["backup_id"]
        restore = self.inspect("restore","AGENTS.md","--backup",backup)
        self.assertTrue(self.apply("restore",restore,"AGENTS.md","--backup",backup)["changed"])
        self.assertFalse(self.target.exists())
        self.target.write_text("Original\n")
        installed = self.apply("install", self.inspect())
        original_id = installed["backup_id"]
        after = self.target.read_bytes()
        self.target.write_bytes(after+b"Concurrent user edit")
        self.assertNotEqual(self.run_cli("inspect","--file","AGENTS.md","--operation","restore","--backup",original_id).returncode,0)
        self.assertTrue(self.target.read_bytes().endswith(b"Concurrent user edit"))

    def test_claude_is_independent_and_no_arbitrary_path(self):
        claude = self.repo / "CLAUDE.md"
        claude.write_text("# Existing Claude policy\n")
        self.apply("install", self.inspect("install","CLAUDE.md"),"CLAUDE.md")
        self.assertIn("agent-hq agent brief",claude.read_text())
        self.assertFalse(self.target.exists())
        self.apply("uninstall", self.inspect("uninstall","CLAUDE.md"),"CLAUDE.md")
        self.assertEqual(claude.read_text(),"# Existing Claude policy\n")
        self.assertNotEqual(self.run_cli("inspect","--file","../AGENTS.md").returncode,0)

    def test_stale_review_content_inode_and_registration(self):
        self.target.write_text("Original")
        plan=self.inspect()
        self.target.write_text("User changed")
        self.assertNotEqual(self.run_cli("install","--file","AGENTS.md","--allow-owner","--reviewed-digest",plan["review_digest"]).returncode,0)
        self.assertEqual(self.target.read_text(),"User changed")
        plan=self.inspect()
        copy=self.repo/"replacement"
        copy.write_bytes(self.target.read_bytes())
        os.replace(copy,self.target)
        self.assertNotEqual(self.run_cli("install","--file","AGENTS.md","--allow-owner","--reviewed-digest",plan["review_digest"]).returncode,0)
        plan=self.inspect()
        self.conn.execute("UPDATE projects SET scope_token=? WHERE id=?",("f"*32,self.a["id"]))
        self.conn.commit()
        self.assertNotEqual(self.run_cli("install","--file","AGENTS.md","--allow-owner","--reviewed-digest",plan["review_digest"]).returncode,0)
        self.assertEqual(self.target.read_text(),"User changed")

    def test_concurrent_same_review_has_one_winner(self):
        self.target.write_text("Original")
        digest=self.inspect()["review_digest"]
        cmds=[subprocess.Popen(self.cli+[GROUP,"install","--file","AGENTS.md","--allow-owner","--reviewed-digest",digest],cwd=self.repo,
                               env=self.env,text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE) for _ in range(2)]
        for proc in cmds:
            proc.communicate(timeout=20)
        self.assertEqual(sorted(p.returncode for p in cmds),[0,1])
        self.assertEqual(self.target.read_bytes().count(b"agent-hq agent brief"),1)

    def test_symlink_hardlink_special_size_and_unregistered_scope_refused(self):
        outside=self.root/"outside"
        outside.write_text("outside")
        self.target.symlink_to(outside)
        self.assertNotEqual(self.run_cli("inspect","--file","AGENTS.md").returncode,0)
        self.target.unlink()
        os.link(outside,self.target)
        self.assertNotEqual(self.run_cli("inspect","--file","AGENTS.md").returncode,0)
        self.target.unlink()
        self.target.write_bytes(b"x"*200000)
        self.assertNotEqual(self.run_cli("inspect","--file","AGENTS.md").returncode,0)
        self.assertEqual(outside.read_text(),"outside")
        sub=self.repo/"inner";sub.mkdir()
        subprocess.run(["git","init","-q",str(sub)],env=self.env,check=True)
        self.assertNotEqual(self.run_cli("inspect","--file","AGENTS.md",cwd=sub).returncode,0)
        self.assertFalse((sub/"AGENTS.md").exists())

    def test_manual_or_modified_managed_block_refused(self):
        self.target.write_text("<!-- agent-hq:local-coordination/v1 begin -->\nmanual\n<!-- agent-hq:local-coordination/v1 end -->\n")
        self.assertNotEqual(self.run_cli("inspect","--file","AGENTS.md").returncode,0)
        self.target.write_text("Original")
        self.apply("install",self.inspect())
        raw=self.target.read_bytes().replace(b"agent-hq agent brief",b"unsafe command")
        self.target.write_bytes(raw)
        self.assertNotEqual(self.run_cli("inspect","--file","AGENTS.md","--operation","uninstall").returncode,0)
        self.assertEqual(self.target.read_bytes(),raw)

    def test_backup_integrity_privacy_and_foreign_restore(self):
        self.target.write_text("Private owner instruction")
        receipt = self.apply("install", self.inspect())
        restore_id = receipt["backup_id"]
        backup_dir = next(self.home.glob(".agenthq-instructions-*"))
        self.assertEqual(backup_dir.stat().st_mode & 0o777, 0o700)
        backup_file = backup_dir / (restore_id + ".json")
        self.assertEqual(backup_file.stat().st_mode & 0o777, 0o600)
        # Exact content alone must not permit recovery to another project or file.
        other_file = self.other / "AGENTS.md"
        other_file.write_bytes(self.target.read_bytes())
        denied = self.run_cli("inspect","--file","AGENTS.md","--operation","restore","--backup",restore_id,cwd=self.other)
        self.assertNotEqual(denied.returncode,0)
        denied = self.run_cli("inspect","--file","CLAUDE.md","--operation","restore","--backup",restore_id)
        self.assertNotEqual(denied.returncode,0)
        prior = self.target.read_bytes()
        backup_file.chmod(0o644)
        self.assertNotEqual(self.run_cli("inspect","--file","AGENTS.md","--operation","restore","--backup",restore_id).returncode,0)
        backup_file.chmod(0o600)
        backup_file.write_bytes(backup_file.read_bytes()+b" ")
        self.assertNotEqual(self.run_cli("inspect","--file","AGENTS.md","--operation","restore","--backup",restore_id).returncode,0)
        self.assertEqual(self.target.read_bytes(),prior)

    def test_root_replacement_fake_git_and_backup_never_inside_repository(self):
        self.target.write_text("Original")
        receipt=self.inspect()
        original=self.repo.with_name("old-p")
        self.repo.rename(original)
        self.repo.mkdir()
        (self.repo/".git").mkdir()
        (self.repo/"AGENTS.md").write_text("Original")
        self.assertNotEqual(self.run_cli("inspect","--file","AGENTS.md").returncode,0)
        subprocess.run(["git","init","-q",str(self.repo)],check=True,env=self.env)
        self.assertNotEqual(self.run_cli("install","--file","AGENTS.md","--allow-owner","--reviewed-digest",receipt["review_digest"]).returncode,0)
        self.assertEqual((self.repo/"AGENTS.md").read_text(),"Original")
        inner=self.repo/"workspace.sqlite"
        with sqlite3.connect(inner) as into:
            self.conn.backup(into)
        self.assertNotEqual(self.run_cli("inspect","--file","AGENTS.md",db=inner).returncode,0)
        self.assertFalse(any(self.repo.glob(".agenthq-instructions-*")))

    def test_missing_db_is_never_created_and_backup_symlink_refused(self):
        from agenthq import managed_instructions as m
        missing=self.home/"missing.sqlite"
        self.assertNotEqual(self.run_cli("inspect","--file","AGENTS.md",db=missing).returncode,0)
        self.assertFalse(missing.exists())
        self.target.write_text("original")
        plan=self.inspect()
        outside=self.root/"outside-backups"
        outside.mkdir(mode=0o700)
        d=self.home/(".agenthq-instructions-"+m.digest(os.fsencode(self.db))[:32])
        d.symlink_to(outside,target_is_directory=True)
        self.assertNotEqual(self.run_cli("install","--file","AGENTS.md","--allow-owner","--reviewed-digest",plan["review_digest"]).returncode,0)
        self.assertEqual(self.target.read_text(),"original")
        self.assertEqual(list(outside.iterdir()),[])

    def test_backup_cap_no_implicit_deletion(self):
        from agenthq import managed_instructions as m
        self.target.write_text("original")
        plan=self.inspect()
        d=self.home/(".agenthq-instructions-"+m.digest(os.fsencode(self.db))[:32]);d.mkdir(mode=0o700)
        for i in range(m.MAX_BACKUPS):
            (d/str(i)).write_text("retained")
        self.assertNotEqual(self.run_cli("install","--file","AGENTS.md","--allow-owner","--reviewed-digest",plan["review_digest"]).returncode,0)
        self.assertEqual(self.target.read_text(),"original")
        self.assertEqual(len(list(d.iterdir())),m.MAX_BACKUPS)

    def test_registered_linked_worktree_has_own_instruction_target(self):
        subprocess.run(["git","-C",str(self.repo),"-c","user.name=Fixture","-c","user.email=fixture@localhost",
                        "commit","--allow-empty","-qm","fixture"],env=self.env,check=True)
        linked=self.root/"linked"
        subprocess.run(["git","-C",str(self.repo),"worktree","add","-qb","managed-instruction-fixture",str(linked)],
                       env=self.env,check=True)
        self.assertTrue((linked/".git").is_file())
        core.register(self.conn,str(linked))
        plan=self.json_call("inspect","--file","AGENTS.md",cwd=linked)
        actual=self.json_call("install","--file","AGENTS.md","--reviewed-digest",plan["review_digest"],"--allow-owner",cwd=linked)
        self.assertTrue(actual["changed"])
        self.assertTrue((linked/"AGENTS.md").exists())
        self.assertFalse(self.target.exists())
