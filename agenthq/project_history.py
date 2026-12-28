"""One read-only local project history model, not an authorization service.

Legacy board/journal/session rows have current project associations, not
creation-time registration attestations. Mission/attempt/evidence rows require
exact immutable mission bindings. No filesystem reads, Git calls, provider
requests, transcripts, raw commands or private execution/session identifiers.
"""
import base64
from collections import Counter
from contextlib import contextmanager
from datetime import date, datetime, timezone
import hashlib
import hmac
import json
import math
import re
import secrets
import time
from itertools import islice
import unicodedata

from . import core, mission, project_picker, providers, run_monitor, runtime_manifest, usage_ledger, workbench
from .review_reports import canonical, load
from .agent_history_contract import STREAMS, HISTORY_FILTERS

SCHEMA = 1
MAX_LIMIT = 100
MAX_CURSOR = 2048
MISSION_STATES = ('queued','running','review','verified','interrupted','failed','blocked')
ATTEMPT_STATES = ('running','review','verified','interrupted','failed','blocked')
DATE_FIELDS = {'tasks':'created_at','journal':'ts','sessions':'started_at','missions':'created_at',
               'mission_tasks':'created_at','runs':'created_at','proofs':'created_at',
               'usage_imports':'reported_at','usage_native':'recorded_at'}
NAIVE_STREAMS = frozenset(('tasks','journal','sessions'))
STATE_FIELDS = {'tasks':core.TASK_STATUSES,'missions':MISSION_STATES,'mission_tasks':MISSION_STATES,
                'runs':ATTEMPT_STATES,'sessions':('open','ended'),'proofs':('passed','failed','unknown')}
PROVIDER_STREAMS = frozenset(('sessions','runs','usage_imports','usage_native'))
# Heuristic defense for *owner-maintained local* labels only, not a DLP engine.
# Reject entire suspicious value rather than emitting partial token/path text.
_PRIVATE = re.compile(r'''(?ix)
    (?:\b(?:api[ _-]?key|access[ _-]?key|secret|token|password|passwd|authorization|credential|private[ _-]?key|bearer|session[_ -]?id)\b
     |(?:парол[ья]|секрет|токен|ключ[ ]?доступа)
     |\b(?:sk|rk|pk)[_-](?:live[_-]|test[_-]|proj[_-])?[A-Za-z0-9_-]{8,}
     |\b(?:gh[pousr]_|github_pat_|xox[baprs]-|hqa_|hqi_|AKIA|ASIA)[A-Za-z0-9_-]{8,}
     |\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+
     |(?:https?://|file:|ftp:|ssh:|s3:|://)
     |(?:^|[\s\[\](){},:='"<>])(?:/[^\s/]|//|~[/\\]|[A-Za-z]:[\\/]|\\\\)
     |\b[^\s@]+@[^\s@]+\.[A-Za-z]{2,}\b
     |\b[A-Za-z0-9_-]{28,}\b
     |\b[A-Za-z_][A-Za-z0-9_]*\s*[:=]\s*[A-Za-z0-9+/_-]{12,}
    )''')
_ID = re.compile(r'[a-z0-9][a-z0-9_.-]{0,40}\Z')
_SHA = re.compile(r'(?:[a-f0-9]{40}|[a-f0-9]{64})\Z')
_DIGEST = re.compile(r'[a-f0-9]{64}\Z')
_TOKEN = re.compile(r'[a-f0-9]{32}\Z')
_TIMESTAMP = re.compile(r'\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}\Z')
_CURSOR_FIELDS = frozenset(('schema','binding','at','snapshot','after','mac'))
_CURSOR_KEY = secrets.token_bytes(32)  # process-local, never persisted/exported


def _need(test,message='Invalid project history request.'):
    if not test:raise ValueError(message)


def _same(a,b):
    return type(a) is str and type(b) is str and a.isascii() and b.isascii() and hmac.compare_digest(a,b)


