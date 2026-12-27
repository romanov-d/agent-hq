"""Synthetic exact Git source, actual independent checker and Ed25519 signatures."""
from contextlib import closing
import copy
import json
import os
from pathlib import Path
import subprocess
import sqlite3
import tempfile
import unittest
from unittest import mock

from agenthq import core,mission,planner,proof,proof_attestation as a,review_packet,runner

SECRET='synthetic-private-title-and-body'


class Fixture(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(prefix='hq-attest-fixture-');self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve();self.root.chmod(0o700);self.db=self.root/'hq.sqlite';self.db.touch(mode=0o600)
        self.repo=self.root/'repo';self.repo.mkdir()
        self.git(self.repo,'init','-q')
        (self.repo/'sample').write_text('pass')
        (self.repo/'test_sample.py').write_text("import unittest\nfrom pathlib import Path\nclass Test(unittest.TestCase):\n def test_sample(self): self.assertEqual(Path('sample').read_text(),'pass')\n")
        self.git(self.repo,'add','.');self.commit(self.repo,'baseline')
        self.base=self.git(self.repo,'rev-parse','HEAD')
        self.conn=core.connect(str(self.db));self.addCleanup(self.conn.close)
        p=core.register(self.conn,str(self.repo),name=SECRET);self.pid,self.scope=p['id'],p['scope_token']
        self.mid=mission.create_mission(self.conn,self.pid,SECRET)['id'];mission.pin_base(self.conn,self.mid,self.base)
        self.tid=mission.add_task(self.conn,self.mid,SECRET,body=SECRET,
            checks=[dict(argv=['python3','-m','unittest','discover','-p','test_sample.py'])])['id']
        j=mission.claim_next(self.conn,self.mid,'fixture-operator');self.aid=j['attempt_id']
        name=runner._name(self.mid,self.tid,self.aid);self.tree=self.root/name
        self.git(self.repo,'worktree','add','-b','agent-hq/'+name,str(self.tree),self.base)
        (self.tree/'notes.txt').write_text('Synthetic change')
        self.git(self.tree,'add','.');self.commit(self.tree,'check change');self.sha=self.git(self.tree,'rev-parse','HEAD')
        mission.checkpoint(self.conn,self.tid,j['lease_token'],self.sha,str(self.tree))
        mission.finish_attempt(self.conn,self.tid,j['lease_token'],'review');proof.verify_task(self.conn,self.tid,allow_execute=True)
        review_packet.declare(self.conn,self.aid,[])
        self.private=self.root/'authority.pem';self.public=self.root/'authority-public.pem';self.openssl=a._openssl_path()
        self.gen_key(self.private,self.public)
        self.policy=dict(schema=1,key_id=a.public_key_id(self.public),key_revoked=False,revoked_attestation_digests=[])

    def git(self,path,*args):return subprocess.check_output(['git','-C',str(path),*args],env=runner._git_env(),stderr=subprocess.DEVNULL,text=True).strip()
    def commit(self,path,msg):self.git(path,'-c','user.name=Synthetic','-c','user.email=synthetic@localhost','-c','commit.gpgSign=false','commit','-qm',msg)
    def gen_key(self,priv,pub):
        subprocess.run([self.openssl,'genpkey','-algorithm','ED25519','-out',str(priv)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=10)
        priv.chmod(0o600)
        subprocess.run([self.openssl,'pkey','-in',str(priv),'-pubout','-out',str(pub)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=10)
    def inspect(self):return a.inspect_evidence(self.conn,self.pid,self.scope,self.aid)
    def issue(self,subject=None,**kw):return a.issue(self.conn,self.pid,self.scope,self.aid,(subject or self.inspect())['evidence_digest'],
                                                                      self.private,allow_sign=True,**kw)
    def portable(self,envelope,subject,**kw):return a.verify_portable(envelope,self.public,self.policy,a.expected_subject(subject),**kw)
    def live(self,envelope):return a.verify_live(self.conn,self.pid,self.scope,self.aid,envelope,self.public,self.policy)


class Attestations(Fixture):
    def test_exact_projection_and_independent_source_digest(self):
        before=self.conn.total_changes;s=self.inspect()
        self.assertEqual(self.conn.total_changes,before)
        self.assertEqual((s['source_sha'],s['base_sha'],s['verdict'],s['tests_status'],s['observed_checks']),(self.sha,self.base,'pass','pass',1))
        self.assertTrue(s['source_rechecked']);self.assertFalse(s['compliance_certificate']);self.assertEqual(s['human_acceptance'],'unknown')
        self.assertEqual(a.source_digest(self.repo,self.sha)['source_digest'],s['source_digest'])
        text=json.dumps(s)
        for private in (SECRET,self.scope,str(self.repo),str(self.tree),'test_sample.py','fixture-operator','python3'):
            self.assertNotIn(private,text)
        item,=a.list_evidence(self.conn,self.pid,self.scope)['items'];self.assertFalse(item['source_rechecked']);self.assertTrue(item['proof_current'])
        # Independent local clone reproduces the exact committed source manifest; no external network.
        clone=self.root/'clone'
        subprocess.run(['git','clone','--local','-q',str(self.repo),str(clone)],env=runner._git_env(),check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        self.assertEqual(a.source_digest(clone,self.sha)['source_digest'],s['source_digest'])

    def test_real_signature_public_only_and_live(self):
        s=self.inspect();e=self.issue(s)
        self.assertEqual(len(e['signature']),128);self.assertEqual(e['body']['subject'],s)
        result=self.portable(e,s);self.assertTrue(result['signature_valid']);self.assertIsNone(result['current'])
        self.assertEqual(self.live(e)['current'],True)
        self.assertFalse(result['compliance_certificate'])
        with self.assertRaises(a.AttestationError):a.issue(self.conn,self.pid,self.scope,self.aid,s['evidence_digest'],self.private)
        with self.assertRaises(a.AttestationError):a.issue(self.conn,self.pid,self.scope,self.aid,'0'*64,self.private,allow_sign=True)

    def test_forgery_wrong_key_expiry_and_revocation(self):
        s=self.inspect();e=self.issue(s,ttl_seconds=60,now=1000)
        self.assertTrue(self.portable(e,s,now=1010)['signature_valid'])
        with self.assertRaises(a.AttestationError):self.portable(e,s,now=1060)
        forged=copy.deepcopy(e);forged['signature']='0'*128;forged['attestation_digest']=a._digest({k:v for k,v in forged.items() if k!='attestation_digest'})
        with self.assertRaises(a.AttestationError):self.portable(forged,s,now=1010)
        modified=copy.deepcopy(e);modified['body']['subject']['source_digest']='1'*64
        sub=modified['body']['subject'];sub['evidence_digest']=a._digest({k:v for k,v in sub.items() if k!='evidence_digest'})
        modified['attestation_digest']=a._digest({k:v for k,v in modified.items() if k!='attestation_digest'})
        with self.assertRaises(a.AttestationError):self.portable(modified,sub,now=1010)
        private2=self.root/'other.pem';public2=self.root/'other-public.pem';self.gen_key(private2,public2)
        with self.assertRaises(a.AttestationError):a.verify_portable(e,public2,self.policy,a.expected_subject(s),now=1010)
        self.policy['key_revoked']=True
        with self.assertRaises(a.AttestationError):self.portable(e,s,now=1010)
        self.policy['key_revoked']=False;self.policy['revoked_attestation_digests']=[e['attestation_digest']]
        with self.assertRaises(a.AttestationError):self.portable(e,s,now=1010)

    def test_dirty_source_hidden_index_and_untracked_invalidate(self):
        s=self.inspect();e=self.issue(s)
        # Raw content check, even if Git assume-unchanged would mask edits.
        self.git(self.tree,'update-index','--assume-unchanged','sample');(self.tree/'sample').write_text('changed')
        with self.assertRaises(a.AttestationError):self.live(e)
        (self.tree/'sample').write_text('pass');self.git(self.tree,'update-index','--no-assume-unchanged','sample')
        self.assertTrue(self.live(e)['current'])
        (self.tree/'untracked').touch()
        with self.assertRaises(a.AttestationError):self.live(e)
        (self.tree/'untracked').unlink()
        self.assertTrue(self.live(e)['current'])
        (self.tree/'notes.txt').write_text('different commit');self.git(self.tree,'add','.');self.commit(self.tree,'new commit')
        with self.assertRaises(a.AttestationError):self.live(e)
        # Portable verification still authenticates the historical envelope only.
        self.assertIsNone(self.portable(e,s)['current'])

    def test_proof_row_change_invalidates_and_incomplete_never_signs(self):
        s=self.inspect();e=self.issue(s)
        row=self.conn.execute('SELECT results_json FROM mission_evidence WHERE attempt_id=?',(self.aid,)).fetchone()
        r=json.loads(row[0]);r[0]['output_bytes']=r[0].get('output_bytes',0)+1
        with self.conn:self.conn.execute('UPDATE mission_evidence SET results_json=? WHERE attempt_id=?',(json.dumps(r),self.aid))
        now=self.inspect();self.assertNotEqual(now['proof_digest'],s['proof_digest'])
        with self.assertRaises(a.AttestationError):self.live(e)
        with self.conn:self.conn.execute('DELETE FROM review_policies WHERE attempt=?',(self.aid,))
        incomplete=self.inspect();self.assertEqual(incomplete['verdict'],'incomplete')
        with self.assertRaises(a.AttestationError):self.issue(incomplete)

    def test_fresh_restore_and_project_rebind_invalidate_live(self):
        s=self.inspect();e=self.issue(s)
        restored=self.root/'restored.sqlite'
        with closing(core.connect(str(restored))) as c:
            self.conn.backup(c)
            observed=a.inspect_evidence(c,self.pid,self.scope,self.aid)
            self.assertNotEqual(observed['registration_digest'],s['registration_digest'])
            with self.assertRaises(a.AttestationError):a.verify_live(c,self.pid,self.scope,self.aid,e,self.public,self.policy)
        with self.conn:self.conn.execute('UPDATE projects SET path=? WHERE id=?',(str(self.root/'rebound'),self.pid))
        with self.conn:self.conn.execute('UPDATE projects SET path=? WHERE id=?',(str(self.repo),self.pid))
        with self.assertRaises(ValueError):self.live(e)
        fresh=self.conn.execute('SELECT scope_token FROM projects WHERE id=?',(self.pid,)).fetchone()[0]
        self.assertNotEqual(fresh,self.scope)
        with self.assertRaises(a.AttestationError):a.verify_live(self.conn,self.pid,fresh,self.aid,e,self.public,self.policy)

    def checkpoint_for(self, mid, tid, repo, base, *, external=None):
        job=mission.claim_next(self.conn,mid,'fixture-operator');self.assertEqual(job['id'],tid)
        aid=job['attempt_id'];name=runner._name(mid,tid,aid);tree=self.root/name
        self.git(repo,'worktree','add','-b','agent-hq/'+name,str(tree),base)
        (tree/'notes.txt').write_text('Synthetic independent checkpoint')
        self.git(tree,'add','.');self.commit(tree,'new check change');sha=self.git(tree,'rev-parse','HEAD')
        if external is not None:planner.capture_external(self.conn,job,mission.get_task(self.conn,external))
        mission.checkpoint(self.conn,tid,job['lease_token'],sha,str(tree))
        mission.finish_attempt(self.conn,tid,job['lease_token'],'review');proof.verify_task(self.conn,tid,allow_execute=True)
        review_packet.declare(self.conn,aid,[])
        return aid

    def test_legacy_registration_immutable_and_old_rows_remain_inert(self):
        expected=self.inspect()
        original=self.conn.execute('SELECT * FROM mission_attestation_bindings WHERE mission_id=?',(self.mid,)).fetchone()
        self.assertNotIn(self.scope,json.dumps(dict(original)))
        with self.assertRaises(sqlite3.IntegrityError),self.conn:
            self.conn.execute('UPDATE mission_attestation_bindings SET scope_digest=? WHERE mission_id=?',('a'*64,self.mid))
        with self.assertRaises(sqlite3.IntegrityError),self.conn:
            self.conn.execute('INSERT OR REPLACE INTO mission_attestation_bindings VALUES(?,?,?)',(self.mid,self.pid,'a'*64))
        # Simulate the legacy store before the new schema existed. No backfill on read.
        with self.conn:
            self.conn.execute('DROP TABLE mission_attestation_bindings')
            self.conn.execute('DELETE FROM meta WHERE key=?',(mission._ATTESTATION_BINDINGS,))
        before=self.conn.total_changes
        self.assertEqual(a.list_evidence(self.conn,self.pid,self.scope)['items'],[])
        with mock.patch.object(a.snapshot,'_repo_row',side_effect=AssertionError('legacy Git access')):
            with self.assertRaises(a.AttestationError):self.inspect()
        self.assertEqual(self.conn.total_changes,before)
        self.assertTrue(mission.get_task(self.conn,self.tid)['proof_current'])
        # New work remains fully usable; old rows are never silently rebound.
        mid=mission.create_mission(self.conn,self.pid,'new fixture')['id'];mission.pin_base(self.conn,mid,self.base)
        tid=mission.add_task(self.conn,mid,'new fixture',checks=[dict(argv=['python3','-m','unittest','discover','-p','test_sample.py'])])['id']
        aid=self.checkpoint_for(mid,tid,self.repo,self.base)
        new=a.inspect_evidence(self.conn,self.pid,self.scope,aid)
        self.assertEqual(new['verdict'],'pass');self.assertNotEqual(new['evidence_digest'],expected['evidence_digest'])
        self.assertEqual([x['attempt_id'] for x in a.list_evidence(self.conn,self.pid,self.scope)['items']],[aid])

    def test_rebound_registration_denied_before_git_including_same_root(self):
        old=self.inspect();issued=self.issue(old)
        new_repo=self.root/'rebound';new_repo.mkdir();self.git(new_repo,'init','-q')
        (new_repo/'different.txt').write_text('Different synthetic repo');self.git(new_repo,'add','.');self.commit(new_repo,'different')
        # Normal current mutation already refuses rebinding a project with missions.
        with self.assertRaises(ValueError):core.set_project(self.conn,self.pid,expected_scope_token=self.scope,path=str(new_repo))
        # Defensive scenario: historical/imported DB or direct local SQL rebind.
        for path in (new_repo,self.repo):
            with self.conn:self.conn.execute('UPDATE projects SET path=? WHERE id=?',(str(path),self.pid))
            token=self.conn.execute('SELECT scope_token FROM projects WHERE id=?',(self.pid,)).fetchone()[0]
            self.assertNotEqual(token,self.scope)
            self.assertEqual(a.list_evidence(self.conn,self.pid,token)['items'],[])
            with mock.patch.object(a.snapshot,'_repo_row',side_effect=AssertionError('rebound Git access')):
                with self.assertRaises(a.AttestationError):a.inspect_evidence(self.conn,self.pid,token,self.aid)
                with self.assertRaises(a.AttestationError):a.issue(self.conn,self.pid,token,self.aid,old['evidence_digest'],self.private,allow_sign=True)
        self.assertIsNone(self.portable(issued,old)['current'])
        mid=mission.create_mission(self.conn,self.pid,'fresh registration')['id'];mission.pin_base(self.conn,mid,self.base)
        tid=mission.add_task(self.conn,mid,'fresh registration',checks=[dict(argv=['python3','-m','unittest','discover','-p','test_sample.py'])])['id']
        aid=self.checkpoint_for(mid,tid,self.repo,self.base)
        self.assertEqual(a.inspect_evidence(self.conn,self.pid,token,aid)['verdict'],'pass')
        self.assertEqual([row['attempt_id'] for row in a.list_evidence(self.conn,self.pid,token)['items']],[aid])

    def test_materialized_plan_prerequisite_scope_bound_before_foreign_git(self):
        second=self.root/'second';second.mkdir();self.git(second,'init','-q')
        for name in ('sample','test_sample.py'):(second/name).write_bytes((self.repo/name).read_bytes())
        self.git(second,'add','.');self.commit(second,'second repo');base2=self.git(second,'rev-parse','HEAD')
        other=core.register(self.conn,str(second));pid2,token2=other['id'],other['scope_token']
        checks=[dict(argv=['python3','-m','unittest','discover','-p','test_sample.py'])]
        spec=dict(schema=1,objective='Two repository scope fixture',repositories=[
            dict(key='first',project_id=self.pid,scope_token=self.scope,base_sha=self.base),
            dict(key='second',project_id=pid2,scope_token=token2,base_sha=base2)],tasks=[
            dict(key='parent',repository='first',title='Parent fixture',checks=checks),
            dict(key='child',repository='second',title='Child fixture',depends_on=['parent'],checks=checks)],milestones=[])
        plan=planner.apply_plan(self.conn,spec,allow_create=True)
        parents={x['key']:x for x in plan['nodes']};parent,child=parents['parent'],parents['child']
        pa=self.checkpoint_for(parent['mission_id'],parent['task_id'],self.repo,self.base)
        ca=self.checkpoint_for(child['mission_id'],child['task_id'],second,base2,external=parent['task_id'])
        allowed={self.pid,pid2}
        self.assertEqual(a.inspect_evidence(self.conn,self.pid,self.scope,pa)['verdict'],'pass')
        self.assertEqual(a.inspect_evidence(self.conn,pid2,token2,ca,allowed_project_ids=allowed)['verdict'],'pass')
        with self.assertRaises(a.AttestationError):a.inspect_evidence(self.conn,pid2,token2,ca)
        # Foreign scope rotated while proof rows and old repository path remain.
        with self.conn:
            self.conn.execute('UPDATE projects SET path=? WHERE id=?',(str(self.root/'former'),self.pid))
            self.conn.execute('UPDATE projects SET path=? WHERE id=?',(str(self.repo),self.pid))
        original=a.snapshot._repo_row
        def no_foreign(conn,pid,token):
            self.assertNotEqual(pid,self.pid,'foreign registration accessed after scope change')
            return original(conn,pid,token)
        with mock.patch.object(a.snapshot,'_repo_row',side_effect=no_foreign):
            with self.assertRaises(a.AttestationError):a.inspect_evidence(self.conn,pid2,token2,ca,allowed_project_ids=allowed)


    def test_cross_scope_denied_before_git_and_private_key_permissions(self):
        p=core.register(self.conn,str(self.root/'foreign'));s=self.inspect()
        with mock.patch.object(a.snapshot,'_repo_row',side_effect=AssertionError('foreign Git access')):
            with self.assertRaises(a.AttestationError):a.inspect_evidence(self.conn,p['id'],p['scope_token'],self.aid)
        self.private.chmod(0o644)
        with self.assertRaises(a.AttestationError):self.issue(s)
        self.private.chmod(0o600)


if __name__=='__main__':unittest.main()
