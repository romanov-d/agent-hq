"""Drawer transfer must keep both selected project registrations, not just row IDs."""
import tempfile
from pathlib import Path
import unittest

from agenthq import core, server, workbench


class BoardTransfer(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db=core.connect(str(Path(tmp.name)/"synthetic.sqlite"))
        self.addCleanup(self.db.close)
        self.source=self.project("source")
        self.target=self.project("target")
        self.task=core.add_task(self.db,"Example transferable task",self.source)

    def project(self, name):
        with self.db:
            return self.db.execute("INSERT INTO projects(slug,name,path) VALUES(?,?,?)",
                                   (name,name,"/tmp/synthetic-"+name)).lastrowid

    def token(self,pid):
        return self.db.execute("SELECT scope_token FROM projects WHERE id=?",(pid,)).fetchone()[0]

    def move(self, old, target, **tokens):
        return server._apply_action(self.db,{"action":"board_edit","id":self.task,
            "revision":old["revision"],"project_id":target,**tokens})["task"]

    def test_removed_destination_is_not_replaced_by_same_integer_id(self):
        old=core.get_task(self.db,self.task)
        src, stale=self.token(self.source),self.token(self.target)
        core.forget_project(self.db,self.target)
        self.assertEqual(self.project("replacement"),self.target)
        self.assertNotEqual(stale,self.token(self.target))
        # CAS still matches: removal of a different project's row didn't touch this task.
        self.assertEqual(core.get_task(self.db,self.task),old)
        with self.assertRaises(workbench.Conflict):
            self.move(old,self.target,source_project_token=src,target_project_token=stale)
        self.assertEqual(core.get_task(self.db,self.task),old)
        moved=self.move(old,self.target,source_project_token=src,target_project_token=self.token(self.target))
        self.assertEqual(moved["project_id"],self.target)
        self.assertGreater(moved["revision"],old["revision"])

    def test_absent_invalid_and_source_rebound_fail_closed(self):
        old=core.get_task(self.db,self.task)
        src,dest=self.token(self.source),self.token(self.target)
        for kwargs in ({}, {"source_project_token":src},
                       {"target_project_token":dest},
                       {"source_project_token":src,"target_project_token":"wrong"},
                       {"source_project_token":[],"target_project_token":dest},
                       {"source_project_token":src,"target_project_token":1}):
            with self.subTest(kwargs=kwargs), self.assertRaises(workbench.Conflict):
                self.move(old,self.target,**kwargs)
            self.assertEqual(core.get_task(self.db,self.task),old)
        # Ordinary edits now deny path rebind when legacy history is present.
        with self.assertRaises(ValueError):
            core.set_project(self.db,self.source,path="/tmp/synthetic-rebound")
        self.assertEqual(self.token(self.source),src)
        # Simulate an imported/historical SQL rebind only, preserving the
        # existing transfer CAS negative case without loosening the UI guard.
        self.db.execute("UPDATE projects SET path=? WHERE id=?",("/tmp/synthetic-rebound",self.source));self.db.commit()
        self.assertNotEqual(self.token(self.source),src)
        self.assertEqual(core.get_task(self.db,self.task),old)
        with self.assertRaises(workbench.Conflict):
            self.move(old,self.target,source_project_token=src,target_project_token=dest)
        self.assertEqual(core.get_task(self.db,self.task),old)

    def test_inbox_and_alternate_route(self):
        old=core.get_task(self.db,self.task)
        with self.assertRaisesRegex(ValueError,"revision-fenced"):
            server._apply_action(self.db,{"action":"task_set","id":self.task,"project_id":self.target})
        with self.assertRaises(workbench.Conflict):
            self.move(old,None)
        self.assertEqual(core.get_task(self.db,self.task),old)
        inbox=self.move(old,None,source_project_token=self.token(self.source))
        self.assertIsNone(inbox["project_id"])
        moved=self.move(inbox,self.target,target_project_token=self.token(self.target))
        self.assertEqual(moved["project_id"],self.target)
