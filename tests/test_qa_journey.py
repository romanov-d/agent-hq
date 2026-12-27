"""Typed manifest tests plus explicit opt-in real local text/keyboard journey."""
from copy import deepcopy
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from agenthq import qa_journey, proof
import test_proof as fixture


def manifest():
    textbox=dict(role='textbox',name='Display name');note=dict(role='textbox',name='Note');status=dict(role='status',name='Saved status')
    return dict(schema=qa_journey.SCHEMA,scenario_id='text-save',entry='index.html',files=['index.html','form.mjs'],matrix=[
        dict(browser='chromium',width=1280,height=900,theme='light'),dict(browser='webkit',width=390,height=844,theme='dark')],steps=[
        dict(id='open-field',action='click',target=textbox),
        dict(id='fill-name',action='fill',target=textbox,value='Fixture preference'),
        dict(id='expect-value',action='expect',target=textbox,assertion='value',value='Fixture preference'),
        dict(id='tab-to-note',action='press',target=textbox,key='Tab'),
        dict(id='expect-note-focus',action='expect',target=note,assertion='focused',value=True),
        dict(id='press-save',action='press',target=note,key='Enter'),
        dict(id='expect-saved',action='expect',target=status,assertion='text',value='Saved: Fixture preference')])


class JourneyGrammar(unittest.TestCase):
    def test_strict_typed_contract_and_semantic_identity(self):
        valid=manifest();self.assertEqual(qa_journey.validate(valid),valid)
        digest=qa_journey.scenario_digest(valid);self.assertRegex(digest,r'^[a-f0-9]{64}$')
        copied={k:valid[k] for k in reversed(list(valid))};self.assertEqual(qa_journey.scenario_digest(copied),digest)
        changed=deepcopy(valid);changed['steps'][-1]['value']='Different fixture expectation'
        self.assertNotEqual(qa_journey.scenario_digest(changed),digest)

    def test_unsupported_grammar_never_reaches_runner(self):
        valid=manifest();cases=[]
        bad=deepcopy(valid);bad['steps'][0]['action']='scroll';cases.append(bad)
        bad=deepcopy(valid);bad['steps'][1]['id']=bad['steps'][0]['id'];cases.append(bad)
        bad=deepcopy(valid);bad['steps'][1]['value']='x'*81;cases.append(bad)
        bad=deepcopy(valid);bad['steps'][3]['key']='Control+A';cases.append(bad)
        bad=deepcopy(valid);bad['steps'][0]['target']={'selector':'#field'};cases.append(bad)
        bad=deepcopy(valid);bad['steps']=[bad['steps'][0]];cases.append(bad)
        bad=deepcopy(valid);bad['matrix'][1]=deepcopy(bad['matrix'][0]);cases.append(bad)
        bad=deepcopy(valid);bad['matrix'][0]['keyboard']=True;cases.append(bad)
        bad=deepcopy(valid);bad['entry']='missing.html';cases.append(bad)
        for item in cases:
            with self.subTest(item=item):
                with self.assertRaises(ValueError):qa_journey.validate(item)
        with self.assertRaises(ValueError):qa_journey.validate_recorded_result({},None)


