"""Explicit owner-local shared handoffs, decisions and blockers, scoped by team_access.

Append-only revisions and atomic audit commitments. Existing worker messages and
knowledge nodes remain private local records until an authorized member explicitly
shares NEW text and links typed provenance. No delivery, execution or remote route.
"""
from contextlib import contextmanager
import hashlib
import re
import secrets
import time
import unicodedata

from . import audit_ledger, mission, runtime_manifest, team_access as teams, workspace_context
from .review_reports import canonical, load

SCHEMA=1
MARKER='team-coordination/1'
TABLE='team_coordination_events'
MAX_REVISIONS=64
MAX_PAGE=50
MAX_SCAN=100
MAX_JSON=32768
MAX_ITEMS=2000 # bounded project-local queue (not silent pruning)
KINDS=frozenset(('handoff','decision','blocker'))
PREF='notification_preference'
STATES={'handoff':frozenset(('pending','acknowledged','cancelled')),
        'decision':frozenset(('recorded','withdrawn')),
        'blocker':frozenset(('open','resolved','cancelled')),PREF:frozenset(('enabled','disabled'))}
_HEX32=re.compile(r'[a-f0-9]{32}\Z')
_HEX64=re.compile(r'[a-f0-9]{64}\Z')
_SHA=re.compile(r'(?:[a-f0-9]{40}|[a-f0-9]{64})\Z')
# Deliberately conservative for short shared plain text. Not DLP; operator must
# review every shared note. Don't accept credential-like/absolute-path payloads.
_PRIVATE=re.compile(r'(?i)(?:hqa_|hqi_|https?://|file:|ftp:|ssh:|s3:|://|\b[A-Za-z0-9_-]{32,}\b|(?:^|\s)(?:/[^\s/]|~[/\\]|[A-Za-z]:[\\/]|\\\\)|\b[^\s@]+@[^\s@]+\.[A-Za-z]{2,}\b)')
_EVENT_FIELDS={'schema','item_id','kind','revision','org_id','project_id','registration','store','author_id','actor_id','actor_role','state','title','note','recipient_id','source','notification','action','occurred_at','request_key','operation_digest','previous_hash'}
_DDL=(
    '''CREATE TABLE team_coordination_events(
        item_id TEXT NOT NULL,revision INTEGER NOT NULL,org_id TEXT NOT NULL,project_id INTEGER NOT NULL,
        registration_digest TEXT NOT NULL,store_digest TEXT NOT NULL,kind TEXT NOT NULL,state TEXT NOT NULL,
        request_key TEXT NOT NULL UNIQUE,operation_digest TEXT NOT NULL,event_hash TEXT NOT NULL UNIQUE,body TEXT NOT NULL,
        PRIMARY KEY(item_id,revision),CHECK(revision BETWEEN 1 AND 64)) WITHOUT ROWID''',
    'CREATE INDEX team_coordination_scope ON team_coordination_events(org_id,project_id,registration_digest,store_digest,kind,item_id,revision)',
    "CREATE TRIGGER team_coordination_no_update BEFORE UPDATE ON team_coordination_events BEGIN SELECT RAISE(ABORT,'coordination receipts are immutable'); END",
    "CREATE TRIGGER team_coordination_no_delete BEFORE DELETE ON team_coordination_events BEGIN SELECT RAISE(ABORT,'coordination receipts are retained'); END",
    """CREATE TRIGGER team_coordination_no_replace BEFORE INSERT ON team_coordination_events WHEN EXISTS(
       SELECT 1 FROM team_coordination_events WHERE (item_id=NEW.item_id AND revision=NEW.revision) OR request_key=NEW.request_key OR event_hash=NEW.event_hash)
       BEGIN SELECT RAISE(ABORT,'coordination receipt cannot be replaced'); END""",
)
_OBJECTS={'team_coordination_events','team_coordination_scope','team_coordination_no_update','team_coordination_no_delete','team_coordination_no_replace'}


class CoordinationError(ValueError):
    """Fixed safe reason; no raw credential, source text or foreign IDs."""


def need(ok,msg='invalid coordination request'):
    if not ok:raise CoordinationError(msg)


