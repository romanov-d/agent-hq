"""Scoped immutable v2 usage receipts and separate reviewed billing imports.

No provider authentication, API calls, transcript scans, price guesses, payment
or account changes. Native/legacy/import/fixture lanes are deliberately not
summed: without exact lineage they may describe the same request/attempt.
"""
from collections import defaultdict
from contextlib import contextmanager
import hashlib
import re
import time

from agenthq import mission, project_picker, providers, runtime_manifest, tariff_catalog, usage_ledger
from agenthq.review_reports import canonical, load

MARKER='usage-normalization/2'
MAX_RECEIPTS=500
MAX_REPORT_RECEIPTS=50000
MAX_VALUE=10**12
MAX_TIME=4102444800
_HEX=re.compile(r'[a-f0-9]{64}\Z')
_ID=re.compile(r'[a-z0-9][a-z0-9._:/-]{0,95}\Z')
_RAW_FIELDS=('input_tokens','output_tokens','cache_read_tokens','cache_write_total_tokens','cache_write_5m_tokens',
             'cache_write_1h_tokens','cache_write_30m_tokens','cache_write_12h_tokens','reasoning_output_tokens')
_WRITE_FIELDS=('cache_write_5m','cache_write_1h','cache_write_30m','cache_write_12h')
_TOKEN_FIELDS=('input_total','ordinary_input','cache_read',*_WRITE_FIELDS,'cache_write_unspecified','output_total','reasoning_output')
_FIELDS={'issuer','provider','account_sha256','event_sha256','request_sha256','attempt_id','scope','requested_model',
         'resolved_model','service_tier','region','billing_mode','usage_at','observed_at','modality','semantics','usage'}
_USAGE_SOURCES=('normalized_provider_export','synthetic_fixture')
_BILLING_SOURCES=('provider_billing_export','synthetic_billing_fixture')
_BILLING_FIELDS={'issuer','account_sha256','line_sha256','kind','unit','currency','amount_micros','period_start','period_end',
                 'allocation','attempt_id','request_sha256'}
_TABLES={'usage_v2_records','usage_v2_aliases','usage_v2_billing_accounts','usage_v2_billing_lines'}
_DDL=(
    '''CREATE TABLE usage_v2_records(id INTEGER PRIMARY KEY AUTOINCREMENT,source TEXT NOT NULL,identity_digest TEXT NOT NULL UNIQUE,
        project_id INTEGER NOT NULL,scope_digest TEXT NOT NULL,origin_store_digest TEXT NOT NULL,attempt_id INTEGER NOT NULL,
        issuer TEXT NOT NULL,account_digest TEXT NOT NULL,request_digest TEXT,usage_at INTEGER NOT NULL,
        body TEXT NOT NULL,record_digest TEXT NOT NULL,body_digest TEXT NOT NULL)''',
    'CREATE INDEX usage_v2_records_scope_time ON usage_v2_records(project_id,scope_digest,source,usage_at,id)',
    '''CREATE TABLE usage_v2_aliases(alias_digest TEXT PRIMARY KEY,record_id INTEGER NOT NULL REFERENCES usage_v2_records(id))''',
    '''CREATE TABLE usage_v2_billing_accounts(project_id INTEGER NOT NULL,scope_digest TEXT NOT NULL,store_digest TEXT NOT NULL,
        issuer TEXT NOT NULL,account_digest TEXT NOT NULL,generation INTEGER NOT NULL,active INTEGER NOT NULL,
        PRIMARY KEY(project_id,scope_digest,issuer,account_digest))''',
    '''CREATE TABLE usage_v2_billing_lines(id INTEGER PRIMARY KEY AUTOINCREMENT,source TEXT NOT NULL,identity_digest TEXT NOT NULL UNIQUE,
        project_id INTEGER NOT NULL,scope_digest TEXT NOT NULL,issuer TEXT NOT NULL,account_digest TEXT NOT NULL,
        period_start INTEGER NOT NULL,period_end INTEGER NOT NULL,body TEXT NOT NULL,record_digest TEXT NOT NULL)''',
    'CREATE INDEX usage_v2_billing_scope_time ON usage_v2_billing_lines(project_id,scope_digest,source,period_start,period_end)',
)


def need(ok,msg):
    if not ok:raise ValueError(msg)


def _int(x,lo=0,hi=MAX_VALUE):
    need(type(x) is int and lo<=x<=hi,'Invalid bounded usage numeric value');return x


def _nullable(x):return None if x is None else _int(x)


