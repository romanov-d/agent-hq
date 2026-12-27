"""Independent OS process exercises the local scoped proof protocol end to end."""
from contextlib import closing
import json
import os
from pathlib import Path
import subprocess
import sys

from agenthq import core,private_access,proof_attestation as a
from test_proof_attestation import Fixture,SECRET


class ProofPlugin(Fixture):
    def setUp(self):
        super().setUp()
        self.auth_path=self.root/'owner.sqlite';out=self.root/'owner-credential.json'
        self.access=private_access.Access.provision(self.auth_path,self.db,[self.pid],out)
        self.credential=json.loads(out.read_text())['credential'];self.owner,_,_=self.access.login(self.credential)
        self.trust=self.root/'trust.json';self.trust.write_text(json.dumps(self.policy));self.trust.chmod(0o600)
        p=core.register(self.conn,str(self.root/'foreign'),name='private foreign')
        self.foreign=p['id']

    def cli(self,request,*args,ok=True):
        env=dict(os.environ,PYTHONPATH=str(Path(__file__).resolve().parents[1]),PYTHONDONTWRITEBYTECODE='1')
        cmd=[sys.executable,'-m','agenthq.proof_plugin',*map(str,args)]
        text=request if isinstance(request,str) else json.dumps(request)
        result=subprocess.run(cmd,input=text,env=env,text=True,capture_output=True,timeout=140)
        self.assertEqual(result.returncode,0 if ok else 1,result.stdout+result.stderr)
        self.assertEqual(result.stderr,'')
        data=json.loads(result.stdout);self.assertEqual(data['ok'],ok)
        for private in (SECRET,self.owner,self.credential,self.scope,str(self.repo),str(self.private)):
            self.assertNotIn(private,result.stdout+result.stderr)
        return data.get('result',data)

    def req(self,operation,**kw):return dict(schema=1,operation=operation,project_id=self.pid,owner_session=self.owner,**kw)
    def inspect_cli(self):return self.cli(self.req('inspect',attempt_id=self.aid),'--auth-db',self.auth_path)

    def test_independent_cli_signed_and_verified_without_signer_or_database(self):
        items=self.cli(self.req('list',limit=10),'--auth-db',self.auth_path)
        self.assertEqual(items['items'][0]['attempt_id'],self.aid)
        s=self.inspect_cli();self.assertEqual(s['source_sha'],self.sha);self.assertEqual(s['verdict'],'pass')
        expected=a.expected_subject(s)
        independently=self.cli(dict(schema=1,operation='source',source_sha=self.sha),'--repo-root',self.repo)
        self.assertEqual(expected['source_digest'],independently['source_digest'])
        request=self.req('issue',attempt_id=self.aid,reviewed_evidence_digest=s['evidence_digest'])
        self.cli(request,'--auth-db',self.auth_path,'--private-key',self.private,ok=False)
        e=self.cli(request,'--auth-db',self.auth_path,'--private-key',self.private,'--allow-sign')
        self.assertEqual(e['body']['subject']['evidence_digest'],s['evidence_digest'])
        # A separate verifier process receives only independent expected digests,
        # pinned public key and policy; neither private key nor workspace DB is needed.
        verify=dict(schema=1,operation='verify-portable',attestation=e,expected=expected)
        offline=self.cli(verify,'--public-key',self.public,'--trust-policy',self.trust)
        self.assertTrue(offline['signature_valid']);self.assertIsNone(offline['current'])
        live=self.cli(self.req('verify-live',attempt_id=self.aid,attestation=e),'--auth-db',self.auth_path,
                      '--public-key',self.public,'--trust-policy',self.trust)
        self.assertTrue(live['current'])
        self.policy['revoked_attestation_digests']=[e['attestation_digest']];self.trust.write_text(json.dumps(self.policy))
        self.cli(verify,'--public-key',self.public,'--trust-policy',self.trust,ok=False)

    def test_rebound_new_owner_grant_cannot_read_legacy_checkpoint(self):
        self.assertEqual(self.inspect_cli()['source_sha'],self.sha)
        replacement=self.root/'replacement';replacement.mkdir();self.git(replacement,'init','-q')
        (replacement/'unknown').write_text('Unrelated synthetic repository')
        self.git(replacement,'add','.');self.commit(replacement,'replacement')
        with self.conn:self.conn.execute('UPDATE projects SET path=? WHERE id=?',(str(replacement),self.pid))
        # Old grant rejected; a freshly authorized owner remains limited to the new registration.
        self.cli(self.req('list',limit=10),'--auth-db',self.auth_path,ok=False)
        auth=self.root/'new-owner.sqlite';out=self.root/'new-credential.json'
        self.access=private_access.Access.provision(auth,self.db,[self.pid],out)
        self.credential=json.loads(out.read_text())['credential'];self.owner,_,_=self.access.login(self.credential)
        self.assertEqual(self.cli(self.req('list',limit=10),'--auth-db',auth)['items'],[])
        self.cli(self.req('inspect',attempt_id=self.aid),'--auth-db',auth,ok=False)

    def test_foreign_stale_and_untrusted_fields_denied_no_database_writes(self):
        before=self.conn.total_changes
        self.inspect_cli()
        self.assertEqual(self.conn.total_changes,before)
        forged=self.req('inspect',attempt_id=self.aid);forged['project_id']=self.foreign
        error=self.cli(forged,'--auth-db',self.auth_path,ok=False)
        other=self.req('inspect',attempt_id=999999)
        self.assertEqual(self.cli(other,'--auth-db',self.auth_path,ok=False),error)
        bad=self.req('inspect',attempt_id=self.aid);bad['owner_session']='x'*43
        self.assertEqual(self.cli(bad,'--auth-db',self.auth_path,ok=False),error)
        self.cli({**self.req('inspect',attempt_id=self.aid),'scope_token':self.scope},'--auth-db',self.auth_path,ok=False)
        self.cli('{"schema":1,"schema":1,"operation":"source","source_sha":"x"}','--repo-root',self.repo,ok=False)
        self.cli(self.req('exec',attempt_id=self.aid),'--auth-db',self.auth_path,ok=False)
        self.access.revoke()
        self.cli(self.req('inspect',attempt_id=self.aid),'--auth-db',self.auth_path,ok=False)
