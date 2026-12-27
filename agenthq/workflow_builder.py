"""Local data-only marketplace and native workflow DAG review.

No installer, provider, plugin handler, prompt injection, shell, scheduler,
network, or execution. Reviewed metadata is not authority for any effect.
"""
import copy
import hashlib
import hmac
import json
import re
import time
from contextlib import contextmanager

from . import community_registry, extension_sdk, project_picker, runtime_manifest, workspace_context

SCHEMA='agenthq.native-workflow/v1'
MARKER='workflow-builder/1'
TABLE='workflow_builder_reviews'
MAX_JSON=64*1024
MAX_NODES=24
MAX_EDGES=64
MAX_PACKAGES=16
MAX_WORKFLOWS=128
_SLUG=re.compile(r'[a-z][a-z0-9-]{0,47}\Z')
_SHA=re.compile(r'[0-9a-f]{64}\Z')
_TOKEN=re.compile(r'[0-9a-f]{32}\Z')
_OID=re.compile(r'(?:[0-9a-f]{40}|[0-9a-f]{64})\Z')
_VERSION=re.compile(r'(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})\Z')
_EXT=re.compile(r'[a-z][a-z0-9-]{0,31}/[a-z][a-z0-9-]{0,31}\Z')
_COMM=re.compile(r'(?:skill|workflow):[a-z][a-z0-9]*(?:-[a-z0-9]+)*/[a-z][a-z0-9]*(?:-[a-z0-9]+)*\Z')
CAPABILITIES=frozenset(extension_sdk.CAPABILITIES)


class WorkflowError(ValueError):
    """Fixed safe reason only; never raw imported content."""


def _need(test,reason):
    if not test: raise WorkflowError(reason)


def _fields(value,fields):
    _need(type(value) is dict and set(value)==set(fields.split()),'invalid_workflow_fields')
    return value


def _match(value,pattern,reason):
    _need(type(value) is str and pattern.fullmatch(value),reason); return value


def _integer(value,low=0,high=2**63-1):
    _need(type(value) is int and low<=value<=high,'invalid_workflow_number'); return value


def _canonical(value):
    try: raw=json.dumps(value,ensure_ascii=True,sort_keys=True,separators=(',',':'),allow_nan=False).encode('ascii')
    except (ValueError,TypeError,OverflowError,RecursionError): raise WorkflowError('invalid_workflow_json') from None
    _need(len(raw)<=MAX_JSON,'workflow_size_limit'); return raw


def _hash(value):return hashlib.sha256(_canonical(value)).hexdigest()


def _load(raw):
    _need(type(raw) is bytes and 0<len(raw)<=MAX_JSON,'workflow_size_limit')
    def pairs(items):
        data=dict(items);_need(len(data)==len(items),'duplicate_workflow_field');return data
    def reject(_):raise WorkflowError('invalid_workflow_number')
    def integer(v):
        _need(len(v)<=19,'invalid_workflow_number'); return int(v)
    try: return json.loads(raw.decode('utf-8'),object_pairs_hook=pairs,parse_float=reject,parse_constant=reject,parse_int=integer)
    except (UnicodeError,TypeError,ValueError,OverflowError,RecursionError):raise WorkflowError('invalid_workflow_json') from None


def _slug(value):return _match(value,_SLUG,'invalid_workflow_identifier')


def _label(value):
    _need(type(value) is str and 1<=len(value)<=120 and value==value.strip() and all(c.isprintable() for c in value) and
          '<' not in value and '>' not in value and not workspace_context._SECRET.search(value),'invalid_workflow_label')
    return value


def _caps(values):
    _need(type(values) is list and all(type(v) is str and v in CAPABILITIES for v in values) and
          values==sorted(set(values)),'invalid_workflow_capabilities')
    return values


def operations():
    """Closed native operation metadata, no handler or executable command."""
    native={
        'checklist':{'label':'Checklist','capabilities':[],'params':{}},
        'review':{'label':'Human review','capabilities':[],'params':{}},
        'handoff':{'label':'Handoff note','capabilities':[],'params':{}},
    }
    labels={'project.counts':'Project counts','artifact.inspect':'Artifact metadata','snapshot.describe':'Snapshot metadata',
            'workflow.inspect':'Workflow metadata'}
    for key,contract in extension_sdk.tool_contracts().items():
        native[key]={'label':labels[key],'capabilities':sorted(contract['permissions']),
                     'params':copy.deepcopy(contract['input_schema']['properties'])}
    return native


