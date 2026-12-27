"""Immutable DAG and local two-repository supervisor integration (fake CLI)."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from agenthq import core, mission, planner, plan_supervisor, proof, runner, server, run_monitor


@unittest.skipUnless(os.name=="posix","macOS/Linux local runner")
class Plans(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve();self.db=str(self.root/"plan.sqlite")
        self.conn=core.connect(self.db);self.addCleanup(self.conn.close)
        self.repos={}
        manifest=[]
        for key in ["api","web"]:
            r=self.root/key;r.mkdir();self.repos[key]=r
            self.git(r,"init","-q")
            (r/"source").write_text(key)
            (r/"test_feature.py").write_text(
                "from pathlib import Path\nimport unittest\nclass Test(unittest.TestCase):\n def test_feature(self): self.assertEqual(Path('feature').read_text(),'pass')\n")
            self.git(r,"add",".")
            self.git(r,"-c","user.name=Fixture","-c","user.email=fixture@localhost",
                     "-c","commit.gpgSign=false","commit","-qm","fixture")
            project=core.register(self.conn,str(r))
            row=self.conn.execute("SELECT scope_token FROM projects WHERE id=?",(project["id"],)).fetchone()
            manifest.append(dict(key=key,project_id=project["id"],scope_token=row[0],base_sha=self.git(r,"rev-parse","HEAD")))
        self.spec=dict(schema=1,objective="Review two independent repositories",repositories=manifest,tasks=[
            dict(key="api",repository="api",title="API fixture",body="private prompt",max_attempts=2,
                 checks=[{"argv":["python3","-m","unittest","discover","-p","test_feature.py"]}]),
            dict(key="web",repository="web",title="Web fixture",depends_on=["api"],max_attempts=2,
                 checks=[{"argv":["python3","-m","unittest","discover","-p","test_feature.py"]}])],
            milestones=[dict(key="release",title="Tests",nodes=["api","web"])])
        self.cli=self.root/"fixture-codex"

    def git(self,path,*args):
        return subprocess.check_output(["git","-C",str(path),*args],env=runner._git_env(),text=True).strip()

    def fake(self,code):
        event=repr('{"type":"turn.completed"}')
        self.cli.write_text("#!"+sys.executable+"\nfrom pathlib import Path\nimport sys,time,os\nprompt=sys.stdin.read()\n"+code+"\nprint("+event+")\n")
        self.cli.chmod(0o700)

    def apply(self):
        return planner.apply_plan(self.conn,self.spec,allow_create=True)

    def execute_plan(self,p,**kw):
        opts=dict(worktree_root=self.root/"trees",allow_execute=True,allow_verify=True,codex_bin=str(self.cli),workers=2,
                  timeout=20,max_launches=8)
        opts.update(kw)
        return plan_supervisor.run_plan(self.db,p["id"],p["digest"],**opts)

    def node(self,key,p):
        return next(t for t in planner.inspect_plan(self.conn,p["id"])["nodes"] if t["key"]==key)

    def test_cli_review_digest_and_separate_execution_approval(self):
        manifest=self.root/"manifest.json";manifest.write_text(json.dumps(self.spec))
        cli=str(Path(__file__).resolve().parents[1]/"bin/agent-hq")
        env=dict(PATH=os.environ["PATH"],HOME=str(self.root),AGENTHQ_DB=self.db,PYTHONDONTWRITEBYTECODE="1")
        def command(*args,ok=True):
            result=subprocess.run([sys.executable,cli,"plan",*map(str,args)],env=env,capture_output=True,text=True,timeout=25)
            self.assertEqual(result.returncode==0,ok,result.stderr)
            return json.loads(result.stdout) if result.stdout else None
        reviewed=command("validate",manifest)
        command("apply",manifest,"--reviewed-digest","0"*64,"--allow-create",ok=False)
        command("apply",manifest,"--reviewed-digest",reviewed["digest"],ok=False)
        plan=command("apply",manifest,"--reviewed-digest",reviewed["digest"],"--allow-create")
        self.fake("Path('feature').write_text('pass')")
        out=command("run",plan["id"],"--reviewed-digest",plan["digest"],"--worktree-root",self.root/"cli-trees",
                    "--allow-execute","--allow-verify","--workers",2,"--codex-bin",self.cli,
                    "--timeout",20)
        self.assertEqual(out["reason"],"complete")
        self.assertTrue(command("inspect",plan["id"])["complete"])

    def test_foreign_drift_after_run_invalidates_verification(self):
        p=self.apply()
        self.fake("Path('feature').write_text('pass')")
        self.execute_plan(p,max_launches=1)
        api=self.node("api",p)
        self.execute_plan(p,allow_verify=False,max_launches=1)
        web=self.node("web",p)
        self.assertEqual(web["status"],"review")
        self.assertEqual(len(web["dependency_receipts"]),1)
        a=mission.get_attempt(self.conn,api["attempt_id"])
        (Path(a["worktree"])/"foreign-dirty").touch()
        with self.assertRaises(proof.ProofError):proof.verify_task(self.conn,web["task_id"],allow_execute=True)
        self.assertEqual(self.node("web",p)["status"],"review")
        self.assertFalse(self.node("web",p)["proof_current"])

    def test_explicit_human_gate_blocks_descendant_after_passing_proof(self):
        self.spec["tasks"][0]["require_acceptance"]=True
        p=self.apply()
        self.fake("Path('feature').write_text('pass')")
        out=self.execute_plan(p)
        self.assertEqual((out["reason"],out["launched"]),("attention",1),out)
        api,web=self.node("api",p),self.node("web",p)
        self.assertTrue(api["proof_current"])
        self.assertEqual(api["human_acceptance"],"unknown")
        self.assertFalse(web["ready"])
        self.assertFalse(planner.inspect_plan(self.conn,p["id"])["complete"])
        self.assertIsNone(mission.claim_next(self.conn,web["mission_id"],"manual"))
        self.assertIn("awaiting human acceptance",[t["reason"] for t in out["attention"]])

    @unittest.skipUnless(os.environ.get("PLAYWRIGHT_MODULE"),"optional local browser tooling")
    def test_planner_graph_browser(self):
        from unittest.mock import patch
        p=self.apply()
        self.fake("Path('feature').write_text('pass')")
        self.assertEqual(self.execute_plan(p)["reason"],"complete")
        with patch.dict(os.environ,{"AGENTHQ_DB":self.db}):
            httpd=server.ThreadingHTTPServer(("127.0.0.1",0),server.Handler)
            thread=threading.Thread(target=httpd.serve_forever,kwargs={"poll_interval":.025},daemon=True)
            thread.start()
            try:
                env=dict(os.environ,PLAN_TEST_ORIGIN="http://127.0.0.1:%d"%httpd.server_port)
                subprocess.run(["node",str(Path(__file__).with_name("planner_browser.cjs"))],check=True,env=env,timeout=40)
            finally:
                httpd.shutdown();httpd.server_close();thread.join(timeout=3)

    def test_explicit_human_gate_unlocks_after_actual_separate_review(self):
        try:
            from agenthq import review_queue,review_packet
        except ImportError:
            self.skipTest("optional independent review lane")
        self.spec["tasks"][0]["require_acceptance"]=True
        p=self.apply()
        self.fake("Path('feature').write_text('pass')")
        self.assertEqual(self.execute_plan(p)["reason"],"attention")
        api=self.node("api",p)
        repository=next(r for r in self.spec["repositories"] if r["key"]=="api")
        aid=api["attempt_id"];pid=repository["project_id"];token=repository["scope_token"]
        # Exact review packet must explicitly declare attachments and contain
        # passing proof; a human or reviewer cannot review their own attempt.
        review_packet.declare(self.conn,aid,[])
        before=review_queue.inspect(self.conn,pid,token,aid)
        self.assertEqual(before["packet_verdict"],"pass")
        detail=review_queue.decide(self.conn,pid,token,aid,"reviewer","independent","accept","reviewed fixture",
                                  before["packet_sha256"],before["state_digest"],True)
        self.assertFalse(self.node("web",p)["ready"])
        review_queue.decide(self.conn,pid,token,aid,"human","operator","accept","accepted fixture",
                           detail["packet_sha256"],detail["state_digest"],True)
        self.assertTrue(self.node("web",p)["ready"])
        self.assertEqual(self.execute_plan(p)["reason"],"complete")
        self.assertEqual(planner.inspect_plan(self.conn,p["id"])["milestones"][0]["accepted"],1)

    def test_graph_validation_idempotency_scope_atomicity(self):
        self.assertEqual(planner.list_summaries(self.conn),[])
        for mutate in [lambda s:s["tasks"][0].update(depends_on=["web"]),
                       lambda s:s["tasks"][0].update(depends_on=["api"]),
                       lambda s:s["tasks"][0].update(depends_on=["missing"]),
                       lambda s:s["repositories"][0].update(scope_token="0"*32),
                       lambda s:s["repositories"][0].update(base_sha="0"*40),
                       lambda s:s["tasks"].append(copy.deepcopy(s["tasks"][0]))]:
            invalid=copy.deepcopy(self.spec);mutate(invalid)
            with self.assertRaises((ValueError,runner.RunnerError)):planner.apply_plan(self.conn,invalid,allow_create=True)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM missions").fetchone()[0],0)
        with self.assertRaises(ValueError):planner.apply_plan(self.conn,self.spec)
        # Multiple importers must return identical stored IDs.
        def apply(_):
            with closing(core.connect(self.db)) as c:return planner.apply_plan(c,self.spec,allow_create=True)
        with ThreadPoolExecutor(max_workers=4) as pool:
            result=list(pool.map(apply,range(4)))
        self.assertEqual(len({p["id"] for p in result}),1)
        p=result[0];self.assertEqual(len(p["nodes"]),2)
        with self.assertRaisesRegex(ValueError,"immutable"):
            mission.add_task(self.conn,p["missions"][0]["id"],"Extra")
        self.assertTrue(self.node("api",p)["ready"]);self.assertFalse(self.node("web",p)["ready"])

    def test_cross_repo_exact_receipts_and_no_implicit_merge(self):
        p=self.apply()
        self.fake("""