def _int(v,lo=1,hi=2**63-1):return type(v) is int and lo<=v<=hi


def _hex(v,shape):return type(v) is str and shape.fullmatch(v) is not None


def _hash(v):return hashlib.sha256(canonical(v)).hexdigest()


def _text(v,maximum,credential=None,token=None,required=True):
    need(type(v) is str and len(v)<=maximum and all(not unicodedata.category(c).startswith('C') or c in '\n\t' for c in v),'invalid shared plain text')
    v=v.strip()
    need((not required or bool(v)) and '<' not in v and '>' not in v and not workspace_context._SECRET.search(v) and not _PRIVATE.search(v)
         and (credential is None or credential not in v) and (token is None or token not in v),'possible private material in shared text')
    return v


def _source_spec(value):
    need(type(value) is dict and value.get('kind') in ('task','worker_message','decision_node') and _int(value.get('id')),
         'exact recorded source required')
    expected={'kind','id'}
    if value['kind']=='task' and 'artifact_id' in value:
        need(value['artifact_id'] is None or _int(value['artifact_id']),'invalid artifact reference');expected.add('artifact_id')
    need(set(value)==expected,'invalid source reference')
    return dict(value)


@contextmanager
def _write(conn):
    need(not conn.in_transaction,'coordination requires owning write transaction');conn.execute('BEGIN IMMEDIATE')
    try:yield;conn.commit()
    except BaseException:conn.rollback();raise


@contextmanager
def _read(conn):
    own=not conn.in_transaction
    if own:conn.execute('BEGIN')
    try:yield
    finally:
        if own:conn.rollback()


