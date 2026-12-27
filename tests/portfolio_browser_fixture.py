"""Local-only UI harness using actual portfolio read model and synthetic SQLite."""
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
import sys
import json
import time
import hashlib

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import test_portfolio as fixture
from agenthq import core, portfolio, workbench

ASSETS=Path(__file__).resolve().parents[1]/'agenthq'/'dashboard'
ALLOWED={'base.css','icons.js','portfolio.js','portfolio.css','date-picker.js','date-picker.css'}


def main():
    fixture.BASE=int(time.time())-86400
    f=fixture.PortfolioTests();f.setUp()
    db=f.root/'fixture.db'
    with f.db:
        f.db.execute('UPDATE projects SET name=? WHERE id=?',('Orbit Alpha',f.a['project_id']))
        f.db.execute('UPDATE projects SET name=? WHERE id=?',('Orbit Beta',f.b['project_id']))
    store=hashlib.sha256(str(db).encode()).hexdigest()[:24]
    def state(c):
        return {'project_picker_scope':store,'projects':[dict(x) for x in c.execute('SELECT id,name,scope_token,status,section,kind FROM projects ORDER BY id')]}
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def send(self,status,data,mimetype='application/json'):
            self.send_response(status);self.send_header('Content-Type',mimetype);self.send_header('Content-Length',str(len(data)));self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write(data)
        def do_GET(self):
            route=urlsplit(self.path).path
            if route in ('/','/api/state'):
                with closing(core.connect(str(db))) as c:s=json.dumps(state(c),ensure_ascii=True).replace('<','\\u003c')
                if route=='/api/state':self.send(200,s.encode());return
                page='<!doctype html><html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Portfolio local fixture</title><link rel="stylesheet" href="/assets/base.css"><link rel="stylesheet" href="/assets/portfolio.css"><link rel="stylesheet" href="/assets/date-picker.css"><main id="app"></main><script>window.S='+s+';function render(){document.querySelector("#app").innerHTML=Portfolio()}async function load(){S=await(await fetch("/api/state")).json();render()}function navigateProjectWorkspace(i,t,tab){window.opened={i,t,tab}};</script><script src="/assets/icons.js"></script><script src="/assets/date-picker.js"></script><script src="/assets/portfolio.js"></script><script>document.documentElement.dataset.theme=localStorage.getItem("agent-hq.theme")||"dark";render()</script></html>'
                self.send(200,page.encode(),'text/html');return
            name=route[8:] if route.startswith('/assets/') else ''
            if name in ALLOWED:self.send(200,(ASSETS/name).read_bytes(),'text/css' if name.endswith('.css') else 'application/javascript');return
            self.send(404,b'{}')
        def do_POST(self):
            try:
                n=int(self.headers.get('Content-Length','0'));assert 0<n<=65536;o=json.loads(self.rfile.read(n))
                with closing(core.connect(str(db))) as c:
                    if self.path=='/fixture/rebind':
                        with c:c.execute('UPDATE projects SET path=? WHERE id=?',(str(f.root/'rebound'),f.a['project_id']))
                        out={'fixture_only':True}
                    elif self.path=='/api/action' and self.headers.get('X-AgentHQ')=='1' and o.pop('action')=='project_portfolio_report':out=portfolio.report(c,**o)
                    else:raise ValueError('unsupported fixture action')
                self.send(200,json.dumps(out).encode())
            except workbench.Conflict as e:self.send(409,json.dumps({'error':str(e)}).encode())
            except (ValueError,KeyError,AssertionError) as e:self.send(400,json.dumps({'error':str(e)}).encode())
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    print(json.dumps({'origin':'http://127.0.0.1:%s'%server.server_port,'a':f.a,'b':f.b,'c':f.c,'foreign':f.foreign,'day':time.strftime('%Y-%m-%d',time.gmtime(fixture.BASE)),'store':store}),flush=True)
    try:server.serve_forever()
    finally:server.server_close();f.doCleanups()

if __name__=='__main__':main()
