"""Private synthetic fixture for review_browser.cjs; no user DB is opened."""
import json
import os
from pathlib import Path
import sys
import threading
from http.server import ThreadingHTTPServer
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from agenthq import review_packet, server
from test_review_packet import Review

if __name__=="__main__":
    f=Review();f.setUp()
    try:
        f.init(kinds=["visual","security"]);f.verify()
        os.environ["AGENTHQ_DB"] = str(f.root/"db")
        with ThreadingHTTPServer(("127.0.0.1",0),server.Handler) as httpd:
            t=threading.Thread(target=httpd.serve_forever,daemon=True);t.start()
            print(json.dumps({"url":"http://127.0.0.1:%d/review/%d"%(httpd.server_port,f.aid),"head":f.sha}),flush=True)
            sys.stdin.readline();httpd.shutdown();t.join()
    finally:
        f.doCleanups()