def _ready(conn):
    marker=conn.execute('SELECT value FROM meta WHERE key=?',(MARKER,)).fetchone()
    objects={r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE name LIKE 'team_coordination_%'")}
    need((not marker and not objects) or (marker and marker[0]=='1' and objects==_OBJECTS),'incomplete coordination storage')
    return bool(marker)


def _init(conn):
    if _ready(conn):return
    for ddl in _DDL:conn.execute(ddl)
    conn.execute('INSERT INTO meta VALUES (?,?)',(MARKER,'1'))


def _auth(conn,credential,org,pid,token,permission):
    now=int(time.time())
    principal=teams.authorize_in_transaction(conn,credential,org,permission,project_id=pid,scope_token=token,now=now)
    scope={'org_id':org,'project_id':pid,'scope_token':token}
    return principal,scope,runtime_manifest._store_identity(conn),now


def _where(principal,store):return (principal['org_id'],principal['project_id'],principal['registration_digest'],store)


_SCOPE='org_id=? AND project_id=? AND registration_digest=? AND store_digest=?'


def _active_recipient(conn,principal,member):
    if not _hex(member,_HEX32):return False
    row=conn.execute('''SELECT g.role FROM team_access_members m JOIN team_access_grants g ON m.member_id=g.member_id
                     WHERE m.member_id=? AND m.org_id=? AND m.state='active' AND g.registration_digest=? AND g.active=1''',
                     (member,principal['org_id'],principal['registration_digest'])).fetchone()
    return bool(row and row[0] in teams.PROJECT_PERMISSIONS and 'project.read' in teams.PROJECT_PERMISSIONS[row[0]])


def _task(conn,pid,token,tid):
    row=conn.execute('''SELECT t.id,t.mission_id,t.status,m.project_id,m.base_sha FROM mission_tasks t
                     JOIN missions m ON m.id=t.mission_id WHERE t.id=? AND m.project_id=?''',(tid,pid)).fetchone()
    need(row and mission._attestation_binding_current(conn,row['mission_id'],pid,token),'source not in current project registration')
    return dict(row)


def _attempt(conn,tid,aid=None):
    sql='SELECT id,task_id,checkpoint_sha,status FROM mission_attempts WHERE task_id=?'
    row=conn.execute(sql+' AND id=?' if aid is not None else sql+' ORDER BY id DESC LIMIT 1',
                     (tid,aid) if aid is not None else (tid,)).fetchone()
    if aid is not None:need(row is not None,'source attempt not in source task')
    if not row:return None
    result=dict(row)
    need(not result['checkpoint_sha'] or _hex(result['checkpoint_sha'],_SHA),'invalid recorded checkpoint')
    result['checkpoint_sha']=result['checkpoint_sha'] or None
    return result


def _node(conn,pid,token,nid,kind):
    row=conn.execute('SELECT * FROM workspace_nodes WHERE id=? AND project_id=? AND scope_token=? AND kind=?',(nid,pid,token,kind)).fetchone()
    need(row is not None and ('immune_fingerprint' not in row.keys() or row['immune_fingerprint'] is None),'source not in current project registration');return dict(row)


def _bounded_source_text(value,maximum):
    # Stored source text may be private. Hash exact bytes only; never copy it to
    # shared body/response. Bound lengths before hashing, fail damaged metadata.
    need(type(value) is str and len(value)<=maximum,'invalid recorded source metadata');return value


def _artifact(conn,pid,token,aid,attempt):
    if aid is None:return None
    need(attempt is not None and _hex(attempt['checkpoint_sha'],_SHA),'artifact requires recorded checkpoint')
    row=_node(conn,pid,token,aid,'artifact')
    need(row['commit_sha']==attempt['checkpoint_sha'],'artifact does not match recorded checkpoint')
    raw=_bounded_source_text(row['file_json'],4096);meta=load(raw.encode())
    need(type(meta) is dict and set(meta)=={'path','role','blob','bytes','sha256'} and meta['role']=='allowed' and _hex(meta['blob'],_SHA)
         and _hex(meta['sha256'],_HEX64) and _int(meta['bytes'],0,workspace_context.FILE_LIMIT),'invalid recorded artifact metadata')
    workspace_context.path_value(meta['path'])
    return {'id':aid,'commit_sha':row['commit_sha'], 'metadata_digest':_hash(['recorded-artifact',row['id'],row['commit_sha'],meta])}


def _source(conn,pid,token,spec):
    spec=_source_spec(spec);kind=spec['kind'];nid=spec['id']
    if kind=='decision_node':
        n=_node(conn,pid,token,nid,'decision')
        need(n['commit_sha'] is None and n['file_json'] is None,'invalid recorded decision')
        raw=[_bounded_source_text(n['title'],256),_bounded_source_text(n['body'],8192),n['created_at']]
        return {'spec':spec,'task_id':None,'mission_id':None,'attempt_id':None,'checkpoint_sha':None,'artifact':None,
                'origin':'operator_recorded_decision','source_fingerprint':_hash(['decision',nid,raw]),'current_at_recording':True}
    if kind=='worker_message':
        row=conn.execute('SELECT * FROM workspace_messages WHERE id=? AND project_id=? AND scope_token=?',(nid,pid,token)).fetchone()
        need(row and row['kind'] in ('handoff','question','blocker'),'source not in current project registration')
        t=_task(conn,pid,token,row['sender_task']);recipient=_task(conn,pid,token,row['recipient_task'])
        need(t['id']!=recipient['id'],'invalid recorded message')
        attempt=_attempt(conn,t['id'],row['sender_attempt']);latest=_attempt(conn,t['id'])
        artifact=_artifact(conn,pid,token,row['artifact_id'],attempt)
        facts=[row['id'],row['sender_task'],row['sender_attempt'],row['recipient_task'],row['kind'],
               _bounded_source_text(row['title'],256),_bounded_source_text(row['note'],4096),row['created_at'],attempt,artifact]
        return {'spec':spec,'task_id':t['id'],'mission_id':t['mission_id'],'attempt_id':attempt['id'],'checkpoint_sha':attempt['checkpoint_sha'],
                'artifact':artifact,'origin':'worker_recorded_message','source_fingerprint':_hash(['message',facts]),
                'current_at_recording':bool(latest and latest['id']==attempt['id'])}
    t=_task(conn,pid,token,nid);attempt=_attempt(conn,nid);artifact=_artifact(conn,pid,token,spec.get('artifact_id'),attempt)
    return {'spec':spec,'task_id':nid,'mission_id':t['mission_id'],'attempt_id':attempt['id'] if attempt else None,
            'checkpoint_sha':attempt['checkpoint_sha'] if attempt else None,'artifact':artifact,'origin':'recorded_mission_task',
            'source_fingerprint':_hash(['task',t,attempt,artifact]),'current_at_recording':True}


def _current_source(conn,scope,saved):
    try:
        observed=_source(conn,scope['project_id'],scope['scope_token'],saved['spec'])
        return observed['source_fingerprint']==saved['source_fingerprint'] and observed['current_at_recording'] is True
    except (ValueError,TypeError,KeyError,UnicodeError):return False


def _public_source(conn,scope,saved):
    if saved is None:return None
    return {'kind':saved['spec']['kind'],'source_id':saved['spec']['id'],'origin':saved['origin'],'task_id':saved['task_id'],
            'mission_id':saved['mission_id'],'attempt_id':saved['attempt_id'],'checkpoint_sha':saved['checkpoint_sha'],
            'artifact_id':saved['artifact']['id'] if saved['artifact'] else None,'artifact_content_verified':False,
            'current_at_recording':saved['current_at_recording'],'source_current':_current_source(conn,scope,saved)}


def _request(principal,store,token,request_id,operation):
    need(_hex(request_id,_HEX32) and request_id!=token,'opaque request ID required')
    return _hash(['coordination/request/1',*_where(principal,store),principal['actor_id'],request_id]),_hash(['coordination/operation/1',operation])


def _genesis(p,store,item):return _hash(['coordination/genesis/1',*_where(p,store),item])


def _audit_id(event_hash):
    eid=_hash(['coordination/audit/1',event_hash])
    return _hash(['coordination/audit/retry/1',eid]) if eid.startswith(teams.ROLE_EVENT_PREFIX) else eid


def _audit_event(body,event_hash):
    action='workspace.create' if body['revision']==1 else 'workspace.update'
    return {'event_id':_audit_id(event_hash),'actor_id':body['actor_id'],'actor_role':body['actor_role'],
            'action':action,'target_kind':'workspace','target_id':event_hash,'outcome':'committed'}


def _audit_check(conn,scope,body,event_hash):
    normalized=audit_ledger._scope(scope);stream=audit_ledger._stream_id(normalized)
    audit_ledger._bound(conn,scope,normalized,live=True)
    head,_=audit_ledger._tail(conn,normalized)
    row=conn.execute('SELECT * FROM audit_ledger_events WHERE stream_id=? AND event_id=?',(stream,_audit_id(event_hash))).fetchone()
    need(row is not None,'coordination audit commitment missing')
    rec=audit_ledger._row_record(row,normalized)
    need(rec['seq']<=head and rec['event']==_audit_event(body,event_hash) and rec['occurred_at']==body['occurred_at'],'coordination audit commitment changed')
    audit_ledger._check_record(rec,normalized,rec['seq'],audit_ledger._hash_at(conn,normalized,rec['seq']-1))


def _source_shape(saved):
    need(type(saved) is dict and set(saved)=={'spec','task_id','mission_id','attempt_id','checkpoint_sha','artifact','origin','source_fingerprint','current_at_recording'},'invalid recorded provenance')
    _source_spec(saved['spec'])
    need(saved['origin'] in ('operator_recorded_decision','worker_recorded_message','recorded_mission_task') and _hex(saved['source_fingerprint'],_HEX64)
         and type(saved['current_at_recording']) is bool and all(saved[k] is None or _int(saved[k]) for k in ('task_id','mission_id','attempt_id'))
         and (saved['checkpoint_sha'] is None or _hex(saved['checkpoint_sha'],_SHA)),'invalid recorded provenance')
    artifact=saved['artifact']
    if artifact is not None:
        need(type(artifact) is dict and set(artifact)=={'id','commit_sha','metadata_digest'} and _int(artifact['id']) and _hex(artifact['commit_sha'],_SHA)
             and artifact['commit_sha']==saved['checkpoint_sha'] and _hex(artifact['metadata_digest'],_HEX64),'invalid recorded artifact provenance')


def _body_shape(b,scope):
    need(b['schema']==SCHEMA and _hex(b['item_id'],_HEX32) and _int(b['revision'],1,MAX_REVISIONS)
         and type(b['kind']) is str and b['kind'] in STATES and type(b['state']) is str and b['state'] in STATES[b['kind']]
         and _hex(b['author_id'],_HEX32) and _hex(b['actor_id'],_HEX32) and b['actor_role'] in teams.ROLES
         and (b['recipient_id'] is None or _hex(b['recipient_id'],_HEX32)) and _int(b['occurred_at'],0,teams.MAX_TIMESTAMP)
         and all(_hex(b[k],_HEX64) for k in ('registration','store','request_key','operation_digest','previous_hash')),'invalid coordination receipt')
    if b['kind']==PREF:
        need(b['source'] is None and b['recipient_id'] is None and b['action']=='preference' and b['author_id']==b['actor_id'] and b['title']==b['note']=='','invalid notification preference')
    else:
        _source_shape(b['source']);_text(b['title'],160,token=scope['scope_token']);_text(b['note'],1024,token=scope['scope_token'])
        need(b['action'] in ('create','acknowledge','resolve','reopen','withdraw','revise','assign'),'invalid coordination action')
    n=b['notification'];need(type(n) is dict and set(n)=={'requested','recipient_opted_in_at_recording','preference_revision','delivery'}
         and n['delivery']=='not_sent' and type(n['requested']) is bool and type(n['recipient_opted_in_at_recording']) is bool
         and (n['preference_revision'] is None or _int(n['preference_revision'],1,MAX_REVISIONS))
         and (not n['recipient_opted_in_at_recording'] or n['requested'] and n['preference_revision'] is not None),'invalid notification intent')


def _decode(conn,scope,row,previous,number):
    need(type(row['body']) is str and len(row['body'])<=MAX_JSON,'invalid coordination receipt')
    b=load(row['body'].encode());need(type(b) is dict and set(b)==_EVENT_FIELDS and canonical(b).decode()==row['body'],'invalid coordination receipt')
    for key,column in (('item_id','item_id'),('revision','revision'),('org_id','org_id'),('project_id','project_id'),('registration','registration_digest'),('store','store_digest'),('kind','kind'),('state','state'),('request_key','request_key'),('operation_digest','operation_digest')):
        need(b[key]==row[column],'coordination receipt identity changed')
    _body_shape(b,scope)
    need(b['revision']==number and b['previous_hash']==previous and _hash(['coordination/event/1',b])==row['event_hash'],'coordination revision changed')
    _audit_check(conn,scope,b,row['event_hash'])
    return b,row['event_hash']


def _history(conn,principal,scope,store,item):
    need(_hex(item,_HEX32),'invalid item identifier')
    rows=conn.execute('SELECT * FROM '+TABLE+' WHERE '+_SCOPE+' AND item_id=? ORDER BY revision LIMIT ?',(*_where(principal,store),item,MAX_REVISIONS+1)).fetchall()
    need(len(rows)<=MAX_REVISIONS,'coordination history too large')
    prev=_genesis(principal,store,item);result=[]
    for i,r in enumerate(rows,1):
        body,prev=_decode(conn,scope,r,prev,i)
        if i>1:
            first=result[0][0]
            need((body['kind'],body['author_id'],body['source'])==(first['kind'],first['author_id'],first['source']),'coordination source or author changed')
        result.append((body,prev))
    return result


def _public(conn,principal,scope,b,hash_value,*,replayed=False):
    return {'item_id':b['item_id'],'kind':b['kind'],'revision':b['revision'],'receipt_digest':hash_value,
            'state':b['state'],'author_id':b['author_id'],'actor_id':b['actor_id'],'actor_role':b['actor_role'],
            'title':b['title'],'note':b['note'],'recipient_id':b['recipient_id'],
            'recipient_current':_active_recipient(conn,principal,b['recipient_id']) if b['recipient_id'] else None,
            'source':_public_source(conn,scope,b['source']),'notification':b['notification'],
            'occurred_at':b['occurred_at'],'action':b['action'],'replayed':replayed,'receipt_verified':True,
            'task_verified_or_executed':False,'outbound_delivered':False}


def _replay(conn,principal,scope,store,request,digest):
    row=conn.execute('SELECT item_id,revision,operation_digest FROM '+TABLE+' WHERE '+_SCOPE+' AND request_key=?',(*_where(principal,store),request)).fetchone()
    if not row:return None
    need(row['operation_digest']==digest,'request ID already used for a different operation')
    chain=_history(conn,principal,scope,store,row['item_id']);need(len(chain)>=row['revision'],'coordination replay missing')
    b,h=chain[row['revision']-1]
    need(b['request_key']==request and b['actor_id']==principal['actor_id'],'coordination replay identity changed')
    return _public(conn,principal,scope,b,h,replayed=True)


def _pref_item(p,store,member):return _hash(['coordination/notification-pref/1',*_where(p,store),member])[:32]


def _notification(conn,p,scope,store,recipient,requested):
    need(type(requested) is bool,'notification intent must be explicit boolean')
    need(not requested or recipient is not None,'notification needs a recipient')
    opt=False;rev=None
    if requested and _active_recipient(conn,p,recipient):
        chain=_history(conn,p,scope,store,_pref_item(p,store,recipient))
        if chain:
            pref=chain[-1][0]
            need(pref['kind']==PREF and pref['author_id']==recipient,'notification preference identity changed')
            opt=pref['state']=='enabled';rev=pref['revision']
    return {'requested':requested,'recipient_opted_in_at_recording':opt,'preference_revision':rev,'delivery':'not_sent'}


def _append(conn,p,scope,store,now,item,kind,author,state,title,note,recipient,source,notification,action,request,op,chain):
    rev=len(chain)+1;need(rev<=MAX_REVISIONS,'coordination revision limit')
    prev=chain[-1][1] if chain else _genesis(p,store,item)
    b={'schema':SCHEMA,'item_id':item,'kind':kind,'revision':rev,'org_id':p['org_id'],'project_id':p['project_id'],
       'registration':p['registration_digest'],'store':store,'author_id':author,'actor_id':p['actor_id'],'actor_role':p['role'],
       'state':state,'title':title,'note':note,'recipient_id':recipient,'source':source,'notification':notification,
       'action':action,'occurred_at':now,'request_key':request,'operation_digest':op,'previous_hash':prev}
    raw=canonical(b).decode();need(len(raw)<=MAX_JSON,'coordination receipt too large')
    h=_hash(['coordination/event/1',b]);conn.execute('INSERT INTO '+TABLE+' VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
        (item,rev,*_where(p,store),kind,state,request,op,h,raw))
    audit_ledger.append_in_transaction(conn,scope,_audit_event(b,h),occurred_at=now)
    return _public(conn,p,scope,b,h)


def _recipient(conn,p,kind,author,recipient):
    if recipient is None:
        need(kind!='handoff','handoff recipient required')
    else:
        need(_active_recipient(conn,p,recipient),'recipient lacks current project grant')
        need(kind!='handoff' or recipient!=author,'handoff must have a different recipient')
    return recipient


def create(conn,credential,org_id,project_id,scope_token,*,kind,source,title,note,recipient_id=None,request_id,notify=False,allow_share=False):
    need(allow_share is True,'explicit project sharing required')
    need(type(kind) is str and kind in KINDS,'unknown shared record type');spec=_source_spec(source)
    title=_text(title,160,credential,scope_token);note=_text(note,1024,credential,scope_token)
    need(type(notify) is bool,'notification intent must be explicit boolean')
    with _write(conn):
        p,scope,store,now=_auth(conn,credential,org_id,project_id,scope_token,'mission.write')
        _init(conn);request,op=_request(p,store,scope_token,request_id,['create',kind,spec,title,note,recipient_id,notify])
        existing=_replay(conn,p,scope,store,request,op)
        if existing:return existing
        _recipient(conn,p,kind,p['actor_id'],recipient_id)
        provenance=_source(conn,project_id,scope_token,spec)
        count=conn.execute('SELECT count(*) FROM (SELECT 1 FROM '+TABLE+' WHERE '+_SCOPE+' AND revision=1 AND kind<>? LIMIT ?)',(*_where(p,store),PREF,MAX_ITEMS+1)).fetchone()[0]
        need(count<MAX_ITEMS,'coordination project item limit')
        notification=_notification(conn,p,scope,store,recipient_id,notify)
        return _append(conn,p,scope,store,now,secrets.token_hex(16),kind,p['actor_id'],{'handoff':'pending','decision':'recorded','blocker':'open'}[kind],title,note,recipient_id,provenance,notification,'create',request,op,[])


def transition(conn,credential,org_id,project_id,scope_token,*,item_id,expected_revision,action,request_id,title=None,note=None,recipient_id=None,notify=False,allow_change=False):
    need(allow_change is True,'explicit coordination change required')
    need(_hex(item_id,_HEX32) and _int(expected_revision,1,MAX_REVISIONS) and action in ('acknowledge','resolve','reopen','withdraw','revise','assign'),'invalid coordination transition')
    need(type(notify) is bool,'notification intent must be explicit boolean')
    if action=='revise':
        title=_text(title,160,credential,scope_token);note=_text(note,1024,credential,scope_token)
    else:need(title is None and note is None,'unexpected shared text')
    if action!='assign':need(recipient_id is None and not notify,'unexpected assignment or notification')
    with _write(conn):
        p,scope,store,now=_auth(conn,credential,org_id,project_id,scope_token,'project.read' if action=='acknowledge' else 'mission.write')
        need(_ready(conn),'shared item unavailable')
        request,op=_request(p,store,scope_token,request_id,['transition',item_id,expected_revision,action,title,note,recipient_id,notify])
        replay=_replay(conn,p,scope,store,request,op)
        if replay:return replay
        chain=_history(conn,p,scope,store,item_id);need(chain and chain[-1][0]['kind'] in KINDS,'shared item unavailable')
        b=chain[-1][0];need(b['revision']==expected_revision,'coordination revision changed')
        kind,state,author,recipient=b['kind'],b['state'],b['author_id'],b['recipient_id']
        owns=p['actor_id']==author or p['role']=='admin';responsible=owns or p['actor_id']==recipient
        if action=='acknowledge':
            need(kind=='handoff' and state=='pending' and p['actor_id']==recipient and p['actor_id']!=author,'only current handoff recipient can acknowledge');state='acknowledged'
        elif action=='resolve':need(kind=='blocker' and state=='open' and responsible,'blocker resolution denied');state='resolved'
        elif action=='reopen':need(kind=='blocker' and state=='resolved' and responsible,'blocker reopen denied');state='open'
        elif action=='withdraw':
            need(owns and (kind,state) in (('handoff','pending'),('blocker','open'),('decision','recorded')),'withdraw denied');state='withdrawn' if kind=='decision' else 'cancelled'
        elif action=='revise':need(owns and (kind,state) in (('handoff','pending'),('blocker','open'),('decision','recorded')),'revision denied')
        elif action=='assign':
            need(owns and (kind,state) in (('handoff','pending'),('blocker','open')),'assignment denied')
            recipient=_recipient(conn,p,kind,author,recipient_id)
        notification=_notification(conn,p,scope,store,recipient,notify)
        # Revision changes never execute or change linked worker task/proof.
        return _append(conn,p,scope,store,now,item_id,kind,author,state,title if action=='revise' else b['title'],
                       note if action=='revise' else b['note'],recipient,b['source'],notification,action,request,op,chain)


def set_notifications(conn,credential,org_id,project_id,scope_token,*,enabled,expected_revision,request_id,allow_change=False):
    need(allow_change is True and type(enabled) is bool and _int(expected_revision,0,MAX_REVISIONS),'explicit notification preference required')
    with _write(conn):
        p,scope,store,now=_auth(conn,credential,org_id,project_id,scope_token,'project.read');_init(conn)
        request,op=_request(p,store,scope_token,request_id,['notification_preference',enabled,expected_revision]);replay=_replay(conn,p,scope,store,request,op)
        if replay:return replay
        actor=p['actor_id'];item=_pref_item(p,store,actor);chain=_history(conn,p,scope,store,item)
        need(len(chain)==expected_revision and (not chain or chain[-1][0]['kind']==PREF and chain[-1][0]['author_id']==actor),'notification preference revision changed')
        return _append(conn,p,scope,store,now,item,PREF,actor,'enabled' if enabled else 'disabled','', '',None,None,
                       {'requested':False,'recipient_opted_in_at_recording':False,'preference_revision':None,'delivery':'not_sent'},'preference',request,op,chain)


def notification_preference(conn,credential,org_id,project_id,scope_token):
    with _read(conn):
        p,scope,store,_=_auth(conn,credential,org_id,project_id,scope_token,'project.read')
        chain=_history(conn,p,scope,store,_pref_item(p,store,p['actor_id'])) if _ready(conn) else []
        if chain:
            b,h=chain[-1];need(b['kind']==PREF and b['author_id']==p['actor_id'],'notification preference identity changed')
            return {'enabled':b['state']=='enabled','revision':b['revision'],'receipt_digest':h,'outbound_delivered':False}
        return {'enabled':False,'revision':0,'receipt_digest':None,'outbound_delivered':False}


def history(conn,credential,org_id,project_id,scope_token,*,item_id):
    with _read(conn):
        p,scope,store,_=_auth(conn,credential,org_id,project_id,scope_token,'project.read')
        need(_ready(conn),'shared item unavailable');chain=_history(conn,p,scope,store,item_id)
        need(chain and chain[-1][0]['kind'] in KINDS,'shared item unavailable')
        return {'revisions':[_public(conn,p,scope,b,h) for b,h in chain],'current_revision':len(chain),'complete':True}


def list_items(conn,credential,org_id,project_id,scope_token,*,kind=None,state=None,recipient_me=False,before=None,limit=25):
    need(kind is None or type(kind) is str and kind in KINDS,'invalid queue kind')
    need(state is None or type(state) is str and state in (STATES[kind] if kind else set().union(*(STATES[k] for k in KINDS))),'invalid queue state')
    need(type(recipient_me) is bool and _int(limit,1,MAX_PAGE) and (before is None or _hex(before,_HEX32)),'invalid queue filter')
    with _read(conn):
        p,scope,store,_=_auth(conn,credential,org_id,project_id,scope_token,'project.read')
        if not _ready(conn):return {'items':[],'next_before':None,'complete':True,'scope':'local_authenticated_project'}
        # Item IDs are opaque stable random IDs, sorted lexicographically rather
        # than falsely claiming chronological order. Cursor is a selector only.
        if before is not None:need(conn.execute('SELECT 1 FROM '+TABLE+' WHERE '+_SCOPE+' AND item_id=? AND kind<>? LIMIT 1',(*_where(p,store),before,PREF)).fetchone(),'queue cursor unavailable')
        sql='SELECT item_id FROM '+TABLE+' WHERE '+_SCOPE+' AND kind<>? AND revision=1';args=[*_where(p,store),PREF]
        if kind is not None:sql+=' AND kind=?';args.append(kind)
        if before is not None:sql+=' AND item_id<?';args.append(before)
        # Bounded selector scan. Filters may yield an empty page with a next
        # cursor; that is incomplete, not evidence that the queue is empty.
        ids=conn.execute(sql+' ORDER BY item_id DESC LIMIT ?',(*args,MAX_SCAN+1)).fetchall()
        items=[];last=None;examined=0
        for row in ids[:MAX_SCAN]:
            if len(items)>=limit:break
            chain=_history(conn,p,scope,store,row['item_id']);need(chain,'shared item unavailable');b,h=chain[-1]
            last=row['item_id'];examined+=1
            if state is not None and b['state']!=state:continue
            if recipient_me and b['recipient_id']!=p['actor_id']:continue
            items.append(_public(conn,p,scope,b,h))
        more=examined<len(ids)
        return {'items':items,'next_before':last if more else None,'complete':not more,'scope':'local_authenticated_project'}
