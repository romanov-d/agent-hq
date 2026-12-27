"""Local retention reviews against real team authorization and audit ledger."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, redirect_stdout
import hashlib
from io import StringIO
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from agenthq import audit_ledger as audit, audit_retention as retention, core, selfhost_backup, team_access as team


class RetentionTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.path=str(self.root/'test.db')
        self.db=core.connect(self.path)
        self.addCleanup(self.db.close)
        self.now=int(time.time())
        self.first=self.now-2*86400
        self.admin=team.bootstrap(self.db,'org-a',owner_authorized=True,ttl_seconds=10*86400,now=self.first)
        self.foreign=team.bootstrap(self.db,'org-b',owner_authorized=True,ttl_seconds=10*86400,now=self.first)
        self.credential=self.admin['credential']
        self.scope=self.project('org-a','sample',self.admin)
        self.other=self.project('org-b','foreign',self.foreign)
        self.middle=audit.anchor(self.db,self.scope)['head_seq']
        self.event(self.scope,1,self.first+8)
        self.event(self.scope,2,self.now-10)
        self.event(self.scope,3,self.first+9)
        self.event(self.other,4,self.first+5)
        self.anchor=audit.anchor(self.db,self.scope)
        self.kw=dict(keep_days=1,as_of=self.now,now=self.now)
    def project(self,org,name,admin):
        p=core.register(self.db,str(self.root/name))
        pid,token=p['id'],p['scope_token']
        team.register_project(self.db,admin['credential'],org,pid,token,owner_authorized=True,now=self.first+1)
        team.change_project_role(self.db,admin['credential'],org,pid,token,admin['member_id'],'admin',now=self.first+2)
        return dict(org_id=org,project_id=pid,scope_token=token)
    def event(self,scope,n,at):
        audit.append(self.db,scope,dict(event_id=hashlib.sha256(str(n).encode()).hexdigest(),
            actor_id='private-id-fixture',actor_role='operator',action='job.enqueue',
            target_kind='job',target_id='private-target-fixture',outcome='committed'),occurred_at=at)
    def preview(self,conn=None,credential=None,scope=None,**kw):
        options=dict(self.kw,**kw)
        return retention.preview(conn or self.db,credential or self.credential,scope or self.scope,**options)
    def approve(self,digest,conn=None,credential=None,scope=None,**kw):
        options=dict(self.kw,allow_anchor=True)
        options.update(kw)
        return retention.approve(conn or self.db,credential or self.credential,scope or self.scope,
                                 reviewed_digest=digest,**options)
    def test_report_prefix_and_redaction_no_mutation(self):
        changes=self.db.total_changes
        report=self.preview(trusted_anchor=self.anchor)['report']
        self.assertEqual(report['counts'],{'eligible_prefix':self.middle+1,'older_after_prefix':1,'not_older':1})
        self.assertEqual(report['prefix_by_action']['job.enqueue'],1)
        self.assertEqual(report['externally_anchored_through'],self.anchor['head_seq'])
        self.assertEqual(changes,self.db.total_changes)
        output=json.dumps(report)
        for secret in ('org-a','org-b','private-id-fixture','private-target-fixture',
                        self.admin['member_id'],self.credential,self.scope['scope_token']):
            self.assertNotIn(secret,output)
        self.assertFalse(report['retention_enforced'])
        self.assertFalse(report['offsite_verified'])
        self.assertFalse(report['pruned'])
    def test_approved_digest_immutable_and_idempotent_under_race(self):
        prepared=self.preview()
        digest=prepared['review_digest']
        for changes in (dict(allow_anchor=False),dict(keep_days=2),dict(as_of=self.now+1)):
            with self.assertRaises(ValueError):
                self.approve(digest,**changes)
        with self.assertRaises(ValueError):self.approve('f'*64)
        self.assertEqual(audit.anchor(self.db,self.scope),self.anchor)
        barrier=threading.Barrier(4)
        def race(_):
            with closing(core.connect(self.path)) as conn:
                barrier.wait(timeout=10)
                return self.approve(digest,conn)
        with ThreadPoolExecutor(max_workers=4) as ex:rows=list(ex.map(race,range(4)))
        self.assertEqual(sum(not row['replayed'] for row in rows),1)
        self.assertEqual(len({row['receipt_hash'] for row in rows}),1)
        head=audit.anchor(self.db,self.scope)
        self.assertEqual(head['head_seq'],self.anchor['head_seq']+1)
        latest=audit.export_page(self.db,self.scope,after_seq=self.anchor['head_seq'])['events'][0]['event']
        self.assertEqual((latest['action'],latest['target_id']),('audit.anchor',digest))
        self.assertEqual(audit.verify(self.db,self.scope,trusted_anchor=self.anchor)['unanchored_suffix'],1)
        self.assertTrue(self.approve(digest)['replayed'])
        with self.assertRaises(ValueError):self.approve(digest,keep_days=2)
        self.assertTrue(team.verify_role_history(self.db,self.credential,'org-a',
            project_id=self.scope['project_id'],scope_token=self.scope['scope_token'],now=self.now)['valid'])
    def test_scope_revocation_and_stale_review(self):
        digest=self.preview()['review_digest']
        with self.assertRaises(ValueError):self.approve(digest,scope=self.other)
        with self.assertRaises(ValueError):self.preview(credential=self.foreign['credential'])
        self.event(self.scope,5,self.now)
        with self.assertRaisesRegex(ValueError,'changed after review'):self.approve(digest)
        prepared=self.preview()
        team.change_project_role(self.db,self.credential,'org-a',self.scope['project_id'],
            self.scope['scope_token'],self.admin['member_id'],'viewer',now=self.now)
        with self.assertRaises(ValueError):self.preview()
        with self.assertRaises(ValueError):self.approve(prepared['review_digest'])
        team.change_project_role(self.db,self.credential,'org-a',self.scope['project_id'],
            self.scope['scope_token'],self.admin['member_id'],'admin',now=self.now)
        # Historical token remains useful to core audit verifier, but never
        # authorizes report access to an old incarnation via this interface.
        self.db.execute('UPDATE projects SET scope_token=? WHERE id=?',('9'*32,self.scope['project_id']))
        self.db.commit()
        self.assertTrue(audit.verify(self.db,self.scope)['valid'])
        with self.assertRaises(ValueError):self.preview()
        with self.assertRaises(ValueError):self.approve(prepared['review_digest'])
    def test_over_limit_tampered_anchor_and_restore(self):
        with patch.object(retention,'MAX_EVENTS',self.middle):
            with self.assertRaisesRegex(ValueError,'limit'):self.preview()
        bad=dict(self.anchor,head_hash='0'*64)
        with self.assertRaises(ValueError):self.preview(trusted_anchor=bad)
        digest=self.preview()['review_digest']
        receipt=self.approve(digest)
        head=audit.anchor(self.db,self.scope)
        bundle,restored=self.root/'backup',self.root/'restored'
        selfhost_backup.create_backup(Path(self.path),bundle)
        selfhost_backup.restore_backup(bundle,restored)
        with closing(core.connect(str(restored/selfhost_backup.DATABASE))) as conn:
            self.assertEqual(audit.verify(conn,self.scope,trusted_anchor=head)['anchor'],head)
            self.assertEqual(conn.execute('PRAGMA foreign_key_check').fetchall(),[])
            with self.assertRaises(ValueError):self.preview(conn)
            with self.assertRaises(ValueError):self.approve(digest,conn)
        self.assertEqual(self.approve(digest)['receipt_hash'],receipt['receipt_hash'])
    def test_cli_uses_prompted_credentials_and_exact_existing_database(self):
        args=['--db',self.path,'--org','org-a','--project',str(self.scope['project_id']),
              '--keep-days','1','--as-of',str(self.now)]
        def call(op):
            buf=StringIO()
            with patch.object(retention.team_cli,'_secret',side_effect=[self.credential,self.scope['scope_token']]), redirect_stdout(buf):
                self.assertEqual(retention.main(args+op),0)
            return json.loads(buf.getvalue())
        report=call(['preview'])
        receipt=call(['approve','--reviewed-digest',report['review_digest'],'--allow-anchor'])
        self.assertFalse(receipt['pruned'])
        self.assertEqual(receipt['review_digest'],report['review_digest'])
