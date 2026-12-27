"""Reviewed multi-project release train evidence, never deploy/merge/checkout.

Graphs bind exact registered source and rollback commits, current mission proofs,
and required upstream nodes. All checks are local metadata reads; review receipts
are historical records, not authorization to release anything.
"""
from pathlib import Path
import json
import re
import time

from . import mission, planner, proof, project_picker, review_queue, workspace_snapshot
from .model_routing import _canonical, _digest, _hex, _int, _key, _now, _snapshot, _write

SCHEMA=1
MAX_NODES=96
MAX_PROOFS=768
MAX_EDGES=2048
MANIFEST_FIELDS={'schema','release_key','nodes'}
NODE_FIELDS={'key','project_id','scope_token','candidate_sha','rollback_sha','depends_on','proofs'}
PROOF_FIELDS={'task_id','attempt_id','evidence_digest','require_human_acceptance'}


class ReleaseDenied(ValueError):
    pass


def need(ok,message):
    if not ok:
        raise ReleaseDenied(message)


def _sha(value):
    return isinstance(value,str) and re.fullmatch(r'(?:[a-f0-9]{40}|[a-f0-9]{64})',value) is not None


def _scope_digest(token):
    return _digest(['agenthq-release-scope',token])


def _topological(nodes):
    remaining={n['key']:set(n['depends_on']) for n in nodes}
    ready=[]
    while remaining:
        batch=sorted(k for k,deps in remaining.items() if not deps)
        need(batch,'cyclic release dependencies')
        ready.extend(batch)
        for key in batch:
            del remaining[key]
        for deps in remaining.values():
            deps.difference_update(batch)
    return ready


def validate_manifest(manifest):
    need(type(manifest) is dict and set(manifest)==MANIFEST_FIELDS and type(manifest['schema']) is int and
         manifest['schema']==SCHEMA and _key(manifest['release_key']),'unsupported release graph manifest')
    nodes=manifest['nodes']
    need(type(nodes) is list and 1<=len(nodes)<=MAX_NODES,'invalid release node count')
    result=[]
    keys=set()
    projects=set()
    edges=0
    proofs=0
    for node in nodes:
        need(type(node) is dict and set(node)==NODE_FIELDS and _key(node['key']) and node['key'] not in keys,
             'invalid or duplicate release node')
        keys.add(node['key'])
        pid=node['project_id']
        need(_int(pid,1,2**63-1) and pid not in projects and _hex(node['scope_token'],32),
             'one exact registration per release project required')
        projects.add(pid)
        need(_sha(node['candidate_sha']) and _sha(node['rollback_sha']) and node['candidate_sha']!=node['rollback_sha'] and
             len(node['candidate_sha'])==len(node['rollback_sha']),'distinct exact candidate and rollback commits required')
        deps=node['depends_on']
        need(type(deps) is list and all(_key(k) for k in deps) and len(deps)==len(set(deps)) and node['key'] not in deps,
             'invalid release dependencies')
        edges+=len(deps)
        refs=node['proofs']
        need(type(refs) is list and 1<=len(refs)<=64,'each release node requires explicit proof targets')
        proofs+=len(refs)
        seen=set()
        clean=[]
        for ref in refs:
            need(type(ref) is dict and set(ref)==PROOF_FIELDS and _int(ref['task_id'],1,2**63-1) and
                 _int(ref['attempt_id'],1,2**63-1) and ref['task_id'] not in seen and
                 (ref['evidence_digest'] is None or _hex(ref['evidence_digest'])) and
                 type(ref['require_human_acceptance']) is bool,'invalid or duplicate release proof target')
            seen.add(ref['task_id'])
            clean.append(dict(ref))
        result.append(dict(node,depends_on=sorted(deps),proofs=sorted(clean,key=lambda r:r['task_id'])))
    need(edges<=MAX_EDGES and proofs<=MAX_PROOFS,'release graph exceeds bounded size')
    need(all(set(n['depends_on'])<=keys for n in result),'release dependency references unknown node')
    _topological(result)
    return dict(manifest,nodes=sorted(result,key=lambda n:n['key']))


