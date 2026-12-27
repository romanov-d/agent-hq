"""Standard JSON export using real scoped proof receipts; no provider/model.

The opt-in flagship test runs the existing B/X/F/R local fixture with installed
Chromium and WebKit. It needs a clean exact Git checkout and no downloads.
"""
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from agenthq import core, mission, proof_attestation as attest, proof_interop as interop, review_packet
import test_proof as fixture
import test_journey_gate as journey_fixture

PYUNIT=fixture.PYUNIT
WHITESPACE=fixture.WHITESPACE

ROOT=Path(__file__).resolve().parents[1]


def standard_example(kind):
    # Structure adapted from the pinned in-toto spec's Test Result and SVR
    # examples, using original synthetic values and full, valid digests.
    # https://github.com/in-toto/attestation/tree/e3812a5945cb419e3829a416ea7fbed3e725bae2/spec/predicates
    return {'_type':interop.STATEMENT,'subject':[{'digest':{'gitCommit':'a'*40}}],
            'predicateType':kind,'predicate':(
                {'result':'PASSED','configuration':[{'name':'ci.yml','digest':{'gitBlob':'b'*40},
                    'downloadLocation':'https://example.invalid/fixture/ci.yml'}],
                 'url':'https://example.invalid/fixture/runs/1','passedTests':['build (Python, local)'],
                 'warnedTests':[],'failedTests':[]} if kind==interop.TEST_RESULT else
                {'verifier':{'id':'https://example.invalid/local-verifier/v1','policies':[]},
                 'timeCreated':'2026-12-25T10:30:00Z','properties':['FIXTURE_POLICY_PASSED']})}


class JSONProfile(unittest.TestCase):
    def test_upstream_example_shapes_and_strict_extensions(self):
        test=standard_example(interop.TEST_RESULT);svr=standard_example(interop.SVR)
        self.assertEqual(interop.validate_statement(test),test)
        self.assertEqual(interop.validate_statement(svr),svr)
        red=deepcopy(test);red['predicate'].update(result='FAILED',passedTests=[],failedTests=['build (Python, local)'])
        self.assertEqual(interop.validate_statement(red),red)
        for mutation in (
                lambda x:x.update(_type='https://in-toto.io/Statement/v0'),
                lambda x:x.update(subject=[]),
                lambda x:x['subject'][0].update(digest={'sha256':'bad'}),
                lambda x:x['predicate'].update(configuration=[]),
                lambda x:x['predicate'].update(result='INCOMPLETE'),
                lambda x:x['predicate'].update(passedTests=[]),
                lambda x:x['predicate'].update(failedTests=x['predicate']['passedTests']),
                lambda x:x['predicate'].update(result='WARNED'),
                lambda x:x['predicate']['configuration'][0].update(downloadLocation='file:///not-read'),
                lambda x:x.update(signature='not-a-statement-field')):
            broken=deepcopy(test);mutation(broken)
            with self.assertRaises(interop.InteropError):interop.validate_statement(broken)
        old=deepcopy(svr);old['predicateType']='https://in-toto.io/attestation/svr/v0.1'
        old['predicate']['verifier']={'id':'https://example.invalid/local-verifier/v1','policy':{}}
        with self.assertRaises(interop.InteropError):interop.validate_statement(old)
        broken=deepcopy(svr);del broken['predicate']['verifier']['policies']
        with self.assertRaises(interop.InteropError):interop.validate_statement(broken)
        broken=deepcopy(svr);broken['predicate']['timeCreated']='not-a-time'
        with self.assertRaises(interop.InteropError):interop.validate_statement(broken)


