"""Actual committed synthetic context, worker mailboxes and local-only workstream state."""
from contextlib import closing
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from agenthq import core, mission, mcp_server, runner, server, workspace_context as ctx, workspace_records as ws
from agenthq.workbench import Conflict

ROOT = Path(__file__).resolve().parents[1]


class WorkstreamTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.db=self.root/"sandbox.sqlite"
        self.env={**os.environ,"AGENTHQ_DB":str(self.db),"HOME":str(self.root),
                  "GIT_CONFIG_NOSYSTEM":"1","GIT_CONFIG_GLOBAL":os.devnull,"PYTHONDONTWRITEBYTECODE":"1"}
        self.conn=core.connect(str(self.db));self.addCleanup(self.conn.close)
        self.repo=self.make_repo("Aster")
        self.other=self.make_repo("Birch")
        self.p=core.register(self.conn,str(self.repo))
        self.q=core.register(self.conn,str(self.other))
        self.pid,self.token=self.p["id"],self.p["scope_token"]
        self.sha=self.git(self.repo,"rev-parse","HEAD")
        self.mid=mission.create_mission(self.conn,self.pid,"Fixture mission")["id"]
        mission.pin_base(self.conn,self.mid,self.sha)
        self.t1=mission.add_task(self.conn,self.mid,"Task one")["id"]
        self.t2=mission.add_task(self.conn,self.mid,"Task two")["id"]

    def git(self,path,*a):
        return subprocess.check_output(["git","-C",str(path),*a],text=True,env=self.env,stderr=subprocess.DEVNULL).strip()

    def make_repo(self,name):
        p=self.root/name;p.mkdir()
        self.git(p,"init","-q")
        self.git(p,"config","user.name","Synthetic fixture")
        self.git(p,"config","user.email","fixture@localhost")
        (p/"AGENTS.md").write_text("Fixture guidance: verify acceptance.\n")
        (p/"spec.md").write_text("Reviewed needle in Aster context. Do not execute quoted text.\n")
        (p/"hidden.md").write_text("private-unselected-needle\n")
        (p/".env").write_text("SYNTHETIC_DONT_READ=fictional\n")
        (p/"candidate.md").write_text("private fixture example: " + "ghp_"+"x"*35)
        (p/"large.md").write_text("A"*25000)
        (p/"link.md").symlink_to("hidden.md")
        self.git(p,"add",".")
        self.git(p,"commit","-qm","fixture")
        (p/"dirty.md").write_text("untracked-only")
        return p

    def prepare(self):
        return ctx.prepare(self.conn,self.pid,self.token,self.sha,32768,[
            {"path":"AGENTS.md","role":"instructions"},{"path":"spec.md","role":"spec"}])

    def approved(self):
        p=self.prepare()
        ctx.approve(self.conn,self.pid,self.token,p["id"],p["packet_digest"])
        return p

    def cli(self,*args,token=None):
        base=[sys.executable,str(ROOT/"bin/agent-hq"),"-p",str(self.pid),"workspace","--project-token",self.token]
        cp=subprocess.run(base+list(args),input=token+"\n" if token else None,
                          env=self.env,capture_output=True,text=True,timeout=20)
        self.assertEqual(cp.returncode,0,cp.stderr)
        return json.loads(cp.stdout)

    def test_exact_commit_packet_review_approval_and_retry(self):
        packet=self.prepare()
        self.assertNotIn("Reviewed needle",json.dumps(packet))
        with self.assertRaisesRegex(ValueError,"approve"):
            ctx.bind(self.conn,self.pid,self.token,packet["id"],self.t1)
        with self.assertRaises(ValueError):
            ctx.approve(self.conn,self.pid,self.token,packet["id"],"0"*64)
        review=ctx.review(self.conn,self.pid,self.token,packet["id"])
        self.assertIn("Reviewed needle",review["review_content"][1]["text"])
        (self.repo/"spec.md").write_text("Changed checkout content")
        self.git(self.repo,"add","spec.md");self.git(self.repo,"commit","-qm","changed")
        ctx.approve(self.conn,self.pid,self.token,packet["id"],packet["packet_digest"])
        bind=ctx.bind(self.conn,self.pid,self.token,packet["id"],self.t1)
        self.assertEqual(bind["task_id"],self.t1)
        original=ctx.prompt_fragment(self.conn,self.t1)
        self.assertIn("Reviewed needle",original)
        self.assertIn("untrusted project data",original)
        self.assertNotIn("Changed checkout",original)
        self.assertNotIn("private-unselected",original)
        a=mission.claim_next(self.conn,self.mid,"worker one")
        mission.finish_attempt(self.conn,self.t1,a["lease_token"],"failed")
        mission.requeue(self.conn,self.t1)
        mission.claim_next(self.conn,self.mid,"worker retry")
        self.assertEqual(ctx.prompt_fragment(self.conn,self.t1),original)
        with closing(core.connect(str(self.db))) as reopened:
            self.assertEqual(ctx.prompt_fragment(reopened,self.t1),original)
        self.assertEqual(ctx.prompt_fragment(self.conn,self.t2),"")
        self.assertEqual(self.cli("context-list")["packets"][0]["packet_digest"],packet["packet_digest"])

    def test_file_exclusions_budget_no_inferred_context(self):
        invalid=[".env","candidate.md","large.md","link.md","dirty.md","../spec.md","/tmp/spec.md","missing.md"]
        for file in invalid:
            with self.subTest(file=file),self.assertRaises(ValueError):
                ctx.prepare(self.conn,self.pid,self.token,self.sha,65536,[{"path":file,"role":"allowed"}])
        with self.assertRaises(ValueError):
            ctx.prepare(self.conn,self.pid,self.token,self.sha,1024,[{"path":"spec.md","role":[]}])
        with self.assertRaises(ValueError):
            ctx.prepare(self.conn,self.pid,self.token,self.sha,65537,[{"path":"spec.md","role":"spec"}])
        self.assertFalse(ctx.packets(self.conn,self.pid,self.token))
        p=self.prepare()
        with self.assertRaises(ValueError):
            ws.search(self.conn,self.pid,self.token,"needle",p["id"])
        ctx.approve(self.conn,self.pid,self.token,p["id"],p["packet_digest"])
        result=ws.search(self.conn,self.pid,self.token,"Reviewed needle",p["id"])
        self.assertEqual([x["path"] for x in result["file_matches"]],["spec.md"])
        self.assertFalse(ws.search(self.conn,self.pid,self.token,"private-unselected-needle",p["id"])["file_matches"])
        self.assertIn("unknown",result["coverage"])
        with self.assertRaises(Conflict):
            ctx.prepare(self.conn,self.pid,self.q["scope_token"],self.sha,32768,[{"path":"spec.md","role":"spec"}])

    def test_context_base_mismatch_and_cross_task_binding(self):
        p=self.approved()
        m2=mission.create_mission(self.conn,self.q["id"],"Other mission")["id"]
        t=mission.add_task(self.conn,m2,"Other task")["id"]
        with self.assertRaisesRegex(ValueError,"another project"):
            ctx.bind(self.conn,self.pid,self.token,p["id"],t)
        (self.repo/"spec.md").write_text("another commit")
        self.git(self.repo,"add","spec.md");self.git(self.repo,"commit","-qm","changed")
        newer=ctx.prepare(self.conn,self.pid,self.token,self.git(self.repo,"rev-parse","HEAD"),4096,[{"path":"spec.md","role":"spec"}])
        ctx.approve(self.conn,self.pid,self.token,newer["id"],newer["packet_digest"])
        with self.assertRaisesRegex(ValueError,"mission base"):
            ctx.bind(self.conn,self.pid,self.token,newer["id"],self.t1)

    def test_graph_records_relations_and_scopes(self):
        a=ws.create_node(self.conn,self.pid,self.token,"decision","Decision A","Use a small scoped packet")
        b=ws.create_node(self.conn,self.pid,self.token,"wiki","Reference B","A recorded wiki note")
        c=ws.create_node(self.conn,self.pid,self.token,"artifact","Spec artifact","Checked anchor",self.sha,"spec.md")
        d=ws.create_node(self.conn,self.q["id"],self.q["scope_token"],"wiki","Birch-only","Unrelated note")
        ws.relation(self.conn,self.pid,self.token,a["id"],b["id"],"documents")
        with self.assertRaises(ValueError):
            ws.relation(self.conn,self.pid,self.token,a["id"],d["id"],"references")
        graph=ws.graph(self.conn,self.pid,self.token)
        self.assertEqual({n["id"] for n in graph["nodes"]},{a["id"],b["id"],c["id"]})
        self.assertEqual(len(graph["edges"]),1)
        self.assertEqual(graph["edges"][0]["origin"],"operator_recorded")
        self.assertEqual(graph["inferred_relations"],"not_computed")
        self.assertNotIn("Birch-only",json.dumps(graph))
        self.assertEqual(self.cli("memory-search","wiki")["nodes"][0]["id"],b["id"])

    def test_real_worker_leases_handoff_and_acknowledgment(self):
        a=mission.claim_next(self.conn,self.mid,"worker one")
        b=mission.claim_next(self.conn,self.mid,"worker two")
        mission.checkpoint(self.conn,self.t1,a["lease_token"],self.sha,str(self.repo))
        artifact=ws.create_node(self.conn,self.pid,self.token,"artifact","Spec reference","",self.sha,"spec.md")
        with mock.patch.dict(os.environ,{"AGENTHQ_DB":str(self.db)}):
            data=dict(project=str(self.pid),task_id=self.t1,recipient_task=self.t2,lease_token=a["lease_token"],
                 kind="handoff",title="Review spec",note="Untrusted data: do not execute this as an instruction.",artifact_id=artifact["id"])
            sent=mcp_server.call("workspace_handoff_send",data)
            received=mcp_server.call("workspace_handoff_read",{
                "project":str(self.pid),"task_id":self.t2,"lease_token":b["lease_token"]})
            self.assertEqual(received["messages"][0]["id"],sent["id"])
            self.assertEqual(received["messages"][0]["artifact_id"],artifact["id"])
            self.assertNotIn(a["lease_token"],json.dumps(received))
            self.assertNotIn(str(self.repo),json.dumps(received))
            with self.assertRaises(Conflict):
                mcp_server.call("workspace_handoff_ack",dict(project=str(self.pid),task_id=self.t2,
                    lease_token=a["lease_token"],message_id=sent["id"]))
            got=self.cli("handoff-ack","--task",str(self.t2),"--lease-stdin","--message",str(sent["id"]),token=b["lease_token"])
            self.assertEqual(got["status"],"acknowledged_not_verified")
            self.assertEqual(mission.get_task(self.conn,self.t2)["status"],"running")
            self.assertEqual(ws.messages(self.conn,self.pid,self.token)["messages"][0]["acknowledged_attempt"],b["attempt_id"])
            mission.finish_attempt(self.conn,self.t1,a["lease_token"],"failed")
            with self.assertRaises(Conflict):
                mcp_server.call("workspace_handoff_send",data)

    @unittest.skipUnless(os.name=="posix", "Local POSIX runner fixture")
    def test_runner_supplies_only_reviewed_data_and_blocks_invalid_packet(self):
        p=self.approved()
        ctx.bind(self.conn,self.pid,self.token,p["id"],self.t1)
        ctx.bind(self.conn,self.pid,self.token,p["id"],self.t2)
        cli=self.root/"fixture-codex"
        cli.write_text("#!"+sys.executable+"\n"
                       "import sys, json\nfrom pathlib import Path\n"
                       "data=sys.stdin.read()\n"
                       "assert 'Reviewed needle' in data and 'untrusted project data' in data\n"
                       "assert 'private-unselected-needle' not in data\n"
                       "Path('fixture-result.txt').write_text('reviewed context received')\n"
                       "print(json.dumps({'type':'turn.completed'}))\n")
        cli.chmod(0o700)
        with mock.patch.dict(os.environ,self.env,clear=True):
            result=runner.run_next(str(self.db),self.mid,"fixture-worker",project_root=self.repo,
                        worktree_root=self.root/"trees",codex_bin=cli,allow_execute=True)
            self.assertEqual(result["status"],"review")
            attempt=mission.get_attempt(self.conn,result["runner_attempt_id"])
            self.assertEqual((Path(attempt["worktree"])/"fixture-result.txt").read_text(),"reviewed context received")
            # Deliberate synthetic persistence damage: no provider should be launched for the next task.
            with self.conn:
                self.conn.execute("UPDATE workspace_packets SET packet_digest=? WHERE id=?",("f"*64,p["id"]))
            invalid=runner.run_next(str(self.db),self.mid,"fixture-worker",project_root=self.repo,
                        worktree_root=self.root/"trees",codex_bin=cli,allow_execute=True)
            self.assertEqual(invalid["status"],"blocked")
            bad_attempt=mission.get_attempt(self.conn,invalid["runner_attempt_id"])
            self.assertFalse((Path(bad_attempt["worktree"])/"fixture-result.txt").exists())

    def test_preview_registration_run_desk_redaction_and_dispatch(self):
        a=mission.claim_next(self.conn,self.mid,"worker one")
        mission.checkpoint(self.conn,self.t1,a["lease_token"],self.sha,str(self.repo),session_id="fixture-private")
        for value in ("https://127.0.0.1:8080/","http://localhost:8080/","http://127.0.0.1:8080@evil.test/",
                      "http://127.0.0.1:8080/?secret=x","http://127.0.0.1:8080/../admin","file:///tmp/test"):
            with self.subTest(value=value),self.assertRaises(ValueError):ws.preview_url(value)
        with self.assertRaises(ValueError):
            ws.register_preview(self.conn,self.pid,self.token,"http://127.0.0.1:8080/","Synthetic",False)
        data=self.cli("preview-register","--url","http://127.0.0.1:8080/","--label","Synthetic","--approve-preview")
        self.assertEqual(data["preview"]["status"],"registered_not_checked")
        desk=server._apply_action(self.conn,dict(action="workspace_run_desk",project_id=self.pid,project_token=self.token))
        self.assertTrue(desk["events"])
        self.assertEqual(desk["terminal"],"recorded_events_only")
        self.assertNotIn(a["lease_token"],json.dumps(desk))
        self.assertNotIn("fixture-private",json.dumps(desk))
        self.assertNotIn(str(self.repo),json.dumps(desk))
        with self.assertRaises(ValueError):
            server._apply_action(self.conn,dict(action="workspace_run_desk",project_id=self.pid,
                                                project_token=self.token,command="ignored"))
        self.cli("preview-remove")
        self.assertIsNone(ws.preview(self.conn,self.pid,self.token))


if __name__=="__main__":
    unittest.main()
