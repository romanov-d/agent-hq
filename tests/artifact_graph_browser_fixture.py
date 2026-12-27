"""Serve the real dashboard backed by a disposable Git repo and SQLite."""
import json
import os
from pathlib import Path
import sys
from http.server import ThreadingHTTPServer

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from test_artifact_workbench import RepoFixture
from agenthq import server


def main():
    fixture=RepoFixture("runTest");fixture.setUp()
    try:
        os.environ["HOME"]=str(fixture.root)
        os.environ["AGENTHQ_DB"]=str(fixture.db)
        fixture.conn.execute("UPDATE projects SET name=? WHERE id=?",("Graph editor fixture",fixture.pid))
        fixture.conn.commit()
        target=fixture.write("flow.mmd","flowchart TD\nA[Start] --> B{Choice}\nB --> C(End)\n")
        fixture.commit();fixture.conn.close()
        http=ThreadingHTTPServer(("127.0.0.1",0),server.Handler)
        print(json.dumps({"origin":f"http://127.0.0.1:{http.server_port}","db":str(fixture.db),"project_id":fixture.pid,
                          "root":str(fixture.root),"path":str(target)}),flush=True)
        try:http.serve_forever()
        finally:http.server_close()
    finally:fixture.doCleanups()


if __name__=="__main__":main()
