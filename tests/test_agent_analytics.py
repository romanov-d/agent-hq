"""Actual owner-local CLI parity on registered disposable Git and SQLite.

Only synthetic receipt values and ordinary committed local unit checks; no
provider access, keys, API calls or external repository/network operations.
"""
import csv
import io
import json
from pathlib import Path
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from agenthq import (agent_cli, core, mission, proof, providers, run_monitor,
                     server, tariff_catalog, usage_ledger, usage_normalization as usage)
from test_usage_normalization import h, token_sample
import test_proof as fixture

ROOT=Path(__file__).resolve().parents[1]


class AgentAnalytics(unittest.TestCase):
    git=fixture.Proof.git

    def setUp(self):
        if not shutil.which('git'):self.skipTest('local Git required')
        temp=tempfile.TemporaryDirectory(prefix='agenthq-analytics-cli-');self.addCleanup(temp.cleanup)
        self.root=Path(temp.name).resolve();self.db=self.root/'owner.sqlite';self.home=self.root/'home';self.home.mkdir()
        self.repo=self.repo_at('selected');self.foreign=self.repo_at('other');self.sub=self.repo/'sub';self.sub.mkdir()
        self.conn=core.connect(str(self.db));self.addCleanup(self.conn.close)
        self.a=core.register(self.conn,str(self.repo),name='Selected private fixture')
        self.other=core.register(self.conn,str(self.foreign),name='Foreign private fixture')
        self.pid=self.a['id'];self.token=self.current_token(self.pid);self.foreign_token=self.current_token(self.other['id'])
        self.now=int(time.time());self.start=self.now-300;self.end=self.now-10
        for i in range(3):core.add_task(self.conn,'Private foreign board task',self.other['id'])
        core.add_task(self.conn,'Raw private current board task',self.pid)
        core.log(self.conn,'Raw private journal text',project_id=self.pid)
        # Actual distinct Git registration and independent local proof. Provider
        # token observation below is only a typed synthetic fixture record.
        self.job=self.attempt(self.repo,self.pid,self.start+40,self.start+70,observed_tokens=100)
        self.foreign_job=self.attempt(self.foreign,self.other['id'],self.start+50,self.start+95,observed_tokens=900000)
        self.catalog_digest=self.catalog()
        self.attach_usage(self.job,self.pid,self.token,'fixture-request',12000)
        self.attach_usage(self.foreign_job,self.other['id'],self.foreign_token,'foreign-request',120000)
        legacy={'provider':'openai','receipt_sha256':h('legacy-fixture-receipt'),'attempt_id':self.job['attempt_id'],
                'reported_at':self.start+85,'input_tokens':7,'output_tokens':0,'cached_input_tokens':None,'cost_usd_micros':0}
        bundle={'schema':1,'source':'normalized_provider_export','project_id':self.pid,'project_token':self.token,'records':[legacy]}
        usage_ledger.attach(self.conn,bundle,usage_ledger.digest(bundle))
        self.account=h('opaque-fixture-account')
        usage.authorize_billing_account(self.conn,self.pid,self.token,'openai',self.account,allow_link=True)
        line=dict(issuer='openai',account_sha256=self.account,line_sha256=h('synthetic-billing-line'),kind='credit_used',
                  unit='credit_unit_micros',currency=None,amount_micros=0,period_start=self.start+1,period_end=self.start+100,
                  allocation='account_level',attempt_id=None,request_sha256=None)
        bundle={'schema':2,'source':'synthetic_billing_fixture','project_id':self.pid,'project_token':self.token,'records':[line]}
        usage.attach_billing(self.conn,bundle,usage.billing_digest(bundle),allow_import=True)

    def current_token(self,pid):
        return self.conn.execute('SELECT scope_token FROM projects WHERE id=?',(pid,)).fetchone()[0]

    def repo_at(self,name):
        repo=self.root/name;repo.mkdir();self.git(repo,'init','-q')
        self.git(repo,'config','user.name','Local fixture');self.git(repo,'config','user.email','fixture@localhost')
        (repo/'README.md').write_text('ordinary local test fixture\n')
        self.git(repo,'add','.');self.git(repo,'commit','-qm','Baseline')
        return repo

    def attempt(self,repo,pid,start,end,*,observed_tokens):
        with patch.object(time,'time',return_value=start):
            mid=mission.create_mission(self.conn,pid,'Raw private mission title')['id']
            tid=mission.add_task(self.conn,mid,'Raw private task title',body='Raw private prompt',
                checks=[{'argv':fixture.PYUNIT,'timeout':10}])['id']
            job=mission.claim_next(self.conn,mid,'Raw private fixture worker',task_id=tid)
            obs=run_monitor.Observation(self.conn,job);obs.start()
        name='m%d-t%d-a%d'%(mid,tid,job['attempt_id']);tree=self.root/name
        self.git(repo,'worktree','add','-qb','agent-hq/'+name,str(tree))
        (tree/'tests').mkdir();(tree/'tests'/'test_fixture.py').write_text('import unittest\nclass Test(unittest.TestCase):\n def test_green(self): self.assertEqual(4,2+2)\n')
        self.git(tree,'add','.');self.git(tree,'commit','-qm','Fixture check')
        sha=self.git(tree,'rev-parse','HEAD')
        with patch.object(time,'time',return_value=end):
            obs.ping();obs.stopped(0,scope='synthetic_cooperative')
            providers.record_run(self.conn,job,{'provider':'codex','model':'raw-private-model'},
                {'session_id':'Raw private native session','outcome':'completed','events':3,'observed_terminal':True,
                 'native_usage':{'input_tokens':observed_tokens,'output_tokens':0,'cached_input_tokens':None,'reasoning_output_tokens':0}})
            mission.checkpoint(self.conn,tid,job['lease_token'],sha,str(tree),summary='Raw private checkpoint')
            mission.finish_attempt(self.conn,tid,job['lease_token'],'review')
        with patch.object(time,'time',return_value=end+1):
            self.assertEqual(proof.verify_task(self.conn,tid,allow_execute=True)['status'],'verified')
        return job

    def catalog(self):
        # Explicit test-only historical rate, not a vendor price claim.
        entry=dict(issuer='openai',model='fixture-model',service_tier='standard',region='global',modality='text',currency='USD',
                   effective_from=self.start-1,effective_to=None,context_min=0,context_max=10**9,
                   rates_micros_per_million={k:1000000 for k in tariff_catalog.OPENAI_FIELDS},
                   source_url='https://developers.openai.com/api/docs/pricing',rate_basis='published')
        catalog=dict(schema=tariff_catalog.SCHEMA,version='synthetic-test-only',verified_at=self.start-1,entries=[entry])
        digest=tariff_catalog.digest(catalog);tariff_catalog.attach(self.conn,catalog,digest,allow_review=True)
        return digest

    def attach_usage(self,job,pid,token,req,count):
        tokens=token_sample();tokens['input_tokens']=count
        item=dict(issuer='openai',provider='codex',account_sha256=h('opaque-fixture-account'),event_sha256=h(req+'-event'),
                  request_sha256=h(req),attempt_id=job['attempt_id'],scope='request',requested_model='raw-private-request-alias',
                  resolved_model='fixture-model',service_tier='standard',region='global',billing_mode='api',usage_at=self.start+60,
                  observed_at=self.now-5,modality='text',semantics='openai-inclusive-v1',usage=tokens)
        bundle=dict(schema=2,source='synthetic_fixture',project_id=pid,project_token=token,records=[item])
        usage.attach(self.conn,bundle,usage.digest(bundle),allow_import=True)

    def cli(self,*args,ok=True,where=None,db=None):
        env={'HOME':str(self.home),'PATH':os.environ['PATH'],'GIT_CONFIG_NOSYSTEM':'1','GIT_CONFIG_GLOBAL':os.devnull,
             'GIT_TERMINAL_PROMPT':'0','PYTHONDONTWRITEBYTECODE':'1','AGENTHQ_DB':str(db or self.db)}
        if os.environ.get('TMPDIR'):env['TMPDIR']=os.environ['TMPDIR']
        result=subprocess.run([sys.executable,str(ROOT/'bin'/'agent-hq'),*args],cwd=where or self.sub,env=env,
                              text=True,capture_output=True,timeout=60)
        self.assertEqual(result.returncode==0,ok,result.stderr)
        if not ok:self.assertEqual(result.stdout,'')
        return result.stdout if ok else result.stderr

    def command(self,*args,**kw):return self.cli('agent','analytics',*args,**kw)
    def period(self):return ('--preset','custom','--start-utc',str(self.start),'--end-utc',str(self.end),'--catalog-digest',self.catalog_digest)

    def dashboard(self,observed,*,pid=None,token=None,catalog=True,preset='custom'):
        fields=dict(action='project_analytics_report',project_id=pid or self.pid,project_token=token or self.token,preset=preset)
        if preset=='custom':fields.update(start_utc=self.start,end_utc=self.end)
        if catalog:fields['catalog_digest']=self.catalog_digest
        # Observe the same clock/snapshot for the actual dashboard action;
        # CLI itself never accepts a caller-controlled observation time.
        with patch.object(time,'time',return_value=observed):return server._apply_action(self.conn,fields)

    @staticmethod
    def rows(report):return {r['metric']:r for r in report['rows'] if r['scope']=='period'}

    def assert_private(self,text):
        for marker in ('Raw private','Raw-private','raw-private','Foreign private','Private foreign',str(self.repo),str(self.foreign),str(self.db),
                       self.token,self.foreign_token,self.account,h('fixture-request'),h('foreign-request'),self.catalog_digest):
            self.assertNotIn(marker,text)

    def test_exact_dashboard_snapshot_math_and_direct_csv(self):
        before='\n'.join(self.conn.iterdump());before_file=self.db.read_bytes()
        command=self.command(*self.period());self.assert_private(command)
        result=json.loads(command);report=result['analytics']
        self.assertTrue(result['read_only']);self.assertEqual(result['schema'],'agenthq.agent-analytics/v1')
        self.assertEqual(result['project']['id'],self.pid)
        self.assertEqual(report,self.dashboard(report['observed_at']))
        period=self.rows(report)
        self.assertEqual(period['activity.completed_agent_seconds']['value'],30)
        self.assertEqual(period['outcome.proof_passed']['value'],1)
        self.assertEqual(period['usage.native_reported.input_total.known_subset']['value'],100)
        self.assertEqual(period['usage.legacy_operator_import.input_total.known_subset']['value'],7)
        self.assertEqual(period['usage.synthetic_requests.input_total.known_subset']['value'],12000)
        self.assertEqual(period['api_equivalent.synthetic_fixture.known_subset']['value'],'14000')
        self.assertEqual(period['usage.legacy_operator_import.reported_cost.known_subset']['value'],0)
        self.assertTrue(period['usage.legacy_operator_import.reported_cost.known_subset']['known'])
        for metric in ('usage.total_tokens','usage.total_cost','api_equivalent.provider_export.known_subset'):
            self.assertIsNone(period[metric]['value']);self.assertFalse(period[metric]['known'])
        self.assertFalse(report['coverage']['authenticated_billing'])
        minted=[r for r in period.values() if r['metric'].startswith('billing.synthetic_fixture.credit_used.') and r['metric'].endswith('.known_subset')]
        self.assertEqual([r['value'] for r in minted],[0]);self.assertEqual(len(report['billing_groups']),1)
        self.assertFalse(report['billing_groups'][0]['authenticated_billing'])
        self.assert_private(report['csv'])
        # Direct CSV is a new observation, not a reconstruction of preceding JSON.
        text=self.command(*self.period(),'--format','csv','--expect-registration',result['project']['registration_digest'])
        csv_rows=list(csv.DictReader(io.StringIO(text)));self.assertGreater(len(csv_rows),0)
        self.assertEqual(text,self.dashboard(float(csv_rows[0]['observed_at']))['csv']);self.assert_private(text)
        self.assertEqual(len(list(csv.DictReader(io.StringIO(report['csv'])))),len(report['rows']))
        self.assertEqual(self.db.read_bytes(),before_file);self.assertEqual('\n'.join(self.conn.iterdump()),before)
        # Legacy report still has its original API, not the new snapshot envelope.
        legacy=json.loads(self.cli('usage','report','--project-id',str(self.pid),'--project-token',self.token))
        self.assertEqual(legacy,usage_ledger.report(self.conn,self.pid,self.token))

    def test_period_validation_archive_scope_and_registration_fence(self):
        first=json.loads(self.command('--preset','7d'))
        ref=first['project']['registration_digest']
        self.assertEqual(first['analytics'],self.dashboard(first['analytics']['observed_at'],preset='7d',catalog=False))
        for preset,days in (('30d',30),('90d',90)):
            data=json.loads(self.command('--preset',preset,'--expect-registration',ref))['analytics']
            self.assertEqual(data,self.dashboard(data['observed_at'],preset=preset,catalog=False))
            self.assertEqual(data['window']['duration_seconds'],days*86400)
        clipped=json.loads(self.command('--preset','custom','--start-utc',str(self.start),'--end-utc',str(self.now+300)))['analytics']
        self.assertTrue(clipped['window']['future_end_clipped'])
        self.assertEqual(clipped['window']['end_utc'],int(clipped['observed_at']))
        for args in (('--preset','custom'),('--preset','30d','--start-utc','1','--end-utc','2'),
                     ('--preset','custom','--start-utc',str(self.end),'--end-utc',str(self.start)),
                     ('--catalog-digest','unknown'),('--catalog-digest','0'*64),('--expect-registration','0'*64),('--now','1')):
            self.command(*args,ok=False)
        other=json.loads(self.command(*self.period(),where=self.foreign))
        self.assertEqual(self.rows(other['analytics'])['usage.native_reported.input_total.known_subset']['value'],900000)
        self.command('--expect-registration',ref,where=self.foreign,ok=False)
        copied=self.root/'copied.sqlite'
        with sqlite3.connect(str(copied)) as out:self.conn.backup(out)
        self.command('--expect-registration',ref,db=copied,ok=False)
        nested=self.sub/'unregistered';nested.mkdir();self.git(nested,'init','-q')
        self.command(where=nested,ok=False)
        self.cli('-p',str(self.other['id']),'agent','analytics',ok=False)
        missing=self.root/'missing.sqlite';self.command(db=missing,ok=False);self.assertFalse(missing.exists())
        # Current archived project is explicit; nothing else included.
        with self.conn:self.conn.execute("UPDATE projects SET status='archive' WHERE id=?",(self.pid,))
        self.command(ok=False)
        archived=json.loads(self.command('--include-archived',*self.period()))
        self.assertEqual(archived['project']['status'],'archive');self.assertEqual(archived['project']['id'],self.pid)
        self.assertEqual(archived['analytics'],self.dashboard(archived['analytics']['observed_at']))
        # Normal owner re-registration creates a new binding, never old mission proof/usage.
        replacement=self.repo_at('replacement')
        with self.conn:self.conn.execute("UPDATE projects SET path=?,status='active' WHERE id=?",(str(replacement),self.pid))
        self.command('--expect-registration',ref,where=replacement,ok=False)
        self.command(where=self.repo,ok=False)
        fresh=json.loads(self.command(*self.period(),where=replacement));self.assertNotEqual(fresh['project']['registration_digest'],ref)
        p=self.rows(fresh['analytics']);self.assertIsNone(p['usage.native_reported.input_total.known_subset']['value'])
        self.assertEqual(p['outcome.proof_passed']['value'],0);self.assertEqual(fresh['analytics']['billing_groups'],[])

    def test_current_status_changes_after_snapshot_are_not_silently_displayed(self):
        # Ordinary concurrent owner archiving after the report was computed.
        # SQLite WAL permits the other connection to commit during the read.
        original=agent_cli.build_analytics
        def changed(conn,cwd,**options):
            value=original(conn,cwd,**options)
            with self.conn:self.conn.execute("UPDATE projects SET status='archive' WHERE id=?",(self.pid,))
            return value
        with patch.object(agent_cli,'build_analytics',side_effect=changed):
            with self.assertRaisesRegex(agent_cli.AgentBriefError,'Project status changed'):
                agent_cli.read_analytics(self.db,self.sub)
        archived=json.loads(self.command('--include-archived'))
        self.assertEqual(archived['project']['status'],'archive')

    def test_catalog_discovers_analytics_without_creating_store(self):
        missing=self.root/'not-created.sqlite'
        data=json.loads(self.cli('agent','commands',db=missing));self.assertFalse(missing.exists())
        item,=[x for x in data['surfaces'] if x['surface']=='Project Analytics']
        self.assertEqual(item['coverage'],'available');self.assertIn('agent-hq agent analytics',item['commands'])
        helptext=self.cli('agent','analytics','--help',db=missing)
        for arg in ('--preset','--catalog-digest','--include-archived','--format','--expect-registration'):self.assertIn(arg,helptext)
        self.assertFalse(missing.exists())


if __name__=='__main__':unittest.main()
