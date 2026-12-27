"""Synthetic local Git artifact fixtures; no network, code execution or user data."""
import contextlib
import json
import os
import sqlite3
import struct
import subprocess
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock

from agenthq import artifact_workbench as a, core, proof


def png_fixture():
    def chunk(kind,data): return struct.pack('>I',len(data))+kind+data+struct.pack('>I',zlib.crc32(kind+data)&0xffffffff)
    return b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',2,1,8,2,0,0,0))+chunk(b'IDAT',zlib.compress(b'\x00\xff\x00\x00\x00\xff\x00'))+chunk(b'IEND',b'')


class RepoFixture(unittest.TestCase):
    def setUp(self):
        if proof._GIT is None: self.skipTest('local Git required')
        self.temp=tempfile.TemporaryDirectory(prefix='agenthq-artifact-test-'); self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve(); self.repo=self.root/'repo'; self.repo.mkdir()
        self.db=self.root/'workspace.sqlite'; self.conn=core.connect(str(self.db)); self.addCleanup(self.conn.close)
        self.git('init','-q')
        self.pid=self.conn.execute('INSERT INTO projects(slug,name,path) VALUES(?,?,?)',('fixture','Fixture',str(self.repo))).lastrowid
        self.other=self.conn.execute('INSERT INTO projects(slug,name) VALUES(?,?)',('other','Other')).lastrowid
        self.conn.commit()
        self.scope=self.conn.execute('SELECT scope_token FROM projects WHERE id=?',(self.pid,)).fetchone()[0]
        self.other_scope=self.conn.execute('SELECT scope_token FROM projects WHERE id=?',(self.other,)).fetchone()[0]

    def git(self,*args):
        cp=subprocess.run([proof._GIT,'-c','user.name=Fixture','-c','user.email=fixture@example.invalid',*args],cwd=str(self.repo),
                          env=proof._env(str(self.root)),stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=10)
        self.assertEqual(cp.returncode,0,cp.stderr.decode('utf-8','replace')); return cp.stdout

    def write(self,path,value):
        p=self.repo/path; p.parent.mkdir(parents=True,exist_ok=True)
        if isinstance(value,bytes): p.write_bytes(value)
        else: p.write_text(value,encoding='utf-8')
        return p

    def commit(self):
        self.git('add','--all'); self.git('commit','-qm','synthetic checkpoint')
        return self.git('rev-parse','HEAD').decode().strip()


