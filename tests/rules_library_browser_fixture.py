"""Disposable local browser fixture using the same actual strict dashboard API."""
import contextlib
import json
import subprocess
import sys
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from agenthq import core,proof,project_picker,rule_library_ui
from test_workflow_builder import community_fixture

ASSETS=Path(__file__).resolve().parents[1]/'agenthq'/'dashboard'
FILES={'base.css','pickers.css','rules-library.css','icons.js','project-picker.js','rules-library.js'}

def main():
    with tempfile.TemporaryDirectory(prefix='agenthq-rules-browser-') as tmp:
        root=Path(tmp).resolve();db=root/'fixture.db'
        with contextlib.closing(core.connect(str(db))) as conn:
            projects=[]
            for name in ('Rules fixture','Import fixture'):
                repo=root/name.lower().replace(' ','-');repo.mkdir()
                def git(*args):
                    subprocess.run(proof._git_argv('-c','user.name=Fixture','-c','user.email=fixture@example.invalid','-c','commit.gpgsign=false',*args),
                                   cwd=str(repo),env=proof._env(str(root)),check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=10)
                git('init','-q')
                (repo/'package.json').write_text('{"dependencies":{"next":"15.0.0"},"scripts":{"prepare":"not-executed"}}\n')
                git('add','.');git('commit','-qm','browser fixture')
                project=project_picker.import_root(conn,str(repo))
                projects.append({'id':project['id'],'scope_token':project['scope_token'],'name':name,'slug':name.lower().replace(' ','-')})
            community_fixture(conn,root,projects[0]['id'],projects[0]['scope_token'])
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def send(self,status,body,mime):
                self.send_response(status);self.send_header('Content-Type',mime);self.send_header('Content-Length',str(len(body)));self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write(body)
            def do_GET(self):
                if self.path=='/':
                    html='<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Rules fixture</title><link rel="stylesheet" href="/assets/base.css"><link rel="stylesheet" href="/assets/pickers.css"><link rel="stylesheet" href="/assets/rules-library.css"></head><body><main id="app"><div class="top"><h1>Rules library</h1></div><hq-rules-library></hq-rules-library></main><script>var S={projects:'+json.dumps(projects)+',project_picker_scope:"fixture"};var F={},SECT={all:"All"};</script><script src="/assets/icons.js"></script><script src="/assets/project-picker.js"></script><script src="/assets/rules-library.js"></script></body></html>'
                    self.send(200,html.encode(),'text/html');return
                prefix='/assets/';file=self.path[len(prefix):] if self.path.startswith(prefix) else ''
                if file in FILES:self.send(200,(ASSETS/file).read_bytes(),'text/css' if file.endswith('.css') else 'application/javascript');return
                self.send(404,b'not found','text/plain')
            def do_POST(self):
                try:
                    if self.path!='/api/action' or self.headers.get('X-AgentHQ')!='1':raise ValueError()
                    n=int(self.headers.get('Content-Length','0'))
                    if not 0<n<=1000000:raise ValueError()
                    obj=json.loads(self.rfile.read(n))
                    if obj['project_id'] not in {p['id'] for p in projects}:raise ValueError()
                    with contextlib.closing(core.connect(str(db))) as c:
                        result=rule_library_ui.action(c,obj)
                    self.send(200,json.dumps(result).encode(),'application/json')
                except ValueError:self.send(400,b'{"error":"fixture request rejected"}','application/json')
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        print(json.dumps({'origin':f'http://127.0.0.1:{server.server_port}'}),flush=True)
        try:server.serve_forever()
        finally:server.server_close()
if __name__=='__main__':main()
