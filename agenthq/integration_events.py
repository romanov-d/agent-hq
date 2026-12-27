"""Offline interoperable provider delivery import, not a webhook listener.

The input must be explicitly supplied by the local operator. Normalized metadata
is untrusted observation; no raw payload, description, credentials, actor profile,
URL, remote action or authenticated-provider claim is stored. The reviewed receipt,
existing issue/CI bridge and audit event commit atomically on one project scope.
"""
import hashlib
import json
import os
import re
import time
from agenthq import audit_ledger, issue_bridge, mission, project_picker
from agenthq.review_reports import canonical, digest

LIMIT = 256 * 1024
MARKER = 'interop-events/1'
TABLE = 'interop_event_receipts'
_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}\Z')
_UUID = re.compile(r'[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}\Z')
_SHA = re.compile(r'(?:[a-f0-9]{40}|[a-f0-9]{64})\Z')


def need(ok, message):
    if not ok:
        raise ValueError(message)


def _pairs(pairs):
    obj = {}
    for key, value in pairs:
        need(key not in obj, 'Duplicate delivery JSON key')
        obj[key] = value
    return obj


def _raw(raw):
    need(type(raw) is bytes and 0 < len(raw) <= LIMIT, 'Bounded exact JSON delivery bytes required')
    try:
        data = json.loads(raw.decode('utf-8'), object_pairs_hook=_pairs,
                          parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Nonfinite delivery number')))
    except (UnicodeError, RecursionError, ValueError):
        raise ValueError('Invalid or ambiguous delivery JSON') from None
    need(type(data) is dict, 'Provider delivery object required')
    return data


def _object(obj, key):
    val = obj.get(key)
    need(type(val) is dict, 'Missing provider delivery object')
    return val


def _positive(val):
    need(type(val) is int and 0 < val < 10**15, 'Invalid provider object identifier')
    return val


def _github_ci(item):
    status = item.get('status')
    if status in ('queued', 'requested', 'waiting', 'pending'):
        need(item.get('conclusion') is None, 'Inconsistent nonterminal CI conclusion')
        return 'queued'
    if status == 'in_progress':
        need(item.get('conclusion') is None, 'Inconsistent nonterminal CI conclusion')
        return 'running'
    need(status == 'completed', 'Unsupported CI status')
    c = item.get('conclusion')
    mapping = {'success':'passed','failure':'failed','timed_out':'failed','startup_failure':'failed','action_required':'failed','cancelled':'cancelled'}
    need(isinstance(c,str) and c in mapping, 'Unsupported or ambiguous CI result; do not infer success')
    return mapping[c]


def _normalize(provider, event, expected_source, raw):
    need(type(provider) is str and type(event) is str and type(expected_source) is str, 'Explicit provider, event and source required')
    d = _raw(raw)
    if provider in ('github','gitlab'):
        _, expected, _, _ = issue_bridge.target(provider, expected_source, 1)
        project = _object(d, 'repository' if provider == 'github' else 'project')
        source = project.get('full_name' if provider == 'github' else 'path_with_namespace')
        _, actual, _, _ = issue_bridge.target(provider, source, 1)
        need(actual == expected, 'Delivery repository does not match reviewed source')
    else:
        need(provider == 'linear' and isinstance(expected_source, str) and _UUID.fullmatch(expected_source), 'Exact Linear organization required')
        need(d.get('organizationId') == expected_source, 'Delivery organization does not match reviewed source')
        actual = expected_source
    base = {'schema':1,'provider':provider,'source':actual,'event':event,'origin':'local_unverified_fixture','external_write':False,'provider_authenticated':False,'proof_verified':False}
    if provider == 'github' and event == 'issues':
        need(d.get('action') in ('opened','edited','closed','reopened'), 'Unsupported GitHub issue action')
        issue = _object(d,'issue'); need('pull_request' not in issue, 'Pull request is not an issue observation')
        state=issue.get('state'); need(state in ('open','closed'), 'Invalid GitHub issue state')
        return {**base,'kind':'issue','number':_positive(issue.get('number')),'state':state}
    if provider == 'gitlab' and event == 'issue':
        need(d.get('object_kind')=='issue', 'Wrong GitLab issue event')
        issue=_object(d,'object_attributes'); state=issue.get('state'); need(state in ('opened','closed'), 'Invalid GitLab issue state')
        return {**base,'kind':'issue','number':_positive(issue.get('iid')),'state':state}
    if provider == 'linear' and event == 'Issue':
        need(d.get('type')=='Issue' and d.get('action') in ('create','update'), 'Unsupported Linear issue action')
        issue=_object(d,'data'); number=issue.get('identifier'); issue_bridge.target('linear','',number)
        need(isinstance(issue.get('id'),str) and _UUID.fullmatch(issue['id']), 'Exact Linear issue identity required')
        return {**base,'kind':'issue','number':number,'object_id':issue['id'].lower(),'source':actual.lower(),'state':'unknown'}
    if provider == 'github' and event in ('workflow_run','check_run'):
        need(d.get('action') in ('requested','in_progress','created','completed'), 'Unsupported GitHub CI action')
        item=_object(d,event); head=item.get('head_sha'); status=_github_ci(item); number=_positive(item.get('id'))
    elif provider == 'gitlab' and event == 'pipeline':
        need(d.get('object_kind')=='pipeline', 'Wrong GitLab pipeline event')
        item=_object(d,'object_attributes'); head=item.get('sha'); number=_positive(item.get('id'))
        mapping={'created':'queued','waiting_for_resource':'queued','pending':'queued','preparing':'running','running':'running','success':'passed','failed':'failed','canceled':'cancelled'}
        need(isinstance(item.get('status'),str) and item['status'] in mapping, 'Unsupported or ambiguous pipeline result');status=mapping[item['status']]
    else: raise ValueError('Unsupported provider delivery type')
    need(isinstance(head,str) and _SHA.fullmatch(head), 'CI delivery must identify exact commit SHA')
    return {**base,'kind':'ci','object_id':number,'head':head,'status':status}


def _scope_digest(token):
    return hashlib.sha256(('interop-scope-v1:'+token).encode()).hexdigest()


def _store_digest(conn):
    row=next((r for r in conn.execute('PRAGMA database_list') if r[1]=='main'),None)
    need(row is not None and row[2] and os.path.isabs(row[2]),'Exact persistent workspace required')
    path=os.path.realpath(row[2]);info=os.stat(path)
    return digest(canonical(['interop-store-v1',path,info.st_dev,info.st_ino]))


def preview(conn, pid, token, *, provider, event, source, delivery_id, raw):
    project_picker.require_scope(conn,pid,token)
    need(isinstance(delivery_id,str) and _ID.fullmatch(delivery_id), 'Exact opaque delivery ID required')
    item = _normalize(provider,event,source,raw)
    if item['kind']=='issue':
        issue_bridge.target(provider, '' if provider=='linear' else item['source'], item['number'])
    body={'schema':1,'project_id':pid,'scope_digest':_scope_digest(token),'store_digest':_store_digest(conn),'delivery_id':delivery_id,
          'payload_sha256':hashlib.sha256(raw).hexdigest(),'item':item}
    return {**body,'review_digest':digest(canonical(body))}


def _schema(conn, create=False):
    marker=conn.execute('SELECT value FROM meta WHERE key=?',(MARKER,)).fetchone()
    exists=conn.execute('SELECT 1 FROM sqlite_master WHERE type=? AND name=?',('table',TABLE)).fetchone()
    need(bool(marker)==bool(exists) and (not marker or marker[0]=='1'), 'Unknown or incomplete interoperability receipt schema')
    if marker: return True
    if create:
        conn.execute('''CREATE TABLE interop_event_receipts(id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            scope_digest TEXT NOT NULL, provider TEXT NOT NULL, delivery_id TEXT NOT NULL,
            review_digest TEXT NOT NULL, canonical_record TEXT NOT NULL, proposal_id INTEGER,
            bridge_event_id TEXT, observed INTEGER NOT NULL, UNIQUE(scope_digest,provider,delivery_id))''')
        conn.execute('INSERT INTO meta(key,value) VALUES(?,?)',(MARKER,'1')); return True
    return False


def _bridge_item(item):
    provider=item['provider']; number=item['number']
    normalized={'provider':provider,'repo':'' if provider=='linear' else item['source'],
        'number':item['object_id'] if provider=='linear' else number,'kind':'issue','title':'Imported issue '+str(number),'body':'','state':item['state'],
        'revision':'','draft':False,'checks':'not fetched'}
    if provider=='linear':normalized['source_namespace']=item['source']
    return normalized


def _bridge_event_id(item,delivery_id):
    return 'delivery-'+digest(canonical([item['provider'],item['source'],delivery_id]))


def _receipt(conn,row,token):
    try:
        record=json.loads(row['canonical_record'],object_pairs_hook=_pairs)
        need(digest(canonical(record))==row['review_digest'] and record['item']['provider']==row['provider'] and record['scope_digest']==row['scope_digest'] and record['scope_digest']==_scope_digest(token) and record['delivery_id']==row['delivery_id'] and record['project_id']==row['project_id'],'Receipt integrity mismatch')
        item=record['item']
        if item['kind']=='issue':
            expected=_bridge_item(item);key=digest(canonical({'origin':'fixture','project_token':token,'item':expected}))
            bridge=conn.execute('SELECT project,project_token,origin,kind,content,sha256 FROM provider_proposals WHERE id=?',(row['proposal_id'],)).fetchone()
            need(row['bridge_event_id'] is None and bridge is not None and bridge['project']==row['project_id'] and bridge['project_token']==token and bridge['origin']=='fixture' and bridge['kind']=='issue' and bridge['content']==canonical(expected).decode() and bridge['sha256']==key,'Issue receipt link mismatch')
        else:
            key=_bridge_event_id(item,record['delivery_id'])
            bridge=conn.execute('SELECT project,head,status FROM provider_ci_events WHERE project_token=? AND provider=? AND event_id=?',(token,item['provider'],key)).fetchone()
            need(item['kind']=='ci' and row['proposal_id'] is None and row['bridge_event_id']==key and bridge is not None and bridge['project']==row['project_id'] and bridge['head']==item['head'] and bridge['status']==item['status'],'CI receipt link mismatch')
    except (KeyError,TypeError,AttributeError):
        raise ValueError('Malformed interoperability receipt') from None
    return {'receipt_id':row['id'],'delivery_id':record['delivery_id'],'item':item,'payload_sha256':record['payload_sha256'],
            'review_digest':row['review_digest'],'proposal_id':row['proposal_id'],'bridge_event_id':row['bridge_event_id'],'observed':row['observed']}


def ingest(conn,pid,token,*,provider,event,source,delivery_id,raw,review_digest,allow_import=False):
    need(allow_import is True,'Explicit local fixture import approval required')
    exact=preview(conn,pid,token,provider=provider,event=event,source=source,delivery_id=delivery_id,raw=raw)
    need(exact['review_digest']==review_digest,'Reviewed delivery changed')
    with mission._write(conn):
        return _ingest_reviewed_in_transaction(conn,pid,token,exact,'local','local-fixture-importer','operator')


def _ingest_reviewed_in_transaction(conn,pid,token,exact,org,actor,role):
    """Private to trusted entrypoints: exact must come from preview, identity from local auth."""
    need(conn.in_transaction,'caller-owned transaction required')
    provider=exact['item']['provider'];delivery_id=exact['delivery_id'];review_digest=exact['review_digest']
    body={k:v for k,v in exact.items() if k!='review_digest'}; item=body['item']; scope=body['scope_digest']
    project_picker.require_scope(conn,pid,token);need(body['store_digest']==_store_digest(conn),'Workspace changed since review');_schema(conn,create=True)
    old=conn.execute('SELECT * FROM interop_event_receipts WHERE scope_digest=? AND provider=? AND delivery_id=?',(scope,provider,delivery_id)).fetchone()
    if old:
        historic=_receipt(conn,old,token)
        need(historic['payload_sha256']==body['payload_sha256'] and historic['item']==item,'Delivery ID reused with different reviewed bytes')
        return {**historic,'duplicate':True}
    proposal=None; bridge=None
    if item['kind']=='issue':
        proposal=issue_bridge.stage_in_transaction(conn,pid,token,'fixture',_bridge_item(item),True)['id']
    else:
        bridge=_bridge_event_id(item,delivery_id)
        issue_bridge.ci_event_in_transaction(conn,pid,token,provider,bridge,item['head'],item['status'],True)
    rid=conn.execute('INSERT INTO interop_event_receipts(project_id,scope_digest,provider,delivery_id,review_digest,canonical_record,proposal_id,bridge_event_id,observed) VALUES(?,?,?,?,?,?,?,?,?)',
                     (pid,scope,provider,delivery_id,review_digest,canonical(body).decode(),proposal,bridge,int(time.time()))).lastrowid
    audit_ledger.append_in_transaction(conn,{'org_id':org,'project_id':pid,'scope_token':token},{
        'event_id':digest(canonical(['interop',scope,provider,delivery_id,review_digest])), 'actor_id':actor,'actor_role':role,
        'action':'receipt.attach','target_kind':'receipt','target_id':rid,'outcome':'committed'})
    row=conn.execute('SELECT * FROM interop_event_receipts WHERE id=?',(rid,)).fetchone()
    return {**_receipt(conn,row,token),'duplicate':False}


def list_receipts(conn,pid,token,*,limit=100):
    project_picker.require_scope(conn,pid,token);need(type(limit) is int and 1<=limit<=100,'Bounded receipt limit required')
    if not _schema(conn):return {'items':[],'external_write':False,'provider_authenticated':False}
    rows=conn.execute('SELECT * FROM interop_event_receipts WHERE project_id=? AND scope_digest=? ORDER BY id DESC LIMIT ?',(pid,_scope_digest(token),limit))
    return {'items':[_receipt(conn,r,token) for r in rows],'external_write':False,'provider_authenticated':False}


def _read_fixture(path):
    import os
    import stat
    need(isinstance(path,str) and os.path.isabs(path) and os.path.realpath(path)==os.path.abspath(path), 'Use an exact non-symlink absolute fixture path')
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    try:
        info=os.fstat(fd);need(stat.S_ISREG(info.st_mode) and 0<info.st_size<=LIMIT,'Bounded regular fixture required')
        with os.fdopen(fd,'rb',closefd=False) as handle: raw=handle.read(LIMIT+1)
        after=os.fstat(fd);need((info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns)==(after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns,after.st_ctime_ns) and len(raw)==info.st_size,'Fixture changed during read')
        return raw
    finally:os.close(fd)


def main(argv=None):
    import argparse
    import os
    import sys
    from contextlib import closing
    from agenthq import core
    p=argparse.ArgumentParser(description='Offline provider delivery receipts; no HTTP/webhook or provider API')
    p.add_argument('--db',required=True);p.add_argument('--project-id',required=True,type=int);p.add_argument('--project-token',required=True)
    sub=p.add_subparsers(dest='operation',required=True)
    for op in ('preview','import'):
        a=sub.add_parser(op);a.add_argument('--provider',required=True,choices=('github','gitlab','linear'));a.add_argument('--event',required=True);a.add_argument('--source',required=True);a.add_argument('--delivery-id',required=True);a.add_argument('--fixture',required=True)
        if op=='import':a.add_argument('--review-digest',required=True);a.add_argument('--approve',action='store_true')
    sub.add_parser('list');a=p.parse_args(argv)
    try:
        need(os.path.isabs(a.db) and os.path.isfile(a.db) and os.path.realpath(a.db)==os.path.abspath(a.db),'Existing exact non-symlink workspace database required')
        with closing(core.connect(a.db)) as conn:
            if a.operation=='list':result=list_receipts(conn,a.project_id,a.project_token)
            else:
                args=dict(provider=a.provider,event=a.event,source=a.source,delivery_id=a.delivery_id,raw=_read_fixture(a.fixture))
                result=preview(conn,a.project_id,a.project_token,**args) if a.operation=='preview' else ingest(conn,a.project_id,a.project_token,**args,review_digest=a.review_digest,allow_import=a.approve)
        print(json.dumps(result,sort_keys=True));return 0
    except (ValueError,OSError):
        print('Local delivery operation denied; inspect exact input and reviewed scope.',file=sys.stderr);return 2


if __name__=='__main__':
    raise SystemExit(main())
