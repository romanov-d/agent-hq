"""Regression cases for the operational inbox, the board and portable session ledger."""
import concurrent.futures
from contextlib import closing
from pathlib import Path
import tempfile
import threading
import unittest

from agenthq import core, mission, server, workbench


class Workbench(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=str(Path(tmp.name)/'synthetic.sqlite')
        self.db=core.connect(self.path)
        self.addCleanup(self.db.close)
        self.pid=self.db.execute("INSERT INTO projects(slug,name) VALUES('sample','Sample')").lastrowid
        self.db.commit()

    def action(self,act,**kw):
        return server._apply_action(self.db,dict(action=act,**kw))

    def test_exact_checkpoint_and_attempt_invalidate_proof_and_dependency(self):
        checks=[{"argv":["python3","-m","unittest"],"timeout":15}]
        mid=mission.create_mission(self.db,self.pid,'Checkpoint')["id"]
        tid=mission.add_task(self.db,mid,'Proof',checks=checks)["id"]
        mission.add_task(self.db,mid,'Dependent',depends_on=[tid])
        a=mission.claim_next(self.db,mid,'Worker')
        sha='a'*40
        mission.checkpoint(self.db,tid,a["lease_token"],sha,'/tmp/fictitious-tree')
        mission.finish_attempt(self.db,tid,a["lease_token"],"review")
        mission.record_verification(self.db,tid,a["attempt_id"],sha,True,[dict(argv=checks[0]["argv"],exit_code=0)])
        def verified():
            return (server.dashboard_missions(self.db)["tasks"][0]["proof_current"],
                    mission.get_mission(self.db,mid)["verified_count"])
        self.assertEqual(verified(),(True,1))
        # Simulate storage drift; only the checker may write a new passing verdict.
        with self.db:
            self.db.execute("UPDATE mission_attempts SET checkpoint_sha=? WHERE id=?",('b'*40,a['attempt_id']))
        self.assertEqual(verified(),(False,0))
        self.assertIsNone(mission.claim_next(self.db,mid,'Other'))
        with self.db:
            self.db.execute("UPDATE mission_attempts SET checkpoint_sha=? WHERE id=?",(sha,a['attempt_id']))
            self.db.execute("INSERT INTO mission_attempts(task_id,owner,status,created_at) VALUES(?,'other','interrupted',1)",(tid,))
        self.assertEqual(verified(),(False,0))
        self.assertEqual(len(mission.snapshot(self.db)['evidence']),1)

    def test_cas_includes_concurrent_cli_updates_and_tags(self):
        tid=core.add_task(self.db,'Schema audit',project_id=self.pid)
        updated=self.action('board_edit',id=tid,revision=0,tags='qa, p0, qa')['task']
        self.assertEqual(updated['tags'],'qa, p0')
        gate=threading.Barrier(2)
        def edit(owner):
            with closing(core.connect(self.path)) as conn:
                gate.wait(5)
                try:
                    server._apply_action(conn,dict(action='board_edit',id=tid,assignee=owner,revision=updated['revision']))
                    return 'won'
                except workbench.Conflict:
                    return 'lost'
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(pool.map(edit,['A','B']),['won','lost'])
        cached=core.get_task(self.db,tid)
        core.set_task(self.db,tid,priority=0)
        with self.assertRaises(workbench.Conflict):
            self.action('board_edit',id=tid,revision=cached['revision'],due='2027-01-01')
        self.assertIsNone(core.get_task(self.db,tid)['due'])

    def test_ledger_roundtrip_namespaces_distinct_and_no_private_fields(self):
        with self.db:
            rid=self.db.execute("INSERT INTO sessions(project_id,session_id,cwd,started_at,provider) "
                 "VALUES(?,'external-private-id','/private/location','2026-01-01 10:01:02','c-example')",(self.pid,)).lastrowid
        self.action('session_edit',id=rid,workstream='Prototype')
        self.action('session_edit',id=rid,archived=True)
        self.assertFalse(self.action('session_list',query='prototype')['sessions'])
        self.assertEqual(self.action('session_list',query='prototype',archived=True)['total'],1)
        bundle=self.action('session_export',ids=[rid])['bundle']
        self.assertNotIn('private',str(bundle));self.assertNotIn('Sample',str(bundle))
        same=dict(bundle['sessions'][0],provider='d-example')
        bundle['sessions'].append(same)
        self.assertEqual(self.action('session_import',bundle=bundle),{"added":1,"skipped":1})
        self.assertEqual(self.action('session_import',bundle=bundle),{"added":0,"skipped":2})
        with closing(core.connect(self.path)) as after:
            rows=workbench.list_sessions(after,dict(archived=True,query='prototype'))['sessions']
            self.assertEqual({r['provider'] for r in rows},{'c-example','d-example'})
            self.assertEqual({r['imported'] for r in rows},{0,1})
        self.action('session_edit',id=rid,archived=False)
        self.assertEqual(self.action('session_list',query='prototype')['total'],1)

    def test_ledger_search_not_limited_to_first_page_and_atomic_invalid_import(self):
        with self.db:
            self.db.executemany("INSERT INTO sessions(provider,workstream) VALUES('a',?)",
                                [('needle',)]+[('other',)]*220)
        self.assertEqual(self.action('session_list',query='needle')['total'],1)
        self.assertEqual(len(self.action('session_list',page=2)['sessions']),21)
        row=self.action('session_export',ids=[1])['bundle']['sessions'][0]
        bad={"format":workbench.FORMAT,"sessions":[dict(row,provider='b'),dict(row,cwd='/private')]}
        with self.assertRaises(ValueError):
            self.action('session_import',bundle=bad)
        self.assertEqual(self.action('session_list')['total'],221)