def _digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def _int(value, minimum=0, maximum=2**63-1):
    return type(value) is int and minimum<=value<=maximum


def _number(value):
    return value if type(value) in (float,int) and math.isfinite(value) and 0<=value<=4102444800 else None


def _text_stamp(value):
    if type(value) is str and len(value)==16:
        value += ':00'
    if type(value) is str and _TIMESTAMP.fullmatch(value):
        try:datetime.fromisoformat(value);return value
        except ValueError:pass
    return None


def _day(value):
    if type(value) is not str or not re.fullmatch(r'\d{4}-\d{2}-\d{2}',value):return None
    try:return date.fromisoformat(value).isoformat()
    except ValueError:return None


def _date_for(stream,value):
    if stream in NAIVE_STREAMS:
        stamp=_text_stamp(value)
        return stamp[:10] if stamp else None
    value=_number(value)
    return datetime.fromtimestamp(value,timezone.utc).date().isoformat() if value is not None else None


def _preview(value,limit=160):
    # No multiline dumps or path-like/credential-like content. Scan the entire
    # bounded field before truncating; arbitrary plaintext is never proof of
    # absence of a secret. This is local display text, NOT for remote exports.
    if type(value) is not str or not value.strip() or len(value)>2048 or any(unicodedata.category(c).startswith('C') for c in value) or _PRIVATE.search(value):
        return None
    value=value.strip()
    return value if len(value)<=limit else value[:limit-1].rstrip()+'…'


def _enum(value, choices, default='unknown'):
    return value if type(value) is str and value in choices else default


def _provider(value):
    return value if type(value) is str and _ID.fullmatch(value) and not _PRIVATE.search(value) else 'unknown'


def _sha(value):
    return value if type(value) is str and _SHA.fullmatch(value) else None


@contextmanager
def _snapshot(conn):
    own=not conn.in_transaction
    if own:conn.execute('BEGIN')
    try:yield
    finally:
        if own:conn.rollback()


def _registration(conn,pid,token):
    _need(type(token) is str and _TOKEN.fullmatch(token),'Exact project registration required.')
    project_picker.require_scope(conn,pid,token)
    return runtime_manifest._store_identity(conn),mission._attestation_scope_digest(pid,token)


def _exists(conn,table):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone() is not None


def _bound(conn,pid,scope_digest):
    # Alias m is always supplied by this module's fixed SQL. Do not infer a
    # legacy mission's historical registration, nor silently rebind it on read.
    if not mission._attestation_binding_schema(conn):return '1=0',()
    return ('''EXISTS (SELECT 1 FROM mission_attestation_bindings b
               WHERE b.mission_id=m.id AND b.project_id=m.project_id AND b.scope_digest=?)''',(scope_digest,))


def _runtime(row,at):
    start,end,ping=(_number(row[k]) for k in ('runtime_start','runtime_end','runtime_ping'))
    # This is observed metadata only; lease and process liveness are separate.
    if start is None:return {'health':'unobserved','started_at':None,'last_ping_at':None,'ended_at':None,'exit_code':None}
    if end is not None and end<start:end=None
    if ping is not None and ping<start:ping=None
    return {'health':'ended' if end is not None else 'recent' if ping is not None and 0<=at-ping<=run_monitor.STALE_AFTER else 'stale',
            'started_at':start,'last_ping_at':ping,'ended_at':end,
            'exit_code':row['exit_code'] if end is not None and type(row['exit_code']) is int else None}


def _profile(raw):
    if type(raw) is str and len(raw)<=4096:
        try:
            p=providers.validate_profile(load(raw.encode()))
            return {'provider':p['provider'],'model':_preview(p['model'],128),'role':p['role'],'effort':p['effort'] or None}
        except (ValueError,TypeError,UnicodeError):pass
    return {'provider':'unknown','model':None,'role':None,'effort':None}


