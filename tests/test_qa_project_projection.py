"""Current project QA: real disposable Git/SQLite, native checks and optional browser/scanners."""
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import threading
import unittest
from contextlib import closing

import test_proof as fixture
from agenthq import core, mission, proof, qa_cli, qa_receipts, review_packet, p3_ui, server
from agenthq.review_reports import canonical, digest

ROOT=Path(__file__).resolve().parents[1]
HTML='<!doctype html><html lang="en"><meta charset="utf-8"><title>QA fixture</title><link rel="stylesheet" href="style.css"><main><h1>Local QA fixture</h1><label for="field">Name</label><input id="field"><button>Go</button></main></html>'
GOOD='*{box-sizing:border-box}main{max-width:100%;padding:20px}input{min-height:44px;width:100%}button{min-height:44px}'
BAD='input{min-height:10px;width:1000px}button{min-height:10px}'


class ProjectProjection(unittest.TestCase):
    setUp=fixture.Proof.setUp
    git=fixture.Proof.git

    def test_linked_reports_require_reciprocal_registration(self):
        self.baseline()
        linked = self.root / 'linked'
        self.git(self.repo, 'worktree', 'add', '--detach', str(linked), self.base)
        p = core.register(self.conn, str(linked))
        args = dict(project_id=p['id'], project_token=p['scope_token'])
        for request in [dict(action='p3_flagship'), dict(action='p3_qa_reports', kind='crash')]:
            result = p3_ui.action(self.conn, {**args, **request})
            self.assertEqual(result['head'], self.base)
            if 'anti_slop' in result:
                self.assertEqual(result['anti_slop']['state'], 'empty')
        admin = Path((linked / '.git').read_text().strip()[len('gitdir: '):])
        (admin / 'gitdir').write_text(str(self.repo / '.git') + '\n')
        with self.assertRaisesRegex(ValueError, 'registration mismatch'):
            p3_ui.action(self.conn, dict(args, action='p3_flagship'))

    def baseline(self):
        (self.repo/'ui').mkdir();(self.repo/'tests').mkdir()
        (self.repo/'ui/index.html').write_text(HTML);(self.repo/'ui/style.css').write_text(GOOD)
        (self.repo/'value.json').write_text('{"value":1}')
        (self.repo/'requirements.txt').write_text('packaging==24.2\n');(self.repo/'smoke.py').write_text('print("producer smoke ok")\n')
        (self.repo/'tests/test_contract.py').write_text('import json,unittest\nfrom pathlib import Path\nclass Test(unittest.TestCase):\n def test_value(self): self.assertEqual(json.loads(Path("value.json").read_text())["value"],1)\n')
        self.git(self.repo,'add','.');self.git(self.repo,'commit','-qm','trusted baseline')
        self.base=self.git(self.repo,'rev-parse','HEAD');mission.pin_base(self.conn,self.mid,self.base)
        self.consumer=self.root/'consumer';self.consumer.mkdir();self.git(self.consumer,'init','-q')
        self.git(self.consumer,'config','user.name','Fixture');self.git(self.consumer,'config','user.email','fixture@localhost')
        (self.consumer/'adapter.py').write_text('import json,sys\nfrom pathlib import Path\njson.load(sys.stdin)\nprint((Path(sys.argv[1])/"value.json").read_text())\n')
        self.git(self.consumer,'add','.');self.git(self.consumer,'commit','-qm','consumer baseline')
        self.consumer_sha=self.git(self.consumer,'rev-parse','HEAD')

    def attempt(self,red,tid=None):
        if tid is None:
            tid=mission.add_task(self.conn,self.mid,'Local contract regression',checks=[{"argv":fixture.PYUNIT,"timeout":15}])["id"]
        else:mission.requeue(self.conn,tid)
        job=mission.claim_next(self.conn,self.mid,'fixture',task_id=tid);aid=job['attempt_id'];branch='m%d-t%d-a%d'%(self.mid,tid,aid)
        tree=self.root/branch;self.git(self.repo,'worktree','add','-qb','agent-hq/'+branch,str(tree))
        (tree/'value.json').write_text('{"value":%d}'%(2 if red else 1));(tree/'ui/style.css').write_text(BAD if red else GOOD)
        (tree/'smoke.py').write_text('print("producer smoke ok")\n')
        self.git(tree,'add','.');self.git(tree,'commit','-qm','red defect' if red else 'repair')
        sha=self.git(tree,'rev-parse','HEAD')
        mission.checkpoint(self.conn,tid,job['lease_token'],sha,str(tree));mission.finish_attempt(self.conn,tid,job['lease_token'],'review')
        review_packet.declare(self.conn,aid,('crash',))
        native=proof.verify_task(self.conn,tid,allow_execute=True);self.assertEqual(native['status'],'failed' if red else 'verified')
        self.git(self.repo,'switch','--detach',sha)
        return dict(aid=aid,tid=tid,sha=sha,red=red)

    def collect(self,state,kind,additional=None,bind=False,name=None):
        manifest=dict(schema='agenthq.qa.%s/1'%({'browser':'browser-run'}.get(kind,kind)),base=self.base,head=state['sha'],**(additional or {}))
        stem=name or '%d-%s'%(state['aid'],kind);raw=canonical(manifest);file=self.root/(stem+'.json');file.write_bytes(raw)
        return qa_cli.collect(self.conn,state['aid'],kind,file,digest(raw),self.root/stem,allow_execute=True,bind=bind)

    def crash(self,state):
        # Smoke lives at both revisions; baseline receives it before the
        # mission is pinned, and candidates retain it unchanged.
        manifest=dict(schema=1,title='Synthetic compatibility regression',source='synthetic',
                      producer=dict(repo=str(self.repo),variants=dict(base=self.base,head=state['sha']),smoke='smoke.py'),
                      consumers=[dict(name='PRIVATE_SYNTHETIC_CONSUMER_MARKER',repo=str(self.consumer),variants=dict(base=self.consumer_sha),adapter='adapter.py',cases=[dict(id='stable',input={},expected={'value':1})])])
        return self.collect(state,'crash',dict(manifest=manifest))

    def browser(self,state,bind=False,name=None):
        browser=dict(schema='agenthq.qa.browser/1',entry='ui/index.html',files=['ui/index.html','ui/style.css'],matrix=[dict(browser='chromium',width=390,height=844,theme='light')])
        return self.collect(state,'browser',dict(browser=browser),bind=bind,name=name)

    def report(self,kind):
        p=self.project;return p3_ui.action(self.conn,dict(action='p3_qa_reports',project_id=p['id'],project_token=p['scope_token'],kind=kind))

    def test_exact_receipt_failed_then_repaired_then_reintroduced(self):
        self.baseline();states=[]
        for red in (True,False,True):
            state=self.attempt(red,states[0]['tid'] if len(states)==1 else None);states.append(state)
            cr=self.crash(state);expected='fail' if red else 'pass';self.assertEqual(cr['result']['status'],expected)
            report=self.report('crash');self.assertEqual(report['head'],state['sha'])
            self.assertEqual([x['status'] for x in report['current']],[expected]);self.assertEqual(report['current'][0]['receipt_sha256'],cr['receipt_sha256'])
            self.assertEqual(len(report['archive']),len(states)-1)
            self.assertFalse(report['release_authorized']);self.assertTrue(report['supplemental'])
            encoded=json.dumps(report);self.assertNotIn(str(self.root),encoded);self.assertNotIn(self.project['scope_token'],encoded);self.assertNotIn('PRIVATE_SYNTHETIC_CONSUMER_MARKER',encoded)
            self.assertEqual(report['current'][0]['source'],'synthetic');self.assertEqual(len(report['current'][0]['matrix']),2)
            self.assertEqual([x['status'] for x in report['current'][0]['matrix'] if x['producer_variant']=='head'],[expected])
            if os.environ.get('AGENTHQ_TEST_QA_BROWSER'):
                br=self.browser(state);self.assertEqual(br['result']['status'],expected,br)
                visual=self.report('browser');self.assertEqual([x['status'] for x in visual['current']],[expected]);self.assertEqual(len(visual['archive']),len(states)-1)
                self.assertEqual(visual['current'][0]['baseline'][0]['status'],'pass');self.assertEqual(visual['current'][0]['candidate'][0]['status'],expected)
                self.assertRegex(visual['current'][0]['candidate'][0]['screenshot_sha256'],r'^[a-f0-9]{64}$')
                with self.assertRaisesRegex(ValueError,'only native security/crash'):
                    self.browser(state,bind=True,name='denied-%d'%state['aid'])
                self.assertFalse((self.root/('denied-%d'%state['aid'])).exists())
            packet=review_packet.packet(self.conn,state['aid']);self.assertNotEqual(packet['verdict'],'pass')
            if not red and os.environ.get('AGENTHQ_TEST_QA_SCANNERS'):
                sc=self.collect(state,'security');sec=self.report('security')
                self.assertEqual(sec['current'][0]['receipt_sha256'],sc['receipt_sha256']);self.assertEqual(sec['current'][0]['coverage'],'incomplete');self.assertNotEqual(sec['current'][0]['status'],'pass')
                print('Security receipt',sec['current'][0]['status'],sec['current'][0]['coverage'],[(x['name'],x['status']) for x in sec['current'][0]['scanners']],flush=True)
            print('QA transition',expected,state['sha'],'attempt',state['aid'],'native proof','failed' if red else 'verified','compatibility',cr['result']['status'],'browser',br['result']['status'] if os.environ.get('AGENTHQ_TEST_QA_BROWSER') else 'not run',flush=True)
            if os.environ.get('AGENTHQ_TEST_QA_BROWSER_UI'):
                self.browser_ui(state,expected,len(states)-1,security=not red and bool(os.environ.get('AGENTHQ_TEST_QA_SCANNERS')))
        self.assertEqual(len({x['sha'] for x in states}),3)
        # Same exact old HEAD does not revive a superseded task receipt.
        self.git(self.repo,'switch','--detach',states[0]['sha']);r=self.report('crash')
        self.assertEqual(r['current'],[]);self.assertTrue(any(x['attempt']==states[0]['aid'] and x['reason']=='superseded' for x in r['archive']))

    def browser_ui(self,state,expected,archive,security=False):
        # Only the disposable SQLite and Git fixture are visible to the server.
        from unittest.mock import patch
        with patch.dict(os.environ,{'AGENTHQ_DB':str(self.root/'db')}):
            with server.ThreadingHTTPServer(('127.0.0.1',0),server.Handler) as http:
                thread=threading.Thread(target=http.serve_forever,daemon=True);thread.start()
                try:
                    subprocess.run(['node',str(ROOT/'tests/qa_project_projection_browser.cjs'),'http://127.0.0.1:%d'%http.server_port,state['sha'],expected,str(archive),str(int(security))],env=os.environ.copy(),check=True,timeout=90)
                finally:http.shutdown();thread.join()

    def test_v1_tamper_rebound_restore_and_foreign_receipts_not_current(self):
        self.baseline();state=self.attempt(True);r=self.crash(state);c=qa_receipts.context(self.conn,state['aid'])
        self.assertEqual(self.report('crash')['current'][0]['receipt_sha256'],r['receipt_sha256'])
        # A legacy receipt remains in its explicit review packet, not in
        # current project evidence; a corrupted receipt fails closed.
        legacy=dict(r);legacy.pop('registration');legacy.pop('receipt_sha256');legacy['schema']='agenthq.qa.receipt/1';legacy['receipt_sha256']=digest(canonical(legacy))
        corrupt=dict(r,result=dict(r['result'],status='pass'))
        with self.conn:
            self.conn.execute('INSERT INTO qa_receipts(attempt,record_json) VALUES(?,?)',(state['aid'],canonical(legacy).decode()))
            cid=self.conn.execute('INSERT INTO qa_receipts(attempt,record_json) VALUES(?,?)',(state['aid'],canonical(corrupt).decode())).lastrowid
        report=self.report('crash');self.assertEqual(len(report['current']),1);self.assertEqual((report['excluded_unbound'],report['excluded_invalid']),(1,1))
        with self.conn:self.conn.execute('DELETE FROM qa_receipts WHERE id=?',(cid,))
        self.assertIn(legacy['receipt_sha256'],[x['receipt_sha256'] for x in qa_receipts.attached(self.conn,review_packet.context(self.conn,state['aid']))])
        other=core.register(self.conn,str(self.consumer));foreign=p3_ui.action(self.conn,dict(action='p3_qa_reports',project_id=other['id'],project_token=other['scope_token'],kind='crash'))
        self.assertEqual(foreign['current'],[]);self.assertEqual(foreign['archive'],[])
        with self.assertRaises(ValueError):p3_ui.action(self.conn,dict(action='p3_qa_reports',project_id=other['id'],project_token=self.project['scope_token'],kind='crash'))
        with closing(sqlite3.connect(str(self.root/'restored.sqlite'))) as target:self.conn.backup(target)
        with closing(core.connect(str(self.root/'restored.sqlite'))) as restored:
            result=p3_ui.action(restored,dict(action='p3_qa_reports',project_id=self.project['id'],project_token=self.project['scope_token'],kind='crash'))
            self.assertEqual(result['current'],[]);self.assertEqual(result['archive'],[]);self.assertEqual(result['excluded_registration'],1)
        # Same registered path/token/SHA but a different checkout directory
        # must not inherit evidence. Replace only this disposable fixture.
        replacement=self.root/'replacement';shutil.copytree(self.repo,replacement)
        self.repo.rename(self.root/'old-project');replacement.rename(self.repo)
        same_sha=self.git(self.repo,'rev-parse','HEAD');self.assertEqual(same_sha,state['sha'])
        rebound=self.report('crash');self.assertEqual(rebound['head'],same_sha)
        self.assertEqual(rebound['current'],[]);self.assertEqual(rebound['archive'],[]);self.assertEqual(rebound['excluded_registration'],1)
        with self.assertRaisesRegex(ValueError,'registration changed'):qa_receipts.record(self.conn,c,'crash','a'*64,r['result'])
        newer='a'*32;self.assertNotEqual(newer,self.project['scope_token'])
        with self.conn:self.conn.execute('UPDATE projects SET scope_token=? WHERE id=?',(newer,self.project['id']))
        with self.assertRaises(ValueError):self.report('crash')
        result=p3_ui.action(self.conn,dict(action='p3_qa_reports',project_id=self.project['id'],project_token=newer,kind='crash'))
        self.assertEqual(result['current'],[]);self.assertEqual(result['archive'],[]);self.assertEqual(result['excluded_registration'],1)
        before=self.conn.execute('SELECT count(*) FROM qa_receipts').fetchone()[0]
        with self.assertRaisesRegex(ValueError,'Capture QA registration'):qa_receipts.record(self.conn,review_packet.context(self.conn,state['aid']),'crash','a'*64,r['result'])
        with self.assertRaisesRegex(ValueError,'registration changed'):qa_receipts.record(self.conn,c,'crash','a'*64,r['result'])
        self.assertEqual(self.conn.execute('SELECT count(*) FROM qa_receipts').fetchone()[0],before)