def _stored(validated):
    nodes=[]
    for node in validated['nodes']:
        n=dict(node)
        n['scope_digest']=_scope_digest(n.pop('scope_token'))
        nodes.append(n)
    return dict(validated,nodes=nodes)


def release_digest(manifest):
    return _digest(_stored(validate_manifest(manifest)))


def _repo_pin(conn,node,budget):
    root,identity=workspace_snapshot._repo_row(conn,node['project_id'],node['scope_token'])
    marker=(root/'.git').stat()
    git=workspace_snapshot._git
    top=Path(git(root,budget,'rev-parse','--show-toplevel').decode('utf-8').strip())
    need(top==root,'registered project is not exact Git root')
    gitdir=Path(git(root,budget,'rev-parse','--absolute-git-dir').decode('utf-8').strip()).resolve(strict=True)
    state=gitdir.stat()
    candidate,rollback=node['candidate_sha'],node['rollback_sha']
    for sha in (candidate,rollback):
        need(git(root,budget,'cat-file','-t',sha).strip()==b'commit','release source or rollback commit unavailable')
    candidate_tree=git(root,budget,'rev-parse','--verify','--end-of-options',candidate+'^{tree}').decode('ascii').strip()
    rollback_tree=git(root,budget,'rev-parse','--verify','--end-of-options',rollback+'^{tree}').decode('ascii').strip()
    need(_sha(candidate_tree) and _sha(rollback_tree),'release tree identity unavailable')
    # Read-only ancestry query; an unrelated rollback is not accepted.
    git(root,budget,'merge-base','--is-ancestor',rollback,candidate)
    new_root,new_identity=workspace_snapshot._repo_row(conn,node['project_id'],node['scope_token'])
    new_marker=(root/'.git').stat()
    new_state=gitdir.stat()
    need(new_root==root and new_identity==identity and
         (new_marker.st_dev,new_marker.st_ino)==(marker.st_dev,marker.st_ino) and
         (new_state.st_dev,new_state.st_ino)==(state.st_dev,state.st_ino),'repository incarnation changed during inspection')
    fingerprint=_digest([str(root),list(identity),marker.st_dev,marker.st_ino,str(gitdir),state.st_dev,state.st_ino])
    return {'repository_fingerprint':fingerprint,'candidate_tree':candidate_tree,'rollback_tree':rollback_tree}


def _has(conn,table):
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone())


def _plan_ref(conn,tid,pid,token):
    if not _has(conn,'work_plan_nodes'):
        return None
    row=conn.execute('''SELECT p.id,p.digest,n.acceptance_required,m.scope_token,ms.project_id
        FROM work_plan_nodes n JOIN work_plans p ON p.id=n.plan_id
        JOIN mission_tasks t ON t.id=n.task_id JOIN missions ms ON ms.id=t.mission_id
        JOIN work_plan_missions m ON m.mission_id=t.mission_id AND m.plan_id=n.plan_id WHERE n.task_id=?''',(tid,)).fetchone()
    if row is None:
        need(not conn.execute('SELECT 1 FROM work_plan_nodes WHERE task_id=?',(tid,)).fetchone(),'work plan relation missing')
        return None
    need(row['scope_token']==token and row['project_id']==pid and _hex(row['digest']),'work plan registration changed')
    return {'plan_id':row['id'],'plan_digest':row['digest'],'acceptance_required':bool(row['acceptance_required'])}


def _read_evidence(conn,task,attempt_id,candidate):
    need(task['proof_current'] and task['current_attempt_id']==attempt_id,'required task proof is not current')
    attempt=mission.get_attempt(conn,attempt_id)
    need(attempt['task_id']==task['id'] and attempt['checkpoint_sha']==candidate and attempt['status']=='verified',
         'required proof checkpoint differs from exact release source')
    row=conn.execute('SELECT id,sha,passed,results_json,created_at FROM mission_evidence WHERE attempt_id=?',(attempt_id,)).fetchone()
    need(row and row['passed']==1 and row['sha']==candidate and bool(task['checks']),'required proof missing or no declared checks')
    # Revalidate normalized result matching the existing trusted proof contract,
    # including the exact declared argv/timeout evidence, never execute anything.
    results=json.loads(row['results_json'])
    need(mission._proof_rows(task['checks'],results,True)==results,'proof evidence is not canonical')
    return {'evidence_id':row['id'],'sha':row['sha'],'created_at':row['created_at'],
            'results_digest':_digest(results),'checks_digest':_digest(task['checks'])}