def _items(conn,pid,token,scope_digest,stream,at):
    """Yield typed display rows in stable newest recorded ID/order, scoped first."""
    if stream=='tasks':
        for r in conn.execute('''SELECT t.id,t.title,t.status,t.priority,t.due,t.created_at,t.started_at,t.done_at,t.revision,
                     CASE WHEN parent.project_id=t.project_id THEN parent.id END AS parent_id
                     FROM tasks t LEFT JOIN tasks parent ON parent.id=t.parent_id
                     WHERE t.project_id=? ORDER BY t.id DESC''',(pid,)):
            yield dict(id=r['id'],title=_preview(r['title']) or 'Task #%s'%r['id'],status=_enum(r['status'],core.TASK_STATUSES),
                       priority=r['priority'] if _int(r['priority'],0,3) else None,due=_day(r['due']),parent_id=r['parent_id'],
                       revision=r['revision'] if _int(r['revision']) else None,created_at=_text_stamp(r['created_at']),
                       started_at=_text_stamp(r['started_at']),done_at=_text_stamp(r['done_at']))
        return
    if stream=='journal':
        for r in conn.execute('''SELECT e.id,e.ts,e.kind,e.text,e.actor,CASE WHEN t.project_id=e.project_id THEN t.id END AS task_id
                  FROM entries e LEFT JOIN tasks t ON t.id=e.task_id WHERE e.project_id=? ORDER BY e.id DESC''',(pid,)):
            preview=_preview(r['text'],200)
            yield {'id':r['id'],'ts':_text_stamp(r['ts']),'kind':_enum(r['kind'],core.ENTRY_KINDS),
                   'actor_kind':'human' if r['actor']=='me' else 'provider' if r['actor'] in providers.NAMES else 'other',
                   'task_id':r['task_id'],'preview':preview,'preview_withheld':preview is None}
        return
    if stream=='sessions':
        for r in conn.execute('''SELECT id,provider,started_at,ended_at,archived,imported FROM sessions WHERE project_id=? ORDER BY id DESC''',(pid,)):
            end=_text_stamp(r['ended_at'])
            yield {'id':r['id'],'provider':_provider(r['provider']),'started_at':_text_stamp(r['started_at']),'ended_at':end,
                   'status':'ended' if end else 'open' if r['ended_at'] is None else 'unknown',
                   'archived':r['archived']==1,'imported':r['imported']==1,'liveness_verified':False}
        return
    bound,args=_bound(conn,pid,scope_digest)
    where='m.project_id=? AND '+bound
    vals=(pid,*args)
    if stream=='missions':
        for r in reversed(mission._mission_rows(conn,' WHERE '+where,vals)):
            yield {'id':r['id'],'title':_preview(r['title']) or 'Mission #%s'%r['id'],'created_at':_number(r['created_at']),
                   'base_sha':_sha(r['base_sha']),'status':r['status'],'task_count':r['task_count'],'verified_count':r['verified_count']}
        return
    if stream=='mission_tasks':
        for r in conn.execute('''SELECT t.id,t.mission_id,t.title,t.priority,t.status,t.created_at,
                    (SELECT max(a.id) FROM mission_attempts a WHERE a.task_id=t.id) AS current_attempt_id,
                    '''+mission._proof_current('t')+''' AS proof_current
                    FROM mission_tasks t JOIN missions m ON m.id=t.mission_id WHERE '''+where+' ORDER BY t.id DESC',vals):
            yield {'id':r['id'],'mission_id':r['mission_id'],'title':_preview(r['title']) or 'Task #%s'%r['id'],
                   'priority':r['priority'] if _int(r['priority'],0,3) else None,'status':_enum(r['status'],MISSION_STATES),
                   'created_at':_number(r['created_at']),'current_attempt_id':r['current_attempt_id'],'proof_current':bool(r['proof_current'])}
        return
    attempts=''' FROM mission_attempts a JOIN mission_tasks t ON t.id=a.task_id JOIN missions m ON m.id=t.mission_id'''
    current='('+mission._proof_current('t')+''' AND a.id=(SELECT max(last.id) FROM mission_attempts last WHERE last.task_id=t.id))'''
    if stream=='runs':
        for r in conn.execute('''SELECT a.id,a.task_id,t.mission_id,a.status,a.created_at,a.ended_at,a.checkpoint_sha,
                   a.lease_expires_at,r.started_at AS runtime_start,r.ended_at AS runtime_end,r.last_ping_at AS runtime_ping,r.exit_code,
                   p.profile_json,p.observed_terminal,'''+current+' AS proof_current'+attempts+'''
                   LEFT JOIN mission_runtime r ON r.attempt_id=a.id LEFT JOIN mission_provider_runs p ON p.attempt_id=a.id
                   WHERE '''+where+' ORDER BY a.id DESC',vals):
            status=_enum(r['status'],ATTEMPT_STATES)
            deadline=_number(r['lease_expires_at'])
            yield {'id':r['id'],'task_id':r['task_id'],'mission_id':r['mission_id'],'status':status,
                   'created_at':_number(r['created_at']),'ended_at':_number(r['ended_at']),'checkpoint_sha':_sha(r['checkpoint_sha']),
                   'proof_current':bool(r['proof_current']),'lease_expired':status=='running' and deadline is not None and deadline<=at,
                   'runtime':_runtime(r,at),'provider_terminal_observed':r['observed_terminal']==1,**_profile(r['profile_json'])}
        return
    if stream=='proofs':
        for r in conn.execute('''SELECT e.id,e.attempt_id,a.task_id,t.mission_id,e.sha,e.passed,e.created_at,a.checkpoint_sha,
                 '''+current+' AS current_verified'+attempts+''' JOIN mission_evidence e ON e.attempt_id=a.id
                 WHERE '''+where+' ORDER BY e.id DESC',vals):
            passed=r['passed']==1 if r['passed'] in (0,1) else None
            yield {'id':r['id'],'attempt_id':r['attempt_id'],'task_id':r['task_id'],'mission_id':r['mission_id'],
                   'sha':_sha(r['sha']),'passed':passed,'status':'passed' if passed is True else 'failed' if passed is False else 'unknown',
                   'created_at':_number(r['created_at']),'current_verified':bool(r['current_verified']),
                   'checkpoint_sha':_sha(r['checkpoint_sha']),'exact_review_packet':_sha(r['sha']) is not None and _sha(r['sha'])==_sha(r['checkpoint_sha'])}
        return
    if stream=='usage_imports':
        if not usage_ledger._exists(conn):return
        for r in conn.execute('''SELECT u.provider,u.receipt_sha256,u.attempt_id,u.recorded_at,u.body,u.record_digest,'''
                              't.mission_id'+attempts+''' JOIN usage_receipts u ON u.attempt_id=a.id
                              WHERE '''+where+''' AND u.project_id=? AND u.project_token=?
                              ORDER BY u.recorded_at DESC,u.provider DESC,u.receipt_sha256 DESC''',(*vals,pid,token)):
            # Reuse the canonical import contract, including subset bounds and
            # immutable fingerprint; never export raw receipt bodies.
            _need(type(r['body']) is str and len(r['body'])<=4096,'Invalid recorded usage receipt.')
            record=load(r['body'].encode())
            usage_ledger.validate({'schema':1,'source':'normalized_provider_export','project_id':pid,'project_token':token,'records':[record]})
            _need(record['provider']==r['provider'] and record['receipt_sha256']==r['receipt_sha256'] and
                  record['attempt_id']==r['attempt_id'] and _same(r['record_digest'],usage_ledger.digest([record,pid,token])),
                  'Invalid recorded usage receipt.')
            yield {'id':_digest(['legacy-usage-receipt',r['provider'],r['receipt_sha256']]),'provider':_provider(r['provider']),'receipt_sha256':r['receipt_sha256'],
                   'attempt_id':r['attempt_id'],'mission_id':r['mission_id'],'reported_at':record['reported_at'],'recorded_at':_number(r['recorded_at']),
                   'source':'operator_import_legacy','authenticated_billing':False,
                   **{k:record[k] for k in ('input_tokens','output_tokens','cached_input_tokens','cost_usd_micros')}}
        return
    if stream=='usage_native':
        if not _exists(conn,'mission_provider_usage'):return
        for r in conn.execute('''SELECT a.id,t.mission_id,u.recorded_at,u.input_tokens,u.output_tokens,u.cached_input_tokens,
                   u.reasoning_output_tokens,p.profile_json'''+attempts+''' JOIN mission_provider_runs p ON p.attempt_id=a.id
                   JOIN mission_provider_usage u ON u.attempt_id=a.id WHERE '''+where+''' AND p.observed_terminal=1 ORDER BY a.id DESC''',vals):
            profile=_profile(r['profile_json']);observed=providers.native_usage({k:r[k] for k in providers.USAGE_FIELDS})
            if profile['provider']!='codex' or observed is None:continue
            yield {'id':r['id'],'attempt_id':r['id'],'mission_id':r['mission_id'],'recorded_at':_number(r['recorded_at']),
                   'source':'native_terminal_observation','authenticated_billing':False,'cost_usd_micros':None,**profile,**observed}
        return
    raise ValueError('Unknown history stream.')


