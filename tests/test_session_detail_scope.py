"""Actual scoped session metadata; no provider transcript or account access."""
import tempfile
from pathlib import Path
import unittest
from agenthq import core,workbench


def seed(conn):
    projects=[]
    for name in ("Alpha fixture","Beta fixture"):
        pid=conn.execute("INSERT INTO projects(slug,name) VALUES(?,?)",(name.lower().replace(" ","-"),name)).lastrowid
        projects.append(dict(conn.execute("SELECT id,scope_token FROM projects WHERE id=?",(pid,)).fetchone()))
    a,b=projects
    conn.execute("""INSERT INTO sessions(project_id,session_id,cwd,provider,started_at,ended_at,workstream)
       VALUES(?,'raw-provider-session-fixture','/private-fixture-path','codex','2026-01-01 10:00:00','2026-01-01 10:20:00','Build fixture')""",(a["id"],))
    conn.execute("""INSERT INTO sessions(project_id,provider,started_at,workstream)
       VALUES(?,'opencode','2026-01-01 11:00:00','Beta fixture')""",(b["id"],))
    conn.execute("""INSERT INTO sessions(imported,provider,started_at,workstream)
       VALUES(1,'copilot','2026-01-01 12:00:00','Imported fixture')""")
    conn.commit()
    core.log(conn,"Recorded Alpha result only",kind="result",project_id=a["id"])
    return a,b


class SessionDetailScopeTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name);self.conn=core.connect(str(self.root/"fixture.db"));self.addCleanup(self.conn.close)
        self.a,self.b=seed(self.conn)

    def action(self, act, **kw):
        return workbench.session_action(self.conn,{"action":act,**kw})

    def scope(self,p):
        return {"project":str(p["id"]),"project_token":p["scope_token"]}

    def test_current_scope_no_private_fields_or_other_projects(self):
        out=self.action("session_list",**self.scope(self.a))
        self.assertEqual(out["total"],1)
        self.assertEqual(out["providers"],["codex"])
        r=out["sessions"][0];self.assertEqual(r["project"],"Alpha fixture")
        self.assertEqual(set(r),{"id","provider","record_key","project","started_at","ended_at","workstream","archived","imported"})
        self.assertNotIn("raw-provider-session-fixture",str(out));self.assertNotIn("/private-fixture-path",str(out))
        self.assertEqual(self.action("session_list",**self.scope(self.b))["providers"],["opencode"])

    def test_scoped_edit_export_wrong_project_and_stale_registration(self):
        a,b=[self.action("session_list",**self.scope(p))["sessions"][0]["id"] for p in (self.a,self.b)]
        with self.assertRaises(workbench.Conflict):
            self.action("session_edit",id=b,workstream="Wrong",**self.scope(self.a))
        with self.assertRaises(workbench.Conflict):
            self.action("session_export",ids=[a,b],**self.scope(self.a))
        self.action("session_edit",id=a,workstream="Updated",**self.scope(self.a))
        self.assertEqual(self.action("session_export",ids=[a],**self.scope(self.a))["bundle"]["sessions"][0]["workstream"],"Updated")
        self.conn.execute("UPDATE projects SET path=? WHERE id=?",(str(self.root/"new"),self.a["id"]));self.conn.commit()
        for action,kw in (("session_list",{}),("session_export",{"ids":[a]}),("session_edit",{"id":a,"archived":True})):
            with self.subTest(action=action),self.assertRaises(workbench.Conflict):
                self.action(action,**kw,**self.scope(self.a))
