"""Actual local HTTP dashboard with disposable project registrations only."""
import os,sys,tempfile,threading
from pathlib import Path
from contextlib import closing
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from agenthq import core,server
from test_mission_create_ui import seed
with tempfile.TemporaryDirectory(prefix="hq-mission-create-ui-") as root:
    db=str(Path(root)/"fixture.db");os.environ["AGENTHQ_DB"]=db
    with closing(core.connect(db)) as c:seed(c)
    with server.ThreadingHTTPServer(("127.0.0.1",0),server.Handler) as h:
        t=threading.Thread(target=h.serve_forever,daemon=True);t.start()
        try:
            print("http://127.0.0.1:"+str(h.server_address[1]),flush=True)
            sys.stdin.readline()
        finally:h.shutdown();t.join(timeout=5)