class ArtifactTests(RepoFixture):
    def setUp(self):
        super().setUp()
        self.markdown='# Fixture docs\n\nHello [external](https://example.invalid/a) ![photo](https://example.invalid/image.png)\n\n- One\n\n```python\nprint("<script> is code")\n```\n\n```mermaid\nflowchart LR\nA[Start] --> B[End]\n```\n'
        self.write('docs/readme.md',self.markdown)
        self.write('docs/flow.mmd','flowchart TD\nA[Start] -->|next| B{Choice}\nB -.-> C(End)\n')
        self.write('docs/canvas.excalidraw',json.dumps({'type':'excalidraw','version':2,'files':{},'elements':[
            {'id':'shape1','type':'rectangle','x':0,'y':20,'width':100,'height':80,'strokeColor':'#123456'},
            {'id':'label1','type':'text','x':10,'y':30,'width':80,'height':20,'text':'Safe label','fontSize':18},
            {'id':'arrow1','type':'arrow','x':0,'y':0,'width':100,'height':20,'points':[[0,0],[100,20]]}]}))
        self.write('assets/photo.png',png_fixture())
        self.write('assets/unsafe.svg','<svg><script>alert(1)</script></svg>')
        self.write('docs/unsafe.md','# Unsafe\n<script src="http://example.invalid/ex.js"></script>\n')
        self.write('docs/bad.mmd','flowchart TD\nA --> B\nclick A "https://example.invalid"\n')
        self.write('docs/bad.excalidraw',json.dumps({'type':'excalidraw','elements':[],'files':{'x':{'dataURL':'data:image/png;base64,abc'}}}))
        self.write('docs/large.md',b'x'*(a.TEXT_LIMIT+1))
        self.write('docs/.env.md','synthetic excluded')
        self.write('docs/invalid.md',b'\xff\xfe')
        outside=self.root/'outside.txt'; outside.write_text('synthetic outside')
        (self.repo/'docs'/'link.md').symlink_to(outside)
        self.sha=self.commit()

    def preview(self,path,sha=None): return a.preview_artifact(self.conn,self.pid,self.scope,sha or self.sha,path)

    def test_exact_commit_list_and_inert_markdown(self):
        result=a.list_artifacts(self.conn,self.pid,self.scope,self.sha)
        paths={r['path'] for r in result['artifacts']}
        self.assertIn('docs/readme.md',paths); self.assertIn('docs/flow.mmd',paths); self.assertIn('assets/photo.png',paths)
        self.assertNotIn('assets/unsafe.svg',paths); self.assertNotIn('docs/.env.md',paths); self.assertNotIn('docs/link.md',paths)
        self.assertGreaterEqual(result['unsafe_count'],2); self.assertFalse(result['stale'])
        data=self.preview('docs/readme.md'); blocks=data['preview']['blocks']
        self.assertEqual(data['preview']['format'],'markdown-blocks'); self.assertEqual(blocks[0],{'type':'heading','level':1,'text':'Fixture docs'})
        exported=json.dumps(data); self.assertNotIn('https://example.invalid',exported); self.assertIn('[Link: external]',exported)
        self.assertIn('[Image: photo]',exported); self.assertIn('print(',exported)
        self.assertTrue(any(x['type']=='diagram' and x['graph']['nodes'][0]['label']=='Start' for x in blocks))
        self.assertEqual(data['sha256'],a._hash(self.markdown.encode())); self.assertEqual(data['commit'],self.sha)
        self.assertEqual(a.list_artifacts(self.conn,self.pid,self.scope,self.sha,limit=1)['omitted_count'],len(paths)-1)

    def test_mermaid_canvas_and_real_png(self):
        graph=self.preview('docs/flow.mmd')['preview']
        self.assertEqual(graph['direction'],'TD'); self.assertEqual(len(graph['nodes']),3); self.assertEqual(graph['edges'][0]['label'],'next')
        self.assertEqual(graph['nodes'][1]['shape'],'diamond')
        shape=self.preview('docs/canvas.excalidraw')['preview']; self.assertEqual(shape['format'],'excalidraw-shapes')
        self.assertEqual(shape['elements'][1]['text'],'Safe label'); self.assertEqual(shape['elements'][2]['points'],[[0,0],[100,20]])
        image=self.preview('assets/photo.png')['preview']; self.assertEqual((image['media_type'],image['width'],image['height']),('PNG',2,1))
        self.assertFalse(image['raw_image_returned']); self.assertEqual(image['validation'],'bounded-header-only')
        self.assertNotIn('data:image',json.dumps(image))

    def test_invalid_paths_content_unsafe_formats_and_limits(self):
        for path in ('../outside.txt','/etc/passwd','docs/../docs/readme.md','docs/link.md','docs/.env.md','assets/unsafe.svg',
                     'docs/missing.md','docs/large.md','docs/invalid.md','docs/unsafe.md','docs/bad.mmd','docs/bad.excalidraw'):
            with self.subTest(path=path):
                with self.assertRaises(a.ArtifactError): self.preview(path)
        for v in ('flowchart TD\n%%{init:{\"theme\":\"dark\"}}%%\nA --> B','flowchart TD\nA[https://example.invalid] --> B',
                  'flowchart TD\nA --> B\nclassDef bad fill:red','sequenceDiagram\nA->>B: hi'):
            with self.assertRaises(a.ArtifactError): a._mermaid(v)
        with self.assertRaises(a.ArtifactError): a._excalidraw('{"type":"excalidraw","type":"excalidraw","elements":[]}')
        with self.assertRaises(a.ArtifactError): a._excalidraw('{"type":"excalidraw","elements":[{"id":"a","type":"rectangle","x":NaN}]}')
        with self.assertRaises(a.ArtifactError): a._image(b'not an image','a.png')
        with self.assertRaises(a.ArtifactError): a.preview_artifact(self.conn,self.other,self.scope,self.sha,'docs/readme.md')
        with self.assertRaises(a.ArtifactError): self.preview('docs/readme.md','HEAD')

    def test_historical_preview_ignores_dirty_worktree(self):
        self.write('docs/readme.md','UNCOMMITTED')
        self.assertEqual(self.preview('docs/readme.md')['sha256'],a._hash(self.markdown.encode()))
        sha2=self.commit(); result=self.preview('docs/readme.md')
        self.assertTrue(result['stale']); self.assertEqual(result['head_commit'],sha2)
        self.assertEqual(self.preview('docs/readme.md',sha2)['preview']['blocks'][0]['text'],'UNCOMMITTED')
        self.conn.execute('UPDATE projects SET path=? WHERE id=?',(str(self.root),self.pid)); self.conn.commit()
        with self.assertRaises(a.ArtifactError): self.preview('docs/readme.md')

    def test_review_and_explicit_apply_exact_file_only(self):
        path='docs/readme.md'; proposed='# Revised\n\nNew note.\n'; original=(self.repo/path).read_bytes()
        review=a.review_edit(self.conn,self.pid,self.scope,self.sha,path,proposed)
        self.assertFalse(review['written']); self.assertIn('+New note.',review['diff']); self.assertEqual((self.repo/path).read_bytes(),original)
        with self.assertRaisesRegex(a.ArtifactError,'Explicit owner approval'):
            a.apply_edit(self.conn,self.pid,self.scope,self.sha,path,proposed,reviewed_digest=review['review_digest'])
        with self.assertRaisesRegex(a.ArtifactError,'Artifact review changed'):
            a.apply_edit(self.conn,self.pid,self.scope,self.sha,path,proposed+'changed',reviewed_digest=review['review_digest'],allow_owner=True)
        index=(self.repo/'.git'/'index').read_bytes(); head=self.git('rev-parse','HEAD')
        outcome=a.apply_edit(self.conn,self.pid,self.scope,self.sha,path,proposed,reviewed_digest=review['review_digest'],allow_owner=True)
        self.assertTrue(outcome['written']); self.assertFalse(outcome['committed']); self.assertEqual((self.repo/path).read_text(),proposed)
        self.assertEqual((self.repo/'.git'/'index').read_bytes(),index); self.assertEqual(self.git('rev-parse','HEAD'),head)
        self.assertEqual(list((self.repo/'docs').glob('.agenthq-edit-*')),[])
        with self.assertRaisesRegex(a.ArtifactError,'unchanged working artifact'):
            a.apply_edit(self.conn,self.pid,self.scope,self.sha,path,proposed,reviewed_digest=review['review_digest'],allow_owner=True)

    def test_edit_stale_index_symlink_and_workspace_copy_denied(self):
        path='docs/readme.md'; proposed='# Revised'; review=a.review_edit(self.conn,self.pid,self.scope,self.sha,path,proposed)
        self.assertIn('No newline at end of file',review['diff'])
        copy=self.root/'copy.sqlite';
        with contextlib.closing(sqlite3.connect(str(copy))) as dst: self.conn.backup(dst)
        with contextlib.closing(core.connect(str(copy))) as conn:
            with self.assertRaisesRegex(a.ArtifactError,'Artifact review changed'):
                a.apply_edit(conn,self.pid,self.scope,self.sha,path,proposed,reviewed_digest=review['review_digest'],allow_owner=True)
        self.write(path,'staged'); self.git('add','--',path); self.write(path,self.markdown)
        with self.assertRaisesRegex(a.ArtifactError,'unchanged tracked index'):
            a.apply_edit(self.conn,self.pid,self.scope,self.sha,path,proposed,reviewed_digest=review['review_digest'],allow_owner=True)
        self.git('reset','--',path)
        target=self.repo/path; target.unlink(); target.symlink_to(self.root/'outside.txt')
        with self.assertRaisesRegex(a.ArtifactError,'unsafe'):
            a.apply_edit(self.conn,self.pid,self.scope,self.sha,path,proposed,reviewed_digest=review['review_digest'],allow_owner=True)
        self.assertEqual((self.root/'outside.txt').read_text(),'synthetic outside')

    def test_unsafe_git_redirect_and_include_fail_before_git(self):
        config=self.repo/'.git'/'config'; original=config.read_bytes(); config.write_bytes(original+b'\n[include]\n path=/tmp/outside\n')
        with mock.patch.object(a,'_git',side_effect=AssertionError('Git never called')):
            with self.assertRaises(a.ArtifactError): self.preview('docs/readme.md')
        config.write_bytes(original)
        alternate=self.repo/'.git'/'objects'/'info'/'alternates'; alternate.write_text('/tmp/outside-object-store\n')
        with mock.patch.object(a,'_git',side_effect=AssertionError('Git never called')):
            with self.assertRaises(a.ArtifactError): self.preview('docs/readme.md')
        alternate.unlink()
        dotgit=self.repo/'.git'; actual=self.root/'actual-git'; dotgit.rename(actual); dotgit.write_text('gitdir: '+str(actual)+'\n')
        with mock.patch.object(a,'_git',side_effect=AssertionError('Git never called')):
            with self.assertRaises(a.ArtifactError): self.preview('docs/readme.md')

    def test_edit_rejects_unsafe_proposed_content_and_image_write(self):
        for path,value in [('docs/readme.md','<iframe>evil</iframe>'),('docs/flow.mmd','flowchart TD\nclick A "bad"'),
                           ('assets/photo.png','x'),('docs/unsafe.md','# fixed')]:
            with self.assertRaises(a.ArtifactError): a.review_edit(self.conn,self.pid,self.scope,self.sha,path,value)


if __name__=='__main__': unittest.main()
