"""Actual bounded local bundle reads and project-scoped review; no extension execution."""
import contextlib
import copy
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

from agenthq import audit_ledger, core, extension_sdk as sdk


class ExtensionSDKTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='hq-extension-fixture-');self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve();self.bundle=self.root/'bundle';self.bundle.mkdir()
        (self.bundle/'src').mkdir();(self.bundle/'dist').mkdir()
        self.marker=self.root/'extension-must-not-run'
        self.source=self.bundle/'src'/'implementation.py'
        # If imported/executed, this harmless fixture would leave an observable file.
        self.source.write_text('from pathlib import Path\nPath(%r).write_text("unexpected execution")\n'%str(self.marker))
        self.artifact=self.bundle/'dist'/'descriptor.json';self.artifact.write_text('{"fixture":"typed metadata only"}\n')
        self.db=self.root/'workspace.db';self.conn=core.connect(str(self.db));self.addCleanup(self.conn.close)
        with self.conn:
            self.one=self.conn.execute('INSERT INTO projects(slug,name,path) VALUES(?,?,?)',('allowed','Fixture A',str(self.root/'a'))).lastrowid
            self.two=self.conn.execute('INSERT INTO projects(slug,name,path) VALUES(?,?,?)',('other','Fixture B',str(self.root/'b'))).lastrowid
        self.scope=self.conn.execute('SELECT scope_token FROM projects WHERE id=?',(self.one,)).fetchone()[0]
        self.other=self.conn.execute('SELECT scope_token FROM projects WHERE id=?',(self.two,)).fetchone()[0]
        self.manifest=self.build_manifest()
        self.scope_arg={'org_id':'local','project_id':self.one,'scope_token':self.scope}

    def build_manifest(self,version='1.0.0'):
        def files(path,group):
            raw=path.read_bytes();items=[dict(path=path.relative_to(self.bundle).as_posix(),bytes=len(raw),sha256=hashlib.sha256(raw).hexdigest())]
            return dict(files=items,sha256=sdk.inventory_digest(items,group))
        contracts=sdk.tool_contracts()
        return dict(schema=sdk.SCHEMA,publisher='example',name='review-tools',id='example/review-tools',version=version,
                    license='MIT',provenance=dict(source_url='https://example.invalid/review-tools',revision='a'*40),
                    compatibility=dict(min_sdk='1.0.0',max_sdk='1.0.0'),source=files(self.source,'source'),
                    artifacts=files(self.artifact,'artifacts'),permissions=['artifact:read','metadata:read'],
                    tools=[dict(name='artifact-metadata',operation='artifact.inspect',**contracts['artifact.inspect']),
                           dict(name='project-counts',operation='project.counts',**contracts['project.counts'])])

    def review(self,manifest=None,selected=None,pid=None,token=None):
        return sdk.prepare_review(self.conn,pid or self.one,token or self.scope,manifest or self.manifest,self.bundle,
                                  selected_tools=selected or ['artifact-metadata','project-counts'])

    def approve(self,manifest=None,selected=None,review=None,pid=None,token=None,**kw):
        manifest=manifest or self.manifest;selected=selected or ['artifact-metadata','project-counts']
        review=review or self.review(manifest,selected,pid,token)
        return sdk.approve(self.conn,pid or self.one,token or self.scope,manifest,self.bundle,selected_tools=selected,
                           **dict(dict(reviewed_digest=review['review_digest'],allow_approve=True),**kw))

    def invoke(self,revision,tool='project-counts',args=None,manifest=None,bundle=None,pid=None,scope=None):
        return sdk.validate_invocation(self.conn,pid or self.one,scope or self.scope,manifest or self.manifest,
                                       bundle or self.bundle,tool,args if args is not None else {'section':'tasks'},
                                       expected_revision=revision)

    def test_strict_contract_defensive_copy_and_actual_byte_verification(self):
        contracts=sdk.tool_contracts();contracts['project.counts']['input_schema']['additionalProperties']=True
        self.assertFalse(sdk.tool_contracts()['project.counts']['input_schema']['additionalProperties'])
        raw=sdk.canonical(self.manifest)
        self.assertEqual(self.manifest,sdk.load(raw));self.assertEqual(self.manifest,sdk.validate_manifest(raw))
        inspected=sdk.inspect_bundle(raw,self.bundle)
        self.assertEqual(sdk.manifest_digest(self.manifest),inspected['manifest_digest'])
        self.assertEqual(sum(f['bytes'] for group in ('source','artifacts') for f in self.manifest[group]['files']),inspected['bytes_verified'])
        self.assertTrue(inspected['source_artifact_verified']);self.assertFalse(inspected['publisher_authenticated'])
        self.assertFalse(inspected['execution_authorized']);self.assertFalse(self.marker.exists())
        self.assertNotIn(str(self.root),json.dumps(inspected));self.assertNotIn(self.source.read_text(),json.dumps(inspected))
        self.assertEqual('blocked_unverified_runtime',inspected['runtime_state'])
        self.assertEqual(0,self.conn.execute("SELECT count(*) FROM sqlite_master WHERE name LIKE 'extension_sdk_%'").fetchone()[0])

    def test_schema_version_compatibility_and_typed_permission_rejections(self):
        def edit(fn):
            m=copy.deepcopy(self.manifest);fn(m)
            with self.assertRaises(sdk.ExtensionError):sdk.validate_manifest(m)
        variants=[lambda m:m.update(schema='agenthq.extension/v2'),lambda m:m.update(version='01.0.0'),
                  lambda m:m.update(version='1.0.0-alpha'),lambda m:m.update(compatibility=dict(min_sdk='2.0.0',max_sdk='2.1.0')),
                  lambda m:m.update(compatibility=dict(min_sdk='1.0.1',max_sdk='1.3.0')),
                  lambda m:m.update(compatibility=dict(min_sdk='1.0.0',max_sdk='2.0.0')),
                  lambda m:m.update(id='another/review-tools'),lambda m:m.update(publisher='agenthq',id='agenthq/review-tools'),
                  lambda m:m.update(license='unknown'),lambda m:m.update(provenance=dict(source_url='https://example.invalid/a?key=secret',revision='a'*40)),
                  lambda m:m.update(provenance=dict(source_url='https://user:pass@example.invalid/path',revision='a'*40)),
                  lambda m:m.update(provenance=dict(source_url='file:///tmp/fixture',revision='a'*40)),
                  lambda m:m.update(provenance=dict(source_url=None,revision='HEAD')),
                  lambda m:m.update(raw_shell='python3'),lambda m:m.update(permissions=['metadata:read']),
                  lambda m:m.update(permissions=['artifact:read','metadata:read','network:use']),
                  lambda m:m['tools'][0].update(operation='shell.exec'),lambda m:m['tools'][0].update(permissions=['metadata:read']),
                  lambda m:m['tools'][0]['input_schema'].update(additionalProperties=True),
                  lambda m:m['tools'][0]['output_schema']['properties']['bytes'].update(minimum=False),
                  lambda m:m['tools'].append(copy.deepcopy(m['tools'][0])),lambda m:m['tools'].reverse()]
        for variant in variants:
            with self.subTest(variant=variant):edit(variant)
        for data in (b'{"a":1,"a":2}',b'{"n":NaN}',b'{"n":1.0}',b'x'*(sdk.MAX_JSON+1)):
            with self.assertRaises(sdk.ExtensionError):sdk.load(data)

    def test_inventory_path_hash_version_boundary(self):
        for path in ('../outside','/etc/passwd','src/../file','src\\x.py','src//x.py','.env','src/NUL.txt','src/id_rsa','src/token.json','src/x.pem','src/foo.'):
            m=copy.deepcopy(self.manifest);m['source']['files'][0]['path']=path
            with self.subTest(path=path),self.assertRaises(sdk.ExtensionError):sdk.validate_manifest(m)
        # Broken group digest; exact source and artifact descriptors are both checked.
        changed=copy.deepcopy(self.manifest);changed['source']['sha256']='0'*64
        with self.assertRaises(sdk.ExtensionError):sdk.validate_manifest(changed)
        for paths in (('src/implementation.py','src/implementation.py'),('Src/implementation.py','src/implementation.py'),('src','src/x.py')):
            a,b=paths;m=copy.deepcopy(self.manifest);m['source']['files'][0]['path']=a;m['artifacts']['files'][0]['path']=b
            for g in ('source','artifacts'):m[g]['sha256']=sdk.inventory_digest(m[g]['files'],g)
            with self.subTest(paths=paths),self.assertRaises(sdk.ExtensionError):sdk.validate_manifest(m)

    def test_actual_bundle_rejects_extra_missing_changed_links_and_permission(self):
        extra=self.bundle/'extra.txt';extra.write_text('not reviewed')
        with self.assertRaises(sdk.ExtensionError):sdk.inspect_bundle(self.manifest,self.bundle)
        extra.unlink();empty=self.bundle/'empty';empty.mkdir()
        with self.assertRaises(sdk.ExtensionError):sdk.inspect_bundle(self.manifest,self.bundle)
        empty.rmdir();original=self.source.read_bytes();self.source.write_bytes(b'X'+original[1:])
        with self.assertRaises(sdk.ExtensionError):sdk.inspect_bundle(self.manifest,self.bundle)
        self.source.write_bytes(original);self.source.chmod(0o666)
        with self.assertRaises(sdk.ExtensionError):sdk.inspect_bundle(self.manifest,self.bundle)
        self.source.chmod(0o600);self.source.unlink()
        with self.assertRaises(sdk.ExtensionError):sdk.inspect_bundle(self.manifest,self.bundle)
        outside=self.root/'outside.py';outside.write_bytes(original);self.source.symlink_to(outside)
        with self.assertRaises(sdk.ExtensionError):sdk.inspect_bundle(self.manifest,self.bundle)
        self.source.unlink();os.link(outside,self.source)
        with self.assertRaises(sdk.ExtensionError):sdk.inspect_bundle(self.manifest,self.bundle)
        self.source.unlink();os.mkfifo(self.source)
        with self.assertRaises(sdk.ExtensionError):sdk.inspect_bundle(self.manifest,self.bundle)
        self.source.unlink();self.source.write_bytes(original)
        link=self.root/'bundle-link';link.symlink_to(self.bundle,target_is_directory=True)
        with self.assertRaises(sdk.ExtensionError):sdk.inspect_bundle(self.manifest,link)
        self.assertTrue(sdk.inspect_bundle(self.manifest,self.bundle)['source_artifact_verified'])
        self.assertFalse(self.marker.exists())

    def test_bundle_edit_after_first_leaf_observation_fails_closed(self):
        first=[];verify=sdk._verify_file
        def change_during_scan(fd,name,expected,initial):
            verify(fd,name,expected,initial)
            if first:
                observed_path=self.bundle/first[0]
                raw=observed_path.read_bytes();observed_path.write_bytes(b'X'+raw[1:])
            else:first.append(expected['path'])
        with mock.patch.object(sdk,'_verify_file',side_effect=change_during_scan),self.assertRaises(sdk.ExtensionError):
            sdk.inspect_bundle(self.manifest,self.bundle)
        self.assertFalse(self.marker.exists())

    def test_prepare_review_no_side_effect_and_explicit_review_cas(self):
        changes=self.conn.total_changes;plan=self.review()
        self.assertEqual(changes,self.conn.total_changes)
        self.assertEqual([],sdk.list_reviews(self.conn,self.one,self.scope)['reviews'])
        self.assertIsNone(sdk.status(self.conn,self.one,self.scope,self.manifest['id']))
        with self.assertRaises(sdk.ExtensionError):self.approve(review=plan,allow_approve=False)
        with self.assertRaises(sdk.ExtensionError):self.approve(review=plan,reviewed_digest='0'*64)
        record=self.approve(review=plan)
        self.assertEqual('reviewed',record['state']);self.assertEqual(1,record['revision'])
        self.assertFalse(record['execution_authorized']);self.assertEqual(record,sdk.status(self.conn,self.one,self.scope,self.manifest['id']))
        self.assertEqual([record],sdk.list_reviews(self.conn,self.one,self.scope)['reviews'])
        with self.assertRaises(sdk.ExtensionError):self.approve(review=plan)
        self.assertFalse(self.marker.exists())
        self.assertEqual(record,sdk.status(self.conn,self.one,self.scope,self.manifest['id']))
        verified=audit_ledger.verify(self.conn,self.scope_arg)
        page=audit_ledger.export_page(self.conn,self.scope_arg,anchor=verified['anchor'])
        self.assertEqual(['registry.add'],[x['event']['action'] for x in page['events']])

    def test_actual_bundle_changed_between_review_and_approval(self):
        plan=self.review();initial=self.artifact.read_bytes();self.artifact.write_bytes(b'X'+initial[1:])
        with self.assertRaises(sdk.ExtensionError):self.approve(review=plan)
        self.artifact.write_bytes(initial)
        copydir=self.root/'copy';shutil.copytree(self.bundle,copydir)
        with self.assertRaises(sdk.ExtensionError):sdk.approve(self.conn,self.one,self.scope,self.manifest,copydir,
            selected_tools=['artifact-metadata','project-counts'],reviewed_digest=plan['review_digest'],allow_approve=True)
        self.assertIsNone(sdk.status(self.conn,self.one,self.scope,self.manifest['id']))

    def test_typed_input_output_and_subset_permission_no_effect(self):
        record=self.approve(selected=['artifact-metadata'])
        self.assertEqual(['artifact:read'],record['permissions']);revision=record['revision']
        with self.assertRaises(sdk.ExtensionError):self.invoke(revision)
        digest=self.manifest['artifacts']['files'][0]['sha256'];changes=self.conn.total_changes
        result=self.invoke(revision,'artifact-metadata',{'sha256':digest})
        self.assertEqual(changes,self.conn.total_changes)
        self.assertTrue(result['input_shape_valid']);self.assertFalse(result['execution_authorized']);self.assertFalse(result['executed'])
        self.assertEqual(result,self.invoke(revision,'artifact-metadata',sdk.canonical({'sha256':digest})))
        for args in ({'sha256':'f'*64},{'sha256':digest,'argv':['sh']},{'path':'/etc/passwd'},{'sha256':True},b'{"sha256":"x","sha256":"y"}'):
            with self.subTest(args=args),self.assertRaises(sdk.ExtensionError):self.invoke(revision,'artifact-metadata',args)
        with self.assertRaises(sdk.ExtensionError):sdk.validate_output(self.manifest,'project-counts',{'count':True})
        with self.assertRaises(sdk.ExtensionError):sdk.validate_output(self.manifest,'project-counts',{'count':1,'result':'success'})
        self.assertEqual({'output_shape_valid':True,'executed':False,'verified_result':False},
                         sdk.validate_output(self.manifest,'project-counts',{'count':7}))
        self.assertFalse(self.marker.exists())

    def test_stored_review_capability_escalation_is_not_approved(self):
        prepared=self.review(selected=['artifact-metadata'])
        r=self.approve(selected=['artifact-metadata'],review=prepared)
        self.assertEqual(['artifact-metadata'],sdk.status(self.conn,self.one,self.scope,self.manifest['id'])['selected_tools'])
        artifact={'sha256':self.manifest['artifacts']['files'][0]['sha256']}
        self.assertFalse(self.invoke(r['revision'],tool='artifact-metadata',args=artifact)['execution_authorized'])
        with self.assertRaises(sdk.ExtensionError):self.invoke(r['revision'])
        # Regression: attacker modifies only the stored JSON capability columns,
        # while original reviewed digest and revision remain unchanged.
        with self.conn:self.conn.execute('UPDATE extension_sdk_reviews SET tools_json=?,permissions_json=?',
             ('["artifact-metadata","project-counts"]','["artifact:read","metadata:read"]'))
        for fn in (lambda:self.invoke(r['revision']),lambda:self.invoke(r['revision'],tool='artifact-metadata',args=artifact),
                   lambda:sdk.status(self.conn,self.one,self.scope,self.manifest['id']),
                   lambda:sdk.list_reviews(self.conn,self.one,self.scope),lambda:self.review(),
                   lambda:sdk.revoke(self.conn,self.one,self.scope,self.manifest['id'],expected_revision=1,allow_revoke=True)):
            with self.assertRaises(sdk.ExtensionError):fn()
        self.assertFalse(self.marker.exists())
        self.assertEqual('reviewed',self.conn.execute('SELECT state FROM extension_sdk_reviews').fetchone()[0])
        # Altering digest as well cannot manufacture the original immutable audit
        # approval: the recomputed candidate digest was never approved.
        forged=copy.deepcopy(prepared['plan']);forged['selected_tools']=['artifact-metadata','project-counts']
        forged['permissions']=['artifact:read','metadata:read']
        with self.conn:self.conn.execute('UPDATE extension_sdk_reviews SET review_digest=?',(sdk.review_digest(forged),))
        with self.assertRaisesRegex(sdk.ExtensionError,'extension_review_history_changed'):self.invoke(r['revision'])
        with self.assertRaises(sdk.ExtensionError):sdk.status(self.conn,self.one,self.scope,self.manifest['id'])

    def test_current_version_pin_missing_or_changed_denied(self):
        self.approve()
        with self.conn:self.conn.execute("UPDATE extension_sdk_versions SET manifest_digest=?",('0'*64,))
        with self.assertRaisesRegex(sdk.ExtensionError,'extension_review_history_changed'):self.invoke(1)
        with self.assertRaises(sdk.ExtensionError):sdk.list_reviews(self.conn,self.one,self.scope)
        with self.conn:self.conn.execute('DELETE FROM extension_sdk_versions')
        with self.assertRaises(sdk.ExtensionError):self.review()

    def test_revocation_preserves_exact_digest_and_cannot_rollback_state(self):
        r=self.approve(selected=['artifact-metadata'])
        revoked=sdk.revoke(self.conn,self.one,self.scope,self.manifest['id'],expected_revision=1,allow_revoke=True)
        self.assertEqual((revoked['state'],revoked['revision'],revoked['review_digest']),('revoked',2,r['review_digest']))
        self.assertEqual(revoked,sdk.status(self.conn,self.one,self.scope,self.manifest['id']))
        with self.conn:self.conn.execute("UPDATE extension_sdk_reviews SET state='reviewed',revision=1")
        with self.assertRaisesRegex(sdk.ExtensionError,'extension_review_history_changed'):
            sdk.status(self.conn,self.one,self.scope,self.manifest['id'])
        with self.assertRaises(sdk.ExtensionError):self.invoke(1,tool='artifact-metadata',args={'sha256':self.manifest['artifacts']['files'][0]['sha256']})

    def test_revocation_version_equivocation_and_new_review_required(self):
        first=self.approve();self.invoke(first['revision'])
        with self.assertRaises(sdk.ExtensionError):sdk.revoke(self.conn,self.one,self.scope,self.manifest['id'],expected_revision=1)
        with self.assertRaises(sdk.ExtensionError):sdk.revoke(self.conn,self.one,self.scope,self.manifest['id'],expected_revision=2,allow_revoke=True)
        revoked=sdk.revoke(self.conn,self.one,self.scope,self.manifest['id'],expected_revision=1,allow_revoke=True)
        self.assertEqual(('revoked',2),(revoked['state'],revoked['revision']))
        with self.assertRaises(sdk.ExtensionError):self.invoke(first['revision'])
        with self.assertRaises(sdk.ExtensionError):self.invoke(revoked['revision'])
        same=self.approve();self.assertEqual(3,same['revision']);self.invoke(same['revision'])
        self.source.write_text('new synthetic content\n');changed=self.build_manifest()
        with self.assertRaises(sdk.ExtensionError):self.review(changed)
        with self.assertRaises(sdk.ExtensionError):self.invoke(same['revision'])
        updated=self.build_manifest('1.0.1');new_plan=self.review(updated);new=self.approve(updated,review=new_plan)
        self.assertEqual(('1.0.1',4),(new['version'],new['revision']))
        self.invoke(new['revision'],manifest=updated)
        self.assertEqual(2,self.conn.execute('SELECT count(*) FROM extension_sdk_versions').fetchone()[0])
        self.assertFalse(self.marker.exists())

    def test_project_boundary_and_rebinding(self):
        record=self.approve()
        self.assertEqual([],sdk.list_reviews(self.conn,self.two,self.other)['reviews'])
        with self.assertRaises(ValueError):self.invoke(record['revision'],pid=self.two,scope=self.scope)
        with self.assertRaises(sdk.ExtensionError):self.invoke(record['revision'],pid=self.two,scope=self.other)
        with self.conn:self.conn.execute('UPDATE projects SET path=? WHERE id=?',(str(self.root/'rebound'),self.one))
        replacement=self.conn.execute('SELECT scope_token FROM projects WHERE id=?',(self.one,)).fetchone()[0]
        self.assertNotEqual(self.scope,replacement)
        with self.assertRaises(ValueError):self.invoke(record['revision'])
        self.assertEqual([],sdk.list_reviews(self.conn,self.one,replacement)['reviews'])
        with self.assertRaises(sdk.ExtensionError):self.invoke(record['revision'],scope=replacement)

    def test_new_bundle_identity_and_bytes_changed_after_review(self):
        record=self.approve();copydir=self.root/'copy';shutil.copytree(self.bundle,copydir)
        with self.assertRaises(sdk.ExtensionError):self.invoke(record['revision'],bundle=copydir)
        original=self.source.read_bytes();self.source.write_bytes(b'x'+original[1:])
        with self.assertRaises(sdk.ExtensionError):self.invoke(record['revision'])
        self.source.write_bytes(original)
        self.assertTrue(self.invoke(record['revision'])['input_shape_valid'])
        self.assertFalse(self.marker.exists())

    def test_concurrent_review_replay_single_commit_and_audit(self):
        prepared=self.review();barrier=threading.Barrier(6)
        def attempt(_):
            with contextlib.closing(core.connect(str(self.db))) as conn:
                barrier.wait(timeout=10)
                try:return sdk.approve(conn,self.one,self.scope,self.manifest,self.bundle,selected_tools=['artifact-metadata','project-counts'],
                                       reviewed_digest=prepared['review_digest'],allow_approve=True)
                except sdk.ExtensionError:return None
        with ThreadPoolExecutor(max_workers=6) as pool:out=list(pool.map(attempt,range(6)))
        winners=[x for x in out if x];self.assertEqual(1,len(winners));self.assertEqual(1,winners[0]['revision'])
        verified=audit_ledger.verify(self.conn,self.scope_arg);page=audit_ledger.export_page(self.conn,self.scope_arg,anchor=verified['anchor'])
        self.assertEqual(1,len(page['events']))

    def test_audit_failure_rolls_back_approval_and_revocation(self):
        review=self.review()
        with mock.patch.object(audit_ledger,'append_in_transaction',side_effect=ValueError('fixture')):
            with self.assertRaises(ValueError):self.approve(review=review)
        self.assertEqual([],sdk.list_reviews(self.conn,self.one,self.scope)['reviews'])
        self.assertEqual(0,self.conn.execute("SELECT count(*) FROM sqlite_master WHERE name LIKE 'extension_sdk_%'").fetchone()[0])
        record=self.approve(review=review)
        with mock.patch.object(audit_ledger,'append_in_transaction',side_effect=ValueError('fixture')):
            with self.assertRaises(ValueError):sdk.revoke(self.conn,self.one,self.scope,self.manifest['id'],expected_revision=1,allow_revoke=True)
        self.assertEqual(record,sdk.status(self.conn,self.one,self.scope,self.manifest['id']))

    def test_fresh_db_restore_scope_fence_and_idempotent_quarantine(self):
        review=self.approve();copydb=self.root/'copy.db'
        with contextlib.closing(sqlite3.connect(str(copydb))) as out:self.conn.backup(out)
        with contextlib.closing(core.connect(str(copydb))) as copied:
            self.assertEqual('stale_store',sdk.status(copied,self.one,self.scope,self.manifest['id'])['state'])
            with self.assertRaises(sdk.ExtensionError):sdk.validate_invocation(copied,self.one,self.scope,self.manifest,self.bundle,
                                            'project-counts',{'section':'tasks'},expected_revision=1)
            copied.execute('BEGIN IMMEDIATE');self.assertEqual(1,sdk.quarantine_after_restore_in_transaction(copied));copied.commit()
            copied.execute('BEGIN IMMEDIATE');self.assertEqual(0,sdk.quarantine_after_restore_in_transaction(copied));copied.commit()
            row=sdk.status(copied,self.one,self.scope,self.manifest['id'])
            self.assertEqual(('revoked',2),(row['state'],row['revision']))
            self.assertEqual(1,copied.execute('SELECT count(*) FROM extension_sdk_versions').fetchone()[0])
            # Corrupt marker value fails closed, not a successful no-op.
            with copied:copied.execute("UPDATE meta SET value='unknown' WHERE key='extension-sdk/1'")
            copied.execute('BEGIN IMMEDIATE')
            with self.assertRaises(sdk.ExtensionError):sdk.quarantine_after_restore_in_transaction(copied)
            copied.rollback()
        self.assertEqual(review,sdk.status(self.conn,self.one,self.scope,self.manifest['id']))


if __name__=='__main__':unittest.main()