def _live_attempt(conn,task,attempt_id,candidate,budget):
    # Existing proof verifier's exact owned-worktree metadata gate. A missing,
    # switched, dirty or another repo's checkpoint cannot establish release proof.
    m=mission.get_mission(conn,task['mission_id'])
    p=conn.execute('SELECT path FROM projects WHERE id=?',(task['project_id'],)).fetchone()
    need(p is not None,'proof project missing')
    repo=proof._directory(p['path'])
    attempt=mission.get_attempt(conn,attempt_id)
    tree=proof._directory(attempt['worktree'])
    name='m%d-t%d-a%d'%(task['mission_id'],task['id'],attempt_id)
    proof._layout(repo,tree,name,candidate,workspace_snapshot._git_env(),budget=budget,base=m.get('base_sha') or '')


def pin_proof(conn,project_id,scope_token,task_id,attempt_id,candidate_sha,*,require_human_acceptance=False,_budget=None):
    """Observe exact current proof digest; callers review it in a new manifest."""
    need(_int(project_id,1,2**63-1) and _hex(scope_token,32) and _int(task_id,1,2**63-1) and
         _int(attempt_id,1,2**63-1) and _sha(candidate_sha) and type(require_human_acceptance) is bool,
         'invalid release proof target')
    with _snapshot(conn):
        project_picker.require_scope(conn,project_id,scope_token)
        task=mission.get_task(conn,task_id)
        need(task['project_id']==project_id,'release proof outside exact project')
        evidence=_read_evidence(conn,task,attempt_id,candidate_sha)
        from . import journey_gate
        journey_digest=journey_gate.require_release(conn,attempt_id)
        if journey_digest is not None:evidence["journey_gate_digest"]=journey_digest
        budget=_budget or proof._Budget(deadline=time.monotonic()+30)
        _live_attempt(conn,task,attempt_id,candidate_sha,budget)
        plan=_plan_ref(conn,task_id,project_id,scope_token)
        planner.check_live_external(conn,task,attempt_id)
        parents=[]
        for parent_id in task['depends_on']:
            parent=mission.get_task(conn,parent_id)
            aid=parent['current_attempt_id']
            need(parent['proof_current'] and aid is not None,'upstream task proof not current')
            checkpoint=mission.get_attempt(conn,aid)['checkpoint_sha']
            need(_sha(checkpoint),'upstream task checkpoint missing')
            parent_ev=_read_evidence(conn,parent,aid,checkpoint)
            parent_journey=journey_gate.require_release(conn,aid)
            if parent_journey is not None:parent_ev["journey_gate_digest"]=parent_journey
            _live_attempt(conn,parent,aid,checkpoint,budget)
            p={'project_id':parent['project_id'],'task_id':parent['id'],'attempt_id':aid,'checkpoint_sha':checkpoint,
               'proof_digest':_digest(parent_ev)}
            parents.append(p)
        parents=sorted(parents,key=lambda row:row['task_id'])
        required=require_human_acceptance or bool(plan and plan['acceptance_required'])
        human='not_required'
        human_digest=None
        if required:
            human=review_queue.acceptance(conn,attempt_id)
            need(human=='accepted','current independent human acceptance required')
            context=review_queue._scope(conn,project_id,scope_token,attempt_id)
            state=review_queue._state(conn,context)
            human_digest=_digest([state,review_queue._records(conn,context,state)])
        body={'project_id':project_id,'scope_digest':_scope_digest(scope_token),'task_id':task_id,'attempt_id':attempt_id,
              'candidate_sha':candidate_sha,'evidence':evidence,'parents':parents,
              'plan':plan,'dependency_receipts_digest':_digest(planner.dependency_receipts(conn,attempt_id)),
              'human_acceptance':human,'human_digest':human_digest}
        return {'evidence_digest':_digest(body),'task_id':task_id,'attempt_id':attempt_id,'checkpoint_sha':candidate_sha,
                'human_acceptance':human,'cross_dependencies':[p for p in parents if p['project_id']!=project_id],
                'work_plan_digest':plan['plan_digest'] if plan else None}