def _filters(stream,filters):
    if filters is None:filters={}
    _need(type(filters) is dict and set(filters)<=set(HISTORY_FILTERS),'Invalid history filters.')
    result={}
    for key in ('start','end'):
        value=filters.get(key)
        if value is not None:
            _need(_day(value) is not None,'Invalid history date.')
            result[key]=value
    _need(not ('start' in result and 'end' in result and result['start']>result['end']),'Invalid history date range.')
    status=filters.get('status')
    if status is not None:
        _need(type(status) is str and status in STATE_FIELDS.get(stream,()),'Invalid history status.')
        result['status']=status
    kind=filters.get('kind')
    if kind is not None:
        _need(stream=='journal' and type(kind) is str and kind in core.ENTRY_KINDS,'Invalid history kind.')
        result['kind']=kind
    provider=filters.get('provider')
    if provider is not None:
        _need(stream in PROVIDER_STREAMS and type(provider) is str and _ID.fullmatch(provider) and not _PRIVATE.search(provider),'Invalid history provider.')
        result['provider']=provider
    query=filters.get('query')
    if query is not None:
        _need(type(query) is str and len(query)<=100 and not any(unicodedata.category(c).startswith('C') for c in query) and (_SHA.fullmatch(query) or not _PRIVATE.search(query)),'Invalid history query.')
        if query.strip():result['query']=query.strip().casefold()
    return result


