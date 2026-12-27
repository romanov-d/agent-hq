"""Project display preferences are scoped, persisted, and revision-fenced."""
from contextlib import closing
import tempfile
import threading
import unittest
from pathlib import Path

from agenthq import core, project_identity as pi, server


class ProjectIdentityTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db=Path(temp.name)/"workspace.sqlite"
        self.conn=core.connect(str(self.db))
        self.addCleanup(self.conn.close)
        self.a=self.conn.execute("INSERT INTO projects(slug,name) VALUES('a','Alpha')").lastrowid
        self.b=self.conn.execute("INSERT INTO projects(slug,name) VALUES('b','Bravo')").lastrowid
        self.conn.commit()
        self.token=self.conn.execute("SELECT scope_token FROM projects WHERE id=?",(self.a,)).fetchone()[0]
        self.other=self.conn.execute("SELECT scope_token FROM projects WHERE id=?",(self.b,)).fetchone()[0]

    def request(self,**fields):
        return {"action":"project_visual_set","project_id":self.a,"project_token":self.token,
                "icon":"robot","color":"teal","expected_revision":0,**fields}

    def snapshot(self,conn=None):
        conn=conn or self.conn
        projects=core.state(conn)["projects"]
        pi.decorate(conn,projects)
        return {p["id"]:p["visual_identity"] for p in projects}

    def test_restart_isolation_and_rebind(self):
        self.assertEqual(self.snapshot()[self.a],pi.DEFAULT)
        result=server._apply_action(self.conn,self.request())
        self.assertEqual(result["visual_identity"]["revision"],1)
        with closing(core.connect(str(self.db))) as fresh:
            self.assertEqual(self.snapshot(fresh)[self.a]["icon"],"robot")
            self.assertEqual(self.snapshot(fresh)[self.a]["color"],"teal")
            self.assertEqual(self.snapshot(fresh)[self.b],pi.DEFAULT)
            self.assertNotIn(self.token,str(result))
        self.conn.execute("UPDATE projects SET path=? WHERE id=?",("/synthetic/replacement",self.a))
        self.conn.commit()
        rebound=self.conn.execute("SELECT scope_token FROM projects WHERE id=?",(self.a,)).fetchone()[0]
        self.assertNotEqual(self.token,rebound)
        self.assertEqual(self.snapshot()[self.a],pi.DEFAULT)
        with self.assertRaises(ValueError):server._apply_action(self.conn,self.request(expected_revision=1))
        result=server._apply_action(self.conn,self.request(project_token=rebound,icon="target",color="green"))
        self.assertEqual(result["visual_identity"]["revision"],1)

    def test_invalid_scope_enum_fields_and_stale_revision(self):
        server._apply_action(self.conn,self.request())
        for bad in [dict(icon="unknown"),dict(color="#abc"),dict(icon=[]),dict(project_token=self.other),
                    dict(project_id=self.b),dict(expected_revision=True),dict(expected_revision=0),dict(path="unexpected")]:
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                server._apply_action(self.conn,self.request(**bad))
        self.assertEqual(self.snapshot()[self.a]["revision"],1)
        self.assertEqual(self.snapshot()[self.b],pi.DEFAULT)

    def test_concurrent_revision_winner_and_reset(self):
        barrier=threading.Barrier(2);results=[]
        def update(color):
            with closing(core.connect(str(self.db))) as conn:
                barrier.wait()
                try:server._apply_action(conn,self.request(color=color));results.append("saved")
                except ValueError:results.append("conflict")
        threads=[threading.Thread(target=update,args=(color,)) for color in ("blue","violet")]
        for thread in threads:thread.start()
        for thread in threads:thread.join()
        self.assertEqual(sorted(results),["conflict","saved"])
        result=server._apply_action(self.conn,self.request(icon="folder",color="neutral",expected_revision=1))
        self.assertEqual(result["visual_identity"],dict(pi.DEFAULT,revision=2))
