"""Loopback action boundary and restored local-authority regression."""
from contextlib import closing
import hashlib,json,tempfile,unittest
from pathlib import Path
from agenthq import core,server,rule_library,usage_normalization,selfhost_backup
from agenthq.workbench import Conflict

class P4Actions(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.root=Path(tmp.name).resolve();self.db=self.root/'source.db'
        self.conn=core.connect(str(self.db));self.addCleanup(self.conn.close)
        self.pid=self.conn.execute('INSERT INTO projects(slug,name) VALUES(?,?)',('one','One')).lastrowid;self.conn.commit()
        self.token=self.conn.execute('SELECT scope_token FROM projects WHERE id=?',(self.pid,)).fetchone()[0]
    def action(self,name,**kw):
        return server._apply_action(self.conn,{'action':name,'project_id':self.pid,'project_token':self.token,**kw})
    def test_scoped_report_actions_and_extra_fields(self):
        for name in ['project_history_summary','project_runtime_report','project_usage_report','rule_library_list']:
            data=self.action(name);self.assertIsInstance(data,dict)
            with self.assertRaises((ValueError,Conflict)):self.action(name,project_token='f'*32)
            with self.assertRaises(ValueError):self.action(name,unexpected=True)
        self.assertIn('bundled',self.action('rule_library_list'));self.assertEqual(len(self.action('rule_library_list')['bundled']),13)
        self.assertIsInstance(self.action('project_history_page',stream='tasks'),dict)
    def test_explicit_draft_review_and_inert_publish(self):
        params=dict(rule_id='local/fixture-rule',kind='rule',version='1.0.0',license='MIT',files={'RULE.md':'# Local fixture\n'})
        with self.assertRaises(ValueError):self.action('rule_library_create',confirm=False,**params)
        draft=self.action('rule_library_create',confirm=True,**params)
        preview=self.action('rule_library_preview',draft_id=draft['draft_id'],expected_revision=draft['revision'])
        self.assertNotIn('store_digest',preview);self.assertNotIn('scope_digest',preview)
        with self.assertRaises(ValueError):self.action('rule_library_publish',draft_id=draft['draft_id'],expected_revision=draft['revision'],reviewed_digest='f'*64,confirm=True)
        published=self.action('rule_library_publish',draft_id=draft['draft_id'],expected_revision=draft['revision'],reviewed_digest=preview['review_digest'],confirm=True)
        self.assertTrue(published['published']);self.assertFalse(published['activation_performed'])
        bundle=self.action('rule_library_export',rule_id=params['rule_id'],version=params['version'])['bundle'];self.assertNotIn(self.token,json.dumps(bundle))
        with self.assertRaises(ValueError):self.action('rule_library_inspect_import',bundle_json='{"schema":"a","schema":"b"}')
        self.assertTrue(self.action('rule_library_inspect_import',bundle_json=json.dumps(bundle))['review_digest'])
    def test_actual_backup_revokes_copied_grants_and_cas(self):
        draft=rule_library.create_draft(self.conn,self.pid,self.token,'local/fixture-rule','rule','1.0.0','MIT',{'RULE.md':'# Local fixture\n'},allow_create=True)
        old=rule_library.preview_publish(self.conn,self.pid,self.token,draft['draft_id'],draft['revision'])
        account=hashlib.sha256(b'fixture').hexdigest();grant=usage_normalization.authorize_billing_account(self.conn,self.pid,self.token,'openai',account,allow_link=True)
        bundle=self.root/'backup';destination=self.root/'restore';selfhost_backup.create_backup(self.db,bundle);result=selfhost_backup.restore_backup(bundle,destination)
        self.assertEqual(result['quarantined_rule_drafts'],1);self.assertEqual(result['quarantined_offline_billing_grants'],1)
        with closing(core.connect(str(destination/selfhost_backup.DATABASE))) as restored:
            row=restored.execute('SELECT active,generation FROM usage_v2_billing_accounts').fetchone();self.assertEqual(tuple(row),(0,grant['generation']+1))
            cur=rule_library.inspect_draft(restored,self.pid,self.token,draft['draft_id']);self.assertNotEqual(cur['revision'],draft['revision'])
            with self.assertRaises(ValueError):rule_library.publish(restored,self.pid,self.token,draft['draft_id'],draft['revision'],old['review_digest'],allow_publish=True)
        self.assertEqual(self.conn.execute('SELECT active FROM usage_v2_billing_accounts').fetchone()[0],1)
