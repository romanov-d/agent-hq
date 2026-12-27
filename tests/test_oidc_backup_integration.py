"""Exercise the actual self-host backup/restore wrapper, offline synthetic OIDC."""
from contextlib import closing
from pathlib import Path
import tempfile
import unittest

from agenthq import core, oidc_boundary as o, selfhost_backup as b, team_access as t


class OidcRestoreTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.source=self.root/'source.db'
        self.conn=core.connect(str(self.source))
        self.addCleanup(self.conn.close)
        self.org='fixture-org'
        self.admin=t.bootstrap(self.conn,self.org,owner_authorized=True,now=100)
        invitation=t.invite(self.conn,self.admin['credential'],self.org,'viewer',now=101)
        self.viewer=t.activate(self.conn,self.org,invitation['invitation'],now=102)
        self.policy={'schema':o.SCHEMA,'issuer':'https://fixtures.example.test/auth',
                     'client_id':'fixture-app','authorization_endpoint':'https://fixtures.example.test/oauth/authorize',
                     'token_endpoint':'https://fixtures.example.test/oauth/token','jwks_uri':'https://fixtures.example.test/jwks',
                     'redirect_uri':'https://hq.example.test/auth/callback','id_token_alg':'RS256',
                     'tenant_claim':'tenant_id','tenant_value':'fixture-tenant',
                     'role_claim':'hq_role','role_map':{'idp-reader':'viewer'}}
        self.subject='synthetic-provider-subject-never-store'
        self.policy_review=o.configure(self.conn,self.admin['credential'],self.org,self.policy,
                                       expected_revision=0,approve=True,now=110)
        self.link=o.link_member(self.conn,self.admin['credential'],self.org,self.viewer['member_id'],self.subject,
                                'idp-reader',policy_revision=1,expected_revision=0,approve=True,now=111)

    def begin(self):
        return o.begin_fixture(self.conn,self.admin['credential'],self.org,policy_revision=1,
                               fixture_only=True,ttl_seconds=60,now=120)

    def complete(self,conn,flow,verifier=None):
        request,local=flow['request'],flow['local']
        claims={'algorithm':'RS256','claims':{'iss':self.policy['issuer'],'sub':self.subject,
                'aud':self.policy['client_id'],'iat':121,'exp':200,'nonce':request['nonce'],
                'tenant_id':self.policy['tenant_value'],'hq_role':'idp-reader'}}
        return o.complete_fixture(conn,self.org,state=request['state'],browser_binding=local['browser_binding'],
                                  code_verifier=local['code_verifier'],code='private-fixture-code',
                                  redirect_uri=request['redirect_uri'],fixture_only=True,
                                  trusted_fixture_verifier=verifier or (lambda **_:claims),now=126)

    def rows(self,conn,table):
        return sorted(tuple(r) for r in conn.execute('SELECT * FROM '+table))

    def test_actual_backup_restore_fences_active_and_pending_fixture_evidence(self):
        active=self.begin();self.complete(self.conn,active)
        pending=self.begin()
        source_tables=('team_access_credentials','team_access_members','team_access_grants',
                       'team_access_role_history','oidc_boundary_policies','oidc_boundary_links',
                       'oidc_boundary_flows')
        original={table:self.rows(self.conn,table) for table in source_tables}
        original_dump='\n'.join(self.conn.iterdump())
        bundle,dest=self.root/'backup',self.root/'restored'
        manifest=b.create_backup(self.source,bundle)
        restored_result=b.restore_backup(bundle,dest)
        self.assertEqual({'present':True,'policies_revoked':1,'links_revoked':1,'flows_revoked':2},
                         restored_result['quarantined_oidc_boundary'])
        with closing(core.connect(str(dest/b.DATABASE))) as restored:
            self.assertEqual(('revoked',2),tuple(restored.execute('SELECT state,revision FROM oidc_boundary_policies').fetchone()))
            self.assertEqual(('revoked',2),tuple(restored.execute('SELECT state,revision FROM oidc_boundary_links').fetchone()))
            self.assertEqual([('revoked',),('revoked',)],
                             [tuple(r) for r in restored.execute('SELECT state FROM oidc_boundary_flows')])
            self.assertEqual(original['team_access_members'],self.rows(restored,'team_access_members'))
            self.assertEqual(original['team_access_grants'],self.rows(restored,'team_access_grants'))
            self.assertEqual(original['team_access_role_history'],self.rows(restored,'team_access_role_history'))
            # No credentials are newly minted by OIDC or restore; inherited
            # team credentials are fenced even at their original valid clock.
            self.assertEqual(len(original['team_access_credentials']),restored.execute('SELECT COUNT(*) FROM team_access_credentials').fetchone()[0])
            self.assertEqual(0,restored.execute('SELECT COUNT(*) FROM team_access_credentials WHERE revoked_at IS NULL').fetchone()[0])
            with self.assertRaises(t.AccessDenied):
                o.inspect_policy(restored,self.admin['credential'],self.org,now=127)
            with self.assertRaises(t.AccessDenied):
                o.inspect_fixture(restored,self.admin['credential'],self.org,active['flow_id'],now=127)
            with self.assertRaises(o.OidcDenied):
                self.complete(restored,pending,lambda **_:self.fail('restored callback must not invoke fixture verifier'))
            with self.assertRaises(t.AccessDenied):
                o.configure(restored,self.admin['credential'],self.org,self.policy,expected_revision=2,approve=True,now=127)
            self.assertEqual('operator-review-required',restored.execute('SELECT value FROM meta WHERE key=?',(b.RESTORE_STATE,)).fetchone()[0])
            restored_dump='\n'.join(restored.iterdump())
            for value in (self.subject,'private-fixture-code',active['request']['state'],active['request']['nonce'],
                          active['local']['code_verifier'],active['local']['browser_binding'],pending['request']['state'],
                          pending['request']['nonce'],pending['local']['code_verifier'],pending['local']['browser_binding']):
                self.assertNotIn(value,restored_dump)
        # Backup and restore must not alter any source rows/history or archive.
        self.assertEqual(original_dump,'\n'.join(self.conn.iterdump()))
        self.assertEqual(original,{table:self.rows(self.conn,table) for table in source_tables})
        self.assertEqual(manifest,b.inspect_backup(bundle))
        self.assertEqual('validated',o.inspect_fixture(self.conn,self.admin['credential'],self.org,active['flow_id'],now=127)['fixture_state'])
        self.assertEqual('validated',self.complete(self.conn,pending)['fixture_state'])

    def test_malformed_or_absent_marker_rejects_restore_without_partial_copy(self):
        flow=self.begin()
        for marker in ('unrecognized',None):
            with self.subTest(marker=marker):
                with self.conn:
                    if marker is not None:self.conn.execute('UPDATE meta SET value=? WHERE key=?',(marker,o.MARKER))
                    else:self.conn.execute('DELETE FROM meta WHERE key=?',(o.MARKER,))
                bundle=self.root/('bad-'+str(marker))
                dest=self.root/('reject-'+str(marker))
                original=b.create_backup(self.source,bundle)
                before='\n'.join(self.conn.iterdump())
                with self.assertRaisesRegex(ValueError,'OIDC fixture schema missing or unsupported'):
                    b.restore_backup(bundle,dest)
                self.assertFalse(dest.exists())
                self.assertEqual(original,b.inspect_backup(bundle))
                self.assertEqual(before,'\n'.join(self.conn.iterdump()))
                self.assertEqual(('reviewed',1),tuple(self.conn.execute('SELECT state,revision FROM oidc_boundary_policies').fetchone()))
                self.assertEqual(('reviewed',1),tuple(self.conn.execute('SELECT state,revision FROM oidc_boundary_links').fetchone()))
                self.assertEqual('pending',self.conn.execute('SELECT state FROM oidc_boundary_flows WHERE flow_id=?',(flow['flow_id'],)).fetchone()[0])
                with self.conn:self.conn.execute('INSERT OR REPLACE INTO meta(key,value) VALUES (?,?)',(o.MARKER,'1'))
        self.assertEqual('validated',self.complete(self.conn,flow)['fixture_state'])


if __name__=='__main__':unittest.main()
