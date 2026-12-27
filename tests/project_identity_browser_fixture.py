"""Local dashboard and disposable project registrations; no user repo/DB."""
import json
import os
from pathlib import Path
import sys
import tempfile
from http.server import ThreadingHTTPServer
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from agenthq import core,server


def main():
    with tempfile.TemporaryDirectory(prefix="agenthq-project-identity-") as temp:
        root=Path(temp).resolve();db=root/"workspace.sqlite"
        os.environ["HOME"]=str(root);os.environ["AGENTHQ_DB"]=str(db);os.umask(0o077)
        with core.connect(str(db)) as conn:
            a=conn.execute("INSERT INTO projects(slug,name,summary) VALUES('alpha','Alpha fixture','Synthetic project')").lastrowid
            b=conn.execute("INSERT INTO projects(slug,name,summary) VALUES('bravo','Bravo fixture','Synthetic project')").lastrowid
            conn.commit()
        conn.close()
        http=ThreadingHTTPServer(("127.0.0.1",0),server.Handler)
        print(json.dumps({"origin":f"http://127.0.0.1:{http.server_port}","a":a,"b":b}),flush=True)
        try:http.serve_forever()
        finally:http.server_close()


if __name__=="__main__":main()
