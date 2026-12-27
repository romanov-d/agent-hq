"""Controlled typed incident recall projections and actual CLI/MCP read boundaries.

The observation seam in these unit tests is a controlled fixture, NOT actual
browser proof. The flagship B/X/F/R demo is run separately for real recall.
"""
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock

from agenthq import agent_cli, core, immune, immune_recall, mcp_server
import test_immune_records as fixtures


class ImmuneRecall(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.ImmuneRecords('test_actual_receipt_adapter_shape_only')
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def recall(self, filters, **options):
        return immune_recall.read_recall(self.f.db,self.f.repo,filters,**options)

    def incident(self, case=fixtures.CASE, step=fixtures.STEP, *, review=True, recurrence=False):
        f=self.f
        # All rows through controlled unit observer; never write mock QA receipt rows.
        def observation(label):
            original=f.rows[f.refs[label]['receipt_id']]
            index=max(f.rows)+1
            ref=dict(attempt=index,receipt_id=index,receipt_sha256=immune.hashed(['controlled-recall-unit',index]))
            f.rows[index]=dict(original,**ref,case_id=case,step_id=step)
            return ref
        x=observation('X')
        plan=immune.preview_record(f.conn,f.pid,f.token,x,case,step)
        recorded=immune.record(f.conn,f.pid,f.token,x,case,step,reviewed_digest=plan['review_digest'],allow_owner=True)
        fp=recorded['incident']['fingerprint']
        if review:
            y=observation('F')
            plan=immune.preview_review(f.conn,f.pid,f.token,fp,y,case,step)
            immune.review(f.conn,f.pid,f.token,fp,y,case,step,reviewed_digest=plan['review_digest'],allow_owner=True)
        if recurrence:
            z=observation(recurrence if type(recurrence) is str else 'R')
            plan=immune.preview_record(f.conn,f.pid,f.token,z,case,step)
            immune.record(f.conn,f.pid,f.token,z,case,step,reviewed_digest=plan['review_digest'],allow_owner=True)
        return fp

    def test_exact_filters_recurring_review_priority_bounded_and_read_only(self):
        f=self.f
        with mock.patch.object(immune,'observe',side_effect=f.controlled_observation):
            recurrent=self.incident(recurrence=True)
            recent=self.incident(case='webkit-390x844-light')
            candidate=self.incident(step='different-step',review=False)
            before=f.conn.total_changes
            out=self.recall({'scenario':fixtures.SCENARIO},limit=1)
            self.assertEqual(out['total_exact_matches'],2)
            self.assertTrue(out['more'])
            self.assertEqual([x['fingerprint'] for x in out['hits']],[recurrent])
            self.assertEqual(out['hits'][0]['reference_status'],'historical_reviewed_recurrence')
            self.assertEqual(out['hits'][0]['current_gate_status'],'not_assessed')
            self.assertEqual(out['hits'][0]['recurrence_revisions_since_review'],1)
            self.assertTrue(out['hits'][0]['evidence_rechecked'])
            self.assertEqual(out['hits'][0]['selected_receipt_references']['repaired_replay']['head'],f.shas['F'])
            self.assertEqual(out['hits'][0]['selected_receipt_references']['latest_failure']['head'],f.shas['R'])
            self.assertEqual(out,self.recall({'scenario':fixtures.SCENARIO},limit=1))
            exact=self.recall({'scenario':fixtures.SCENARIO,'case':'webkit-390x844-light'})
            self.assertEqual([x['fingerprint'] for x in exact['hits']],[recent])
            self.assertEqual(exact['hits'][0]['reference_status'],'historical_reviewed_reference')
            self.assertEqual(exact['hits'][0]['matched_filters'],['scenario','case'])
            self.assertEqual(self.recall({'scenario':fixtures.SCENARIO,'case':'webkit-390x844-light','step':'different-step'})['hits'],[])
            self.assertEqual(self.recall({'scenario':'unrelated-scenario'})['hits'],[])
            audit=self.recall({'fingerprint':candidate},state='candidate')['hits'][0]
            self.assertEqual(audit['reference_status'],'audit_only')
            self.assertFalse(audit['reference_available'])
            self.assertFalse(audit['execution_authorized'])
            self.assertFalse(audit['rule_activation_performed'])
            self.assertEqual(f.conn.total_changes,before)
            self.assertFalse(f.conn.execute("SELECT 1 FROM sqlite_master WHERE name='rule_library_drafts'").fetchone())
            self.assertEqual(f.git('status','--porcelain'),'')
            for private in (str(f.repo),f.token):self.assertNotIn(private,json.dumps(out))

    def test_retirement_and_unavailable_historical_evidence_are_not_current_guidance(self):
        f=self.f
        with mock.patch.object(immune,'observe',side_effect=f.controlled_observation):
            fp=self.incident()
            plan=immune.preview_retire(f.conn,f.pid,f.token,fp,'obsolete')
            immune.retire(f.conn,f.pid,f.token,fp,'obsolete',reviewed_digest=plan['review_digest'],allow_owner=True)
            self.assertEqual(self.recall({'fingerprint':fp})['hits'],[])
            row=self.recall({'fingerprint':fp},state='retired')['hits'][0]
            self.assertFalse(row['reference_available'])
            self.assertEqual(row['reference_status'],'audit_only')
            live=self.incident(step='another-reviewed-step')
            same_revision=self.incident(step='known-repeated-step',recurrence='X2')
            observed=self.recall({'fingerprint':same_revision})['hits'][0]
            self.assertEqual(observed['reference_status'],'historical_reviewed_post_review_observation')
            self.assertEqual(observed['recurrence_revisions_since_review'],0)
            self.assertTrue(observed['has_observations_since_review'])
        # Controlled unit records have no real QA receipt; actual reader cannot
        # upgrade them to validated references. Persisted lifecycle stays historical.
        row=self.recall({'fingerprint':live})['hits'][0]
        self.assertEqual(row['state'],'reviewed')
        self.assertFalse(row['evidence_rechecked'])
        self.assertFalse(row['reference_available'])
        self.assertEqual(row['reference_status'],'historical_reference_unavailable')
        self.assertIsNone(row['selected_receipt_references'])

    def test_exact_local_registration_cli_and_actual_mcp_read_shapes(self):
        f=self.f
        with mock.patch.object(immune,'observe',side_effect=f.controlled_observation):
            fp=self.incident()
        alternate=f.root/'alternate';alternate.mkdir()
        subprocess.run(['git','init','-q',str(alternate)],check=True,env=f.env)
        other=core.register(f.conn,str(alternate))
        # Actual CLI uses SQLite query-only read path; controlled evidence is
        # correctly marked unavailable, never asserted to be real browser proof.
        def cli(*args,where=f.repo,env=f.env,ok=True):
            run=subprocess.run([sys.executable,str(fixtures.ROOT/'bin'/'agent-hq'),'immune','recall',*args],
                               cwd=where,env=env,capture_output=True,text=True,timeout=20)
            self.assertEqual(run.returncode==0,ok,run.stderr)
            return json.loads(run.stdout) if ok else run.stderr
        result=cli('--fingerprint',fp,'--expect-registration',f.scope['registration_digest'])
        self.assertEqual(result['hits'][0]['fingerprint'],fp)
        self.assertFalse(result['hits'][0]['reference_available'])
        self.assertEqual(cli('--fingerprint',fp,where=alternate)['hits'],[])
        self.assertEqual(cli('--fingerprint',fp,where=alternate)['project']['id'],other['id'])
        cli('--fingerprint',fp,'--expect-registration',f.scope['registration_digest'],where=alternate,ok=False)
        cli(ok=False)
        cli('--scenario',fixtures.SCENARIO,'--limit','6',ok=False)
        missing=f.root/'uncreated.sqlite'
        cli('--fingerprint',fp,env=dict(f.env,AGENTHQ_DB=str(missing)),ok=False)
        self.assertFalse(missing.exists())
        def mcp(arguments,*,where=f.repo,env=f.env,explicit=False,ok=True):
            request={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'immune_recall','arguments':arguments}}
            name='codex_mcp.py' if explicit else 'mcp_server.py'
            run=subprocess.run([sys.executable,str(fixtures.ROOT/'agenthq'/name)],input=json.dumps(request)+'\n',
                               cwd=where,env=env,capture_output=True,text=True,timeout=20)
            self.assertEqual(run.returncode,0,run.stderr)
            self.assertEqual(run.stderr,'')
            item=json.loads(run.stdout)['result']
            self.assertEqual(not item['isError'],ok,item)
            return json.loads(item['content'][0]['text']) if ok else item['content'][0]['text']
        args={'fingerprint':fp,'expect_registration':f.scope['registration_digest']}
        self.assertEqual(mcp(args),result)
        self.assertEqual(mcp(args,explicit=True),result)
        self.assertEqual(mcp({'fingerprint':fp},env=dict(f.env,AGENTHQ_PROJECT_DIR=str(alternate)))['hits'],[])
        mcp({},ok=False)
        mcp({'fingerprint':fp},env=dict(f.env,AGENTHQ_DB=str(missing)),ok=False)
        self.assertFalse(missing.exists())
        # Discovery schema genuinely matches the actual tool and command catalog.
        schema=next(t['inputSchema'] for t in mcp_server.TOOLS if t['name']=='immune_recall')
        self.assertEqual(schema['properties']['limit']['maximum'],5)
        self.assertEqual({x['required'][0] for x in schema['anyOf']},set(immune_recall.FIELDS))
        self.assertTrue(any(x['surface']=='Agent Immune' and 'immune recall' in x['commands']
                            for x in agent_cli.catalog()['surfaces']))