source=Path('source').read_text()
if source=='web':
 assert 'Verified external prerequisites' in prompt
 assert 'exact checkpoint' in prompt
 assert not Path('api-only').exists()
else:
 Path('api-only').write_text('private fixture')
Path('feature').write_text('pass')
""")
        result=self.execute_plan(p)
        self.assertEqual((result["reason"],result["launched"]),("complete",2),result)
        api,web=self.node("api",p),self.node("web",p)
        self.assertTrue(api["proof_current"] and web["proof_current"])
        receipt,=web["dependency_receipts"]
        self.assertEqual(receipt["sha"],api["checkpoint_sha"])
        self.assertEqual(receipt["parent_attempt_id"],api["attempt_id"])
        self.assertNotEqual(api["checkpoint_sha"],web["checkpoint_sha"])
        self.assertEqual(planner.inspect_plan(self.conn,p["id"])["milestones"][0]["verified"],2)
        for repo in self.spec["repositories"]:
            path=self.repos[repo["key"]]
            self.assertEqual(self.git(path,"rev-parse","HEAD"),repo["base_sha"])
            self.assertEqual(self.git(path,"status","--short"),"")
        self.assertEqual(run_monitor.handoff(self.conn,web["task_id"])["external_prerequisites"],[receipt])
        dashboard=json.dumps(server.dashboard_missions(self.conn))
        self.assertNotIn("private prompt",dashboard)
        for r in self.spec["repositories"]:self.assertNotIn(r["scope_token"],dashboard)

    def test_repair_only_real_failed_proof_with_allowance(self):
        p=self.apply()
        self.fake("""