def _node(value,ops):
    _fields(value,'id kind label params capabilities');_slug(value['id']);_label(value['label'])
    kind=value['kind'];_need(type(kind) is str and kind in ops,'unsupported_workflow_operation')
    expected=ops[kind]
    _need(_caps(value['capabilities'])==expected['capabilities'],'workflow_capability_mismatch')
    params=value['params'];_need(type(params) is dict and set(params)==set(expected['params']),'workflow_parameter_shape_mismatch')
    for key,schema in expected['params'].items():
        val=params[key]
        if 'enum' in schema:_need(type(val) is str and val in schema['enum'],'invalid_workflow_parameter')
        elif schema.get('format')=='sha256':_match(val,_SHA,'invalid_workflow_parameter')
        elif schema.get('format')=='git-oid':_match(val,_OID,'invalid_workflow_parameter')
        else:raise WorkflowError('unsupported_workflow_parameter')
    return copy.deepcopy(value)


def _pin(value):
    _fields(value,'source id version manifest_digest revision head_revision capabilities tools')
    source=value['source'];_need(source in ('extension','community'),'unsupported_package_source')
    _match(value['version'],_VERSION,'invalid_package_version');_match(value['manifest_digest'],_SHA,'invalid_package_digest')
    _caps(value['capabilities']); tools=value['tools']
    _need(type(tools) is list and all(type(x) is str and _SLUG.fullmatch(x) for x in tools) and tools==sorted(set(tools)),
          'invalid_package_tools')
    if source=='extension':
        _match(value['id'],_EXT,'invalid_package_id');_integer(value['revision'],1);_need(value['head_revision'] is None and tools,'invalid_extension_pin')
    else:
        _need(type(value['id']) is str and len(value['id'])<=106 and _COMM.fullmatch(value['id']),'invalid_package_id')
        _match(value['revision'],_TOKEN,'invalid_package_revision');_match(value['head_revision'],_TOKEN,'invalid_package_head')
        _need(not tools,'invalid_community_pin')
    return copy.deepcopy(value)


def validate_workflow(workflow):
    """Strict data-only DAG; no effects and no registry access."""
    if type(workflow) is bytes:workflow=_load(workflow)
    _fields(workflow,'schema name nodes edges packages');_need(workflow['schema']==SCHEMA,'unsupported_workflow_schema')
    _slug(workflow['name']);_canonical(workflow)
    nodes,edges,packages=workflow['nodes'],workflow['edges'],workflow['packages'];ops=operations()
    _need(type(nodes) is list and 1<=len(nodes)<=MAX_NODES and type(edges) is list and len(edges)<=MAX_EDGES and
          type(packages) is list and len(packages)<=MAX_PACKAGES,'workflow_graph_limit')
    clean_nodes=[_node(n,ops) for n in nodes]; ids={n['id'] for n in clean_nodes}
    _need(len(ids)==len(clean_nodes),'duplicate_workflow_node')
    deps={n:set() for n in ids}; clean_edges=[]; seen=set()
    for edge in edges:
        _fields(edge,'from to');source,dest=_slug(edge['from']),_slug(edge['to'])
        _need(source in ids and dest in ids and source!=dest,'missing_or_self_workflow_dependency')
        _need((source,dest) not in seen,'duplicate_workflow_edge');seen.add((source,dest));deps[dest].add(source)
        clean_edges.append(dict(edge))
    remaining=dict(deps);ordered=[];done=set();levels={}
    while remaining:
        ready=sorted(n for n,ds in remaining.items() if ds<=done)
        _need(bool(ready),'workflow_dependency_cycle')
        for n in ready: levels[n]=max((levels[d]+1 for d in deps[n]),default=0)
        ordered.extend(ready);done.update(ready)
        for n in ready:remaining.pop(n)
    pins=[_pin(p) for p in packages];_need(len({(p['source'],p['id']) for p in pins})==len(pins),'duplicate_package_reference')
    normalized={'schema':SCHEMA,'name':workflow['name'],'nodes':sorted(clean_nodes,key=lambda n:n['id']),
                'edges':sorted(clean_edges,key=lambda e:(e['from'],e['to'])),'packages':sorted(pins,key=lambda p:(p['source'],p['id']))}
    return {'workflow':normalized,'topological_order':ordered,'levels':levels,'declared_capabilities':sorted({c for n in nodes for c in n['capabilities']}|
            {c for pin in pins for c in pin['capabilities']}),'execution_authorized':False}


