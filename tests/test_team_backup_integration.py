"""Actual selfhost archive/restore + local team/audit authority integration."""
from contextlib import closing
from pathlib import Path
import tempfile
import time
import unittest

from agenthq import audit_ledger, core, selfhost_backup, team_access


class TeamBackupIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve()
        self.source=self.root/'source.sqlite'
        self.bundle=self.root/'backup'
        self.destination=self.root/'restored'
        self.conn=core.connect(str(self.source))
        self.addCleanup(self.conn.close)
        self.now=int(time.time())
        self.admin={}
        self.project={}
        for org in ('fixture-a','fixture-b'):
            self.admin[org]=team_access.bootstrap(self.conn,org,owner_authorized=True,now=self.now)
            pid=self.conn.execute('INSERT INTO projects(slug,name) VALUES(?,?)',(org,org)).lastrowid
            token=self.conn.execute('SELECT scope_token FROM projects WHERE id=?',(pid,)).fetchone()[0]
            self.conn.commit()
            self.project[org]=(pid,token)
            team_access.register_project(self.conn,self.admin[org]['credential'],org,pid,token,
                                         owner_authorized=True,now=self.now)
            team_access.change_project_role(self.conn,self.admin[org]['credential'],org,pid,token,
                                            self.admin[org]['member_id'],'admin',now=self.now)

    def scope(self,org,project=False):
        pid,token=self.project[org] if project else (None,None)
        return {'org_id':org,'project_id':pid,'scope_token':token}

    def invite(self,org,role,ttl=3600):
        pid,token=self.project[org]
        return team_access.invite(self.conn,self.admin[org]['credential'],org,'viewer',
                                  project_grants=[{'project_id':pid,'scope_token':token,'role':role}],
                                  ttl_seconds=ttl,now=self.now)

    def activate(self,org,invitation):
        return team_access.activate(self.conn,org,invitation['invitation'],now=self.now)

    def table_rows(self,conn,table):
        # Fixed test-owned table identities; compare exact data, not just totals.
        return sorted(tuple(row) for row in conn.execute('SELECT * FROM '+table))

    def test_selfhost_restore_revokes_team_authority_preserves_roles_and_audit(self):
        operator_inv=self.invite('fixture-a','operator')
        reviewer_inv=self.invite('fixture-a','reviewer')
        operator=self.activate('fixture-a',operator_inv)
        reviewer=self.activate('fixture-a',reviewer_inv)
        pid,token=self.project['fixture-a']
        team_access.submit_review(self.conn,operator['credential'],'fixture-a',pid,token,1,now=self.now)
        team_access.decide_review(self.conn,reviewer['credential'],'fixture-a',pid,token,1,'accepted',now=self.now)
        pending=[('fixture-a',self.invite('fixture-a','viewer')),
                 ('fixture-b',self.invite('fixture-b','reviewer')),
                 ('fixture-b',self.invite('fixture-b','viewer',ttl=1))]
        anchors={(org,is_project):audit_ledger.anchor(self.conn,self.scope(org,is_project))
                 for org in self.admin for is_project in (False,True)}
        protected=('team_access_members','team_access_grants','team_access_role_history','team_access_orgs',
                   'team_access_projects','team_access_project_ids','team_access_review_subjects','team_access_review_decisions')
        before={table:self.table_rows(self.conn,table) for table in protected}
        source_creds=self.table_rows(self.conn,'team_access_credentials')
        source_invites=self.table_rows(self.conn,'team_access_invitations')
        manifest=selfhost_backup.create_backup(self.source,self.bundle)
        result=selfhost_backup.restore_backup(self.bundle,self.destination)
        self.assertEqual(result['restore_state'],'operator-review-required')
        self.assertEqual(result['quarantined_team_access'],{'present':True,'credentials_revoked':4,
                                                            'invitations_revoked':3,'organizations_affected':2})
        self.assertEqual(selfhost_backup.inspect_backup(self.bundle),manifest)
        with closing(core.connect(str(self.destination/selfhost_backup.DATABASE))) as restored:
            self.assertEqual(restored.execute('SELECT COUNT(*) FROM team_access_credentials WHERE revoked_at IS NULL').fetchone()[0],0)
            self.assertEqual(restored.execute('SELECT COUNT(*) FROM team_access_invitations WHERE revoked_at IS NULL AND consumed_at IS NULL').fetchone()[0],0)
            for table,rows in before.items():
                self.assertEqual(self.table_rows(restored,table),rows,table)
            for org,user in [('fixture-a',operator),('fixture-a',reviewer)]+list(self.admin.items()):
                with self.assertRaises(team_access.AccessDenied):
                    team_access.authorize(restored,user['credential'],org,'org.read',now=self.now+2)
            for org,invite in pending:
                with self.assertRaises(team_access.AccessDenied):
                    team_access.activate(restored,org,invite['invitation'],now=self.now)
            self.assertIsNone(restored.execute('SELECT revoked_at FROM team_access_invitations WHERE token_digest=?',
                                               (team_access._token_hash('invite',operator_inv['invitation']),)).fetchone()[0])
            self.assertEqual(restored.execute('SELECT consumed_at FROM team_access_invitations WHERE token_digest=?',
                                               (team_access._token_hash('invite',operator_inv['invitation']),)).fetchone()[0],self.now)
            for org in self.admin:
                original=anchors[(org,False)]
                verified=audit_ledger.verify(restored,self.scope(org),trusted_anchor=original)
                self.assertEqual(verified['unanchored_suffix'],1)
                events=audit_ledger.export_page(restored,self.scope(org),after_seq=original['head_seq'])['events']
                self.assertEqual(len(events),1)
                self.assertEqual((events[0]['event']['actor_id'],events[0]['event']['actor_role'],events[0]['event']['action']),
                                 ('restore-local-system','system','backup.restore'))
                self.assertEqual(audit_ledger.anchor(restored,self.scope(org,True)),anchors[(org,True)])
        # Original source and private verified archive remain pre-quarantine.
        for table,rows in before.items():
            self.assertEqual(self.table_rows(self.conn,table),rows,table)
        self.assertEqual(self.table_rows(self.conn,'team_access_credentials'),source_creds)
        self.assertEqual(self.table_rows(self.conn,'team_access_invitations'),source_invites)
        for org in self.admin:
            self.assertEqual(audit_ledger.anchor(self.conn,self.scope(org)),anchors[(org,False)])
            self.assertEqual(audit_ledger.anchor(self.conn,self.scope(org,True)),anchors[(org,True)])
            self.assertEqual(team_access.authorize(self.conn,self.admin[org]['credential'],org,'org.read',now=self.now+2)['role'],'admin')

    def test_selfhost_restore_rejects_unknown_team_schema_and_cleans_destination(self):
        self.conn.execute('CREATE TABLE team_access_future_marker(id INTEGER)')
        self.conn.commit()
        original=self.table_rows(self.conn,'team_access_credentials')
        manifest=selfhost_backup.create_backup(self.source,self.bundle)
        with self.assertRaisesRegex(team_access.AccessDenied,'unknown or partial restored team access schema'):
            selfhost_backup.restore_backup(self.bundle,self.destination)
        self.assertFalse(self.destination.exists())
        self.assertEqual(selfhost_backup.inspect_backup(self.bundle),manifest)
        self.assertEqual(self.table_rows(self.conn,'team_access_credentials'),original)
        self.assertEqual(team_access.authorize(self.conn,self.admin['fixture-a']['credential'],'fixture-a','org.read',now=self.now)['role'],'admin')


if __name__=='__main__':
    unittest.main()
