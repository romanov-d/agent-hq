"""Reviewed local model routing suggestions. No model calls, gateway or execution."""
from contextlib import contextmanager
import hashlib
import json
import re
import time

from . import durable_jobs, mission, project_picker, providers, runtime_budget

SCHEMA=1
MAX_CANDIDATES=32
CAPABILITIES=frozenset(('start','checkpoint_resume','native_resume','cancel_owned_process',
                        'normalized_events','model_override','effort_override','local_role','provider_options'))
POLICY_FIELDS={'schema','project_id','scope_token','role','required_capabilities',
               'max_estimated_cost_usd_micros','allow_unknown_cost','candidates'}
CANDIDATE_FIELDS={'key','profile','billing_mode','cost_quote'}
QUOTE_FIELDS={'estimated_cost_usd_micros','source_sha256','observed_at','expires_at'}


class RoutingDenied(ValueError):
    pass


def need(ok,message):
    if not ok:
        raise RoutingDenied(message)


def _int(value,low,high):
    return type(value) is int and low<=value<=high


def _hex(value,size=64):
    return isinstance(value,str) and re.fullmatch(r'[a-f0-9]{%d}'%size,value) is not None


def _key(value):
    return isinstance(value,str) and re.fullmatch(r'[a-z0-9][a-z0-9_.-]{0,63}',value) is not None


def _canonical(value):
    return json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False)


def _digest(value):
    return hashlib.sha256(_canonical(value).encode('ascii')).hexdigest()


def _now(now):
    if now is None:
        now=int(time.time())
    need(_int(now,0,runtime_budget.MAX_TIMESTAMP),'invalid trusted clock')
    return now


def validate_policy(policy):
    need(type(policy) is dict and set(policy)==POLICY_FIELDS and type(policy['schema']) is int and policy['schema']==SCHEMA,
         'unsupported routing policy schema')
    need(_int(policy['project_id'],1,2**63-1) and _hex(policy['scope_token'],32),'explicit routing project registration required')
    role=policy['role']
    need(isinstance(role,str) and role in providers.ROLES,'unknown task role')
    requirements=policy['required_capabilities']
    need(type(requirements) is list and all(isinstance(v,str) and v in CAPABILITIES for v in requirements) and
         len(requirements)==len(set(requirements)) and 'start' in requirements,'explicit known capabilities including start required')
    cap=policy['max_estimated_cost_usd_micros']
    need(cap is None or _int(cap,0,runtime_budget.MAX_AMOUNT),'invalid USD-micros routing cap')
    need(type(policy['allow_unknown_cost']) is bool,'explicit unknown cost rule required')
    candidates=policy['candidates']
    need(type(candidates) is list and 1<=len(candidates)<=MAX_CANDIDATES,'invalid candidate count')
    result=[]
    keys=set()
    profiles=set()
    for c in candidates:
        need(type(c) is dict and set(c)==CANDIDATE_FIELDS and _key(c['key']) and c['key'] not in keys,
             'invalid or duplicate candidate')
        keys.add(c['key'])
        profile=providers.validate_profile(c['profile'])
        # No implicit provider/role defaults accepted for reviewed candidates.
        need(type(c['profile']) is dict and {'provider','model','effort','role'}<=set(c['profile']) and
             profile['role']==role,'explicit matching provider profile required')
        encoded=providers.encode_profile(profile)
        need(encoded not in profiles,'duplicate provider/model/effort route')
        profiles.add(encoded)
        mode=c['billing_mode']
        need(mode in ('metered_api','subscription','unknown'),'model route cannot be classified as local no-API execution')
        quote=c['cost_quote']
        if quote is not None:
            need(mode=='metered_api' and type(quote) is dict and set(quote)==QUOTE_FIELDS and
                 _int(quote['estimated_cost_usd_micros'],1,runtime_budget.MAX_AMOUNT) and _hex(quote['source_sha256']) and
                 _int(quote['observed_at'],0,runtime_budget.MAX_TIMESTAMP) and
                 _int(quote['expires_at'],quote['observed_at']+1,runtime_budget.MAX_TIMESTAMP),
                 'only bounded explicit reviewed metered estimate with provenance and expiry accepted')
            quote=dict(quote)
        result.append({'key':c['key'],'profile':profile,'billing_mode':mode,'cost_quote':quote})
    return dict(policy,required_capabilities=sorted(requirements),candidates=result)


