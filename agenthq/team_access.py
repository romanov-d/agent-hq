"""Local authenticated team boundary, NOT a public dashboard or external IdP.

The local owner bootstraps each org and explicitly admits project registrations.
All subsequent authority is derived from high-entropy bearer credentials,
current membership and exact project grants, not caller-provided actor/role.
"""
from contextlib import contextmanager
import hashlib
import json
import re
import secrets
import time

from . import audit_ledger, project_picker

ROLES = frozenset(('viewer','reviewer','operator','admin'))
MAX_TIMESTAMP = 4102444800
MAX_ACCESS_TTL = 30 * 86400
MAX_INVITE_TTL = 7 * 86400
MAX_GRANTS = 64
ROLE_EVENT_PREFIX = '726f6c652d76312d'  # role-v1-, distinguishes role evidence from ordinary event IDs
ORG_PERMISSIONS = {'org.read': ROLES, 'org.counts': frozenset(('admin',)),
                   'org.audit.read': frozenset(('admin',)), 'members.manage': frozenset(('admin',)),
                   'projects.register': frozenset(('admin',)), 'projects.grant': frozenset(('admin',))}
READ = frozenset(('project.read','project.counts'))
REVIEW = frozenset(('review.read','review.decide'))
OPERATE = frozenset(('mission.write','job.enqueue','job.dispatch','job.cancel','review.submit','provider.observe','provider.apply_issue'))
PROJECT_PERMISSIONS = {'viewer':READ,'reviewer':READ|REVIEW,'operator':READ|OPERATE,
                       'admin':READ|REVIEW|OPERATE|frozenset(('project.configure','policy.configure','budget.configure','audit.read'))}
PROJECT_ACTIONS = frozenset().union(*PROJECT_PERMISSIONS.values())


class AccessDenied(ValueError):
    pass


def need(ok, message='access denied'):
    if not ok:
        raise AccessDenied(message)


def _int(value, low, high):
    return type(value) is int and low <= value <= high


def _org(value):
    need(isinstance(value,str) and re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,63}',value) and not value.startswith(('hqa_','hqi_')),'invalid organization identifier')
    return value


def _member(value):
    need(isinstance(value,str) and re.fullmatch(r'[a-f0-9]{32}',value),'invalid member identifier')
    return value


def _role(value):
    need(isinstance(value,str) and value in ROLES,'unknown role')
    return value


def _target(value):
    need(_int(value,1,2**63-1) or isinstance(value,str) and re.fullmatch(r'(?:[a-f0-9]{32}|[a-f0-9]{40}|[a-f0-9]{64})',value),
         'invalid opaque review subject identifier')
    # Distinguish int 1 from string '1' without storing arbitrary payload.
    return ('i:%d'%value) if type(value) is int else 's:'+value


def _now(now):
    if now is None:
        now=int(time.time())
    need(_int(now,0,MAX_TIMESTAMP),'invalid trusted clock')
    return now


def _expiry(now,ttl,maximum):
    need(_int(ttl,1,maximum) and now+ttl<=MAX_TIMESTAMP,'invalid credential lifetime')
    return now+ttl


def _digest(kind,value):
    return hashlib.sha256(('agenthq.team-access/v1:'+kind+':'+value).encode('ascii')).hexdigest()


def _token_hash(kind,value):
    prefix='hqi_' if kind=='invite' else 'hqa_'
    need(isinstance(value,str) and re.fullmatch(prefix+r'[A-Za-z0-9_-]{43}',value),
         'invalid or expired credential')
    return _digest(kind,value)


def _new_token(kind):
    raw=('hqi_' if kind=='invite' else 'hqa_')+secrets.token_urlsafe(32)
    return raw,_token_hash(kind,raw)


def _project_digest(token):
    need(isinstance(token,str) and re.fullmatch(r'[a-f0-9]{32}',token),'project access denied')
    return _digest('project-registration',token)


def _scope(org,project_id=None,token=None):
    return {'org_id':org,'project_id':project_id,'scope_token':token}


@contextmanager
def _write(conn):
    need(not conn.in_transaction,'use caller-owned *_in_transaction API')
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


def _require_tx(conn):
    need(conn.in_transaction,'caller must hold transaction')