def _init(conn):
    conn.execute('''CREATE TABLE IF NOT EXISTS release_graph_plans(
        release_digest TEXT PRIMARY KEY,manifest_json TEXT NOT NULL,pins_json TEXT NOT NULL,
        record_digest TEXT NOT NULL,created_at INTEGER NOT NULL) WITHOUT ROWID''')
    conn.execute('''CREATE TABLE IF NOT EXISTS release_graph_project_index(
        release_digest TEXT NOT NULL,project_id INTEGER NOT NULL,scope_digest TEXT NOT NULL,node_key TEXT NOT NULL,
        PRIMARY KEY(release_digest,project_id)) WITHOUT ROWID''')
    conn.execute('CREATE INDEX IF NOT EXISTS release_graph_scope_lookup ON release_graph_project_index(project_id,scope_digest)')
    conn.execute('''CREATE TABLE IF NOT EXISTS release_graph_reviews(
        release_digest TEXT NOT NULL,inspection_digest TEXT NOT NULL,created_at INTEGER NOT NULL,
        PRIMARY KEY(release_digest,inspection_digest)) WITHOUT ROWID''')
    for table in ('release_graph_plans','release_graph_reviews','release_graph_project_index'):
        conn.execute('CREATE TRIGGER IF NOT EXISTS '+table+'_no_update BEFORE UPDATE ON '+table+
                     " BEGIN SELECT RAISE(ABORT,'release evidence immutable'); END")
        conn.execute('CREATE TRIGGER IF NOT EXISTS '+table+'_no_delete BEFORE DELETE ON '+table+
                     " BEGIN SELECT RAISE(ABORT,'release evidence retained'); END")
    conn.execute("""CREATE TRIGGER IF NOT EXISTS release_graph_plan_no_replace BEFORE INSERT ON release_graph_plans
        WHEN EXISTS(SELECT 1 FROM release_graph_plans WHERE release_digest=NEW.release_digest)
        BEGIN SELECT RAISE(ABORT,'release graph cannot be replaced'); END""")
    conn.execute("""CREATE TRIGGER IF NOT EXISTS release_graph_index_no_replace BEFORE INSERT ON release_graph_project_index
        WHEN EXISTS(SELECT 1 FROM release_graph_project_index WHERE release_digest=NEW.release_digest AND project_id=NEW.project_id)
        BEGIN SELECT RAISE(ABORT,'release graph index cannot be replaced'); END""")
    conn.execute("""CREATE TRIGGER IF NOT EXISTS release_graph_review_no_replace BEFORE INSERT ON release_graph_reviews
        WHEN EXISTS(SELECT 1 FROM release_graph_reviews WHERE release_digest=NEW.release_digest AND inspection_digest=NEW.inspection_digest)
        BEGIN SELECT RAISE(ABORT,'release review cannot be replaced'); END""")


def record_release(conn,manifest,reviewed_digest,*,allow_record=False,now=None):
    """Record reviewed pinned graph. Proof targets may be pending; no deployment."""
    need(allow_record is True,'explicit local reviewed release graph required')
    spec=validate_manifest(manifest)
    stored=_stored(spec)
    digest=_digest(stored)
    need(reviewed_digest==digest,'release manifest changed after review')
    with _write(conn):
        _init(conn)
        budget=proof._Budget(deadline=time.monotonic()+60)
        pins={n['key']:_repo_pin(conn,n,budget) for n in spec['nodes']}
        record=_digest([stored,pins])
        prior=conn.execute('SELECT * FROM release_graph_plans WHERE release_digest=?',(digest,)).fetchone()
        if prior:
            need(prior['manifest_json']==_canonical(stored) and prior['pins_json']==_canonical(pins) and
                 prior['record_digest']==record,'stored release graph incarnation changed')
            return {'release_digest':digest,'recorded':False,'deployment_performed':False}
        conn.execute('INSERT INTO release_graph_plans VALUES(?,?,?,?,?)',
                     (digest,_canonical(stored),_canonical(pins),record,_now(now)))
        conn.executemany('INSERT INTO release_graph_project_index VALUES(?,?,?,?)',
                         [(digest,n['project_id'],n['scope_digest'],n['key']) for n in stored['nodes']])
        return {'release_digest':digest,'recorded':True,'deployment_performed':False}