def policy_digest(policy):
    return _digest(validate_policy(policy))


@contextmanager
def _write(conn):
    need(not conn.in_transaction,'routing record owns transaction')
    conn.execute('BEGIN IMMEDIATE')
    try:
        yield
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


@contextmanager
def _snapshot(conn):
    own=not conn.in_transaction
    if own:
        conn.execute('BEGIN')
    try:
        yield
        if own:
            conn.commit()
    except BaseException:
        if own:
            conn.rollback()
        raise


def _exists(conn):
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='model_routing_policies'").fetchone())


def _scope_digest(token):
    return _digest(['agenthq-model-routing-scope',token])


def _scope(conn,pid,token):
    need(_int(pid,1,2**63-1) and _hex(token,32),'explicit project registration required')
    project_picker.require_scope(conn,pid,token)


def _init(conn):
    conn.execute('''CREATE TABLE IF NOT EXISTS model_routing_policies(
        policy_digest TEXT PRIMARY KEY,project_id INTEGER NOT NULL,scope_digest TEXT NOT NULL,
        policy_json TEXT NOT NULL,created_at INTEGER NOT NULL) WITHOUT ROWID''')
    conn.execute('CREATE INDEX IF NOT EXISTS model_routing_policies_scope ON model_routing_policies(project_id,scope_digest,created_at)')
    conn.execute("""CREATE TRIGGER IF NOT EXISTS model_routing_no_update BEFORE UPDATE ON model_routing_policies
        BEGIN SELECT RAISE(ABORT,'routing policy revisions are immutable'); END""")
    conn.execute("""CREATE TRIGGER IF NOT EXISTS model_routing_no_delete BEFORE DELETE ON model_routing_policies
        BEGIN SELECT RAISE(ABORT,'routing policy revisions are retained'); END""")
    conn.execute("""CREATE TRIGGER IF NOT EXISTS model_routing_no_replace BEFORE INSERT ON model_routing_policies
        WHEN EXISTS(SELECT 1 FROM model_routing_policies WHERE policy_digest=NEW.policy_digest)
        BEGIN SELECT RAISE(ABORT,'routing policy revisions cannot be replaced'); END""")


def record_policy(conn,policy,reviewed_digest,*,allow_record=False,now=None):
    """Trusted local operator records the exact reviewed immutable policy; never edits a task."""
    need(allow_record is True,'explicit local reviewed policy record required')
    p=validate_policy(policy)
    digest=_digest(p)
    need(reviewed_digest==digest,'routing policy changed after review')
    now=_now(now)
    with _write(conn):
        _scope(conn,p['project_id'],p['scope_token'])
        _init(conn)
        storage=dict(p)
        token=storage.pop('scope_token')
        body=_canonical(storage)
        sh=_scope_digest(token)
        old=conn.execute('SELECT * FROM model_routing_policies WHERE policy_digest=?',(digest,)).fetchone()
        if old:
            need(old['project_id']==p['project_id'] and old['scope_digest']==sh and old['policy_json']==body,
                 'stored routing policy mismatch')
            return {'policy_digest':digest,'recorded':False,'routing_performed':False}
        conn.execute('INSERT INTO model_routing_policies VALUES(?,?,?,?,?)',(digest,p['project_id'],sh,body,now))
        return {'policy_digest':digest,'recorded':True,'routing_performed':False}


