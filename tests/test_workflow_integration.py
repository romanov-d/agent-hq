"""Actual demo + server workflow read boundary + selfhost restored-copy review fencing.

All inputs synthetic/local. No browser listener, model, install or workflow execution.
"""
from contextlib import closing
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest

from agenthq import core, selfhost_backup, server, workflow_builder as workflow
from demo import ecosystem_demo


@unittest.skipUnless(shutil.which('git') and os.name=='posix','synthetic Git worktrees required')
class WorkflowIntegration(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(prefix='agenthq-workflow-integrated-')
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.workspace=self.root/'ecosystem'
        self.db=ecosystem_demo.build(self.workspace)
        self.conn=core.connect(str(self.db))
        self.addCleanup(self.conn.close)
        self.projects={Path(r['path']).name:dict(r) for r in self.conn.execute('SELECT id,path,scope_token FROM projects')}
        self.assertEqual(set(self.projects),{'api','web'})

    def request(self,action,key='api',**args):
        p=self.projects[key]
        return dict(action=action,project_id=p['id'],project_token=p['scope_token'],**args)

    def call(self,action,key='api',**args):
        value=server._apply_action(self.conn,self.request(action,key,**args))
        self.assert_private(value)
        return value

    def assert_private(self,value):
        serialized=json.dumps(value,ensure_ascii=False,sort_keys=True)
        for p in self.projects.values():
            self.assertNotIn(p['scope_token'],serialized)
        self.assertNotIn(str(self.workspace),serialized)
        self.assertNotIn('"scope_token":',serialized)
        self.assertNotIn('"project_token":',serialized)

    @staticmethod
    def db_digest(conn):
        result=hashlib.sha256()
        for line in conn.iterdump():
            result.update(line.encode());result.update(b'\n')
        return result.hexdigest()

    def git_state(self):
        roots=[Path(p['path']) for p in self.projects.values()]
        roots.extend(Path(r[0]) for r in self.conn.execute('SELECT worktree FROM mission_attempts WHERE worktree<>""'))
        return {str(repo):(ecosystem_demo._git(repo,'rev-parse','HEAD'),
                           ecosystem_demo._git(repo,'status','--porcelain','--ignored','--untracked-files=all'),
                           ecosystem_demo._git(repo,'show-ref')) for repo in roots}

    def pinned_draft(self,market):
        doc=deepcopy(market['native_templates'][0])
        doc['packages']=[market['extensions'][0]['pin'],market['community'][0]['pin']]
        return doc

    def test_server_read_review_no_mutation_and_actual_backup_restore(self):
        initial=self.db_digest(self.conn)
        initial_changes=self.conn.total_changes
        git_before=self.git_state()
        api,web=self.projects['api'],self.projects['web']
        market=self.call('workflow_marketplace')
        self.assertEqual(market['project_id'],api['id'])
        self.assertEqual(market['mode'],'local-metadata-only')
        self.assertFalse(market['execution_authorized'])
        self.assertEqual(len(market['native_templates']),2)
        self.assertEqual(len(market['extensions']),1)
        self.assertEqual(len(market['community']),1)
        ext=market['extensions'][0];pkg=market['community'][0]
        self.assertEqual(ext['id'],'example/review-tools')
        self.assertEqual(pkg['id'],'skill:example/evidence-review')
        self.assertTrue(ext['eligible'])
        self.assertTrue(pkg['eligible'])
        self.assertFalse(ext['bundle_verified_now'])
        self.assertFalse(ext['execution_authorized'])
        self.assertFalse(pkg['execution_authorized'])
        empty=self.call('workflow_marketplace','web')
        self.assertEqual((empty['extensions'],empty['community']),([],[]))

        draft=self.pinned_draft(market)
        native=deepcopy(market['native_templates'][1])
        reviewed=self.call('workflow_review',workflow=draft)
        native_review=self.call('workflow_review',workflow=native)
        for plan in (reviewed,native_review):
            self.assertFalse(plan['saved'])
            self.assertFalse(plan['executed'])
            self.assertFalse(plan['execution_authorized'])
            self.assertEqual(plan['expected_revision'],0)
            self.assertRegex(plan['review_digest'],r'^[a-f0-9]{64}$')
        self.assertEqual(reviewed['topological_order'],['inspect','review','handoff'])
        self.assertEqual(reviewed['declared_capabilities'],['metadata:read'])
        self.assertEqual(len(reviewed['workflow']['packages']),2)
        self.assertIsNone(self.conn.execute('SELECT 1 FROM meta WHERE key=?',(workflow.MARKER,)).fetchone())
        self.assertIsNone(self.conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(workflow.TABLE,)).fetchone())

        good=self.request('workflow_review',workflow=draft)
        invalid=[
            self.request('workflow_approve',workflow=draft,reviewed_digest=reviewed['review_digest'],allow_owner=True),
            self.request('workflow_execute',workflow=draft),
            dict(good,approve=True),
            dict(good,reviewed_digest=reviewed['review_digest']),
            dict(good,project_token=web['scope_token']),
            self.request('workflow_review','web',workflow=draft),  # correct foreign scope, wrong package pins
            self.request('workflow_marketplace',workflow=draft),
            self.request('workflow_marketplace','web',approve=True),
        ]
        for change in (lambda d:d.update(script='synthetic forbidden command'),
                       lambda d:d['nodes'][0].update(kind='shell.exec'),
                       lambda d:d['nodes'][0].update(params={'command':'synthetic'}),
                       lambda d:d['edges'].append({'from':'handoff','to':'inspect'})):
            broken=deepcopy(draft);change(broken)
            invalid.append(self.request('workflow_review',workflow=broken))
        for req in invalid:
            with self.subTest(action=req['action']):
                with self.assertRaises(ValueError):
                    server._apply_action(self.conn,req)
        # Repeated real reads, invalid approvals and scope guesses did not write.
        self.assertEqual(self.db_digest(self.conn),initial)
        self.assertEqual(self.conn.total_changes,initial_changes)
        self.assertFalse(self.conn.in_transaction)
        self.assertEqual(self.git_state(),git_before)

        # Only the explicit trusted local function may record a reviewed draft.
        for doc,plan in ((draft,reviewed),(native,native_review)):
            with self.assertRaises(ValueError):
                workflow.approve_workflow(self.conn,api['id'],api['scope_token'],doc,
                                           reviewed_digest=plan['review_digest'],expected_revision=0,allow_owner=False)
            recorded=workflow.approve_workflow(self.conn,api['id'],api['scope_token'],doc,
                                                reviewed_digest=plan['review_digest'],expected_revision=0,allow_owner=True)
            self.assertEqual((recorded['state'],recorded['revision']),('reviewed',1))
            self.assertTrue(recorded['saved'])
            self.assertFalse(recorded['executed'])
            self.assertFalse(recorded['execution_authorized'])
        status={doc['name']:workflow.status(self.conn,api['id'],api['scope_token'],doc['name']) for doc in (draft,native)}
        for record in status.values():
            self.assertEqual(record['state'],'reviewed')
            self.assertFalse(record['execution_authorized'])
        old_native_review=self.call('workflow_review',workflow=native)
        old_pinned_review=self.call('workflow_review',workflow=draft)
        self.assertEqual(old_native_review['expected_revision'],1)
        self.assertEqual(old_pinned_review['expected_revision'],1)
        source_rows=[tuple(row) for row in self.conn.execute('SELECT * FROM workflow_builder_reviews ORDER BY name')]
        self.assertEqual(len(source_rows),2)
        before_restore=self.db_digest(self.conn)
        before_restore_changes=self.conn.total_changes

        bundle=self.root/'backup';destination=self.root/'restored'
        archive=selfhost_backup.create_backup(self.db,bundle)
        result=selfhost_backup.restore_backup(bundle,destination)
        self.assertEqual(result['restore_state'],'operator-review-required')
        self.assertEqual(result['quarantined_workflow_reviews'],2)
        self.assertEqual(result['quarantined_extension_reviews'],1)
        self.assertEqual(result['quarantined_community_packages'],2)
        self.assertEqual(selfhost_backup.inspect_backup(bundle),archive)
        with closing(core.connect(str(destination/selfhost_backup.DATABASE))) as restored:
            for doc in (draft,native):
                record=workflow.status(restored,api['id'],api['scope_token'],doc['name'])
                self.assertEqual((record['state'],record['revision']),('revoked',2))
                self.assertEqual(record['review_digest'],status[doc['name']]['review_digest'])
                self.assertFalse(record['execution_authorized'])
                self.assertFalse(record['executed'])
            self.assertEqual(restored.execute('SELECT COUNT(*) FROM workflow_builder_reviews').fetchone()[0],2)
            fresh_market=server._apply_action(restored,self.request('workflow_marketplace'))
            self.assert_private(fresh_market)
            self.assertFalse(fresh_market['extensions'][0]['eligible'])
            self.assertFalse(fresh_market['community'][0]['eligible'])
            self.assertEqual(fresh_market['extensions'][0]['state'],'revoked')
            self.assertEqual(fresh_market['community'][0]['state'],'staged')
            self.assertIsNone(fresh_market['extensions'][0]['pin'])
            self.assertIsNone(fresh_market['community'][0]['pin'])
            with self.assertRaises(ValueError):
                server._apply_action(restored,self.request('workflow_review',workflow=draft))
            restored_digest=self.db_digest(restored)
            restored_changes=restored.total_changes
            fresh_native=server._apply_action(restored,self.request('workflow_review',workflow=native))
            self.assert_private(fresh_native)
            self.assertEqual(fresh_native['expected_revision'],2)
            self.assertNotEqual(fresh_native['review_digest'],old_native_review['review_digest'])
            # Even replacing the expected revision with the fresh value cannot
            # turn a review digest bound to the old store into a new approval.
            with self.assertRaisesRegex(workflow.WorkflowError,'workflow_review_changed'):
                workflow.approve_workflow(restored,api['id'],api['scope_token'],native,
                                           reviewed_digest=old_native_review['review_digest'],expected_revision=2,allow_owner=True)
            with self.assertRaises(ValueError):
                workflow.approve_workflow(restored,api['id'],api['scope_token'],draft,
                                           reviewed_digest=old_pinned_review['review_digest'],expected_revision=2,allow_owner=True)
            self.assertEqual(restored_digest,self.db_digest(restored))
            self.assertEqual(restored_changes,restored.total_changes)
            self.assertFalse(restored.in_transaction)
        self.assertEqual(self.db_digest(self.conn),before_restore)
        self.assertEqual(self.conn.total_changes,before_restore_changes)
        self.assertEqual([tuple(row) for row in self.conn.execute('SELECT * FROM workflow_builder_reviews ORDER BY name')],source_rows)
        for doc in (draft,native):
            self.assertEqual(workflow.status(self.conn,api['id'],api['scope_token'],doc['name']),status[doc['name']])
        self.assertEqual(self.git_state(),git_before)


if __name__=='__main__':
    unittest.main()
