"""Actual local dashboard on a disposable repo with real committed files."""
import json
import os
from pathlib import Path
import sys
from http.server import ThreadingHTTPServer
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from test_artifact_workbench import RepoFixture,png_fixture
from agenthq import server


def main():
    fixture=RepoFixture("runTest")
    fixture.setUp()
    try:
        os.environ["HOME"]=str(fixture.root)
        os.environ["AGENTHQ_DB"]=str(fixture.db)
        fixture.conn.execute("UPDATE projects SET name='Materials fixture' WHERE id=?",(fixture.pid,))
        fixture.conn.commit()
        fixture.write("README.md","# Project brief\nVisible committed text.\n")
        fixture.write("src/demo.py","print('not executed')\n")
        fixture.write("photo.png",png_fixture())
        fixture.write(".env.example","not for preview")
        head=fixture.commit();fixture.conn.close()
        http=ThreadingHTTPServer(("127.0.0.1",0),server.Handler)
        print(json.dumps({"origin":f"http://127.0.0.1:{http.server_port}","head":head}),flush=True)
        try:http.serve_forever()
        finally:http.server_close()
    finally:fixture.doCleanups()


if __name__=="__main__":main()
