"""Synthetic SQLite analytics: exact A/B/C sources, UTC boundaries, same CSV."""
import csv
from datetime import datetime,timezone
import hashlib
import io
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from agenthq import core, mission, project_analytics as a, project_activity_metrics as b, project_history as h
from agenthq import usage_normalization as u, usage_ledger, providers, run_monitor, tariff_catalog, review_queue, workbench

BASE=int(datetime(2026,12,25,tzinfo=timezone.utc).timestamp());DAY=a.DAY

def digest(label):return hashlib.sha256(label.encode()).hexdigest()

def raw(**fields):
    value=dict.fromkeys(u._RAW_FIELDS);value.update(fields);return value


class AnalyticsTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.path=Path(temp.name)/'synthetic.db';self.conn=core.connect(str(self.path));self.addCleanup(self.conn.close)
        self.pid,self.scope=self.project('orbit-private')
        self.other,self.other_scope=self.project('orbit-private-other')
        with self.conn:
            for status in ('done','drop','todo','blocked'):
                self.conn.execute('INSERT INTO tasks(project_id,title,status,created_at,done_at) VALUES(?,?,?,?,?)',
                    (self.pid,'private-title-'+status,status,'2026-01-01 10:00:00','2026-12-25 01:00:00' if status in ('done','drop') else None))
            self.conn.execute('INSERT INTO entries(project_id,ts,text) VALUES(?,?,?)',(self.pid,'2026-01-01 10:00:00','private journal note'))
            for _ in range(25):self.conn.execute('INSERT INTO tasks(project_id,title,status) VALUES(?,?,?)',(self.other,'foreign applicant','done'))
        self.mid=self.mission(self.pid)
        self.foreign_mid=self.mission(self.other)
        self.one=self.attempt(self.mid,DAY-10,DAY+20,True)
        self.two=self.attempt(self.mid,DAY+5,DAY+15,False)
        self.foreign=self.attempt(self.foreign_mid,DAY-1000,DAY+30,True)
        # Retry is a factual ordinal, not human rework; no observed runtime.
        with patch.object(time,'time',return_value=BASE+DAY+25):
            mission.requeue(self.conn,self.two['id']);self.retry=mission.claim_next(self.conn,self.mid,'private worker',task_id=self.two['id'])
        # Existing current review persistence boundary, with packet inspection
        # represented by a local synthetic fixture (no Git/code/model calls).
        c=review_queue._scope(self.conn,self.pid,self.scope,self.one['attempt_id']);state=review_queue._state(self.conn,c)
        packet=digest('synthetic packet secret id')
        fixture={'packet_sha256':packet,'state_digest':state,'packet_verdict':'pass'}
        with patch.object(review_queue,'inspect',return_value=fixture),patch.object(time,'time',return_value=BASE+DAY+30):
            review_queue.decide(self.conn,self.pid,self.scope,self.one['attempt_id'],'reviewer','reviewer private','accept','private review comment',packet,state,True)
            review_queue.decide(self.conn,self.pid,self.scope,self.one['attempt_id'],'human','human private','accept','private acceptance note',packet,state,True)
        self.now=BASE+2*DAY+100
        self.catalog=tariff_catalog.official_snapshot_2026_12_25();self.catalog_digest=tariff_catalog.digest(self.catalog)
        tariff_catalog.attach(self.conn,self.catalog,self.catalog_digest,allow_review=True)
        # Source-separated normalized requests, plus native and legacy imports.
        self.normal=self.record(self.one,usage_at=BASE+DAY-5,event='request-event',request='request1')
        self.other_record=self.record(self.foreign,usage_at=BASE+DAY-100,event='foreign-event',request='foreign-request',tokens=900000)
        self.attach(self.normal)
        self.attach(self.other_record,pid=self.other,token=self.other_scope)
        # Two aggregate exports for the same attempt across distinct issuer/account
        # domains and UTC day boundaries: range total must exclude both as ambiguous.
        self.attach(self.record(self.one,scope='attempt_aggregate',usage_at=BASE+DAY-6,event='aggregate1',account='acct1'),
                    self.record(self.one,scope='attempt_aggregate',usage_at=BASE+DAY+6,event='aggregate2',account='acct2'))
        # Same attempt observation through two ledgers must not be added.
        legacy={'provider':'openai','receipt_sha256':digest('private legacy receipt'),'attempt_id':self.one['attempt_id'],
                'reported_at':BASE+DAY+20,'input_tokens':7,'output_tokens':0,'cached_input_tokens':None,'cost_usd_micros':0}
        bundle={'schema':1,'source':'normalized_provider_export','project_id':self.pid,'project_token':self.scope,'records':[legacy]}
        usage_ledger.attach(self.conn,bundle,usage_ledger.digest(bundle))
        u.authorize_billing_account(self.conn,self.pid,self.scope,'openai',digest('private account'),allow_link=True)
        # Whole period exact request line spans midnight; USD and credits may
        # not be arbitrarily split or summed. Known literal zero is retained.
        lines=[self.billing_line('bill-line'), self.billing_line('adjustment',kind='api_adjustment',amount_micros=-5),
               self.billing_line('credit-line',kind='credit_used',unit='credit_unit_micros',currency=None,amount_micros=0,
                                 allocation='account_level',attempt_id=None,request_sha256=None)]
        bundle={'schema':2,'source':'provider_billing_export','project_id':self.pid,'project_token':self.scope,'records':lines}
        with patch.object(time,'time',return_value=self.now):u.attach_billing(self.conn,bundle,u.billing_digest(bundle),allow_import=True)

    def project(self,slug):
        with self.conn:pid=self.conn.execute('INSERT INTO projects(slug,name,path) VALUES(?,?,?)',(slug,'private display '+slug,'/private/fixture/'+slug)).lastrowid
        return pid,self.conn.execute('SELECT scope_token FROM projects WHERE id=?',(pid,)).fetchone()[0]

    def mission(self,pid):
        with patch.object(time,'time',return_value=BASE):return mission.create_mission(self.conn,pid,'private mission title')['id']

    def attempt(self,mid,lo,hi,passed):
        with patch.object(time,'time',return_value=BASE+lo):
            tid=mission.add_task(self.conn,mid,'private task title',body='private raw prompt',checks=[{'argv':['fixture','private command'], 'timeout':5}])['id']
            job=mission.claim_next(self.conn,mid,'private worker',task_id=tid,lease_seconds=2000)
            obs=run_monitor.Observation(self.conn,job);obs.start()
        with patch.object(time,'time',return_value=BASE+hi):
            obs.ping();obs.stopped(0 if passed else 1)
            providers.record_run(self.conn,job,{'provider':'codex','model':'private-model','role':'tester'},
                {'session_id':'private native provider session','outcome':'completed','events':3,'observed_terminal':True,
                 'native_usage':{'input_tokens':100,'output_tokens':11,'cached_input_tokens':2,'reasoning_output_tokens':1}})
            sha='%040x'%job['attempt_id'];mission.checkpoint(self.conn,tid,job['lease_token'],sha,'/private/fixture/worktree',summary='private checkpoint summary')
            mission.finish_attempt(self.conn,tid,job['lease_token'],'review')
            mission.record_verification(self.conn,tid,job['attempt_id'],sha,passed,[{'argv':['fixture','private command'],'exit_code':0 if passed else 1,'output':'private command output'}])
        return job

    def record(self,job,*,usage_at,event,request=None,scope='request',account='private account',tokens=12000):
        return dict(issuer='openai',provider='codex',account_sha256=digest(account),event_sha256=digest(event),
            request_sha256=digest(request) if request is not None else None,attempt_id=job['attempt_id'],scope=scope,
            requested_model='private-requested-alias',resolved_model='gpt-6.3-astra',service_tier='standard',region='global',billing_mode='api',
            usage_at=usage_at,observed_at=self.now,modality='text',semantics='openai-inclusive-v1',
            usage=raw(input_tokens=tokens,output_tokens=2000,cache_read_tokens=4000,
                      cache_write_total_tokens=7000,cache_write_30m_tokens=3000,cache_write_12h_tokens=4000,reasoning_output_tokens=400))

    def attach(self,*records,pid=None,token=None,source='normalized_provider_export'):
        bundle={'schema':2,'source':source,'project_id':pid or self.pid,'project_token':token or self.scope,'records':list(records)}
        with patch.object(time,'time',return_value=self.now):return u.attach(self.conn,bundle,u.digest(bundle),allow_import=True)

    def billing_line(self,label,**kw):
        x=dict(issuer='openai',account_sha256=digest('private account'),line_sha256=digest(label),kind='api_net',unit='currency_micros',
               currency='USD',amount_micros=100000,period_start=BASE+DAY-6,period_end=BASE+DAY+7,allocation='exact_request',
               attempt_id=self.one['attempt_id'],request_sha256=digest('request1'))
        x.update(kw);return x

    def report(self,**kw):
        args=dict(preset='custom',start_utc=BASE,end_utc=BASE+2*DAY,catalog_digest=self.catalog_digest,now=self.now)
        args.update(kw)
        with patch.object(time,'time',return_value=self.now):return a.report(self.conn,self.pid,self.scope,**args)

    def row(self,result,metric,scope='period',bucket=None):
        found=[x for x in result['rows'] if x['metric']==metric and x['scope']==scope and x['bucket']==bucket]
        self.assertEqual(len(found),1,metric);return found[0]

    def v(self,result,metric,scope='period',bucket=None):return self.row(result,metric,scope,bucket)['value']

    def test_exact_period_math_activity_and_by_day(self):
        result=self.report()
        self.assertEqual(len(result['buckets']),2);self.assertEqual(result['buckets'][0]['end_utc'],BASE+DAY)
        with patch.object(time,'time',return_value=self.now):
            canonical_b=b.report(self.conn,self.pid,self.scope,start_utc=BASE,end_utc=BASE+2*DAY,now=self.now)
        for field in ('completed_agent_seconds','completed_wall_seconds','completed_peak_concurrency','claims_in_window','retry_claims_in_window','claim_retry_fraction'):
            self.assertEqual(self.v(result,'activity.'+field),canonical_b['time'][field])
        self.assertEqual(self.v(result,'activity.completed_agent_seconds'),40)
        self.assertEqual(self.v(result,'activity.completed_wall_seconds'),30)
        self.assertEqual(self.v(result,'activity.completed_peak_concurrency'),2)
        self.assertEqual(self.v(result,'activity.retry_claims_in_window'),1)
        self.assertEqual(self.v(result,'activity.completed_agent_seconds','bucket',0),10)
        self.assertEqual(self.v(result,'activity.completed_agent_seconds','bucket',1),30)
        self.assertEqual(sum(self.v(result,'activity.completed_wall_seconds','bucket',i) for i in range(2)),30)
        self.assertIsNone(self.v(result,'effectiveness.rework_seconds'))
        self.assertIsNone(self.v(result,'effectiveness.roi'))

    def test_current_proof_acceptance_board_done_and_unknown_merge_distinct(self):
        result=self.report()
        self.assertEqual(self.v(result,'stock.board_done','current'),1)
        self.assertEqual(self.v(result,'stock.board_drop','current'),1)
        self.assertEqual(self.v(result,'stock.current_verified_tasks','current'),1)
        self.assertEqual(self.v(result,'stock.human_accepted_current','current'),1)
        self.assertEqual(self.v(result,'outcome.proof_records'),2)
        self.assertEqual(self.v(result,'outcome.proof_passed'),1)
        self.assertEqual(self.v(result,'outcome.proof_failed'),1)
        self.assertEqual(self.v(result,'outcome.proof_pass_fraction'),.5)
        self.assertEqual(self.v(result,'outcome.presently_current_human_accepted_recorded','bucket',0),0)
        self.assertEqual(self.v(result,'outcome.presently_current_human_accepted_recorded','bucket',1),1)
        self.assertIsNone(self.v(result,'outcome.all_historical_human_accepted'))
        self.assertIsNone(self.v(result,'outcome.board_completed_utc'))
        self.assertIsNone(self.v(result,'stock.merged_changes','current'))
        # Change proof context: old human acceptance must become unknown.
        with self.conn:self.conn.execute('UPDATE mission_attempts SET checkpoint_sha=? WHERE id=?',('f'*40,self.one['attempt_id']))
        result=self.report();self.assertEqual(self.v(result,'stock.human_accepted_current','current'),0)
        self.assertEqual(self.v(result,'stock.current_verified_tasks','current'),0)
        self.assertEqual(self.v(result,'outcome.proof_records'),2)
        self.assertEqual(self.v(result,'stock.current_review_decision_unknown','current'),1)

    def test_current_changes_and_review_validation_cap_are_not_history(self):
        three=self.attempt(self.mid,DAY+35,DAY+40,False)
        context=review_queue._scope(self.conn,self.pid,self.scope,three['attempt_id']);state=review_queue._state(self.conn,context)
        packet=digest('second packet');fixture={'packet_sha256':packet,'state_digest':state,'packet_verdict':'fail'}
        with patch.object(review_queue,'inspect',return_value=fixture),patch.object(time,'time',return_value=BASE+DAY+41):
            review_queue.decide(self.conn,self.pid,self.scope,three['attempt_id'],'reviewer','reviewer private','changes','private comment',packet,state,True)
            review_queue.decide(self.conn,self.pid,self.scope,three['attempt_id'],'human','human private','changes','private comment',packet,state,True)
        result=self.report()
        self.assertEqual(self.v(result,'stock.human_accepted_current','current'),1)
        self.assertEqual(self.v(result,'stock.human_changes_requested_current','current'),1)
        self.assertEqual(self.v(result,'outcome.presently_current_human_changes_recorded','bucket',1),1)
        with patch.object(a,'MAX_REVIEW_VALIDATIONS',1):limited=self.report()
        self.assertEqual(limited['coverage']['review_candidates_unchecked'],1)
        self.assertEqual(self.v(limited,'stock.review_validations_performed','current'),1)
        self.assertEqual(self.v(limited,'stock.current_review_decision_unknown','current'),1)
        self.assertEqual(self.v(limited,'stock.human_changes_requested_current','current'),1)
        self.assertIsNone(self.v(limited,'effectiveness.rework_seconds'))

    def test_fractional_live_clock_does_not_invalidate_current_partial_second_ping(self):
        with patch.object(time,'time',return_value=BASE+DAY+25):
            obs=run_monitor.Observation(self.conn,self.retry);obs.start()
        with patch.object(time,'time',return_value=self.now+.50):obs.ping()
        with patch.object(time,'time',return_value=self.now+.75):
            result=a.report(self.conn,self.pid,self.scope,preset='7d')
        self.assertEqual(result['observed_at'],self.now+.75)
        self.assertEqual(result['window']['end_utc'],self.now)
        self.assertEqual(self.v(result,'coverage.activity_invalid_runtime_attempts'),0)
        self.assertEqual(self.v(result,'coverage.activity_open_runtime_attempts'),1)

    def test_usage_price_source_separation_overlap_and_period_only_billing(self):
        result=self.report()
        with patch.object(time,'time',return_value=self.now):canonical_c=u.report(self.conn,self.pid,self.scope,start_at=BASE,end_at=BASE+2*DAY,catalog_digest=self.catalog_digest)
        native=self.v(result,'usage.native_reported.input_total.known_subset');self.assertEqual(native,200)
        self.assertEqual(native,canonical_c['native_reported']['fields']['input_total']['reported_subset_sum'])
        self.assertEqual(self.v(result,'usage.legacy_operator_import.input_total.known_subset'),7)
        self.assertEqual(self.v(result,'usage.legacy_operator_import.reported_cost.known_subset'),0)
        self.assertTrue(self.row(result,'usage.legacy_operator_import.reported_cost.known_subset')['known'])
        self.assertEqual(self.v(result,'usage.provider_export_requests.input_total.known_subset'),12000)
        self.assertEqual(self.v(result,'api_equivalent.provider_export.known_subset'),'199600')
        self.assertIsNone(self.v(result,'usage.provider_export_aggregates.input_total.known_subset'))
        self.assertEqual(result['coverage']['usage_bucket_suppressed_lanes'],['provider_export_aggregates'])
        for i in range(2):
            row=self.row(result,'usage.provider_export_aggregates.input_total.known_subset','bucket',i)
            self.assertIsNone(row['value']);self.assertEqual(row['note'],'whole_window_overlap_ambiguous')
        self.assertIsNone(self.v(result,'usage.total_tokens'));self.assertIsNone(self.v(result,'usage.total_cost'))
        self.assertEqual(self.v(result,'coverage.usage_overlap_attempts'),1)
        self.assertEqual(len(result['billing_groups']),3)
        bill=[r for r in result['rows'] if r['metric'].startswith('billing.provider_reported.') and r['metric'].endswith('.known_subset')]
        self.assertEqual(sorted(r['value'] for r in bill),[-5,0,100000]);self.assertTrue(all(r['scope']=='period' for r in bill))
        self.assertTrue(all(not g['authenticated_billing'] for g in result['billing_groups']))
        self.assertEqual({g['unit'] for g in result['billing_groups']},{'USD_micros','credit_unit_micros'})
        partial=self.report(start_utc=BASE+DAY,end_utc=BASE+2*DAY)
        self.assertEqual(self.v(partial,'billing.excluded_window_partial_lines'),3)
        self.assertEqual(partial['billing_groups'],[])

    def test_csv_same_rows_every_cell_and_masked_no_raw_ids(self):
        result=self.report();same=self.report()
        self.assertEqual(result,same)
        csv_rows=list(csv.DictReader(io.StringIO(result['csv'])))
        self.assertEqual(len(csv_rows),len(result['rows']))
        for data,row in zip(csv_rows,result['rows']):
            self.assertEqual(data['project_ref'],result['project_ref'])
            self.assertEqual(data['observed_at'],str(result['observed_at']))
            for k,v in row.items():self.assertEqual(data[k],'' if v is None else str(v))
        text=json.dumps(result)
        for secret in (self.scope,self.other_scope,'/private/','private raw prompt','private command','private display',
                       'private task title','private worker','private native provider session','private journal note',
                       'private review comment','private acceptance note','private-requested-alias','private-model',
                       digest('private account'),digest('request1'),digest('request-event'),self.catalog_digest,
                       digest('synthetic packet secret id'),digest('private legacy receipt')):
            self.assertNotIn(secret,text)
        self.assertNotIn('project_id',result);self.assertNotIn('scope_token',result)
        self.assertTrue(any(r['scope']=='bucket' for r in csv_rows))
        self.assertFalse(any(r['scope']=='bucket' and r['metric'].startswith('billing.') for r in csv_rows))

    def test_presets_custom_clipped_half_open_and_readonly(self):
        before=self.conn.total_changes;dump='\n'.join(self.conn.iterdump())
        for preset,days in a.PRESETS.items():
            out=self.report(preset=preset,start_utc=None,end_utc=None,catalog_digest=None)
            self.assertEqual(out['window']['duration_seconds'],days*DAY);self.assertLessEqual(len(out['buckets']),a.MAX_BUCKETS)
            self.assertEqual(out['buckets'][0]['start_utc'],out['window']['start_utc'])
            self.assertEqual(out['buckets'][-1]['end_utc'],out['window']['end_utc'])
            self.assertTrue(all(x['end_utc']==y['start_utc'] for x,y in zip(out['buckets'],out['buckets'][1:])))
        clipped=self.report(end_utc=self.now+100);self.assertTrue(clipped['window']['future_end_clipped'])
        self.assertEqual(clipped['window']['end_utc'],self.now)
        # At exact boundary a request on the preceding day is excluded.
        after=self.report(start_utc=BASE+DAY,end_utc=BASE+2*DAY)
        self.assertIsNone(self.v(after,'usage.provider_export_requests.input_total.known_subset'))
        for params in ({'preset':'bogus'}, {'start_utc':self.now,'end_utc':self.now+1}, {'start_utc':BASE+DAY,'end_utc':BASE},
                       {'start_utc':True}, {'preset':'7d'}, {'now':float(self.now)}):
            with self.subTest(params=params),self.assertRaises(a.AnalyticsError):self.report(**params)
        self.assertEqual(self.conn.total_changes,before);self.assertEqual('\n'.join(self.conn.iterdump()),dump)
        self.assertFalse(self.conn.in_transaction)
        self.conn.execute('BEGIN');self.report();self.assertTrue(self.conn.in_transaction);self.conn.rollback()
        with self.assertRaises(workbench.Conflict):a.report(self.conn,self.pid,self.other_scope,now=self.now)

    def test_unknown_empty_and_stale_scope_denied(self):
        pid,scope=self.project('empty-analytics')
        report=a.report(self.conn,pid,scope,preset='7d',now=self.now)
        self.assertEqual(self.v(report,'stock.tasks','current'),0)
        self.assertIsNone(self.v(report,'activity.completed_agent_seconds'))
        self.assertIsNone(self.v(report,'usage.native_reported.input_total.known_subset'))
        self.assertIsNone(self.v(report,'outcome.proof_pass_fraction'))
        self.assertEqual(report['billing_groups'],[])
        with self.conn:self.conn.execute('UPDATE projects SET path=? WHERE id=?',('/private/rebound',self.pid))
        with self.assertRaises(workbench.Conflict):self.report()


if __name__=='__main__':unittest.main()
