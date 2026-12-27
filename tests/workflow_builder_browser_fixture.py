"""Disposable localhost-only fixture serving real scoped metadata/review API.

Default fixture is read-only. --dashboard runs the real local HTTP handler on
the same disposable database for explicit save/reopen tests. No external access.
"""
import contextlib
import json
import os
import sys
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from agenthq import core, server as dashboard, workflow_builder as w
from test_workflow_builder import fixture, extension_fixture, community_fixture

ASSETS=Path(__file__).resolve().parents[1]/'agenthq'/'dashboard'
ALLOWED={'base.css','pickers.css','workflow-builder.css','icons.js','project-picker.js','workflow-builder.js'}


def main():
    with tempfile.TemporaryDirectory(prefix='agenthq-workflow-browser-') as tmp:
        root=Path(tmp).resolve();os.environ['HOME']=str(root);os.environ['AGENTHQ_DB']=str(root/'workspace.sqlite');conn,db,pid,token,other,other_token=fixture(root)
        extension_fixture(conn,root,pid,token);community_fixture(conn,root,pid,token)
        projects=[{'id':pid,'scope_token':token,'name':'Workflow fixture','slug':'workflow-fixture'},
                  {'id':other,'scope_token':other_token,'name':'Empty fixture','slug':'empty-fixture'}]
        if '--dashboard' in sys.argv:
            from agenthq import planner, runner
            import subprocess
            repo=root/'scheduled'
            repo.mkdir()
            def git(*args):
                return subprocess.check_output(['git','-C',str(repo),'-c','user.name=Fixture',
                    '-c','user.email=fixture@example.test','-c','commit.gpgSign=false',*args],
                    env=runner._git_env(),text=True).strip()
            git('init','-q')
            git('commit','--allow-empty','-qm','Initial fixture')
            project=core.register(conn,str(repo))
            token=conn.execute('SELECT scope_token FROM projects WHERE id=?',(project['id'],)).fetchone()[0]
            ref=dict(key='api',project_id=project['id'],scope_token=token,base_sha=git('rev-parse','HEAD'))
            task=dict(key='api',repository='api',title='Inspect',max_attempts=1,
                      checks=[{'argv':['python3','-m','unittest','discover']}])
            planner.apply_plan(conn,dict(schema=1,objective='Check release',repositories=[ref],tasks=[task],
                milestones=[dict(key='release',title='Release',nodes=['api'])]),allow_create=True)
        conn.close()
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def send(self,status,body,mime):
                self.send_response(status);self.send_header('Content-Type',mime);self.send_header('Content-Length',str(len(body)));self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write(body)
            def do_GET(self):
                if self.path=='/':
                    html='<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Workflow fixture</title><link rel="stylesheet" href="/assets/base.css"><link rel="stylesheet" href="/assets/pickers.css"><link rel="stylesheet" href="/assets/workflow-builder.css"></head><body><main id="app"><div class="top"><h1>Workflow builder</h1></div><hq-workflow-builder></hq-workflow-builder></main><script>var S={projects:'+json.dumps(projects)+',project_picker_scope:"fixture"};var F={},SECT={all:"All"};</script><script src="/assets/icons.js"></script><script src="/assets/project-picker.js"></script><script src="/assets/workflow-builder.js"></script></body></html>'
                    self.send(200,html.encode(),'text/html');return
                prefix='/assets/'
                file=self.path[len(prefix):] if self.path.startswith(prefix) else ''
                if file in ALLOWED:self.send(200,(ASSETS/file).read_bytes(),'text/css' if file.endswith('.css') else 'application/javascript');return
                self.send(404,b'not found','text/plain')
            def do_POST(self):
                try:
                    if self.path!='/api/action' or self.headers.get('X-AgentHQ')!='1':raise ValueError()
                    n=int(self.headers.get('Content-Length','0'))
                    if not 0<n<=w.MAX_JSON+4096:raise ValueError()
                    obj=json.loads(self.rfile.read(n));action=obj['action'];p=obj['project_id'];scope=obj['project_token']
                    with contextlib.closing(core.connect(str(db))) as c:
                        if action=='workflow_marketplace' and set(obj)=={'action','project_id','project_token'}:result=w.marketplace(c,p,scope)
                        elif action=='workflow_review' and set(obj)=={'action','project_id','project_token','workflow'}:result=w.review_workflow(c,p,scope,obj['workflow'])
                        else:raise ValueError()
                    self.send(200,json.dumps(result).encode(),'application/json')
                except Exception:self.send(400,b'{"error":"fixture review rejected"}','application/json')
        server=ThreadingHTTPServer(('127.0.0.1',0),dashboard.Handler if '--dashboard' in sys.argv else Handler)
        print(json.dumps({'origin':f'http://127.0.0.1:{server.server_port}'}),flush=True)
        try:server.serve_forever()
        finally:server.server_close()

if __name__=='__main__':main()
