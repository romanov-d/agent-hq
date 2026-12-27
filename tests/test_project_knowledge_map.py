"""Evidence and coverage from synthetic exact Git source; no execution."""
import json
import unittest
from unittest import mock

from agenthq import artifact_workbench as a, project_knowledge_map as k
from test_artifact_workbench import RepoFixture


class KnowledgeMapTests(RepoFixture):
    def setUp(self):
        super().setUp()
        self.write('package.json',json.dumps({'dependencies':{'express':'1.0','@fixture/a':'2'},'devDependencies':{'typescript':'5'},'scripts':{'start':'never execute'}}))
        self.write('app/__init__.py','')
        self.write('app/main.py','from . import util\nimport app.worker\nimport external_missing\n')
        self.write('app/util.py','def f():\n    return 1\n')
        self.write('app/worker.py','import app.util\n')
        self.write('src/main.ts','import {value} from "./value";\nexport {other} from "./unknown";\n')
        self.write('src/value.ts','export const value = 2;\n')
        self.write('docs/architecture.mmd','flowchart LR\nAPI[API] --> DB[Database]\n')
        self.write('docs/readme.md','# Docs\n')
        self.write('bad.py','def invalid syntax')
        self.write('large.py','x'* (k.MAX_SOURCE_BYTES+1))
        self.write('.env.md','secret not inspected')
        self.sha=self.commit()

    def build(self,**kw): return k.build_map(self.conn,self.pid,self.scope,self.sha,**kw)

    def test_recorded_and_inferred_evidence_revision_and_no_runtime_claim(self):
        m=self.build(); self.assertEqual(m['commit'],self.sha);self.assertFalse(m['stale']);self.assertFalse(m['coverage']['runtime_verified'])
        byid={n['id']:n for n in m['nodes']}
        for e in m['edges']:
            self.assertIn(e['source'],byid);self.assertIn(e['target'],byid)
            self.assertIn(e['confidence'],('recorded','inferred'));self.assertEqual(e['evidence']['commit'],self.sha)
            blob=self.git('rev-parse',self.sha+':'+e['evidence']['path']).decode().strip()
            self.assertEqual(e['evidence']['blob_oid'],blob)
        imported=[e for e in m['edges'] if e['source']=='file:app/main.py' and e['target']=='file:app/util.py']
        self.assertEqual(imported[0]['confidence'],'recorded');self.assertEqual(imported[0]['evidence']['line'],1)
        js=[e for e in m['edges'] if e['source']=='file:src/main.ts' and e['target']=='file:src/value.ts']
        self.assertEqual(js[0]['confidence'],'inferred');self.assertEqual(js[0]['evidence']['method'],'js-lexical-candidate-not-parser-verified')
        dep=[e for e in m['edges'] if e['target']=='package:express'];self.assertEqual(dep[0]['confidence'],'recorded')
        diagram=[e for e in m['edges'] if e['source']=='diagram:docs/architecture.mmd#API' and e['target']=='diagram:docs/architecture.mmd#DB']
        self.assertEqual(diagram[0]['confidence'],'recorded');self.assertIn('not-runtime',diagram[0]['evidence']['method'])
        self.assertGreaterEqual(m['coverage']['unresolved_candidates'],2)
        missing={x['path'] for x in m['coverage']['missing']};self.assertIn('bad.py',missing);self.assertIn('large.py',missing)
        self.assertNotIn('never execute',json.dumps(m));self.assertNotIn('secret not inspected',json.dumps(m))

    def test_selection_bounds_and_staleness(self):
        m=self.build(paths=['app/main.py'],limit=1);self.assertEqual(m['coverage']['selected_sources'],1);self.assertGreater(m['coverage']['not_selected'],0)
        self.assertTrue(any(n['id']=='file:app/util.py' and n['coverage']=='source-not-inspected' for n in m['nodes']))
        for paths in (['../bad.py'],['.env.md'],['missing.py'],['app/main.py','app/main.py'],['app/main.py','app/util.py']):
            with self.assertRaises(a.ArtifactError): self.build(paths=paths,limit=1)
        self.write('app/main.py','UNCOMMITTED');m=self.build(paths=['app/main.py'])
        self.assertTrue(any(e['target']=='file:app/util.py' for e in m['edges']))
        next_sha=self.commit();m=self.build(paths=['app/main.py']);self.assertTrue(m['stale']);self.assertEqual(m['head_commit'],next_sha)
        with self.assertRaises(a.ArtifactError): k.build_map(self.conn,self.other,self.scope,self.sha)

    def test_dependency_node_caps_preserve_selected_sources(self):
        self.write('package.json',json.dumps({'dependencies':{'pkg'+str(i):'1.0' for i in range(250)}}));self.sha=self.commit()
        m=self.build(paths=['package.json','app/main.py','app/util.py'])
        self.assertLessEqual(len(m['nodes']),k.MAX_NODES);self.assertLessEqual(len(m['edges']),k.MAX_EDGES)
        self.assertGreater(m['coverage']['omitted_edges'],0);self.assertEqual(m['coverage']['inspected_sources'],3)
        nodes={n['id']:n for n in m['nodes']};self.assertEqual(nodes['file:app/main.py']['coverage'],'source-inspected')


if __name__=='__main__': unittest.main()