def _load(conn,pid,token,digest):
    _scope(conn,pid,token)
    need(_hex(digest) and _exists(conn),'unknown routing policy')
    row=conn.execute('SELECT * FROM model_routing_policies WHERE policy_digest=? AND project_id=? AND scope_digest=?',
                     (digest,pid,_scope_digest(token))).fetchone()
    need(row is not None,'unknown routing policy in selected project')
    data=json.loads(row['policy_json'])
    need(type(data) is dict and 'scope_token' not in data and _canonical(data)==row['policy_json'],'stored policy format changed')
    p=validate_policy(dict(data,scope_token=token))
    need(_digest(p)==digest,'stored routing policy digest mismatch')
    return p,row['created_at']


def list_policies(conn,project_id,scope_token,*,limit=100):
    need(_int(limit,1,500),'invalid routing list limit')
    with _snapshot(conn):
        _scope(conn,project_id,scope_token)
        items=[]
        if _exists(conn):
            for row in conn.execute('SELECT policy_digest FROM model_routing_policies WHERE project_id=? AND scope_digest=? '
                                    'ORDER BY created_at DESC,policy_digest LIMIT ?',(project_id,_scope_digest(scope_token),limit)):
                p,created=_load(conn,project_id,scope_token,row[0])
                items.append({'policy_digest':row[0],'role':p['role'],'required_capabilities':p['required_capabilities'],
                              'candidate_count':len(p['candidates']),'max_estimated_cost_usd_micros':p['max_estimated_cost_usd_micros'],
                              'allow_unknown_cost':p['allow_unknown_cost'],'created_at':created})
        return {'items':items,'routing_performed':False}


def _price(candidate,now):
    quote=candidate['cost_quote']
    if quote is None:
        return None,'unknown'
    if quote['observed_at']>now or quote['expires_at']<=now:
        return None,'outside_reviewed_quote_window'
    return quote['estimated_cost_usd_micros'],'operator_reviewed_estimate'


def _preview(p,digest,now):
    # Local PATH presence and adapter contract only. Never invoke provider CLI,
    # auth, a model API, a price gateway or infer charges from token telemetry.
    availability={row['provider']:row for row in providers.availability()}
    primary,_=_price(p['candidates'][0],now)
    candidates=[]
    for i,c in enumerate(p['candidates']):
        profile=c['profile']
        provider=availability.get(profile['provider'],{})
        required=set(p['required_capabilities'])
        if profile['model']:
            required.add('model_override')
        if profile['effort']:
            required.add('effort_override')
        observed=provider.get('capabilities',{})
        absent=sorted(v for v in required if observed.get(v) is not True)
        cost,state=_price(c,now)
        reasons=[]
        if provider.get('execution')!='native':
            reasons.append('adapter_execution_not_enabled')
        if provider.get('present') is not True:
            reasons.append('local_executable_not_observed')
        if absent:
            reasons.append('required_capability_not_observed')
        if cost is None and (not p['allow_unknown_cost'] or p['max_estimated_cost_usd_micros'] is not None):
            reasons.append('unknown_cost_not_allowed')
        if cost is not None and p['max_estimated_cost_usd_micros'] is not None and cost>p['max_estimated_cost_usd_micros']:
            reasons.append('reviewed_cost_cap_exceeded')
        candidates.append({'key':c['key'],'profile':providers.public_profile(profile),'primary':i==0,'eligible':not reasons,'reasons':reasons,
                           'missing_capabilities':absent,'billing_mode':c['billing_mode'],
                           'estimated_cost_usd_micros':cost,'cost_state':state,
                           'cost_quote':c['cost_quote'],'requires_price_confirmation':i>0 and cost is not None and primary is not None and cost>primary,
                           'requires_unknown_confirmation':cost is None or (i>0 and primary is None),
                           'account_authorization':'unverified','provider_hard_spend_enforced':False})
    return {'policy_digest':digest,'role':p['role'],'required_capabilities':p['required_capabilities'],
            'max_estimated_cost_usd_micros':p['max_estimated_cost_usd_micros'],'allow_unknown_cost':p['allow_unknown_cost'],
            'candidates':candidates,'routing_performed':False,'account_authorization':'unverified',
            'model_availability':'unverified','fallback_mode':'explicit_only'}


