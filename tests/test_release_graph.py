"""Real local Git and SQLite release DAG gates with actual trusted fixture tests."""
from copy import deepcopy
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest

from agenthq import core,mission,planner,proof,project_picker,release_graph as graph,review_packet,review_queue


@unittest.skipUnless(shutil.which('git') and os.name=='posix','local Git worktrees required')
class ReleaseGraphTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.conn=core.connect(str(self.root/'release.db'))
        self.addCleanup(self.conn.close)
        self.repos={}
        self.projects={}
        for key in ('api','web'):
            repo=self.root/key;repo.mkdir()
            self.git(repo,'init','-q')
            self.git(repo,'config','user.name','Release fixture')
            self.git(repo,'config','user.email','fixture@example.invalid')
            self.git(repo,'config','commit.gpgsign','false')
            (repo/'README.md').write_text('Synthetic '+key+'\n')
            self.git(repo,'add','.')
            self.git(repo,'commit','-qm','rollback fixture')
            p=project_picker.import_root(self.conn,str(repo))
            self.repos[key]=repo
            self.projects[key]=dict(project_id=p['id'],scope_token=p['scope_token'],base_sha=self.git(repo,'rev-parse','HEAD'))
        self.checks=[{'argv':['python3','-m','unittest','discover','-p','test_fixture.py'],'timeout':10}]

    def git(self,path,*argv):
        env=proof._env(str(self.root))
        return subprocess.check_output(proof._git_argv(*argv),cwd=str(path),env=env,stderr=subprocess.STDOUT,timeout=15).decode().strip()

    def prepare(self,key,mid=None,tid=None,cross_parent=None):
        p=self.projects[key]
        if mid is None:
            mid=mission.create_mission(self.conn,p['project_id'],'Release fixture')['id']
            mission.pin_base(self.conn,mid,p['base_sha'])
            tid=mission.add_task(self.conn,mid,'Release checks',checks=self.checks)['id']
        job=mission.claim_next(self.conn,mid,'fixture-author',task_id=tid)
        self.assertIsNotNone(job)
        aid=job['attempt_id']
        if cross_parent is not None:
            planner.capture_external(self.conn,job,mission.get_task(self.conn,cross_parent))
        name='m%d-t%d-a%d'%(mid,tid,aid)
        tree=self.root/name
        self.git(self.repos[key],'worktree','add','-qb','agent-hq/'+name,str(tree),p['base_sha'])
        (tree/'test_fixture.py').write_text('import unittest\nclass ReleaseTest(unittest.TestCase):\n def test_release(self): self.assertEqual(4,2+2)\n')
        self.git(tree,'add','.')
        self.git(tree,'commit','-qm','candidate fixture')
        sha=self.git(tree,'rev-parse','HEAD')
        mission.checkpoint(self.conn,tid,job['lease_token'],sha,str(tree))
        mission.finish_attempt(self.conn,tid,job['lease_token'],'review')
        proof.verify_task(self.conn,tid,allow_execute=True)
        pinned=graph.pin_proof(self.conn,p['project_id'],p['scope_token'],tid,aid,sha)
        return {'key':key,'project_id':p['project_id'],'scope_token':p['scope_token'],'candidate_sha':sha,'rollback_sha':p['base_sha'],
                'depends_on':[],'proofs':[{'task_id':tid,'attempt_id':aid,'evidence_digest':pinned['evidence_digest'],
                                         'require_human_acceptance':False}]}

    def manifest(self):
        a,b=self.prepare('api'),self.prepare('web')
        b['depends_on']=['api']
        return {'schema':1,'release_key':'fixture-release','nodes':[b,a]}

    def scopes(self):
        return [{'project_id':p['project_id'],'scope_token':p['scope_token']} for p in self.projects.values()]

    def record(self,manifest):
        digest=graph.release_digest(manifest)
        result=graph.record_release(self.conn,manifest,digest,allow_record=True)
        self.assertEqual(result['release_digest'],digest)
        self.assertFalse(result['deployment_performed'])
        return digest

    def inspect(self,digest):
        return graph.inspect_release(self.conn,digest,self.scopes())

    def test_actual_two_repo_pinned_graph_review_no_deployment(self):
        manifest=self.manifest()
        roots={k:self.git(repo,'rev-parse','HEAD') for k,repo in self.repos.items()}
        digest=self.record(manifest)
        self.assertFalse(graph.record_release(self.conn,manifest,digest,allow_record=True)['recorded'])
        result=self.inspect(digest)
        self.assertEqual(result['topological_order'],['api','web'])
        self.assertTrue(result['ready_for_review'])
        self.assertTrue(all(n['state']=='ready_for_review' for n in result['nodes']))
        self.assertTrue(all(n['proofs'][0]['state']=='current' for n in result['nodes']))
        self.assertNotIn(self.projects['api']['scope_token'],str(result))
        self.assertNotIn(str(self.root),str(result))
        api=self.projects['api']
        listed=graph.list_releases(self.conn,api['project_id'],api['scope_token'])
        self.assertEqual(listed['items'][0]['node_key'],'api')
        self.assertNotIn('web',str(listed))
        with self.assertRaisesRegex(graph.ReleaseDenied,'all exact'):
            graph.inspect_release(self.conn,digest,self.scopes()[:1])
        with self.assertRaisesRegex(graph.ReleaseDenied,'explicit'):
            graph.review_release(self.conn,digest,self.scopes(),result['inspection_digest'])
        reviewed=graph.review_release(self.conn,digest,self.scopes(),result['inspection_digest'],allow_review=True)
        self.assertFalse(reviewed['execution_authority'])
        self.assertTrue(reviewed['review_recorded'])
        self.assertFalse(graph.review_release(self.conn,digest,self.scopes(),result['inspection_digest'],allow_review=True)['review_recorded'])
        self.assertEqual({k:self.git(repo,'rev-parse','HEAD') for k,repo in self.repos.items()},roots)

    def test_unpinned_proof_blocks_downstream_and_changed_evidence_denies_review(self):
        manifest=self.manifest()
        pending=deepcopy(manifest)
        api=next(n for n in pending['nodes'] if n['key']=='api')
        api['proofs'][0]['evidence_digest']=None
        blocked=self.inspect(self.record(pending))
        self.assertFalse(blocked['ready_for_review'])
        self.assertIn('proof_digest_not_reviewed',blocked['nodes'][0]['reasons'])
        self.assertEqual(blocked['nodes'][1]['blocked_dependencies'],['api'])
        self.assertEqual(blocked['nodes'][1]['proofs'][0]['state'],'current')
        digest=self.record(manifest);old=self.inspect(digest)
        aid=api['proofs'][0]['attempt_id']
        # Synthetic evidence edit leaves a valid passing result shape but
        # invalidates the previously pinned evidence digest.
        row=self.conn.execute('SELECT results_json FROM mission_evidence WHERE attempt_id=?',(aid,)).fetchone()
        import json
        results=json.loads(row[0]);results[0]['duration_ms']=results[0].get('duration_ms',0)+1
        self.conn.execute('UPDATE mission_evidence SET results_json=? WHERE attempt_id=?',(json.dumps(results),aid));self.conn.commit()
        result=self.inspect(digest)
        self.assertFalse(result['ready_for_review'])
        self.assertIn('proof_evidence_changed',result['nodes'][0]['reasons'])
        self.assertEqual(result['nodes'][1]['blocked_dependencies'],['api'])
        with self.assertRaisesRegex(graph.ReleaseDenied,'inspection changed'):
            graph.review_release(self.conn,digest,self.scopes(),old['inspection_digest'],allow_review=True)

    def test_project_rebind_scope_and_owned_worktree_drift(self):
        manifest=self.manifest();digest=self.record(manifest)
        api=next(n for n in manifest['nodes'] if n['key']=='api')
        a=mission.get_attempt(self.conn,api['proofs'][0]['attempt_id'])
        dirty=Path(a['worktree'])/'untracked-fixture'
        dirty.write_text('change')
        result=self.inspect(digest)
        self.assertIn('required_proof_not_current',result['nodes'][0]['reasons'])
        dirty.unlink()
        self.assertTrue(self.inspect(digest)['ready_for_review'])
        self.conn.execute('UPDATE projects SET path=? WHERE id=?',(str(self.repos['web']),api['project_id']));self.conn.commit()
        old=self.inspect(digest)
        self.assertIn('project_registration_or_git_pin_unavailable',old['nodes'][0]['reasons'])
        self.assertEqual(old['nodes'][1]['blocked_dependencies'],['api'])
        token=self.conn.execute('SELECT scope_token FROM projects WHERE id=?',(api['project_id'],)).fetchone()[0]
        self.assertEqual(graph.list_releases(self.conn,api['project_id'],token)['items'],[])
        changed=self.scopes();changed[0]['scope_token']=token
        with self.assertRaisesRegex(graph.ReleaseDenied,'registration mismatch'):
            graph.inspect_release(self.conn,digest,changed)

    def test_cycle_wrong_scope_proof_and_rollback_gate(self):
        manifest=self.manifest()
        a=next(n for n in manifest['nodes'] if n['key']=='api')
        b=next(n for n in manifest['nodes'] if n['key']=='web')
        for change in (lambda m:m['nodes'][1].update(depends_on=['web']),
                       lambda m:m['nodes'][0].update(depends_on=['unknown']),
                       lambda m:m['nodes'][0].update(rollback_sha=m['nodes'][0]['candidate_sha'])):
            bad=deepcopy(manifest);change(bad)
            with self.assertRaises(graph.ReleaseDenied):
                graph.release_digest(bad)
        bad=deepcopy(manifest);bad['nodes'][0]['rollback_sha']=a['rollback_sha']
        with self.assertRaises(ValueError):
            self.record(bad)
        bad=deepcopy(manifest);bad['nodes'][0]['proofs']=deepcopy(a['proofs'])
        result=self.inspect(self.record(bad))
        self.assertIn('required_proof_not_current',result['nodes'][1]['reasons'])

    def test_human_acceptance_requires_actual_current_separate_review(self):
        manifest=self.manifest()
        api=next(n for n in manifest['nodes'] if n['key']=='api')
        ref=api['proofs'][0]
        with self.assertRaisesRegex(graph.ReleaseDenied,'human acceptance'):
            graph.pin_proof(self.conn,api['project_id'],api['scope_token'],ref['task_id'],ref['attempt_id'],api['candidate_sha'],
                            require_human_acceptance=True)
        review_packet.declare(self.conn,ref['attempt_id'],[])
        detail=review_queue.inspect(self.conn,api['project_id'],api['scope_token'],ref['attempt_id'])
        self.assertEqual(detail['packet_verdict'],'pass')
        after=review_queue.decide(self.conn,api['project_id'],api['scope_token'],ref['attempt_id'],'reviewer','fixture-reviewer',
                                  'accept','fixture recommendation',detail['packet_sha256'],detail['state_digest'],True)
        review_queue.decide(self.conn,api['project_id'],api['scope_token'],ref['attempt_id'],'human','fixture-owner',
                            'accept','fixture acceptance',after['packet_sha256'],after['state_digest'],True)
        pinned=graph.pin_proof(self.conn,api['project_id'],api['scope_token'],ref['task_id'],ref['attempt_id'],api['candidate_sha'],
                              require_human_acceptance=True)
        ref.update(evidence_digest=pinned['evidence_digest'],require_human_acceptance=True)
        self.assertEqual(self.inspect(self.record(manifest))['nodes'][0]['proofs'][0]['human_acceptance'],'accepted')

    def test_planner_cross_repository_receipt_must_be_explicit_graph_dependency(self):
        spec={'schema':1,'objective':'Fixture release dependencies','repositories':[
            dict(p,key=k) for k,p in self.projects.items()],'tasks':[
            {'key':'a','repository':'api','title':'API','checks':self.checks},
            {'key':'b','repository':'web','title':'Web','depends_on':['a'],'checks':self.checks}]}
        plan=planner.apply_plan(self.conn,planner.validate_manifest(spec),allow_create=True)
        inspected=planner.inspect_plan(self.conn,plan['id'])
        bykey={n['key']:n for n in inspected['nodes']}
        api=self.prepare('api',bykey['a']['mission_id'],bykey['a']['task_id'])
        web=self.prepare('web',bykey['b']['mission_id'],bykey['b']['task_id'],cross_parent=bykey['a']['task_id'])
        manifest={'schema':1,'release_key':'planner-release','nodes':[api,web]}
        result=self.inspect(self.record(manifest))
        self.assertIn('cross_project_dependency_not_pinned_in_release',result['nodes'][1]['reasons'])
        web['depends_on']=['api']
        valid=self.inspect(self.record(manifest))
        self.assertTrue(valid['ready_for_review'])


if __name__=='__main__':
    unittest.main()
