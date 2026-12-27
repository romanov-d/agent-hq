"""Actual P3 server read dispatch over a disposable offline ecosystem demo.

No HTTP listener/browser, provider invocation, installation or external service.
"""
from pathlib import Path
import hashlib
import json
import os
import shutil
import tempfile
import unittest
from unittest.mock import patch

from agenthq import core, proof_attestation, server
from demo import ecosystem_demo


@unittest.skipUnless(shutil.which('git') and os.name=='posix','synthetic local Git worktrees required')
class P3UIIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp=tempfile.TemporaryDirectory(prefix='agenthq-p3-ui-backend-')
        cls.addClassCleanup(temp.cleanup)
        cls.root=Path(temp.name).resolve()/'ecosystem'
        db=ecosystem_demo.build(cls.root)
        cls.conn=core.connect(str(db))
        cls.addClassCleanup(cls.conn.close)
        cls.projects={}
        for row in cls.conn.execute('SELECT id,name,scope_token,path FROM projects ORDER BY id'):
            cls.projects[Path(row['path']).name]=dict(row)
        if set(cls.projects)!={'api','web'}:
            raise AssertionError('Expected genuine two-project ecosystem fixture')

    def request(self,action,key='api',**args):
        p=self.projects[key]
        return dict(action=action,project_id=p['id'],project_token=p['scope_token'],**args)

    def call(self,action,key='api',**args):
        value=server._apply_action(self.conn,self.request(action,key,**args))
        self.assertEqual(value['project_id'],self.projects[key]['id'])
        self.assertEqual(value['mode'],'local_read_only')
        self.assert_private(value)
        return value

    def assert_private(self,value):
        serialized=json.dumps(value,ensure_ascii=False,sort_keys=True)
        for p in self.projects.values():
            self.assertNotIn(p['scope_token'],serialized)
        self.assertNotIn(str(self.root),serialized)
        self.assertNotIn('"project_token":',serialized)
        self.assertNotIn('"scope_token":',serialized)

    def db_digest(self):
        # Compare actual SQLite logical rows/schema without exposing any values.
        digest=hashlib.sha256()
        for line in self.conn.iterdump():
            digest.update(line.encode());digest.update(b'\n')
        return digest.hexdigest()

    def git_state(self):
        roots=[Path(p['path']) for p in self.projects.values()]
        roots.extend(Path(r[0]) for r in self.conn.execute('SELECT worktree FROM mission_attempts WHERE worktree<>""'))
        return {str(repo):(ecosystem_demo._git(repo,'rev-parse','HEAD'),
                           ecosystem_demo._git(repo,'status','--porcelain','--ignored','--untracked-files=all'),
                           ecosystem_demo._git(repo,'show-ref')) for repo in roots}

    def test_explicit_garden_run(self):
        request = dict(action='p3_run_garden', preset='tight-budget', repetitions=2)
        for invalid in [dict(repetitions=True), dict(repetitions=1), dict(repetitions=6),
                        dict(project_id=1), dict(preset='custom')]:
            with self.assertRaises(ValueError):
                server._apply_action(self.conn, {**request, **invalid})
        result = server._apply_action(self.conn, request)
        self.assertEqual(result['mode'], 'fresh_offline_fixture')
        self.assertEqual(len(result['holdout']), 2)
        self.assertEqual(result['development']['model_calls'], 0)
        self.assertIn('skipped_budget', [c['status'] for c in result['holdout'][0]['variants'][0]['cases']])

    def test_real_scoped_packages_routing_releases_and_interop(self):
        before=self.db_digest()
        changes=self.conn.total_changes
        package=self.call('p3_packages')
        self.assertEqual(len(package['items']),1)
        skill=package['items'][0]
        self.assertEqual(skill['ref'],'skill:example/evidence-review')
        self.assertEqual(skill['id'],'example/evidence-review')
        self.assertEqual((skill['kind'],skill['version'],skill['state']),('skill','1.0.0','reviewed'))
        self.assertTrue(skill['active'])
        self.assertTrue(skill['effective'])
        self.assertFalse(package['publisher_trust_verified'])
        self.assertEqual(skill['execution'],'none')
        self.assertEqual(len(package['extensions']),1)
        extension=package['extensions'][0]
        self.assertEqual(extension['extension_id'],'example/review-tools')
        self.assertEqual(extension['state'],'reviewed')
        self.assertEqual(extension['selected_tools'],['project-counts'])
        self.assertFalse(extension['execution_authorized'])
        self.assertEqual(self.call('p3_packages','web')['items'],[])
        self.assertEqual(self.call('p3_packages','web')['extensions'],[])

        routing=self.call('p3_routing')
        self.assertEqual(len(routing['items']),1)
        policy=routing['items'][0]
        self.assertEqual(policy['role'],'implementer')
        self.assertEqual(policy['candidate_count'],1)
        detail=self.call('p3_routing_detail',policy_digest=policy['policy_digest'])
        self.assertEqual(detail['policy_digest'],policy['policy_digest'])
        self.assertFalse(detail['routing_performed'])
        self.assertEqual(detail['account_authorization'],'unverified')
        self.assertEqual(len(detail['candidates']),1)
        candidate=detail['candidates'][0]
        self.assertEqual(candidate['key'],'reviewed-local')
        self.assertEqual(candidate['cost_state'],'unknown')
        self.assertIsNone(candidate['estimated_cost_usd_micros'])
        self.assertTrue(candidate['requires_unknown_confirmation'])
        self.assertNotIn('options',candidate)
        self.assertNotIn('argv',candidate)
        self.assertNotIn('profile',candidate)  # backend currently allowlists result metadata only
        self.assertEqual(self.call('p3_routing','web')['items'],[])

        releases={}
        for key in ('api','web'):
            release=self.call('p3_releases',key)
            self.assertFalse(release['deployment_performed'])
            self.assertEqual(len(release['items']),1)
            item=release['items'][0]
            self.assertEqual(item['node_key'],key)
            self.assertEqual(item['release_key'],'synthetic-release')
            self.assertTrue(item['requires_all_project_scopes'])
            self.assertEqual(item['proof_count'],1)
            self.assertEqual(item['dependency_count'],int(key=='web'))
            self.assertNotEqual(item['candidate_sha'],item['rollback_sha'])
            self.assertRegex(item['candidate_sha'],r'^[a-f0-9]{40,64}$')
            self.assertNotIn('nodes',item)
            releases[key]=item
        self.assertEqual(releases['api']['release_digest'],releases['web']['release_digest'])
        self.assertNotEqual(releases['api']['candidate_sha'],releases['web']['candidate_sha'])

        integrations=self.call('p3_integrations')
        self.assertFalse(integrations['provider_authenticated'])
        self.assertFalse(integrations['external_write'])
        self.assertEqual(len(integrations['items']),1)
        receipt=integrations['items'][0]
        self.assertEqual(receipt['item']['kind'],'ci')
        self.assertEqual(receipt['item']['status'],'passed')
        self.assertEqual(receipt['item']['head'],releases['api']['candidate_sha'])
        self.assertFalse(receipt['item']['proof_verified'])
        self.assertEqual(self.call('p3_integrations','web')['items'],[])
        self.assertEqual(before,self.db_digest())
        self.assertEqual(changes,self.conn.total_changes)
        self.assertFalse(self.conn.in_transaction)

    def test_actual_committed_docs_canvas_map_proof_and_garden_read_only(self):
        before=self.db_digest()
        changes=self.conn.total_changes
        git_before=self.git_state()
        for key in ('api','web'):
            head=self.call('p3_head',key)['head']
            qa=self.call('p3_qa_reports',key,kind='browser')
            self.assertEqual((qa['head'],qa['current'],qa['archive']),(head,[],[]))
            flagship=self.call('p3_flagship',key)
            self.assertEqual(flagship['head'],head)
            self.assertEqual(flagship['journey']['current'],[])
            self.assertEqual(flagship['proof']['state'],'empty')
            self.assertEqual(len(flagship['proof']['archive']),1)
            self.assertEqual(flagship['immune']['items'],[])
            self.assertFalse(flagship['release_authorized'])
            self.assertFalse(qa['release_authorized'])
            release=self.call('p3_releases',key)['items'][0]
            self.assertEqual(head,release['rollback_sha'])  # actual root HEAD, not candidate checkpoint
            artifacts=self.call('p3_artifacts',key,commit=head)
            self.assertEqual(artifacts['commit'],head)
            self.assertEqual({r['path']:r['kind'] for r in artifacts['artifacts']},
                             {'README.md':'markdown','architecture.mmd':'mermaid','canvas.excalidraw':'excalidraw'})
            docs=self.call('p3_artifact_detail',key,commit=head,path='README.md')
            self.assertEqual(docs['kind'],'markdown')
            self.assertIn('deterministic synthetic repository',json.dumps(docs['preview']))
            self.assertEqual(docs['sha256'],hashlib.sha256((Path(self.projects[key]['path'])/'README.md').read_bytes()).hexdigest())
            diagram=self.call('p3_artifact_detail',key,commit=head,path='architecture.mmd')
            self.assertEqual(diagram['kind'],'mermaid')
            self.assertIn('Evidence',json.dumps(diagram['preview']))
            canvas=self.call('p3_artifact_detail',key,commit=head,path='canvas.excalidraw')
            self.assertEqual(canvas['kind'],'excalidraw')
            self.assertIn('Review',json.dumps(canvas['preview']))
            knowledge=self.call('p3_knowledge',key,commit=head)
            self.assertFalse(knowledge['coverage']['runtime_verified'])
            self.assertGreaterEqual(knowledge['coverage']['inspected_sources'],3)
            self.assertTrue(knowledge['nodes'])
            self.assertTrue(knowledge['edges'])
            self.assertTrue(any(e['evidence']['commit']==head for e in knowledge['edges']))

            listed=self.call('p3_proofs',key)
            self.assertEqual(len(listed['items']),1)
            item=listed['items'][0]
            self.assertTrue(item['proof_recorded'])
            self.assertTrue(item['proof_current'])
            self.assertFalse(item['source_rechecked'])
            self.assertEqual(item['source_sha'],release['candidate_sha'])
            evidence=self.call('p3_proof_detail',key,attempt_id=item['attempt_id'])
            self.assertEqual(evidence['attempt_id'],item['attempt_id'])
            self.assertEqual(evidence['source_sha'],release['candidate_sha'])
            self.assertTrue(evidence['source_rechecked'])
            self.assertTrue(evidence['proof_current'])
            self.assertFalse(evidence['compliance_certificate'])
            self.assertEqual(evidence['verdict'],'pass')
            self.assertGreaterEqual(evidence['observed_checks'],1)
            self.assertRegex(evidence['evidence_digest'],r'^[a-f0-9]{64}$')

        garden=server._apply_action(self.conn,{'action':'p3_eval_garden'})
        self.assert_private(garden)
        self.assertEqual(garden['mode'],'historical_offline_fixture')
        self.assertTrue(garden['repeat_match'])
        self.assertTrue(garden['replay_match'])
        self.assertFalse(garden['historical_execution_attested'])
        self.assertFalse(garden['historical_timing_verified'])
        self.assertFalse(garden['model_improvement_claimed'])
        self.assertEqual(garden['development']['model_calls'],0)
        self.assertTrue(garden['holdout'])
        self.assertTrue(all(x['model_calls']==0 for x in garden['holdout']))
        self.assertEqual(before,self.db_digest())
        self.assertEqual(changes,self.conn.total_changes)
        self.assertFalse(self.conn.in_transaction)
        self.assertEqual(git_before,self.git_state())

    def test_wrong_scope_foreign_proof_and_extra_fields_fail_before_mutation(self):
        before=self.db_digest()
        changes=self.conn.total_changes
        p=self.projects['api'];other=self.projects['web']
        head=self.call('p3_head')['head']
        foreign_head=self.call('p3_head','web')['head']
        aid=self.call('p3_proofs')['items'][0]['attempt_id']
        foreign_aid=self.call('p3_proofs','web')['items'][0]['attempt_id']
        digest=self.call('p3_routing')['items'][0]['policy_digest']
        valid=(('p3_head',{}),('p3_flagship',{}),('p3_qa_reports',{'kind':'browser'}),('p3_packages',{}),('p3_routing',{}),('p3_releases',{}),
               ('p3_integrations',{}),('p3_routing_detail',{'policy_digest':digest}),('p3_proofs',{}),
               ('p3_proof_detail',{'attempt_id':aid}),('p3_artifacts',{'commit':head}),
               ('p3_artifact_detail',{'commit':head,'path':'README.md'}),('p3_knowledge',{'commit':head}))
        for action,args in valid:
            with self.subTest(action=action):
                req=self.request(action,**args)
                for bad in (dict(req,project_token=other['scope_token']),dict(req,allow_execute=True)):
                    with self.assertRaises(ValueError):
                        server._apply_action(self.conn,bad)
        with patch.object(proof_attestation,'_checkpoint',side_effect=AssertionError('foreign checkpoint must not be read')):
            with self.assertRaises(ValueError):
                server._apply_action(self.conn,self.request('p3_proof_detail',attempt_id=foreign_aid))
        with self.assertRaises(ValueError):
            server._apply_action(self.conn,self.request('p3_proof_detail',attempt_id=foreign_aid,allowed_project_ids=[p['id'],other['id']]))
        with self.assertRaises(ValueError):
            server._apply_action(self.conn,self.request('p3_routing_detail','web',policy_digest=digest))
        with self.assertRaises(ValueError):
            server._apply_action(self.conn,self.request('p3_artifacts',commit=foreign_head))
        with self.assertRaises(ValueError):
            server._apply_action(self.conn,self.request('p3_artifact_detail',commit=head,path='../ecosystem.db'))
        with self.assertRaises(ValueError):
            server._apply_action(self.conn,{'action':'p3_eval_garden','project_id':p['id'],'project_token':p['scope_token']})
        with self.assertRaises(ValueError):
            server._apply_action(self.conn,self.request('p3_install_extension'))
        self.assertEqual(before,self.db_digest())
        self.assertEqual(changes,self.conn.total_changes)
        self.assertFalse(self.conn.in_transaction)


if __name__=='__main__':
    unittest.main()
