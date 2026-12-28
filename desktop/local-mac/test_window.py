#!/usr/bin/env python3
"""Local-only package contracts and a real macOS Finder/LaunchServices smoke. No live HQ."""
import json, os, plistlib, subprocess, sys, tempfile, threading, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import build

class Checks(unittest.TestCase):
    def test_installed_jobs_semantics(self):
        app=Path.cwd()/"example"/"Agent HQ.app"
        j=plistlib.loads(plistlib.dumps(build.login_job(app)))
        self.assertEqual(j["ProgramArguments"],[str(app/"Contents/MacOS/AgentHQWindow")])
        self.assertEqual(j["LimitLoadToSessionType"],"Aqua")
        self.assertTrue(j["RunAtLoad"]); self.assertEqual(j["KeepAlive"], {"SuccessfulExit":False})
        self.assertGreaterEqual(j["ThrottleInterval"],10)
    def test_bundle_is_local_not_marketed_as_signed(self):
        i=build.bundle_info(8123)
        self.assertEqual(i["CFBundlePackageType"],"APPL")
        self.assertEqual(i["CFBundleIconFile"],"AppIcon")
        self.assertNotEqual(i["CFBundleIdentifier"],build.bundle_info(8123,True)["CFBundleIdentifier"])
        self.assertNotIn("NSAllowsArbitraryLoads", i["NSAppTransportSecurity"])
        self.assertEqual(i["HQDefaultPort"],8123)
    def test_client_contract(self):
        s=(build.HERE/"Window.swift").read_text()
        self.assertNotIn("let hqPort = 7788", s)
        self.assertIn("HQDefaultPort",s)
        self.assertIn("AGENTHQ_PORT",s)
        self.assertIn('UserDefaults.standard.object(forKey: "HQPort")',s)
        for word in ("Process()", "launchPath =", "SQLite", "loadFileURL("):
            self.assertNotIn(word,s)
        for word in ("WKWebView(", "api/health", 'u.host == "127.0.0.1"', "u.port == hqPort",
                "CFBooleanGetTypeID", "webViewWebContentProcessDidTerminate", ".linkActivated",
                "runJavaScriptConfirmPanel", "runOpenPanelWith", "completionHandler(nil)", "WKDownloadDelegate", "NSSavePanel"):
            self.assertIn(word,s)
    def test_port_validation(self):
        for p in (8123,"8123", 49152, 65535):
            self.assertEqual(build.validate_port(p),int(p))
        for p in (0,-1,65536,True,False,"invalid",3.14,"127.0.0.1:8123"," 8123"):
            with self.assertRaises(ValueError):build.validate_port(p)
        self.assertTrue(1024<=build.repo_default_port()<=65535)
    @unittest.skipUnless(sys.platform == "darwin","requires macOS WindowServer, Swift, AppKit, WebKit and LaunchServices")
    def test_app_from_finder(self):
        log=[]; seen=threading.Event()
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*a): pass
            def do_GET(self):
                log.append((self.path, self.headers.get("User-Agent","")))
                count=sum(p=="/api/health" for p,_ in log)
                if self.path=="/api/health":
                    # First health response is the wrong app. A viewer must not open it.
                    body=json.dumps({"service":"other" if count==1 else "agent-hq","protocol":1}).encode(); kind="application/json"
                elif self.path=="/":
                    body=b"<title>HQ fixture</title><script>window.addEventListener('load',()=>fetch('/rendered'))</script>";kind="text/html"
                elif self.path=="/rendered":
                    seen.set();body=b"ok";kind="text/plain"
                else:
                    self.send_error(404); return
                self.send_response(200);self.send_header("Content-Type",kind);self.send_header("Content-Length",str(len(body)))
                self.end_headers();self.wfile.write(body)
        with tempfile.TemporaryDirectory() as d, ThreadingHTTPServer(("127.0.0.1",0),Handler) as http:
            thread=threading.Thread(target=http.serve_forever,daemon=True);thread.start()
            try:
                app=Path(d)/"Agent HQ Native Smoke.app"
                build.build(app, build.HERE.parent/"icon.png", http.server_port, smoke=True)
                subprocess.run(["open","-n","-W",str(app)],check=True,timeout=45)
                self.assertTrue(seen.is_set(),"real WebKit must load the fixture and execute its JavaScript")
                first=next(i for i,(p,_) in enumerate(log) if p=="/")
                self.assertGreaterEqual(sum(p=="/api/health" for p,_ in log[:first]),2)
                self.assertTrue(any("AppleWebKit" in agent for p,agent in log if p=="/rendered"))
            finally: http.shutdown(); thread.join(3)

if __name__=="__main__": unittest.main(verbosity=2)