if Path('source').read_text()=='api' and not Path('feature').exists():
 Path('feature').write_text('fail')
else:
 if Path('source').read_text()=='api':
  assert 'Previous attempt failed acceptance check' in prompt
 Path('feature').write_text('pass')
""")
        result=self.execute_plan(p,allow_repair=True)
        self.assertEqual((result["reason"],result["launched"]),("complete",3),result)
        self.assertTrue(result["results"][0]["repair_queued"])
        self.assertEqual(self.node("api",p)["attempt_count"],2)
        self.assertEqual(self.node("web",p)["attempt_count"],1)

    def test_no_retry_without_check_and_repair_optin_and_caps(self):
        p=self.apply()
        self.fake("Path('feature').write_text('fail')")
        with self.assertRaises(ValueError):self.execute_plan(p,allow_verify=False,allow_repair=True)
        with self.assertRaises(PermissionError):self.execute_plan(p,allow_execute=False)
        out=self.execute_plan(p,allow_repair=True,max_launches=1)
        self.assertEqual((out["reason"],out["launched"]),("launch_limit",1),out)
        api=self.node("api",p)
        self.assertEqual(api["status"],"failed");self.assertFalse(self.node("web",p)["ready"])
        # An authorized new run does not retry someone else's prior attempt.
        out=self.execute_plan(p,allow_repair=True)
        self.assertEqual((out["reason"],out["launched"]),("attention",0))
        mission.requeue(self.conn,api["task_id"],expected_attempt=api["attempt_id"])
        out=self.execute_plan(p,allow_repair=True)
        self.assertEqual(self.node("api",p)["attempt_count"],2)
        self.assertIn("retry budget exhausted",[x["reason"] for x in out["attention"]])

    def test_stale_foreign_checkpoint_does_not_launch_worker(self):
        p=self.apply()
        self.fake("Path('feature').write_text('pass')")
        self.execute_plan(p,max_launches=1)
        api=self.node("api",p)
        a=mission.get_attempt(self.conn,api["attempt_id"])
        (Path(a["worktree"])/"foreign-dirty").touch()
        out=self.execute_plan(p,max_launches=1)
        self.assertEqual(self.node("web",p)["status"],"blocked",out)
        self.assertEqual(self.node("web",p)["dependency_receipts"],[])

    def test_cancel_stops_owned_workers_without_retry(self):
        p=self.apply()
        self.fake("Path('partial').write_text('checkpoint')\ntime.sleep(30)")
        cancel=threading.Event()
        with ThreadPoolExecutor(max_workers=1) as pool:
            future=pool.submit(self.execute_plan,p,allow_repair=True,cancel_event=cancel)
            deadline=time.monotonic()+10
            while not list((self.root/"trees").glob("*/*/partial")) and time.monotonic()<deadline:time.sleep(.05)
            cancel.set();out=future.result(timeout=12)
        self.assertEqual(out["reason"],"cancelled",out)
        api=self.node("api",p)
        self.assertEqual(api["status"],"interrupted")
        self.assertEqual(api["attempt_count"],1)
        self.assertIsNotNone(api["checkpoint_sha"])
        self.assertEqual(self.node("web",p)["attempt_count"],0)