class LocalProjection(unittest.TestCase):
    git=fixture.Proof.git;prepare=fixture.Proof.prepare;verify=fixture.Proof.verify

    def setUp(self):
        fixture.Proof.setUp(self)
        self.pid=self.project['id'];self.token=self.conn.execute('SELECT scope_token FROM projects WHERE id=?',(self.pid,)).fetchone()[0]
        mission.pin_base(self.conn,self.mid,self.git(self.repo,'rev-parse','HEAD'))
        self.db=self.root/'db';self.home=self.root/'isolated-home';self.home.mkdir()

    def project_now(self,**kw):return interop.project(self.conn,self.pid,self.token,self.aid,**kw)

    def cli(self,*extra,ok=True,where=None,db=None):
        env={'HOME':str(self.home),'PATH':os.environ['PATH'],'PYTHONPATH':str(ROOT),'PYTHONDONTWRITEBYTECODE':'1',
             'GIT_CONFIG_NOSYSTEM':'1','GIT_CONFIG_GLOBAL':os.devnull,'GIT_TERMINAL_PROMPT':'0'}
        if os.environ.get('TMPDIR'):env['TMPDIR']=os.environ['TMPDIR']
        r=subprocess.run([sys.executable,'-m','agenthq.proof_interop','--db',str(db or self.db),'--attempt',str(self.aid),*extra],
                         cwd=where or self.repo,env=env,capture_output=True,text=True,timeout=60)
        self.assertEqual(r.returncode==0,ok,r.stderr)
        if not ok:self.assertEqual(r.stdout,'');return r.stderr
        return json.loads(r.stdout)

    def assert_private(self,b):
        text=json.dumps(b)
        for private in (self.token,str(self.repo),str(self.tree),str(self.db),'test_sample.py','python3','fixture-operator','project_id','attempt_id','store_digest','registration_digest','lease_token','Raw private'):
            self.assertNotIn(private,text)
        self.assertTrue(b['unsigned']);self.assertFalse(b['signature_verified']);self.assertFalse(b['release_authorized'])
        self.assertEqual(b['transport'],'json_statements_not_dsse')
        for statement in b['statements']:
            self.assertEqual(interop.validate_statement(statement),statement)
            self.assertEqual(statement['subject'],[{'name':'agenthq-committed-source','digest':{'gitCommit':self.sha}}])
            self.assertNotIn('signatures',statement)

    def test_current_native_and_positive_svr_exact_read_and_cli(self):
        self.prepare();review_packet.declare(self.conn,self.aid,[]);self.assertEqual(self.verify()['status'],'verified')
        expected=attest.inspect_evidence(self.conn,self.pid,self.token,self.aid)
        before=self.db.read_bytes();dump='\n'.join(self.conn.iterdump());changes=self.conn.total_changes
        b=self.project_now(expect_evidence=expected['evidence_digest']);self.assert_private(b)
        self.assertEqual(b['source_manifest']['digest']['sha256'],attest.source_digest(self.repo,self.sha)['source_digest'])
        self.assertEqual(b['evidence_sha256'],expected['evidence_digest']);self.assertEqual(b['packet_sha256'],expected['packet_digest'])
        native,svr=b['statements'];self.assertEqual(native['predicateType'],interop.TEST_RESULT);self.assertEqual(svr['predicateType'],interop.SVR)
        self.assertEqual(native['predicate']['passedTests'],['native-check-01']);self.assertEqual(native['predicate']['result'],'PASSED')
        self.assertEqual(native['predicate']['configuration'][0]['digest']['sha256'],review_packet.packet(self.conn,self.aid)['tests']['plan_sha256'])
        self.assertTrue(b['positive_svr_projected']);self.assertNotIn('AGENTHQ_HUMAN_ACCEPTANCE_RECORDED',svr['predicate']['properties'])
        exported=self.cli('--expect-evidence',expected['evidence_digest']);self.assert_private(exported)
        self.assertEqual(exported['evidence_sha256'],b['evidence_sha256']);self.assertEqual(exported['statements'][0],native)
        self.assertEqual(exported['statements'][1]['predicate']['properties'],svr['predicate']['properties'])
        self.assertEqual(self.db.read_bytes(),before);self.assertEqual('\n'.join(self.conn.iterdump()),dump);self.assertEqual(self.conn.total_changes,changes)
        self.cli('--expect-evidence','0'*64,ok=False)
        missing=self.root/'missing.sqlite';self.cli(ok=False,db=missing);self.assertFalse(missing.exists())
        # Ordinary fresh workspace restore changes the exact registration.
        copy=self.root/'copy.sqlite'
        with sqlite3.connect(str(copy)) as dst:self.conn.backup(dst)
        self.cli('--expect-evidence',expected['evidence_digest'],ok=False,db=copy)
        foreign=self.root/'foreign';foreign.mkdir();self.git(foreign,'init','-q');core.register(self.conn,str(foreign))
        self.cli(ok=False,where=foreign)
        # Local newly requested dirty-source read must not claim old exact proof.
        (self.tree/'notes-dirty.txt').write_text('ordinary changed local checkout')
        self.cli(ok=False)

    def test_measured_failing_single_check_is_failed_not_svr(self):
        self.prepare(test='self.assertEqual(1,2)');review_packet.declare(self.conn,self.aid,[])
        self.assertEqual(self.verify()['status'],'failed')
        b=self.project_now();self.assert_private(b)
        self.assertEqual(b['local_packet_verdict'],'fail');self.assertEqual(b['native']['measured_checks'],1)
        statement,=b['statements'];self.assertEqual(statement['predicate']['result'],'FAILED')
        self.assertEqual(statement['predicate']['failedTests'],['native-check-01']);self.assertFalse(b['positive_svr_projected'])

    def test_failed_prefix_and_unexecuted_checks_do_not_export_complete_result(self):
        self.prepare(checks=(PYUNIT,WHITESPACE),test='self.assertEqual(1,2)');review_packet.declare(self.conn,self.aid,[])
        pre=self.project_now();self.assert_private(pre);self.assertEqual(pre['statements'],[])
        self.assertEqual(pre['native']['projection_status'],'incomplete');self.assertEqual(pre['native']['planned_checks'],2)
        self.assertEqual(self.verify()['status'],'failed');b=self.project_now();self.assert_private(b)
        self.assertEqual(b['local_packet_verdict'],'fail');self.assertEqual(b['native']['failed_checks'],1)
        self.assertEqual(b['native']['unmeasured_checks'],1);self.assertEqual(b['native']['projection_status'],'incomplete')
        self.assertEqual(b['statements'],[]);self.assertFalse(b['positive_svr_projected'])


