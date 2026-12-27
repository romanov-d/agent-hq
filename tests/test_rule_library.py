"""Actual local SQLite versioned rule library. No imported instructions executed."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import tempfile
import threading
import unittest

from agenthq import community_registry,core,registry,rule_library as lib


class RuleLibraryTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.db=self.root/'library.db'
        self.conn=core.connect(str(self.db));self.addCleanup(self.conn.close)
        self.scopes=[]
        for slug in ('one','two'):
            pid=self.conn.execute('INSERT INTO projects(slug,name) VALUES(?,?)',(slug,slug)).lastrowid
            self.conn.commit()
            token=self.conn.execute('SELECT scope_token FROM projects WHERE id=?',(pid,)).fetchone()[0]
            self.scopes.append((pid,token))
        self.pid,self.token=self.scopes[0]

    def draft(self,rule_id='local/fixture-rule',version='1.0.0',files=None,kind='rule'):
        return lib.create_draft(self.conn,self.pid,self.token,rule_id,kind,version,'MIT',
                                files or {'RULE.md':'# Local review\nRecord exact evidence.\n'},allow_create=True)

    def publish(self,draft,scope=None):
        pid,token=scope or self.scopes[0]
        preview=lib.preview_publish(self.conn,pid,token,draft['draft_id'],draft['revision'])
        return lib.publish(self.conn,pid,token,draft['draft_id'],draft['revision'],preview['review_digest'],allow_publish=True)

    def test_bundled_13_and_existing_pins_preserved_edit_diff_publish_archive_fork(self):
        original=lib.list_library(self.conn,self.pid,self.token)
        self.assertEqual(len(original['bundled']),13)
        self.assertEqual(original['drafts'],[])
        item=registry.catalog()['skill:spec-first']
        registry.change(self.conn,self.pid,'skill:spec-first','pin',item['version'],item['sha256'],project_token=self.token)
        pinned=lib.list_library(self.conn,self.pid,self.token)['bundled']
        pins=[tuple(r) for r in self.conn.execute('SELECT * FROM registry_pins')]
        draft=lib.fork_bundled(self.conn,self.pid,self.token,'skill:spec-first',item['sha256'],
                               'local/spec-review','1.0.0',allow_fork=True)
        self.assertEqual(draft['origin'][0]['digest'],item['sha256'])
        old=lib.preview_publish(self.conn,self.pid,self.token,draft['draft_id'],draft['revision'])
        edited=lib.edit_draft(self.conn,self.pid,self.token,draft['draft_id'],draft['revision'],
                               {'SKILL.md':draft['files']['SKILL.md']+'\nLocal synthetic improvement.\n'},allow_edit=True)
        self.assertNotEqual(draft['revision'],edited['revision'])
        self.assertIn('Local synthetic improvement',lib.diff_draft(self.conn,self.pid,self.token,edited['draft_id'])['changes'][0]['diff'])
        with self.assertRaisesRegex(lib.RuleLibraryError,'revision changed'):
            lib.publish(self.conn,self.pid,self.token,draft['draft_id'],draft['revision'],old['review_digest'],allow_publish=True)
        with self.assertRaisesRegex(lib.RuleLibraryError,'publish review changed'):
            lib.publish(self.conn,self.pid,self.token,edited['draft_id'],edited['revision'],old['review_digest'],allow_publish=True)
        published=self.publish(edited)
        self.assertFalse(published['activation_performed'])
        version=lib.inspect_version(self.conn,self.pid,self.token,published['id'],published['version'])
        self.assertEqual(version['files'],edited['files'])
        with self.assertRaises(lib.RuleLibraryError):
            lib.edit_draft(self.conn,self.pid,self.token,draft['draft_id'],edited['revision'],edited['files'],allow_edit=True)
        self.assertTrue(lib.archive_version(self.conn,self.pid,self.token,version['id'],version['version'],version['manifest_digest'],allow_archive=True)['archived'])
        self.assertFalse(lib.archive_version(self.conn,self.pid,self.token,version['id'],version['version'],version['manifest_digest'],allow_archive=True)['changed'])
        rollback=lib.fork_version(self.conn,self.pid,self.token,version['id'],version['version'],version['manifest_digest'],
                                  version['id'],'1.1.0',allow_fork=True)
        self.assertEqual(rollback['origin'][0]['ref'],'skill:spec-first')
        self.assertEqual(rollback['origin'][-1]['digest'],version['manifest_digest'])
        self.assertEqual(rollback['files'],version['files'])
        self.publish(rollback)
        self.assertEqual(lib.list_library(self.conn,self.pid,self.token)['bundled'],pinned)
        self.assertEqual(pins,[tuple(r) for r in self.conn.execute('SELECT * FROM registry_pins')])
        self.assertEqual(len(lib.list_library(self.conn,self.pid,self.token)['published']),2)

    def test_strict_import_export_license_hash_path_budgets_and_inert_content(self):
        draft=self.draft(files={'RULE.md':'# Fixture\nShell example: printf never-execute\n'})
        version=self.publish(draft)
        export=lib.export_version(self.conn,self.pid,self.token,version['id'],version['version'])
        preview=lib.inspect_import(export)
        self.assertFalse(preview['imported'])
        self.assertFalse(preview['provenance_authenticated'])
        self.assertNotIn(self.token,json.dumps(export))
        variants=[
            lambda z:z.update(exec=True),lambda z:z['manifest'].update(license='Proprietary'),
            lambda z:z['manifest'].update(manifest_digest='0'*64),
            lambda z:z['manifest'].update(origin=[{'kind':'community','ref':'source','version':'1.0.0','digest':'0'*64,
                                                    'license':'MIT','source_url':'https://user:pass@example.invalid/private'}]),
            lambda z:z['files'].update({'../escape.md':'no'}),lambda z:z['files'].update({'execute.py':'no'}),
            lambda z:z['files'].update({'RULE.md':'x'*(lib.MAX_FILE_BYTES+1)}),lambda z:z['files'].update({'RULE.md':'<script>run()</script>'}),
            lambda z:z['files'].update({'RULE.md':'sk-'+'a'*32}),lambda z:z['files'].update({'RULE.md':'changed after hash'}),
        ]
        for change in variants:
            bad=deepcopy(export);change(bad)
            with self.assertRaises(lib.RuleLibraryError):
                lib.inspect_import(bad)
        with self.assertRaises(lib.RuleLibraryError):lib.inspect_import(b'{"schema":"x","schema":"y"}')
        with self.assertRaises(lib.RuleLibraryError):
            lib.import_draft(self.conn,*self.scopes[1],export,'0'*64,allow_import=True)
        imported=lib.import_draft(self.conn,*self.scopes[1],export,preview['review_digest'],allow_import=True)
        self.assertEqual(imported['manifest_digest'],version['manifest_digest'])
        self.assertFalse(imported['activation_performed'])
        self.publish(imported,self.scopes[1])
        self.assertEqual(lib.export_version(self.conn,*self.scopes[1],version['id'],version['version']),export)
        with self.assertRaisesRegex(lib.RuleLibraryError,'immutable'):
            lib.import_draft(self.conn,self.pid,self.token,export,preview['review_digest'],allow_import=True)
        self.assertFalse((self.root/'never-execute').exists())

    def test_curated_and_profile_exact_pins_cross_scope_archive(self):
        template=lib.curated_templates()[0]
        target=lib.create_template_draft(self.conn,self.pid,self.token,template['id'],template['digest'],
                                         'local/template-fork','1.0.0',allow_create=True)
        published=self.publish(target)
        skill=registry.catalog()['skill:spec-first']
        def profile(ref,digest):
            return {'PROFILE.json':json.dumps({'schema':lib.PROFILE_SCHEMA,'rules':[
                {'source':'bundled','ref':'skill:spec-first','version':skill['version'],'digest':skill['sha256']},
                {'source':'library','ref':ref,'version':'1.0.0','digest':digest}]})}
        p=self.draft(rule_id='local/profile',kind='profile',files=profile(published['id'],published['manifest_digest']))
        profile_version=self.publish(p)
        resolved=lib.inspect_profile(self.conn,self.pid,self.token,profile_version['id'],profile_version['version'])
        self.assertTrue(resolved['all_available'])
        self.assertFalse(resolved['activation_performed'])
        lib.archive_version(self.conn,self.pid,self.token,published['id'],published['version'],published['manifest_digest'],allow_archive=True)
        self.assertFalse(lib.inspect_profile(self.conn,self.pid,self.token,profile_version['id'],profile_version['version'])['all_available'])
        other=lib.create_draft(self.conn,*self.scopes[1],'local/other-rule','rule','1.0.0','MIT',{'RULE.md':'other'},allow_create=True)
        opub=self.publish(other,self.scopes[1])
        bad=self.draft(rule_id='local/foreign-profile',kind='profile',files=profile(opub['id'],opub['manifest_digest']))
        with self.assertRaisesRegex(lib.RuleLibraryError,'unavailable'):
            lib.preview_publish(self.conn,self.pid,self.token,bad['draft_id'],bad['revision'])
        with self.assertRaises(lib.RuleLibraryError):
            self.draft(rule_id='local/bad-profile',kind='profile',files={'PROFILE.json':json.dumps({'schema':lib.PROFILE_SCHEMA,
                'rules':[],'capabilities':['network:use']})})

    def test_actual_reviewed_community_skill_fork_preserves_origin_and_no_activation(self):
        root=self.root/'community';root.mkdir()
        files={'LICENSE':'MIT synthetic fixture.\n','SKILL.md':'---\nname: sample\ndescription: Local fixture.\nlicense: MIT\n---\n# Local skill\nNo automatic action.\n'}
        for name,value in files.items():(root/name).write_text(value)
        manifest={'schema':community_registry.SCHEMA,'id':'fixture/sample','publisher':'fixture','name':'sample','kind':'skill',
                  'version':'1.0.0','license':'MIT','provenance':{'source_url':'https://example.invalid/fixture/sample','revision':'a'*40},
                  'compatibility':{'min_hq':'0.0.0','max_hq_exclusive':'100.0.0'},'capabilities':['metadata:read'],
                  'files':[{'path':name,'bytes':len(value.encode()),'sha256':hashlib.sha256(value.encode()).hexdigest()} for name,value in sorted(files.items())]}
        manifest['manifest_digest']=community_registry.manifest_digest(manifest)
        (root/'manifest.json').write_text(json.dumps(manifest))
        staged=community_registry.stage_package(self.conn,self.pid,self.token,root,expected_digest=manifest['manifest_digest'],approve=True)
        with self.assertRaises(lib.RuleLibraryError):
            lib.fork_community(self.conn,self.pid,self.token,staged['ref'],staged['version'],staged['manifest_digest'],
                               'local/community-fork','1.0.0',allow_fork=True)
        reviewed=community_registry.review_package(self.conn,self.pid,self.token,staged['ref'],staged['version'],
                    expected_digest=staged['manifest_digest'],expected_revision=staged['revision'],reviewer='fixture-reviewer',approve=True)
        before=community_registry.list_packages(self.conn,self.pid,self.token)
        fork=lib.fork_community(self.conn,self.pid,self.token,reviewed['ref'],reviewed['version'],reviewed['manifest_digest'],
                                'local/community-fork','1.0.0',allow_fork=True)
        self.assertEqual(fork['files'],files)
        self.assertEqual(fork['origin'][0]['source_url'],manifest['provenance']['source_url'])
        self.assertEqual(fork['origin'][0]['digest'],manifest['manifest_digest'])
        self.assertNotIn('capabilities',fork['manifest'])
        self.publish(fork)
        self.assertEqual(community_registry.list_packages(self.conn,self.pid,self.token),before)

    def test_scope_and_revision_race_and_restored_review_invalidation(self):
        draft=self.draft()
        old=lib.preview_publish(self.conn,self.pid,self.token,draft['draft_id'],draft['revision'])
        with self.assertRaises(lib.RuleLibraryError):
            lib.inspect_draft(self.conn,*self.scopes[1],draft['draft_id'])
        barrier=threading.Barrier(2)
        def edit(n):
            with closing(core.connect(str(self.db))) as conn:
                barrier.wait(timeout=5)
                try:
                    return lib.edit_draft(conn,self.pid,self.token,draft['draft_id'],draft['revision'],
                                          {'RULE.md':'edited fixture '+str(n)},allow_edit=True)
                except lib.RuleLibraryError:return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures=[pool.submit(edit,i) for i in range(2)]
            results=[v for v in (f.result(timeout=10) for f in futures) if v]
        self.assertEqual(len(results),1)
        current=results[0]
        self.assertNotEqual(old['expected_revision'],current['revision'])
        preview=lib.preview_publish(self.conn,self.pid,self.token,current['draft_id'],current['revision'])
        other=self.draft(rule_id='local/immutable');published=self.publish(other)
        copied_path=self.root/'copy.db'
        with closing(core.connect(str(copied_path))) as copied:
            self.conn.backup(copied)
            copied.execute('BEGIN IMMEDIATE')
            self.assertEqual(lib.quarantine_after_restore_in_transaction(copied),1)
            copied.commit()
            new=lib.inspect_draft(copied,self.pid,self.token,current['draft_id'])
            self.assertNotEqual(new['revision'],current['revision'])
            new_review=lib.preview_publish(copied,self.pid,self.token,current['draft_id'],new['revision'])
            self.assertNotEqual(new_review['review_digest'],preview['review_digest'])
            with self.assertRaises(lib.RuleLibraryError):
                lib.publish(copied,self.pid,self.token,new['draft_id'],new['revision'],preview['review_digest'],allow_publish=True)
            self.assertEqual(lib.inspect_version(copied,self.pid,self.token,published['id'],published['version'])['manifest_digest'],published['manifest_digest'])
        self.assertEqual(lib.inspect_draft(self.conn,self.pid,self.token,current['draft_id'])['revision'],current['revision'])
        self.conn.execute('UPDATE projects SET path=? WHERE id=?',('/synthetic/new-path',self.pid));self.conn.commit()
        new_token=self.conn.execute('SELECT scope_token FROM projects WHERE id=?',(self.pid,)).fetchone()[0]
        self.assertEqual(lib.list_library(self.conn,self.pid,new_token)['published'],[])
        with self.assertRaises(ValueError):
            lib.inspect_draft(self.conn,self.pid,self.token,current['draft_id'])

    def test_publication_review_stale_after_another_version_without_profile_changes(self):
        base=self.publish(self.draft(version='1.0.0'))
        future=self.draft(version='3.0.0')
        reviewed=lib.preview_publish(self.conn,self.pid,self.token,future['draft_id'],future['revision'])
        self.assertEqual(reviewed['publication_base']['manifest_digest'],base['manifest_digest'])
        self.publish(self.draft(version='2.0.0'))
        with self.assertRaisesRegex(lib.RuleLibraryError,'publish review changed'):
            lib.publish(self.conn,self.pid,self.token,future['draft_id'],future['revision'],reviewed['review_digest'],allow_publish=True)
        self.publish(future)

    def test_immutable_versions_and_no_same_version_edit(self):
        first=self.publish(self.draft(version='1.1.0'))
        low=self.draft(version='1.0.0')
        with self.assertRaisesRegex(lib.RuleLibraryError,'higher version'):
            lib.preview_publish(self.conn,self.pid,self.token,low['draft_id'],low['revision'])
        with self.assertRaises(lib.RuleLibraryError):
            self.draft(version='1.1.0')
        import sqlite3
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("UPDATE rule_library_versions SET manifest_digest='changed'")
        self.conn.rollback()
        self.assertEqual(lib.inspect_version(self.conn,self.pid,self.token,first['id'],first['version'])['manifest_digest'],first['manifest_digest'])


if __name__=='__main__':unittest.main()
