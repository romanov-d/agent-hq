"""Offline local team scope and comparable analytics, no account or remote calls."""
from contextlib import closing,redirect_stdout,redirect_stderr
from pathlib import Path
from unittest.mock import patch
from io import StringIO
import csv
import json
import tempfile
import time
import unittest

from agenthq import core, mission, project_analytics as project, run_monitor
from agenthq import team_access as access, team_analytics as team, usage_normalization as usage

DAY=86400
NOW=1798200000


class TeamAnalyticsTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.path=Path(tmp.name)/'fixture.db'
        self.conn=core.connect(str(self.path));self.addCleanup(self.conn.close)
        self.assertEqual(self.conn.execute('PRAGMA journal_mode=WAL').fetchone()[0],'wal')
        self.a=self.make_project('first',10);self.b=self.make_project('second',30);self.c=self.make_project('foreign',60)
        self.admin=access.bootstrap(self.conn,'org-a',owner_authorized=True,now=NOW-400)
        self.foreign=access.bootstrap(self.conn,'org-b',owner_authorized=True,now=NOW-400)
        for org,owner,refs in [('org-a',self.admin,[self.a,self.b]),('org-b',self.foreign,[self.c])]:
            for pid,token in refs:access.register_project(self.conn,owner['credential'],org,pid,token,owner_authorized=True,now=NOW-380)
        self.viewer=self.member('viewer',[self.a,self.b])
        self.narrow=self.member('operator',[self.a])

    def make_project(self,label,duration):
        with self.conn:
            pid=self.conn.execute('INSERT INTO projects(slug,name,path) VALUES(?,?,?)',(label,'secret label '+label,'/private/fixture/'+label)).lastrowid
            token=self.conn.execute('SELECT scope_token FROM projects WHERE id=?',(pid,)).fetchone()[0]
            self.conn.execute('INSERT INTO tasks(project_id,title,status) VALUES(?,?,?)',(pid,'legacy private board title '+label,'done'))
        with patch.object(time,'time',return_value=NOW-120):
            mid=mission.create_mission(self.conn,pid,'private mission '+label)['id']
            tid=mission.add_task(self.conn,mid,'fixture task',checks=[{'argv':['fixture'],'timeout':2}])['id']
            job=mission.claim_next(self.conn,mid,'fixture worker',task_id=tid,lease_seconds=300)
            obs=run_monitor.Observation(self.conn,job);obs.start()
        with patch.object(time,'time',return_value=NOW-120+duration):
            obs.ping();obs.stopped(0);sha='%040x'%job['attempt_id'];mission.checkpoint(self.conn,tid,job['lease_token'],sha,'/private/fixture')
            mission.finish_attempt(self.conn,tid,job['lease_token'],'review')
            mission.record_verification(self.conn,tid,job['attempt_id'],sha,True,[{'argv':['fixture'],'exit_code':0}])
        return pid,token

    def member(self,role,refs):
        invite=access.invite(self.conn,self.admin['credential'],'org-a',role,
            project_grants=[dict(project_id=p,scope_token=t,role=role) for p,t in refs],now=NOW-370)
        return access.activate(self.conn,'org-a',invite['invitation'],now=NOW-360)

    @staticmethod
    def ref(item):
        return dict(project_id=item[0],registration_digest=access._project_digest(item[1]))

    def report(self,user=None,refs=None,**kw):
        user=self.viewer if user is None else user
        refs=[self.ref(self.a),self.ref(self.b)] if refs is None else refs
        with patch.object(time,'time',return_value=NOW+0.5):
            return team.report(self.conn,user['credential'],'org-a',project_refs=refs,**kw)

    def test_comparable_project_values_no_cross_project_totals_or_billing(self):
        before=self.conn.total_changes
        with patch.object(usage,'_billing_report',side_effect=AssertionError('billing may not be read')),patch.object(usage,'_legacy',side_effect=AssertionError('legacy receipts may not be read')):
            r=self.report(refs=[self.ref(self.b),self.ref(self.a),self.ref(self.a)],preset='custom',start_utc=NOW-DAY,end_utc=NOW+DAY)
        self.assertEqual(r['schema'],team.SCHEMA)
        self.assertIsNone(r['totals']);self.assertEqual(r['selected_projects'],2)
        self.assertEqual(r['observed_at'],NOW+0.5);self.assertTrue(r['window']['future_end_clipped'])
        self.assertEqual([p['project_id'] for p in r['projects']],[self.a[0],self.b[0]])
        for p,expected in zip(r['projects'],[10,30]):
            s=p['report'];self.assertEqual(s['window'],r['window']);self.assertEqual(s['observed_at'],r['observed_at'])
            metrics={row['metric']:row['value'] for row in s['rows'] if row['scope']=='period'}
            self.assertEqual(metrics['activity.completed_agent_seconds'],expected)
            self.assertEqual(metrics['outcome.proof_passed'],1)
            self.assertIsNone(metrics['usage.total_tokens']);self.assertIsNone(metrics['effectiveness.roi'])
            self.assertNotIn('stock.tasks',{row['metric'] for row in s['rows']})
            self.assertNotIn('stock.unbound_or_rebound_missions_withheld',{row['metric'] for row in s['rows']})
            self.assertFalse(any('legacy_operator_import' in row['metric'] or row['metric'].startswith('billing.') or
                                 'unbound_or_rebound' in row['metric'] for row in s['rows']))
            self.assertEqual(s['billing_groups'],[])
            rows=list(csv.DictReader(StringIO(s['csv'])))
            self.assertEqual(len(rows),len(s['rows']))
            for csvrow,row in zip(rows,s['rows']):
                self.assertEqual(csvrow['metric'],row['metric'])
                self.assertEqual(csvrow['value'],str(row['value']) if row['known'] else '')
        raw=json.dumps(r)
        for secret in (self.a[1],self.b[1],self.c[1],self.viewer['credential'],self.viewer['member_id'],self.ref(self.c)['registration_digest'],
                       'secret label','private mission','legacy private','/private/fixture'):
            self.assertNotIn(secret,raw)
        self.assertEqual(self.conn.total_changes,before)
        self.assertFalse(self.conn.in_transaction)

    def test_all_grants_checked_before_any_analytics(self):
        bad_refs=([self.ref(self.a),self.ref(self.b)],[self.ref(self.a),self.ref(self.c)],
                  [dict(project_id=self.a[0],registration_digest=self.ref(self.b)['registration_digest'])])
        with patch.object(project,'report',side_effect=AssertionError('unauthorized selection must not compute')):
            for refs in bad_refs:
                with self.assertRaisesRegex(access.AccessDenied,'^Team analytics access denied\\.$'):
                    self.report(self.narrow,refs)
            with self.assertRaises(access.AccessDenied):self.report(self.admin,[self.ref(self.a)])
            with self.assertRaises(access.AccessDenied):self.report(self.foreign,[self.ref(self.c)])
        with self.assertRaises(access.AccessDenied):self.report(dict(credential='bogus'),[])
        self.assertEqual(self.report(self.narrow,[])['projects'],[])
        with self.assertRaisesRegex(ValueError,'granted project'):self.report(self.narrow,[],catalog_digest='a'*64)

    def test_project_roles_member_revocation_and_no_client_auth_flags(self):
        for role in ('viewer','reviewer','operator','admin'):
            member=self.member(role,[self.b])
            self.assertEqual(self.report(member,[self.ref(self.b)])['selected_projects'],1)
            with self.assertRaises(access.AccessDenied):self.report(member,[self.ref(self.a)])
        access.change_project_role(self.conn,self.admin['credential'],'org-a',*self.b,self.viewer['member_id'],None,now=NOW)
        self.assertEqual(self.report(self.viewer,[self.ref(self.a)])['selected_projects'],1)
        with self.assertRaises(access.AccessDenied):self.report(self.viewer,[self.ref(self.a),self.ref(self.b)])
        access.revoke_member(self.conn,self.admin['credential'],'org-a',self.viewer['member_id'],now=NOW)
        with self.assertRaises(access.AccessDenied):self.report(self.viewer,[self.ref(self.a)])
        with self.assertRaises(TypeError):
            self.report(self.narrow,[self.ref(self.a)],now=NOW-1000)

    def test_revocations_expiry_and_rebind(self):
        access.revoke_access(self.conn,self.narrow['credential'],'org-a',now=NOW)
        with self.assertRaises(access.AccessDenied):self.report(self.narrow,[self.ref(self.a)])
        with patch.object(time,'time',return_value=NOW+90000):
            with self.assertRaises(access.AccessDenied):team.report(self.conn,self.viewer['credential'],'org-a',project_refs=[self.ref(self.a)])
        with self.conn:
            self.conn.execute('UPDATE projects SET path=? WHERE id=?',('/fixture/replacement',self.a[0]))
        newtoken=self.conn.execute('SELECT scope_token FROM projects WHERE id=?',(self.a[0],)).fetchone()[0]
        self.assertNotEqual(newtoken,self.a[1])
        with self.assertRaises(access.AccessDenied):self.report(self.viewer,[self.ref(self.a)])
        new=(self.a[0],newtoken)
        access.register_project(self.conn,self.admin['credential'],'org-a',*new,owner_authorized=True,now=NOW)
        with self.assertRaises(access.AccessDenied):self.report(self.viewer,[self.ref(new)])
        access.change_project_role(self.conn,self.admin['credential'],'org-a',*new,self.viewer['member_id'],'viewer',now=NOW)
        s=self.report(self.viewer,[self.ref(new)])['projects'][0]['report']
        self.assertEqual(next(row['value'] for row in s['rows'] if row['metric']=='stock.missions'),0)
        self.assertNotIn('stock.tasks',{row['metric'] for row in s['rows']})
        self.assertFalse(any('unbound_or_rebound' in row['metric'] for row in s['rows']))

    def test_budgets_and_existing_transaction_rejected(self):
        with patch.object(team,'MAX_HISTORY_ROWS',1),patch.object(project,'report',side_effect=AssertionError('preflight')):
            with self.assertRaisesRegex(ValueError,'history limit'):self.report()
        with patch.object(team,'MAX_OUTPUT_ROWS',1):
            with self.assertRaisesRegex(ValueError,'output limit'):self.report()
        self.conn.execute('BEGIN');before=self.conn.total_changes
        with self.assertRaisesRegex(ValueError,'fresh read snapshot'):self.report(self.narrow,[self.ref(self.a)])
        self.assertTrue(self.conn.in_transaction);self.assertEqual(before,self.conn.total_changes)
        with self.assertRaises(ValueError):self.report(refs=[self.ref(self.a)]*9)
        self.assertTrue(self.conn.in_transaction);self.conn.rollback()

    def test_pinned_snapshot_cannot_reauthorize_a_revoked_grant(self):
        self.conn.execute('BEGIN')
        self.conn.execute('SELECT COUNT(*) FROM team_access_grants').fetchone()
        with closing(core.connect(str(self.path))) as writer:
            access.change_project_role(writer,self.admin['credential'],'org-a',*self.a,self.narrow['member_id'],None,now=NOW)
        # Proof the old snapshot still sees its previously authorized grant.
        access.authorize_in_transaction(self.conn,self.narrow['credential'],'org-a','project.read',project_id=self.a[0],scope_token=self.a[1],now=NOW)
        with self.assertRaisesRegex(ValueError,'fresh read snapshot'):
            self.report(self.narrow,[self.ref(self.a)])
        self.conn.rollback()
        with self.assertRaises(access.AccessDenied):self.report(self.narrow,[self.ref(self.a)])

    def test_inflight_authorized_snapshot_remains_coherent_next_request_denied(self):
        base=project.report
        revoked=False
        def revoke_after_auth(*args,**kw):
            nonlocal revoked
            if not revoked:
                with closing(core.connect(str(self.path))) as writer:
                    access.change_project_role(writer,self.admin['credential'],'org-a',*self.b,self.viewer['member_id'],None,now=NOW)
                revoked=True
            return base(*args,**kw)
        with patch.object(project,'report',side_effect=revoke_after_auth):
            r=self.report()
        self.assertEqual(r['selected_projects'],2);self.assertTrue(revoked)
        with self.assertRaises(access.AccessDenied):self.report()
        self.assertEqual(self.report(self.viewer,[self.ref(self.a)])['selected_projects'],1)

    def test_invalid_cli_arguments_never_echo_possible_bearer(self):
        ref=self.ref(self.a);base=['--db',str(self.path),'--org','org-a','--project-ref',f"{ref['project_id']}:{ref['registration_digest']}"]
        secret='hqa_'+('z'*43)
        for tail in (['--credential',secret],['--credential='+secret],['--start-utc',secret],
                     ['--preset',secret],['--catalog-dig',secret],['--project-ref',secret]):
            err=StringIO()
            with patch.object(team.getpass,'getpass',side_effect=AssertionError('invalid args cannot prompt')),redirect_stderr(err):
                self.assertNotEqual(team.main(base+tail),0)
            self.assertNotIn(secret,err.getvalue())

    def test_readonly_cli_and_no_noninteractive_prompt(self):
        ref=self.ref(self.a);args=['--db',str(self.path),'--org','org-a','--project-ref',f"{ref['project_id']}:{ref['registration_digest']}"]
        out=StringIO();err=StringIO()
        with patch.object(time,'time',return_value=NOW+0.5),patch('sys.stdin.isatty',return_value=True),patch.object(team.getpass,'getpass',return_value=self.viewer['credential']),redirect_stdout(out),redirect_stderr(err):
            self.assertEqual(team.main(args),0)
        self.assertEqual(json.loads(out.getvalue())['selected_projects'],1)
        self.assertFalse(err.getvalue())
        err=StringIO()
        with patch('sys.stdin.isatty',return_value=False),patch.object(team.getpass,'getpass',side_effect=AssertionError('do not read password from pipe')),redirect_stderr(err):
            self.assertEqual(team.main(args),1)
        self.assertNotIn(self.viewer['credential'],err.getvalue())