_DDL=(
    '''CREATE TABLE IF NOT EXISTS team_access_orgs(org_id TEXT PRIMARY KEY, created_at INTEGER NOT NULL) WITHOUT ROWID''',
    '''CREATE TABLE IF NOT EXISTS team_access_members(
       member_id TEXT PRIMARY KEY,org_id TEXT NOT NULL REFERENCES team_access_orgs(org_id),
       org_role TEXT NOT NULL,state TEXT NOT NULL,created_at INTEGER NOT NULL,updated_at INTEGER NOT NULL,
       CHECK(org_role IN ('viewer','reviewer','operator','admin')),CHECK(state IN ('invited','active','revoked'))) WITHOUT ROWID''',
    '''CREATE INDEX IF NOT EXISTS team_access_members_org ON team_access_members(org_id,state,org_role)''',
    '''CREATE TABLE IF NOT EXISTS team_access_invitations(
       token_digest TEXT PRIMARY KEY,member_id TEXT NOT NULL REFERENCES team_access_members(member_id),
       issued_at INTEGER NOT NULL,expires_at INTEGER NOT NULL,consumed_at INTEGER,revoked_at INTEGER) WITHOUT ROWID''',
    '''CREATE TABLE IF NOT EXISTS team_access_credentials(
       token_digest TEXT PRIMARY KEY,member_id TEXT NOT NULL REFERENCES team_access_members(member_id),
       issued_at INTEGER NOT NULL,expires_at INTEGER NOT NULL,revoked_at INTEGER) WITHOUT ROWID''',
    '''CREATE INDEX IF NOT EXISTS team_access_credentials_member ON team_access_credentials(member_id)''',
    '''CREATE TABLE IF NOT EXISTS team_access_project_ids(
       project_id INTEGER PRIMARY KEY,org_id TEXT NOT NULL REFERENCES team_access_orgs(org_id)) WITHOUT ROWID''',
    '''CREATE TABLE IF NOT EXISTS team_access_projects(
       registration_digest TEXT PRIMARY KEY,project_id INTEGER NOT NULL REFERENCES team_access_project_ids(project_id),
       org_id TEXT NOT NULL REFERENCES team_access_orgs(org_id),created_at INTEGER NOT NULL) WITHOUT ROWID''',
    '''CREATE INDEX IF NOT EXISTS team_access_projects_org ON team_access_projects(org_id,project_id)''',
    '''CREATE TRIGGER IF NOT EXISTS team_access_project_ids_fixed_update BEFORE UPDATE ON team_access_project_ids
       BEGIN SELECT RAISE(ABORT,'project tenant binding is immutable'); END''',
    '''CREATE TRIGGER IF NOT EXISTS team_access_project_ids_fixed_delete BEFORE DELETE ON team_access_project_ids
       BEGIN SELECT RAISE(ABORT,'project tenant binding is retained'); END''',
    '''CREATE TRIGGER IF NOT EXISTS team_access_project_ids_fixed_replace BEFORE INSERT ON team_access_project_ids
       WHEN EXISTS(SELECT 1 FROM team_access_project_ids WHERE project_id=NEW.project_id)
       BEGIN SELECT RAISE(ABORT,'project tenant binding cannot be replaced'); END''',
    '''CREATE TRIGGER IF NOT EXISTS team_access_projects_fixed_update BEFORE UPDATE ON team_access_projects
       BEGIN SELECT RAISE(ABORT,'project registration is immutable'); END''',
    '''CREATE TRIGGER IF NOT EXISTS team_access_projects_fixed_delete BEFORE DELETE ON team_access_projects
       BEGIN SELECT RAISE(ABORT,'project registration is retained'); END''',
    '''CREATE TRIGGER IF NOT EXISTS team_access_projects_fixed_replace BEFORE INSERT ON team_access_projects
       WHEN EXISTS(SELECT 1 FROM team_access_projects WHERE registration_digest=NEW.registration_digest)
       BEGIN SELECT RAISE(ABORT,'project registration cannot be replaced'); END''',
    '''CREATE TRIGGER IF NOT EXISTS team_access_member_scope_fixed BEFORE UPDATE OF member_id,org_id ON team_access_members
       BEGIN SELECT RAISE(ABORT,'member organization is immutable'); END''',
    '''CREATE TABLE IF NOT EXISTS team_access_grants(
       registration_digest TEXT NOT NULL REFERENCES team_access_projects(registration_digest),
       member_id TEXT NOT NULL REFERENCES team_access_members(member_id), role TEXT NOT NULL,
       active INTEGER NOT NULL,updated_at INTEGER NOT NULL,
       PRIMARY KEY(registration_digest,member_id),CHECK(role IN ('viewer','reviewer','operator','admin')),
       CHECK(active IN (0,1))) WITHOUT ROWID''',
    '''CREATE TABLE IF NOT EXISTS team_access_role_history(
       event_id TEXT PRIMARY KEY,org_id TEXT NOT NULL,registration_digest TEXT,member_id TEXT NOT NULL,
       previous_role TEXT,new_role TEXT,changed_at INTEGER NOT NULL,nonce TEXT NOT NULL) WITHOUT ROWID''',
    '''CREATE TRIGGER IF NOT EXISTS team_access_history_no_update BEFORE UPDATE ON team_access_role_history
       BEGIN SELECT RAISE(ABORT,'role history is append-only'); END''',
    '''CREATE TRIGGER IF NOT EXISTS team_access_history_no_delete BEFORE DELETE ON team_access_role_history
       BEGIN SELECT RAISE(ABORT,'role history is append-only'); END''',
    '''CREATE TRIGGER IF NOT EXISTS team_access_history_no_replace BEFORE INSERT ON team_access_role_history
       WHEN EXISTS(SELECT 1 FROM team_access_role_history WHERE event_id=NEW.event_id)
       BEGIN SELECT RAISE(ABORT,'role history is append-only'); END''',
    '''CREATE TABLE IF NOT EXISTS team_access_review_subjects(
       registration_digest TEXT NOT NULL REFERENCES team_access_projects(registration_digest),
       subject_key TEXT NOT NULL,author_id TEXT NOT NULL REFERENCES team_access_members(member_id),
       created_at INTEGER NOT NULL,PRIMARY KEY(registration_digest,subject_key)) WITHOUT ROWID''',
    '''CREATE TABLE IF NOT EXISTS team_access_review_decisions(
       registration_digest TEXT NOT NULL,subject_key TEXT NOT NULL,
       reviewer_id TEXT NOT NULL REFERENCES team_access_members(member_id),decision TEXT NOT NULL,
       decided_at INTEGER NOT NULL,PRIMARY KEY(registration_digest,subject_key),
       FOREIGN KEY(registration_digest,subject_key) REFERENCES team_access_review_subjects(registration_digest,subject_key),
       CHECK(decision IN ('accepted','changes'))) WITHOUT ROWID''',
)
_TABLES=frozenset(('team_access_orgs','team_access_members','team_access_invitations','team_access_credentials',
                   'team_access_project_ids','team_access_projects','team_access_grants','team_access_role_history',
                   'team_access_review_subjects','team_access_review_decisions'))


