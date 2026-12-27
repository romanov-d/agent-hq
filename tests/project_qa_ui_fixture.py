"""Fresh local QA evidence for screenshots, never the owner's SQLite or projects."""
import os
from pathlib import Path
import shutil
import sys
import threading
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from agenthq import review_packet,server
from test_project_qa import ProjectQA
import json

if __name__=="__main__":
    f=ProjectQA();f.setUp()
    try:
        # Simple self-contained synthetic UI with actual committed CSS before/after.
        html='<!doctype html><html lang="en"><meta charset="utf-8"><title>Parcel demo</title><link rel="stylesheet" href="style.css"><main><h1>Parcel dashboard</h1><p>Track a shipment</p><label for="field">Tracking number</label><input id="field"><button>Find shipment</button></main></html>'
        css='*{box-sizing:border-box}body{margin:0;background:#f8f8f6;color:#242429;font:16px system-ui}main{max-width:520px;margin:40px auto;background:#fff;padding:22px;border-radius:12px}label,input,button{display:block}input{min-height:44px;width:100%;margin:12px 0;border:1px solid #7d8499}button{min-height:44px;background:#3956bc;color:white;border:0;border-radius:8px;padding:0 12px}'
        f.init(base_files={"ui/index.html":html,"ui/style.css":"body{font:16px system-ui}input{width:1000px;height:10px}"},
               files={"ui/style.css":css,"LICENSE":"Synthetic fixture license","SECURITY.md":"Fixture guidance"},kinds=("security",))
        f.verify()
        out=f.root/"browser-example"
        browser={"schema":"agenthq.qa.browser/1","entry":"ui/index.html","files":["ui/index.html","ui/style.css"],
                 "matrix":[{"browser":"chromium","width":390,"height":844,"theme":"light"}]}
        f.collect("browser",f.scope("agenthq.qa.browser-run/1",browser=browser),"browser-example",allow_execute=True)
        for side in ("before","after"):
            if len(sys.argv)>1:shutil.copyfile(out/side/"case-01/actual.png",Path(sys.argv[1])/("fixture-"+side+".png"))
        f.collect("readiness",f.scope("agenthq.qa.readiness-run/1"),"readiness-example")
        class H(BaseHTTPRequestHandler):
            def log_message(self,*a):pass
            def do_GET(self):
                b=b'{"parcel":"SYNTHETIC","state":"in_transit"}';self.send_response(200);self.send_header("Content-Type","application/json");self.send_header("Content-Length",str(len(b)));self.end_headers();self.wfile.write(b)
        with ThreadingHTTPServer(("127.0.0.1",0),H) as httpd:
            t=threading.Thread(target=httpd.serve_forever,daemon=True);t.start()
            try:
                contract={"schema":"agenthq.qa.api/1","source":"synthetic_fixture","origin":"http://127.0.0.1:%d"%httpd.server_port,
                          "cases":[{"id":"parcel-status","method":"GET","path":"/parcel/status","status":200,"json":{"parcel":"SYNTHETIC","state":"in_transit"}}]}
                f.collect("api",f.scope("agenthq.qa.api-run/1",contract=contract),"api-example",allow_execute=True)
            finally:httpd.shutdown();t.join()
        os.environ["AGENTHQ_DB"]=str(f.root/"db")
        with ThreadingHTTPServer(("127.0.0.1",0),server.Handler) as httpd:
            t=threading.Thread(target=httpd.serve_forever,daemon=True);t.start()
            print(json.dumps({"url":"http://127.0.0.1:%d/review/%d"%(httpd.server_port,f.aid),"head":f.sha}),flush=True)
            sys.stdin.readline();httpd.shutdown();t.join()
    finally:f.doCleanups()
