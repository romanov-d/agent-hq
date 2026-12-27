"""Actual team grants over the portfolio SQLite fixtures; no real credential or DB."""
import contextlib
import io
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import sqlite3
import time
import unittest
from unittest.mock import patch

import test_portfolio as fixture
from agenthq import core, portfolio, team_access as access, team_workspace as workspace, usage_normalization as usage


class TeamWorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.PortfolioTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.conn = self.f.db
        self.alpha = access.bootstrap(self.conn, 'alpha-org', owner_authorized=True)
        self.beta = access.bootstrap(self.conn, 'beta-org', owner_authorized=True)
        for p, owner in ((self.f.a, self.alpha), (self.f.b, self.alpha),
                         (self.f.c, self.alpha), (self.f.foreign, self.beta)):
            access.register_project(self.conn, owner['credential'], owner['org_id'],
                                    p['project_id'], p['scope_token'], owner_authorized=True)
        self.window = dict(start_utc=fixture.BASE - 1, end_utc=fixture.BASE + 100)

    @staticmethod
    def ref(p):
        return {'project_id':p['project_id'], 'registration_digest':access._project_digest(p['scope_token'])}

    def recipient(self, role='viewer', projects=None, org=None, grant_role=None):
        owner = org or self.alpha
        selected = [self.f.a, self.f.b] if projects is None else projects
        grants = [dict(p, role=grant_role or role) for p in selected]
        invite = access.invite(self.conn, owner['credential'], owner['org_id'], role, project_grants=grants)
        return access.activate(self.conn, owner['org_id'], invite['invitation'])

    def report(self, principal, projects, **kw):
        return workspace.report(self.conn, principal['credential'], principal['org_id'],
                  project_refs=[self.ref(p) for p in projects], **{**self.window, **kw})

    def list(self, principal):
        return workspace.authorized_projects(self.conn, principal['credential'], principal['org_id'])

    def grant(self, member, p, role):
        access.change_project_role(self.conn, self.alpha['credential'], 'alpha-org',
                                    p['project_id'], p['scope_token'], member['member_id'], role)

    def assert_no_private(self, result, member):
        data = json.dumps(result)
        for forbidden in (member['credential'], member['member_id'], 'PRIVATE-', 'private provider session',
                          'Foreign project', self.f.a['scope_token'], self.f.b['scope_token'],
                          self.f.foreign['scope_token'], str(self.f.root), 'registration_key',
                          'legacy_reported_cost_usd_micros', 'api_equivalent', 'account_sha256'):
            self.assertNotIn(forbidden, data)

    def test_four_roles_explicit_grants_and_empty_admin(self):
        for role in sorted(access.ROLES):
            with self.subTest(role=role):
                member = self.recipient(role, [self.f.a])
                rows = self.list(member)['projects']
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]['role'],role)
                self.assertEqual(rows[0]['registration_digest'],self.ref(self.f.a)['registration_digest'])
                self.assertEqual(self.report(member,[self.f.a])['total']['counts']['current_verified_tasks'],1)
                self.assert_no_private(rows, member)
                with self.assertRaises(workspace.WorkspaceDenied):
                    self.report(member,[self.f.b])
        # Organization admins are not implicitly admitted to all project data.
        self.assertEqual(self.list(self.alpha)['projects'],[])
        self.assertEqual(self.report(self.alpha,[])['total']['project_count'],0)
        with self.assertRaises(workspace.WorkspaceDenied):
            self.report(self.alpha,[self.f.a])
        self.grant(self.alpha,self.f.a,'viewer')
        self.assertEqual(self.report(self.alpha,[self.f.a])['projects'][0]['project']['role'],'viewer')

    def test_real_union_counts_without_duplicates_or_billing(self):
        viewer = self.recipient()
        out = self.report(viewer,[self.f.b,self.f.a,self.f.a])
        self.assertEqual(out['selected_project_ids'],[self.f.a['project_id'],self.f.b['project_id']])
        self.assertEqual(out['total']['project_count'],2)
        self.assertEqual(out['total']['counts']['missions'],2)
        self.assertEqual(out['total']['counts']['current_verified_tasks'],2)
        self.assertEqual(out['total']['time']['completed_agent_seconds_reported_subset'],45)
        self.assertIsNone(out['total']['time']['completed_wall_seconds'])
        usage = out['total']['usage']
        self.assertEqual(usage['normalized_provider_export']['requests']['fields']['input_total']['reported_subset_sum'],100)
        self.assertEqual(usage['synthetic_fixture']['requests']['fields']['input_total']['reported_subset_sum'],500)
        self.assertIsNone(usage['total_tokens'])
        self.assertIsNone(usage['actual_billing'])
        self.assertTrue(out['coverage']['explicit_project_grants_verified'])
        self.assertFalse(out['coverage']['subteams_supported'])
        self.assert_no_private(out,viewer)

    def test_admin_projection_never_reads_billing_or_legacy_tables(self):
        admin = self.recipient('admin',[self.f.a])
        p=self.f.a;account=fixture.digest('synthetic-shared-account')
        usage.authorize_billing_account(self.conn,p['project_id'],p['scope_token'],'openai',account,allow_link=True)
        line={'issuer':'openai','account_sha256':account,'line_sha256':fixture.digest('team-fixture-subscription'),
              'kind':'subscription_fee','unit':'currency_micros','currency':'USD','amount_micros':7654321,
              'period_start':fixture.BASE,'period_end':fixture.BASE+50,
              'allocation':'account_level','attempt_id':None,'request_sha256':None}
        bundle={'schema':2,'source':'provider_billing_export','project_id':p['project_id'],'project_token':p['scope_token'],'records':[line]}
        usage.attach_billing(self.conn,bundle,usage.billing_digest(bundle),allow_import=True)
        owner=portfolio.report(self.conn,projects=[p],**self.window)
        self.assertEqual(owner['projects'][0]['usage']['billing']['provider_reported_groups'],1)
        self.assertEqual(owner['total']['usage']['legacy_operator_import']['receipts'],1)
        self.assertIn('api_equivalent',owner['total']['usage'])
        reads=[]
        sensitive={'usage_receipts','usage_v2_billing_accounts','usage_v2_billing_lines'}
        def authorize(action,table,column,database,trigger):
            if action==sqlite3.SQLITE_READ and table in sensitive:
                reads.append(table);return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK
        self.conn.set_authorizer(authorize)
        try:
            # Ensure the guard is effective; not merely an empty recorder.
            with self.assertRaises(sqlite3.DatabaseError):
                self.conn.execute('SELECT * FROM usage_receipts')
            self.assertEqual(reads,['usage_receipts']);reads.clear()
            result=self.report(admin,[p])
            self.assertEqual(result['total']['project_count'],1)
            self.assertEqual(reads,[])
        finally:
            self.conn.set_authorizer(None)
        self.assertTrue(result['coverage']['legacy_receipts_excluded'])
        self.assertNotIn('legacy_operator_import',result['total']['usage'])
        self.assertNotIn('legacy_operator_import',result['projects'][0]['usage'])
        self.assertNotIn('7654321',json.dumps(result))
        self.assert_no_private(result,admin)

    def test_foreign_same_org_ungranted_and_guessed_denial_without_partial_data(self):
        member = self.recipient(projects=[self.f.a])
        other = self.recipient(projects=[self.f.foreign], org=self.beta)
        self.assertEqual(self.list(other)['projects'][0]['project_id'], self.f.foreign['project_id'])
        with self.assertRaises(access.AccessDenied):
            workspace.authorized_projects(self.conn, member['credential'], self.beta['org_id'])
        for candidate in (self.ref(self.f.b),self.ref(self.f.foreign),dict(self.ref(self.f.a),project_id=99999),
                          dict(self.ref(self.f.a),registration_digest='a'*64)):
            with self.subTest(candidate=candidate):
                with patch.object(portfolio, 'report', wraps=portfolio.report) as query:
                    with self.assertRaisesRegex(workspace.WorkspaceDenied,'^project scope unavailable$'):
                        workspace.report(self.conn,member['credential'],'alpha-org',
                              project_refs=[self.ref(self.f.a),candidate],**self.window)
                    query.assert_not_called()
        self.assertEqual(self.list(member)['projects'][0]['project_id'],self.f.a['project_id'])

    def test_revoke_expire_rotate_and_empty_still_requires_auth(self):
        member = self.recipient(projects=[self.f.a])
        self.grant(member,self.f.a,None)
        self.assertEqual(self.list(member)['projects'],[])
        with self.assertRaises(workspace.WorkspaceDenied):
            self.report(member,[self.f.a])
        self.grant(member,self.f.a,'reviewer')
        self.assertEqual(self.report(member,[self.f.a])['projects'][0]['project']['role'],'reviewer')
        new = access.rotate_access(self.conn,member['credential'],'alpha-org')
        with self.assertRaises(access.AccessDenied):
            self.report(member,[])
        member = dict(member,credential=new['credential'])
        self.assertEqual(self.report(member,[self.f.a])['total']['project_count'],1)
        with patch.object(time,'time',return_value=new['expires_at']):
            with self.assertRaises(access.AccessDenied):
                self.report(member,[])
        access.revoke_member(self.conn,self.alpha['credential'],'alpha-org',member['member_id'])
        with self.assertRaises(access.AccessDenied):
            self.list(member)
        with self.assertRaises(access.AccessDenied):
            workspace.report(self.conn,'invalid','alpha-org',project_refs=[])

    def test_grant_and_data_are_bound_to_same_snapshot(self):
        member = self.recipient(projects=[self.f.a])
        original = portfolio.report
        with contextlib.closing(core.connect(str(self.f.root/'fixture.db'))) as writer:
            def revoke_after_authorization(conn, **params):
                # Parallel committed revocation must not splice a new data
                # snapshot onto a principal from an old one. The next report
                # must immediately observe the revoked grant.
                access.change_project_role(writer,self.alpha['credential'],'alpha-org',
                    self.f.a['project_id'],self.f.a['scope_token'],member['member_id'],None)
                return original(conn,**params)
            with patch.object(portfolio,'report',side_effect=revoke_after_authorization):
                self.assertEqual(self.report(member,[self.f.a])['total']['project_count'],1)
        with self.assertRaises(workspace.WorkspaceDenied):
            self.report(member,[self.f.a])
        self.assertEqual(self.list(member)['projects'],[])

    def test_no_team_workspace_route_in_owner_dashboard(self):
        from agenthq import server
        with self.assertRaisesRegex(ValueError,'unknown action'):
            server._apply_action(self.conn,{'action':'team_workspace_report','org_id':'alpha-org'})
        self.assertNotIn('/assets/team-workspace.js',server.DASHBOARD_ASSETS)
        with self.assertRaisesRegex(ValueError,'unexpected portfolio fields'):
            server._apply_action(self.conn,{'action':'project_portfolio_report','projects':[], 'team_safe':True})

    def test_rebind_old_grant_does_not_follow_new_registration(self):
        member = self.recipient(projects=[self.f.a])
        with self.conn:
            self.conn.execute('UPDATE projects SET path=? WHERE id=?',
                 (str(self.f.root/'new'),self.f.a['project_id']))
        replacement = dict(self.f.a,scope_token=self.conn.execute(
            'SELECT scope_token FROM projects WHERE id=?',(self.f.a['project_id'],)).fetchone()[0])
        self.assertNotEqual(replacement,self.f.a)
        self.assertEqual(self.list(member)['projects'],[])
        with self.assertRaises(workspace.WorkspaceDenied):
            self.report(member,[self.f.a])
        access.register_project(self.conn,self.alpha['credential'],'alpha-org',
              replacement['project_id'],replacement['scope_token'],owner_authorized=True)
        with self.assertRaises(workspace.WorkspaceDenied):
            self.report(member,[replacement])
        self.grant(member,replacement,'viewer')
        report = self.report(member,[replacement])
        self.assertEqual(report['total']['counts']['missions'],0)
        self.assertIsNone(report['total']['time']['completed_agent_seconds_reported_subset'])
        self.assertEqual(self.list(member)['projects'][0]['registration_digest'],self.ref(replacement)['registration_digest'])
        with self.assertRaises(workspace.WorkspaceDenied):
            self.report(member,[self.f.a])

    def test_bounds_conflicting_refs_and_requested_transaction(self):
        member = self.recipient()
        a = self.ref(self.f.a)
        for invalid in (None,[a]*21,[dict(a,org_id='beta-org')],[a,dict(a,registration_digest='0'*64)]):
            with self.assertRaises(workspace.WorkspaceDenied):
                workspace.report(self.conn,member['credential'],'alpha-org',project_refs=invalid,**self.window)
        with patch.object(workspace,'MAX_INVENTORY',1):
            with self.assertRaisesRegex(workspace.WorkspaceUnavailable,'inventory limit'):
                self.list(member)
        self.conn.execute('BEGIN')
        try:
            with self.assertRaisesRegex(workspace.WorkspaceUnavailable,'fresh snapshot'):
                self.report(member,[])
        finally:
            self.conn.rollback()

    @unittest.skipUnless(os.name == 'posix', 'requires a POSIX terminal')
    def test_cli_real_terminal_no_secret_echo(self):
        import pty
        member = self.recipient(projects=[self.f.a])
        ref=self.ref(self.f.a)
        path=self.f.root/'fixture.db'
        master, slave=pty.openpty()
        proc=None
        try:
            command=[sys.executable,'-m','agenthq.team_workspace',
                 '--database',str(path),'--org','alpha-org','report',
                 '--project',f"{ref['project_id']}:{ref['registration_digest']}"]
            proc=subprocess.Popen(command,cwd=Path(__file__).resolve().parents[1],
                    stdin=slave,stderr=slave,stdout=subprocess.PIPE,start_new_session=True,
                    env={'PATH':os.environ['PATH'],'PYTHONDONTWRITEBYTECODE':'1'})
            os.close(slave);slave=None
            prompt=b'';deadline=time.monotonic()+5
            while b'Team access credential:' not in prompt:
                remaining=deadline-time.monotonic()
                self.assertGreater(remaining,0,'access prompt did not appear')
                readable,_,_=select.select([master],[],[],remaining)
                self.assertTrue(readable,'access prompt did not appear')
                prompt+=os.read(master,1024)
            os.write(master,(member['credential']+'\n').encode())
            out,_=proc.communicate(timeout=5)
            while select.select([master],[],[],0.02)[0]:
                try:
                    chunk=os.read(master,1024)
                except OSError:
                    break  # PTY hangup after child exit
                if not chunk: break
                prompt+=chunk
            self.assertEqual(proc.returncode,0)
            self.assertNotIn(member['credential'].encode(),prompt)
            data=json.loads(out)
            self.assertEqual(data['total']['project_count'],1)
            self.assert_no_private(data,member)
        finally:
            if proc is not None and proc.poll() is None:
                proc.kill();proc.wait()
            if slave is not None: os.close(slave)
            os.close(master)

    def test_cli_rejects_invalid_arguments_without_echoing_pasted_secret(self):
        secret='hqa_'+'X'*43
        base=['--database',str(self.f.root/'fixture.db'),'--org','alpha-org']
        for args in (base+['--credential',secret,'projects'],
                     base+['report','--project',secret],
                     base+['report','--empty','--days',secret],
                     base+['projects','--creden',secret],
                     base+[secret], ['--database','fixture.db','--or',secret,'projects']):
            with self.subTest(case=args[0]):
                out,err=io.StringIO(),io.StringIO()
                with contextlib.redirect_stdout(out),contextlib.redirect_stderr(err):
                    with self.assertRaises(SystemExit) as status:
                        workspace.main(args)
                self.assertEqual(status.exception.code,2)
                self.assertEqual(out.getvalue(),'')
                self.assertNotIn(secret,err.getvalue())
                self.assertEqual(err.getvalue(),'team workspace: invalid arguments; see --help\n')

    def test_cli_uses_readonly_database_and_hides_credentials(self):
        member = self.recipient(projects=[self.f.a])
        path = self.f.root/'fixture.db'
        argv = ['--database',str(path),'--org','alpha-org','projects']
        out, err = io.StringIO(), io.StringIO()
        with workspace._readonly(path) as read:
            self.assertEqual(read.execute('PRAGMA query_only').fetchone()[0],1)
            with self.assertRaises(sqlite3.OperationalError):
                read.execute('UPDATE projects SET name="changed"')
            read.rollback()
            self.assertEqual(workspace.authorized_projects(read,member['credential'],'alpha-org')['projects'][0]['project_id'],self.f.a['project_id'])
            readonly_report=workspace.report(read,member['credential'],'alpha-org',project_refs=[self.ref(self.f.a)],**self.window)
            self.assertEqual(readonly_report['total']['project_count'],1)
        with patch('sys.stdin.isatty',return_value=True),patch.object(workspace.getpass,'getpass',return_value=member['credential']),contextlib.redirect_stdout(out),contextlib.redirect_stderr(err):
            self.assertEqual(workspace.main(argv),0)
        self.assertEqual(err.getvalue(),'')
        self.assert_no_private(json.loads(out.getvalue()),member)
        out,err=io.StringIO(),io.StringIO()
        with patch('sys.stdin.isatty',return_value=False),patch.object(workspace.getpass,'getpass') as prompt,contextlib.redirect_stdout(out),contextlib.redirect_stderr(err):
            self.assertEqual(workspace.main(argv),1)
            prompt.assert_not_called()
        self.assertEqual(out.getvalue(),'')
        self.assertNotIn(str(path),err.getvalue())


if __name__ == '__main__':
    unittest.main()
