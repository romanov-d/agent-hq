import json
import subprocess
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from agenthq import core, integration_events as events, issue_bridge, audit_ledger


class InteropTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup)
        self.root=Path(t.name).resolve();self.db=self.root/'db';self.conn=core.connect(str(self.db));self.addCleanup(self.conn.close)
        self.conn.execute("INSERT INTO projects(id,name,slug) VALUES(1,'One','one'),(2,'Two','two')")
        self.conn.commit();self.token=self.conn.execute('SELECT scope_token FROM projects WHERE id=1').fetchone()[0]
        self.other=self.conn.execute('SELECT scope_token FROM projects WHERE id=2').fetchone()[0]
    def args(self,provider='github',event='issues',source='org/repo',delivery='opaque-1',data=None):
        data=data or {'action':'opened','repository':{'full_name':'org/repo'},'issue':{'number':7,'state':'open','title':'UNTRUSTED_PAYLOAD','body':'secret-fixture-do-not-store'}}
        return {'provider':provider,'event':event,'source':source,'delivery_id':delivery,'raw':json.dumps(data).encode()}
    def ingest(self,args):
        r=events.preview(self.conn,1,self.token,**args)
        return events.ingest(self.conn,1,self.token,**args,review_digest=r['review_digest'],allow_import=True)
    def test_issue_normalization_actual_bridge_and_audit_atomic(self):
        args=self.args(); r=self.ingest(args)
        self.assertFalse(r['duplicate']);self.assertFalse(r['item']['provider_authenticated']);self.assertFalse(r['item']['proof_verified'])
        self.assertNotIn('UNTRUSTED_PAYLOAD',json.dumps(r));self.assertNotIn('secret-fixture',json.dumps(r))
        proposals=issue_bridge.list_records(self.conn,1,self.token)['proposals'];self.assertEqual(len(proposals),1)
        self.assertEqual(proposals[0]['id'],r['proposal_id']);self.assertEqual(proposals[0]['item']['body'],'')
        self.assertEqual(self.conn.execute('SELECT count(*) FROM tasks').fetchone()[0],0)
        out=issue_bridge.apply_issue(self.conn,1,self.token,r['proposal_id'],proposals[0]['sha256'],True)
        self.assertEqual(core.get_task(self.conn,out['task_id'])['project_id'],1)
        self.assertEqual(self.conn.execute('SELECT count(*) FROM audit_ledger_events').fetchone()[0],1)
        self.assertTrue(self.ingest(args)['duplicate']);self.assertEqual(self.conn.execute('SELECT count(*) FROM audit_ledger_events').fetchone()[0],1)
    def test_exact_delivery_changed_bytes_no_replay(self):
        args=self.args();p=events.preview(self.conn,1,self.token,**args);self.ingest(args)
        changed={**args,'raw':args['raw']+b' '}
        with self.assertRaises(ValueError):events.ingest(self.conn,1,self.token,**changed,review_digest=p['review_digest'],allow_import=True)
        with self.assertRaises(ValueError):self.ingest(changed)
        self.assertEqual(len(events.list_receipts(self.conn,1,self.token)['items']),1)
    def test_ci_github_and_gitlab_distinct_source_identity(self):
        sha='a'*40
        a=self.args(event='workflow_run',delivery='gh-ci',data={'action':'completed','repository':{'full_name':'org/repo'},'workflow_run':{'id':10,'head_sha':sha,'status':'completed','conclusion':'success'}})
        b=self.args('gitlab','pipeline','group/repo','gl-ci',{'object_kind':'pipeline','project':{'path_with_namespace':'group/repo'},'object_attributes':{'id':20,'sha':sha,'status':'failed'}})
        self.assertEqual(self.ingest(a)['item']['status'],'passed');self.assertEqual(self.ingest(b)['item']['status'],'failed')
        rows=issue_bridge.list_records(self.conn,1,self.token)['ci'];self.assertEqual({x['status'] for x in rows},{'passed','failed'});self.assertEqual({x['head'] for x in rows},{sha})
        self.assertEqual(len(events.list_receipts(self.conn,1,self.token)['items']),2)
    def test_linear_and_gitlab_issue_are_scoped_and_untrusted(self):
        org='12345678-1234-1234-1234-123456789abc'; obj='a1234567-1234-1234-1234-123456789abc'
        self.ingest(self.args('linear','Issue',org,'lin-1',{'type':'Issue','action':'create','organizationId':org,'data':{'id':obj,'identifier':'ABC-9','description':'untrusted'}}))
        self.ingest(self.args('gitlab','issue','group/repo','gl-issue',{'object_kind':'issue','project':{'path_with_namespace':'group/repo'},'object_attributes':{'iid':8,'state':'opened'}}))
        self.assertEqual(len(issue_bridge.list_records(self.conn,1,self.token)['proposals']),2)
        self.assertEqual(events.list_receipts(self.conn,2,self.other)['items'],[])
        with self.assertRaises(ValueError):events.list_receipts(self.conn,1,self.other)
    def test_bad_json_scope_source_approval_and_neutral_ci_denied(self):
        args=self.args();p=events.preview(self.conn,1,self.token,**args)
        with self.assertRaises(ValueError):events.ingest(self.conn,1,self.token,**args,review_digest=p['review_digest'])
        with self.assertRaises(ValueError):events.preview(self.conn,1,self.token,**{**args,'source':'other/repo'})
        with self.assertRaises(ValueError):events.preview(self.conn,1,self.token,**{**args,'raw':b'{"action":"opened","action":"closed"}'})
        bad=self.args(event='check_run',data={'action':'completed','repository':{'full_name':'org/repo'},'check_run':{'id':4,'head_sha':'a'*40,'status':'completed','conclusion':'neutral'}})
        with self.assertRaises(ValueError):self.ingest(bad)
        self.assertEqual(events.list_receipts(self.conn,1,self.token)['items'],[])
    def test_audit_failure_rolls_back_bridge_and_receipt(self):
        with patch.object(audit_ledger,'append_in_transaction',side_effect=ValueError('fixture audit failure')):
            with self.assertRaises(ValueError):self.ingest(self.args())
        self.assertEqual(events.list_receipts(self.conn,1,self.token)['items'],[])
        self.assertEqual(issue_bridge.list_records(self.conn,1,self.token)['proposals'],[])
    def test_receipt_tampering_and_marker_failure_closed(self):
        self.ingest(self.args());self.conn.execute("UPDATE interop_event_receipts SET canonical_record='{}'");self.conn.commit()
        with self.assertRaises(ValueError):events.list_receipts(self.conn,1,self.token)
        self.conn.execute("UPDATE meta SET value='999' WHERE key=?",(events.MARKER,));self.conn.commit()
        with self.assertRaises(ValueError):events.list_receipts(self.conn,1,self.token)

    def test_explicit_cli_actual_local_delivery(self):
        fixture=self.root/'event.json';fixture.write_bytes(self.args()['raw'])
        command=[sys.executable,'-m','agenthq.integration_events','--db',str(self.db),'--project-id','1','--project-token',self.token]
        flags=['--provider','github','--event','issues','--source','org/repo','--delivery-id','cli-1','--fixture',str(fixture)]
        def run(*extra):return subprocess.run(command+list(extra),capture_output=True,check=False,text=True,timeout=10)
        p=run('preview',*flags);self.assertEqual(p.returncode,0,p.stderr);review=json.loads(p.stdout)['review_digest']
        self.assertNotEqual(run('import',*flags,'--review-digest',review).returncode,0)
        r=run('import',*flags,'--review-digest',review,'--approve');self.assertEqual(r.returncode,0,r.stderr)
        items=json.loads(run('list').stdout)['items'];self.assertEqual(len(items),1);self.assertEqual(items[0]['delivery_id'],'cli-1')
        link=self.root/'link.json';link.symlink_to(fixture);flags[-1]=str(link);self.assertNotEqual(run('preview',*flags).returncode,0)

    def test_linear_identical_human_identifier_separate_org_scopes(self):
        first='12345678-1234-1234-1234-123456789abc';second='22345678-1234-1234-1234-123456789abc';uuid='a1234567-1234-1234-1234-123456789abc'
        ids=[]
        for n,org in enumerate((first,second)):
            r=self.ingest(self.args('linear','Issue',org,'lin-org-'+str(n),{'type':'Issue','action':'create','organizationId':org,'data':{'id':uuid,'identifier':'ABC-9'}}))
            proposals=issue_bridge.list_records(self.conn,1,self.token)['proposals'];p=next(x for x in proposals if x['id']==r['proposal_id'])
            ids.append(issue_bridge.apply_issue(self.conn,1,self.token,p['id'],p['sha256'],True)['task_id'])
        self.assertNotEqual(ids[0],ids[1]);self.assertEqual(len(issue_bridge.list_records(self.conn,1,self.token)['proposals']),2)

    def test_imported_issue_task_id_reuse_fails_closed(self):
        r=self.ingest(self.args());p=issue_bridge.list_records(self.conn,1,self.token)['proposals'][0]
        tid=issue_bridge.apply_issue(self.conn,1,self.token,r['proposal_id'],p['sha256'],True)['task_id']
        self.conn.execute('DELETE FROM tasks WHERE id=?',(tid,));self.conn.execute("INSERT INTO tasks(id,project_id,title,created_by,created_at) VALUES(?,1,'Unrelated','fixture','2026-12-25')",(tid,));self.conn.commit()
        with self.assertRaises(ValueError):issue_bridge.apply_issue(self.conn,1,self.token,r['proposal_id'],p['sha256'],True)
        self.assertEqual(core.get_task(self.conn,tid)['title'],'Unrelated')

    def test_receipt_link_tampering_denied_on_list_and_duplicate(self):
        args=self.args();self.ingest(args)
        self.conn.execute('UPDATE interop_event_receipts SET proposal_id=999');self.conn.commit()
        with self.assertRaises(ValueError):events.list_receipts(self.conn,1,self.token)
        with self.assertRaises(ValueError):self.ingest(args)

    def test_ci_receipt_link_requires_exact_head_status(self):
        args=self.args(event='workflow_run',delivery='ci',data={'action':'completed','repository':{'full_name':'org/repo'},'workflow_run':{'id':10,'head_sha':'a'*40,'status':'completed','conclusion':'success'}});self.ingest(args)
        self.conn.execute("UPDATE provider_ci_events SET status='failed'");self.conn.commit()
        with self.assertRaises(ValueError):events.list_receipts(self.conn,1,self.token)
        with self.assertRaises(ValueError):self.ingest(args)

    def test_pre_restore_review_digest_cannot_authorize_fresh_copy(self):
        from agenthq import selfhost_backup
        args=self.args(delivery='pre-restore');p=events.preview(self.conn,1,self.token,**args)
        self.ingest(self.args(delivery='already-recorded'))
        historic=self.ingest(self.args(delivery='already-recorded'))
        bundle=self.root/'bundle';dest=self.root/'fresh';selfhost_backup.create_backup(self.db,bundle);selfhost_backup.restore_backup(bundle,dest)
        other=core.connect(str(dest/selfhost_backup.DATABASE));self.addCleanup(other.close)
        with self.assertRaises(ValueError):events.ingest(other,1,self.token,**args,review_digest=p['review_digest'],allow_import=True)
        new=events.preview(other,1,self.token,**args);self.assertNotEqual(new['review_digest'],p['review_digest'])
        self.assertFalse(events.ingest(other,1,self.token,**args,review_digest=new['review_digest'],allow_import=True)['duplicate'])
        same=self.args(delivery='already-recorded');p2=events.preview(other,1,self.token,**same)
        self.assertEqual(events.ingest(other,1,self.token,**same,review_digest=p2['review_digest'],allow_import=True)['receipt_id'],historic['receipt_id'])