def inspect_policy(conn,project_id,scope_token,policy_digest,*,now=None):
    with _snapshot(conn):
        p,_=_load(conn,project_id,scope_token,policy_digest)
        return _preview(p,policy_digest,_now(now))


def inspect_route(conn,project_id,scope_token,policy_digest,task_id,*,job_id=None,now=None):
    with _snapshot(conn):
        p,_=_load(conn,project_id,scope_token,policy_digest)
        need(_int(task_id,1,2**63-1),'invalid task id')
        task=mission.get_task(conn,task_id)
        need(task['project_id']==project_id and task['provider_profile']['role']==p['role'],
             'task belongs to another project or role')
        result=_preview(p,policy_digest,_now(now))
        result.update(project_id=project_id,task_id=task_id,task_status=task['status'],
                      current_attempt_id=task['current_attempt_id'],task_profile=providers.public_profile(task['provider_profile']),
                      task_context_digest=_digest(task),job=None)
        if job_id is not None:
            job=durable_jobs.get_job(conn,project_id,scope_token,job_id)
            need(job['task_id']==task_id and job['mission_id']==task['mission_id'],'reviewed job belongs to another task')
            result['job']={k:job[k] for k in ('id','generation','state','reviewed_digest','attempt_id')}
            current=False
            if job['state']=='queued':
                try:
                    spec=durable_jobs.build_spec(conn,project_id,scope_token,task['mission_id'],task_id)
                    current=durable_jobs.spec_digest(spec)==job['reviewed_digest']
                except (ValueError,RuntimeError,OSError):
                    current=False
            result['job']['manifest_current']=current
        for c in result['candidates']:
            c['profile_matches_task']=c['profile']==providers.public_profile(task['provider_profile'])
            c['existing_task_dispatch_compatible']=bool(c['profile_matches_task'] and task['status']=='queued' and
                (result['job'] is None or result['job']['manifest_current']))
        result['inspection_digest']=_digest(result)
        return result


def review_route(conn,project_id,scope_token,policy_digest,task_id,*,candidate_key,reviewed_inspection_digest,
                 allow_review=False,confirm_higher_cost=False,confirm_unknown_cost=False,job_id=None,now=None):
    """Choose one exact reviewed suggestion. No profile change, reservation or spawn."""
    need(allow_review is True and type(confirm_higher_cost) is bool and type(confirm_unknown_cost) is bool,
         'explicit local candidate review required')
    current=inspect_route(conn,project_id,scope_token,policy_digest,task_id,job_id=job_id,now=now)
    need(current['inspection_digest']==reviewed_inspection_digest,'routing context changed; review again')
    chosen=next((c for c in current['candidates'] if c['key']==candidate_key),None)
    need(chosen and chosen['eligible'],'requested route is not eligible')
    need(not chosen['requires_price_confirmation'] or confirm_higher_cost,'higher estimated cost requires explicit confirmation')
    need(not chosen['requires_unknown_confirmation'] or confirm_unknown_cost,'unknown/noncomparable cost requires explicit confirmation')
    # A caller may use this profile for a new separately reviewed task, never
    # rewrite the existing immutable provider profile or queue manifest.
    return {'policy_digest':policy_digest,'inspection_digest':reviewed_inspection_digest,
            'candidate_key':candidate_key,'provider_profile':providers.validate_profile(chosen['profile']),
            'budget_request':{'billing_mode':chosen['billing_mode'],'estimated_cost_usd_micros':chosen['estimated_cost_usd_micros']},
            'requires_budget_admission':True,'requires_runtime_authorization':True,
            'existing_task_dispatch_compatible':chosen['existing_task_dispatch_compatible'],
            'requires_new_reviewed_task_profile':not chosen['profile_matches_task'],
            'routing_performed':False,'provider_called':False,'account_authorization':'unverified'}
