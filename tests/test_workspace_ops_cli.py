"""CLI boundary, and real C2 DAG integration when present in the combined release."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
from contextlib import closing
import subprocess
import sys
import tempfile
import unittest

from agenthq import core, mission, recipe, usage_ledger
from test_recipe import SETUP, SERVER, TEST, ARCHIVE

CLI=Path(__file__).resolve().parents[1]/"bin"/"agent-hq"


class WorkspaceCLI(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.home=self.root/"home"
        self.home.mkdir()
        self.scratch=self.root/"fixture-tmp"
        self.scratch.mkdir(mode=0o700)
        self.repo=self.root/"project"
        self.repo.mkdir()
        self.db=self.home/"fixture.db"
        self.env={"HOME":str(self.home),"AGENTHQ_DB":str(self.db),"PATH":os.defpath,"TMPDIR":str(self.scratch),
                  "PYTHONDONTWRITEBYTECODE":"1","GIT_CONFIG_NOSYSTEM":"1"}
        self.git("init","-q")
        for name,body in (("setup.py",SETUP),("server.py",SERVER),("test.py",TEST),("archive.py",ARCHIVE)):
            (self.repo/name).write_text(body)
        self.git("add",".")
        self.git("commit","-qm","fixture")
        self.sha=self.git("rev-parse","HEAD").strip()

    def git(self,*args):
        return subprocess.check_output(["git","-c","user.name=Fixture","-c","user.email=fixture@localhost",
          "-c","commit.gpgSign=false",*args],cwd=self.repo,env=self.env,text=True)

    def cli(self,*args,code=0):
        proc=subprocess.run([sys.executable,str(CLI),*map(str,args)],env=self.env,cwd=self.root,
          capture_output=True,text=True,timeout=30)
        self.assertEqual(proc.returncode,code,proc.stdout+proc.stderr)
        return json.loads(proc.stdout) if proc.stdout else None

    def save(self,name,body):
        p=self.root/name
        p.write_text(json.dumps(body))
        return p

    def test_recipe_explain_run_does_not_open_agent_db(self):
        st={"setup":["setup.py"],"build":[],"run":"server.py","test":["test.py"],"archive":["archive.py"]}
        p=self.save("recipe.json",{"schema":1,"repo":str(self.repo),"commit":self.sha,"timeout_seconds":10,"stages":st})
        h=self.cli("recipe","explain",p)["recipe_digest"]
        self.assertFalse(self.db.exists())
        self.cli("recipe","run",p,"--reviewed-digest",h,code=1)
        proc=subprocess.run([sys.executable,str(CLI),"recipe","run",str(p),
            "--reviewed-digest",h,"--allow-execute"],env=self.env,cwd=self.root,
            capture_output=True,text=True,timeout=30)
        result=json.loads(proc.stdout)
        if result["state"]=="cleanup_uncertain":
            self.assertEqual(proc.returncode,1)
            self.assertEqual(result["cleanup"],"unconfirmed")
            self.assertFalse(result["workspace_removed"])
            retained=Path(result["retained_workspace"])
            self.assertEqual(retained.parent,self.scratch)
            self.assertTrue(retained.is_dir())
            self.assertNotIn("archive",[r["phase"] for r in result["stages"]])
        else:
            self.assertEqual(proc.returncode,0,proc.stderr)
            self.assertEqual(result["state"],"pass")
            self.assertTrue(result["workspace_removed"])
        # Neither approved execution nor a structured blocked cleanup may
        # inspect or initialize the configured Agent HQ DB.
        self.assertFalse(self.db.exists())
        print("Actual recipe CLI:",result["state"],"exit",proc.returncode)

    def test_real_usage_cli_receipts_and_unknown_cost(self):
        with closing(core.connect(str(self.db))) as conn, conn:
            p=core.register(conn,str(self.repo))
            mid=mission.create_mission(conn,p["id"],"Usage fixture")["id"]
            mission.add_task(conn,mid,"Task",checks=[{"argv":["git","diff","--check"]}])
            a=mission.claim_next(conn,mid,"fixture")
            token=conn.execute("SELECT scope_token FROM projects WHERE id=?",(p["id"],)).fetchone()[0]
        bundle={"schema":1,"source":"normalized_provider_export","project_id":p["id"],"project_token":token,
          "records":[{"receipt_sha256":"a"*64,"provider":"openai","attempt_id":a["attempt_id"],"reported_at":100,
           "input_tokens":10,"output_tokens":5,"cached_input_tokens":None,"cost_usd_micros":None}]}
        file=self.save("usage.json",bundle)
        h=self.cli("usage","explain",file)["digest"]
        self.assertEqual(self.cli("usage","import",file,"--reviewed-digest",h)["added"],1)
        self.assertEqual(self.cli("usage","import",file,"--reviewed-digest",h)["skipped"],1)
        data=self.cli("usage","report","--project-id",p["id"],"--project-token",token)
        self.assertEqual(data["reported"]["input_tokens"]["reported_subset_sum"],10)
        self.assertIsNone(data["total_cost_usd_micros"])
        self.assertEqual(self.cli("usage","contexts")["projects"][0]["id"],p["id"])

    @unittest.skipUnless(importlib.util.find_spec("agenthq.planner"),"combined C2 planner integration")
    def test_real_planner_schedule_cli_in_combined_build(self):
        from agenthq import planner
        with closing(core.connect(str(self.db))) as conn, conn:
            p=core.register(conn,str(self.repo))
            token=conn.execute("SELECT scope_token FROM projects WHERE id=?",(p["id"],)).fetchone()[0]
            plan=planner.apply_plan(conn,{"schema":1,"objective":"Fixture plan","repositories":[
                {"key":"repo","project_id":p["id"],"scope_token":token,"base_sha":self.sha}],
                "tasks":[{"key":"node","repository":"repo","title":"Fixture task",
                          "checks":[{"argv":["git","diff","--check"],"timeout":5}]}]},allow_create=True)
        spec={"schema":1,"key":"nightly","plan_id":plan["id"],"plan_digest":plan["digest"],
              "cron":"*/5 * * * *","start_at":1200,"grace_seconds":300,"max_attempts":2}
        f=self.save("workflow.json",spec)
        h=self.cli("workflow","explain",f)["digest"]
        sid=self.cli("workflow","register",f,"--reviewed-digest",h)["schedule_id"]
        report=self.cli("workflow","preview",sid,"--at",2100)
        self.assertFalse(report["enabled"])
        self.assertEqual(report["due_preview"],[1800,2100])
        self.assertEqual(self.cli("workflow","history",sid)["plan_state"],"matches")
        self.assertEqual(self.cli("workflow","history",sid)["due"],[])