def _match(stream,row,filters):
    if any(row.get(k)!=filters[k] for k in ('status','kind','provider') if k in filters):return False
    if 'start' in filters or 'end' in filters:
        value=_date_for(stream,row.get(DATE_FIELDS[stream]))
        if value is None or 'start' in filters and value<filters['start'] or 'end' in filters and value>filters['end']:return False
    if 'query' in filters:
        # Search only already disclosed display metadata, not hidden text or
        # private identifiers (which could otherwise become a search oracle).
        text=' '.join(str(row[k]) for k in ('id','title','preview','status','kind','provider','mission_id','task_id','attempt_id',
                       'checkpoint_sha','sha','base_sha','role','model') if row.get(k) is not None).casefold()
        if filters['query'] not in text:return False
    return True


def _cursor_encode(value):
    payload=dict(value)
    payload['mac']=hmac.new(_CURSOR_KEY,canonical(value),hashlib.sha256).hexdigest()
    return base64.urlsafe_b64encode(canonical(payload)).decode('ascii').rstrip('=')


def _cursor_decode(value):
    _need(type(value) is str and 0<len(value)<=MAX_CURSOR and re.fullmatch(r'[A-Za-z0-9_-]+',value),'Invalid history cursor.')
    try:
        decoded=load(base64.b64decode(value+'='*((-len(value))%4),altchars=b'-_',validate=True))
        _need(type(decoded) is dict and set(decoded)==_CURSOR_FIELDS and type(decoded['schema']) is int and decoded['schema']==SCHEMA and
              type(decoded['binding']) is str and _DIGEST.fullmatch(decoded['binding']) and
              type(decoded['snapshot']) is str and _DIGEST.fullmatch(decoded['snapshot']) and
              type(decoded['mac']) is str and _DIGEST.fullmatch(decoded['mac']) and
              _number(decoded['at']) is not None and
              (_int(decoded['after'],1) or type(decoded['after']) is str and 0<len(decoded['after'])<=110) ,'Invalid history cursor.')
        unsigned={k:v for k,v in decoded.items() if k!='mac'}
        _need(_same(_cursor_encode(unsigned),value),'Invalid history cursor. Restart pagination if the server restarted.')
        return unsigned
    except (ValueError,TypeError,UnicodeError,OverflowError):raise ValueError('Invalid history cursor.') from None


