"""Cross-project task linkage is fenced through UI/API and legacy CLI mutations."""
from contextlib import closing
from pathlib import Path
import tempfile
import unittest

from agenthq import core, server, workbench


class TaskBoundary(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db=core.connect(str(Path(tmp.name)/"db.sqlite"))
        self.addCleanup(self.db.close)
        self.a=self.db.execute("INSERT INTO projects(slug,name) VALUES ('a','A')").lastrowid
        self.b=self.db.execute("INSERT INTO projects(slug,name) VALUES ('b','B')").lastrowid
        self.db.commit()
        self.p=core.add_task(self.db,"Parent",self.a)
        self.c=core.add_task(self.db,"Child",self.a,parent_id=self.p)
        self.g=core.add_task(self.db,"Grandchild",self.a,parent_id=self.c)
        self.q=core.add_task(self.db,"Independent",self.b)

    def rejected(self, tid, pattern, **changes):
        before=core.get_task(self.db,tid)
        with self.assertRaisesRegex(ValueError,pattern):
            core.set_task(self.db,tid,**changes)
        self.assertEqual(core.get_task(self.db,tid),before)
        self.assertFalse(self.db.in_transaction)

    def test_move_parent_child_inbox_and_cycle(self):
        self.rejected(self.p,"subtasks",project_id=self.b)
        self.rejected(self.c,"another project",project_id=self.b)
        self.rejected(self.g,"another project",parent_id=self.q)
        self.rejected(self.g,"another project",project_id=None)
        self.rejected(self.p,"cycle",parent_id=self.g)
        self.rejected(self.c,"cycle",parent_id=self.c)
        self.rejected(self.p,"does not exist",parent_id=999)
        self.rejected(self.q,"does not exist",project_id=999)
        self.assertEqual(core.set_task(self.db,self.g,parent_id=None,project_id=self.b)["project_id"],self.b)
        self.assertEqual(core.set_task(self.db,self.g,parent_id=self.q)["parent_id"],self.q)
        self.assertEqual(core.set_task(self.db,self.g,status="done")["status"],"done")

    def test_board_edit_preserves_cas_and_rollback(self):
        prior=core.get_task(self.db,self.c)
        with self.assertRaisesRegex(ValueError,"Parent belongs"):
            server._apply_action(self.db,{"action":"board_edit","id":self.c,
                                          "revision":prior["revision"],"status":"done","project_id":str(self.b),
                                         "source_project_token":self.db.execute("SELECT scope_token FROM projects WHERE id=?",(self.a,)).fetchone()[0],
                                         "target_project_token":self.db.execute("SELECT scope_token FROM projects WHERE id=?",(self.b,)).fetchone()[0]})
        self.assertEqual(core.get_task(self.db,self.c),prior)
        updated=server._apply_action(self.db,{"action":"board_edit","id":self.c,
                                              "revision":prior["revision"],"title":"Changed"})["task"]
        self.assertGreater(updated["revision"],prior["revision"])
        with self.assertRaises(workbench.Conflict):
            server._apply_action(self.db,{"action":"board_edit","id":self.c,
                                          "revision":prior["revision"],"title":"Stale"})
        self.assertEqual(core.get_task(self.db,self.c),updated)
        self.rejected(self.c,"status must",title="partial write",status="nonexistent")

    def test_journal_stays_in_recorded_project(self):
        core.log(self.db,"Example note",project_id=self.b,task_id=self.q)
        self.rejected(self.q,"journal history",project_id=self.a)
        self.assertEqual(self.db.execute("SELECT project_id FROM entries WHERE task_id=?",(self.q,)).fetchone()[0],self.b)
