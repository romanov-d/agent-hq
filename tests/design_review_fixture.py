"""Fresh real local ledger, review gates and provider records for design browser tests."""
import json
import os
from pathlib import Path
import sys
import threading
from http.server import ThreadingHTTPServer
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from agenthq import core,issue_bridge,server,workbench
from test_collab import Review

if __name__=="__main__":
    f=Review();f.setUp()
    try:
        f.init()
        base=f.git(f.repo,"rev-parse","HEAD")
        # Use the exact mission base, not mutable HEAD.
        from agenthq import mission
        base=mission.get_mission(f.conn,f.mid)["base_sha"]
        old=f.aid;head=f.sha
        with f.conn:
            f.conn.execute("UPDATE projects SET name='Studio fixture' WHERE id=?",(f.pid,))
            for index,(provider,group,closed) in enumerate((
                    ("codex","Launch QA",False),("codex","Launch QA",True),("local-cli","Design review",True)),1):
                rid=f.conn.execute("""INSERT INTO sessions(project_id,session_id,cwd,started_at,ended_at,provider)
                    VALUES(?,?,'/synthetic/private',?,?,?)""",(f.pid,"fixture-session-"+str(index),
                        "2026-12-24 10:0%d:00"%index,"2026-12-24 10:30:00" if closed else None,provider)).lastrowid
                f.conn.execute("UPDATE sessions SET workstream=? WHERE id=?",(group,rid))
        item=issue_bridge.normalize("github","synthetic/repo",7,"issue",{"number":7,"title":"Inspect fixture access guard","body":"Synthetic staged description","state":"open"})
        issue_bridge.stage(f.conn,f.pid,f.token,"fixture",item,True)
        issue_bridge.ci_event(f.conn,f.pid,f.token,"github","fixture-ci",head,"passed",True)
        # Second project to verify project selection and lost context prevention.
        another=f.root/"AnotherWorkspace";another.mkdir()
        core.register(f.conn,str(another))
        os.environ["AGENTHQ_DB"]=str(f.root/"db")
        with ThreadingHTTPServer(("127.0.0.1",0),server.Handler) as httpd:
            t=threading.Thread(target=httpd.serve_forever,daemon=True);t.start()
            print(json.dumps({"url":"http://127.0.0.1:%d"%httpd.server_port,"token":f.token,"pid":f.pid,
                              "attempt":old,"base":base,"head":head}),flush=True)
            sys.stdin.readline();httpd.shutdown();t.join()
    finally:f.doCleanups()
