"""Authenticated local rule resolution and one-use native manifest binding.

Rule text is inert guidance, never parsed as hard authority or interpolated into
commands/prompts. This is an opt-in gate for a trusted coordinator, not a legacy
runner intercept, OS sandbox, provider client or remote team server.
"""
from contextlib import contextmanager
import hashlib
import hmac
import json
from pathlib import Path
import re
import secrets

from . import registry, review_git, rule_library, runtime_manifest, team_access

MARKER='rule-resolver/1'
TABLES=frozenset(('rule_resolver_members','rule_resolver_policies','rule_resolver_profiles','rule_resolver_bindings'))
CAPS=frozenset(runtime_manifest._CAPABILITIES.values())
ACTIONS=frozenset(runtime_manifest._CAPABILITIES)
LIMITS={'timeout_seconds':3600,'max_output_bytes':16*1024*1024,'max_actions':16,
        'max_provider_cost_usd_micros':10**12}
FIELDS={'allow_capabilities','deny_capabilities','allow_actions','deny_actions','limits'}
MAX_GROUPS=32
MAX_ROWS=1024
MAX_BYTES=512*1024
_SHA=re.compile(r'[a-f0-9]{64}\Z')
_REV=re.compile(r'[a-f0-9]{32}\Z')
_TEAM=re.compile(r'[a-z][a-z0-9-]{0,40}\Z')


class ResolverError(ValueError):
    pass


def need(ok,message):
    if not ok:raise ResolverError(message)


def _canonical(value):
    try: raw=json.dumps(value,ensure_ascii=True,sort_keys=True,separators=(',',':'),allow_nan=False).encode('ascii')
    except (ValueError,TypeError,OverflowError,RecursionError):raise ResolverError('invalid resolver metadata') from None
    need(len(raw)<=MAX_BYTES,'resolver metadata limit')
    return raw


def _digest(value):
    return hashlib.sha256(_canonical(value)).hexdigest()


def _same(a,b):
    return type(a) is str and type(b) is str and hmac.compare_digest(a,b)


def _id(value,rx,message):
    need(type(value) is str and rx.fullmatch(value),message);return value


def _revision():
    return secrets.token_hex(16)


def _explicit(value):
    need(value is True,'explicit authenticated local approval required')


def _clock(now):
    return team_access._now(now)


def _policy(value):
    if value is None:return None
    need(type(value) is dict and set(value)==FIELDS,'invalid hard policy fields')
    result={}
    for key,allowed in (('allow_capabilities',CAPS),('deny_capabilities',CAPS),('allow_actions',ACTIONS),('deny_actions',ACTIONS)):
        values=value[key]
        if key.startswith('allow_') and values is None:result[key]=None;continue
        need(type(values) is list and all(type(v) is str and v in allowed for v in values)
             and len(values)==len(set(values)),'unsupported hard policy allow/deny set')
        result[key]=sorted(values)
    need(type(value['limits']) is dict and set(value['limits'])==set(LIMITS),'invalid hard limits')
    result['limits']={}
    for key,max_value in LIMITS.items():
        limit=value['limits'][key]
        need(limit is None or type(limit) is int and 0<=limit<=max_value,'invalid hard limit')
        result['limits'][key]=limit
    return result


def _profile(pin):
    if pin is None:return None
    need(type(pin) is dict and set(pin)=={'id','version','manifest_digest'},'invalid exact profile pin')
    rule_library._match(pin['id'],rule_library._ID,'invalid profile identifier');rule_library._version(pin['version'])
    _id(pin['manifest_digest'],_SHA,'invalid profile digest')
    return dict(pin)


def _read_row(row,validator):
    value=rule_library._decode(row['value_json'].encode('ascii'))
    result=validator(value)
    need(_canonical(result).decode('ascii')==row['value_json'] and _REV.fullmatch(row['revision']),'resolver record changed')
    return result


@contextmanager
def _read(conn):
    own=not conn.in_transaction
    if own:conn.execute('BEGIN')
    try:yield
    finally:
        if own:conn.rollback()


