"""Actual local CLI/MCP contracts against isolated Git registrations and SQLite.

No model calls, credentials, native account state or personal workspace.
"""
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from agenthq import core, mission, project_history, workspace_records

ROOT=Path(__file__).resolve().parents[1]
SECRET="API_KEY='synthetic-private-key-value'"
NATIVE="raw-native-session-fixture"
LEGACY={"briefing","task_add","task_claim","task_update","task_list","log",
        "mission_list","mission_create","mission_add","mission_claim","mission_report",
        "workspace_handoff_send","workspace_handoff_read","workspace_handoff_ack","workspace_context_read"}


class AgentHistory(unittest.TestCase):
    def setUp(self):
        if not shutil.which("git"):self.skipTest("local Git required")
        td=tempfile.TemporaryDirectory();self.addCleanup(td.cleanup)
        self.root=Path(td.name).resolve();self.db=self.root/"fixture.db"
        home=self.root/"home";home.mkdir()
        self.env={"HOME":str(home),"PATH":os.environ["PATH"],"GIT_CONFIG_NOSYSTEM":"1",
                  "GIT_CONFIG_GLOBAL":os.devnull,"GIT_TERMINAL_PROMPT":"0","PYTHONDONTWRITEBYTECODE":"1",
                  "AGENTHQ_DB":str(self.db),"AGENTHQ_ACTOR":"codex"} # ambient claim must not determine generic origin
        self.repo=self.repo_at("active");self.alt=self.repo_at("foreign")
        self.conn=core.connect(str(self.db));self.addCleanup(self.conn.close)
        self.a=core.register(self.conn,str(self.repo),name="Alpha fixture")
        self.b=core.register(self.conn,str(self.alt),name="Foreign fixture")
        self.pid=self.a["id"]
        self.one=core.add_task(self.conn,"Actionable local task",self.pid,body="hidden task prompt")
        self.two=core.add_task(self.conn,"Another local task",self.pid,status="done")
        core.add_task(self.conn,SECRET,self.pid)
        self.other_task=core.add_task(self.conn,"FOREIGN SENTINEL task",self.b["id"])
        core.log(self.conn,"hidden local journal body","result",self.pid,self.one)
        core.log(self.conn,SECRET,"note",self.pid)
        core.log(self.conn,"FOREIGN SENTINEL journal","result",self.b["id"])
        self.conn.execute("INSERT INTO sessions(project_id,session_id,cwd,provider,started_at) VALUES(?,?,?,?,?)",
                         (self.pid,NATIVE,str(self.repo),"codex",core.now()))
        self.conn.execute("INSERT INTO sessions(project_id,session_id,provider,started_at) VALUES(?,?,?,?)",
                         (self.b["id"],"FOREIGN SENTINEL session","opencode",core.now()))
        self.conn.commit()
        self.mid=mission.create_mission(self.conn,self.pid,"Local mission")["id"]
        self.foreign_mid=mission.create_mission(self.conn,self.b["id"],"FOREIGN SENTINEL mission")["id"]
        mission.add_task(self.conn,self.foreign_mid,"Foreign mission task")
        self.token=self.conn.execute("SELECT scope_token FROM projects WHERE id=?",(self.pid,)).fetchone()[0]

    def repo_at(self,name):
        p=self.root/name;p.mkdir();self.git(p,"init","-q")
        (p/"README.md").write_text("fixture\n")
        self.git(p,"add","README.md");self.git(p,"commit","-qm","fixture")
        return p

    def git(self,where,*args):
        return subprocess.check_output([shutil.which("git"),"-c","user.name=Fixture","-c","user.email=fixture@localhost",
                "-c","commit.gpgSign=false","-c","core.hooksPath="+os.devnull,*args],cwd=where,env=self.env,
                stderr=subprocess.DEVNULL,timeout=10).decode().strip()

    def cli(self,*args,ok=True,where=None,db=None):
        env=dict(self.env,AGENTHQ_DB=str(db or self.db))
        r=subprocess.run([sys.executable,str(ROOT/"bin/agent-hq"),*args],cwd=where or self.repo,env=env,
                         text=True,capture_output=True,timeout=30)
        self.assertEqual(r.returncode==0,ok,r.stderr)
        return json.loads(r.stdout) if ok else r.stderr

    def history(self,stream,*args,**kw):
        return self.cli("agent","history",stream,*args,**kw)

    @staticmethod
    def req(n,a):
        return {"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":n,"arguments":a}}

    def rpc(self,*requests,script="mcp_server.py",pin=None,where=None,db=None):
        env=dict(self.env,AGENTHQ_DB=str(db or self.db))
        if pin is not None:env["AGENTHQ_PROJECT_DIR"]=str(pin)
        r=subprocess.run([sys.executable,str(ROOT/"agenthq"/script)],input="\n".join(map(json.dumps,requests)),
                         cwd=where or self.repo,env=env,text=True,capture_output=True,timeout=20)
        self.assertEqual(r.returncode,0,r.stderr);self.assertEqual(r.stderr,"")
        return [json.loads(line)["result"] for line in r.stdout.splitlines()]

    def mcp(self,n,a,ok=True,**kw):
        result,=self.rpc(self.req(n,a),**kw)
        self.assertEqual(not result["isError"],ok,result)
        text=result["content"][0]["text"];self.assertIsInstance(text,str)
        return json.loads(text) if ok else text

    def check_private(self,result):
        flat=json.dumps(result)
        for value in ("FOREIGN SENTINEL","hidden local journal body","hidden task prompt",NATIVE,SECRET,
                      "synthetic-private-key-value",str(self.repo),str(self.db),self.token):
            self.assertNotIn(value,flat)

    def test_history_and_mcp_share_dashboard_projection(self):
        before=self.db.read_bytes()
        for stream in ("tasks","journal","sessions","missions","mission_tasks","runs","proofs","usage_imports","usage_native"):
            with self.subTest(stream=stream):
                actual=self.history(stream)
                remote=self.mcp("agent_history",{"stream":stream})
                self.check_private(actual);self.check_private(remote)
                self.assertEqual(actual["project"],remote["project"])
                want=project_history.page(self.conn,self.pid,self.token,stream,limit=25)
                for data in (actual,remote):
                    got=data["history"]
                    expected=[{k:v for k,v in x.items() if not (stream=="journal" and k in ("preview","preview_withheld"))}
                              for x in want["items"]]
                    self.assertEqual(got["items"],expected)
                    self.assertEqual(got["total"],want["total"])
                    self.assertNotIn("next_cursor",got)
                    self.assertTrue(data["read_only"])
        self.assertEqual(self.db.read_bytes(),before)

    def test_typed_pagination_filter_and_exact_registration(self):
        first=self.history("tasks","--limit","1");digest=first["project"]["registration_digest"]
        self.assertEqual(first["next_page"],2)
        second=self.history("tasks","--limit","1","--page","2","--expect-registration",digest)
        self.assertNotEqual(first["history"]["items"][0]["id"],second["history"]["items"][0]["id"])
        self.assertEqual(second["history"]["items"],self.mcp("agent_history",{"stream":"tasks","page":2,"limit":1,
                                                                              "expect_registration":digest})["history"]["items"])
        self.assertEqual(self.history("tasks","--status","done")["history"]["items"][0]["id"],self.two)
        self.assertEqual(self.history("journal","--kind","result")["history"]["total"],1)
        for args in (("--page","2"),("--page","11"),("--limit","51"),("--expect-registration","0"*64),
                     ("--status","invalid"),("--page","10","--expect-registration",digest)):
            self.history("tasks",*args,ok=False)
        self.history("journal","--query","hidden",ok=False)
        self.mcp("agent_history",{"stream":"journal","query":"hidden"},ok=False)
        self.mcp("agent_history",{"stream":"tasks","project":str(self.b["id"])},ok=False)
        self.mcp("agent_history",{"stream":"tasks","limit":True},ok=False)
        self.mcp("agent_history",{"stream":"tasks","expect_registration":digest},pin=self.alt,ok=False)
        copied=self.root/"copied.db"
        with sqlite3.connect(str(copied)) as out:self.conn.backup(out)
        self.history("tasks","--expect-registration",digest,db=copied,ok=False)
        nested=self.repo/"nested";nested.mkdir();self.git(nested,"init","-q")
        self.history("tasks",where=nested,ok=False)
        self.mcp("agent_history",{"stream":"tasks"},pin=nested,ok=False)
        self.conn.execute("UPDATE projects SET scope_token=? WHERE id=?",("f"*32,self.pid));self.conn.commit()
        self.history("tasks","--expect-registration",digest,ok=False)

    def test_no_creation_or_native_claim_from_generic_adapter(self):
        missing=self.root/"never.db"
        self.mcp("agent_commands",{},db=missing)
        self.mcp("agent_history",{"stream":"tasks"},db=missing,ok=False)
        self.assertFalse(missing.exists())
        commands=self.rpc({"jsonrpc":"2.0","id":1,"method":"tools/list"})[0]["tools"]
        self.assertEqual({q["name"] for q in commands},LEGACY|{"agent_commands","agent_history","immune_recall"})
        # The generic client can claim any initialize identity or ambient actor,
        # but neither changes the recorded local adapter provenance.
        out=self.rpc({"jsonrpc":"2.0","id":0,"method":"initialize","params":{"clientInfo":{"name":"codex"}}},
                     self.req("task_add",{"project":self.a["slug"],"title":"Generic task"}),
                     self.req("log",{"project":self.a["slug"],"text":"generic result","kind":"result"}),
                     self.req("log",{"project":self.a["slug"],"text":"native fake","session_id":"fake"}),
                     self.req("task_claim",{"project":self.a["slug"],"id":self.other_task,"assignee":"outsider"}),
                     self.req("task_add",{"project":self.a["slug"],"title":"Spoof","actor":"codex"}))
        self.assertTrue(out[1]["isError"] is False and out[2]["isError"] is False)
        self.assertTrue(all(x["isError"] for x in out[3:]))
        self.assertEqual(self.conn.execute("SELECT created_by FROM tasks WHERE title='Generic task'").fetchone()[0],"mcp")
        self.assertEqual(self.conn.execute("SELECT actor,session_id FROM entries WHERE text='generic result'").fetchone()[:],("mcp",""))
        explicit,=self.rpc(self.req("task_add",{"project":self.a["slug"],"title":"Explicit adapter task"}),script="codex_mcp.py")
        self.assertFalse(explicit["isError"])
        self.assertEqual(self.conn.execute("SELECT created_by FROM tasks WHERE title='Explicit adapter task'").fetchone()[0],"codex")
        nested=self.repo/"nested";nested.mkdir();self.git(nested,"init","-q")
        result,=self.rpc(self.req("task_add",{"title":"No accidental registration"}),pin=nested)
        self.assertTrue(result["isError"])
        self.assertEqual(self.conn.execute("SELECT count(*) FROM projects").fetchone()[0],2)

    def test_real_git_proof_and_actual_stdio_handoff(self):
        t1=mission.add_task(self.conn,self.mid,"Local exact proof",checks=[{
            "argv":["python3","-m","unittest","discover","-s","tests"],"timeout":15}])["id"]
        t2=mission.add_task(self.conn,self.mid,"Read handoff")["id"]
        a=mission.claim_next(self.conn,self.mid,"fixture-a")
        b=mission.claim_next(self.conn,self.mid,"fixture-b")
        self.assertEqual((a["id"],b["id"]),(t1,t2))
        sent=self.mcp("workspace_handoff_send",dict(project=self.a["slug"],task_id=t1,recipient_task=t2,
            lease_token=a["lease_token"],kind="handoff",title="Review fixture",note="Local fixture handoff"))
        got=self.mcp("workspace_handoff_read",dict(project=self.a["slug"],task_id=t2,lease_token=b["lease_token"]))
        self.assertEqual(got["messages"][0]["id"],sent["id"])
        self.assertNotIn(a["lease_token"],json.dumps(got))
        self.mcp("workspace_handoff_read",dict(project=self.b["slug"],task_id=t2,lease_token=b["lease_token"]),ok=False)
        tree=self.root/("m%d-t%d-a%d"%(self.mid,t1,a["attempt_id"]))
        self.git(self.repo,"worktree","add","-qb","agent-hq/"+tree.name,str(tree))
        (tree/"tests").mkdir()
        (tree/"tests"/"test_actual.py").write_text("import unittest\nclass Local(unittest.TestCase):\n def test_actual(self): self.assertEqual(4,2+2)\n")
        self.git(tree,"add","tests");self.git(tree,"commit","-qm","real checkpoint")
        sha=self.git(tree,"rev-parse","HEAD")
        mission.checkpoint(self.conn,t1,a["lease_token"],sha,str(tree))
        mission.finish_attempt(self.conn,t1,a["lease_token"],"review")
        checked=self.cli("-p",self.a["slug"],"mission","verify",str(t1),"--allow-execute")
        self.assertEqual(checked["status"],"verified")
        proof=self.history("proofs")["history"]["items"]
        self.assertEqual(len(proof),1);self.assertEqual(proof[0]["sha"],sha);self.assertTrue(proof[0]["current_verified"])
        self.assertEqual(proof,self.mcp("agent_history",{"stream":"proofs"})["history"]["items"])
        self.check_private(proof)
        self.assertTrue(any(x["status"]=="running" for x in self.history("runs")["history"]["items"]))
        self.assertEqual(self.git(self.repo,"status","--porcelain"),"")
