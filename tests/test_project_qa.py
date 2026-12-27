"""Actual P1 QA contracts on disposable Git and loopback fixtures, no provider credentials."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import test_proof as fixture
from agenthq import core, mission, proof, qa_plan, qa_cli, qa_browser, qa_contract, qa_receipts, review_packet, review_ui
from agenthq.review_reports import canonical,digest,load

ROOT=Path(__file__).resolve().parents[1]


class ProjectQA(unittest.TestCase):
    setUp=fixture.Proof.setUp
    git=fixture.Proof.git
    prepare=fixture.Proof.prepare
    verify=fixture.Proof.verify

    def init(self, *, files=None, base_files=None, checks=None, kinds=()):
        if base_files:
            for name,value in base_files.items():
                p=self.repo/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(value)
            self.git(self.repo,"add",".");self.git(self.repo,"commit","-qm","fixture baseline")
        self.base=self.git(self.repo,"rev-parse","HEAD")
        mission.pin_base(self.conn,self.mid,self.base)
        self.prepare(files=files,checks=checks or (fixture.PYUNIT,))
        if kinds:review_packet.declare(self.conn,self.aid,kinds)
        return review_packet.context(self.conn,self.aid)

    def approved(self, spec, name="approved"):
        p=self.root/(name+".json");raw=canonical(spec);p.write_bytes(raw);return p,digest(raw)

    def collect(self, kind, spec, name="output", **kwargs):
        path,h=self.approved(spec,name)
        return qa_cli.collect(self.conn,self.aid,kind,path,h,self.root/name,**kwargs)

    def scope(self,schema,**body):
        return dict(schema=schema,base=self.base,head=self.sha,**body)

    def test_readiness_truncated_receipt_history_is_not_green(self):
        self.init();c=qa_receipts.context(self.conn,self.aid)
        qa_receipts.record(self.conn,c,"api","a"*64,{"status":"fail","case_count":1,"source":"synthetic_fixture"})
        for _ in range(20):
            qa_receipts.record(self.conn,c,"api","a"*64,{"status":"pass","case_count":1,"source":"synthetic_fixture"})
        from agenthq.release_readiness import report
        p,r=report(self.conn,self.aid)
        self.assertEqual(r["receipt_window"],{"recorded":21,"displayed":20,"complete":False})
        self.assertNotIn("release_readiness",p)
        self.assertNotIn("qa_receipt_window",p)
        self.assertEqual(p,review_packet.packet(self.conn,self.aid))
        self.assertEqual(r["packet_sha256"],p["packet_sha256"])
        self.assertEqual(r["evidence_state"],"incomplete")
        self.assertTrue(any(x["name"]=="Supplemental receipt coverage" and x["state"]=="incomplete" for x in r["checks"]))
        self.assertIn(b"Local evidence readiness",review_ui.dashboard(self.conn,self.aid))
        cmd=[sys.executable,str(ROOT/"bin/agent-hq"),"review","release-readiness",str(self.aid)]
        env=fixture.proof._env(str(self.root));env.update(AGENTHQ_DB=str(self.root/"db"),PYTHONDONTWRITEBYTECODE="1")
        actual=subprocess.run(cmd,cwd=ROOT,env=env,capture_output=True,text=True,timeout=20)
        self.assertEqual(actual.returncode,1,actual.stderr)
        self.assertEqual(json.loads(actual.stdout),r)


    def test_plan_proposal_approval_and_exact_check_execution(self):
        (self.repo/"tests").mkdir()
        (self.repo/"tests/test_math.py").write_text("import unittest\nclass Test(unittest.TestCase):\n def test_math(self): self.assertEqual(4,2+2)\n")
        self.git(self.repo,"add",".");self.git(self.repo,"commit","-qm","test file")
        base=self.git(self.repo,"rev-parse","HEAD")
        plan=qa_plan.generate(self.repo,base)
        self.assertEqual(plan["execution"],"not_run")
        self.assertEqual([x["kind"] for x in plan["proposals"]],["patch","python"])
        f,h=self.approved(plan)
        with self.assertRaisesRegex(ValueError,"digest mismatch"):qa_plan.apply(self.conn,self.mid,f,"0"*64,"Reviewed")
        plan["proposals"][1]["argv"].append("--unreviewed")
        fake,h2=self.approved(plan,"tamper")
        with self.assertRaisesRegex(ValueError,"changed"):qa_plan.apply(self.conn,self.mid,fake,h2,"Reviewed")
        self.assertEqual(mission.get_mission(self.conn,self.mid)["task_count"],0)
        approved=qa_plan.apply(self.conn,self.mid,f,h,"Reviewed")
        self.assertEqual(approved["execution"],"not_run")
        task=mission.get_task(self.conn,approved["task"]);self.assertEqual(task["status"],"queued")
        job=mission.claim_next(self.conn,self.mid,"worker")
        name="m%d-t%d-a%d"%(self.mid,task["id"],job["attempt_id"])
        tree=self.root/name;self.git(self.repo,"worktree","add","-qb","agent-hq/"+name,str(tree))
        (tree/"README.md").write_text("fixture changes\n");self.git(tree,"add",".");self.git(tree,"commit","-qm","candidate")
        sha=self.git(tree,"rev-parse","HEAD")
        mission.checkpoint(self.conn,task["id"],job["lease_token"],sha,str(tree))
        mission.finish_attempt(self.conn,task["id"],job["lease_token"],"review")
        self.assertEqual(mission.get_task(self.conn,task["id"])["status"],"review")
        self.assertEqual(proof.verify_task(self.conn,task["id"],allow_execute=True)["status"],"verified")

    @unittest.skipUnless(shutil.which("node"),"local Node is needed")
    def test_node_plan_runs_real_native_test_after_approval(self):
        (self.repo/"example.test.cjs").write_text("const test=require('node:test');const assert=require('node:assert/strict');test('fixture',()=>assert.equal(4,2+2));")
        self.git(self.repo,"add",".");self.git(self.repo,"commit","-qm","native node test")
        base=self.git(self.repo,"rev-parse","HEAD")
        plan=qa_plan.generate(self.repo,base)
        self.assertEqual([x["kind"] for x in plan["proposals"]],["patch","node"])
        file,h=self.approved(plan)
        approved=qa_plan.apply(self.conn,self.mid,file,h,"Native Node reviewed")
        job=mission.claim_next(self.conn,self.mid,"worker");tid=approved["task"]
        name="m%d-t%d-a%d"%(self.mid,tid,job["attempt_id"])
        tree=self.root/name;self.git(self.repo,"worktree","add","-qb","agent-hq/"+name,str(tree))
        (tree/"README.md").write_text("updated fixture\n");self.git(tree,"add",".");self.git(tree,"commit","-qm","candidate")
        sha=self.git(tree,"rev-parse","HEAD")
        mission.checkpoint(self.conn,tid,job["lease_token"],sha,str(tree))
        mission.finish_attempt(self.conn,tid,job["lease_token"],"review")
        self.assertEqual(proof.verify_task(self.conn,tid,allow_execute=True)["status"],"verified")

    def test_readiness_fix_queue_before_after(self):
        self.init(files={"LICENSE":"fixture permission","SECURITY.md":"fixture policy"})
        r=qa_plan.compare(self.repo,self.base,self.sha)
        self.assertIn("license",r["new_signals"]);self.assertIn("security",r["new_signals"])
        self.assertEqual(r["execution"],"not_run")
        self.assertTrue(any(x["category"]=="security" for x in r["fix_queue"]))
        rec=self.collect("readiness",self.scope("agenthq.qa.readiness-run/1"))
        p=review_packet.packet(self.conn,self.aid)
        self.assertEqual(p["qa_receipts"][0]["receipt_sha256"],rec["receipt_sha256"])
        self.assertEqual(p["verdict"],"incomplete")
        self.assertIn("Readiness before / after",review_ui.dashboard(self.conn,self.aid).decode())

    def test_manifest_digest_scope_and_fenced_receipt(self):
        self.init()
        spec=self.scope("agenthq.qa.readiness-run/1")
        path,h=self.approved(spec)
        dest=self.root/"not-created"
        with self.assertRaisesRegex(ValueError,"digest mismatch"):
            qa_cli.collect(self.conn,self.aid,"readiness",path,"0"*64,dest)
        self.assertFalse(dest.exists())
        spec["head"]=self.base
        p,h=self.approved(spec,"wrong-sha")
        with self.assertRaisesRegex(ValueError,"checkpoint"):
            qa_cli.collect(self.conn,self.aid,"readiness",p,h,dest)
        self.assertFalse(dest.exists())
        self.collect("readiness",self.scope("agenthq.qa.readiness-run/1"))
        self.assertEqual(len(review_packet.packet(self.conn,self.aid)["qa_receipts"]),1)
        # Simulate a changed imported ledger checkpoint. Old receipt is not
        # attached to the new SHA even within the same numerical attempt.
        with self.conn:self.conn.execute("UPDATE mission_attempts SET checkpoint_sha=? WHERE id=?",(self.base,self.aid))
        self.assertNotIn("qa_receipts",review_packet.packet(self.conn,self.aid))

    def test_real_http_contract_redacted_and_no_redirects(self):
        self.init();requests=[]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*a):pass
            def do_HEAD(self):
                requests.append(("HEAD",self.path));self.send_response(204);self.end_headers()
            def do_GET(self):
                requests.append(("GET",self.path))
                if self.path=="/redirect":
                    self.send_response(302);self.send_header("Location","/do-not-follow");self.end_headers();return
                payload=b'{"value":"PRIVATE_SYNTHETIC_MARKER","n":1}'
                self.send_response(200);self.send_header("Content-Type","application/json");self.send_header("Content-Length",str(len(payload)));self.end_headers();self.wfile.write(payload)
        with ThreadingHTTPServer(("127.0.0.1",0),Handler) as server:
            t=threading.Thread(target=server.serve_forever,daemon=True);t.start()
            try:
                spec={"schema":"agenthq.qa.api/1","source":"synthetic_fixture","origin":"http://127.0.0.1:%d"%server.server_port,
                      "cases":[{"id":"ok","method":"GET","path":"/ok","status":200,"json":{"n":1,"value":"PRIVATE_SYNTHETIC_MARKER"}},
                               {"id":"typing","method":"GET","path":"/typed","status":200,"json":{"n":True,"value":"PRIVATE_SYNTHETIC_MARKER"}},
                               {"id":"redirect","method":"GET","path":"/redirect","status":200,"json":{}},
                               {"id":"head","method":"HEAD","path":"/health","status":204}]}
                outer=self.scope("agenthq.qa.api-run/1",contract=spec)
                with self.assertRaisesRegex(ValueError,"--allow-execute"):self.collect("api",outer)
                self.assertEqual(requests,[])
                r=self.collect("api",outer,allow_execute=True)
                self.assertEqual([x["status"] for x in r["result"]["cases"]],["pass","fail","fail","pass"])
                self.assertNotIn("do-not-follow",str(requests));self.assertNotIn("PRIVATE_SYNTHETIC_MARKER",str(r))
                self.assertEqual(r["result"]["status"],"fail")
                spec["cases"][0]["method"]="POST"
                with self.assertRaises(ValueError):qa_contract.validate(spec)
                spec["origin"]="https://example.com"
                with self.assertRaises(ValueError):qa_contract.validate(spec)
            finally:server.shutdown();t.join()

    @unittest.skipUnless(os.environ.get("AGENTHQ_TEST_QA_BROWSER"),"explicit local browser opt-in")
    def test_browser_matrix_same_cases_exact_files_and_a11y(self):
        html='<!doctype html><html lang="en"><meta charset="utf-8"><title>Fixture</title><link rel="stylesheet" href="style.css"><main><h1>QA fixture</h1><label for="field">Name</label><input id="field"><button>Go</button></main></html>'
        css='*{box-sizing:border-box}main{max-width:100%;padding:20px}input{min-height:44px;width:100%}button{min-height:44px}'
        self.init(base_files={"ui/index.html":html,"ui/style.css":"input{min-height:10px;width:1000px}","ui/data.json":"{}"},
                  files={"ui/style.css":css})
        matrix=[{"browser":"chromium","width":390,"height":844,"theme":"light"},{"browser":"webkit","width":320,"height":700,"theme":"dark"}]
        browser={"schema":"agenthq.qa.browser/1","entry":"ui/index.html","files":["ui/index.html","ui/style.css","ui/data.json"],"matrix":matrix}
        r=self.collect("browser",self.scope("agenthq.qa.browser-run/1",browser=browser),allow_execute=True)["result"]
        self.assertEqual(r["status"],"pass",r)
        self.assertEqual([x["commit"] for x in (r["baseline"],r["candidate"])],[self.base,self.sha])
        self.assertTrue(all(x["status"]=="fail" for x in r["baseline"]["cases"]))
        for x in r["candidate"]["cases"]:
            self.assertEqual(x["checks"]["accessibility"],"pass")
            self.assertRegex(x["screenshot_sha256"],r"^[a-f0-9]{64}$")
        browser["files"].append("../not-allowed.css")
        with self.assertRaises(ValueError):qa_browser.validate(browser)

    @unittest.skipUnless(os.environ.get("AGENTHQ_TEST_QA_SCANNERS"),"explicit locally installed scanner opt-in")
    def test_real_security_ci_missing_offline_cache(self):
        self.init(files={"requirements.txt":"packaging==24.2\n"},kinds=("security",))
        r=self.collect("security",self.scope("agenthq.qa.security/1"),allow_execute=True,bind=True)["result"]
        self.assertNotEqual(r["status"],"pass")
        self.assertEqual(r["coverage"],"incomplete")
        tools={x["name"]:x for x in r["scanners"]}
        self.assertEqual(tools["osv-scanner"]["status"],"not_verified")
        self.assertTrue(tools["gitleaks"].get("version"),tools)
        self.assertTrue(tools["semgrep"].get("version"),tools)
        self.assertIn(tools["gitleaks"]["status"],("pass","findings"),tools)
        self.assertIn(tools["semgrep"]["status"],("pass","findings"),tools)
        gate=review_packet.packet(self.conn,self.aid)
        self.assertNotEqual(gate["verdict"],"pass")

    def test_native_crash_ci_exact_mixed_revision(self):
        # Actual trusted Python producer and independent consumer fixture with a typed mismatch.
        self.init(base_files={"value.json":"{\"value\":1}","smoke.py":"print('ok')\n"},files={"value.json":"{\"value\":2}"},kinds=("crash",))
        repo=self.root/"consumer";repo.mkdir();self.git(repo,"init","-q")
        self.git(repo,"config","user.name","Fixture");self.git(repo,"config","user.email","fixture@localhost")
        (repo/"adapter.py").write_text("import json,sys\nfrom pathlib import Path\njson.load(sys.stdin)\nprint((Path(sys.argv[1])/'value.json').read_text())\n")
        self.git(repo,"add",".");self.git(repo,"commit","-qm","consumer baseline")
        cs=self.git(repo,"rev-parse","HEAD")
        native={"schema":1,"title":"Synthetic compatibility","source":"synthetic",
                "producer":{"repo":str(self.repo),"variants":{"base":self.base,"head":self.sha},"smoke":"smoke.py"},
                "consumers":[{"name":"consumer","repo":str(repo),"variants":{"base":cs},"adapter":"adapter.py",
                              "cases":[{"id":"stable","input":{},"expected":{"value":1}}]}]}
        r=self.collect("crash",self.scope("agenthq.qa.crash/1",manifest=native),allow_execute=True,bind=True)["result"]
        self.assertEqual((r["source"],r["status"],r["cells"]),("synthetic","fail",2))
        self.assertEqual(review_packet.packet(self.conn,self.aid)["verdict"],"fail")
        native["producer"]["variants"]["head"]="HEAD"
        with self.assertRaises(ValueError): self.collect("crash",self.scope("agenthq.qa.crash/1",manifest=native),"invalid",allow_execute=True)