def native_templates():
    """Built-in examples, not synthetic completed runs or external packages."""
    def node(id,kind,label,params):return {'id':id,'kind':kind,'label':label,'params':params,'capabilities':operations()[kind]['capabilities']}
    def template(name,nodes,edges):return validate_workflow({'schema':SCHEMA,'name':name,'nodes':nodes,'edges':[{'from':s,'to':d} for s,d in edges],'packages':[]})['workflow']
    return [template('project-readiness',[node('inspect','project.counts','Inspect project tasks',{'section':'tasks'}),
              node('review','review','Review readiness',{}),node('handoff','handoff','Prepare handoff note',{})],
              [('inspect','review'),('review','handoff')]),
            template('artifact-review',[node('check','checklist','Identify the visual artifact',{}),
              node('review','review','Review artifact and evidence',{}),node('handoff','handoff','Record decision',{})],
              [('check','review'),('review','handoff')])]


def _scope(conn,pid,token):
    _integer(pid,1);_match(token,_TOKEN,'invalid_project_scope')
    try:project_picker.require_scope(conn,pid,token); store=runtime_manifest._store_identity(conn)
    except Exception:raise WorkflowError('workflow_project_scope_changed') from None
    return hashlib.sha256(token.encode('ascii')).hexdigest(),store


@contextmanager
def _read(conn):
    own=not conn.in_transaction
    if own:conn.execute('BEGIN')
    try:yield
    finally:
        if own:conn.rollback()


@contextmanager
def _write(conn):
    _need(not conn.in_transaction,'unexpected_workflow_transaction');conn.execute('BEGIN IMMEDIATE')
    try:yield;conn.commit()
    except BaseException:conn.rollback();raise


def _ready(conn):
    marker=conn.execute('SELECT value FROM meta WHERE key=?',(MARKER,)).fetchone()
    exists=conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(TABLE,)).fetchone() is not None
    _need((marker is None and not exists) or (marker is not None and marker[0]=='1' and exists),'workflow_store_invalid')
    return marker is not None


def _migrate(conn):
    _need(conn.in_transaction,'workflow_transaction_required')
    if _ready(conn):return
    conn.execute('''CREATE TABLE workflow_builder_reviews(
        project_id INTEGER NOT NULL,scope_digest TEXT NOT NULL,store_digest TEXT NOT NULL,name TEXT NOT NULL,
        workflow_json TEXT NOT NULL,review_digest TEXT NOT NULL,revision INTEGER NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('reviewed','revoked')),updated_at REAL NOT NULL,
        PRIMARY KEY(project_id,scope_digest,name))''')
    conn.execute('INSERT INTO meta(key,value) VALUES(?,?)',(MARKER,'1'))


def _market(conn,pid,token):
    """Use actual scoped public registry APIs; no direct access to bundle text."""
    _scope(conn,pid,token)
    try: ext=extension_sdk.list_reviews(conn,pid,token,limit=128); com=community_registry.list_packages(conn,pid,token)
    except Exception:raise WorkflowError('workflow_registry_unavailable') from None
    extensions=[];community=[];index={}
    for item in ext['reviews']:
        pin={'source':'extension','id':item['extension_id'],'version':item['version'],'manifest_digest':item['manifest_digest'],
             'revision':item['revision'],'head_revision':None,'capabilities':item['permissions'],'tools':item['selected_tools']}
        eligible=item['state']=='reviewed' and item['recorded_review_only'] is True
        try: _pin(pin)
        except WorkflowError:eligible=False
        metadata={'source':'extension','id':item['extension_id'],'version':item['version'],'state':item['state'],
                  'capabilities':item['permissions'],'manifest_digest':item['manifest_digest'],'revision':item['revision'],
                  'eligible':eligible,'pin':pin if eligible else None,'publisher_verified':False,
                  'bundle_verified_now':False,'execution_authorized':False}
        extensions.append(metadata)
        if eligible:index[('extension',pin['id'])]=pin
    for item in com['packages']:
        pin={'source':'community','id':item['ref'],'version':item['version'],'manifest_digest':item['manifest_digest'],
             'revision':item['revision'],'head_revision':item['head_revision'],'capabilities':item['capabilities'],'tools':[]}
        eligible=item['state']=='reviewed' and item['effective'] is True and item['active_digest']==item['manifest_digest']
        try:_pin(pin)
        except WorkflowError:eligible=False
        metadata={'source':'community','id':item['ref'],'version':item['version'],'state':item['state'],'active':item['active'],
                  'compatible':item['compatible'],'license':item['license'],'declared_source_revision':item['provenance']['revision'],
                  'capabilities':item['capabilities'],'manifest_digest':item['manifest_digest'],'revision':item['revision'],
                  'eligible':eligible,'pin':pin if eligible else None,'publisher_verified':False,'integrity_verified':item['integrity_verified'],
                  'execution_authorized':False}
        community.append(metadata)
        if eligible: index[('community',pin['id'])]=pin
    return {'project_id':pid,'extensions':extensions,'community':community,'native_templates':native_templates(),
            'operations':operations(),'registry_limit':128,'execution_authorized':False,'mode':'local-metadata-only'},index


