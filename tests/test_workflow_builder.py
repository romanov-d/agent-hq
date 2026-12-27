"""Actual local extension/community metadata lifecycle + inert DAG. No execution."""
import contextlib
import copy
import hashlib
import json
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path

from agenthq import community_registry as community, core, extension_sdk as sdk, workflow_builder as w


def fixture(root):
    root=Path(root).resolve();db=root/'workspace.sqlite';conn=core.connect(str(db))
    pid=conn.execute('INSERT INTO projects(slug,name) VALUES(?,?)',('workflow-fixture','Workflow fixture')).lastrowid
    other=conn.execute('INSERT INTO projects(slug,name) VALUES(?,?)',('empty-fixture','Empty fixture')).lastrowid;conn.commit()
    token=conn.execute('SELECT scope_token FROM projects WHERE id=?',(pid,)).fetchone()[0]
    other_token=conn.execute('SELECT scope_token FROM projects WHERE id=?',(other,)).fetchone()[0]
    return conn,db,pid,token,other,other_token


def extension_fixture(conn,root,pid,token,*,selected=None):
    root=Path(root);bundle=root/'extension';bundle.mkdir();(bundle/'src').mkdir();(bundle/'dist').mkdir()
    marker=root/'must-not-execute';source=bundle/'src'/'implementation.py';source.write_text('from pathlib import Path\nPath(%r).write_text("unexpected execution")\n'%str(marker))
    artifact=bundle/'dist'/'descriptor.json';artifact.write_text('{"fixture":"typed metadata only"}')
    def files(path,group):
        raw=path.read_bytes();items=[dict(path=path.relative_to(bundle).as_posix(),bytes=len(raw),sha256=hashlib.sha256(raw).hexdigest())]
        return dict(files=items,sha256=sdk.inventory_digest(items,group))
    contracts=sdk.tool_contracts();manifest=dict(schema=sdk.SCHEMA,publisher='example',name='review-tools',id='example/review-tools',version='1.0.0',license='MIT',
        provenance=dict(source_url='https://example.invalid/review-tools',revision='a'*40),compatibility=dict(min_sdk='1.0.0',max_sdk='1.0.0'),
        source=files(source,'source'),artifacts=files(artifact,'artifacts'),permissions=['artifact:read','metadata:read'],
        tools=[dict(name='artifact-metadata',operation='artifact.inspect',**contracts['artifact.inspect']),dict(name='project-counts',operation='project.counts',**contracts['project.counts'])])
    selected=selected or ['artifact-metadata','project-counts'];review=sdk.prepare_review(conn,pid,token,manifest,bundle,selected_tools=selected)
    record=sdk.approve(conn,pid,token,manifest,bundle,selected_tools=selected,reviewed_digest=review['review_digest'],allow_approve=True)
    return record,manifest,bundle,marker


def community_fixture(conn,root,pid,token,*,name='review-notes',caps=None,active=True):
    path=Path(root)/name;path.mkdir();contents={'LICENSE':'MIT fixture text\n','SKILL.md':f'---\nname: {name}\ndescription: Review fixture evidence.\nlicense: MIT\n---\nUntrusted fixture notes only.\n'}
    for key,text in contents.items():(path/key).write_text(text)
    files=[{'path':key,'bytes':len(text.encode()),'sha256':hashlib.sha256(text.encode()).hexdigest()} for key,text in sorted(contents.items())]
    manifest={'schema':community.SCHEMA,'id':'fixture-publisher/'+name,'publisher':'fixture-publisher','name':name,'kind':'skill','version':'1.0.0','license':'MIT',
             'provenance':{'source_url':'https://example.invalid/fixture/community','revision':'a'*40},'compatibility':{'min_hq':'0.0.0','max_hq_exclusive':'100.0.0'},
             'capabilities':['metadata:read'] if caps is None else caps,'files':files}
    manifest['manifest_digest']=community.manifest_digest(manifest);(path/'manifest.json').write_text(json.dumps(manifest))
    staged=community.stage_package(conn,pid,token,path,expected_digest=manifest['manifest_digest'],approve=True)
    if not active:return staged
    reviewed=community.review_package(conn,pid,token,staged['ref'],staged['version'],expected_digest=staged['manifest_digest'],expected_revision=staged['revision'],reviewer='fixture-owner',approve=True)
    return community.activate_package(conn,pid,token,reviewed['ref'],reviewed['version'],expected_digest=reviewed['manifest_digest'],expected_revision=reviewed['revision'],expected_head_revision=reviewed['head_revision'],approve=True)


class WorkflowBuilderTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='agenthq-workflow-builder-');self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name).resolve()
        self.conn,self.db,self.pid,self.token,self.other,self.other_token=fixture(self.root);self.addCleanup(self.conn.close)
        self.draft=w.native_templates()[0]

    def market(self): return w.marketplace(self.conn,self.pid,self.token)
    def review(self,doc=None):return w.review_workflow(self.conn,self.pid,self.token,doc or self.draft)
    def approve(self,doc=None,review=None,**kw):
        doc=doc or self.draft;review=review or self.review(doc);opts=dict(reviewed_digest=review['review_digest'],expected_revision=review['expected_revision'],allow_owner=True);opts.update(kw)
        return w.approve_workflow(self.conn,self.pid,self.token,doc,**opts)

    def test_empty_market_real_no_migration_and_native_dag(self):
        data=self.market();self.assertEqual(data['extensions'],[]);self.assertEqual(data['community'],[]);self.assertFalse(data['execution_authorized'])
        self.assertEqual(len(data['native_templates']),2);plan=self.review();self.assertEqual(plan['topological_order'],['inspect','review','handoff'])
        self.assertEqual(plan['declared_capabilities'],['metadata:read']);self.assertFalse(plan['saved']);self.assertFalse(plan['executed'])
        self.assertIsNone(self.conn.execute('SELECT 1 FROM meta WHERE key=?',(w.MARKER,)).fetchone())
        reverse=copy.deepcopy(self.draft);reverse['nodes'].reverse();reverse['edges'].reverse()
        self.assertEqual(self.review(reverse)['review_digest'],plan['review_digest'])

    def test_invalid_graph_and_capability_shapes(self):
        variants=[lambda d:d.update(schema='other'),lambda d:d.update(script='echo unsafe'),lambda d:d['nodes'][0].update(kind='shell.exec'),
            lambda d:d['nodes'][0].update(params={'command':'anything'}),lambda d:d['nodes'][0].update(capabilities=['network:use']),
            lambda d:d['nodes'][0].update(label='<script>'),lambda d:d['nodes'].append(copy.deepcopy(d['nodes'][0])),
            lambda d:d['edges'].append({'from':'missing','to':'review'}),lambda d:d['edges'].append({'from':'review','to':'review'}),
            lambda d:d['edges'].append({'from':'handoff','to':'inspect'}),lambda d:d['edges'].append(copy.deepcopy(d['edges'][0])),
            lambda d:d['nodes'].append({'id':'bad','kind':'artifact.inspect','label':'Artifact','params':{'sha256':'bad'},'capabilities':['artifact:read']})]
        for fn in variants:
            bad=copy.deepcopy(self.draft);fn(bad)
            with self.assertRaises(w.WorkflowError):w.validate_workflow(bad)
        for raw in (b'{"schema":"a","schema":"b"}',b'{"x":NaN}',b'{"x":1.0}',b'x'*(w.MAX_JSON+1)):
            with self.assertRaises(w.WorkflowError):w.validate_workflow(raw)
        self.assertTrue(w.validate_workflow(self.draft)['workflow']['nodes'])

    def test_actual_market_metadata_and_revoked_extension_pin(self):
        extension,manifest,bundle,marker=extension_fixture(self.conn,self.root,self.pid,self.token)
        package=community_fixture(self.conn,self.root,self.pid,self.token)
        blocked=community_fixture(self.conn,self.root,self.pid,self.token,name='unsafe-capability',caps=['fixture:write'])
        staged=community_fixture(self.conn,self.root,self.pid,self.token,name='staged-fixture',active=False)
        data=self.market();self.assertEqual(len(data['extensions']),1);self.assertEqual(len(data['community']),3)
        ext=data['extensions'][0];self.assertTrue(ext['eligible']);self.assertFalse(ext['bundle_verified_now']);self.assertFalse(ext['publisher_verified'])
        good=next(x for x in data['community'] if x['id']==package['ref']);self.assertTrue(good['eligible']);self.assertTrue(good['integrity_verified'])
        self.assertFalse(next(x for x in data['community'] if x['id']==blocked['ref'])['eligible'])
        self.assertFalse(next(x for x in data['community'] if x['id']==staged['ref'])['eligible'])
        self.assertNotIn(str(bundle),json.dumps(data));self.assertNotIn('Untrusted fixture notes',json.dumps(data));self.assertFalse(marker.exists())
        self.assertEqual(w.marketplace(self.conn,self.other,self.other_token)['extensions'],[])
        self.draft['packages']=[ext['pin'],good['pin']];plan=self.review();record=self.approve(review=plan)
        self.assertEqual(record['state'],'reviewed');self.assertEqual(w.status(self.conn,self.pid,self.token,self.draft['name'])['state'],'reviewed')
        sdk.revoke(self.conn,self.pid,self.token,extension['extension_id'],expected_revision=extension['revision'],allow_revoke=True)
        self.assertEqual(w.status(self.conn,self.pid,self.token,self.draft['name'])['state'],'stale-dependency-or-review')
        with self.assertRaisesRegex(w.WorkflowError,'workflow_package_reference_changed'):self.review()
        self.assertFalse(marker.exists())

    def test_extension_permissions_change_invalidates_exact_revision(self):
        ext,manifest,bundle,marker=extension_fixture(self.conn,self.root,self.pid,self.token)
        self.draft['packages']=[self.market()['extensions'][0]['pin']];old=self.review()
        plan=sdk.prepare_review(self.conn,self.pid,self.token,manifest,bundle,selected_tools=['project-counts'])
        updated=sdk.approve(self.conn,self.pid,self.token,manifest,bundle,selected_tools=['project-counts'],reviewed_digest=plan['review_digest'],allow_approve=True)
        self.assertEqual(updated['revision'],ext['revision']+1)
        with self.assertRaisesRegex(w.WorkflowError,'workflow_package_reference_changed'):self.approve(review=old)
        current=self.market()['extensions'][0]['pin'];self.assertEqual(current['capabilities'],['metadata:read'])
        self.draft['packages']=[current];self.assertEqual(self.approve()['state'],'reviewed');self.assertFalse(marker.exists())

    def test_community_deactivation_revocation_and_pin_tamper(self):
        pkg=community_fixture(self.conn,self.root,self.pid,self.token);pin=self.market()['community'][0]['pin'];self.draft['packages']=[pin]
        bad=copy.deepcopy(self.draft);bad['packages'][0]['manifest_digest']='b'*64
        with self.assertRaisesRegex(w.WorkflowError,'workflow_package_reference_changed'):self.review(bad)
        self.approve()
        community.deactivate_package(self.conn,self.pid,self.token,pkg['ref'],expected_digest=pkg['manifest_digest'],expected_head_revision=pkg['head_revision'],approve=True)
        self.assertFalse(self.market()['community'][0]['eligible']);self.assertEqual(w.status(self.conn,self.pid,self.token,self.draft['name'])['state'],'stale-dependency-or-review')
        with self.assertRaisesRegex(w.WorkflowError,'workflow_package_reference_changed'):self.review()
        revoked=community.revoke_package(self.conn,self.pid,self.token,pkg['ref'],pkg['version'],expected_digest=pkg['manifest_digest'],expected_revision=pkg['revision'],reason='synthetic revoke',approve=True)
        self.assertEqual(revoked['state'],'revoked');self.assertFalse(self.market()['community'][0]['eligible'])

    def test_owner_revision_cas_and_scope_copy_restore(self):
        plan=self.review()
        with self.assertRaisesRegex(w.WorkflowError,'explicit_workflow_owner_review_required'):self.approve(review=plan,allow_owner=False)
        changed=copy.deepcopy(self.draft);changed['nodes'][0]['label']='Changed step'
        with self.assertRaisesRegex(w.WorkflowError,'workflow_review_changed'):self.approve(doc=changed,review=plan)
        with self.assertRaises(w.WorkflowError):w.review_workflow(self.conn,self.other,self.token,self.draft)
        record=self.approve(review=plan);self.assertEqual(record['revision'],1)
        with self.assertRaisesRegex(w.WorkflowError,'workflow_review_changed'):self.approve(review=plan)
        copy_path=self.root/'copy.sqlite';
        with contextlib.closing(sqlite3.connect(str(copy_path))) as dst:self.conn.backup(dst)
        with contextlib.closing(core.connect(str(copy_path))) as copied:
            self.assertEqual(w.status(copied,self.pid,self.token,self.draft['name'])['state'],'stale-store')
            copied.execute('BEGIN IMMEDIATE');self.assertEqual(w.quarantine_after_restore_in_transaction(copied),1);copied.commit()
            self.assertEqual(w.status(copied,self.pid,self.token,self.draft['name'])['state'],'revoked')
        self.assertEqual(w.status(self.conn,self.pid,self.token,self.draft['name'])['state'],'reviewed')
        revoked=w.revoke_workflow(self.conn,self.pid,self.token,self.draft['name'],expected_revision=1,allow_owner=True);self.assertEqual(revoked['revision'],2)
        self.assertEqual(w.status(self.conn,self.pid,self.token,self.draft['name'])['state'],'revoked')
        self.assertEqual(self.approve()['revision'],3)
        self.conn.execute('UPDATE projects SET path=? WHERE id=?',(str(self.root/'new'),self.pid));self.conn.commit()
        with self.assertRaises(w.WorkflowError):self.review()

    def test_concurrent_review_cas_one_acceptance(self):
        review=self.review();barrier=threading.Barrier(2);results=[]
        def run():
            with contextlib.closing(core.connect(str(self.db))) as conn:
                barrier.wait(timeout=5)
                try:results.append(w.approve_workflow(conn,self.pid,self.token,self.draft,reviewed_digest=review['review_digest'],expected_revision=0,allow_owner=True)['state'])
                except w.WorkflowError as exc:results.append(str(exc))
        threads=[threading.Thread(target=run) for _ in range(2)]
        for thread in threads:thread.start()
        for thread in threads:thread.join(10)
        self.assertEqual(sorted(results),['reviewed','workflow_review_changed'])


if __name__=='__main__':unittest.main()