def _exists(conn):
    names={r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'team_access_%'")}
    found=names&_TABLES
    need(not found or found==_TABLES,'incomplete team access storage')
    return bool(found)


def initialize_in_transaction(conn):
    _require_tx(conn)
    _exists(conn)
    for ddl in _DDL:
        conn.execute(ddl)
    audit_ledger.initialize_in_transaction(conn)


def initialize(conn):
    with _write(conn):
        initialize_in_transaction(conn)


def _emit(conn,scope,actor,role,action,target_kind,target_id,now,*,event_id=None):
    eid=event_id
    if eid is None:
        eid=secrets.token_hex(32)
        while eid.startswith(ROLE_EVENT_PREFIX):
            eid=secrets.token_hex(32)
    audit_ledger.append_in_transaction(conn,scope,{'event_id':eid,'actor_id':actor,'actor_role':role,
        'action':action,'target_kind':target_kind,'target_id':target_id,'outcome':'committed'},occurred_at=now)
    return eid


def _role_event_id(org,registration,member,previous,new,now,nonce):
    value=json.dumps([org,registration,member,previous,new,now,nonce],separators=(',',':'),ensure_ascii=True)
    return ROLE_EVENT_PREFIX+_digest('role-transition',value)[len(ROLE_EVENT_PREFIX):]


def _record_role_change(conn,scope,actor,actor_role,action,member,previous,new,now):
    # The audit event ID commits to the typed prior/new-role evidence. A marked
    # event also detects deletion of its linked role evidence in verification.
    org=scope['org_id']
    registration=_project_digest(scope['scope_token']) if scope['project_id'] is not None else None
    nonce=secrets.token_hex(16)
    eid=_role_event_id(org,registration,member,previous,new,now,nonce)
    _emit(conn,scope,actor,actor_role,action,'membership',member,now,event_id=eid)
    conn.execute('INSERT INTO team_access_role_history VALUES(?,?,?,?,?,?,?,?)',
                 (eid,org,registration,member,previous,new,now,nonce))


def _issue_access(conn,member,now,ttl):
    expiry=_expiry(now,ttl,MAX_ACCESS_TTL)
    raw,hashed=_new_token('access')
    conn.execute('INSERT INTO team_access_credentials VALUES(?,?,?,?,NULL)',(hashed,member,now,expiry))
    return raw,expiry


def _authenticate(conn,credential,org,now):
    org=_org(org)
    hashed=_token_hash('access',credential)
    need(_exists(conn),'invalid or expired credential')
    row=conn.execute('''SELECT m.member_id,m.org_id,m.org_role,m.state,c.issued_at,c.expires_at,c.revoked_at
        FROM team_access_credentials c JOIN team_access_members m ON m.member_id=c.member_id
        WHERE c.token_digest=?''',(hashed,)).fetchone()
    need(row and row['org_id']==org and row['state']=='active' and row['revoked_at'] is None and
         row['issued_at']<=now<row['expires_at'] and row['org_role'] in ROLES,'invalid or expired credential')
    return {'org_id':org,'actor_id':row['member_id'],'org_role':row['org_role']}


def _live_project(conn,org,pid,token):
    need(_int(pid,1,2**63-1),'project access denied')
    digest=_project_digest(token)
    try:
        project_picker.require_scope(conn,pid,token)
    except (ValueError,RuntimeError) as exc:
        raise AccessDenied('project access denied') from exc
    row=conn.execute('''SELECT p.org_id,p.project_id,i.org_id AS owner_org
        FROM team_access_projects p JOIN team_access_project_ids i ON i.project_id=p.project_id
        WHERE p.registration_digest=?''',(digest,)).fetchone()
    need(row and row['org_id']==org and row['owner_org']==org and row['project_id']==pid,'project access denied')
    return digest


def _grant_role(conn,digest,member):
    row=conn.execute('SELECT role,active FROM team_access_grants WHERE registration_digest=? AND member_id=?',
                     (digest,member)).fetchone()
    return row['role'] if row and row['active']==1 and row['role'] in ROLES else None


def _authorize(conn,credential,org,permission,project_id,scope_token,subject_id,now):
    identity=_authenticate(conn,credential,org,now)
    need(isinstance(permission,str),'unknown permission')
    if permission in ORG_PERMISSIONS:
        need(project_id is None and scope_token is None and subject_id is None,'invalid organization permission scope')
        need(identity['org_role'] in ORG_PERMISSIONS[permission],'permission denied')
        return dict(identity,role=identity['org_role'],permission=permission,project_id=None)
    need(permission in PROJECT_ACTIONS,'unknown permission')
    registration=_live_project(conn,org,project_id,scope_token)
    role=_grant_role(conn,registration,identity['actor_id'])
    need(role is not None and permission in PROJECT_PERMISSIONS[role],'permission denied')
    result=dict(identity,role=role,permission=permission,project_id=project_id,registration_digest=registration)
    if permission=='review.decide':
        key=_target(subject_id)
        row=conn.execute('SELECT author_id FROM team_access_review_subjects WHERE registration_digest=? AND subject_key=?',
                         (registration,key)).fetchone()
        need(row and row['author_id']!=identity['actor_id'],'independent review required')
        # P4 managed review subjects additionally require the exact assigned
        # independent reviewer and still-current checkpoint. Ordinary local
        # opaque subjects retain the original independent-review contract.
        from . import team_ownership
        team_ownership.require_assigned_reviewer_in_transaction(conn,result,scope_token,subject_id,now)
    else:
        need(subject_id is None,'unexpected review subject')
    return result


def authorize_in_transaction(conn,credential,org_id,permission,*,project_id=None,scope_token=None,subject_id=None,now=None):
    """Use in the same mutation write transaction; returned principal is not a reusable auth token."""
    _require_tx(conn)
    return _authorize(conn,credential,org_id,permission,project_id,scope_token,subject_id,_now(now))


def authorize(conn,credential,org_id,permission,*,project_id=None,scope_token=None,subject_id=None,now=None):
    """Read-only permission check; do NOT cache this result for later writes."""
    with _snapshot(conn):
        return authorize_in_transaction(conn,credential,org_id,permission,project_id=project_id,
                                        scope_token=scope_token,subject_id=subject_id,now=now)


def bootstrap_in_transaction(conn,org_id,*,owner_authorized=False,ttl_seconds=86400,now=None):
    """Trusted local owner operation; never a public endpoint/JSON flag."""
    need(owner_authorized is True,'explicit local owner bootstrap required')
    org,now=_org(org_id),_now(now)
    _expiry(now,ttl_seconds,MAX_ACCESS_TTL)
    initialize_in_transaction(conn)
    need(not conn.execute('SELECT 1 FROM team_access_orgs WHERE org_id=?',(org,)).fetchone(),'organization already exists')
    member=secrets.token_hex(16)
    conn.execute('INSERT INTO team_access_orgs VALUES(?,?)',(org,now))
    conn.execute("INSERT INTO team_access_members VALUES(?,?,?,'active',?,?)",(member,org,'admin',now,now))
    scope=_scope(org)
    _emit(conn,scope,'local-owner','owner','organization.create','organization',org,now)
    _record_role_change(conn,scope,'local-owner','owner','membership.add',member,None,'admin',now)
    credential,expiry=_issue_access(conn,member,now,ttl_seconds)
    _emit(conn,scope,'local-owner','owner','session.start','session',member,now)
    return {'org_id':org,'member_id':member,'credential':credential,'expires_at':expiry}


def bootstrap(conn,org_id,*,owner_authorized=False,ttl_seconds=86400,now=None):
    with _write(conn):
        return bootstrap_in_transaction(conn,org_id,owner_authorized=owner_authorized,ttl_seconds=ttl_seconds,now=now)


def register_project_in_transaction(conn,credential,org_id,project_id,scope_token,*,owner_authorized=False,now=None):
    """Initial registration requires trusted owner approval in addition to org-admin authority."""
    need(owner_authorized is True,'explicit local owner project admission required')
    now=_now(now)
    principal=authorize_in_transaction(conn,credential,org_id,'projects.register',now=now)
    org=principal['org_id']
    need(_int(project_id,1,2**63-1),'project access denied')
    digest=_project_digest(scope_token)
    try:
        project_picker.require_scope(conn,project_id,scope_token)
    except (ValueError,RuntimeError) as exc:
        raise AccessDenied('project access denied') from exc
    owner=conn.execute('SELECT org_id FROM team_access_project_ids WHERE project_id=?',(project_id,)).fetchone()
    need(not owner or owner['org_id']==org,'project access denied')
    prior=conn.execute('SELECT org_id,project_id FROM team_access_projects WHERE registration_digest=?',(digest,)).fetchone()
    if prior:
        need(prior['org_id']==org and prior['project_id']==project_id,'project access denied')
        return {'changed':False,'project_id':project_id}
    if not owner:
        conn.execute('INSERT INTO team_access_project_ids VALUES(?,?)',(project_id,org))
    conn.execute('INSERT INTO team_access_projects VALUES(?,?,?,?)',(digest,project_id,org,now))
    _emit(conn,_scope(org,project_id,scope_token),principal['actor_id'],principal['role'],'project.import','project',project_id,now)
    # Do NOT give an org admin implicit project data rights on registration.
    return {'changed':True,'project_id':project_id}


def register_project(conn,credential,org_id,project_id,scope_token,*,owner_authorized=False,now=None):
    with _write(conn):
        return register_project_in_transaction(conn,credential,org_id,project_id,scope_token,
                                               owner_authorized=owner_authorized,now=now)


def _membership(conn,org,member,*,active=False):
    _member(member)
    row=conn.execute('SELECT * FROM team_access_members WHERE member_id=? AND org_id=?',(member,org)).fetchone()
    need(row and (not active or row['state']=='active'),'member access denied')
    return row


def _set_grant(conn,principal,pid,token,member,role,now,*,invited=False):
    org=principal['org_id']
    digest=_live_project(conn,org,pid,token)
    target=_membership(conn,org,member,active=not invited)
    need(target['state'] in ('active','invited') if invited else target['state']=='active','member access denied')
    previous=_grant_role(conn,digest,member)
    if previous==role:
        return False
    if role is None:
        conn.execute('UPDATE team_access_grants SET active=0,updated_at=? WHERE registration_digest=? AND member_id=?',
                     (now,digest,member))
        action='membership.remove'
    else:
        _role(role)
        conn.execute('INSERT INTO team_access_grants VALUES(?,?,?,?,?) ON CONFLICT(registration_digest,member_id) '
                     'DO UPDATE SET role=excluded.role,active=1,updated_at=excluded.updated_at',(digest,member,role,1,now))
        action='membership.add' if previous is None else 'membership.update'
    _record_role_change(conn,_scope(org,pid,token),principal['actor_id'],principal['role'],action,member,previous,role,now)
    return True


def invite_in_transaction(conn,credential,org_id,role,*,project_grants=None,ttl_seconds=3600,now=None):
    now,role=_now(now),_role(role)
    expiry=_expiry(now,ttl_seconds,MAX_INVITE_TTL)
    principal=authorize_in_transaction(conn,credential,org_id,'members.manage',now=now)
    org=principal['org_id']
    grants=[] if project_grants is None else project_grants
    need(type(grants) is list and len(grants)<=MAX_GRANTS,'invalid invitation grants')
    seen=set()
    for grant in grants:
        need(type(grant) is dict and set(grant)=={'project_id','scope_token','role'},'invalid invitation grant')
        _role(grant['role'])
        digest=_live_project(conn,org,grant['project_id'],grant['scope_token'])
        need(digest not in seen,'duplicate invitation grant')
        seen.add(digest)
    member=secrets.token_hex(16)
    conn.execute("INSERT INTO team_access_members VALUES(?,?,?,'invited',?,?)",(member,org,role,now,now))
    _record_role_change(conn,_scope(org),principal['actor_id'],principal['role'],'membership.invite',member,None,role,now)
    for grant in grants:
        _set_grant(conn,principal,grant['project_id'],grant['scope_token'],member,grant['role'],now,invited=True)
    raw,hashed=_new_token('invite')
    conn.execute('INSERT INTO team_access_invitations VALUES(?,?,?,?,NULL,NULL)',(hashed,member,now,expiry))
    return {'org_id':org,'member_id':member,'invitation':raw,'expires_at':expiry}


def invite(conn,credential,org_id,role,*,project_grants=None,ttl_seconds=3600,now=None):
    with _write(conn):
        return invite_in_transaction(conn,credential,org_id,role,project_grants=project_grants,ttl_seconds=ttl_seconds,now=now)


def activate_in_transaction(conn,org_id,invitation,*,ttl_seconds=86400,now=None):
    _require_tx(conn)
    org,now=_org(org_id),_now(now)
    _expiry(now,ttl_seconds,MAX_ACCESS_TTL)
    hashed=_token_hash('invite',invitation)
    need(_exists(conn),'invalid or expired invitation')
    row=conn.execute('''SELECT i.*,m.org_id,m.org_role,m.state FROM team_access_invitations i
        JOIN team_access_members m ON m.member_id=i.member_id WHERE i.token_digest=?''',(hashed,)).fetchone()
    need(row and row['org_id']==org and row['state']=='invited' and row['consumed_at'] is None and row['revoked_at'] is None and
         row['issued_at']<=now<row['expires_at'] and row['org_role'] in ROLES,'invalid or expired invitation')
    # A grant pinned to a replaced project is not usable. Fail activation
    # instead of silently turning an invitation into access to another project.
    for grant in conn.execute('''SELECT p.project_id,p.registration_digest,r.scope_token FROM team_access_grants g
          JOIN team_access_projects p ON p.registration_digest=g.registration_digest
          LEFT JOIN projects r ON r.id=p.project_id WHERE g.member_id=? AND g.active=1''',(row['member_id'],)):
        need(grant['scope_token'] is not None and _project_digest(grant['scope_token'])==grant['registration_digest'],
             'invitation refers to replaced project')
    member,role=row['member_id'],row['org_role']
    changed=conn.execute('UPDATE team_access_invitations SET consumed_at=? WHERE token_digest=? AND consumed_at IS NULL AND revoked_at IS NULL',
                         (now,hashed))
    need(changed.rowcount==1,'invalid or expired invitation')
    conn.execute("UPDATE team_access_members SET state='active',updated_at=? WHERE member_id=?",(now,member))
    credential,expiry=_issue_access(conn,member,now,ttl_seconds)
    _emit(conn,_scope(org),member,role,'membership.add','membership',member,now)
    _emit(conn,_scope(org),member,role,'session.start','session',member,now)
    return {'org_id':org,'member_id':member,'credential':credential,'expires_at':expiry}


def activate(conn,org_id,invitation,*,ttl_seconds=86400,now=None):
    with _write(conn):
        return activate_in_transaction(conn,org_id,invitation,ttl_seconds=ttl_seconds,now=now)


def _last_admin_guard(conn,row):
    if row['state']=='active' and row['org_role']=='admin':
        count=conn.execute("SELECT COUNT(*) FROM team_access_members WHERE org_id=? AND state='active' AND org_role='admin'",(row['org_id'],)).fetchone()[0]
        need(count>1,'cannot remove last active organization admin')


def change_org_role_in_transaction(conn,credential,org_id,member_id,role,*,now=None):
    now,role=_now(now),_role(role)
    principal=authorize_in_transaction(conn,credential,org_id,'members.manage',now=now)
    row=_membership(conn,org_id,member_id,active=True)
    if row['org_role']==role:
        return {'changed':False}
    if role!='admin':
        _last_admin_guard(conn,row)
    conn.execute('UPDATE team_access_members SET org_role=?,updated_at=? WHERE member_id=?',(role,now,member_id))
    _record_role_change(conn,_scope(org_id),principal['actor_id'],principal['role'],'membership.update',member_id,row['org_role'],role,now)
    return {'changed':True}


def change_org_role(conn,credential,org_id,member_id,role,*,now=None):
    with _write(conn):
        return change_org_role_in_transaction(conn,credential,org_id,member_id,role,now=now)


def change_project_role_in_transaction(conn,credential,org_id,project_id,scope_token,member_id,role,*,now=None):
    """Set explicit project role or revoke with None, independent of org role."""
    now=_now(now)
    if role is not None:
        _role(role)
    principal=authorize_in_transaction(conn,credential,org_id,'projects.grant',now=now)
    changed=_set_grant(conn,principal,project_id,scope_token,member_id,role,now)
    return {'changed':changed}


def change_project_role(conn,credential,org_id,project_id,scope_token,member_id,role,*,now=None):
    with _write(conn):
        return change_project_role_in_transaction(conn,credential,org_id,project_id,scope_token,member_id,role,now=now)


def revoke_member_in_transaction(conn,credential,org_id,member_id,*,now=None):
    now=_now(now)
    principal=authorize_in_transaction(conn,credential,org_id,'members.manage',now=now)
    row=_membership(conn,org_id,member_id)
    if row['state']=='revoked':
        return {'changed':False}
    _last_admin_guard(conn,row)
    conn.execute("UPDATE team_access_members SET state='revoked',updated_at=? WHERE member_id=?",(now,member_id))
    conn.execute('UPDATE team_access_credentials SET revoked_at=? WHERE member_id=? AND revoked_at IS NULL',(now,member_id))
    conn.execute('UPDATE team_access_invitations SET revoked_at=? WHERE member_id=? AND revoked_at IS NULL AND consumed_at IS NULL',(now,member_id))
    _record_role_change(conn,_scope(org_id),principal['actor_id'],principal['role'],'membership.revoke',member_id,row['org_role'],None,now)
    # Historical project grants are retained, but membership revocation denies all.
    return {'changed':True}


def revoke_member(conn,credential,org_id,member_id,*,now=None):
    with _write(conn):
        return revoke_member_in_transaction(conn,credential,org_id,member_id,now=now)


def rotate_access(conn,credential,org_id,*,ttl_seconds=86400,now=None):
    now=_now(now)
    with _write(conn):
        principal=authorize_in_transaction(conn,credential,org_id,'org.read',now=now)
        raw,expiry=_issue_access(conn,principal['actor_id'],now,ttl_seconds)
        conn.execute('UPDATE team_access_credentials SET revoked_at=? WHERE token_digest=?',(now,_token_hash('access',credential)))
        _emit(conn,_scope(org_id),principal['actor_id'],principal['role'],'session.revoke','session',principal['actor_id'],now)
        _emit(conn,_scope(org_id),principal['actor_id'],principal['role'],'session.start','session',principal['actor_id'],now)
        return {'credential':raw,'expires_at':expiry,'member_id':principal['actor_id']}


def revoke_access(conn,credential,org_id,*,now=None):
    now=_now(now)
    with _write(conn):
        principal=authorize_in_transaction(conn,credential,org_id,'org.read',now=now)
        conn.execute('UPDATE team_access_credentials SET revoked_at=? WHERE token_digest=?',(now,_token_hash('access',credential)))
        _emit(conn,_scope(org_id),principal['actor_id'],principal['role'],'session.revoke','session',principal['actor_id'],now)
        return {'changed':True}


def submit_review_in_transaction(conn,credential,org_id,project_id,scope_token,subject_id,*,now=None,_managed=False):
    now,key=_now(now),_target(subject_id)
    need(subject_id!=scope_token,'review subject cannot be raw scope token')
    from . import team_ownership
    need(type(_managed) is bool and team_ownership.is_managed_subject_id(subject_id)==_managed,'managed review subject requires ownership workflow')
    principal=authorize_in_transaction(conn,credential,org_id,'review.submit',project_id=project_id,scope_token=scope_token,now=now)
    digest,actor=principal['registration_digest'],principal['actor_id']
    existing=conn.execute('SELECT author_id FROM team_access_review_subjects WHERE registration_digest=? AND subject_key=?',(digest,key)).fetchone()
    if existing:
        need(existing['author_id']==actor,'review subject already bound to another actor')
        return {'changed':False}
    conn.execute('INSERT INTO team_access_review_subjects VALUES(?,?,?,?)',(digest,key,actor,now))
    _emit(conn,_scope(org_id,project_id,scope_token),actor,principal['role'],'review.create','review',subject_id,now)
    return {'changed':True}


def submit_review(conn,credential,org_id,project_id,scope_token,subject_id,*,now=None):
    with _write(conn):
        return submit_review_in_transaction(conn,credential,org_id,project_id,scope_token,subject_id,now=now)


def decide_review_in_transaction(conn,credential,org_id,project_id,scope_token,subject_id,decision,*,now=None,_managed_revision=None):
    now,key=_now(now),_target(subject_id)
    need(decision in ('accepted','changes'),'invalid review decision')
    principal=authorize_in_transaction(conn,credential,org_id,'review.decide',project_id=project_id,scope_token=scope_token,subject_id=subject_id,now=now)
    from . import team_ownership
    team_ownership.require_decision_revision_in_transaction(conn,principal,scope_token,subject_id,_managed_revision,now)
    digest,actor=principal['registration_digest'],principal['actor_id']
    existing=conn.execute('SELECT reviewer_id,decision FROM team_access_review_decisions WHERE registration_digest=? AND subject_key=?',(digest,key)).fetchone()
    if existing:
        need(existing['reviewer_id']==actor and existing['decision']==decision,'review decision already recorded')
        return {'changed':False}
    conn.execute('INSERT INTO team_access_review_decisions VALUES(?,?,?,?,?)',(digest,key,actor,decision,now))
    _emit(conn,_scope(org_id,project_id,scope_token),actor,principal['role'],'review.decide','review',subject_id,now)
    return {'changed':True}


def decide_review(conn,credential,org_id,project_id,scope_token,subject_id,decision,*,now=None):
    with _write(conn):
        return decide_review_in_transaction(conn,credential,org_id,project_id,scope_token,subject_id,decision,now=now)


def project_counts(conn,credential,org_id,project_id,scope_token,*,now=None):
    """Exact authorized project counts only; no broad legacy dashboard state."""
    with _snapshot(conn):
        principal=authorize_in_transaction(conn,credential,org_id,'project.counts',project_id=project_id,scope_token=scope_token,now=now)
        digest=principal['registration_digest']
        from . import mission
        # Mission creation attests the registration; a recyclable numeric ID
        # is NOT evidence of which repository owned its historical rows. The
        # ordinary board has no equivalent attestation, even before first team
        # admission (a local rebind may have happened already). Never infer it.
        scope=mission._attestation_scope_digest(project_id,scope_token)
        bound=mission._attestation_binding_schema(conn)
        counts={'board_tasks':None,'missions':0,'mission_tasks':0,'attempts':0}
        if bound:
            fence=""" WHERE m.project_id=? AND EXISTS (SELECT 1 FROM mission_attestation_bindings b
                WHERE b.mission_id=m.id AND b.project_id=m.project_id AND b.scope_digest=?)"""
            for key,source in (
                ('missions','missions m'),
                ('mission_tasks','mission_tasks t JOIN missions m ON m.id=t.mission_id'),
                ('attempts','mission_attempts a JOIN mission_tasks t ON t.id=a.task_id JOIN missions m ON m.id=t.mission_id'),
            ):
                counts[key]=conn.execute('SELECT COUNT(*) FROM '+source+fence,(project_id,scope)).fetchone()[0]
        for key in ('review_subjects','review_decisions'):
            counts[key]=conn.execute('SELECT COUNT(*) FROM team_access_'+key+' WHERE registration_digest=?',(digest,)).fetchone()[0]
        return {'org_id':org_id,'project_id':project_id,'role':principal['role'],'counts':counts,
                'coverage':{'mission_scope':'exact_creation_registration_only',
                            'board_scope':'unavailable_legacy_registration_not_attested'}}


def org_counts(conn,credential,org_id,*,now=None):
    with _snapshot(conn):
        authorize_in_transaction(conn,credential,org_id,'org.counts',now=now)
        members=conn.execute("SELECT state,COUNT(*) AS n FROM team_access_members WHERE org_id=? GROUP BY state",(org_id,))
        result={state:0 for state in ('active','invited','revoked')}
        result.update({r['state']:r['n'] for r in members})
        # Count only current registrations; historical/stale grants do not leak
        # project details or create access to a replacement repository.
        projects=0
        for row in conn.execute('''SELECT p.registration_digest,r.scope_token FROM team_access_projects p
             JOIN projects r ON r.id=p.project_id WHERE p.org_id=?''',(org_id,)):
            if row['scope_token'] and _project_digest(row['scope_token'])==row['registration_digest']:
                projects+=1
        return {'org_id':org_id,'members':result,'registered_projects':projects}


def verify_role_history(conn,credential,org_id,*,project_id=None,scope_token=None,trusted_anchor=None,now=None):
    """Count verified role transitions; requires exact audit permission and no broad export.

    Role event IDs bind typed prior/new evidence inside the audit hash chain.
    The separately retained external anchor is still necessary against full DB rewrite.
    """
    with _snapshot(conn):
        permission='org.audit.read' if project_id is None else 'audit.read'
        principal=authorize_in_transaction(conn,credential,org_id,permission,project_id=project_id,scope_token=scope_token,now=now)
        registration=principal.get('registration_digest')
        scope=_scope(org_id,project_id,scope_token)
        verification=audit_ledger.verify(conn,scope,trusted_anchor=trusted_anchor)
        expected=verification['anchor']
        cursor=0
        seen=set()
        while True:
            page=audit_ledger.export_page(conn,scope,after_seq=cursor,limit=500,anchor=expected)
            for record in page['events']:
                event=record['event']; eid=event['event_id']
                if not eid.startswith(ROLE_EVENT_PREFIX):
                    continue
                row=conn.execute('SELECT * FROM team_access_role_history WHERE event_id=?',(eid,)).fetchone()
                need(row and row['org_id']==org_id and row['registration_digest']==registration and
                     row['member_id']==event['target_id'] and event['target_kind']=='membership' and
                     row['changed_at']==record['occurred_at'] and eid==_role_event_id(org_id,registration,row['member_id'],
                         row['previous_role'],row['new_role'],row['changed_at'],row['nonce']),
                     'role evidence missing or audit commitment mismatch')
                for role in (row['previous_role'],row['new_role']):
                    if role is not None:
                        _role(role)
                seen.add(eid)
            cursor=page['next_after_seq']
            if page['complete']:
                break
        found={r[0] for r in conn.execute('SELECT event_id FROM team_access_role_history WHERE org_id=? AND registration_digest IS ?',
                                         (org_id,registration))}
        need(found==seen,'orphaned role evidence')
        return {'valid':True,'role_changes':len(seen),'externally_anchored_through':verification['externally_anchored_through'],
                'unanchored_suffix':verification['unanchored_suffix'],'tamper_proof':False}


# Restore compatibility contract: unknown/mixed schemas must not silently skip
# credential quarantine. This operation is for a trusted isolated RESTORED COPY.
_RESTORE_COLUMNS = {
    'team_access_orgs': {'org_id','created_at'},
    'team_access_members': {'member_id','org_id','org_role','state','created_at','updated_at'},
    'team_access_invitations': {'token_digest','member_id','issued_at','expires_at','consumed_at','revoked_at'},
    'team_access_credentials': {'token_digest','member_id','issued_at','expires_at','revoked_at'},
    'team_access_project_ids': {'project_id','org_id'},
    'team_access_projects': {'registration_digest','project_id','org_id','created_at'},
    'team_access_grants': {'registration_digest','member_id','role','active','updated_at'},
    'team_access_role_history': {'event_id','org_id','registration_digest','member_id','previous_role','new_role','changed_at','nonce'},
    'team_access_review_subjects': {'registration_digest','subject_key','author_id','created_at'},
    'team_access_review_decisions': {'registration_digest','subject_key','reviewer_id','decision','decided_at'},
}


def quarantine_after_restore_in_transaction(conn,*,now=None):
    """Revoke inherited local authorities in a newly restored offline DB copy.

    Call only in the trusted restore transaction, never on a live/source DB or
    through a client-controlled route. Preserve membership, grants, historical
    decisions and audit/role evidence; invalidation is not member removal. The
    caller must roll back and not publish the copy on any incompatibility/error.
    """
    _require_tx(conn)
    now=_now(now)
    tables={r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND substr(name,1,12)='team_access_'")}
    if not tables:
        return {'present':False,'credentials_revoked':0,'invitations_revoked':0,'organizations_affected':0}
    need(tables==_TABLES and set(_RESTORE_COLUMNS)==_TABLES,'unknown or partial restored team access schema')
    for table,expected in _RESTORE_COLUMNS.items():
        # Table names come only from the fixed contract above, not caller SQL.
        found={r[1] for r in conn.execute('PRAGMA table_info('+table+')')}
        need(found==expected,'unknown restored team access table columns')
    need(audit_ledger._exists(conn),'restored team access audit schema is missing')
    affected=set()
    counts={}
    for table,condition,key in (
        ('team_access_credentials','x.revoked_at IS NULL','credentials_revoked'),
        ('team_access_invitations','x.revoked_at IS NULL AND x.consumed_at IS NULL','invitations_revoked'),
    ):
        count=conn.execute('SELECT COUNT(*) FROM '+table+' x WHERE '+condition).fetchone()[0]
        linked=0
        for row in conn.execute('SELECT m.org_id,COUNT(*) AS n FROM '+table+' x '
                               'JOIN team_access_members m ON m.member_id=x.member_id '
                               'JOIN team_access_orgs o ON o.org_id=m.org_id WHERE '+condition+' GROUP BY m.org_id'):
            affected.add(_org(row['org_id']))
            linked+=row['n']
        need(linked==count,'restored team authority has missing membership/organization')
        counts[key]=count
    # Expired but unrevoked credentials/invitations are also invalidated, so a
    # corrected/reverted clock cannot resurrect an inherited authority.
    credentials=conn.execute('UPDATE team_access_credentials SET revoked_at=? WHERE revoked_at IS NULL',(now,))
    invitations=conn.execute('UPDATE team_access_invitations SET revoked_at=? WHERE revoked_at IS NULL AND consumed_at IS NULL',(now,))
    need(credentials.rowcount==counts['credentials_revoked'] and invitations.rowcount==counts['invitations_revoked'] and
         not conn.execute('SELECT 1 FROM team_access_credentials WHERE revoked_at IS NULL LIMIT 1').fetchone() and
         not conn.execute('SELECT 1 FROM team_access_invitations WHERE revoked_at IS NULL AND consumed_at IS NULL LIMIT 1').fetchone(),
         'restored credential quarantine incomplete')
    for org in sorted(affected):
        _emit(conn,_scope(org),'restore-local-system','system','backup.restore','backup','team-credential-quarantine',now)
    return dict(counts,present=True,organizations_affected=len(affected))
