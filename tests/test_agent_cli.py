"""Actual provider-neutral command on two disposable project ledgers."""
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from agenthq import agent_cli, core, mission

ROOT=Path(__file__).resolve().parents[1]


class AgentBrief(unittest.TestCase):
    def setUp(self):
        if not shutil.which("git"):self.skipTest("local Git required")
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.db=self.root/"workspace.sqlite"
        self.conn=core.connect(str(self.db));self.addCleanup(self.conn.close)
        self.repo=self.make_git("current")
        self.other=self.make_git("other")
        self.a=core.register(self.conn,str(self.repo),name="Current fixture")
        self.b=core.register(self.conn,str(self.other),name="Other fixture")
        self.pid=self.a["id"]
        self.tid=core.add_task(self.conn,"Review UI",self.pid,priority=1)
        core.add_task(self.conn,"API_KEY='synthetic-placeholder-key-value'",self.pid,priority=2)
        core.add_task(self.conn,"OTHER-PROJECT-PRIVATE-TITLE",self.b["id"])
        core.log(self.conn,"RAW-PRIVATE-JOURNAL-CONTENT",project_id=self.pid,kind="result",task_id=self.tid)
        core.log(self.conn,"OTHER-PROJECT-PRIVATE-JOURNAL",project_id=self.b["id"])
        self.mid=mission.create_mission(self.conn,self.pid,"Current mission")["id"]
        self.mt=mission.add_task(self.conn,self.mid,"Review exact checkpoint",body="RAW-PRIVATE-PROMPT")["id"]
        foreign=mission.create_mission(self.conn,self.b["id"],"OTHER-PROJECT-MISSION")["id"]
        mission.add_task(self.conn,foreign,"OTHER-PROJECT-MISSION-TASK")
        self.conn.execute("UPDATE mission_tasks SET status='review' WHERE id=?",(self.mt,))
        self.conn.execute("UPDATE tasks SET status='blocked' WHERE id=?",(self.tid,))
        self.conn.execute("INSERT INTO sessions(project_id,session_id,cwd,started_at,provider) VALUES(?,?,?,?,?)",
                         (self.pid,"RAW-NATIVE-SESSION-ID",str(self.repo),"2026-12-25","codex"))
        self.conn.commit()
        self.token=self.conn.execute("SELECT scope_token FROM projects WHERE id=?",(self.pid,)).fetchone()[0]
        self.sub=self.repo/"src";self.sub.mkdir()

    def make_git(self,name):
        repo=self.root/name;repo.mkdir()
        subprocess.run([shutil.which("git"),"init","-q",str(repo)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                       env={"PATH":os.defpath,"HOME":str(self.root),"GIT_CONFIG_NOSYSTEM":"1","GIT_CONFIG_GLOBAL":os.devnull})
        return repo

    def run_cli(self,cwd,*args,db=None):
        env={k:os.environ[k] for k in ("HOME","PATH","TMPDIR","LANG") if k in os.environ}
        env.update(PYTHONDONTWRITEBYTECODE="1",AGENTHQ_DB=str(db or self.db))
        return subprocess.run([sys.executable,str(ROOT/"bin"/"agent-hq"),*args],cwd=cwd,env=env,
                              text=True,capture_output=True,timeout=10)

    def test_real_cli_current_scope_read_only_and_no_secrets(self):
        before=self.db.read_bytes()
        r=self.run_cli(self.sub,"agent","brief")
        self.assertEqual(r.returncode,0,r.stderr)
        result=json.loads(r.stdout)
        self.assertEqual(result["project"]["id"],self.pid)
        self.assertEqual(result["attention"]["board"]["blocked"],1)
        self.assertEqual(result["attention"]["missions"]["review"],1)
        self.assertEqual(result["board_tasks"]["items"][0]["title"],"Review UI")
        self.assertIsNone(result["board_tasks"]["items"][1]["title"])
        self.assertEqual(result["mission_tasks"]["items"][0]["id"],self.mt)
        self.assertEqual(result["agent_session_records"]["codex"]["recorded_open"],1)
        self.assertEqual(result["journal_metadata"]["items"][0]["kind"],"result")
        for forbidden in ("OTHER-PROJECT","RAW-PRIVATE","RAW-NATIVE","synthetic-placeholder-key-value",self.token,str(self.repo),str(self.db)):
            self.assertNotIn(forbidden,r.stdout)
        self.assertEqual(before,self.db.read_bytes())

    def test_nested_repository_refused_and_no_explicit_scope_override(self):
        nested=self.sub/"nested";nested.mkdir()
        subprocess.run([shutil.which("git"),"init","-q",str(nested)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                       env={"PATH":os.defpath,"HOME":str(self.root),"GIT_CONFIG_NOSYSTEM":"1","GIT_CONFIG_GLOBAL":os.devnull})
        self.assertNotEqual(self.run_cli(nested,"agent","brief").returncode,0)
        self.assertNotEqual(self.run_cli(self.repo,"-p",str(self.b["id"]),"agent","brief").returncode,0)
        # Explicit nested non-Git project must not silently select its parent.
        p=self.sub/"non-git";p.mkdir();core.register(self.conn,str(p),name="Nested fixture")
        d=p/"child";d.mkdir()
        self.assertNotEqual(self.run_cli(d,"agent","brief").returncode,0)
        self.assertEqual(json.loads(self.run_cli(p,"agent","brief").stdout)["project"]["name"],"Nested fixture")

    def test_stale_registration_digest_missing_db_and_page_bounds(self):
        result=json.loads(self.run_cli(self.repo,"agent","brief","--limit","1").stdout)
        self.assertTrue(result["board_tasks"]["truncated"])
        self.assertEqual(len(result["board_tasks"]["items"]),1)
        digest=result["project"]["registration_digest"]
        self.assertNotEqual(self.run_cli(self.repo,"agent","brief","--expect-registration","0"*64).returncode,0)
        copied=self.root/"copied.sqlite"
        with sqlite3.connect(str(copied)) as target:self.conn.backup(target)
        self.assertNotEqual(self.run_cli(self.repo,"agent","brief","--expect-registration",digest,db=copied).returncode,0)
        self.conn.execute("UPDATE projects SET scope_token=? WHERE id=?",("f"*32,self.pid));self.conn.commit()
        self.assertNotEqual(self.run_cli(self.repo,"agent","brief","--expect-registration",digest).returncode,0)
        missing=self.root/"does-not-exist.sqlite"
        self.assertNotEqual(self.run_cli(self.repo,"agent","brief",db=missing).returncode,0)
        self.assertFalse(missing.exists())

    def test_catalog_includes_every_dashboard_surface_and_does_not_open_db(self):
        missing=self.root/"never-created.sqlite"
        r=self.run_cli(self.root,"agent","commands",db=missing)
        self.assertEqual(r.returncode,0,r.stderr)
        data=json.loads(r.stdout)
        self.assertFalse(missing.exists())
        self.assertEqual(data["provider_support"]["built_in_chat"],"optional_owner_tls_local_drafts_only")
        chat_boundary=data["provider_support"]["built_in_chat_boundary"]
        for phrase in ("owner-authenticated TLS","bound project-local store","local drafts only",
                       "No live model dispatch","provider authentication","streaming","default public server"):
            self.assertIn(phrase,chat_boundary)
        owner,=data["owner_operations"]
        self.assertEqual(owner["command"],"agent-hq project-instructions --help")
        self.assertEqual(owner["scope"],"exact_registered_git_root")
        self.assertIn("Owner-only",owner["approval"])
        help_text=self.run_cli(self.root,"project-instructions","--help",db=missing)
        self.assertEqual(help_text.returncode,0,help_text.stderr)
        self.assertIn("inspect",help_text.stdout)
        self.assertFalse(missing.exists())
        names={s["surface"] for s in data["surfaces"]}
        dashboard=(ROOT/"agenthq"/"dashboard"/"shell.js").read_text()
        import re
        known=set(re.findall(r"\['([^']+)','[a-z-]+'\]",dashboard.split("const VIEWS=")[0]))
        known.discard("Overview")
        self.assertTrue(known<=names,known-names)
        self.assertIn("Overview / Attention",names)
