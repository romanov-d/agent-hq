"""Non-executing workspace actions with real SQLite and disposable Git projects."""
import json
import unittest

import test_planner as fixtures
from agenthq import server, workflow_builder, workflow_workspace as workspace


class Workspace(unittest.TestCase):
    def setUp(self):
        f = fixtures.Plans()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.fixture = f
        self.conn = f.conn
        self.scopes = [(f.conn,r['project_id'],r['scope_token']) for r in f.spec['repositories']]
        self.base, self.other = self.scopes

    def test_import_only_previews_and_rejects_malformed_input(self):
        graph = workflow_builder.native_templates()[0]
        request = dict(action='workflow_import_json',project_id=self.base[1],
                       project_token=self.base[2],source=json.dumps(graph))
        changes = self.conn.total_changes
        preview = server._apply_action(self.conn,request)
        self.assertEqual(preview['nodes_executed'],0)
        self.assertEqual(len(preview['steps']),len(graph['nodes']))
        for extra in [dict(source='{'),dict(project_token=self.other[2]),dict(execute=True)]:
            with self.assertRaises(ValueError):
                server._apply_action(self.conn,{**request,**extra})
        self.assertEqual(changes,self.conn.total_changes)

    def test_multi_repository_plan_is_not_silently_adopted(self):
        self.fixture.apply()
        for scope in self.scopes:
            self.assertEqual(workspace.catalog(*scope)['plans'],[])

    def test_review_is_bound_to_disabled_schedule_and_project(self):
        s=self.fixture.spec
        s['repositories']=s['repositories'][:1]
        s['tasks']=s['tasks'][:1]
        s['milestones'][0]['nodes']=['api']
        plan=self.fixture.apply()
        self.assertEqual(workspace.catalog(*self.base)['plans'][0]['id'],plan['id'])
        spec=dict(schema=1,key='morning',plan_id=plan['id'],plan_digest=plan['digest'],
                  cron='*/5 * * * *',start_at=1200,grace_seconds=300,max_attempts=2)
        r=workspace.review_schedule(*self.base,spec,at=1800)
        self.assertFalse(r['saved'])
        for scope,doc in [(self.other,spec),(self.base,{**spec,'key':'changed'})]:
            with self.assertRaises(ValueError):
                workspace.save_schedule(*scope,doc,r['review_digest'])
        saved=workspace.save_schedule(*self.base,spec,r['review_digest'])
        self.assertFalse(saved['enabled'])
        self.assertTrue(workspace.save_schedule(*self.base,spec,r['review_digest'])['replay'])
        self.assertEqual(len(workspace.catalog(*self.base)['schedules']),1)
        self.assertEqual(workspace.catalog(*self.other)['schedules'],[])
        self.assertEqual(workspace.inspect_schedule(*self.base,saved['schedule_id'])['execution'],'none')
        with self.assertRaises(ValueError):
            workspace.inspect_schedule(*self.other,saved['schedule_id'])
