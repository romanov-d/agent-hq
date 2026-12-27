"""Exact committed snapshot and actual bounded loopback, no provider or shell."""
from http.client import HTTPConnection
from pathlib import Path
from queue import Queue
import io
import os
import pty
import re
import select
import subprocess
import sys
import shutil
import socket
import threading
import time
import unittest
from unittest import mock
from urllib.parse import urlsplit

from agenthq import terminal_preview as p
from test_artifact_workbench import RepoFixture, png_fixture


class Preview(RepoFixture):
    def setUp(self):
        super().setUp()
        self.html='<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Fixture</title><link rel="stylesheet" href="style.css"></head><body><main><h1>Committed &amp; safe</h1><img src="image.png" alt="Fixture"></main></body></html>'
        self.write("ui/index.html",self.html)
        self.write("ui/style.css","h1{color:rgb(1,2,3)}")
        self.write("ui/image.png",png_fixture())
        self.write("ui/secret.css","synthetic excluded")
        self.write("ui/unsafe.html","<html><body><script>alert(1)</script></body></html>")
        self.write("ui/foreign.html",'<html><body><img src="https://example.invalid/x.png" alt=""></body></html>')
        self.write("ui/nav.html",'<html><head><meta http-equiv="refresh" content="0; url=https://example.invalid"></head></html>')
        self.write("ui/credentials.html",'<html><body>api_key="synthetic-test-value-not-a-real-key"</body></html>')
        (self.repo/"ui"/"alias.css").symlink_to(self.repo/"ui"/"style.css")
        self.sha=self.commit()
        self.files=["ui/index.html","ui/style.css","ui/image.png"]

    def prepare(self,**kw):
        return p.prepare(self.conn,kw.get("pid",self.pid),kw.get("token",self.scope),
                         kw.get("commit",self.sha),kw.get("entry","ui/index.html"),kw.get("files",self.files))

    def test_scope_commit_and_working_tree_independence(self):
        self.write("ui/index.html","<html>working tree replacement</html>")
        data,revision,guard=self.prepare()
        self.assertTrue(guard())
        self.assertEqual(revision["commit"],self.sha)
        self.assertIn(b"Committed &amp; safe",data["ui/index.html"][1])
        self.assertNotIn(b"replacement",data["ui/index.html"][1])
        self.assertEqual(set(data),set(self.files))
        self.conn.execute("UPDATE projects SET scope_token='changed' WHERE id=?",(self.pid,));self.conn.commit()
        self.assertFalse(guard())
        with self.assertRaises(ValueError):self.prepare()

    def test_reject_unsafe_snapshots(self):
        for entry in ("ui/unsafe.html","ui/foreign.html","ui/nav.html","ui/credentials.html"):
            with self.subTest(entry=entry),self.assertRaises(ValueError):
                self.prepare(entry=entry,files=[entry])
        for invalid in ("../out.css","ui/secret.css","ui/alias.css","ui/undeclared.css"):
            with self.subTest(invalid=invalid),self.assertRaises(ValueError):
                self.prepare(files=self.files+[invalid])
        with self.assertRaises(ValueError):self.prepare(files=["ui/index.html"])
        with self.assertRaises(ValueError):self.prepare(token=self.other_scope)
        with self.assertRaises(ValueError):self.prepare(commit="0"*40)

    def test_real_loopback_snapshot_and_scope_revocation(self):
        data,_,_=self.prepare()
        messages=Queue();active=threading.Event();active.set()
        def run():
            messages.put(p.serve(data,"ui/index.html",active.is_set,5,messages.put))
        worker=threading.Thread(target=run);worker.start()
        self.addCleanup(worker.join,6)
        self.addCleanup(active.clear)
        url=urlsplit(messages.get(timeout=2))
        def request(path,method="GET",host=None):
            conn=HTTPConnection("127.0.0.1",url.port,timeout=2)
            try:
                conn.request(method,path,headers={"Host":host or f"127.0.0.1:{url.port}"})
                r=conn.getresponse()
                return r.status,r.read(),dict(r.getheaders())
            finally:conn.close()
        status,body,headers=request(url.path)
        self.assertEqual(status,200)
        self.assertIn(b"Committed &amp; safe",body)
        self.assertIn("script-src 'none'",headers["Content-Security-Policy"])
        self.assertEqual(headers["Cache-Control"],"no-store")
        css=url.path.rsplit("/",1)[0]+"/style.css"
        self.assertEqual(request(css)[:2],(200,b"h1{color:rgb(1,2,3)}"))
        self.assertEqual(request(css,method="HEAD")[:2],(200,b""))
        for wrong in ("/ui/index.html",url.path+"?ignored",css.replace("style.css","secret.css"),css.replace("style.css","%2e%2e/index.html")):
            self.assertEqual(request(wrong)[0],404)
        self.assertEqual(request(url.path,host="wrong.invalid")[0],403)
        active.clear();worker.join(2)
        self.assertFalse(worker.is_alive());self.assertEqual(messages.get(timeout=2),"scope_changed")
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1",url.port),timeout=1)

    def test_slow_client_cannot_extend_absolute_foreground_lifetime(self):
        messages=Queue();start=time.monotonic()
        worker=threading.Thread(target=lambda:messages.put(p.serve({"index.html":("text/html",b"sample")},"index.html",lambda:True,1,messages.put)))
        worker.start();self.addCleanup(worker.join,3)
        url=urlsplit(messages.get(timeout=2))
        with socket.create_connection(("127.0.0.1",url.port),timeout=1) as conn:
            conn.sendall(b"GET ")
            worker.join(2)
            self.assertFalse(worker.is_alive())
        self.assertLess(time.monotonic()-start,2.5)
        self.assertEqual(messages.get(timeout=1),"expired")

    @unittest.skipUnless(os.environ.get("AGENTHQ_TEST_QA_BROWSER") and os.environ.get("PLAYWRIGHT_MODULE"),"explicit local browser opt-in")
    def test_real_browser_renders_committed_css_without_external_requests(self):
        from agenthq import qa_browser
        data,_,_=self.prepare()
        messages=Queue();active=threading.Event();active.set()
        worker=threading.Thread(target=lambda:messages.put(p.serve(data,"ui/index.html",active.is_set,30,messages.put)))
        worker.start();self.addCleanup(worker.join,31);self.addCleanup(active.clear)
        url=messages.get(timeout=2)
        script=self.root/"preview-test.cjs"
        script.write_text("""const { chromium,webkit }=require(process.env.PLAYWRIGHT_MODULE);
const assert=require('node:assert/strict');
(async()=>{for(const runtime of [chromium,webkit]){
  const b=await runtime.launch({headless:true,timeout:8000});
  try {
    const c=await b.newContext({serviceWorkers:'block'});
    const attempted=[];
    await c.route('**/*',route=>{
      if (new URL(route.request().url()).origin!==new URL(process.argv[2]).origin){attempted.push(route.request().url());return route.abort();}
      return route.continue();
    });
    const page=await c.newPage();
    await page.goto(process.argv[2],{timeout:8000});
    assert.equal(await page.locator('h1').textContent(),'Committed & safe');
    assert.equal(await page.locator('h1').evaluate(h=>getComputedStyle(h).color),'rgb(1, 2, 3)');
    assert.equal(attempted.length,0);
  } finally{await b.close();}
}})().catch(e=>{console.error(e);process.exitCode=1;});
""")
        env={k:os.environ[k] for k in qa_browser.ENV if k in os.environ}
        node=shutil.which("node")
        self.assertTrue(node)
        try:self.assertEqual(qa_browser.execute([node,str(script),url],env,self.root),0)
        finally:active.clear();worker.join(2)

    def test_real_local_terminal_cli_expires_naturally(self):
        argv=[sys.executable,"-m","agenthq.terminal_preview","--db",str(self.db),"--project-id",str(self.pid),
              "--project-token",self.scope,"--commit",self.sha,"--entry","ui/index.html","--seconds","3","--allow-local-preview"]
        for file in self.files:argv.extend(["--file",file])
        master,slave=pty.openpty()
        try:
            env={k:os.environ[k] for k in ("PATH","HOME","TMPDIR","LANG") if k in os.environ}
            env["PYTHONDONTWRITEBYTECODE"]="1"
            proc=subprocess.Popen(argv,stdin=slave,stdout=slave,stderr=slave,env=env,
                                  cwd=Path(p.__file__).resolve().parents[1],start_new_session=True)
        finally:os.close(slave)
        try:
            end=time.monotonic()+20;output=b"";match=None
            while time.monotonic()<end:
                if not select.select([master],[],[],.2)[0]:continue
                try:raw=os.read(master,4096)
                except OSError:break
                if not raw:break
                output+=raw
                match=re.search(rb"http://127\.0\.0\.1:[0-9]+/[A-Za-z0-9_-]+/ui/index\.html",output)
                if match:break
            self.assertIsNotNone(match,output[-2048:])
            url=urlsplit(match[0].decode("ascii"))
            conn=HTTPConnection("127.0.0.1",url.port,timeout=2)
            try:
                conn.request("GET",url.path);response=conn.getresponse()
                self.assertEqual(response.status,200)
                self.assertIn(b"Committed &amp; safe",response.read())
            finally:conn.close()
            # Finite command: no signal-assisted termination or group kill.
            self.assertEqual(proc.wait(timeout=6),0)
            with self.assertRaises(OSError):socket.create_connection(("127.0.0.1",url.port),timeout=.5)
        finally:
            os.close(master)
            proc.wait(timeout=20)

    def test_no_noninteractive_cli_or_implicit_approval(self):
        args=["--db",str(self.db),"--project-id",str(self.pid),"--project-token",self.scope,"--commit",self.sha,"--entry","ui/index.html","--file","ui/index.html","--allow-local-preview"]
        with mock.patch.object(p.sys,"stdin",io.StringIO()),mock.patch.object(p.sys,"stderr",io.StringIO()),mock.patch.object(p,"prepare") as prepare:
            self.assertEqual(p.main(args),2);prepare.assert_not_called()
