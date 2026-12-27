"""Reviewed model route fixtures: no provider auth, API or model calls."""
from copy import deepcopy
import tempfile
import unittest
from unittest.mock import patch

from agenthq import core,durable_jobs,mission,model_routing as routing,providers


class RoutingTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db=core.connect(tmp.name+'/routing.db')
        self.addCleanup(self.db.close)
        self.projects=[]
        for slug in ('one','two'):
            pid=self.db.execute('INSERT INTO projects(slug,name) VALUES(?,?)',(slug,slug)).lastrowid
            self.db.commit()
            token=self.db.execute('SELECT scope_token FROM projects WHERE id=?',(pid,)).fetchone()[0]
            mid=mission.create_mission(self.db,pid,'Fixture')['id']
            mission.pin_base(self.db,mid,'a'*40)
            tid=mission.add_task(self.db,mid,'Fixture',checks=[{'argv':['python3','-m','unittest']}],
                                 provider_profile=self.profile('fixture-light'))['id']
            self.projects.append((pid,token,mid,tid))
        self.pid,self.token,self.mid,self.tid=self.projects[0]
        self.policy={'schema':1,'project_id':self.pid,'scope_token':self.token,'role':'implementer',
                     'required_capabilities':['start','normalized_events'],
                     'max_estimated_cost_usd_micros':250,'allow_unknown_cost':True,
                     'candidates':[self.candidate('primary','fixture-light',100),self.candidate('expensive','fixture-heavy',200),
                                   self.candidate('unknown','fixture-unknown',None,mode='subscription'),
                                   self.candidate('another','',None,mode='unknown',provider='opencode')]}
        # Start from actual declared adapter metadata, fixture only PATH presence.
        observed=providers.availability()
        for row in observed:
            if row['provider']=='codex':
                row['present']=True
        p=patch.object(providers,'availability',return_value=observed)
        self.availability=p.start()
        self.addCleanup(p.stop)
        guard=patch.object(providers,'probe',side_effect=AssertionError('no provider probe'))
        guard.start()
        self.addCleanup(guard.stop)

    @staticmethod
    def profile(model,provider='codex'):
        return {'provider':provider,'model':model,'effort':'medium' if provider=='codex' else '',
                'role':'implementer','options':{}}

    def candidate(self,key,model,cost,mode='metered_api',provider='codex'):
        quote=None if cost is None else {'estimated_cost_usd_micros':cost,'source_sha256':'b'*64,'observed_at':100,'expires_at':200}
        return {'key':key,'profile':self.profile(model,provider),'billing_mode':mode,'cost_quote':quote}

    def record(self,policy=None):
        p=policy or self.policy
        return routing.record_policy(self.db,p,routing.policy_digest(p),allow_record=True,now=100)['policy_digest']

    def inspect(self,digest,now=110,job_id=None):
        return routing.inspect_route(self.db,self.pid,self.token,digest,self.tid,now=now,job_id=job_id)

    def test_exact_record_read_and_expensive_explicit_candidate_no_profile_mutation(self):
        digest=self.record()
        self.assertFalse(routing.record_policy(self.db,self.policy,digest,allow_record=True,now=101)['recorded'])
        listing=routing.list_policies(self.db,self.pid,self.token)
        self.assertEqual(listing['items'][0]['candidate_count'],4)
        self.assertEqual(routing.list_policies(self.db,*self.projects[1][:2])['items'],[])
        preview=self.inspect(digest)
        by={c['key']:c for c in preview['candidates']}
        self.assertTrue(by['primary']['eligible'])
        self.assertTrue(by['primary']['profile_matches_task'])
        self.assertTrue(by['expensive']['requires_price_confirmation'])
        self.assertFalse(by['unknown']['eligible'])
        self.assertFalse(by['another']['eligible'])
        self.assertFalse(preview['routing_performed'])
        self.assertNotIn(self.token,str(preview))
        self.assertNotIn('options',by['primary']['profile'])
        before=providers.read_profile(self.db,self.tid)
        with self.assertRaisesRegex(routing.RoutingDenied,'higher estimated cost'):
            routing.review_route(self.db,self.pid,self.token,digest,self.tid,candidate_key='expensive',
                                 reviewed_inspection_digest=preview['inspection_digest'],allow_review=True,now=110)
        choice=routing.review_route(self.db,self.pid,self.token,digest,self.tid,candidate_key='expensive',
                                      reviewed_inspection_digest=preview['inspection_digest'],allow_review=True,
                                      confirm_higher_cost=True,now=110)
        self.assertEqual(choice['budget_request'],{'billing_mode':'metered_api','estimated_cost_usd_micros':200})
        self.assertTrue(choice['requires_new_reviewed_task_profile'])
        self.assertTrue(choice['requires_budget_admission'])
        self.assertFalse(choice['existing_task_dispatch_compatible'])
        self.assertFalse(choice['provider_called'])
        self.assertEqual(providers.read_profile(self.db,self.tid),before)

    def test_unknown_cost_no_cap_still_explicit_and_expired_quote_changes_review(self):
        p=deepcopy(self.policy);p['max_estimated_cost_usd_micros']=None
        digest=self.record(p)
        preview=self.inspect(digest)
        c=next(c for c in preview['candidates'] if c['key']=='unknown')
        self.assertTrue(c['eligible'])
        self.assertTrue(c['requires_unknown_confirmation'])
        with self.assertRaisesRegex(routing.RoutingDenied,'unknown/noncomparable'):
            routing.review_route(self.db,self.pid,self.token,digest,self.tid,candidate_key='unknown',
                                 reviewed_inspection_digest=preview['inspection_digest'],allow_review=True,now=110)
        chosen=routing.review_route(self.db,self.pid,self.token,digest,self.tid,candidate_key='unknown',
                                     reviewed_inspection_digest=preview['inspection_digest'],allow_review=True,
                                     confirm_unknown_cost=True,now=110)
        self.assertIsNone(chosen['budget_request']['estimated_cost_usd_micros'])
        with self.assertRaisesRegex(routing.RoutingDenied,'context changed'):
            routing.review_route(self.db,self.pid,self.token,digest,self.tid,candidate_key='primary',
                                 reviewed_inspection_digest=preview['inspection_digest'],allow_review=True,now=201)
        expired=self.inspect(digest,now=201)['candidates'][0]
        self.assertEqual(expired['cost_state'],'outside_reviewed_quote_window')
        self.assertIsNone(expired['estimated_cost_usd_micros'])
        self.assertTrue(expired['requires_unknown_confirmation'])

    def test_strict_cost_cap_capabilities_and_invalid_options(self):
        p=deepcopy(self.policy);p['max_estimated_cost_usd_micros']=150
        digest=self.record(p)
        self.assertIn('reviewed_cost_cap_exceeded',self.inspect(digest)['candidates'][1]['reasons'])
        p=deepcopy(self.policy);p['required_capabilities'].append('native_resume')
        digest=self.record(p)
        self.assertIn('required_capability_not_observed',self.inspect(digest)['candidates'][0]['reasons'])
        for mutate in (lambda p:p.update(allow_unknown_cost='yes'),lambda p:p.update(required_capabilities=['anything']),
                       lambda p:p['candidates'][0].update(billing_mode='local_no_api'),
                       lambda p:p['candidates'][0]['cost_quote'].update(estimated_cost_usd_micros=2**63),
                       lambda p:p['candidates'][0]['cost_quote'].update(estimated_cost_usd_micros=True),
                       lambda p:p['candidates'][0]['profile'].update(options={'argv':['evil']}),
                       lambda p:p['candidates'][0].update(cost_quote={'actual_cost_usd_micros':1}),
                       lambda p:p['candidates'].append(deepcopy(p['candidates'][0]))):
            p=deepcopy(self.policy);mutate(p)
            with self.assertRaises(ValueError):
                routing.policy_digest(p)

    def test_exact_scope_rebind_task_job_and_changed_review(self):
        digest=self.record()
        with self.assertRaises(ValueError):
            routing.inspect_route(self.db,self.pid,self.token,digest,self.projects[1][3],now=110)
        with self.assertRaises(ValueError):
            routing.inspect_policy(self.db,self.projects[1][0],self.projects[1][1],digest,now=110)
        with self.assertRaisesRegex(routing.RoutingDenied,'changed after review'):
            routing.record_policy(self.db,self.policy,'0'*64,allow_record=True,now=100)
        spec=durable_jobs.build_spec(self.db,self.pid,self.token,self.mid,self.tid)
        job=durable_jobs.submit(self.db,spec,durable_jobs.spec_digest(spec),'fixture-job',scope_token=self.token,allow_submit=True)
        preview=self.inspect(digest,job_id=job['id'])
        self.assertEqual(preview['job']['state'],'queued')
        self.assertTrue(preview['candidates'][0]['existing_task_dispatch_compatible'])
        self.assertTrue(preview['job']['manifest_current'])
        self.db.execute('UPDATE mission_tasks SET body=? WHERE id=?',('synthetic changed review',self.tid))
        self.db.commit()
        changed=self.inspect(digest,job_id=job['id'])
        self.assertFalse(changed['job']['manifest_current'])
        self.assertFalse(changed['candidates'][0]['existing_task_dispatch_compatible'])
        self.assertNotEqual(changed['inspection_digest'],preview['inspection_digest'])
        # Another task cannot reuse a reviewed job's scope even if same project.
        tid=mission.add_task(self.db,self.mid,'Other')['id']
        with self.assertRaisesRegex(routing.RoutingDenied,'another task'):
            routing.inspect_route(self.db,self.pid,self.token,digest,tid,job_id=job['id'],now=110)
        self.db.execute('UPDATE projects SET path=? WHERE id=?',('/synthetic/new-root',self.pid));self.db.commit()
        new_token=self.db.execute('SELECT scope_token FROM projects WHERE id=?',(self.pid,)).fetchone()[0]
        with self.assertRaises(ValueError):
            self.inspect(digest)
        self.assertEqual(routing.list_policies(self.db,self.pid,new_token)['items'],[])

    def test_availability_change_and_no_automatic_fallback(self):
        digest=self.record()
        preview=self.inspect(digest)
        for row in self.availability.return_value:
            if row['provider']=='codex':
                row['present']=False
        current=self.inspect(digest)
        self.assertFalse(any(c['eligible'] for c in current['candidates']))
        self.assertNotEqual(current['inspection_digest'],preview['inspection_digest'])
        with self.assertRaisesRegex(routing.RoutingDenied,'changed'):
            routing.review_route(self.db,self.pid,self.token,digest,self.tid,candidate_key='primary',
                                 reviewed_inspection_digest=preview['inspection_digest'],allow_review=True,now=110)


if __name__=='__main__':
    unittest.main()