class JourneyFixture(unittest.TestCase):
    git=fixture.Proof.git
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(prefix='agenthq-journey-fixture-');self.addCleanup(tmp.cleanup);self.root=Path(tmp.name).resolve();self.repo=self.root/'fixture';self.repo.mkdir()
        self.git(self.repo,'init','-q');self.git(self.repo,'config','user.name','Local fixture');self.git(self.repo,'config','user.email','fixture@localhost')
        (self.repo/'index.html').write_text('<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Fixture</title><script type="module" src="form.mjs"></script><main><h1>Local fixture</h1><form id="preferences"><label for="name">Display name</label><input id="name" type="text"><label for="note">Note</label><input id="note" type="text"><button id="save" type="submit">Save</button></form><p role="status" aria-label="Saved status" id="status">Not saved</p></main></html>')
        self.good='const field=document.getElementById("name");document.getElementById("preferences").addEventListener("submit",event=>{event.preventDefault();document.getElementById("status").textContent="Saved: "+field.value});\n'
        (self.repo/'form.mjs').write_text(self.good);self.git(self.repo,'add','.');self.git(self.repo,'commit','-qm','real baseline');self.base=self.git(self.repo,'rev-parse','HEAD')
        (self.repo/'form.mjs').write_text(self.good.replace('+field.value','+"wrong fixture value"'));self.git(self.repo,'add','.');self.git(self.repo,'commit','-qm','broken interaction');self.bad=self.git(self.repo,'rev-parse','HEAD')
        (self.repo/'form.mjs').write_text(self.good+'// repaired\n');self.git(self.repo,'add','.');self.git(self.repo,'commit','-qm','fix actual behavior');self.fixed=self.git(self.repo,'rev-parse','HEAD')

    def collect(self,head,name):
        p=self.root/name;p.mkdir(mode=0o700);context=dict(repo=str(self.repo),base=self.base,head=head);result=qa_journey.run(context,manifest(),p)
        self.assertEqual(qa_journey.validate_result(context,manifest(),result),result)
        self.assertEqual(qa_journey.validate_recorded_result(context,result),result)
        return context,result,p

    def test_unavailable_runtime_is_incomplete_not_green(self):
        actual=shutil.which
        with patch.object(qa_journey.shutil,'which',side_effect=lambda name:None if name=='node' else actual(name)):
            c,r,_=self.collect(self.fixed,'no-node')
        self.assertEqual(r['status'],'incomplete');self.assertTrue(all(x['reason']=='runner_unavailable' and x['runtime_exit'] is None for side in ('baseline','candidate') for x in r[side]['cases']))
        wrong=deepcopy(r);wrong['status']='pass'
        with self.assertRaises(ValueError):qa_journey.validate_recorded_result(c,wrong)
        wrong=deepcopy(r);wrong['candidate']['files'][0]['sha256']='0'*64
        with self.assertRaises(ValueError):qa_journey.validate_recorded_result(c,wrong)

    @unittest.skipUnless(os.environ.get('AGENTHQ_TEST_QA_JOURNEY'),'explicit reviewed installed local browsers')
    def test_real_fill_keyboard_click_and_exact_expectations(self):
        c,red,out=self.collect(self.bad,'red');self.assertEqual(red['status'],'fail',red)
        c2,green,out2=self.collect(self.fixed,'green');self.assertEqual(green['status'],'pass',green)
        self.assertEqual(red['scenario_sha256'],green['scenario_sha256'])
        for case in red['candidate']['cases']:
            self.assertEqual(case['steps'][-1],dict(id='expect-saved',action='expect',assertion='text',status='fail',matched=False,failure_class='assertion_mismatch'))
            self.assertTrue(all(x['status']=='pass' for x in case['steps'][:-1]));self.assertEqual(case['runtime_exit'],1)
        for case in green['candidate']['cases']:
            self.assertTrue(all(x['status']=='pass' for x in case['steps']));self.assertEqual(case['runtime_exit'],0)
        for r,p in ((red,out),(green,out2)):
            for i,case in enumerate(r['candidate']['cases'],1):
                self.assertEqual(qa_journey.digest((p/'candidate'/('case-%02d'%i)/'actual.png').read_bytes()),case['screenshot_sha256'])
                self.assertNotIn('Fixture preference',str(case['steps']))
        # A recorded pass cannot be invented from an observed mismatch.
        changed=deepcopy(red);changed['candidate']['cases'][0]['steps'][-1]['matched']=True
        with self.assertRaises(ValueError):qa_journey.validate_recorded_result(c,changed)
        different=manifest();different['steps'][-1]['id']='different-expectation'
        with self.assertRaises(ValueError):qa_journey.validate_result(c2,different,green)
