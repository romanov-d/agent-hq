"""Scoped mission metadata writes, no model or Git process is launched."""
from pathlib import Path
from contextlib import closing
import tempfile
import unittest
from unittest.mock import patch
from agenthq import core, mission, server, workbench


def seed(conn):
    ids=[]
    for slug in ("alpha","beta"):
        row=conn.execute("INSERT INTO projects(slug,name) VALUES (?,?)",(slug,"Fixture "+slug)).lastrowid
        ids.append(row)
    conn.commit()
    return [dict(conn.execute("SELECT id,scope_token FROM projects WHERE id=?",(pid,)).fetchone()) for pid in ids]


class MissionCreationUI(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.root=Path(temp.name);self.conn=core.connect(str(self.root/"state.db"));self.addCleanup(self.conn.close)
        self.alpha,self.beta=seed(self.conn)

    def act(self,data):
        with patch("subprocess.Popen",side_effect=AssertionError("No process launch")),patch("subprocess.run",side_effect=AssertionError("No process launch")):
            return server._apply_action(self.conn,data)

    def create(self,p=None,**kw):
        p=p or self.alpha
        data={"action":"mission_create","project_id":p["id"],"project_token":p["scope_token"],"title":"Test workflow"}
        data.update(kw);return self.act(data)

    def add(self,mid,p=None,**kw):
        p=p or self.alpha
        data={"action":"mission_task_add","project_id":p["id"],"project_token":p["scope_token"],"mission_id":mid,
              "title":"Inspect fixture","body":"Check expected outputs","git_whitespace_check":True}
        data.update(kw);return self.act(data)

    def test_real_metadata_only_scoped_create_and_queue(self):
        m=self.create();self.assertEqual(m["execution"],"not_started")
        t=self.add(m["id"]);self.assertEqual(t["execution"],"not_started")
        self.assertEqual(mission.get_task(self.conn,t["id"])["status"],"queued")
        self.assertEqual(mission.get_task(self.conn,t["id"])["checks"][0]["argv"],["git","diff","--check"])
        data=server.dashboard_missions(self.conn)
        self.assertTrue(data["missions"][0]["editable"])
        self.assertEqual([x["kind"] for x in data["events"]],["mission_created","task_added"])
        self.assertEqual(data["attempts"],[])
        self.assertEqual(data["evidence"],[])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM mission_runtime").fetchone()[0],0)

    def test_wrong_scope_rebind_and_extra_fields_fail_closed(self):
        with self.assertRaises(workbench.Conflict):
            self.create(project_token=self.beta["scope_token"])
        with self.assertRaises(ValueError):self.create(title=" ")
        with self.assertRaises(ValueError):self.create(run=True)
        m=self.create();n=m["id"]
        with self.assertRaises(workbench.Conflict):self.add(n,self.beta)
        with self.assertRaises(ValueError):self.add(n,git_whitespace_check="true")
        with self.assertRaises(ValueError):self.add(n,argv=["bad"])
        self.conn.execute("UPDATE projects SET path=? WHERE id=?",(str(self.root/"new"),self.alpha["id"]));self.conn.commit()
        with self.assertRaises(workbench.Conflict):self.create()
        updated=dict(self.conn.execute("SELECT id,scope_token FROM projects WHERE id=?",(self.alpha["id"],)).fetchone())
        with self.assertRaises(workbench.Conflict):self.add(n,updated)
        self.assertFalse(server.dashboard_missions(self.conn)["missions"][0]["editable"])
        self.assertEqual(self.conn.execute("SELECT count(*) FROM missions").fetchone()[0],1)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM mission_tasks").fetchone()[0],0)