def page(conn,pid,scope_token,stream,cursor=None,limit=50,filters=None):
    """Full scoped history page. Dataset drift invalidates continuation, not a silent skip.

    Snapshot fingerprint covers ordered matching display records, independently
    derived for every page. The cursor is opaque/versioned, bound to project
    nonce, durable store, stream, filters and page limit; NOT authentication.
    No cross-request DB snapshot or write locks are held.
    """
    _need(type(stream) is str and stream in STREAMS and _int(limit,1,MAX_LIMIT),'Invalid history stream or page size.')
    filters=_filters(stream,filters)
    with _snapshot(conn):
        store,sid=_registration(conn,pid,scope_token)
        binding=_digest(['agenthq/project-history/1',store,pid,sid,stream,filters,limit])
        decoded=_cursor_decode(cursor) if cursor is not None else None
        if decoded and not _same(decoded['binding'],binding):raise workbench.Conflict('History cursor belongs to a different project, stream or filter. Refresh the history.')
        at=decoded['at'] if decoded else time.time()
        after=decoded['after'] if decoded else None
        found=after is None
        total=remaining=0;items=[];hasher=hashlib.sha256()
        for row in _items(conn,pid,scope_token,sid,stream,at):
            if not _match(stream,row,filters):continue
            total+=1;hasher.update(canonical(row)+b'\n')
            if found:
                remaining+=1
                if len(items)<limit:items.append(row)
            elif type(row['id']) is type(after) and row['id']==after:found=True
        snapshot=hasher.hexdigest()
        if decoded and (not found or not _same(decoded['snapshot'],snapshot)):
            raise workbench.Conflict('Project history changed. Refresh from the first page.')
        next_cursor=_cursor_encode({'schema':SCHEMA,'binding':binding,'at':at,'snapshot':snapshot,'after':items[-1]['id']}) if remaining>limit else None
        return {'schema':SCHEMA,'project_id':pid,'stream':stream,'items':items,'total':total,
                'limit':limit,'next_cursor':next_cursor,'filters':filters,'observed_at':at,
                'order':'newest_record_first','date_field':DATE_FIELDS[stream],
                'date_basis':'recorded_local_naive' if stream in NAIVE_STREAMS else 'UTC','complete':next_cursor is None}


