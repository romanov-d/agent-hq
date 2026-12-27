"""Actual P3 selfhost archive/restore: reviewed metadata is never inherited authority."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from agenthq import (audit_ledger, community_registry as registry, core,
                     extension_sdk as sdk, integration_events as events,
                     project_picker, selfhost_backup)


@unittest.skipUnless(shutil.which('git'),'local Git fixture required')
class P3BackupIntegration(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(prefix='agenthq-p3-restore-fixture-')
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.source=self.root/'source.db'
        self.conn=core.connect(str(self.source))
        self.addCleanup(self.conn.close)
        repo=self.root/'project';repo.mkdir()
        env={'PATH':os.defpath,'HOME':str(self.root),'GIT_CONFIG_NOSYSTEM':'1','GIT_CONFIG_GLOBAL':os.devnull,
             'GIT_TERMINAL_PROMPT':'0','GIT_ALLOW_PROTOCOL':''}
        subprocess.run([shutil.which('git'),'-C',str(repo),'init','-q'],env=env,check=True,
                       stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=10)
        project=project_picker.import_root(self.conn,str(repo))
        self.pid,self.token=project['id'],project['scope_token']
        self.scope={'org_id':'local','project_id':self.pid,'scope_token':self.token}
        self.extension_bundle,self.extension_manifest,self.marker=self.make_extension()
        self.package,self.package_manifest=self.make_package()

    def make_extension(self):
        bundle=self.root/'extension';bundle.mkdir()
        (bundle/'src').mkdir();(bundle/'dist').mkdir()
        marker=self.root/'must-not-execute'
        source=bundle/'src'/'implementation.py'
        source.write_text('from pathlib import Path\nPath(%r).write_text("unexpected execution")\n'%str(marker))
        artifact=bundle/'dist'/'descriptor.json';artifact.write_text('{"fixture":"typed metadata"}')
        def inventory(path,group):
            raw=path.read_bytes()
            files=[{'path':path.relative_to(bundle).as_posix(),'bytes':len(raw),'sha256':hashlib.sha256(raw).hexdigest()}]
            return {'files':files,'sha256':sdk.inventory_digest(files,group)}
        manifest={'schema':sdk.SCHEMA,'publisher':'example','name':'restore-tools','id':'example/restore-tools','version':'1.0.0',
                  'license':'MIT','provenance':{'source_url':'https://example.invalid/restore-tools','revision':'a'*40},
                  'compatibility':{'min_sdk':'1.0.0','max_sdk':'1.0.0'},'source':inventory(source,'source'),
                  'artifacts':inventory(artifact,'artifacts'),'permissions':['metadata:read'],
                  'tools':[dict(name='project-counts',operation='project.counts',**sdk.tool_contracts()['project.counts'])]}
        return bundle,manifest,marker

    def make_package(self):
        package=self.root/'community';package.mkdir()
        contents={'LICENSE':'MIT synthetic fixture.\n','README.md':'# Local fixture review\n',
                  'SKILL.md':'---\nname: restore-review\ndescription: Inspect synthetic evidence.\nlicense: MIT\n---\n# Local review\nNo automatic action.\n'}
        for name,body in contents.items():
            (package/name).write_text(body,encoding='utf-8')
            (package/name).chmod(0o644)
        manifest={'schema':registry.SCHEMA,'id':'fixture-publisher/restore-review','publisher':'fixture-publisher',
                  'name':'restore-review','kind':'skill','version':'1.0.0','license':'MIT',
                  'provenance':{'source_url':'https://example.invalid/community/restore','revision':'a'*40},
                  'compatibility':{'min_hq':'0.0.0','max_hq_exclusive':'100.0.0'},
                  'capabilities':['metadata:read'],
                  'files':[{'path':name,'bytes':len(body.encode()),'sha256':hashlib.sha256(body.encode()).hexdigest()}
                           for name,body in sorted(contents.items())]}
        manifest['manifest_digest']=registry.manifest_digest(manifest)
        (package/'manifest.json').write_text(json.dumps(manifest),encoding='utf-8')
        (package/'manifest.json').chmod(0o644)
        return package,manifest

    def extension_preview(self,conn):
        return sdk.prepare_review(conn,self.pid,self.token,self.extension_manifest,self.extension_bundle,
                                  selected_tools=['project-counts'])

    def approve_extension(self,conn,review):
        return sdk.approve(conn,self.pid,self.token,self.extension_manifest,self.extension_bundle,
                           selected_tools=['project-counts'],reviewed_digest=review['review_digest'],allow_approve=True)

    def invoke_extension(self,conn,revision):
        return sdk.validate_invocation(conn,self.pid,self.token,self.extension_manifest,self.extension_bundle,
                                       'project-counts',{'section':'tasks'},expected_revision=revision)

    def activate_package(self,conn,reviewed):
        return registry.activate_package(conn,self.pid,self.token,reviewed['ref'],reviewed['version'],
                                         expected_digest=reviewed['manifest_digest'],expected_revision=reviewed['revision'],
                                         expected_head_revision=reviewed['head_revision'],approve=True)

    def event_args(self,delivery,number=7):
        raw=json.dumps({'action':'opened','repository':{'full_name':'fixture/repo'},
                        'issue':{'number':number,'state':'open','title':'SYNTHETIC_UNTRUSTED_PAYLOAD',
                                 'body':'synthetic-secret-must-not-be-stored'}}).encode()
        return {'provider':'github','event':'issues','source':'fixture/repo','delivery_id':delivery,'raw':raw}

    def ingest(self,conn,args,preview=None):
        preview=preview or events.preview(conn,self.pid,self.token,**args)
        return events.ingest(conn,self.pid,self.token,**args,review_digest=preview['review_digest'],allow_import=True)

    def populate(self):
        ext=self.approve_extension(self.conn,self.extension_preview(self.conn))
        self.assertEqual(ext['state'],'reviewed')
        self.assertFalse(self.invoke_extension(self.conn,ext['revision'])['execution_authorized'])
        staged=registry.stage_package(self.conn,self.pid,self.token,self.package,
                                      expected_digest=self.package_manifest['manifest_digest'],approve=True)
        reviewed=registry.review_package(self.conn,self.pid,self.token,staged['ref'],staged['version'],
                                          expected_digest=staged['manifest_digest'],expected_revision=staged['revision'],
                                          reviewer='fixture-reviewer',approve=True)
        active=self.activate_package(self.conn,reviewed)
        self.assertTrue(active['active'])
        receipt=self.ingest(self.conn,self.event_args('historic-delivery'))
        self.assertFalse(receipt['duplicate'])
        self.assertFalse(self.marker.exists())
        return ext,active,receipt

    def test_actual_backup_restore_quarantines_all_p3_reviews_preserves_receipts_and_source(self):
        ext,active,receipt=self.populate()
        original_package=registry.inspect_version(self.conn,self.pid,self.token,active['ref'],active['version'])
        history=registry.list_history(self.conn,self.pid,self.token)
        ext_preview=self.extension_preview(self.conn)
        future_args=self.event_args('pre-restore-preview',8)
        future_preview=events.preview(self.conn,self.pid,self.token,**future_args)
        original_receipts=events.list_receipts(self.conn,self.pid,self.token)
        original_anchor=audit_ledger.anchor(self.conn,self.scope)
        tables=sdk.TABLES|registry.TABLES|{events.TABLE}
        source_rows={table:sorted(tuple(r) for r in self.conn.execute('SELECT * FROM '+table)) for table in tables}
        bundle=self.root/'backup';destination=self.root/'restore'
        archive=selfhost_backup.create_backup(self.source,bundle)
        result=selfhost_backup.restore_backup(bundle,destination)
        self.assertEqual(result['restore_state'],'operator-review-required')
        self.assertEqual(result['quarantined_extension_reviews'],1)
        self.assertEqual(result['quarantined_community_packages'],2)
        self.assertEqual(selfhost_backup.inspect_backup(bundle),archive)
        with closing(core.connect(str(destination/selfhost_backup.DATABASE))) as restored:
            current=sdk.status(restored,self.pid,self.token,self.extension_manifest['id'])
            self.assertEqual(current['state'],'revoked')
            self.assertEqual(current['revision'],ext['revision']+1)
            for k in ('manifest_digest','source_digest','artifact_digest','bundle_digest','review_digest'):
                self.assertEqual(current[k],ext[k])
            self.assertFalse(current['execution_authorized'])
            self.assertEqual(restored.execute('SELECT COUNT(*) FROM extension_sdk_versions').fetchone()[0],1)
            for revision in (ext['revision'],current['revision']):
                with self.assertRaises(sdk.ExtensionError):
                    self.invoke_extension(restored,revision)
            with self.assertRaises(sdk.ExtensionError):
                self.approve_extension(restored,ext_preview)
            fresh_ext=self.extension_preview(restored)
            self.assertNotEqual(fresh_ext['review_digest'],ext_preview['review_digest'])
            self.assertFalse(fresh_ext['execution_authorized'])
            package=registry.inspect_version(restored,self.pid,self.token,active['ref'],active['version'])
            self.assertEqual(package['state'],'staged')
            self.assertFalse(package['active'])
            self.assertFalse(package['effective'])
            self.assertNotEqual(package['revision'],active['revision'])
            self.assertNotEqual(package['head_revision'],active['head_revision'])
            self.assertEqual(package['manifest_digest'],active['manifest_digest'])
            self.assertEqual(package['manifest'],original_package['manifest'])
            self.assertEqual(package['files'],original_package['files'])
            self.assertIsNone(registry.list_packages(restored,self.pid,self.token)['heads'][0]['active_digest'])
            restored_history=registry.list_history(restored,self.pid,self.token)
            self.assertEqual(restored_history[0]["action"],"restore-quarantined")
            self.assertEqual(restored_history[1:],history)
            for stale in (active,package):
                with self.assertRaises(registry.CommunityRegistryError):
                    self.activate_package(restored,stale)
            self.assertEqual(events.list_receipts(restored,self.pid,self.token),original_receipts)
            with self.assertRaises(ValueError):
                self.ingest(restored,future_args,future_preview)
            self.assertEqual(events.list_receipts(restored,self.pid,self.token),original_receipts)
            self.assertNotEqual(events.preview(restored,self.pid,self.token,**future_args)['review_digest'],future_preview['review_digest'])
            duplicate=self.ingest(restored,self.event_args('historic-delivery'))
            self.assertTrue(duplicate['duplicate'])
            self.assertEqual(duplicate['receipt_id'],receipt['receipt_id'])
            self.assertEqual(events.list_receipts(restored,self.pid,self.token),original_receipts)
            self.assertTrue(audit_ledger.verify(restored,self.scope,trusted_anchor=original_anchor)['valid'])
            self.assertEqual(restored.execute('SELECT COUNT(*) FROM tasks').fetchone()[0],0)
        self.assertEqual(sdk.status(self.conn,self.pid,self.token,self.extension_manifest['id']),ext)
        self.assertTrue(registry.inspect_version(self.conn,self.pid,self.token,active['ref'],active['version'])['effective'])
        self.assertEqual(events.list_receipts(self.conn,self.pid,self.token),original_receipts)
        self.assertEqual(audit_ledger.anchor(self.conn,self.scope),original_anchor)
        self.assertEqual(source_rows,{table:sorted(tuple(r) for r in self.conn.execute('SELECT * FROM '+table)) for table in tables})
        self.assertFalse(self.marker.exists())

    def test_unknown_p3_markers_fail_closed_and_never_publish_destination(self):
        self.populate()
        for index,marker in enumerate((sdk.MARKER,registry.MARKER,events.MARKER)):
            with self.subTest(marker=marker):
                self.conn.execute('UPDATE meta SET value=? WHERE key=?',('unknown',marker));self.conn.commit()
                bundle=self.root/('bad-backup-%d'%index);destination=self.root/('bad-restore-%d'%index)
                archive=selfhost_backup.create_backup(self.source,bundle)
                with self.assertRaises(ValueError):
                    selfhost_backup.restore_backup(bundle,destination)
                self.assertFalse(destination.exists())
                self.assertEqual(selfhost_backup.inspect_backup(bundle),archive)
                self.assertEqual(self.conn.execute('SELECT value FROM meta WHERE key=?',(marker,)).fetchone()[0],'unknown')
                self.conn.execute('UPDATE meta SET value=? WHERE key=?',('1',marker));self.conn.commit()
        self.assertEqual(sdk.status(self.conn,self.pid,self.token,self.extension_manifest['id'])['state'],'reviewed')
        self.assertTrue(registry.list_packages(self.conn,self.pid,self.token)['packages'][0]['effective'])
        self.assertEqual(len(events.list_receipts(self.conn,self.pid,self.token)['items']),1)
        self.assertFalse(self.marker.exists())


if __name__=='__main__':
    unittest.main()