def _stored_row(row):
    data=json.loads(row['manifest_json'])
    pins=json.loads(row['pins_json'])
    need(_canonical(data)==row['manifest_json'] and _canonical(pins)==row['pins_json'] and
         _digest(data)==row['release_digest'] and _digest([data,pins])==row['record_digest'],'stored release graph digest mismatch')
    return data,pins


def list_releases(conn,project_id,scope_token,*,limit=100):
    need(_int(limit,1,500) and _int(project_id,1,2**63-1) and _hex(scope_token,32),'invalid scoped release list')
    with _snapshot(conn):
        project_picker.require_scope(conn,project_id,scope_token)
        items=[]
        if _has(conn,'release_graph_plans'):
            need(_has(conn,'release_graph_project_index'),'release scope index missing')
            for row in conn.execute('''SELECT p.*,x.node_key FROM release_graph_project_index x
                     JOIN release_graph_plans p ON p.release_digest=x.release_digest
                     WHERE x.project_id=? AND x.scope_digest=? ORDER BY p.created_at DESC,p.release_digest LIMIT ?''',
                                    (project_id,_scope_digest(scope_token),limit)):
                data,_=_stored_row(row)
                node=next((n for n in data['nodes'] if n['project_id']==project_id and
                           n['scope_digest']==_scope_digest(scope_token) and n['key']==row['node_key']),None)
                need(node is not None,'release scope index mismatch')
                items.append({'release_digest':row['release_digest'],'release_key':data['release_key'],'node_key':node['key'],
                              'candidate_sha':node['candidate_sha'],'rollback_sha':node['rollback_sha'],
                              'proof_count':len(node['proofs']),'dependency_count':len(node['depends_on']),
                              'created_at':row['created_at'],'requires_all_project_scopes':True})
        return {'items':items,'deployment_performed':False}


def _load(conn,digest,scopes):
    need(_hex(digest) and _has(conn,'release_graph_plans') and type(scopes) is list and 1<=len(scopes)<=MAX_NODES,
         'exact release digest and all registered scopes required')
    provided={}
    for s in scopes:
        need(type(s) is dict and set(s)=={'project_id','scope_token'} and _int(s['project_id'],1,2**63-1) and _hex(s['scope_token'],32)
             and s['project_id'] not in provided,'invalid or duplicate release scope')
        provided[s['project_id']]=s['scope_token']
    row=conn.execute('SELECT * FROM release_graph_plans WHERE release_digest=?',(digest,)).fetchone()
    need(row is not None,'unknown release graph')
    stored,pins=_stored_row(row)
    need({n['project_id'] for n in stored['nodes']}==set(provided),'all exact release project scopes are required')
    nodes=[]
    for n in stored['nodes']:
        token=provided[n['project_id']]
        need(n['scope_digest']==_scope_digest(token),'release project registration mismatch')
        clean=dict(n)
        del clean['scope_digest']
        nodes.append(dict(clean,scope_token=token))
    spec=validate_manifest(dict(stored,nodes=nodes))
    need(_digest(_stored(spec))==digest and set(pins)=={n['key'] for n in spec['nodes']},'release graph pin mismatch')
    return spec,pins


