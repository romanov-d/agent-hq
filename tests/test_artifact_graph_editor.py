"""Graph editing and trusted CLI integration using real isolated Git fixtures."""
import copy
import json
import os
import subprocess
import sys
from pathlib import Path
from agenthq import artifact_workbench as w, server
from test_artifact_workbench import RepoFixture

CLI = str(Path(__file__).resolve().parents[1]/'bin'/'agent-hq')


class VisualArtifactEditor(RepoFixture):
    def setUp(self):
        super().setUp()
        self.path = "docs/flow.mmd"
        self.old = "flowchart TD\nA[Start] -->|next| B{Choice}\nB -.-> C(End)\n"
        self.target = self.write(self.path,self.old)
        self.sha = self.commit()
        self.graph = w._mermaid(self.old)
        self.graph['nodes'][0]['label'] = "Edited"
        self.req = dict(action='p3_artifact_graph_review',project_id=self.pid,project_token=self.scope,
                        commit=self.sha,path=self.path,graph=self.graph)

    def proposal(self):
        reviewed = server._apply_action(self.conn,self.req)
        self.assertEqual(reviewed['mode'],'local_read_only')
        self.assertFalse(reviewed['review']['written'])
        self.assertEqual(reviewed['preview'],self.graph)
        self.assertEqual(self.target.read_text(),self.old)
        self.assertIn('+    A[Edited]',reviewed['review']['diff'])
        self.assertNotIn(self.scope,json.dumps(reviewed))
        return reviewed['proposal']

    def cli(self,proposal,*args,db=None,project_id=None,ok=True):
        cp=subprocess.run([sys.executable,CLI,'artifact-edit','--db',str(db or self.db),
                          '--project-id',str(project_id or self.pid),*args],input=json.dumps(proposal),
                          text=True,capture_output=True,env=dict(os.environ,HOME=str(self.root),PYTHONDONTWRITEBYTECODE='1'),
                          timeout=40)
        if ok:
            self.assertEqual(cp.returncode,0,cp.stderr)
            return json.loads(cp.stdout)
        self.assertNotEqual(cp.returncode,0)
        return cp.stderr

    def test_preview_and_exact_manual_apply(self):
        proposal=self.proposal()
        self.assertNotIn(self.scope,json.dumps(proposal))
        review=self.cli(proposal)
        self.assertFalse(review['written'])
        self.assertEqual(proposal['reviewed_digest'],review['review_digest'])
        self.cli(proposal,'--approve-digest','0'*64,ok=False)
        self.assertEqual(self.target.read_text(),self.old)
        before=self.git('rev-parse','HEAD'); index=(self.repo/'.git/index').read_bytes()
        result=self.cli(proposal,'--approve-digest',proposal['reviewed_digest'])
        self.assertTrue(result['written'])
        self.assertFalse(result['committed'])
        self.assertEqual(w._mermaid(self.target.read_text()),self.graph)
        self.assertEqual(self.git('rev-parse','HEAD'),before)
        self.assertEqual((self.repo/'.git/index').read_bytes(),index)
        self.cli(proposal,'--approve-digest',proposal['reviewed_digest'],ok=False)

    def test_invalid_graph_scope_path_and_no_browser_approval(self):
        proposal=self.proposal()
        for change in [
          {**self.graph,'command':'unsupported'},
          {**self.graph,'direction':['TD']},
          {**self.graph,'nodes':[dict(self.graph['nodes'][0],label='not a plain | label')]+self.graph['nodes'][1:]},
          {**self.graph,'edges':[dict(self.graph['edges'][0],target='Missing')]},
        ]:
            with self.subTest(change=change),self.assertRaises(ValueError):
                server._apply_action(self.conn,dict(self.req,graph=change))
        for request in [dict(self.req,action='p3_artifact_apply',reviewed_digest=proposal['reviewed_digest']),
                        dict(self.req,allow_owner=True),dict(self.req,path='../flow.mmd'),
                        dict(self.req,project_id=self.other,project_token=self.other_scope)]:
            with self.assertRaises(ValueError):
                server._apply_action(self.conn,request)
        self.cli(proposal,project_id=self.other,ok=False)
        changed=copy.deepcopy(proposal);changed['graph']['nodes'][0]['label']='Different edit'
        self.cli(changed,'--approve-digest',proposal['reviewed_digest'],ok=False)
        self.target.write_text(self.old+"\n")
        self.cli(proposal,'--approve-digest',proposal['reviewed_digest'],ok=False)
        self.assertEqual(self.target.read_text(),self.old+"\n")