class RequiredJourneyMissing(unittest.TestCase):
    setUp=journey_fixture.JourneyGate.setUp;git=journey_fixture.JourneyGate.git;prepare=journey_fixture.JourneyGate.prepare;verify=journey_fixture.JourneyGate.verify
    init=journey_fixture.JourneyGate.init;manifest=journey_fixture.JourneyGate.manifest;declare=journey_fixture.JourneyGate.declare

    def test_native_pass_without_required_bound_journey_is_not_svr(self):
        self.init();self.prepare();self.declare(self.manifest());self.assertEqual(self.verify()['status'],'verified')
        b=interop.project(self.conn,self.pid,self.token,self.aid)
        statement,=b['statements'];self.assertEqual(statement['predicateType'],interop.TEST_RESULT)
        self.assertEqual(statement['predicate']['result'],'PASSED');self.assertEqual(b['local_packet_verdict'],'incomplete')
        self.assertEqual(b['journey']['binding'],'not_bound');self.assertEqual(b['journey']['projection_status'],'incomplete')
        self.assertFalse(b['positive_svr_projected']);self.assertFalse(b['release_authorized'])


@unittest.skipUnless(os.environ.get('AGENTHQ_TEST_PROOF_INTEROP')=='1','explicit real local flagship browser opt-in')
class FlagshipProjection(unittest.TestCase):
    def test_real_b_x_f_r_current_receipts_both_browsers(self):
        # The existing flagship entry requires exact clean reviewed Git source and
        # explicit installed local tools; use its real B/X/F/R results, not mocks.
        tmp=tempfile.TemporaryDirectory(prefix='hq-interop-flagship-');self.addCleanup(tmp.cleanup)
        root=Path(tmp.name).resolve();out=root/'run';node=shutil.which('node')
        args=[sys.executable,'-I','-B',str(ROOT/'demo'/'flagship_demo.py'),'--out',str(out),'--allow-local-fixture',
              '--node',node,'--playwright-module',os.environ['PLAYWRIGHT_MODULE'],
              '--browser-cache',os.environ['PLAYWRIGHT_BROWSERS_PATH']]
        run=subprocess.run(args,cwd=ROOT,capture_output=True,text=True,timeout=300)
        self.assertEqual(run.returncode,0,run.stderr);summary=json.loads(run.stdout);self.assertEqual(summary['model_calls'],0)
        db=out/'workspace.sqlite';repo=out/'generated'/'fixture';conn=sqlite3.connect(db.as_uri()+'?mode=ro',uri=True);self.addCleanup(conn.close)
        conn.row_factory=sqlite3.Row;conn.execute('PRAGMA query_only=ON')
        pid=summary['project_id'];token=conn.execute('SELECT scope_token FROM projects WHERE id=?',(pid,)).fetchone()[0]
        immutable_digests=set();source_digests=set();observed=[];before=db.read_bytes()
        for row,expected in zip(summary['revisions'],('pass','fail','pass','fail')):
            label=row['label'];aid=row['attempt'];b=interop.project(conn,pid,token,aid)
            self.assertEqual(b['local_packet_verdict'],expected)
            self.assertEqual(b['native']['projection_status'],expected);self.assertEqual(b['native']['measured_checks'],1)
            self.assertEqual(b['journey']['projection_status'],expected);self.assertEqual(b['journey']['binding'],'bound_local')
            self.assertEqual(b['journey']['receipt_sha256'],row['journey']['receipt_sha256'])
            self.assertEqual(b['journey']['candidate']['planned_cases'],2);self.assertEqual(b['journey']['candidate']['measured_cases'],2)
            self.assertEqual(b['journey']['baseline']['passed_cases'],2)
            self.assertEqual(b['journey']['candidate']['passed_cases'],2 if expected=='pass' else 0)
            self.assertEqual(b['journey']['candidate']['failed_cases'],2 if expected=='fail' else 0)
            self.assertEqual(b['git_source']['digest']['gitCommit'],row['sha'])
            self.assertEqual(b['source_manifest']['digest']['sha256'],attest.source_digest(repo,row['sha'])['source_digest'])
            source_digests.add(b['source_manifest']['digest']['sha256']);immutable_digests.add((b['native']['plan_sha256'],b['journey']['scenario_sha256']))
            self.assertEqual(len(b['statements']),3 if expected=='pass' else 2)
            self.assertEqual(b['positive_svr_projected'],expected=='pass')
            for s in b['statements']:
                self.assertEqual(interop.validate_statement(s),s)
                self.assertEqual(s['subject'][0]['digest'],{'gitCommit':row['sha']})
            native,journey=b['statements'][:2];self.assertEqual(native['predicateType'],interop.TEST_RESULT)
            self.assertEqual(journey['predicateType'],interop.TEST_RESULT)
            self.assertEqual(native['predicate']['result'],'PASSED' if expected=='pass' else 'FAILED')
            self.assertEqual(journey['predicate']['result'],native['predicate']['result'])
            self.assertEqual(len(journey['predicate']['passedTests'])+len(journey['predicate']['failedTests']),2)
            if expected=='pass':self.assertIn('AGENTHQ_REQUIRED_JOURNEY_PASSED',b['statements'][2]['predicate']['properties'])
            for value in (token,str(root),'project_id','attempt_id','registration_digest','store_digest','test_status_export.py','status.html','expect-focus-after-save'):
                self.assertNotIn(value,json.dumps(b))
            observed.append((label,expected,b['journey']['candidate']['measured_cases']))
        self.assertEqual(len(immutable_digests),1);self.assertEqual(len(source_digests),4)
        self.assertEqual(observed,[('B','pass',2),('X','fail',2),('F','pass',2),('R','fail',2)])
        self.assertEqual(db.read_bytes(),before)
        self.assertEqual(conn.execute('SELECT COUNT(*) FROM mission_provider_runs').fetchone()[0],0)


if __name__=='__main__':unittest.main()