def inspect_release(conn,release_digest,scopes):
    """Exact all-scope local gate snapshot; no cross-project exposure from a single scope."""
    with _snapshot(conn):
        spec,pins=_load(conn,release_digest,scopes)
        order=_topological(spec['nodes'])
        bykey={n['key']:n for n in spec['nodes']}
        byproject={n['project_id']:n for n in spec['nodes']}
        ancestors={}
        result={}
        budget=proof._Budget(deadline=time.monotonic()+60)
        for key in order:
            n=bykey[key]
            closure=set(n['depends_on'])
            for parent in n['depends_on']:
                closure.update(ancestors[parent])
            ancestors[key]=closure
            reasons=[]
            evidence=[]
            try:
                current=_repo_pin(conn,n,budget)
                if current!=pins[key]:
                    reasons.append('source_or_rollback_pin_changed')
            except (ValueError,OSError,RuntimeError,UnicodeError):
                reasons.append('project_registration_or_git_pin_unavailable')
            if not reasons:
                from . import journey_gate
                try:
                    required=set(journey_gate.required_candidate_targets(conn,n['project_id'],n['candidate_sha']))
                    declared={(ref['task_id'],ref['attempt_id']) for ref in n['proofs']}
                    if not required<=declared:reasons.append('required_journey_target_missing')
                except (ValueError,OSError,RuntimeError,UnicodeError):
                    reasons.append('required_journey_target_unavailable')
                for ref in n['proofs']:
                    status={'task_id':ref['task_id'],'attempt_id':ref['attempt_id'],'state':'blocked','reason':None}
                    if ref['evidence_digest'] is None:
                        status['reason']='proof_digest_not_reviewed'
                    else:
                        try:
                            observed=pin_proof(conn,n['project_id'],n['scope_token'],ref['task_id'],ref['attempt_id'],
                                               n['candidate_sha'],require_human_acceptance=ref['require_human_acceptance'],_budget=budget)
                            if observed['evidence_digest']!=ref['evidence_digest']:
                                status['reason']='proof_evidence_changed'
                            elif any(parent['project_id'] not in byproject or
                                     byproject[parent['project_id']]['key'] not in closure or
                                     byproject[parent['project_id']]['candidate_sha']!=parent['checkpoint_sha']
                                     for parent in observed['cross_dependencies']):
                                status['reason']='cross_project_dependency_not_pinned_in_release'
                            else:
                                status.update(state='current',evidence_digest=observed['evidence_digest'],
                                              human_acceptance=observed['human_acceptance'])
                        except (ValueError,OSError,RuntimeError,UnicodeError):
                            status['reason']='required_proof_not_current'
                    if status['state']!='current':
                        reasons.append(status['reason'])
                    evidence.append(status)
            blocked=[k for k in n['depends_on'] if result[k]['state']!='ready_for_review']
            state='ready_for_review' if not reasons and not blocked else 'blocked'
            result[key]={'key':key,'project_id':n['project_id'],'candidate_sha':n['candidate_sha'],'rollback_sha':n['rollback_sha'],
                         'candidate_tree':pins[key]['candidate_tree'],'rollback_tree':pins[key]['rollback_tree'],
                         'depends_on':n['depends_on'],'state':state,'reasons':sorted(set(reasons)),
                         'proofs':evidence,'blocked_dependencies':blocked}
        view={'release_digest':release_digest,'release_key':spec['release_key'],'nodes':[result[k] for k in order],
              'topological_order':order,'ready_for_review':all(r['state']=='ready_for_review' for r in result.values()),
              'deployment_performed':False,'merge_performed':False,'rollback_executed':False}
        view['inspection_digest']=_digest(view)
        return view


def review_release(conn,release_digest,scopes,reviewed_inspection_digest,*,allow_review=False,now=None):
    """Record exact current ready graph review, never a deployment permit."""
    need(allow_review is True,'explicit local release review required')
    with _write(conn):
        view=inspect_release(conn,release_digest,scopes)
        need(view['inspection_digest']==reviewed_inspection_digest,'release inspection changed; review again')
        need(view['ready_for_review'],'release has blocked proof/dependency gates')
        prior=conn.execute('SELECT 1 FROM release_graph_reviews WHERE release_digest=? AND inspection_digest=?',
                           (release_digest,reviewed_inspection_digest)).fetchone()
        if not prior:
            conn.execute('INSERT INTO release_graph_reviews VALUES(?,?,?)',(release_digest,reviewed_inspection_digest,_now(now)))
        return {'release_digest':release_digest,'inspection_digest':reviewed_inspection_digest,
                'review_recorded':not bool(prior),'deployment_performed':False,'merge_performed':False,
                'rollback_executed':False,'execution_authority':False}
