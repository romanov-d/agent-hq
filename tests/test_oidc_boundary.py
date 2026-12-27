"""Synthetic offline OIDC contract; no real verifier, JWT or network session."""
import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from agenthq import audit_ledger, core, oidc_boundary as o, team_access as t


class BoundaryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/'synthetic.db'
        self.conn = core.connect(str(self.path))
        self.addCleanup(self.conn.close)
        self.org = 'org-a'
        self.admin = t.bootstrap(self.conn, self.org, owner_authorized=True, now=100)
        self.other = t.bootstrap(self.conn, 'org-b', owner_authorized=True, now=100)
        self.viewer = self.member(self.org, self.admin, 'viewer')
        self.foreign = self.member('org-b', self.other, 'viewer')
        self.policy = {
            'schema':o.SCHEMA, 'issuer':'https://issuer.example.test/tenant', 'client_id':'local-fixture-app',
            'authorization_endpoint':'https://issuer.example.test/oauth/authorize',
            'token_endpoint':'https://issuer.example.test/oauth/token',
            'jwks_uri':'https://issuer.example.test/.well-known/jwks.json',
            'redirect_uri':'https://agenthq.example.test/auth/callback', 'id_token_alg':'RS256',
            'tenant_claim':'tenant_id', 'tenant_value':'owned-tenant', 'role_claim':'hq_role',
            'role_map':{'idp-reader':'viewer','idp-reviewer':'reviewer','idp-admin':'admin'},
        }
        self.rev = self.configure()['revision']
        self.link = self.bind()

    def member(self, org, admin, role):
        invitation = t.invite(self.conn,admin['credential'],org,role,now=101)
        return t.activate(self.conn,org,invitation['invitation'],now=102)

    def configure(self, policy=None, *, org=None, actor=None, rev=0, approve=True, now=110):
        return o.configure(self.conn,(actor or self.admin)['credential'],org or self.org,
                           policy if policy is not None else self.policy,expected_revision=rev,approve=approve,now=now)

    def bind(self, subject='private-subject-001', role='idp-reader', *, member=None, policy_rev=1,
             rev=0, approve=True, now=111, actor=None):
        return o.link_member(self.conn,(actor or self.admin)['credential'],self.org,(member or self.viewer)['member_id'],
                             subject,role,policy_revision=policy_rev,expected_revision=rev,approve=approve,now=now)

    def flow(self, now=120, ttl=20, **kw):
        params = dict(policy_revision=self.rev, fixture_only=True, ttl_seconds=ttl, now=now)
        params.update(kw)
        return o.begin_fixture(self.conn,self.admin['credential'],self.org,**params)

    def claims(self, flow):
        return {'algorithm':'RS256','claims':{'iss':self.policy['issuer'], 'sub':'private-subject-001',
                    'aud':self.policy['client_id'], 'iat':flow['expires_at']-15, 'exp':flow['expires_at']+20,
                    'nonce':flow['request']['nonce'], 'tenant_id':self.policy['tenant_value'], 'hq_role':'idp-reader'}}

    def complete(self, flow, *, verify=None, result=None, conn=None, now=126, **kw):
        result = self.claims(flow) if result is None else result
        params = dict(state=flow['request']['state'],browser_binding=flow['local']['browser_binding'],
                      code_verifier=flow['local']['code_verifier'],code='secret-fixture-code-001',
                      redirect_uri=flow['request']['redirect_uri'],fixture_only=True,
                      trusted_fixture_verifier=verify or (lambda **_:result),now=now)
        params.update(kw)
        return o.complete_fixture(conn or self.conn,self.org,**params)

    def inspect(self,flow,now=127,actor=None,org=None):
        return o.inspect_fixture(self.conn,(actor or self.admin)['credential'],org or self.org,flow['flow_id'],now=now)

    def assertNoAuthority(self, result):
        self.assertFalse(result['production_login_available'])
        self.assertFalse(result['credentials_issued'])
        self.assertFalse(result['authorization_granted'])
        self.assertNotIn('credential',result)
        self.assertNotIn('session',result)

    def test_exact_reviewed_configuration(self):
        self.assertNoAuthority(o.availability())
        checked=o.inspect_policy(self.conn,self.admin['credential'],self.org,now=112)
        self.assertEqual(checked['policy'],self.policy)
        self.assertEqual(checked['revision'],1)
        self.assertEqual(checked['policy_state'],'reviewed')
        self.assertNoAuthority(checked)
        for actor,org in ((self.viewer,self.org),(self.admin,'org-b')):
            with self.assertRaises((o.OidcDenied,t.AccessDenied)):
                self.configure(actor=actor,org=org)
        with self.assertRaises(o.OidcDenied):self.configure(rev=1,approve=False)
        with self.assertRaises(o.OidcDenied):self.configure(rev=0)
        with self.assertRaises(o.OidcDenied):self.configure(org='org-b',actor=self.other)
        policy=dict(self.policy,client_id='other-app',tenant_value='other-tenant')
        self.assertEqual(self.configure(policy,org='org-b',actor=self.other)['revision'],1)

    def test_invalid_urls_config_schema_algorithms_claim_names_and_role_maps(self):
        cases=(('schema','oidc/v2'),('issuer','http://issuer.example.test/tenant'),
               ('issuer','https://user@issuer.example.test/tenant'),('issuer','https://issuer.example.test:443/tenant'),
               ('issuer','https://ISSUER.example.test/tenant'),('issuer','https://issuer.example.test:abc'),
               ('issuer','https://issuer.example.test/%2e'),('issuer','https://issuer.example.test/a/../b'),
               ('issuer','https://issuer.example.test\\@evil.example.test'),('issuer','https://issuer.example.test?a'),
               ('token_endpoint','https://evil.example.test/oauth/token'),('jwks_uri',self.policy['token_endpoint']),
               ('redirect_uri','https://agenthq.example.test/auth#callback'),('redirect_uri','https://agenthq.example.test'),
               ('client_id',''),('id_token_alg','none'),('id_token_alg','HS256'),('tenant_claim','sub'),
               ('tenant_claim',self.policy['role_claim']),('role_claim','email'),('tenant_value',' '),
               ('role_map',{'other':'root'}),('role_map',{}),('role_map',{'reader':['viewer']}))
        for key,value in cases:
            with self.subTest(key=key,value=value),self.assertRaises(o.OidcDenied):
                o.validate_policy(dict(self.policy,**{key:value}))
        with self.assertRaises(o.OidcDenied):o.validate_policy(dict(self.policy,client_secret='not-stored'))

    def test_identity_link_requires_explicit_active_member_exact_role_and_revision(self):
        for args in ({'approve':False},{'rev':0},{'policy_rev':None},{'policy_rev':2},
                     {'actor':self.viewer},{'member':self.foreign},{'role':'idp-admin'},
                     {'role':'unknown'},{'subject':'new-subject','rev':1}):
            with self.subTest(args=list(args)),self.assertRaises((o.OidcDenied,t.AccessDenied)):
                self.bind(**args)
        second=self.member(self.org,self.admin,'viewer')
        with self.assertRaisesRegex(o.OidcDenied,'subject_already_bound'):self.bind(member=second)
        t.revoke_member(self.conn,self.admin['credential'],self.org,second['member_id'],now=114)
        with self.assertRaises(t.AccessDenied):self.bind(subject='new-subject',member=second)

    def test_pkce_state_and_nonce_fixture_no_auth_or_token_persistence(self):
        before=self.conn.execute('SELECT COUNT(*) FROM team_access_credentials').fetchone()[0]
        flow=self.flow()
        request=flow['request']
        challenge=base64.urlsafe_b64encode(hashlib.sha256(flow['local']['code_verifier'].encode('ascii')).digest()).decode('ascii').rstrip('=')
        self.assertEqual(request['code_challenge'],challenge)
        self.assertEqual(request['code_challenge_method'],'S256')
        self.assertEqual(request['response_type'],'code')
        self.assertNotIn('code_verifier',request)
        self.assertNotIn('browser_binding',request)
        seen=[]
        def verifier(**params):
            seen.append(params)
            self.assertEqual(params['policy'],self.policy)
            return self.claims(flow)
        out=self.complete(flow,verify=verifier)
        self.assertNoAuthority(out)
        self.assertFalse(out['authenticated'])
        self.assertFalse(out['signature_verified'])
        self.assertEqual(out['member_id'],self.viewer['member_id'])
        self.assertEqual(out['local_role'],'viewer')
        self.assertEqual(self.inspect(flow)['fixture_state'],'validated')
        self.assertEqual(len(seen),1)
        self.assertEqual(seen[0]['code_verifier'],flow['local']['code_verifier'])
        self.assertEqual(seen[0]['redirect_uri'],request['redirect_uri'])
        for secret in (request['nonce'],request['state'],flow['local']['browser_binding'],flow['local']['code_verifier'],
                       'secret-fixture-code-001','private-subject-001'):
            self.assertNotIn(secret,'\n'.join(self.conn.iterdump()))
            self.assertNotIn(secret,self.path.read_bytes().decode('latin1'))
        self.assertNotIn('claims',out)
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM team_access_credentials').fetchone()[0],before)
        with self.assertRaises(t.AccessDenied):t.authorize(self.conn,out,self.org,'org.read',now=127)
        with self.assertRaises(o.OidcDenied):self.complete(flow,verify=verifier)
        self.assertEqual(len(seen),1)

    def test_missing_verifier_no_production_path_or_side_effect(self):
        with self.assertRaises(o.OidcDenied):self.flow(fixture_only=False)
        with self.assertRaises(o.OidcDenied):self.flow(policy_revision=None)
        flow=self.flow()
        for supplied in (None,{'algorithm':'RS256'},'not-callable'):
            with self.assertRaisesRegex(o.OidcDenied,'production_oidc_unavailable'):
                self.complete(flow,trusted_fixture_verifier=supplied)
        with self.assertRaises(o.OidcDenied):self.complete(flow,fixture_only=False)
        self.assertEqual(self.complete(flow)['fixture_state'],'validated')

    def test_wrong_state_binding_pkce_redirect_org_and_expiry_do_not_invoke_verifier(self):
        flow=self.flow()
        other=self.flow()
        def unexpected(**_):self.fail('must not call verifier')
        cases=({'state':other['request']['state']},{'browser_binding':other['local']['browser_binding']},
               {'code_verifier':other['local']['code_verifier']},{'redirect_uri':'https://evil.example.test/callback'},
               {'now':flow['expires_at']},{'now':119})
        for params in cases:
            with self.subTest(params=list(params)),self.assertRaises(o.OidcDenied):
                self.complete(flow,verify=unexpected,**params)
        self.configure(dict(self.policy,client_id='other-app'),org='org-b',actor=self.other)
        request,local=flow['request'],flow['local']
        with self.assertRaises(o.OidcDenied):
            o.complete_fixture(self.conn,'org-b',state=request['state'],browser_binding=local['browser_binding'],
                code_verifier=local['code_verifier'],code='fixture-code',redirect_uri=request['redirect_uri'],
                fixture_only=True,trusted_fixture_verifier=unexpected,now=126)
        self.assertEqual(self.complete(flow)['fixture_state'],'validated')

    def test_forged_or_unmapped_claims_consume_state_but_never_issue_credential(self):
        changes=({'iss':'https://evil.example.test'},{'aud':'other-app'},{'aud':['local-fixture-app','other-app']},
                 {'azp':'other-app'},{'exp':126},{'iat':80},{'iat':999},{'iat':True},{'exp':True},
                 {'nbf':127},{'exp':2000},{'tenant_id':'other-tenant'},{'sub':'unknown-subject'},
                 {'hq_role':'root'},{'hq_role':'idp-admin'},{'hq_role':['idp-reader']},
                 {'nonce':'Z'*43},{'email':'victim@example.test'})
        for change in changes:
            flow=self.flow()
            result=self.claims(flow);result['claims'].update(change)
            with self.subTest(change=list(change)),self.assertRaises((o.OidcDenied,t.AccessDenied)):
                self.complete(flow,result=result)
            with self.assertRaises(o.OidcDenied):self.complete(flow)
        for name,value in (('algorithm','none'),('algorithm','ES256'),('algorithm','HS256'),('claims',{})):
            flow=self.flow();result=self.claims(flow);result[name]=value
            with self.assertRaises(o.OidcDenied):self.complete(flow,result=result)
        flow=self.flow();result=self.claims(flow);result['claims']['aud']=[self.policy['client_id']];result['claims']['azp']=self.policy['client_id']
        self.assertEqual(self.complete(flow,result=result)['fixture_state'],'validated')

    def test_adapter_failure_redacted_and_one_use(self):
        flow=self.flow()
        def failing(**kw):raise RuntimeError('secret '+kw['code'])
        with self.assertRaisesRegex(o.OidcDenied,'^fixture_verifier_failed$') as ctx:self.complete(flow,verify=failing)
        self.assertNotIn('secret',str(ctx.exception))
        with self.assertRaises(o.OidcDenied):self.complete(flow)

    def test_revoke_membership_role_change_and_back_invalidate_evidence(self):
        flow=self.flow();self.complete(flow)
        t.change_org_role(self.conn,self.admin['credential'],self.org,self.viewer['member_id'],'reviewer',now=127)
        with self.assertRaises(o.OidcDenied):self.inspect(flow,now=128)
        t.change_org_role(self.conn,self.admin['credential'],self.org,self.viewer['member_id'],'viewer',now=127)
        with self.assertRaises(o.OidcDenied):self.inspect(flow,now=128)
        flow=self.flow(now=129,ttl=20)
        with self.assertRaises(o.OidcDenied):self.complete(flow,now=135)
        self.assertEqual(self.bind(rev=1,now=136)['revision'],2)
        flow=self.flow(now=137);self.complete(flow,now=143)
        t.revoke_member(self.conn,self.admin['credential'],self.org,self.viewer['member_id'],now=144)
        with self.assertRaises(t.AccessDenied):self.inspect(flow,now=145)

    def test_expired_evidence_cannot_be_authorization_even_during_validity(self):
        flow=self.flow();self.complete(flow)
        with self.assertRaises(o.OidcDenied):self.inspect(flow,now=140)
        with self.assertRaises(t.AccessDenied):self.inspect(flow,actor=self.viewer)
        with self.assertRaises(t.AccessDenied):self.inspect(flow,org='org-b')
        result = self.claims(self.flow())
        self.assertNotIn('credential',result)

    def test_policy_reconfigure_and_link_revoke_invalidate_pending_and_validated(self):
        valid=self.flow();self.complete(valid);pending=self.flow()
        out=o.revoke_link(self.conn,self.admin['credential'],self.org,self.viewer['member_id'],policy_revision=1,
                          expected_revision=1,approve=True,now=127)
        self.assertEqual(out['revision'],2)
        with self.assertRaises(o.OidcDenied):self.inspect(valid,now=128)
        with self.assertRaises(o.OidcDenied):self.complete(pending,now=128)
        self.assertEqual(self.bind(rev=2,now=129)['revision'],3)
        flow=self.flow(now=130);self.complete(flow,now=136)
        self.rev=self.configure(rev=1,now=137)['revision']
        with self.assertRaises(o.OidcDenied):self.inspect(flow,now=138)
        flow=self.flow(now=138)
        with self.assertRaises(o.OidcDenied):self.complete(flow,now=144)
        o.revoke_policy(self.conn,self.admin['credential'],self.org,expected_revision=2,approve=True,now=145)
        with self.assertRaises(o.OidcDenied):self.flow(now=146)

    def test_revoke_during_verifier_and_concurrent_replay(self):
        flow=self.flow()
        result=self.claims(flow)
        def revoking(**_):
            separate=core.connect(str(self.path))
            try:o.revoke_link(separate,self.admin['credential'],self.org,self.viewer['member_id'],policy_revision=1,expected_revision=1,approve=True,now=126)
            finally:separate.close()
            return result
        with self.assertRaises(o.OidcDenied):self.complete(flow,verify=revoking)
        self.bind(rev=2,now=127)
        flow=self.flow(now=128);result=self.claims(flow)
        barrier=threading.Barrier(6)
        calls=[]
        def race(i):
            conn=core.connect(str(self.path))
            try:
                barrier.wait(timeout=5)
                def verified(**params):calls.append(i);return result
                return self.complete(flow,conn=conn,verify=verified,now=134)['fixture_state']
            except o.OidcDenied:return 'denied'
            finally:conn.close()
        with ThreadPoolExecutor(max_workers=6) as pool:out=list(pool.map(race,range(6)))
        self.assertEqual(out.count('validated'),1)
        self.assertEqual(out.count('denied'),5)
        self.assertEqual(len(calls),1)

    def test_pending_flow_bound_and_expired_cleanup(self):
        for _ in range(o.MAX_PENDING):self.flow()
        with self.assertRaisesRegex(o.OidcDenied,'too_many_pending_flows'):self.flow()
        self.flow(now=141)
        self.flow(now=3800)
        self.assertLess(self.conn.execute('SELECT COUNT(*) FROM oidc_boundary_flows').fetchone()[0],o.MAX_PENDING)

    def test_durable_copy_stale_restore_revokes_and_is_idempotent(self):
        flow=self.flow();self.complete(flow);pending=self.flow()
        copy=core.connect(str(self.path.parent/'copy.db'))
        try:
            self.conn.backup(copy)
            self.assertEqual(o.inspect_policy(copy,self.admin['credential'],self.org,now=128)['policy_state'],'stale_store')
            with self.assertRaises(o.OidcDenied):self.complete(pending,conn=copy,now=128)
            copy.execute('BEGIN IMMEDIATE')
            counts=o.quarantine_after_restore_in_transaction(copy,now=129)
            self.assertEqual((counts['policies_revoked'],counts['links_revoked'],counts['flows_revoked']),(1,1,2))
            counts=o.quarantine_after_restore_in_transaction(copy,now=129)
            self.assertEqual((counts['policies_revoked'],counts['links_revoked'],counts['flows_revoked']),(0,0,0))
            copy.commit()
            self.assertEqual(copy.execute('SELECT state FROM oidc_boundary_policies').fetchone()[0],'revoked')
            self.assertEqual(self.inspect(flow)['fixture_state'],'validated')
            copy.execute('UPDATE meta SET value=? WHERE key=?',('2',o.MARKER));copy.commit()
            copy.execute('BEGIN IMMEDIATE')
            with self.assertRaises(o.OidcDenied):o.quarantine_after_restore_in_transaction(copy,now=129)
            copy.rollback()
        finally:copy.close()

    def test_audit_failure_rolls_back_policy_and_link(self):
        with patch.object(audit_ledger,'append_in_transaction',side_effect=RuntimeError('test audit failure')):
            with self.assertRaises(RuntimeError):self.configure(rev=1)
            with self.assertRaises(RuntimeError):self.bind(rev=1)
        status=o.inspect_policy(self.conn,self.admin['credential'],self.org,now=120)
        self.assertEqual(status['revision'],1)
        row=self.conn.execute('SELECT revision,state FROM oidc_boundary_links').fetchone()
        self.assertEqual(tuple(row),(1,'reviewed'))


if __name__=='__main__':unittest.main()
