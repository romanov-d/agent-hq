import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from agenthq import audit_ledger, core, corporate_delivery as bridge, integration_events, team_access


class TeamDeliveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name).resolve() / 'fixture.db'
        self.conn = core.connect(str(self.path))
        self.addCleanup(self.conn.close)
        self.owner = team_access.bootstrap(self.conn, 'team-a', owner_authorized=True)
        self.other = team_access.bootstrap(self.conn, 'team-b', owner_authorized=True)
        self.conn.execute("INSERT INTO projects(id,slug,name) VALUES(1,'one','one'),(2,'two','two')")
        self.conn.commit()
        self.token, self.other_token = [r[0] for r in self.conn.execute('SELECT scope_token FROM projects ORDER BY id')]
        for org, owner, pid, token in [('team-a', self.owner, 1, self.token), ('team-b', self.other, 2, self.other_token)]:
            team_access.register_project(self.conn, owner['credential'], org, pid, token, owner_authorized=True)
        self.operator = self.member('operator')
        self.args = (self.conn, self.operator['credential'], 'team-a', 1, self.token)
        self.delivery = {'provider': 'github', 'source': 'team/repo', 'event': 'issues',
                         'delivery_id': 'delivery-1', 'raw': json.dumps({
                             'action':'opened', 'repository':{'full_name':'team/repo'},
                             'issue':{'number':3,'state':'open','body':'UNTRUSTED-FIXTURE'}}).encode()}

    def member(self,role):
        inv = team_access.invite(self.conn, self.owner['credential'], 'team-a', role,
            project_grants=[{'project_id':1,'scope_token':self.token,'role':role}])
        return team_access.activate(self.conn, 'team-a', inv['invitation'])

    def review(self,op='apply-issue',d=None):
        return bridge.preview(*self.args, op, d or self.delivery)['review_digest']

    def apply(self,sha,op='apply-issue',d=None):
        return bridge.apply(*self.args, op, d or self.delivery, sha, approve=True)

    def count(self):
        return self.conn.execute('SELECT COUNT(*) FROM tasks').fetchone()[0]

    def test_exact_review_isolated_actor_and_task_replay(self):
        sha = self.review()
        with patch('socket.socket.connect',side_effect=AssertionError('network forbidden')):
            out = self.apply(sha)
            again = self.apply(sha)
        self.assertFalse(out['external_write']); self.assertFalse(out['provider_authenticated'])
        self.assertFalse(out['proof_verified']); self.assertFalse(out['replayed'])
        self.assertTrue(again['replayed']); self.assertEqual(out['task']['task_id'], again['task']['task_id'])
        self.assertTrue(again['task']['duplicate']); self.assertEqual(self.count(), 1)
        rows = [json.loads(r[0]) for r in self.conn.execute('SELECT event_json FROM audit_ledger_events')]
        cols = [r for r in rows if r['action'] in ('board_task.create','receipt.verify','receipt.attach')]
        self.assertEqual(len(cols),3)
        self.assertTrue(all((r['actor_id'],r['actor_role'])==(self.operator['member_id'],'operator') for r in cols))
        self.assertNotIn('UNTRUSTED-FIXTURE',json.dumps(out))

    def test_no_cross_actor_approval_and_revocation_is_live(self):
        sha = self.review()
        a = self.member('operator')
        with self.assertRaises(ValueError):
            bridge.apply(self.conn,a['credential'],'team-a',1,self.token,'apply-issue',self.delivery,sha,approve=True)
        team_access.revoke_member(self.conn,self.owner['credential'],'team-a',self.operator['member_id'])
        with self.assertRaises(ValueError): self.apply(sha)
        self.assertEqual(self.count(),0)

    def test_viewer_org_project_scope_and_effect_are_fenced(self):
        viewer = self.member('viewer')
        for credential, org, pid, token in [(viewer['credential'],'team-a',1,self.token),
            (self.other['credential'],'team-a',1,self.token),(self.operator['credential'],'team-b',2,self.other_token),
            (self.operator['credential'],'team-a',2,self.other_token)]:
            with self.assertRaises(ValueError):
                bridge.preview(self.conn,credential,org,pid,token,'observe',self.delivery)
        sha = self.review('observe')
        with self.assertRaises(ValueError): self.apply(sha)
        with self.assertRaises(ValueError): self.apply(sha,'observe',{**self.delivery,'raw':self.delivery['raw']+b' '})
        self.apply(sha,'observe'); self.assertEqual(self.count(),0)
        self.apply(self.review()); self.assertEqual(self.count(),1)

    def test_rollback_after_task_creation_includes_receipt_bridge_and_audit(self):
        sha=self.review(); append=audit_ledger.append_in_transaction
        def fail(conn,scope,event,**kw):
            if event['action']=='board_task.create': raise ValueError('synthetic sink failure')
            return append(conn,scope,event,**kw)
        with patch.object(audit_ledger,'append_in_transaction',side_effect=fail):
            with self.assertRaises(ValueError): self.apply(sha)
        self.assertEqual(self.count(),0)
        self.assertEqual(integration_events.list_receipts(self.conn,1,self.token)['items'],[])
        self.assertEqual(self.conn.execute("SELECT count(*) FROM audit_ledger_events WHERE event_id=?",(sha,)).fetchone()[0],0)
        self.assertFalse(self.apply(sha)['replayed'])

    def test_ci_observed_only_and_conflicting_delivery_denied(self):
        d = dict(self.delivery,event='workflow_run',raw=json.dumps({'action':'completed',
            'repository':{'full_name':'team/repo'},'workflow_run':{'id':1,'head_sha':'c'*40,
            'status':'completed','conclusion':'failure'}}).encode())
        with self.assertRaises(ValueError): self.review(d=d)
        r=self.apply(self.review('observe',d),'observe',d)
        self.assertEqual(r['receipt']['item']['status'],'failed'); self.assertIsNone(r['task'])
        with self.assertRaises(ValueError): self.apply(self.review('observe'),'observe')
        self.assertEqual(self.count(),0)

    def test_concurrent_same_review_single_task(self):
        sha=self.review()
        def worker(_):
            conn=sqlite3.connect(str(self.path)); conn.row_factory=sqlite3.Row; conn.execute('PRAGMA foreign_keys=ON')
            try: return bridge.apply(conn,*self.args[1:],'apply-issue',self.delivery,sha,approve=True)
            finally: conn.close()
        with ThreadPoolExecutor(max_workers=2) as pool: pair=list(pool.map(worker,range(2)))
        self.assertEqual({x['replayed'] for x in pair},{True,False}); self.assertEqual(self.count(),1)

    def test_real_cli_temp_db_no_token_in_argv_or_output(self):
        fixture=self.path.parent/'issue.json'; fixture.write_bytes(self.delivery['raw'])
        argv=[sys.executable,'-m','agenthq.corporate_delivery','--db',str(self.path),'--org','team-a',
              '--project-id','1','--secrets-stdin','--provider','github','--source','team/repo',
              '--event','issues','--delivery-id','delivery-1','--fixture',str(fixture),'--operation','apply-issue']
        def run(*op):
            r=subprocess.run(argv+list(op),input=self.token+'\n'+self.operator['credential']+'\n',capture_output=True,text=True,timeout=10)
            self.assertNotIn(self.operator['credential'],r.stdout+r.stderr);self.assertNotIn(self.token,r.stdout+r.stderr); return r
        a=run('preview'); self.assertEqual(a.returncode,0,a.stderr); sha=json.loads(a.stdout)['review_digest']
        self.assertNotEqual(run('apply','--review-digest',sha).returncode,0); self.assertEqual(self.count(),0)
        b=run('apply','--review-digest',sha,'--approve'); self.assertEqual(b.returncode,0,b.stderr)
        self.assertFalse(json.loads(b.stdout)['task']['duplicate']); self.assertEqual(self.count(),1)

    def test_preview_invalid_after_remove_restore_or_rotate_even_same_role(self):
        sha=self.review();member=self.operator['member_id']
        team_access.change_project_role(self.conn,self.owner['credential'],'team-a',1,self.token,member,None)
        team_access.change_project_role(self.conn,self.owner['credential'],'team-a',1,self.token,member,'operator')
        with self.assertRaises(ValueError):self.apply(sha)
        self.assertNotEqual(self.review(),sha);sha=self.review()
        rotated=team_access.rotate_access(self.conn,self.operator['credential'],'team-a')
        self.args=(self.conn,rotated['credential'],'team-a',1,self.token)
        with self.assertRaises(ValueError):self.apply(sha)
        self.assertEqual(self.count(),0); self.assertNotEqual(self.review(),sha)
        self.assertFalse(self.apply(self.review())['replayed']);self.assertEqual(self.count(),1)

    def test_unrelated_scoped_role_change_does_not_invalidate(self):
        sha=self.review();other=self.member('viewer')
        team_access.change_project_role(self.conn,self.owner['credential'],'team-a',1,self.token,other['member_id'],'reviewer')
        self.assertEqual(self.review(),sha)
        self.assertFalse(self.apply(sha)['replayed'])

    def test_real_backup_restore_old_team_approval_denied_and_no_duplicate_task(self):
        from contextlib import closing
        from agenthq import selfhost_backup
        prior=self.apply(self.review());pending={**self.delivery,'delivery_id':'pending-restore'}
        stale=self.review(d=pending)
        bundle=self.path.parent/'bundle';dest=self.path.parent/'restored'
        selfhost_backup.create_backup(self.path,bundle)
        summary=selfhost_backup.restore_backup(bundle,dest)
        self.assertEqual(summary['restore_state'],'operator-review-required')
        self.assertTrue(summary['quarantined_team_access']['credentials_revoked'])
        with closing(core.connect(summary['database'])) as copy:
            with self.assertRaises(ValueError):
                bridge.apply(copy,*self.args[1:],'apply-issue',pending,stale,approve=True)
            self.assertEqual(copy.execute('SELECT count(*) FROM tasks').fetchone()[0],1)
            # Test-only fresh local credentials model a trusted operator
            # reauthorizing after restore; no public authority recovery API.
            with team_access._write(copy):
                fresh,_=team_access._issue_access(copy,self.operator['member_id'],team_access._now(None),3600)
            args=(copy,fresh,'team-a',1,self.token)
            with self.assertRaises(ValueError):
                bridge.apply(*args,'apply-issue',pending,stale,approve=True)
            new=bridge.preview(*args,'apply-issue',self.delivery)
            replay=bridge.apply(*args,'apply-issue',self.delivery,new['review_digest'],approve=True)
            self.assertTrue(replay['task']['duplicate'])
            self.assertEqual(replay['task']['task_id'],prior['task']['task_id'])
            self.assertEqual(copy.execute('SELECT count(*) FROM tasks').fetchone()[0],1)
        self.assertEqual(self.review(d=pending),stale)
        self.assertEqual(self.count(),1)

    def test_real_pty_hidden_registration_and_bearer_plus_quiet_parser(self):
        from pty_secret_fixture import run_pty
        fixture=self.path.parent/'event.json'; fixture.write_bytes(self.delivery['raw'])
        argv=[sys.executable,'-m','agenthq.corporate_delivery','--db',str(self.path),'--org','team-a',
              '--project-id','1','--provider','github','--source','team/repo','--event','issues',
              '--delivery-id','pty-1','--fixture',str(fixture),'--operation','apply-issue']
        code,output=run_pty(argv+['preview'],[
            ('Project registration token: ',self.token),('Team operator credential: ',self.operator['credential'])])
        self.assertEqual(code,0)
        self.assertNotIn(self.token,output); self.assertNotIn(self.operator['credential'],output)
        for invalid in (['--credential',self.operator['credential']],['--project-token',self.token],['--secrets-std']):
            result=subprocess.run(argv+invalid+['preview'],capture_output=True,text=True,timeout=10,input='')
            self.assertEqual(result.returncode,2)
            self.assertNotIn(self.token,result.stdout+result.stderr); self.assertNotIn(self.operator['credential'],result.stdout+result.stderr)
        result=subprocess.run(argv+['preview'],capture_output=True,text=True,timeout=10,
                              input=self.token+'\n'+self.operator['credential']+'\n')
        self.assertEqual(result.returncode,2)
        self.assertNotIn(self.token,result.stdout+result.stderr); self.assertNotIn(self.operator['credential'],result.stdout+result.stderr)