def marketplace(conn,project_id,scope_token):
    """Actual current scoped metadata, including ineligible or revoked records."""
    with _read(conn):
        data,_index=_market(conn,project_id,scope_token)
        data['saved_draft']=_saved_draft(conn,project_id,scope_token)
        return data


def _row(conn,pid,scope,name):
    if not _ready(conn):return None
    return conn.execute('SELECT * FROM workflow_builder_reviews WHERE project_id=? AND scope_digest=? AND name=?',
                        (pid,scope,name)).fetchone()


def _plan(conn,pid,token,workflow,expected_revision=None):
    scope,store=_scope(conn,pid,token); clean=validate_workflow(workflow); doc=clean['workflow']
    _,index=_market(conn,pid,token)
    for pin in doc['packages']:
        current=index.get((pin['source'],pin['id']))
        _need(current is not None and _canonical(pin)==_canonical(current),'workflow_package_reference_changed')
    row=_row(conn,pid,scope,doc['name'])
    actual=row['revision'] if row else 0
    revision=actual if expected_revision is None else _integer(expected_revision)
    plan={'schema':SCHEMA,'project_id':pid,'scope_digest':scope,'store_digest':store,'expected_revision':revision,
          'workflow':doc,'contract_digest':_hash(operations()),'declared_capabilities':clean['declared_capabilities'],
          'topological_order':clean['topological_order'],'levels':clean['levels'],'execution_authorized':False}
    digest=_hash(['agenthq/native-workflow/review/v1',plan])
    return dict(plan,review_digest=digest),actual


def review_workflow(conn,project_id,scope_token,workflow):
    """Current exact review candidate, no DB migration or grant."""
    with _read(conn):
        plan,_=_plan(conn,project_id,scope_token,workflow)
        # Do not expose workspace/scope fingerprints to the browser.
        public={k:v for k,v in plan.items() if k not in ('scope_digest','store_digest')}
        return dict(public,state='review-candidate',saved=False,executed=False)


def _saved_draft(conn, project_id, scope_token):
    scope, _ = _scope(conn, project_id, scope_token)
    if not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='workflow_builder_drafts'"
    ).fetchone():
        return None
    row = conn.execute(
        "SELECT revision,workflow_json FROM workflow_builder_drafts WHERE project_id=? AND scope_digest=?",
        (project_id, scope),
    ).fetchone()
    if row is None:
        return None
    # A backup retains inert editing content only. Current package pins must be
    # checked again during review, even if this shape was valid when saved.
    doc = validate_workflow(_load(row["workflow_json"].encode("ascii")))["workflow"]
    return {"revision": _integer(row["revision"], 1), "workflow": doc}


def save_draft(conn, project_id, scope_token, workflow, *, expected_revision, reviewed_digest):
    """Persist one editable graph per project scope, never a trusted approval."""
    _integer(expected_revision)
    _match(reviewed_digest, _SHA, "invalid_review_digest")
    with _write(conn):
        current = _saved_draft(conn, project_id, scope_token)
        _need((current["revision"] if current else 0) == expected_revision, "workflow_draft_conflict")
        plan, _ = _plan(conn, project_id, scope_token, workflow)
        _need(hmac.compare_digest(plan["review_digest"], reviewed_digest), "workflow_review_changed")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS workflow_builder_drafts ("
            "project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,"
            "scope_digest TEXT NOT NULL, revision INTEGER NOT NULL CHECK(revision>0),"
            "workflow_json TEXT NOT NULL, PRIMARY KEY(project_id,scope_digest))"
        )
        revision = expected_revision + 1
        conn.execute(
            "INSERT INTO workflow_builder_drafts(project_id,scope_digest,revision,workflow_json) "
            "VALUES(?,?,?,?) ON CONFLICT(project_id,scope_digest) DO UPDATE SET "
            "revision=excluded.revision,workflow_json=excluded.workflow_json",
            (project_id, plan["scope_digest"], revision, _canonical(plan["workflow"]).decode("ascii")),
        )
    return {"project_id": project_id, "revision": revision, "state": "draft", "saved": True,
            "approved": False, "executed": False, "execution_authorized": False}


