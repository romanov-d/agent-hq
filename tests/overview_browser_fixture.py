"""Actual dashboard HTTP handler, two disposable modes, cooperative shutdown."""
import os
import sys
import tempfile
import threading
from pathlib import Path
from contextlib import closing

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

with tempfile.TemporaryDirectory(prefix="hq-overview-browser-") as root:
    db=str(Path(root)/"fixture.db")
    os.environ.update(HOME=root,CODEX_HOME=str(Path(root)/"codex"),AGENTHQ_DB=db)
    from agenthq import core,server
    from test_overview_metrics import seed
    with closing(core.connect(db)) as conn:
        mode=sys.argv[1]
        if mode=="sparse":
            project=conn.execute("INSERT INTO projects(slug,name,status) VALUES('overview-sparse','Sparse fixture','active')").lastrowid
            conn.commit()
            core.add_task(conn,"One queued task",project_id=project)
        elif mode=="seeded":
            project=seed(conn)
        else:
            project=None
        # Real SQLite rows: exercise the asymmetric case with a nearly empty
        # work queue and much longer notes, rather than a CSS-only mock.
        if project is not None:
            for i in range(4):
                core.log(conn,("Result fixture %d: " % (i+1))+("A recorded checkpoint and local review. "*6),kind="result",project_id=project)
    with server.ThreadingHTTPServer(("127.0.0.1",0),server.Handler) as http:
        thread=threading.Thread(target=http.serve_forever,daemon=True)
        thread.start()
        try:
            print("http://127.0.0.1:"+str(http.server_address[1]),flush=True)
            sys.stdin.readline()
        finally:
            http.shutdown();thread.join(timeout=5)
