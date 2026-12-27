"""Synthetic exact library versions, private corpus, actual local Ed25519 review."""
from concurrent.futures import ThreadPoolExecutor
import copy
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from agenthq import audit_ledger, core, proof_attestation as attest, rule_library as lib, rule_rollout as rollout, team_access as teams


class RolloutTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(prefix='hq-rollout-test-'); self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve(); self.root.chmod(0o700);self.path=self.root/'fixture.db'
        self.conn=core.connect(str(self.path)); self.addCleanup(self.conn.close)
        self.owner=teams.bootstrap(self.conn,'org-a',owner_authorized=True)
        self.foreign=teams.bootstrap(self.conn,'org-b',owner_authorized=True)
        self.conn.execute("INSERT INTO projects(id,slug,name) VALUES(1,'one','one'),(2,'two','two')");self.conn.commit()
        self.token,self.other_token=[r[0] for r in self.conn.execute('SELECT scope_token FROM projects ORDER BY id')]
        teams.register_project(self.conn,self.owner['credential'],'org-a',1,self.token,owner_authorized=True)
        teams.register_project(self.conn,self.foreign['credential'],'org-b',2,self.other_token,owner_authorized=True)
        self.op=self.member('operator'); self.rev=self.member('reviewer')
        self.key=self.root/'reviewer.pem';self.public=self.root/'reviewer-public.pem'
        exe=attest._openssl_path()
        subprocess.run([exe,'genpkey','-algorithm','ED25519','-out',str(self.key)],check=True,
                       stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=10);self.key.chmod(0o600)
        subprocess.run([exe,'pkey','-in',str(self.key),'-pubout','-out',str(self.public)],check=True,
                       stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=10)
        self.key_id=attest.public_key_id(self.public)
        self.rules={}
        self.add('1.0.0','# Safe text\nREVIEW_MARKER\nABC-PRIVATE-FIXTURE')
        self.add('1.1.0','# Safe revised text\nREVIEW_MARKER\nABC-PRIVATE-FIXTURE\nNever execute shell snippets.')
        self.add('1.2.0','# Safe incomplete text')
        self.add('1.3.0','# Safe final text\nREVIEW_MARKER\nABC-PRIVATE-FIXTURE')
        self.corpus={'schema':1,'salt':'a'*64,'cases':[
            {'kind':'exists','path':'RULE.md'},
            {'kind':'contains','path':'RULE.md','literal':'ABC-PRIVATE-FIXTURE'},
            {'kind':'absent','path':'RULE.md','literal':'forbidden synthetic action'},
            {'kind':'max_bytes','path':'RULE.md','limit':512}]}

    def member(self,role):
        i=teams.invite(self.conn,self.owner['credential'],'org-a',role,
                       project_grants=[{'project_id':1,'scope_token':self.token,'role':role}])
        return teams.activate(self.conn,'org-a',i['invitation'])

    def add(self,version,text):
        d=lib.create_draft(self.conn,1,self.token,'local/fixture','rule',version,'MIT',{'RULE.md':text},allow_create=True)
        p=lib.preview_publish(self.conn,1,self.token,d['draft_id'],d['revision'])
        self.rules[version]=lib.publish(self.conn,1,self.token,d['draft_id'],d['revision'],p['review_digest'],allow_publish=True)

    def args(self,operation='recommend',baseline='1.0.0',candidate='1.1.0',corpus=None):
        return ('org-a',1,self.token,operation,'local/fixture',baseline,candidate,corpus or self.corpus)

    def preview(self,*args,**kw):
        return rollout.preview(self.conn,self.op['credential'],*self.args(*args,**kw))

    def record(self,sha,*args,reviewer=None,key_id=None,approve=True,**kw):
        return rollout.record(self.conn,self.op['credential'],(reviewer or self.rev)['credential'],
                              *self.args(*args,**kw),sha,self.key,self.public,key_id or self.key_id,approve=approve)

    def test_same_corpus_signed_review_no_activation_wallet_proof_or_raw_text(self):
        before=self.conn.total_changes; p=self.preview()
        self.assertEqual(self.conn.total_changes,before)
        with patch('socket.socket.connect',side_effect=AssertionError('no network')):
            result=self.record(p['review_digest'])
        receipt=result['receipt']; body=receipt['body']; plan=body['plan']; c=plan['comparison']
        self.assertEqual(c['baseline_scores'],{'passed':4,'total':4});self.assertEqual(c['candidate_scores'],c['baseline_scores'])
        self.assertEqual(c['candidate']['manifest_digest'],self.rules['1.1.0']['manifest_digest'])
        self.assertEqual(body['reviewer_id'],self.rev['member_id']); self.assertFalse(plan['activation_performed'])
        self.assertFalse(plan['runtime_quality_verified']);self.assertFalse(plan['execution_authorized'])
        self.assertFalse(plan['auto_charge']);self.assertEqual(plan['provider_calls'],0)
        self.assertTrue(rollout.verify_signature(receipt,self.public,self.key_id,p['review_digest'])['signature_valid'])
        text=json.dumps(receipt)
        for secret in (self.token,self.op['credential'],self.rev['credential'],self.corpus['salt'],'ABC-PRIVATE-FIXTURE','RULE.md',str(self.path)):
            self.assertNotIn(secret,text)
        again=self.record(p['review_digest']);self.assertTrue(again['replayed'])
        self.assertEqual(again['receipt'],receipt)
        self.assertEqual(self.conn.execute('SELECT count(*) FROM rule_rollout_records').fetchone()[0],1)
        self.assertFalse(lib.inspect_version(self.conn,1,self.token,'local/fixture','1.1.0')['activation_performed'])
        self.assertFalse(self.conn.execute("SELECT 1 FROM sqlite_master WHERE name='registry_pins'").fetchone())

    def test_stale_head_and_exact_rollback_recommendation(self):
        stale=self.preview(candidate='1.3.0');p=self.preview();r=self.record(p['review_digest'])
        with self.assertRaises(ValueError): self.record(stale['review_digest'],candidate='1.3.0')
        with self.assertRaises(ValueError):self.preview('rollback','1.1.0','1.3.0')
        changed=copy.deepcopy(self.corpus);changed['salt']='b'*64
        with self.assertRaises(ValueError): self.preview('rollback','1.1.0','1.0.0',corpus=changed)
        p2=self.preview('rollback','1.1.0','1.0.0');rb=self.record(p2['review_digest'],'rollback','1.1.0','1.0.0')
        self.assertEqual(rb['receipt']['body']['plan']['comparison']['candidate']['version'],'1.0.0')
        self.assertEqual(rb['receipt']['body']['plan']['expected_head'],r['receipt']['receipt_digest'])
        again=self.record(p['review_digest']);self.assertTrue(again['replayed'])
        self.assertEqual(again['current_recommendation_digest'],rb['receipt']['receipt_digest'])

    def test_failed_candidate_compare_only(self):
        p=self.preview(candidate='1.2.0')
        self.assertEqual(p['plan']['comparison']['candidate_scores']['passed'],3)
        with self.assertRaises(ValueError):self.record(p['review_digest'],candidate='1.2.0')
        p=self.preview('compare',candidate='1.2.0');r=self.record(p['review_digest'],'compare',candidate='1.2.0')
        self.assertIsNone(r['current_recommendation_digest']);self.assertFalse(r['receipt']['body']['plan']['runtime_quality_verified'])

    def test_self_review_org_project_scope_bad_signature_and_revocation(self):
        p=self.preview()
        with self.assertRaises(ValueError):self.record(p['review_digest'],reviewer=self.op)
        with self.assertRaises(ValueError):
            rollout.preview(self.conn,self.foreign['credential'],*self.args())
        viewer=self.member('viewer')
        with self.assertRaises(ValueError):self.record(p['review_digest'],reviewer=viewer)
        with self.assertRaises(ValueError):self.record(p['review_digest'],key_id='f'*64)
        with self.assertRaises(ValueError):self.record(p['review_digest'],approve=False)
        teams.revoke_member(self.conn,self.owner['credential'],'org-a',self.rev['member_id'])
        with self.assertRaises(ValueError):self.record(p['review_digest'])
        self.assertFalse(rollout._schema(self.conn))

    def test_frozen_input_archive_and_rollback_on_audit_failure(self):
        p=self.preview(); modified=copy.deepcopy(self.corpus); modified['cases'][0]={'kind':'exists','path':'README.md'}
        with self.assertRaises(ValueError):self.record(p['review_digest'],corpus=modified)
        before=self.conn.execute('SELECT count(*) FROM audit_ledger_events').fetchone()[0]
        append=audit_ledger.append_in_transaction
        def fail(conn,scope,event,*a,**kw):
            if event['action']=='receipt.attach':raise ValueError('injected fixture failure')
            return append(conn,scope,event,*a,**kw)
        with patch.object(audit_ledger,'append_in_transaction',side_effect=fail):
            with self.assertRaises(ValueError):self.record(p['review_digest'])
        self.assertEqual(self.conn.execute('SELECT count(*) FROM audit_ledger_events').fetchone()[0],before)
        self.assertFalse(rollout._schema(self.conn))
        lib.archive_version(self.conn,1,self.token,'local/fixture','1.1.0',self.rules['1.1.0']['manifest_digest'],allow_archive=True)
        with self.assertRaises(ValueError):self.record(p['review_digest'])

    def test_signature_independently_denies_tamper_and_receipt_immutable(self):
        p=self.preview();r=self.record(p['review_digest'])['receipt']
        forged=copy.deepcopy(r);forged['signature']='0'*128;forged['receipt_digest']=rollout.hash_obj([forged['body'],forged['signature']])
        with self.assertRaises(ValueError):rollout.verify_signature(forged,self.public,self.key_id,p['review_digest'])
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("UPDATE rule_rollout_records SET receipt='{}'")
        self.conn.rollback()
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute('DELETE FROM rule_rollout_records')
        self.conn.rollback()

    def test_actual_cli_two_prompt_credentials_and_signed_record(self):
        c=self.root/'corpus.json';c.write_text(json.dumps(self.corpus))
        argv=[sys.executable,'-m','agenthq.rule_rollout','--db',str(self.path),'--org','org-a','--project-id','1',
              '--secrets-stdin','--operation','recommend','--rule-id','local/fixture',
              '--baseline','1.0.0','--candidate','1.1.0','--corpus',str(c)]
        def run(*op):
            r=subprocess.run(argv+list(op),input=self.token+'\n'+self.op['credential']+'\n'+(self.rev['credential']+'\n' if op[0]=='record' else ''),capture_output=True,text=True,timeout=30)
            self.assertNotIn(self.op['credential'],r.stdout+r.stderr); self.assertNotIn(self.rev['credential'],r.stdout+r.stderr); self.assertNotIn(self.token,r.stdout+r.stderr);return r
        p=run('preview');self.assertEqual(p.returncode,0,p.stderr);sha=json.loads(p.stdout)['review_digest']
        a=run('record','--review-digest',sha,'--private-key',str(self.key),'--public-key',str(self.public),
              '--key-id',self.key_id,'--approve')
        self.assertEqual(a.returncode,0,a.stderr)
        self.assertTrue(rollout.verify_signature(json.loads(a.stdout)['receipt'],self.public,self.key_id,sha)['signature_valid'])
        receipt=self.root/'receipt.json';receipt.write_text(a.stdout)
        verify=subprocess.run([sys.executable,'-m','agenthq.rule_rollout','verify-receipt',
            '--receipt',str(receipt),'--public-key',str(self.public),'--key-id',self.key_id,'--review-digest',sha],
            capture_output=True,text=True,timeout=30)
        self.assertEqual(verify.returncode,0,verify.stderr);self.assertTrue(json.loads(verify.stdout)['signature_valid'])

    def test_concurrent_same_review_single_receipt(self):
        sha=self.preview()['review_digest']
        def worker(_):
            conn=sqlite3.connect(str(self.path));conn.row_factory=sqlite3.Row;conn.execute('PRAGMA foreign_keys=ON')
            try:
                return rollout.record(conn,self.op['credential'],self.rev['credential'],*self.args(),
                                      sha,self.key,self.public,self.key_id,approve=True)
            finally:conn.close()
        with ThreadPoolExecutor(max_workers=2) as pool: results=list(pool.map(worker,range(2)))
        self.assertEqual({r['replayed'] for r in results},{True,False})
        self.assertEqual(results[0]['receipt'],results[1]['receipt'])
        self.assertEqual(self.conn.execute('SELECT count(*) FROM rule_rollout_records').fetchone()[0],1)

    def test_fresh_database_store_and_missing_absent_not_pass(self):
        changed=copy.deepcopy(self.corpus)
        changed['cases']=[{'kind':'absent','path':'README.md','literal':'not present'}]
        p=self.preview('compare',corpus=changed)
        self.assertEqual(p['plan']['comparison']['baseline_scores'],{'passed':0,'total':1})
        self.assertEqual(p['plan']['comparison']['candidate_scores'],{'passed':0,'total':1})
        changed['cases']*=2
        with self.assertRaises(ValueError):self.preview('compare',corpus=changed)
        plan=self.preview()
        path=self.root/'copy.db'; conn=sqlite3.connect(str(path)); self.addCleanup(conn.close)
        self.conn.backup(conn);conn.row_factory=sqlite3.Row
        copy_plan=rollout.preview(conn,self.op['credential'],*self.args())
        self.assertNotEqual(plan['review_digest'],copy_plan['review_digest'])
        with self.assertRaises(ValueError):rollout.record(conn,self.op['credential'],self.rev['credential'],
             *self.args(),plan['review_digest'],self.key,self.public,self.key_id,approve=True)
        self.assertFalse(rollout._schema(conn))

    def test_profile_dependency_archive_denies_existing_review(self):
        def add_profile(version):
            pins={'schema':lib.PROFILE_SCHEMA,'rules':[{'source':'library','ref':'local/fixture',
                  'version':'1.0.0','digest':self.rules['1.0.0']['manifest_digest']}]}
            d=lib.create_draft(self.conn,1,self.token,'local/profile','profile',version,'MIT',{'PROFILE.json':json.dumps(pins)},allow_create=True)
            p=lib.preview_publish(self.conn,1,self.token,d['draft_id'],d['revision'])
            return lib.publish(self.conn,1,self.token,d['draft_id'],d['revision'],p['review_digest'],allow_publish=True)
        add_profile('1.0.0');add_profile('2.0.0')
        corpus={'schema':1,'salt':'c'*64,'cases':[{'kind':'exists','path':'PROFILE.json'}]}
        args=('org-a',1,self.token,'recommend','local/profile','1.0.0','2.0.0',corpus)
        p=rollout.preview(self.conn,self.op['credential'],*args)
        lib.archive_version(self.conn,1,self.token,'local/fixture','1.0.0',self.rules['1.0.0']['manifest_digest'],allow_archive=True)
        with self.assertRaises(ValueError):rollout.record(self.conn,self.op['credential'],self.rev['credential'],
                 *args,p['review_digest'],self.key,self.public,self.key_id,approve=True)
        self.assertFalse(rollout._schema(self.conn))

    def test_review_epoch_changes_after_grant_aba_and_rotation(self):
        sha=self.preview()['review_digest']
        teams.change_project_role(self.conn,self.owner['credential'],'org-a',1,self.token,self.op['member_id'],None)
        teams.change_project_role(self.conn,self.owner['credential'],'org-a',1,self.token,self.op['member_id'],'operator')
        with self.assertRaises(ValueError):self.record(sha)
        sha=self.preview()['review_digest'];self.op=teams.rotate_access(self.conn,self.op['credential'],'org-a')
        with self.assertRaises(ValueError):self.record(sha)
        sha=self.preview()['review_digest'];r=self.record(sha)
        self.assertFalse(r['replayed'])
        self.rev=teams.rotate_access(self.conn,self.rev['credential'],'org-a')
        with self.assertRaises(ValueError):self.record(sha)
        self.assertEqual(self.conn.execute('SELECT count(*) FROM rule_rollout_records').fetchone()[0],1)

    def test_real_restore_keeps_historical_signature_not_rollout_authority(self):
        from contextlib import closing
        from agenthq import selfhost_backup
        p=self.preview(); original=self.record(p['review_digest'])['receipt']
        pending=self.preview('rollback','1.1.0','1.0.0')['review_digest']
        bundle=self.root/'bundle';dest=self.root/'restored'
        selfhost_backup.create_backup(self.path,bundle)
        summary=selfhost_backup.restore_backup(bundle,dest)
        self.assertTrue(summary['quarantined_team_access']['credentials_revoked'])
        with closing(core.connect(summary['database'])) as copy:
            historical=copy.execute('SELECT receipt FROM rule_rollout_records').fetchone()
            self.assertEqual(json.loads(historical[0]),original)
            self.assertTrue(rollout.verify_signature(original,self.public,self.key_id,p['review_digest'])['signature_valid'])
            args=self.args('rollback','1.1.0','1.0.0')
            with self.assertRaises(ValueError):
                rollout.preview(copy,self.op['credential'],*args)
            # Test-only authority renewal to confirm store fencing independently
            # of blanket restore credential revocation. No production recovery.
            with teams._write(copy):
                fresh_op,_=teams._issue_access(copy,self.op['member_id'],teams._now(None),3600)
                fresh_rev,_=teams._issue_access(copy,self.rev['member_id'],teams._now(None),3600)
            with self.assertRaises(ValueError):rollout.preview(copy,fresh_op,*args)
            with self.assertRaises(ValueError):
                rollout.record(copy,fresh_op,fresh_rev,*args,pending,self.key,self.public,self.key_id,approve=True)
            fresh=rollout.preview(copy,fresh_op,*self.args())
            self.assertIsNone(fresh['plan']['expected_head'])
            self.assertNotEqual(fresh['review_digest'],p['review_digest'])
            new=rollout.record(copy,fresh_op,fresh_rev,*self.args(),fresh['review_digest'],
                               self.key,self.public,self.key_id,approve=True)
            self.assertNotEqual(new['receipt']['receipt_digest'],original['receipt_digest'])
            self.assertEqual(copy.execute('SELECT count(*) FROM rule_rollout_records').fetchone()[0],2)
        self.assertEqual(self.preview('rollback','1.1.0','1.0.0')['review_digest'],pending)
        self.assertEqual(self.conn.execute('SELECT count(*) FROM rule_rollout_records').fetchone()[0],1)

    def test_real_pty_three_hidden_values_and_no_secret_echo_on_errors(self):
        from pty_secret_fixture import run_pty
        c=self.root/'corpus.json';c.write_text(json.dumps(self.corpus))
        argv=[sys.executable,'-m','agenthq.rule_rollout','--db',str(self.path),'--org','org-a','--project-id','1',
              '--operation','recommend','--rule-id','local/fixture','--baseline','1.0.0','--candidate','1.1.0','--corpus',str(c)]
        prompts=[('Project registration token: ',self.token),('Team operator credential: ',self.op['credential'])]
        secrets=[self.token,self.op['credential'],self.rev['credential']]
        code,out=run_pty(argv+['preview'],prompts)
        self.assertEqual(code,0)
        p=self.preview();sha=p['review_digest']
        self.assertIn(sha,out)
        command=argv+['record','--review-digest',sha,'--private-key',str(self.key),'--public-key',str(self.public),
                       '--key-id',self.key_id,'--approve']
        code,recorded=run_pty(command,prompts+[('Independent reviewer credential: ',self.rev['credential'])])
        self.assertEqual(code,0)
        self.assertEqual(self.conn.execute('SELECT count(*) FROM rule_rollout_records').fetchone()[0],1)
        for secret in secrets:
            self.assertNotIn(secret,out+recorded)
        for invalid in (['--credential',self.op['credential']],['--project-token',self.token],['--secrets-std']):
            result=subprocess.run(argv+invalid+['preview'],capture_output=True,text=True,timeout=10,input='')
            self.assertEqual(result.returncode,2)
            for secret in secrets:self.assertNotIn(secret,result.stdout+result.stderr)