@contextmanager
def _write(conn):
    need(not conn.in_transaction,'unexpected resolver transaction')
    conn.execute('BEGIN IMMEDIATE')
    try:yield;conn.commit()
    except BaseException:conn.rollback();raise


@contextmanager
def _savepoint(conn):
    need(conn.in_transaction,'caller-owned resolver transaction required')
    conn.execute('SAVEPOINT rule_resolver_consume')
    try:yield
    except BaseException:
        conn.execute('ROLLBACK TO rule_resolver_consume');raise
    finally:conn.execute('RELEASE rule_resolver_consume')


def _ready(conn):
    names={r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND substr(name,1,14)='rule_resolver_'")}
    marker=conn.execute('SELECT value FROM meta WHERE key=?',(MARKER,)).fetchone()
    need((not names and not marker) or (names==TABLES and marker and marker[0]=='1'),'unknown resolver schema')
    return bool(names)


def _migrate(conn):
    need(conn.in_transaction,'resolver transaction required')
    if _ready(conn):return
    conn.execute('''CREATE TABLE rule_resolver_members(org_id TEXT NOT NULL,team_id TEXT NOT NULL,member_id TEXT NOT NULL,
        active INTEGER NOT NULL CHECK(active IN(0,1)),revision TEXT NOT NULL,
        PRIMARY KEY(org_id,team_id,member_id)) WITHOUT ROWID''')
    for table in ('rule_resolver_policies','rule_resolver_profiles'):
        conn.execute('CREATE TABLE '+table+'''(org_id TEXT NOT NULL,layer TEXT NOT NULL,subject TEXT NOT NULL,
            registration TEXT NOT NULL,value_json TEXT NOT NULL,revision TEXT NOT NULL,
            PRIMARY KEY(org_id,layer,subject,registration)) WITHOUT ROWID''')
    conn.execute('''CREATE TABLE rule_resolver_bindings(binding_id TEXT PRIMARY KEY,org_id TEXT NOT NULL,project_id INTEGER NOT NULL,
        registration TEXT NOT NULL,actor_id TEXT NOT NULL,review_digest TEXT NOT NULL,plan_digest TEXT NOT NULL,
        issued_at INTEGER NOT NULL,expires_at INTEGER NOT NULL,state TEXT NOT NULL CHECK(state IN('issued','consumed','revoked')),
        changed_at INTEGER NOT NULL,manifest_nonce TEXT) WITHOUT ROWID''')
    conn.execute("INSERT INTO meta(key,value) VALUES(?, '1')",(MARKER,))


def _cas(row,expected):
    need((row is None and expected is None) or (row is not None and type(expected) is str and _same(row['revision'],expected)),
         'resolver revision changed')


def _team(value):
    return _id(value,_TEAM,'invalid team identifier')


def _auth(conn,credential,org,permission,*,pid=None,token=None,now):
    return team_access.authorize_in_transaction(conn,credential,org,permission,project_id=pid,scope_token=token,now=now)


def _audit(conn,principal,pid,token,action,target,now,kind='policy'):
    team_access._emit(conn,team_access._scope(principal['org_id'],pid,token),principal['actor_id'],principal['role'],
                      action,kind,target,now)


def set_team_member(conn,credential,org_id,team_id,member_id,active,expected_revision,*,allow_change=False,now=None):
    """Team membership applies restrictions, never grants a project or credential."""
    _explicit(allow_change);_team(team_id);team_access._member(member_id);need(type(active) is bool,'invalid membership status')
    now=_clock(now)
    with _write(conn):
        principal=_auth(conn,credential,org_id,'members.manage',now=now)
        team_access._membership(conn,org_id,member_id,active=active);_migrate(conn)
        row=conn.execute('SELECT * FROM rule_resolver_members WHERE org_id=? AND team_id=? AND member_id=?',(org_id,team_id,member_id)).fetchone();_cas(row,expected_revision)
        count=conn.execute('SELECT COUNT(*) FROM rule_resolver_members WHERE org_id=? AND member_id=?',(org_id,member_id)).fetchone()[0]
        need(row is not None or count<MAX_GROUPS,'member team limit')
        rev=_revision()
        conn.execute('INSERT INTO rule_resolver_members VALUES(?,?,?,?,?) ON CONFLICT(org_id,team_id,member_id) DO UPDATE SET active=excluded.active,revision=excluded.revision',
                     (org_id,team_id,member_id,int(active),rev))
        _audit(conn,principal,None,None,'policy.update',_digest(['team-membership',org_id,team_id,member_id,rev]),now)
        return {'team_id':team_id,'member_id':member_id,'active':active,'revision':rev}


def _layer(conn,credential,org,layer,team,pid,token,now,*,assignment):
    need(type(layer) is str and layer in ('org','team','project','user'),'unsupported resolver layer')
    need((layer=='team' and _team(team)) or (layer!='team' and team is None),'unexpected team selector')
    if assignment or layer in ('project','user'):
        principal=_auth(conn,credential,org,'project.read' if layer=='user' else 'policy.configure',pid=pid,token=token,now=now)
        registration=principal['registration_digest']
        if layer in ('org','team'):_auth(conn,credential,org,'members.manage',now=now)
    else:
        need(pid is None and token is None,'unexpected project scope')
        principal=_auth(conn,credential,org,'members.manage',now=now);registration=''
    subject=team if layer=='team' else principal['actor_id'] if layer=='user' else ''
    return principal,(org,layer,subject,registration)


def _set(conn,table,key,value,expected):
    row=conn.execute('SELECT * FROM '+table+' WHERE org_id=? AND layer=? AND subject=? AND registration=?',key).fetchone();_cas(row,expected)
    need(row is not None or conn.execute('SELECT COUNT(*) FROM '+table+' WHERE org_id=?',(key[0],)).fetchone()[0]<MAX_ROWS,
         'resolver row limit')
    revision=_revision()
    conn.execute('INSERT INTO '+table+' VALUES(?,?,?,?,?,?) ON CONFLICT(org_id,layer,subject,registration) '
                 'DO UPDATE SET value_json=excluded.value_json,revision=excluded.revision',
                 (*key,_canonical(value).decode('ascii'),revision))
    return revision


def configure_policy(conn,credential,org_id,layer,policy,expected_revision,*,team_id=None,project_id=None,scope_token=None,allow_change=False,now=None):
    """None removes this layer only; lower layers cannot loosen any other layer."""
    _explicit(allow_change);value=_policy(policy);now=_clock(now)
    with _write(conn):
        principal,key=_layer(conn,credential,org_id,layer,team_id,project_id,scope_token,now,assignment=False);_migrate(conn)
        rev=_set(conn,'rule_resolver_policies',key,value,expected_revision)
        _audit(conn,principal,project_id,scope_token,'policy.update',_digest(['hard-policy',list(key),rev]),now)
        return {'layer':layer,'team_id':team_id,'revision':rev,'policy':value}



def inspect_layer(conn,credential,org_id,layer,*,team_id=None,project_id=None,scope_token=None,assignment=False,now=None):
    """Read an exact administrative/personal CAS revision without materializing state."""
    need(type(assignment) is bool,'invalid layer record kind')
    with _read(conn):
        _,key=_layer(conn,credential,org_id,layer,team_id,project_id,scope_token,_clock(now),assignment=assignment)
        table='rule_resolver_profiles' if assignment else 'rule_resolver_policies'
        row=conn.execute('SELECT * FROM '+table+' WHERE org_id=? AND layer=? AND subject=? AND registration=?',key).fetchone() if _ready(conn) else None
        return {'layer':layer,'team_id':team_id,'revision':row['revision'] if row else None,
                'profile' if assignment else 'policy':_read_row(row,_profile if assignment else _policy) if row else None}

def inspect_team_member(conn,credential,org_id,team_id,member_id,*,now=None):
    _team(team_id);team_access._member(member_id)
    with _read(conn):
        _auth(conn,credential,org_id,'members.manage',now=_clock(now));team_access._membership(conn,org_id,member_id)
        row=conn.execute('SELECT * FROM rule_resolver_members WHERE org_id=? AND team_id=? AND member_id=?',(org_id,team_id,member_id)).fetchone() if _ready(conn) else None
        if row:_id(row['revision'],_REV,'invalid team revision');need(row['active'] in (0,1),'invalid team state')
        return {'team_id':team_id,'member_id':member_id,'revision':row['revision'] if row else None,'active':bool(row['active']) if row else False}

def _current_profile(conn,pid,token,pin):
    if pin is None:return []
    sh=rule_library._scope(conn,pid,token)
    _,bundle,archived=rule_library._version_row(conn,pid,sh,pin['id'],pin['version'])
    need(not archived and bundle['manifest']['kind']=='profile' and _same(bundle['manifest']['manifest_digest'],pin['manifest_digest']),
         'profile archived or changed')
    refs=rule_library._profile_refs(conn,pid,sh,bundle,strict=True)
    observed={item['ref']:item for item in registry.inspect(conn,pid,expected_token=token)['entries']} if any(v['source']=='bundled' for v in refs) else {}
    for pin in refs:
        if pin['source']=='bundled':
            selected=observed.get(pin['ref']);need(selected and selected['status'] in ('enabled','not pinned'),'bundled rule pin disabled or stale')
            pin.update(pin_status=selected['status'],pin_revision=selected['revision'])
    return refs


def assign_profile(conn,credential,org_id,project_id,scope_token,layer,profile,expected_revision,*,team_id=None,allow_change=False,now=None):
    """Select existing exact project-local published guidance, never activate tools."""
    _explicit(allow_change);value=_profile(profile);now=_clock(now)
    with _write(conn):
        principal,key=_layer(conn,credential,org_id,layer,team_id,project_id,scope_token,now,assignment=True)
        _current_profile(conn,project_id,scope_token,value);_migrate(conn)
        rev=_set(conn,'rule_resolver_profiles',key,value,expected_revision)
        _audit(conn,principal,project_id,scope_token,'policy.update',_digest(['guidance-profile',list(key),rev]),now)
        return {'layer':layer,'team_id':team_id,'revision':rev,'profile':value,'activation_performed':False}


def _epoch(conn,principal,credential):
    # All actual append-only role-transition IDs, including remove/regrant ABA,
    # and access-session hash bind the review. No raw bearer or session hash leaves.
    rows=conn.execute('SELECT event_id FROM team_access_role_history WHERE org_id=? AND member_id=? AND '
                      '(registration_digest IS NULL OR registration_digest=?) ORDER BY event_id LIMIT 4097',
                      (principal['org_id'],principal['actor_id'],principal['registration_digest'])).fetchall()
    need(len(rows)<=4096 and all(_SHA.fullmatch(r[0]) for r in rows),'role history review limit')
    return _digest([principal['actor_id'],principal['role'],principal['org_role'],team_access._token_hash('access',credential),[r[0] for r in rows]])


def _resolve(conn,credential,org,pid,token,plan,now):
    principal=_auth(conn,credential,org,'job.dispatch',pid=pid,token=token,now=now)
    # Reject foreign scope before reading any Git object from a supplied plan.
    need(type(plan) is dict and type(plan.get('project_id')) is int and plan['project_id']==pid and
         _same(plan.get('scope_sha256'),hashlib.sha256(token.encode('ascii')).hexdigest()),'manifest project changed')
    exact=runtime_manifest._current_plan(conn,plan)
    try:
        head=review_git.git(Path(exact['repo']['path']),'rev-parse','--verify','HEAD').decode('ascii').strip()
        need(head==exact['repo']['commit_sha'],'repository HEAD changed')
    except (OSError,ValueError,RuntimeError,UnicodeError):raise ResolverError('repository HEAD unavailable or changed') from None
    registration=principal['registration_digest'];actor=principal['actor_id']
    present=_ready(conn)
    memberships=[]
    if present:
        rows=conn.execute('SELECT team_id,active,revision FROM rule_resolver_members WHERE org_id=? AND member_id=? ORDER BY team_id LIMIT ?',
                          (org,actor,MAX_GROUPS+1)).fetchall()
        need(len(rows)<=MAX_GROUPS,'member team limit')
        for r in rows:
            _team(r['team_id']);_id(r['revision'],_REV,'invalid team revision');need(r['active'] in (0,1),'invalid team state')
            memberships.append({'team_id':r['team_id'],'active':bool(r['active']),'revision':r['revision']})
    layers=[('org','')]+[('team',m['team_id']) for m in memberships if m['active']]+[('project',''),('user',actor)]
    allowed_caps=set(CAPS);allowed_actions=set(ACTIONS);denied_caps=set();denied_actions=set()
    limits={k:None for k in LIMITS};sources=[];guidance=[];conflicts=[];pins={};reasons=[]
    for layer,subject in layers:
        key=(org,layer,subject,registration if layer in ('project','user') else '')
        profkey=(org,layer,subject,registration)
        hard=conn.execute('SELECT * FROM rule_resolver_policies WHERE org_id=? AND layer=? AND subject=? AND registration=?',key).fetchone() if present else None
        prof=conn.execute('SELECT * FROM rule_resolver_profiles WHERE org_id=? AND layer=? AND subject=? AND registration=?',profkey).fetchone() if present else None
        policy=_read_row(hard,_policy) if hard else None;profile=_read_row(prof,_profile) if prof else None
        label=layer+(':'+subject if layer=='team' else '')
        sources.append({'layer':label,'policy_revision':hard['revision'] if hard else None,'profile_revision':prof['revision'] if prof else None,
                        'policy':policy,'profile':profile})
        if policy:
            for field,values in (('allow_capabilities',allowed_caps),('allow_actions',allowed_actions)):
                if policy[field] is not None:values.intersection_update(policy[field])
            denied_caps.update(policy['deny_capabilities']);denied_actions.update(policy['deny_actions'])
            for k,limit in policy['limits'].items():
                if limit is not None:limits[k]=limit if limits[k] is None else min(limits[k],limit)
        if profile:
            try:refs=_current_profile(conn,pid,token,profile)
            except ValueError:
                conflicts.append({'kind':'profile_unavailable','layer':label,'profile':profile});continue
            for pin in refs:
                item={k:pin[k] for k in ('source','ref','version','digest','pin_status','pin_revision') if k in pin};key=(item['source'],item['ref'])
                old=pins.get(key)
                if old is not None and old!=item:
                    conflicts.append({'kind':'incompatible_guidance_versions','layer':label,'first':old,'second':item})
                elif old is None:
                    pins[key]=item;guidance.append(dict(item,layer=label))
    allowed_caps-=denied_caps;allowed_actions-=denied_actions
    allowed_actions={a for a in allowed_actions if runtime_manifest._CAPABILITIES[a] in allowed_caps}
    for v in exact['capabilities']:
        if v not in allowed_caps:reasons.append({'kind':'capability_denied','value':v})
    for a in exact['actions']:
        if a['kind'] not in allowed_actions:reasons.append({'kind':'action_denied','value':a['kind']})
    for key,limit in limits.items():
        if limit is None:continue
        if key=='max_provider_cost_usd_micros':
            # Runtime plan has no current exact provider price/cost reservation.
            # A configured money ceiling cannot be silently assumed satisfied.
            if any(v.startswith('provider.') for v in exact['capabilities']):
                reasons.append({'kind':'provider_cost_binding_unavailable','limit':limit})
        elif exact['limits'][key]>limit:reasons.append({'kind':'hard_limit_exceeded','field':key,'requested':exact['limits'][key],'limit':limit})
    effective={'allow_capabilities':sorted(allowed_caps),'deny_capabilities':sorted(denied_caps),
               'allow_actions':sorted(allowed_actions),'deny_actions':sorted(denied_actions),'limits':limits}
    record={'org_id':org,'project_id':pid,'actor_id':actor,'registration':registration,'store':runtime_manifest._store_identity(conn),
            'access_epoch':_epoch(conn,principal,credential),'memberships':memberships,'sources':sources,'effective':effective,
            'guidance':guidance,'conflicts':conflicts,'denials':reasons,'plan_digest':runtime_manifest.plan_digest(exact),
            'commit_sha':exact['repo']['commit_sha'],'tree_oid':exact['repo']['tree_oid'],
            'snapshot_manifest_digest':exact['snapshot_manifest_digest'],'spec_digest':exact['spec_digest']}
    result={k:v for k,v in record.items() if k not in ('registration','store','access_epoch')}
    result.update(review_digest=_digest(record),eligible=not reasons and not conflicts,published_approval=False,
                  execution_authorized=False,activation_performed=False,legacy_runner_enforced=False)
    return principal,record,result


def preview_binding(conn,credential,org_id,project_id,scope_token,plan,*,now=None):
    with _read(conn):
        return _resolve(conn,credential,org_id,project_id,scope_token,plan,_clock(now))[2]


def approve_binding(conn,credential,org_id,project_id,scope_token,plan,reviewed_digest,*,allow_approve=False,ttl_seconds=300,now=None):
    """One-use reviewed binding, separate from the native HMAC signed envelope."""
    _explicit(allow_approve);_id(reviewed_digest,_SHA,'invalid reviewed digest');now=_clock(now)
    need(type(ttl_seconds) is int and 1<=ttl_seconds<=runtime_manifest.MAX_TTL and now+ttl_seconds<=team_access.MAX_TIMESTAMP,'invalid binding lifetime')
    with _write(conn):
        principal,record,result=_resolve(conn,credential,org_id,project_id,scope_token,plan,now)
        need(result['eligible'] and _same(result['review_digest'],reviewed_digest),'stale or denied rule review')
        _migrate(conn)
        need(conn.execute('SELECT COUNT(*) FROM rule_resolver_bindings WHERE org_id=?',(org_id,)).fetchone()[0]<MAX_ROWS,'resolver binding limit')
        bid=secrets.token_hex(32)
        conn.execute("INSERT INTO rule_resolver_bindings VALUES(?,?,?,?,?,?,?,?,?,'issued',?,NULL)",
                     (bid,org_id,project_id,record['registration'],principal['actor_id'],reviewed_digest,record['plan_digest'],now,now+ttl_seconds,now))
        _audit(conn,principal,project_id,scope_token,'policy.approve',bid,now)
        return {'binding_id':bid,'review_digest':reviewed_digest,'plan_digest':record['plan_digest'],'state':'issued','expires_at':now+ttl_seconds,
                'execution_authorized':False,'activation_performed':False}


def _binding(conn,principal,pid,bid,state,now):
    _id(bid,_SHA,'invalid reviewed binding identifier');need(_ready(conn),'unknown binding')
    row=conn.execute('SELECT * FROM rule_resolver_bindings WHERE binding_id=? AND org_id=? AND project_id=? AND registration=?',
                     (bid,principal['org_id'],pid,principal['registration_digest'])).fetchone()
    need(row and row['actor_id']==principal['actor_id'] and row['state']==state and row['issued_at']<=now<row['expires_at'],
         'binding stale, revoked, expired or unavailable')
    return row


def _check(conn,credential,org,pid,token,plan,bid,state,now):
    principal,record,view=_resolve(conn,credential,org,pid,token,plan,now);row=_binding(conn,principal,pid,bid,state,now)
    need(view['eligible'] and _same(view['review_digest'],row['review_digest']) and _same(record['plan_digest'],row['plan_digest']),
         'reviewed rules or manifest changed')
    return principal,row


def consume_binding_in_transaction(conn,credential,org_id,project_id,scope_token,plan,binding_id,envelope,*,authority,now=None):
    """Commit this and existing HMAC one-use consumption within the native claim tx.

    No operation is performed. The caller must enforce this gate at actual execution
    and repeat revalidation immediately before spawn.
    """
    now=_clock(now)
    with _savepoint(conn):
        principal,row=_check(conn,credential,org_id,project_id,scope_token,plan,binding_id,'issued',now)
        need(type(envelope) is dict and envelope.get('actor')==principal['actor_id'],'native reviewer identity mismatch')
        runtime_manifest.verify_and_consume(conn,envelope,plan,authority=authority,in_transaction=True,now=now)
        nonce=envelope['nonce']
        need(conn.execute("UPDATE rule_resolver_bindings SET state='consumed',changed_at=?,manifest_nonce=? WHERE binding_id=? AND state='issued'",
                          (now,nonce,binding_id)).rowcount==1,'binding consumption race')
        _audit(conn,principal,project_id,scope_token,'runtime_manifest.consume',binding_id,now,kind='runtime_manifest')
        return {'binding_id':binding_id,'state':'consumed','plan_digest':row['plan_digest'],'execution_attested':False}


def revalidate_binding_in_transaction(conn,credential,org_id,project_id,scope_token,plan,binding_id,envelope,*,authority,now=None):
    now=_clock(now);need(conn.in_transaction,'caller-owned resolver transaction required')
    principal,row=_check(conn,credential,org_id,project_id,scope_token,plan,binding_id,'consumed',now)
    need(type(envelope) is dict and envelope.get('actor')==principal['actor_id'] and _same(row['manifest_nonce'],envelope.get('nonce')),
         'native approval changed')
    runtime_manifest.revalidate_consumed(conn,envelope,plan,authority=authority,in_transaction=True,now=now)
    # Neither a longer native approval nor a longer binding extends the access
    # session. The caller uses this deadline for its owned-process watchdog.
    session=conn.execute('SELECT expires_at FROM team_access_credentials WHERE token_digest=?',
                         (team_access._token_hash('access', credential),)).fetchone()
    need(session is not None,'binding access expired')
    return {'binding_id':binding_id,'state':'consumed','plan_digest':row['plan_digest'],
            'expires_at':min(row['expires_at'],session[0],envelope['expires_at']),'execution_attested':False}


def revoke_binding(conn,credential,org_id,project_id,scope_token,binding_id,*,allow_revoke=False,now=None):
    _explicit(allow_revoke);_id(binding_id,_SHA,'invalid binding identifier');now=_clock(now)
    with _write(conn):
        principal=_auth(conn,credential,org_id,'project.read',pid=project_id,token=scope_token,now=now)
        need(_ready(conn),'unknown binding')
        row=conn.execute('SELECT * FROM rule_resolver_bindings WHERE binding_id=? AND org_id=? AND project_id=? AND registration=?',
                         (binding_id,org_id,project_id,principal['registration_digest'])).fetchone()
        need(row and row['state'] in ('issued','consumed'),'unknown or ended binding')
        if row['actor_id']!=principal['actor_id']:
            principal=_auth(conn,credential,org_id,'policy.configure',pid=project_id,token=scope_token,now=now)
        conn.execute("UPDATE rule_resolver_bindings SET state='revoked',changed_at=? WHERE binding_id=?",(now,binding_id))
        _audit(conn,principal,project_id,scope_token,'policy.revoke',binding_id,now)
        return {'binding_id':binding_id,'state':'revoked','process_stopped':False}


def quarantine_after_restore_in_transaction(conn):
    """Preserve hard policies and profile pins, invalidate inherited mutable CAS and bindings."""
    need(conn.in_transaction,'restore transaction required')
    if not _ready(conn):return 0
    expected={
      'rule_resolver_members':{'org_id','team_id','member_id','active','revision'},
      'rule_resolver_policies':{'org_id','layer','subject','registration','value_json','revision'},
      'rule_resolver_profiles':{'org_id','layer','subject','registration','value_json','revision'},
      'rule_resolver_bindings':{'binding_id','org_id','project_id','registration','actor_id','review_digest','plan_digest','issued_at','expires_at','state','changed_at','manifest_nonce'}}
    for table,columns in expected.items():need({row[1] for row in conn.execute('PRAGMA table_info('+table+')')}==columns,'unknown restored resolver schema')
    for table in ('rule_resolver_members','rule_resolver_policies','rule_resolver_profiles'):
        conn.execute('UPDATE '+table+' SET revision=lower(hex(randomblob(16)))')
    return conn.execute("UPDATE rule_resolver_bindings SET state='revoked',changed_at=? WHERE state IN ('issued','consumed')",(_clock(None),)).rowcount
