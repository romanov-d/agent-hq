import hashlib,json,tempfile,unittest
from pathlib import Path
from agenthq import core,playbook_catalog as p,rule_library as r,rule_library_ui,stack_detection

class Playbooks(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.db=core.connect(str(Path(tmp.name)/'fixture.db'));self.addCleanup(self.db.close)
        self.pid=self.db.execute('INSERT INTO projects(slug,name) VALUES(?,?)',('fixture','Fixture')).lastrowid;self.db.commit();self.token=self.db.execute('SELECT scope_token FROM projects WHERE id=?',(self.pid,)).fetchone()[0]
    def test_every_detected_suggestion_has_exact_template_and_nonexecution_boundaries(self):
        ids={x['id']:x for x in r.curated_templates()};observed={x['id']:x for x in p.catalog()}
        self.assertTrue(set(stack_detection.PACKS.values())<=set(observed));self.assertTrue({'data-integrity','integration-resilience','ai-eval','public-api-library'}<=set(observed))
        for k,entry in observed.items():
            self.assertEqual(ids[k]['digest'],entry['digest']);self.assertEqual(hashlib.sha256(p.text(k).encode()).hexdigest(),entry['digest']);self.assertFalse(entry['execution_authorized']);self.assertTrue(entry['sources']);self.assertIn('Missing tools',p.text(k))
    def test_read_only_catalog_exposes_primary_metadata_without_fork(self):
        before=self.db.total_changes
        request=dict(action='rule_library_list',project_id=self.pid,project_token=self.token)
        data=rule_library_ui.action(self.db,request)
        self.assertEqual(self.db.total_changes,before)
        self.assertEqual(data['drafts'],[]);self.assertEqual(data['published'],[])
        self.assertFalse(data['activation_performed']);self.assertFalse(data['execution_authorized'])
        entries={x['id']:x for x in data['curated_templates']}
        self.assertEqual(len(entries),26)
        expected={x['id']:x for x in p.catalog()}
        self.assertEqual(len(expected),23)
        for key,metadata in expected.items():
            row=entries[key]
            for field in ('title','version','license','digest','gate_count','sources','execution_authorized'):
                self.assertEqual(row[field],metadata[field])
            self.assertFalse(row['activation_performed'])
            for source in row['sources']:
                self.assertTrue(source.startswith('https://'))
        for key in ('api-review','web-review','mobile-review'):
            self.assertNotIn('sources',entries[key])
        self.assertEqual(entries['mobile-ios']['title'],'Native iOS')
        self.assertEqual(entries['mobile-ios']['gate_count'],3)
        self.assertIn('https://developer.apple.com/documentation/xcode',entries['mobile-ios']['sources'])
        self.assertEqual(entries['mobile-ios']['digest'],hashlib.sha256(p.text('mobile-ios').encode()).hexdigest())
        with self.assertRaises(ValueError):
            rule_library_ui.action(self.db,dict(request,project_token='f'*32))
        self.assertEqual(self.db.total_changes,before)
    def test_all_packs_fork_as_editable_inert_exact_drafts(self):
        for item in p.catalog():
            key=item['id'];draft=r.create_template_draft(self.db,self.pid,self.token,key,item['digest'],'local/'+key,'1.0.0',allow_create=True)
            self.assertEqual(draft['files']['RULE.md'],p.text(key));self.assertFalse(draft['activation_performed']);self.assertFalse(draft['execution_authorized'])
        self.assertEqual(len(r.list_library(self.db,self.pid,self.token)['bundled']),13)
        with self.assertRaises(ValueError):r.create_template_draft(self.db,self.pid,self.token,'mobile-ios','0'*64,'local/other','1.0.0',allow_create=True)