def _hex(x):
    need(type(x) is str and _HEX.fullmatch(x),'Opaque SHA-256 identity required');return x


def _id(x):
    need(type(x) is str and _ID.fullmatch(x),'Invalid provider/model identifier');return x


def _hash(value):return hashlib.sha256(canonical(value)).hexdigest()


def _scope(conn,pid,token):
    _int(pid,1,2**63-1);project_picker.require_scope(conn,pid,token)
    return _hash(['usage/project/2',pid,token])


def _ready(conn):
    r=conn.execute('SELECT value FROM meta WHERE key=?',(MARKER,)).fetchone()
    tables={row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'usage_v2_%'")}
    need((r is None and not tables) or (r is not None and r[0]=='2' and tables==_TABLES),'Invalid usage store schema')
    return r is not None


def _migrate(conn):
    if _ready(conn):return
    need(conn.in_transaction,'Caller-owned usage write transaction required')
    for sql in _DDL:conn.execute(sql)
    conn.execute('INSERT INTO meta(key,value) VALUES (?,?)',(MARKER,'2'))


def _attempt(conn,pid,token,aid):
    r=conn.execute('''SELECT a.id,t.id AS task_id,m.id AS mission_id,m.project_id FROM mission_attempts a
           JOIN mission_tasks t ON t.id=a.task_id JOIN missions m ON m.id=t.mission_id WHERE a.id=?''',(_int(aid,1,2**63-1),)).fetchone()
    need(r and r['project_id']==pid and mission._attestation_binding_current(conn,r['mission_id'],pid,token),
         'Attempt is outside the current registered project incarnation')
    return dict(r)


def normalize_tokens(semantics,raw):
    """Normalize declared source semantics exactly once; unknown is None."""
    need(type(raw) is dict and set(raw)==set(_RAW_FIELDS),'Invalid raw token fields')
    need(semantics in ('openai-inclusive-v1','anthropic-exclusive-v1','normalized-disjoint-v1'),'Unknown token semantics')
    v={k:_nullable(raw[k]) for k in _RAW_FIELDS}
    need(any(x is not None for x in v.values()),'No usage observed')
    out=dict.fromkeys(_TOKEN_FIELDS)
    writes={k:v[k+'_tokens'] for k in _WRITE_FIELDS}
    if semantics=='openai-inclusive-v1':supported=('cache_write_30m','cache_write_12h')
    elif semantics=='anthropic-exclusive-v1':supported=('cache_write_5m','cache_write_1h')
    else:supported=_WRITE_FIELDS
    need(all(writes[k] is None or writes[k]==0 for k in _WRITE_FIELDS if k not in supported),'Cache duration not applicable to declared semantics')
    for k in _WRITE_FIELDS:
        if k not in supported:writes[k]=None
    partial=sum(writes[k] for k in supported if writes[k] is not None)
    total_write=v['cache_write_total_tokens'];missing=[k for k in supported if writes[k] is None]
    if total_write is not None:
        need(partial<=total_write,'Cache write components exceed reported total')
        if not missing:need(partial==total_write,'Cache write components differ from total')
        elif len(missing)==1:writes[missing[0]]=total_write-partial;missing=[]
        elif partial==total_write:
            for k in missing:writes[k]=0
            missing=[]
    elif not missing:total_write=partial
    out.update(writes);out['cache_write_unspecified']=(None if total_write is None else total_write-sum(writes[k] or 0 for k in supported))
    read=v['cache_read_tokens'];incoming=v['input_tokens'];out['cache_read']=read
    if semantics=='openai-inclusive-v1':
        out['input_total']=incoming
        if incoming is not None:
            need((read or 0)+(total_write if total_write is not None else partial)<=incoming,'Cache buckets exceed inclusive input')
            if read is not None and total_write is not None:out['ordinary_input']=incoming-read-total_write
    else:
        out['ordinary_input']=incoming
        if incoming is not None and read is not None and total_write is not None:
            out['input_total']=_int(incoming+read+total_write)
    out['output_total']=v['output_tokens'];out['reasoning_output']=v['reasoning_output_tokens']
    need(out['reasoning_output'] is None or out['output_total'] is not None and out['reasoning_output']<=out['output_total'],
         'Reasoning output must be a subset of output')
    need(any(x is not None for x in out.values()),'No normalized observation')
    return out


def _record(r,source):
    need(type(r) is dict and set(r)==_FIELDS,'Invalid normalized receipt shape')
    for k in ('issuer','provider'):_id(r[k])
    for k in ('account_sha256','event_sha256'):_hex(r[k])
    for k in ('requested_model','resolved_model','region','service_tier'):
        if r[k] is not None:_id(r[k])
    need(r['scope'] in ('request','attempt_aggregate'),'Only exact requests or separate attempt aggregates supported')
    if r['scope']=='request':_hex(r['request_sha256'])
    else:need(r['request_sha256'] is None,'Attempt aggregate cannot masquerade as request')
    _int(r['attempt_id'],1,2**63-1);_int(r['usage_at'],0,MAX_TIME);_int(r['observed_at'],0,MAX_TIME)
    need(r['usage_at']<=r['observed_at'],'Usage time after observation')
    if source=='normalized_provider_export':need(r['observed_at']<=int(time.time())+300,'Future provider observation')
    need(r['billing_mode'] in ('api','plan_included','plan_credits','legacy_requests','free','self_hosted','unknown'), 'Invalid billing mode')
    need(r['modality'] in ('text','mixed','unknown'),'Invalid usage modality')
    if r['issuer']=='openai':need(r['semantics']=='openai-inclusive-v1','OpenAI usage requires inclusive input semantics')
    if r['issuer']=='anthropic':need(r['semantics']=='anthropic-exclusive-v1','Anthropic usage requires exclusive input semantics')
    tokens=normalize_tokens(r['semantics'],r['usage'])
    return dict({k:r[k] for k in _FIELDS-{'usage'}},tokens=tokens,raw_usage_digest=_hash(r['usage']))


def _bundle(bundle,sources,schema=2):
    need(type(bundle) is dict and set(bundle)=={'schema','source','project_id','project_token','records'}
         and type(bundle['schema']) is int and bundle['schema']==schema and bundle['source'] in sources,'Unsupported usage bundle')
    _int(bundle['project_id'],1,2**63-1)
    need(type(bundle['project_token']) is str and re.fullmatch(r'[a-f0-9]{32}',bundle['project_token']),'Exact project registration required')
    need(type(bundle['records']) is list and 1<=len(bundle['records'])<=MAX_RECEIPTS,'Invalid receipt batch size')
    return bundle


def digest(bundle):
    _bundle(bundle,_USAGE_SOURCES)
    for r in bundle['records']:_record(r,bundle['source'])
    return _hash(['agenthq/usage-review/2',bundle])


def _identity(source,r):
    # Request is globally unique within issuer/account/source; different attempt
    # or scope is a conflict, not a second bill. Aggregates have a separate lane.
    return _hash(['usage/identity/2',source,r['issuer'],r['account_sha256'],r['scope'],
                  r['request_sha256'] if r['scope']=='request' else r['attempt_id']])


def _alias(source,r):return _hash(['usage/event/2',source,r['issuer'],r['account_sha256'],r['event_sha256']])


def _semantic(source,pid,sh,r):
    return _hash(['usage/record/2',source,pid,sh,{k:v for k,v in r.items() if k not in ('event_sha256','observed_at')}])


def _checked(conn,row):
    r=load(row['body'].encode())
    need(type(r) is dict and set(r)==(_FIELDS-{'usage'})|{'tokens','raw_usage_digest'},'Stored usage receipt malformed')
    need(_hash(r)==row['body_digest'] and _identity(row['source'],r)==row['identity_digest'] and _semantic(row['source'],row['project_id'],row['scope_digest'],r)==row['record_digest']
         and r['attempt_id']==row['attempt_id'] and r['issuer']==row['issuer'] and r['account_sha256']==row['account_digest']
         and r['request_sha256']==row['request_digest'] and r['usage_at']==row['usage_at'],'Stored usage receipt changed')
    need(type(r['tokens']) is dict and set(r['tokens'])==set(_TOKEN_FIELDS),'Stored token shape invalid')
    for v in r['tokens'].values():_nullable(v)
    alias=conn.execute('SELECT record_id FROM usage_v2_aliases WHERE alias_digest=?',(_alias(row['source'],r),)).fetchone()
    need(alias is not None and alias[0]==row['id'],'Stored usage event binding changed')
    return r


def attach(conn,bundle,reviewed_digest,*,allow_import=False):
    need(allow_import is True,'Explicit scoped usage import required');d=digest(bundle)
    need(d==_hex(reviewed_digest),'Reviewed usage bundle changed')
    source,pid,token=bundle['source'],bundle['project_id'],bundle['project_token']
    with mission._write(conn):
        sh=_scope(conn,pid,token);store=runtime_manifest._store_identity(conn);_migrate(conn);added=skipped=0
        for raw in bundle['records']:
            r=_record(raw,source);_attempt(conn,pid,token,r['attempt_id']);identity=_identity(source,r);alias=_alias(source,r);fingerprint=_semantic(source,pid,sh,r)
            row=conn.execute('SELECT * FROM usage_v2_records WHERE identity_digest=?',(identity,)).fetchone()
            known=conn.execute('SELECT record_id FROM usage_v2_aliases WHERE alias_digest=?',(alias,)).fetchone()
            if row:
                _checked(conn,row);need(row['record_digest']==fingerprint,'Request/aggregate already recorded with different receipt or scope')
                need(known is None or known[0]==row['id'],'Event ID mapped to another observation')
                if known is None:conn.execute('INSERT INTO usage_v2_aliases VALUES (?,?)',(alias,row['id']))
                skipped+=1;continue
            need(known is None,'Event ID mapped to another observation')
            rid=conn.execute('''INSERT INTO usage_v2_records(source,identity_digest,project_id,scope_digest,origin_store_digest,
                    attempt_id,issuer,account_digest,request_digest,usage_at,body,record_digest,body_digest) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                    (source,identity,pid,sh,store,r['attempt_id'],r['issuer'],r['account_sha256'],r['request_sha256'],r['usage_at'],
                     canonical(r).decode(),fingerprint,_hash(r))).lastrowid
            conn.execute('INSERT INTO usage_v2_aliases VALUES (?,?)',(alias,rid));added+=1
        return {'added':added,'skipped':skipped,'source':source,'authenticated_billing':False}


def _billing_account(conn,pid,sh,issuer,account):
    return conn.execute('SELECT * FROM usage_v2_billing_accounts WHERE project_id=? AND scope_digest=? AND issuer=? AND account_digest=?',
                        (pid,sh,issuer,account)).fetchone() if _ready(conn) else None


def authorize_billing_account(conn,project_id,scope_token,issuer,account_sha256,*,allow_link=False):
    """Local explicit grant for reviewed offline bill import/view, never remote auth."""
    need(allow_link is True,'Explicit offline billing account review required');_id(issuer);_hex(account_sha256)
    with mission._write(conn):
        sh=_scope(conn,project_id,scope_token);store=runtime_manifest._store_identity(conn);_migrate(conn)
        row=_billing_account(conn,project_id,sh,issuer,account_sha256)
        gen=1 if row is None else row['generation']+1
        if row and row['active'] and row['store_digest']==store:gen=row['generation']
        conn.execute('''INSERT INTO usage_v2_billing_accounts VALUES(?,?,?,?,?,?,1)
            ON CONFLICT(project_id,scope_digest,issuer,account_digest) DO UPDATE SET store_digest=excluded.store_digest,
            generation=excluded.generation,active=1''',(project_id,sh,store,issuer,account_sha256,gen))
        return {'project_id':project_id,'issuer':issuer,'account_sha256':account_sha256,'generation':gen,'active':True,'remote_api_connected':False}


def revoke_billing_account(conn,project_id,scope_token,issuer,account_sha256,expected_generation,*,allow_revoke=False):
    need(allow_revoke is True,'Explicit offline billing grant revocation required');_id(issuer);_hex(account_sha256)
    with mission._write(conn):
        sh=_scope(conn,project_id,scope_token);row=_billing_account(conn,project_id,sh,issuer,account_sha256)
        need(row and row['generation']==_int(expected_generation,1,2**63-1) and row['active'],'Billing grant changed')
        conn.execute('UPDATE usage_v2_billing_accounts SET active=0,generation=generation+1 WHERE project_id=? AND scope_digest=? AND issuer=? AND account_digest=?',
                     (project_id,sh,issuer,account_sha256))
        return {'active':False,'generation':expected_generation+1}


def _billing(r):
    need(type(r) is dict and set(r)==_BILLING_FIELDS,'Invalid billing line shape');_id(r['issuer']);_hex(r['account_sha256']);_hex(r['line_sha256'])
    kind=r['kind'];need(kind in ('api_net','api_adjustment','subscription_fee','credit_used','credit_allowance','legacy_request_units'),'Unknown billing kind')
    if kind in ('api_net','api_adjustment','subscription_fee'):
        need(r['unit']=='currency_micros' and type(r['currency']) is str and re.fullmatch(r'[A-Z]{3}',r['currency']),'Exact monetary unit/currency needed')
    else:
        need(r['currency'] is None and r['unit']==('request_unit_micros' if kind=='legacy_request_units' else 'credit_unit_micros'),'Credit/request units separate from currency')
    if r['amount_micros'] is not None:_int(r['amount_micros'],-MAX_VALUE if kind=='api_adjustment' else 0,MAX_VALUE)
    _int(r['period_start'],0,MAX_TIME);_int(r['period_end'],r['period_start']+1,MAX_TIME)
    need(r['allocation'] in ('exact_request','project_scoped','account_level'),'Explicit billing allocation required')
    if r['allocation']=='exact_request':
        need(kind in ('api_net','api_adjustment'),'Only API lines can link to exact request');_int(r['attempt_id'],1,2**63-1);_hex(r['request_sha256'])
    else:need(r['attempt_id'] is None and r['request_sha256'] is None,'Unallocated billing must not masquerade as per-attempt amount')
    if kind not in ('api_net','api_adjustment'):need(r['allocation']=='account_level','Plan/credits/subscriptions remain account level')
    return r


def billing_digest(bundle):
    _bundle(bundle,_BILLING_SOURCES)
    for line in bundle['records']:_billing(line)
    return _hash(['agenthq/billing-review/2',bundle])


def _billing_id(source,r):return _hash(['billing/line/2',source,r['issuer'],r['account_sha256'],r['line_sha256']])


def _billing_semantic(source,pid,sh,r):return _hash(['billing/record/2',source,pid,sh,r])


def _billing_checked(row):
    r=_billing(load(row['body'].encode()))
    need(_billing_id(row['source'],r)==row['identity_digest'] and _billing_semantic(row['source'],row['project_id'],row['scope_digest'],r)==row['record_digest']
         and r['issuer']==row['issuer'] and r['account_sha256']==row['account_digest'] and r['period_start']==row['period_start']
         and r['period_end']==row['period_end'],'Stored billing line changed')
    return r


def _require_billing_request(conn,pid,token,sh,source,r):
    # Imported exact-request money stays attributable only while the matching
    # reviewed request metadata and immutable event binding still exist.
    _attempt(conn,pid,token,r['attempt_id'])
    usage_source='normalized_provider_export' if source=='provider_billing_export' else 'synthetic_fixture'
    row=conn.execute('''SELECT * FROM usage_v2_records WHERE source=? AND project_id=? AND scope_digest=? AND issuer=?
        AND account_digest=? AND request_digest=? AND attempt_id=?''',
        (usage_source,pid,sh,r['issuer'],r['account_sha256'],r['request_sha256'],r['attempt_id'])).fetchone()
    need(row is not None and r['period_start']<=_checked(conn,row)['usage_at']<r['period_end'],
         'Billing line cannot be attributed to an unobserved request/period')


def attach_billing(conn,bundle,reviewed_digest,*,allow_import=False):
    need(allow_import is True,'Explicit scoped offline billing import required');need(billing_digest(bundle)==_hex(reviewed_digest),'Reviewed billing export changed')
    source,pid,token=bundle['source'],bundle['project_id'],bundle['project_token']
    with mission._write(conn):
        sh=_scope(conn,pid,token);store=runtime_manifest._store_identity(conn);_migrate(conn);added=skipped=0
        for raw in bundle['records']:
            r=_billing(raw);grant=_billing_account(conn,pid,sh,r['issuer'],r['account_sha256'])
            need(grant and grant['active'] and grant['store_digest']==store,'Offline billing account grant required')
            if r['allocation']=='exact_request':
                _require_billing_request(conn,pid,token,sh,source,r)
            identity=_billing_id(source,r);fp=_billing_semantic(source,pid,sh,r)
            prior=conn.execute('SELECT * FROM usage_v2_billing_lines WHERE identity_digest=?',(identity,)).fetchone()
            if prior:
                _billing_checked(prior);need(prior['record_digest']==fp,'Billing line already recorded with different amount/allocation');skipped+=1;continue
            conn.execute('''INSERT INTO usage_v2_billing_lines(source,identity_digest,project_id,scope_digest,issuer,account_digest,
             period_start,period_end,body,record_digest) VALUES(?,?,?,?,?,?,?,?,?,?)''',(source,identity,pid,sh,r['issuer'],r['account_sha256'],
             r['period_start'],r['period_end'],canonical(r).decode(),fp));added+=1
        return {'added':added,'skipped':skipped,'source':source,'authenticated_billing':False,'remote_api_connected':False}


@contextmanager
def _snapshot(conn):
    own=not conn.in_transaction
    if own:conn.execute('BEGIN')
    try:yield
    finally:
        if own:conn.rollback()


def _window(start,end):
    start=0 if start is None else _int(start,0,MAX_TIME);end=min(MAX_TIME,int(time.time())+1) if end is None else _int(end,0,MAX_TIME)
    need(start<end,'Invalid half-open UTC usage window');return start,end


def _native(conn,pid,token,start,end):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mission_provider_usage'").fetchone():return []
    result=[]
    for r in conn.execute('''SELECT u.attempt_id,u.input_tokens,u.output_tokens,u.cached_input_tokens,u.reasoning_output_tokens,
          u.recorded_at,r.profile_json,m.id AS mission_id FROM mission_provider_usage u JOIN mission_provider_runs r ON r.attempt_id=u.attempt_id
          JOIN mission_attempts a ON a.id=u.attempt_id JOIN mission_tasks t ON t.id=a.task_id JOIN missions m ON m.id=t.mission_id
          WHERE m.project_id=? AND r.observed_terminal=1 AND u.recorded_at>=? AND u.recorded_at<?''',(pid,start,end)):
        if not mission._attestation_binding_current(conn,r['mission_id'],pid,token):continue
        profile=providers.validate_profile(load(r['profile_json'].encode()))
        if profile['provider']!='codex':continue
        v=providers.native_usage({k:r[k] for k in providers.USAGE_FIELDS})
        if v:
            tokens=dict.fromkeys(_TOKEN_FIELDS);tokens.update(input_total=v['input_tokens'],output_total=v['output_tokens'],cache_read=v['cached_input_tokens'],reasoning_output=v['reasoning_output_tokens'])
            result.append(dict(attempt_id=r['attempt_id'],provider='codex',requested_model=profile['model'] or None,
                               resolved_model=None,tokens=tokens,usage_at=None,observed_at=r['recorded_at']))
    return result


def _legacy(conn,pid,token,start,end):
    if not usage_ledger._exists(conn):return []
    result=[]
    for r in conn.execute('''SELECT * FROM usage_receipts WHERE project_id=? AND project_token=?''',(pid,token)):
        row=load(r['body'].encode());usage_ledger.validate(dict(schema=1,source='normalized_provider_export',project_id=pid,project_token=token,records=[row]))
        need(usage_ledger.digest([row,pid,token])==r['record_digest'] and row['attempt_id']==r['attempt_id'],'Legacy receipt changed')
        if not start<=row['reported_at']<end:continue
        try:_attempt(conn,pid,token,row['attempt_id'])
        except ValueError:continue # legacy/unbound data cannot inherit a registration
        tokens=dict.fromkeys(_TOKEN_FIELDS);tokens.update(input_total=row['input_tokens'],output_total=row['output_tokens'],cache_read=row['cached_input_tokens'])
        result.append(dict(attempt_id=row['attempt_id'],provider=row['provider'],tokens=tokens,reported_at=row['reported_at'],
                           legacy_reported_cost_usd_micros=row['cost_usd_micros']))
    return result


def _known(values):
    nonnull=[v for v in values if v is not None]
    return {'reported_subset_sum':sum(nonnull) if nonnull else None,'receipts_with_value':len(nonnull),'receipts_missing_value':len(values)-len(nonnull)}


def _nonoverlap_aggregates(rows):
    grouped=defaultdict(list)
    for r in rows:grouped[r['attempt_id']].append(r)
    return [v[0] for v in grouped.values() if len(v)==1]


def _bucket(rows,*,aggregate=False,time_basis='usage_at'):
    # Multiple aggregate observations could describe overlapping work within an
    # attempt (different issuers/account exports). Never sum an ambiguous cohort.
    grouped=defaultdict(list)
    for r in rows:grouped[r['attempt_id']].append(r)
    chosen=_nonoverlap_aggregates(rows) if aggregate else rows
    return {'receipts':len(rows),'attempts':len(grouped),'time_basis':time_basis,
            'ambiguous_aggregate_attempts':sum(len(v)>1 for v in grouped.values()) if aggregate else 0,
            'excluded_overlapping_aggregate_receipts':len(rows)-len(chosen),
            'fields':{k:_known([r['tokens'][k] for r in chosen]) for k in _TOKEN_FIELDS}}


def _eligible(conn,pid,token,aid):
    try:_attempt(conn,pid,token,aid)
    except ValueError:return False
    return True


def _normalized_rows(conn,pid,token,sh,start,end):
    if not _ready(conn):return []
    out=[]
    for i,row in enumerate(conn.execute('''SELECT * FROM usage_v2_records WHERE project_id=? AND scope_digest=? AND usage_at>=? AND usage_at<? ORDER BY id LIMIT ?''',(pid,sh,start,end,MAX_REPORT_RECEIPTS+1))):
        need(i<MAX_REPORT_RECEIPTS,'Usage report requires a narrower time window')
        r=_checked(conn,row)
        if _eligible(conn,pid,token,r['attempt_id']):out.append(dict(r,source=row['source']))
    return out


def _unambiguous_requests(rows):
    # Distinct exact request IDs within one issuer/account can be added. If an
    # attempt contains multiple issuer/account domains, lineage is not known.
    domains=defaultdict(set)
    for r in rows:domains[r['attempt_id']].add((r['issuer'],r['account_sha256']))
    return [r for r in rows if len(domains[r['attempt_id']])==1]

def list_receipts(conn,project_id,scope_token,*,start_at=None,end_at=None,limit=100):
    _int(limit,1,500);start,end=_window(start_at,end_at)
    with _snapshot(conn):
        sh=_scope(conn,project_id,scope_token)
        rows=_normalized_rows(conn,project_id,scope_token,sh,start,end)
        return [{k:v for k,v in r.items() if k not in ('event_sha256','raw_usage_digest')} for r in rows[-limit:]]


def _estimates(rows,catalog):
    quotes=[tariff_catalog.estimate(catalog,r) for r in rows] if catalog else []
    priced=[q['api_equivalent_usd_micros'] for q in quotes if q['api_equivalent_usd_micros'] is not None]
    return {'known_subset_usd_micros':tariff_catalog.sum_exact_micros(priced),'priced_requests':len(priced),
            'unpriced_requests':len(rows)-len(priced),'reason_unknown':None if priced else ('no_reviewed_catalog' if catalog is None else 'no_exact_priced_requests')}


def _billing_report(conn,pid,token,sh,start,end):
    result={'provider_reported':[],'synthetic_fixture':[],'authenticated_billing':False,'remote_api_connected':False,
            'excluded_window_partial_lines':0,'hidden_ungranted_lines':None}
    if not _ready(conn):return result
    store=runtime_manifest._store_identity(conn);groups=defaultdict(list)
    for row in conn.execute('SELECT * FROM usage_v2_billing_lines WHERE project_id=? AND scope_digest=? AND period_start<? AND period_end>?',(pid,sh,end,start)):
        grant=_billing_account(conn,pid,sh,row['issuer'],row['account_digest'])
        if not grant or not grant['active'] or grant['store_digest']!=store:continue
        r=_billing_checked(row)
        if r['attempt_id'] is not None:
            if not _eligible(conn,pid,token,r['attempt_id']):continue
            _require_billing_request(conn,pid,token,sh,row['source'],r)
        if r['period_start']<start or r['period_end']>end:result['excluded_window_partial_lines']+=1
        # Partial lines cannot contribute an amount but still participate in
        # ambiguity clustering: an overlapping export must not become
        # unambiguous merely because another export crossed this window edge.
        groups[(row['source'],r['issuer'],r['account_sha256'],r['kind'],r['unit'],r['currency'],r['allocation'])].append(r)
    for (source,issuer,account,kind,unit,currency,allocation),lines in sorted(groups.items(),key=lambda x: str(x[0])):
        # Distinct billing net lines may be overlapping exports. Exact request
        # groups overlap only within a request; non-request periods may overlap.
        # Connected overlapping interval components; O(n log n), not quadratic.
        domains=defaultdict(list)
        for i,x in enumerate(lines):domains[x['request_sha256'] if allocation=='exact_request' else None].append((x['period_start'],x['period_end'],i))
        ambiguous=set()
        for spans in domains.values():
            end_at=-1;cluster=[]
            for lo,hi,i in sorted(spans):
                if lo>=end_at:
                    if len(cluster)>1:ambiguous.update(cluster)
                    cluster=[];end_at=-1
                cluster.append(i);end_at=max(end_at,hi)
            if len(cluster)>1:ambiguous.update(cluster)
        contained={i for i,x in enumerate(lines) if start<=x['period_start'] and x['period_end']<=end}
        if not contained:continue
        values=[x['amount_micros'] for i,x in enumerate(lines) if i in contained and i not in ambiguous]
        data=_known(values);result['provider_reported' if source=='provider_billing_export' else 'synthetic_fixture'].append(
            dict(issuer=issuer,account_sha256=account,kind=kind,unit=unit,currency=currency,allocation=allocation,lines=len(contained),excluded_overlapping_lines=len(contained&ambiguous),**data))
    return result


def report(conn,project_id,scope_token,*,start_at=None,end_at=None,catalog_digest=None,include_billing=True,include_legacy=True):
    """One read-only scoped report, disjoint source lanes and unknown denominators.

    include_billing=False is a trusted projection switch for callers that may
    read project observations but not account billing. It skips billing reads;
    include_legacy=False skips operator-imported legacy receipt queries. Their
    lane is deliberately empty, distinguishable by coverage's
    legacy_receipts_included flag; authorized team projections omit it.
    Neither switch is itself an authorization boundary.
    """
    need(type(include_billing) is bool and type(include_legacy) is bool,'Invalid trusted usage projection')
    start,end=_window(start_at,end_at)
    with _snapshot(conn):
        sh=_scope(conn,project_id,scope_token);mids=[r[0] for r in conn.execute('SELECT id FROM missions WHERE project_id=?',(project_id,))]
        scoped=[m for m in mids if mission._attestation_binding_current(conn,m,project_id,scope_token)]
        eligible={r['id'] for mid in scoped for r in conn.execute('SELECT a.id FROM mission_attempts a JOIN mission_tasks t ON t.id=a.task_id WHERE t.mission_id=?',(mid,))}
        native=_native(conn,project_id,scope_token,start,end);legacy=_legacy(conn,project_id,scope_token,start,end) if include_legacy else []
        normalized=_normalized_rows(conn,project_id,scope_token,sh,start,end)
        by={s:{k:[r for r in normalized if r['source']==s and r['scope']==k] for k in ('request','attempt_aggregate')} for s in _USAGE_SOURCES}
        nonfixture=by['normalized_provider_export'];fixture=by['synthetic_fixture']
        sets=[{r['attempt_id'] for r in lane} for lane in (native,legacy,nonfixture['request'],nonfixture['attempt_aggregate'])]
        union=set().union(*sets);overlap={aid for aid in union if sum(aid in s for s in sets)>1}
        c=tariff_catalog.get(conn,catalog_digest) if catalog_digest is not None else None
        def group(rows):
            unambiguous=_unambiguous_requests(rows['request'])
            requests=_bucket(unambiguous);requests['excluded_overlapping_domain_receipts']=len(rows['request'])-len(unambiguous)
            return {'requests':requests,'attempt_aggregates':_bucket(rows['attempt_aggregate'],aggregate=True)}
        return dict(schema=2,project_id=project_id,window=dict(start_utc=start,end_utc=end),
            native_reported=_bucket(native,aggregate=True,time_basis='recorded_at'),
            legacy_operator_import=dict(_bucket(legacy,aggregate=True,time_basis='reported_at'),
                legacy_reported_cost_usd_micros=_known([r['legacy_reported_cost_usd_micros'] for r in _nonoverlap_aggregates(legacy)]),authenticated_billing=False),
            normalized_provider_export=group(nonfixture),synthetic_fixture=group(fixture),
            coverage=dict(scoped_attempts=len(eligible),attempt_denominator_scope='all_current_registration_attempts_not_period_cohort',
                attempts_with_any_nonfixture_observation=len(union),attempts_without_nonfixture_observation=len(eligible-union),
                overlap_attempts=len(overlap),unbound_or_rebound_missions_excluded=len(mids)-len(scoped),
                **({} if include_legacy else {'legacy_receipts_included':False})),
            api_equivalent=dict(catalog_digest=catalog_digest,provider_export=_estimates(_unambiguous_requests(nonfixture['request']),c),
                synthetic_fixture=_estimates(_unambiguous_requests(fixture['request']),c),actual_billing=False,token_only=True),
            billing=_billing_report(conn,project_id,scope_token,sh,start,end) if include_billing else None,total_tokens=None,total_cost_usd_micros=None,
            authenticated_billing=False,source_overlap_policy='never_add_native_legacy_request_aggregate_or_fixture_lanes')


def quarantine_after_restore_in_transaction(conn):
    """Retain observations but revoke all copied offline billing grants."""
    need(conn.in_transaction,'Usage restore requires transaction')
    if not _ready(conn): return 0
    return conn.execute('UPDATE usage_v2_billing_accounts SET active=0,generation=generation+1 WHERE active=1').rowcount
