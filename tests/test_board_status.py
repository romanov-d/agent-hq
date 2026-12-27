"""Narrow status move API: exact project registration, revision and task."""
from pathlib import Path
import tempfile
import unittest
from agenthq import core,server,workbench

class BoardStatus(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.db=core.connect(str(Path(tmp.name)/'fixture.db'));self.addCleanup(self.db.close)
        for n in ('one','two'):
            with self.db:self.db.execute('INSERT INTO projects(slug,name,path) VALUES(?,?,?)',(n,n,'/fixture/'+n))
        self.token=self.db.execute('SELECT scope_token FROM projects WHERE id=1').fetchone()[0]
        self.t=core.add_task(self.db,'Fixture',1)
        self.i=core.add_task(self.db,'Inbox fixture')
    def task(self,tid=None):return core.get_task(self.db,tid or self.t)
    def payload(self,tid=None):
        row=self.task(tid);return dict(action='board_move',id=row['id'],revision=row['revision'],status='doing',
                                      project_id=row['project_id'],project_token=self.token if row['project_id'] else None)
    def apply(self,p):return server._apply_action(self.db,p)['task']
    def test_exact_scope_revision_and_noop(self):
        initial=self.task();p=self.payload()
        bad=[dict(p,project_token='x'),dict(p,project_id=2),dict(p,project_id=None,project_token=None),dict(p,revision=p['revision']+1)]
        for q in bad:
            with self.assertRaises(workbench.Conflict):self.apply(q)
            self.assertEqual(self.task(),initial)
        no=self.apply(dict(p,status=initial['status']))
        self.assertEqual(no,initial)
        moved=self.apply(p);self.assertEqual(moved['status'],'doing');self.assertIsNotNone(moved['started_at'])
        with self.assertRaises(workbench.Conflict):self.apply(p)
        self.assertEqual(self.task(),moved)
    def test_inbox_and_rebound_project_denials_and_exact_fields(self):
        p=self.payload(self.i);self.assertIsNone(p['project_id'])
        with self.assertRaises(ValueError):self.apply(dict(p,project_token=self.token))
        self.assertEqual(self.apply(p)['status'],'doing')
        p=self.payload()
        with self.assertRaises(ValueError):self.apply(dict(p,title='unrelated'))
        # Simulated imported stale registration at unchanged task revision.
        with self.db:self.db.execute("UPDATE projects SET path='/fixture/new' WHERE id=1")
        with self.assertRaises(workbench.Conflict):self.apply(p)
        self.assertEqual(self.task()['status'],'todo')
    def test_deleted_task_conflict(self):
        p=self.payload()
        with self.db:self.db.execute('DELETE FROM tasks WHERE id=?',(self.t,))
        with self.assertRaisesRegex(workbench.Conflict,'Task no longer exists'):self.apply(p)
