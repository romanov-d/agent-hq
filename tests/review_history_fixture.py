"""Explicit synthetic history fixture: independently valid old proof, new checkpoint, another project."""
import json
import os
from pathlib import Path
import sys
import threading
from http.server import ThreadingHTTPServer
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from agenthq import core, mission, server
from test_review_packet import Review

if __name__=="__main__":
    f=Review();f.setUp()
    try:
        f.init();f.verify()
        current,sha,old=f.supersede_fixture()
        other=f.root/"AnotherProject";other.mkdir()
        reg=core.register(f.conn,str(other))
        second=mission.create_mission(f.conn,reg["id"],"Other mission")
        mission.add_task(f.conn,second["id"],"Different project task")
        os.environ["AGENTHQ_DB"] = str(f.root/"db")
        with ThreadingHTTPServer(("127.0.0.1",0),server.Handler) as httpd:
            t=threading.Thread(target=httpd.serve_forever,daemon=True);t.start()
            print(json.dumps({"url":"http://127.0.0.1:%d"%httpd.server_port,"old":f.aid,
                              "new":current,"head":sha,"prior":old,"mission":f.mid,"task":f.tid,
                              "project":f.project["name"]}),flush=True)
            sys.stdin.readline();httpd.shutdown();t.join()
    finally:
        f.doCleanups()
