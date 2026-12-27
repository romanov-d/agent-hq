"""Owner-local portfolio on disposable SQLite, synthetic receipts; no provider/network."""
from decimal import localcontext
from contextlib import closing
import hashlib
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from agenthq import core, mission, portfolio, project_history, project_activity_metrics, run_monitor, providers, usage_ledger, usage_normalization as usage, tariff_catalog
from agenthq.workbench import Conflict

BASE=1767225600


def digest(label):return hashlib.sha256(label.encode()).hexdigest()


class PortfolioTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(prefix='hq-portfolio-fixture-');self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve();self.db=core.connect(str(self.root/'fixture.db'));self.addCleanup(self.db.close)
        self.a=self.project('orbit-alpha','Orbit');self.b=self.project('orbit-beta','Orbit');self.c=self.project('orbit-empty','Empty');self.foreign=self.project('foreign-private','Foreign project')
        self.pa=self.attempt(self.a,'Alpha',0,20);self.pb=self.attempt(self.b,'Beta',10,35);self.pf=self.attempt(self.foreign,'Foreign',0,90)
        self.receipt(self.a,self.pa,'a',100,5);self.receipt(self.b,self.pb,'b',None,0);self.receipt(self.a,self.pa,'fixture',500,10,source='synthetic_fixture');self.receipt(self.foreign,self.pf,'foreign',987654,2)
        legacy={'schema':1,'source':'normalized_provider_export','project_id':self.a['project_id'],'project_token':self.a['scope_token'],
                'records':[{'provider':'openai','receipt_sha256':digest('legacy'), 'attempt_id':self.pa['attempt_id'],'reported_at':BASE+10,
                            'input_tokens':7,'output_tokens':2,'cached_input_tokens':None,'cost_usd_micros':None}]}
        usage_ledger.attach(self.db,legacy,usage_ledger.digest(legacy))
        # Unbound mission and older, owner-local board history remain available
        # in project detail but cannot count as new registration evidence.
        with self.db:
            self.db.execute('INSERT INTO missions(project_id,title,created_at) VALUES (?,?,?)',(self.a['project_id'],'Legacy private title',BASE-1))
            self.db.execute('INSERT INTO tasks(project_id,title,body) VALUES (?,?,?)',(self.a['project_id'],'Legacy private board','secret raw private board'))
        self.groups=[{'id':'one','name':'Local one','projects':[self.a,self.b,self.a]},
                     {'id':'two','name':'Local two','projects':[self.b]}]

    def project(self,slug,name):
        pid=self.db.execute('INSERT INTO projects(slug,name,path,summary,note,created_at,updated_at) VALUES (?,?,?,?,?,?,?)',
            (slug,name,str(self.root/slug),'PRIVATE-PROJECT-SUMMARY','PRIVATE-PROJECT-NOTE','2025-01-01 10:00:00','2025-01-02 10:00:00')).lastrowid
        self.db.commit();return {'project_id':pid,'scope_token':self.db.execute('SELECT scope_token FROM projects WHERE id=?',(pid,)).fetchone()[0]}

    def attempt(self,p,label,start,end):
        with patch.object(time,'time',return_value=BASE-100):
            mid=mission.create_mission(self.db,p['project_id'],label+' PRIVATE-MISSION')['id']
            task=mission.add_task(self.db,mid,'PRIVATE-TASK',body='PRIVATE-PROMPT',checks=[{'argv':['private-command']}])['id']
        with patch.object(time,'time',return_value=BASE+start):
            job=mission.claim_next(self.db,mid,'same-owner-label',task_id=task,lease_seconds=120)
            obs=run_monitor.Observation(self.db,job);obs.start()
        with patch.object(time,'time',return_value=BASE+end):
            obs.ping();obs.stopped(0)
            providers.record_run(self.db,job,None,{'session_id':'private provider session','outcome':'completed','events':3,'observed_terminal':True,
                'native_usage':{'input_tokens':10,'output_tokens':3,'cached_input_tokens':1,'reasoning_output_tokens':0}})
            sha='%040x'%job['attempt_id'];mission.checkpoint(self.db,task,job['lease_token'],sha,str(self.root/'private-worktree'))
            mission.finish_attempt(self.db,task,job['lease_token'],'review')
            mission.record_verification(self.db,task,job['attempt_id'],sha,True,[{'argv':['private-command'],'exit_code':0,'output':'private output'}])
        return job

    def receipt(self,p,job,label,inp,out,source='normalized_provider_export'):
        raw=dict.fromkeys(usage._RAW_FIELDS);raw.update(input_tokens=inp,output_tokens=out,cache_read_tokens=0,cache_write_total_tokens=0)
        r={'issuer':'openai','provider':'codex','account_sha256':digest('synthetic-shared-account'),'event_sha256':digest('event-'+label),
           'request_sha256':digest('req-'+label),'attempt_id':job['attempt_id'],'scope':'request','requested_model':'gpt-fixture',
           'resolved_model':'gpt-6.3-astra','service_tier':'standard','region':'global','billing_mode':'api','usage_at':BASE+15,
           'observed_at':BASE+20,'modality':'text','semantics':'openai-inclusive-v1','usage':raw}
        b={'schema':2,'source':source,'project_id':p['project_id'],'project_token':p['scope_token'],'records':[r]}
        usage.attach(self.db,b,usage.digest(b),allow_import=True)

    def report(self,**kw):
        args={'projects':[self.a,self.b,self.c,self.a],'collections':self.groups,'start_utc':BASE,'end_utc':BASE+100}
        args.update(kw)
        with patch.object(time,'time',return_value=BASE+100.25):return portfolio.report(self.db,**args)

    def test_overlap_union_counts_exact_sources_and_time_unknown(self):
        changes=self.db.total_changes
        with patch.object(project_activity_metrics,'report',wraps=project_activity_metrics.report) as activity_call, patch.object(usage,'report',wraps=usage.report) as usage_call:
            out=self.report();self.assertEqual(activity_call.call_count,3);self.assertEqual(usage_call.call_count,3)
        self.assertEqual(self.db.total_changes,changes);self.assertFalse(self.db.in_transaction)
        self.assertEqual(out['total']['project_count'],3)
        self.assertEqual([x['summary']['project_count'] for x in out['collections']],[2,1,1])
        self.assertEqual(out['total']['counts']['missions'],2);self.assertEqual(out['total']['counts']['current_verified_tasks'],2)
        self.assertEqual(out['total']['counts']['mission_tasks'],2)
        self.assertEqual(out['total']['time']['completed_agent_seconds_reported_subset'],45)
        self.assertIsNone(out['total']['time']['completed_wall_seconds']);self.assertIsNone(out['total']['time']['completed_peak_concurrency'])
        self.assertEqual(out['total']['time']['completed_projects_with_observation'],2)
        t=out['total']['usage'];self.assertEqual(t['native_reported']['fields']['input_total']['reported_subset_sum'],20)
        self.assertEqual(t['legacy_operator_import']['fields']['input_total']['reported_subset_sum'],7)
        self.assertEqual(t['synthetic_fixture']['requests']['fields']['input_total']['reported_subset_sum'],500)
        f=t['normalized_provider_export']['requests']['fields'];self.assertEqual(f['input_total'],{'reported_subset_sum':100,'receipts_with_value':1,'receipts_missing_value':1,'projects_with_value':1})
        self.assertEqual(f['output_total']['reported_subset_sum'],5);self.assertEqual(f['output_total']['receipts_with_value'],2)
        self.assertIsNone(t['total_tokens']);self.assertIsNone(t['total_cost_usd_micros']);self.assertFalse(t['authenticated_billing'])
        self.assertEqual(out['selected_project_ids'],[self.a['project_id'],self.b['project_id'],self.c['project_id']])
        keys=[r['project']['registration_key'] for r in out['projects']];self.assertEqual(len(set(keys)),3)
        self.assertEqual([r['project']['name'] for r in out['projects'][:2]],['Orbit','Orbit'])
        self.assertEqual(out['coverage']['grand_total'],'unique_selected_registrations_once');self.assertFalse(out['coverage']['collaboration_verified'])
        text=json.dumps(out)
        for secret in (self.a['scope_token'],self.b['scope_token'],self.c['scope_token'],self.foreign['scope_token'],str(self.root),
                       'private provider session','PRIVATE-PROJECT-SUMMARY','PRIVATE-TASK','PRIVATE-MISSION','Legacy private',
                       digest('synthetic-shared-account'),digest('req-a'),digest('event-a'),'Foreign project','987654'):
            self.assertNotIn(secret,text)

    def test_filters_union_intersection_empty_and_scope_conflicts(self):
        both=self.report(collection_ids=['two','one','two']);self.assertEqual(both['selected_project_ids'],[self.a['project_id'],self.b['project_id']])
        only=self.report(collection_ids=['one','two'],project_ids=[self.b['project_id']]);self.assertEqual(only['total']['project_count'],1)
        self.assertEqual(only['total']['counts']['missions'],1);self.assertEqual(only['total']['time']['completed_agent_seconds_reported_subset'],25)
        unassigned=self.report(collection_ids=['unassigned']);self.assertEqual(unassigned['selected_project_ids'],[self.c['project_id']]);self.assertIsNone(unassigned['total']['time']['completed_agent_seconds_reported_subset'])
        empty=self.report(collection_ids=[]);self.assertEqual(empty['total']['project_count'],0);self.assertEqual(empty['projects'],[]);self.assertIsNone(empty['total']['time']['completed_agent_seconds_reported_subset'])
        for args in ({'collection_ids':['missing']},{'project_ids':[self.foreign['project_id']]},{'project_ids':[True]},
                     {'projects':[self.a,dict(self.a,scope_token=self.b['scope_token'])]},
                     {'projects':[self.a], 'collections':[{'id':'bad','name':'Bad','projects':[self.foreign]}]},
                     {'collections':[{'id':'bad','name':'Bad','projects':[dict(self.a,scope_token=self.b['scope_token'])]}]},
                     {'collections':[{'id':'bad','name':'/secret/path','projects':[self.a]}]},
                     {'collections':[{'id':'bad','name':'Valid','projects':[self.a],'organization_id':'fake'}]},
                     {'collections':[{'id':'unassigned','name':'False','projects':[]}]},
                     {'collections':[{'id':self.a['scope_token'],'name':'No raw token','projects':[]}]},
                     {'collections':[self.groups[0],self.groups[0]]}):
            with self.subTest(args=args),self.assertRaises(portfolio.PortfolioError):self.report(**args)
        with self.assertRaises(Conflict):self.report(projects=[dict(self.a,scope_token=self.b['scope_token'])],collections=[],collection_ids=[])

    def test_rebind_scope_no_old_fact_or_implicit_collection_membership(self):
        old=self.report()['projects'][0]['project']['registration_key'];pid=self.a['project_id']
        with self.db:self.db.execute('UPDATE projects SET path=? WHERE id=?',(str(self.root/'new-repo'),pid))
        fresh=dict(self.a,scope_token=self.db.execute('SELECT scope_token FROM projects WHERE id=?',(pid,)).fetchone()[0])
        with self.assertRaises(Conflict):self.report()
        with self.assertRaises(portfolio.PortfolioError):self.report(projects=[fresh,self.b,self.c]) # old collection ref is not current
        out=self.report(projects=[fresh],collections=[]);row=out['projects'][0]
        self.assertNotEqual(row['project']['registration_key'],old);self.assertEqual(row['counts']['missions'],0)
        self.assertEqual(row['usage']['native_reported']['receipts'],0);self.assertEqual(row['usage']['normalized_provider_export']['requests']['receipts'],0)
        self.assertIsNone(out['total']['time']['completed_agent_seconds_reported_subset'])
        self.assertNotIn('mission_history_withheld_count',json.dumps(out));self.assertNotIn('unbound_or_rebound_missions_excluded',json.dumps(out))
        # Legacy local board still preserved; this reads it from its existing view.
        self.assertEqual(project_history.page(self.db,pid,fresh['scope_token'],'tasks')['total'],1)
        with self.db:self.db.execute('UPDATE projects SET scope_token=? WHERE id=?',('a'*32,pid))
        with self.assertRaises(Conflict):self.report(projects=[fresh],collections=[])
        same_root=self.report(projects=[dict(fresh,scope_token='a'*32)],collections=[])
        self.assertEqual(same_root['total']['counts']['missions'],0);self.assertNotEqual(same_root['projects'][0]['project']['registration_key'],row['project']['registration_key'])

    def test_copy_store_key_and_delete_id_reuse(self):
        # Registration key is display identity only; copy of authorized history
        # may be readable at fresh store but key cannot be reused as identity.
        original=self.report()['projects'][0]['project']['registration_key']
        with closing(core.connect(str(self.root/'copy.db'))) as copy:
            self.db.backup(copy)
            with patch.object(time,'time',return_value=BASE+100.25):
                out=portfolio.report(copy,projects=[self.a],start_utc=BASE,end_utc=BASE+100)
            self.assertNotEqual(out['projects'][0]['project']['registration_key'],original)
        pid=self.c['project_id']
        with self.db:
            self.db.execute('DELETE FROM projects WHERE id=?',(pid,))
            self.db.execute('INSERT INTO projects(id,name,slug) VALUES(?,?,?)',(pid,'Recreated','again'))
        with self.assertRaises(Conflict):self.report(projects=[self.c],collections=[])
        new={'project_id':pid,'scope_token':self.db.execute('SELECT scope_token FROM projects WHERE id=?',(pid,)).fetchone()[0]}
        self.assertEqual(self.report(projects=[new],collections=[])['total']['project_count'],1)

    def test_limits_snapshot_time_and_no_mutation(self):
        with self.assertRaises(portfolio.PortfolioError):self.report(projects=[self.a]*21)
        with patch.object(portfolio,'MAX_ROWS',1),patch.object(project_activity_metrics,'report',wraps=project_activity_metrics.report) as call:
            with self.assertRaisesRegex(portfolio.PortfolioError,'portfolio_history_limit'):self.report()
            self.assertEqual(call.call_count,0)
            # Unselected histories do not consume the budget.
            self.assertEqual(self.report(project_ids=[self.c['project_id']])['total']['project_count'],1)
        self.assertFalse(self.db.in_transaction)
        self.db.execute('BEGIN')
        r=self.report(end_utc=BASE+300)
        self.assertTrue(self.db.in_transaction);self.assertTrue(r['window']['future_end_clipped'])
        self.assertEqual(r['window']['effective_end_utc'],BASE+100);self.assertEqual(r['window']['duration_seconds'],100)
        self.db.rollback()
        for args in ({'start_utc':True},{'end_utc':BASE},{'end_utc':BASE+0.5},{'start_utc':BASE+101,'end_utc':BASE+120},{'timezone_name':'bad zone'}):
            with self.subTest(args=args),self.assertRaises(ValueError):self.report(**args)

    def test_duplicate_stored_root_fails_closed_and_distinct_registration_names_do_not(self):
        duplicate=self.project('duplicate','Another local project')
        with self.db:
            self.db.execute('UPDATE projects SET path=? WHERE id=?',(str(self.root/'orbit-alpha'),duplicate['project_id']))
        duplicate['scope_token']=self.db.execute('SELECT scope_token FROM projects WHERE id=?',(duplicate['project_id'],)).fetchone()[0]
        with self.assertRaisesRegex(portfolio.PortfolioError,'duplicate_repository_registration'):
            self.report(projects=[self.a,duplicate],collections=[])
        self.assertEqual(self.report(projects=[self.a,self.b],collections=[])['total']['project_count'],2)

    def test_reviewed_catalog_aggregates_equivalence_not_actual_bill(self):
        catalog=tariff_catalog.official_snapshot_2026_12_25();d=tariff_catalog.digest(catalog)
        tariff_catalog.attach(self.db,catalog,d,allow_review=True)
        when=catalog['verified_at']+2
        for label,p,job,src in (('new-a',self.a,self.pa,'normalized_provider_export'),('new-b',self.b,self.pb,'normalized_provider_export'),('new-fixture',self.a,self.pa,'synthetic_fixture')):
            values=dict.fromkeys(usage._RAW_FIELDS);values.update(input_tokens=1000,output_tokens=200,cache_read_tokens=0,cache_write_total_tokens=0)
            row=dict(issuer='openai',provider='codex',account_sha256=digest('synthetic-shared-account'),event_sha256=digest(label+'event'),
                     request_sha256=digest(label+'request'),attempt_id=job['attempt_id'],scope='request',requested_model='fixture',
                     resolved_model='gpt-6.3-astra',service_tier='standard',region='global',billing_mode='api',usage_at=when,
                     observed_at=when,modality='text',semantics='openai-inclusive-v1',usage=values)
            b=dict(schema=2,source=src,project_id=p['project_id'],project_token=p['scope_token'],records=[row])
            usage.attach(self.db,b,usage.digest(b),allow_import=True)
        with patch.object(time,'time',return_value=when+2.25):
            out=portfolio.report(self.db,projects=[self.a,self.b,self.a],start_utc=when,end_utc=when+2,catalog_digest=d)
        q=out['total']['usage']['api_equivalent']
        self.assertEqual(q['provider_export']['known_subset_usd_micros'],'32000');self.assertEqual(q['provider_export']['priced_requests'],2)
        self.assertEqual(q['synthetic_fixture']['known_subset_usd_micros'],'16000');self.assertFalse(q['provider_export']['actual_billing'])
        self.assertIsNone(out['total']['usage']['total_cost_usd_micros'])
        with self.assertRaises(ValueError):self.report(projects=[],collections=[],catalog_digest=digest('missing-catalog'))

    def test_portfolio_subtotal_ignores_caller_precision(self):
        from agenthq import portfolio
        q=dict(known_subset_usd_micros='199600.123456',priced_requests=1,unpriced_requests=0)
        with localcontext() as context:
            context.prec=3
            self.assertEqual(portfolio._quote([q,q])['known_subset_usd_micros'],'399200.246912')
            self.assertIsNone(portfolio._quote([dict(q,known_subset_usd_micros=None)])['known_subset_usd_micros'])

    def test_billing_groups_only_and_unknown_quote_no_catalog(self):
        # Explicit synthetic operator grant, local account/export only.
        p=self.a;account=digest('synthetic-shared-account')
        usage.authorize_billing_account(self.db,p['project_id'],p['scope_token'],'openai',account,allow_link=True)
        line={'issuer':'openai','account_sha256':account,'line_sha256':digest('fixture-subscription'),'kind':'subscription_fee',
              'unit':'currency_micros','currency':'USD','amount_micros':7654321,'period_start':BASE,'period_end':BASE+50,
              'allocation':'account_level','attempt_id':None,'request_sha256':None}
        bundle={'schema':2,'source':'provider_billing_export','project_id':p['project_id'],'project_token':p['scope_token'],'records':[line]}
        usage.attach_billing(self.db,bundle,usage.billing_digest(bundle),allow_import=True)
        out=self.report();quote=out['total']['usage']['api_equivalent']['provider_export'];self.assertIsNone(quote['known_subset_usd_micros']);self.assertEqual(quote['unpriced_requests'],2)
        self.assertEqual(out['projects'][0]['usage']['billing']['provider_reported_groups'],1);self.assertNotIn('7654321',json.dumps(out));self.assertNotIn(account,json.dumps(out))
        self.assertIsNone(out['projects'][0]['usage']['billing']['actual_cost'])


if __name__=='__main__':unittest.main()
