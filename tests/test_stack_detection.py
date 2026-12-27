"""Read-only exact Git committed manifest tests; no project commands executed."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from agenthq import core,proof,project_picker,stack_detection as stack


@unittest.skipUnless(shutil.which('git') and os.name=='posix','local Git fixture required')
class StackTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.root=Path(tmp.name).resolve()
        self.conn=core.connect(str(self.root/'stack.db'));self.addCleanup(self.conn.close)

    def git(self,repo,*args):
        return subprocess.check_output(proof._git_argv('-c','user.name=Fixture','-c','user.email=fixture@example.invalid','-c','commit.gpgsign=false',*args),cwd=str(repo),env=proof._env(str(self.root)),
                                       stderr=subprocess.DEVNULL,timeout=10).decode().strip()

    def create(self,name,files):
        repo=self.root/name;repo.mkdir();self.git(repo,'init','-q')
        for path,body in files.items():
            f=repo/path;f.parent.mkdir(parents=True,exist_ok=True);f.write_text(body)
        self.git(repo,'add','.');self.git(repo,'commit','-qm','stack fixture')
        p=project_picker.import_root(self.conn,str(repo))
        return repo,p,self.git(repo,'rev-parse','HEAD')

    def detect(self,p,sha,**kw):
        return stack.detect(self.conn,p['id'],p['scope_token'],sha,**kw)

    def test_real_mixed_monorepo_manifest_evidence_no_scripts_or_db_write(self):
        marker=self.root/'must-not-run'
        files={'package.json':json.dumps({'name':'root','workspaces':['apps/*'],'scripts':{'prepare':'touch '+str(marker)}}),
               'apps/web/package.json':json.dumps({'dependencies':{'next':'^15.0.0','react':'^19.0.0'}}),
               'apps/api/pyproject.toml':'[project]\nname = "fixture-api"\ndependencies = ["fastapi>=0.1"]\n',
               'apps/mobile/package.json':json.dumps({'dependencies':{'expo':'55.0.0','react-native':'0.80.0','react':'19.0.0'}}),
               'apps/web/package-lock.json':'{"lockfileVersion":3}','Dockerfile':'FROM scratch\n'}
        repo,p,sha=self.create('mixed',files)
        before=self.conn.total_changes
        result=self.detect(p,sha)
        self.assertEqual(result['classification'],'mixed')
        self.assertTrue(result['monorepo'])
        self.assertTrue(result['workspace_declared'])
        self.assertFalse(result['activation_performed'])
        self.assertFalse(result['installed_versions_verified'])
        self.assertFalse(result['runtime_verified'])
        self.assertTrue({'nextjs','fastapi','expo','react-native','docker'}<=set(result['detected_stacks']))
        self.assertTrue({'web-app','backend-api','mobile-expo','infra-runbook'}<={x['id'] for x in result['suggested_playbooks']})
        evidence=[ev for c in result['components'] for ev in c['evidence']]
        for ev in evidence:
            if ev['sha256'] is not None:
                self.assertEqual(ev['sha256'],hashlib.sha256(files[ev['path']].encode()).hexdigest())
            self.assertRegex(ev['blob_oid'],r'^[a-f0-9]{40,64}$')
        self.assertNotIn(str(self.root),json.dumps(result))
        self.assertNotIn(p['scope_token'],json.dumps(result))
        self.assertFalse(marker.exists())
        self.assertEqual(before,self.conn.total_changes)
        self.assertEqual(self.git(repo,'status','--porcelain'),'')
        self.assertEqual(result['detection_digest'],self.detect(p,sha)['detection_digest'])

    def test_actual_committed_only_stale_historical_and_mono_workspace(self):
        files={'package.json':json.dumps({'workspaces':['apps/*']}),
               'apps/a/package.json':json.dumps({'dependencies':{'react':'1'}}),
               'apps/b/package.json':json.dumps({'dependencies':{'vue':'1'}})}
        repo,p,sha=self.create('mono',files)
        first=self.detect(p,sha)
        self.assertEqual(first['classification'],'mono')
        self.assertTrue(first['monorepo'])
        manual=self.detect(p,sha,manual_override=['ios'])
        self.assertEqual(manual['detected_stacks'],first['detected_stacks'])
        self.assertEqual(manual['effective_stack_ids'],['ios'])
        self.assertEqual([x['id'] for x in manual['suggested_playbooks']],['mobile-ios'])
        self.assertTrue(any(x['id']=='web-app' for x in manual['detected_playbooks']))
        (repo/'apps/a/package.json').write_text(json.dumps({'dependencies':{'expo':'1'}}))
        (repo/'requirements.txt').write_text('django==5.0\n')
        unchanged=self.detect(p,sha)
        self.assertEqual(unchanged,first)
        self.git(repo,'add','.');self.git(repo,'commit','-qm','new committed stack')
        new_sha=self.git(repo,'rev-parse','HEAD')
        old=self.detect(p,sha)
        self.assertTrue(old['stale'])
        self.assertEqual(old['detected_stacks'],first['detected_stacks'])
        new=self.detect(p,new_sha)
        self.assertFalse(new['stale'])
        self.assertIn('expo',new['detected_stacks'])
        self.assertIn('django',new['detected_stacks'])
        self.assertNotIn('react',new['detected_stacks'])

    def test_unknown_invalid_and_manual_override_never_fabricate_detection(self):
        repo,p,sha=self.create('unknown',{'README.md':'Plain project\n','package.json':'{"dependencies":{},"dependencies":{"react":"1"}}',
                                          'manifest.json':'{"name":"not an extension"}'})
        result=self.detect(p,sha)
        self.assertEqual(result['classification'],'unknown')
        self.assertEqual(result['detected_stacks'],[])
        self.assertTrue(result['unknowns'])
        manual=self.detect(p,sha,manual_override=['ios','react-native'])
        self.assertEqual(manual['classification'],'unknown')
        self.assertEqual(manual['detected_stacks'],[])
        self.assertEqual(manual['manual_override']['basis'],'manual_unverified')
        self.assertEqual({x['id'] for x in manual['suggested_playbooks']},{'mobile-ios','mobile-react-native'})
        self.assertTrue(all(x['manual_selected'] for x in manual['suggested_playbooks']))
        self.assertFalse(manual['activation_performed'])
        for bad in (['shell.exec'],['ios','ios'],[],{'ios':True}):
            with self.assertRaises(stack.StackDetectionError):self.detect(p,sha,manual_override=bad)

    def test_platform_packs_and_exact_scope(self):
        repo,p,sha=self.create('platforms',{'ios/App.xcodeproj/project.pbxproj':'IPHONEOS_DEPLOYMENT_TARGET = 17.0;',
            'android/build.gradle.kts':'plugins { id("com.android.application") }',
            'desktop/package.json':json.dumps({'dependencies':{'electron':'1','@tauri-apps/api':'1','grammy':'1'}}),
            'rust/Cargo.toml':'[package]\nname = "sample"\n[dependencies]\nclap = "4"\n',
            'browser/manifest.json':json.dumps({'manifest_version':3,'name':'Fixture'}),
            'flutter/pubspec.yaml':'name: example\ndependencies:\n  flutter:\n    sdk: flutter\n'})
        result=self.detect(p,sha)
        self.assertTrue({'ios','android','electron','tauri','telegram-bot','rust-cli','browser-extension','flutter'}<=set(result['detected_stacks']))
        self.assertTrue({'mobile-ios','mobile-android','desktop','telegram-product','cli-tool','browser-extension','mobile-flutter'}<={x['id'] for x in result['suggested_playbooks']})
        _,other,other_sha=self.create('other',{'README.md':'unrelated'})
        with self.assertRaises(ValueError):stack.detect(self.conn,other['id'],p['scope_token'],sha)
        with self.assertRaises(ValueError):self.detect(other,sha)
        self.conn.execute('UPDATE projects SET path=? WHERE id=?',(str(repo/'new'),p['id']));self.conn.commit()
        with self.assertRaises(ValueError):self.detect(p,sha)

    def test_symlink_and_excluded_manifest_not_read(self):
        repo,p,sha=self.create('unsafe',{'README.md':'fixture','node_modules/foreign/package.json':'{"dependencies":{"next":"1"}}'})
        outside=self.root/'outside.json';outside.write_text('{"dependencies":{"expo":"1"}}')
        (repo/'package.json').symlink_to(outside)
        self.git(repo,'add','package.json');self.git(repo,'commit','-qm','symlink fixture')
        sha=self.git(repo,'rev-parse','HEAD')
        result=self.detect(p,sha)
        self.assertEqual(result['classification'],'unknown')
        self.assertFalse(result['detected_stacks'])
        self.assertTrue(any(x['reason']=='not_regular_tracked_manifest' for x in result['unknowns']))
        self.assertNotIn(str(outside),json.dumps(result))


if __name__=='__main__':unittest.main()