def approve_workflow(conn,project_id,scope_token,workflow,*,reviewed_digest,expected_revision,allow_owner=False):
    """Authenticated local coordinator stores exact owner-reviewed metadata only."""
    _need(allow_owner is True,'explicit_workflow_owner_review_required');_match(reviewed_digest,_SHA,'invalid_review_digest');_integer(expected_revision)
    with _write(conn):
        plan,actual=_plan(conn,project_id,scope_token,workflow,expected_revision)
        _need(expected_revision==actual and hmac.compare_digest(reviewed_digest,plan['review_digest']),'workflow_review_changed')
        _migrate(conn)
        if actual==0:
            count=conn.execute('SELECT COUNT(*) FROM workflow_builder_reviews WHERE project_id=? AND scope_digest=?',
                               (project_id,plan['scope_digest'])).fetchone()[0]
            _need(count<MAX_WORKFLOWS,'workflow_store_limit')
        conn.execute('''INSERT INTO workflow_builder_reviews VALUES(?,?,?,?,?,?,?,'reviewed',?)
            ON CONFLICT(project_id,scope_digest,name) DO UPDATE SET store_digest=excluded.store_digest,workflow_json=excluded.workflow_json,
            review_digest=excluded.review_digest,revision=excluded.revision,state=excluded.state,updated_at=excluded.updated_at''',
            (project_id,plan['scope_digest'],plan['store_digest'],plan['workflow']['name'],_canonical(plan['workflow']).decode('ascii'),
             reviewed_digest,actual+1,time.time()))
    return {'name':plan['workflow']['name'],'revision':actual+1,'review_digest':reviewed_digest,'state':'reviewed',
            'saved':True,'executed':False,'execution_authorized':False}


def status(conn,project_id,scope_token,name):
    """Read reviewed metadata and invalidate stale dependencies/permissions/store."""
    _slug(name)
    with _read(conn):
        scope,store=_scope(conn,project_id,scope_token);row=_row(conn,project_id,scope,name)
        if row is None:return None
        state=row['state'];_need(state in ('reviewed','revoked'),'workflow_store_invalid')
        result={'name':name,'revision':row['revision'],'review_digest':row['review_digest'],'state':state,
                'execution_authorized':False,'executed':False}
        if state=='revoked':return result
        if row['store_digest']!=store:return dict(result,state='stale-store')
        try:
            doc=_load(row['workflow_json'].encode('ascii'));_need(doc['name']==name,'workflow_store_invalid')
            plan,_=_plan(conn,project_id,scope_token,doc,row['revision']-1)
            if not hmac.compare_digest(plan['review_digest'],row['review_digest']):return dict(result,state='stale-review')
        except (WorkflowError,KeyError,TypeError,UnicodeError):return dict(result,state='stale-dependency-or-review')
        return dict(result,workflow=plan['workflow'],declared_capabilities=plan['declared_capabilities'],topological_order=plan['topological_order'])


def revoke_workflow(conn,project_id,scope_token,name,*,expected_revision,allow_owner=False):
    _need(allow_owner is True,'explicit_workflow_owner_revocation_required');_slug(name);_integer(expected_revision,1)
    with _write(conn):
        scope,_=_scope(conn,project_id,scope_token);row=_row(conn,project_id,scope,name)
        _need(row is not None and row['revision']==expected_revision and row['state']=='reviewed','workflow_review_changed')
        conn.execute("UPDATE workflow_builder_reviews SET state='revoked',revision=revision+1,updated_at=? WHERE project_id=? AND scope_digest=? AND name=?",
                     (time.time(),project_id,scope,name))
    return {'name':name,'revision':expected_revision+1,'state':'revoked','execution_authorized':False}


def quarantine_after_restore_in_transaction(conn):
    """No inherited metadata review silently current on a restored workspace."""
    _need(conn.in_transaction,'workflow_restore_transaction_required')
    if not _ready(conn):return 0
    return conn.execute("UPDATE workflow_builder_reviews SET state='revoked',revision=revision+1,updated_at=? WHERE state='reviewed'",(time.time(),)).rowcount