def summary(conn,pid,scope_token):
    """Counts and first-page attention/recent records from the same projections."""
    with _snapshot(conn):
        _,sid=_registration(conn,pid,scope_token)
        at=time.time();today=core.today()
        p=conn.execute('''SELECT id,name,slug,status,priority,kind,section,summary,note,created_at,updated_at,scope_token
                          FROM projects WHERE id=?''',(pid,)).fetchone()
        project={'id':pid,'scope_token':scope_token,'name':_preview(p['name']) or 'Project #%s'%pid,'slug':_preview(p['slug']),
                 'status':_enum(p['status'],core.PROJECT_STATUSES),'priority':p['priority'] if _int(p['priority'],0,3) else None,
                 'kind':_enum(p['kind'],('own','client')),'section':_enum(p['section'],core.SECTIONS),
                 'summary':_preview(p['summary'],200),'note':_preview(p['note'],200),
                 'created_at':_text_stamp(p['created_at']),'updated_at':_text_stamp(p['updated_at'])}
        counters={k:0 for k in STREAMS};task_states=Counter({s:0 for s in core.TASK_STATUSES})
        mission_states=Counter({s:0 for s in MISSION_STATES});root_tasks=subtasks=verified=0
        journal=[];runs=[];attention=[];proofs_current=0;overdue=0
        def rank(r):
            return (('blocked','review','doing','todo').index(r['status']),r['priority'] if r['priority'] is not None else 4,r['due'] or '9999-12-31',-r['id'])
        for stream in STREAMS:
            # Journal and session projections have exactly one row per scoped record.
            # Only the newest five journal previews are displayed on Summary.
            if stream in ('journal','sessions'):
                table = 'entries' if stream == 'journal' else 'sessions'
                counters[stream] = conn.execute('SELECT count(*) FROM '+table+' WHERE project_id=?',(pid,)).fetchone()[0]
                if stream == 'journal':
                    journal = list(islice(_items(conn,pid,scope_token,sid,stream,at),5))
                continue
            for row in _items(conn,pid,scope_token,sid,stream,at):
                counters[stream]+=1
                if stream=='tasks':
                    task_states[row['status']]+=1
                    if row['parent_id'] is None:root_tasks+=1
                    else:subtasks+=1
                    if row['status'] in core.OPEN_STATUSES:
                        overdue+=int(row['due'] is not None and row['due']<today)
                        attention=sorted(attention+[row],key=rank)[:8]
                elif stream=='mission_tasks':
                    mission_states[row['status']]+=1;verified+=int(row['proof_current'])
                elif stream=='runs' and len(runs)<5:runs.append(row)
                elif stream=='proofs':proofs_current+=int(row['current_verified'])
        # Both views must use the same latest-attempt proof rule. If historic
        # damaged metadata contradicts that invariant, fail closed, not green.
        _need(verified==proofs_current,'Project proof counts disagree.')
        # No cross-source usage total, no accepted/merged or liveness inference.
        total_missions=conn.execute('SELECT COUNT(*) FROM missions WHERE project_id=?',(pid,)).fetchone()[0]
        counts={**counters,'open_tasks':sum(task_states[s] for s in core.OPEN_STATUSES),
                'overdue_tasks':overdue,'closed_tasks':sum(task_states[s] for s in ('done','drop')),'root_tasks':root_tasks,'subtasks':subtasks,
                'current_verified_tasks':verified,'native_usage_observations':counters['usage_native']}
        from . import deal_workspace
        return {'schema':SCHEMA,'project':project,'counts':counts,'tasks_by_status':dict(task_states),'deals':deal_workspace.project_summary(conn,pid,scope_token),
                'mission_tasks_by_status':dict(mission_states),'attention':attention,'recent_activity':{'journal':journal,'runs':runs},
                'observed_at':at,'coverage':{'mission_history_withheld_count':total_missions-counters['missions'],
                   'mission_scope':'exact_creation_registration_only','legacy_board_scope':'current_project_association_only',
                   'usage_sources_combined':False,'authenticated_billing':False,'labels':'bounded_local_display_previews_only',
                   'human_acceptance':None,'merged_changes':None}}
