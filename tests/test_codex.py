import json
import os
import sqlite3
import subprocess
import sys
import threading
from pathlib import Path
from unittest.mock import patch
from test_hq import Base, ROOT


class Codex(Base):
    def hook(self, event, **fields):
        data = {"cwd": self.repo, "session_id": "cdx-session", "turn_id": "turn-1",
                "hook_event_name": event, **fields}
        r = self.run_py("hooks/codex.py", data, {"AGENTHQ_CODEX_STOP": "block"})
        self.assertEqual(r.returncode, 0)
        return json.loads(r.stdout)

    def test_session_resume_compaction_end(self):
        for source in ("startup", "resume", "compact"):
            out = self.hook("SessionStart", source=source)
            self.assertIn("Project: shop", out["hookSpecificOutput"]["additionalContext"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM sessions WHERE provider='codex'").fetchone()[0], 1)
        self.hook("SessionEnd")
        self.assertIsNotNone(self.conn.execute("SELECT ended_at FROM sessions").fetchone()[0])

    def test_hook_no_raw_prompt_or_transcript_and_scoped_result(self):
        self.hook("SessionStart")
        out = self.hook("UserPromptSubmit", prompt="Please fix the test SECRET_FIXTURE")
        self.assertNotIn("SECRET_FIXTURE", json.dumps(out))
        self.assertIn("turn-1", json.dumps(out))
        self.hook("PostToolUse", tool_name="apply_patch", tool_use_id="edit1",
                  tool_input={"command": "SECRET_FIXTURE"}, transcript_path="/nonexistent/private")
        self.hook("PostToolUse", tool_name="apply_patch", tool_use_id="edit1")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM codex_turn_events").fetchone()[0], 1)
        self.assertEqual(self.hook("Stop")["decision"], "block")
        self.assertEqual(self.hook("Stop", stop_hook_active=True), {})
        p = self.core.project_for(self.conn, self.repo)
        self.core.log(self.conn, "other turn finished", "result", p["id"], actor="codex",
                      session_id="cdx-session", turn_id="turn-2")
        self.assertEqual(self.hook("Stop")["decision"], "block")
        self.core.log(self.conn, "finished", "result", p["id"], actor="codex",
                      session_id="cdx-session", turn_id="turn-1")
        self.assertEqual(self.hook("Stop"), {})
        self.assertNotIn("SECRET_FIXTURE", "\n".join(self.conn.iterdump()))

    def test_default_reminder_and_no_work(self):
        self.hook("SessionStart")
        self.assertEqual(self.hook("Stop"), {})
        self.hook("PostToolUse", tool_name="apply_patch", tool_use_id="edit")
        r = self.run_py("hooks/codex.py", {"hook_event_name": "Stop","cwd":self.repo,
                        "session_id":"cdx-session","turn_id":"turn-1"},
                        {"AGENTHQ_CODEX_STOP":"remind"})
        out=json.loads(r.stdout)
        self.assertIn("systemMessage", out)
        self.assertNotIn("decision", out)

    def test_mcp_handoff_and_claim(self):
        self.hook("SessionStart")
        cmds=[{"jsonrpc":"2.0","id":i,"method":"tools/call","params":{"name":n,"arguments":a}}
              for i,(n,a) in enumerate([
              ("task_add",{"project":"shop","title":"Add filters"}),
              ("task_claim",{"id":1,"project":"shop","assignee":"codex-a"}),
              ("task_claim",{"id":1,"project":"shop","assignee":"codex-b"}),
              ("log",{"project":"shop","text":"Added filters","kind":"result",
                      "session_id":"cdx-session","turn_id":"turn-1"}),
              ("task_add",{"title":"Missing project"})],1)]
        env=dict(os.environ);env.pop("AGENTHQ_PROJECT_DIR",None)
        r=subprocess.run([sys.executable,os.path.join(ROOT,"agenthq/codex_mcp.py")],
                         input="\n".join(map(json.dumps,cmds)),capture_output=True,text=True,env=env,timeout=10)
        out=[json.loads(l)["result"] for l in r.stdout.splitlines()]
        self.assertEqual([x["isError"] for x in out],[False,False,True,False,True])
        self.assertEqual(self.core.get_task(self.conn,1)["created_by"],"codex")
        self.assertEqual(self.conn.execute("SELECT actor,turn_id FROM entries").fetchone()[:],("codex","turn-1"))

    def test_atomic_claim(self):
        p=self.core.register(self.conn,self.repo)
        tid=self.core.add_task(self.conn,"Race test",p["id"])
        barrier=threading.Barrier(2);results=[]
        def attempt(name):
            c=self.core.connect()
            barrier.wait()
            try:
                self.core.claim_task(c,tid,name);results.append(True)
            except ValueError:
                results.append(False)
            finally: c.close()
        threads=[threading.Thread(target=attempt,args=(x,)) for x in ("a","b")]
        for t in threads:t.start()
        for t in threads:t.join(5)
        self.assertEqual(sorted(results),[False,True])

    def test_v1_migration(self):
        path=os.path.join(self.tmp.name,"v1.db")
        old=Path(ROOT,"agenthq/schema.sql").read_text()
        old=old.split("-- Only event identifiers")[0].replace(",\n  turn_id     TEXT NOT NULL DEFAULT ''","").replace(",\n  provider    TEXT NOT NULL DEFAULT 'codex'","")
        c=sqlite3.connect(path);c.executescript(old)
        c.execute("INSERT INTO meta VALUES('schema','1')")
        c.execute("INSERT INTO sessions(session_id,cwd,started_at) VALUES('legacy','/tmp/project','2026-01-01')")
        c.commit();c.close()
        c=self.core.connect(path)
        self.assertEqual(c.execute("SELECT provider FROM sessions WHERE session_id='legacy'").fetchone()[0],"legacy")
        self.assertIn("turn_id",{r[1] for r in c.execute("PRAGMA table_info(entries)")})
        self.assertEqual(c.execute("SELECT value FROM meta WHERE key='schema'").fetchone()[0],self.core.SCHEMA_VERSION)
        c.close()

    def test_forget_project_with_sessions(self):
        self.hook("SessionStart")
        p=self.core.project_for(self.conn,self.repo)
        self.hook("PostToolUse",tool_name="apply_patch",tool_use_id="edit")
        self.core.forget_project(self.conn,p["id"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM codex_turn_events").fetchone()[0],0)
        self.assertIsNone(self.conn.execute("SELECT project_id FROM sessions").fetchone()[0])
