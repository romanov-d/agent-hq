"""Actual local Agents/Journal, entirely synthetic workspace."""
import os,sys,tempfile,threading
from pathlib import Path
from contextlib import closing
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from agenthq import core,server
from test_session_detail_scope import seed
with tempfile.TemporaryDirectory(prefix="hq-session-detail-ui-") as root:
    db=str(Path(root)/"fixture.db");os.environ["AGENTHQ_DB"]=db
    with closing(core.connect(db)) as c:seed(c)
    with server.ThreadingHTTPServer(("127.0.0.1",0),server.Handler) as h:
        t=threading.Thread(target=h.serve_forever,daemon=True);t.start()
        try:
            print("http://127.0.0.1:"+str(h.server_address[1]),flush=True)
            sys.stdin.readline()
        finally:h.shutdown();t.join(timeout=5)
