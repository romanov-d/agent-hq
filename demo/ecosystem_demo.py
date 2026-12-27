#!/usr/bin/env python3
"""Build a disposable, actually exercised offline ecosystem workspace.
No external service, model, install, or production data. Fresh directory only.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time
from contextlib import closing
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from agenthq import (core, mission, proof, runner, review_packet, extension_sdk as sdk,
                     community_registry as registry, model_routing, release_graph, integration_events)


def _git(repo,*args):
    return subprocess.check_output(proof._git_argv(*args),cwd=str(repo),env=proof._env('/nonexistent-agenthq-demo-home'),stderr=subprocess.DEVNULL,timeout=15).decode().strip()


def _commit(repo,message):
    _git(repo,'add','.');_git(repo,'-c','user.name=Synthetic','-c','user.email=synthetic@localhost','-c','commit.gpgSign=false','commit','-qm',message)
    return _git(repo,'rev-parse','HEAD')


def _source(repo,name):
    repo.mkdir();_git(repo,'init','-q')
    (repo/'README.md').write_text('# '+name+'\n\nA small, deterministic synthetic repository. The test case has no network or private input.\n\n```mermaid\nflowchart LR\nA[Input] --> B[Validation]\nB --> C[Evidence]\n```\n')
    (repo/'architecture.mmd').write_text('flowchart LR\nA[Input] --> B{Validate}\nB -->|accepted| C[Evidence]\nB -.-> D[Review again]\n')
    (repo/'canvas.excalidraw').write_text(json.dumps({'type':'excalidraw','version':2,'files':{},'elements':[
        {'id':'a','type':'rectangle','x':10,'y':20,'width':160,'height':70,'strokeColor':'#6677aa'},
        {'id':'b','type':'text','x':30,'y':40,'width':110,'height':30,'text':'Review','fontSize':20,'strokeColor':'#6677aa'},
        {'id':'c','type':'arrow','x':170,'y':55,'width':90,'height':0,'points':[[0,0],[90,0]],'strokeColor':'#6677aa'},
        {'id':'d','type':'rectangle','x':260,'y':20,'width':160,'height':70,'strokeColor':'#6677aa'},
        {'id':'e','type':'text','x':280,'y':40,'width':100,'height':30,'text':'Evidence','fontSize':20,'strokeColor':'#6677aa'}]}))
    (repo/'validate.py').write_text('def valid(value):\n    return isinstance(value, int) and value > 0\n')
    (repo/'test_fixture.py').write_text('import unittest\nfrom validate import valid\nclass Test(unittest.TestCase):\n    def test_validation(self):\n        self.assertTrue(valid(4))\n        self.assertFalse(valid(-1))\n')
    return _commit(repo,'synthetic rollback')


def _proof(conn,root,repo,pid,token,base,key):
    mid=mission.create_mission(conn,pid,'Synthetic release evidence')['id'];mission.pin_base(conn,mid,base)
    tid=mission.add_task(conn,mid,'Validate candidate',checks=[{'argv':['python3','-m','unittest','discover','-p','test_fixture.py'],'timeout':10}])['id']
    job=mission.claim_next(conn,mid,'synthetic worker',task_id=tid);aid=job['attempt_id'];name=runner._name(mid,tid,aid);tree=root/name
    _git(repo,'worktree','add','-qb','agent-hq/'+name,str(tree),base)
    (tree/'notes.txt').write_text('Synthetic candidate proof.\n');sha=_commit(tree,'synthetic candidate')
    mission.checkpoint(conn,tid,job['lease_token'],sha,str(tree));mission.finish_attempt(conn,tid,job['lease_token'],'review');review_packet.declare(conn,aid,[])
    if proof.verify_task(conn,tid,allow_execute=True)['status']!='verified':raise RuntimeError('Synthetic proof failed')
    pinned=release_graph.pin_proof(conn,pid,token,tid,aid,sha)
    return {'key':key,'project_id':pid,'scope_token':token,'candidate_sha':sha,'rollback_sha':base,'depends_on':[],
            'proofs':[{'task_id':tid,'attempt_id':aid,'evidence_digest':pinned['evidence_digest'],'require_human_acceptance':False}]}


def _extension(conn,root,pid,token):
    bundle=root/'extension';bundle.mkdir();(bundle/'src').mkdir();(bundle/'dist').mkdir()
    source=bundle/'src'/'descriptor.py';source.write_text('# Synthetic metadata only. Never imported.\n')
    art=bundle/'dist'/'descriptor.json';art.write_text('{"fixture":"typed metadata"}')
    def files(path,group):
        raw=path.read_bytes();items=[{'path':path.relative_to(bundle).as_posix(),'bytes':len(raw),'sha256':hashlib.sha256(raw).hexdigest()}]
        return {'files':items,'sha256':sdk.inventory_digest(items,group)}
    manifest={'schema':sdk.SCHEMA,'publisher':'example','name':'review-tools','id':'example/review-tools','version':'1.0.0','license':'MIT',
              'provenance':{'source_url':'https://example.invalid/review-tools','revision':'a'*40},'compatibility':{'min_sdk':'1.0.0','max_sdk':'1.0.0'},
              'source':files(source,'source'),'artifacts':files(art,'artifacts'),'permissions':['metadata:read'],
              'tools':[dict(name='project-counts',operation='project.counts',**sdk.tool_contracts()['project.counts'])]}
    r=sdk.prepare_review(conn,pid,token,manifest,bundle,selected_tools=['project-counts'])
    return sdk.approve(conn,pid,token,manifest,bundle,selected_tools=['project-counts'],reviewed_digest=r['review_digest'],allow_approve=True)


def _package(conn,root,pid,token):
    path=root/'package';path.mkdir();contents={'LICENSE':'MIT synthetic fixture.\n','SKILL.md':'---\nname: evidence-review\ndescription: Inspect synthetic evidence.\nlicense: MIT\n---\n# Review\nNo automatic action.\n'}
    for name,value in contents.items():(path/name).write_text(value)
    manifest={'schema':registry.SCHEMA,'id':'example/evidence-review','publisher':'example','name':'evidence-review','kind':'skill','version':'1.0.0','license':'MIT',
              'provenance':{'source_url':'https://example.invalid/evidence-review','revision':'a'*40},'compatibility':{'min_hq':'0.0.0','max_hq_exclusive':'100.0.0'},
              'capabilities':['metadata:read'],'files':[{'path':name,'bytes':len(value.encode()),'sha256':hashlib.sha256(value.encode()).hexdigest()} for name,value in sorted(contents.items())]}
    manifest['manifest_digest']=registry.manifest_digest(manifest);(path/'manifest.json').write_text(json.dumps(manifest))
    staged=registry.stage_package(conn,pid,token,path,expected_digest=manifest['manifest_digest'],approve=True)
    reviewed=registry.review_package(conn,pid,token,staged['ref'],staged['version'],expected_digest=staged['manifest_digest'],expected_revision=staged['revision'],reviewer='fixture-reviewer',approve=True)
    return registry.activate_package(conn,pid,token,reviewed['ref'],reviewed['version'],expected_digest=reviewed['manifest_digest'],expected_revision=reviewed['revision'],expected_head_revision=reviewed['head_revision'],approve=True)


def build(root):
    root=Path(root);root.mkdir(mode=0o700,parents=False,exist_ok=False);root=root.resolve();db=root/'ecosystem.db'
    with closing(core.connect(str(db))) as conn:
        nodes=[];projects=[]
        for key,name in [('api','Ecosystem demo'),('web','Companion demo')]:
            repo=root/key;base=_source(repo,name);project=core.register(conn,str(repo),name=name);pid=project['id'];token=project['scope_token'];projects.append((pid,token))
            nodes.append(_proof(conn,root,repo,pid,token,base,key))
        nodes[1]['depends_on']=['api'];manifest={'schema':1,'release_key':'synthetic-release','nodes':nodes}
        release_graph.record_release(conn,manifest,release_graph.release_digest(manifest),allow_record=True)
        pid,token=projects[0];_extension(conn,root,pid,token);_package(conn,root,pid,token)
        policy={'schema':1,'project_id':pid,'scope_token':token,'role':'implementer','required_capabilities':['start','normalized_events'],'max_estimated_cost_usd_micros':None,'allow_unknown_cost':True,
                'candidates':[{'key':'reviewed-local','profile':{'provider':'codex','model':'fixture-model','effort':'medium','role':'implementer','options':{}},'billing_mode':'subscription','cost_quote':None}]}
        model_routing.record_policy(conn,policy,model_routing.policy_digest(policy),allow_record=True)
        raw=json.dumps({'action':'completed','repository':{'full_name':'example/synthetic'},'workflow_run':{'id':1,'head_sha':nodes[0]['candidate_sha'],'status':'completed','conclusion':'success'}}).encode()
        args=dict(provider='github',event='workflow_run',source='example/synthetic',delivery_id='synthetic-ci-1',raw=raw)
        preview=integration_events.preview(conn,pid,token,**args);integration_events.ingest(conn,pid,token,**args,review_digest=preview['review_digest'],allow_import=True)
    return db


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',required=True);a=p.parse_args();print(build(a.root))
