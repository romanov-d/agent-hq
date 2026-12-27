"""Local team ownership, assignment and exact-checkpoint independent review routing.

Uses team_access authentication and its immutable review decisions. Assignment
is coordination metadata, not permission to claim/execute/merge a mission.
"""
import hashlib
import re
import secrets

from . import artifact_workbench, mission, review_queue as local_review, runtime_manifest, team_access as access

MARKER='team-ownership/1'
TABLES=frozenset(('team_task_ownership_versions','team_review_ownership_subjects','team_review_ownership_versions','team_availability_versions'))
VERSION_KEYS={'team_task_ownership_versions':('registration_digest','task_id'),
              'team_review_ownership_versions':('registration_digest','subject_id'),
              'team_availability_versions':('registration_digest','member_id')}
MAX_PAGE=100
MANAGED_PREFIX='6f776e6572736869702d76312d'  # hex domain ownership-v1-, remaining suffix random
_UNSET=object()
MAX_AWAY=365*86400
CODEOWNERS_PATHS=('.github/CODEOWNERS','CODEOWNERS','docs/CODEOWNERS')
CODEOWNERS_LIMIT=65536
_HEX=re.compile(r'[a-f0-9]{64}\Z')
_HANDLE=re.compile(r'@[A-Za-z0-9][A-Za-z0-9-]{0,38}(?:/[A-Za-z0-9][A-Za-z0-9_.-]{0,62})?\Z')
_PATTERN=re.compile(r'[A-Za-z0-9_./*?+@-]{1,256}\Z')


class OwnershipError(access.AccessDenied):
    """Fixed safe reason; no raw credential, source contents or private paths."""


def need(ok,reason):
    if not ok:raise OwnershipError(reason)


def _id(n):
    need(type(n) is int and 0<n<2**63,'invalid_subject_identity');return n


def _rev(n):
    need(type(n) is int and 0<=n<2**63-1,'invalid_expected_revision');return n


def is_managed_subject_id(s):
    return type(s) is str and _HEX.fullmatch(s) is not None and s.startswith(MANAGED_PREFIX)


def _subject_id(s):
    need(is_managed_subject_id(s),'invalid_review_subject');return s


def _due(v):
    need(v is None or type(v) is int and 0<=v<=access.MAX_TIMESTAMP,'invalid_deadline');return v


def _explicit(approve):need(approve is True,'explicit_local_ownership_approval_required')


def _triggers():
    values=set()
    for table in TABLES:
        values.update((table+'_no_update',table+'_no_delete',table+'_no_replace'))
        if table in VERSION_KEYS:values.add(table+'_sequence')
    return values


def _ready(conn):
    row=conn.execute('SELECT value FROM meta WHERE key=?',(MARKER,)).fetchone()
    names={r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table','trigger')")}
    expected=TABLES|_triggers();found=names&expected
    need((row is None and not found) or (row is not None and row[0]=='1' and found==expected),'ownership_storage_incomplete')
    return row is not None


def _initialize(conn):
    need(conn.in_transaction,'ownership_transaction_required')
    if _ready(conn):return
    need(access._exists(conn),'team_access_unavailable')
    conn.execute('''CREATE TABLE team_task_ownership_versions(
      registration_digest TEXT NOT NULL REFERENCES team_access_projects(registration_digest),org_id TEXT NOT NULL,project_id INTEGER NOT NULL,
      mission_id INTEGER NOT NULL,task_id INTEGER NOT NULL,revision INTEGER NOT NULL,store_digest TEXT NOT NULL,
      owner_id TEXT REFERENCES team_access_members(member_id),backup_id TEXT REFERENCES team_access_members(member_id),due_at INTEGER,
      changed_by TEXT NOT NULL REFERENCES team_access_members(member_id),changed_at INTEGER NOT NULL,
      PRIMARY KEY(registration_digest,task_id,revision)) WITHOUT ROWID''')
    conn.execute('''CREATE TABLE team_review_ownership_subjects(
      registration_digest TEXT NOT NULL,subject_id TEXT NOT NULL UNIQUE,subject_key TEXT NOT NULL,org_id TEXT NOT NULL,project_id INTEGER NOT NULL,
      mission_id INTEGER NOT NULL,task_id INTEGER NOT NULL,attempt_id INTEGER NOT NULL,checkpoint TEXT NOT NULL,state_digest TEXT NOT NULL,
      store_digest TEXT NOT NULL,ownership_revision INTEGER NOT NULL,created_at INTEGER NOT NULL,
      PRIMARY KEY(registration_digest,subject_id),UNIQUE(registration_digest,task_id,attempt_id,state_digest,store_digest),
      FOREIGN KEY(registration_digest,subject_key) REFERENCES team_access_review_subjects(registration_digest,subject_key)) WITHOUT ROWID''')
    conn.execute('''CREATE TABLE team_review_ownership_versions(
      registration_digest TEXT NOT NULL,subject_id TEXT NOT NULL,revision INTEGER NOT NULL,
      reviewer_id TEXT REFERENCES team_access_members(member_id),backup_id TEXT REFERENCES team_access_members(member_id),due_at INTEGER,
      escalated_at INTEGER,escalation_reason TEXT,changed_by TEXT NOT NULL REFERENCES team_access_members(member_id),changed_at INTEGER NOT NULL,
      PRIMARY KEY(registration_digest,subject_id,revision),FOREIGN KEY(registration_digest,subject_id) REFERENCES team_review_ownership_subjects(registration_digest,subject_id)) WITHOUT ROWID''')
    conn.execute('''CREATE TABLE team_availability_versions(
      registration_digest TEXT NOT NULL REFERENCES team_access_projects(registration_digest),member_id TEXT NOT NULL REFERENCES team_access_members(member_id),
      revision INTEGER NOT NULL,store_digest TEXT NOT NULL,away_until INTEGER,changed_by TEXT NOT NULL REFERENCES team_access_members(member_id),changed_at INTEGER NOT NULL,
      PRIMARY KEY(registration_digest,member_id,revision)) WITHOUT ROWID''')
    for table in TABLES:
        for op in ('UPDATE','DELETE'):
            conn.execute('CREATE TRIGGER '+table+'_no_'+op.lower()+' BEFORE '+op+' ON '+table+" BEGIN SELECT RAISE(ABORT,'ownership history immutable'); END")
        keys=VERSION_KEYS.get(table,('registration_digest','subject_id'))
        same=' AND '.join(k+'=NEW.'+k for k in keys)
        pk=same+(' AND revision=NEW.revision' if table in VERSION_KEYS else '')
        conn.execute('CREATE TRIGGER '+table+'_no_replace BEFORE INSERT ON '+table+' WHEN EXISTS(SELECT 1 FROM '+table+' WHERE '+pk+
                     ") BEGIN SELECT RAISE(ABORT,'ownership history immutable'); END")
        if table in VERSION_KEYS:
            conn.execute('CREATE TRIGGER '+table+'_sequence BEFORE INSERT ON '+table+' WHEN NEW.revision!=(SELECT coalesce(max(revision),0)+1 FROM '+table+
                         ' WHERE '+same+") BEGIN SELECT RAISE(ABORT,'ownership revision must advance'); END")
    conn.execute('INSERT INTO meta(key,value) VALUES(?,?)',(MARKER,'1'))


def _principal(conn,cred,org,pid,token,permission,now,subject=None):
    return access.authorize_in_transaction(conn,cred,org,permission,project_id=pid,scope_token=token,subject_id=subject,now=now)


def _task(conn,pid,token,tid):
    row=conn.execute('''SELECT t.id,t.mission_id,t.status FROM mission_tasks t JOIN missions m ON m.id=t.mission_id
        WHERE t.id=? AND m.project_id=?''',(_id(tid),pid)).fetchone()
    need(row is not None and mission._attestation_binding_current(conn,row['mission_id'],pid,token),'task_outside_current_registration')
    return row


def _review_context(conn,pid,token,aid):
    try:
        c=local_review._scope(conn,pid,token,_id(aid))
        _task(conn,pid,token,c['task'])
        need(mission._SHA.fullmatch(c['head']) is not None,'exact_checkpoint_required')
        return c,local_review._state(conn,c)
    except (ValueError,TypeError,KeyError):raise OwnershipError('current_scoped_checkpoint_required') from None


def _latest(conn,table,reg,key):
    if not _ready(conn):return None
    col=VERSION_KEYS[table][1]
    return conn.execute('SELECT * FROM '+table+' WHERE registration_digest=? AND '+col+'=? ORDER BY revision DESC LIMIT 1',(reg,key)).fetchone()


def _cas(row,expected):
    need(_rev(expected)==(row['revision'] if row else 0),'ownership_revision_changed')
    return expected+1


def _availability(conn,reg,member,store,now):
    row=_latest(conn,'team_availability_versions',reg,member)
    return bool(row and row['store_digest']==store and row['away_until'] is not None and now<row['away_until'])


def _eligible(conn,principal,member,permission,store,now):
    if member is None:return 'unassigned'
    row=conn.execute('SELECT state FROM team_access_members WHERE member_id=? AND org_id=?',(member,principal['org_id'])).fetchone()
    if not row or row[0]!='active':return 'member-unavailable'
    role=access._grant_role(conn,principal['registration_digest'],member)
    if not role or permission not in access.PROJECT_PERMISSIONS[role]:return 'role-unavailable'
    if _availability(conn,principal['registration_digest'],member,store,now):return 'declared-away'
    return 'eligible'


def _members(conn,principal,primary,backup,permission,store,now):
    need(primary is not None or backup is None,'backup_without_primary')
    if primary is not None:
        access._member(primary);need(_eligible(conn,principal,primary,permission,store,now)=='eligible','selected_member_not_eligible')
    if backup is not None:
        access._member(backup);need(backup!=primary and _eligible(conn,principal,backup,permission,store,now)=='eligible','selected_backup_not_eligible')


def _audit(conn,p,token,action,kind,target,now):
    access._emit(conn,access._scope(p['org_id'],p['project_id'],token),p['actor_id'],p['role'],action,kind,target,now)


def _task_record(conn,p,token,tid):
    task=_task(conn,p['project_id'],token,tid)
    record=_latest(conn,'team_task_ownership_versions',p['registration_digest'],tid)
    need(record is None or (record['org_id'],record['project_id'],record['mission_id'])==(p['org_id'],p['project_id'],task['mission_id']),
         'task_ownership_scope_inconsistent')
    return task,record


def _task_view(conn,p,task,row,store,now):
    if row is None:
        return {'task_id':task['id'],'mission_id':task['mission_id'],'task_status':task['status'],'revision':0,'owner_id':None,'backup_id':None,
                'owner_state':'unassigned','backup_state':'unassigned','due_at':None,'attention':['owner-unassigned'],'assignment_authorizes_execution':False}
    current=row['store_digest']==store
    state=_eligible(conn,p,row['owner_id'],'mission.write',store,now) if current else 'stale-store'
    backup=_eligible(conn,p,row['backup_id'],'mission.write',store,now) if current else 'stale-store'
    attention=[]
    if state!='eligible':attention.append('owner-'+state)
    if row['due_at'] is not None and now>=row['due_at'] and task['status']!='verified':attention.append('task-deadline-passed')
    return {'task_id':task['id'],'mission_id':task['mission_id'],'task_status':task['status'],'revision':row['revision'],
            'owner_id':row['owner_id'],'backup_id':row['backup_id'],'owner_state':state,'backup_state':backup,'due_at':row['due_at'],
            'changed_at':row['changed_at'],'attention':attention,'assignment_authorizes_execution':False}


def task_status(conn,credential,org_id,project_id,scope_token,task_id,*,now=None):
    now=access._now(now)
    with access._snapshot(conn):
        p=_principal(conn,credential,org_id,project_id,scope_token,'project.read',now)
        task,row=_task_record(conn,p,scope_token,task_id)
        return _task_view(conn,p,task,row,runtime_manifest._store_identity(conn),now)


def list_tasks(conn,credential,org_id,project_id,scope_token,*,limit=MAX_PAGE,offset=0,now=None):
    now=access._now(now);need(type(limit) is int and 1<=limit<=MAX_PAGE and type(offset) is int and 0<=offset<=100000,'invalid_ownership_limit')
    with access._snapshot(conn):
        p=_principal(conn,credential,org_id,project_id,scope_token,'project.read',now);store=runtime_manifest._store_identity(conn)
        if not mission._attestation_binding_schema(conn):return {'items':[],'total':0,'limit':limit,'offset':offset,'next_offset':None,'legacy_excluded':True}
        bound=mission._attestation_scope_digest(project_id,scope_token)
        source=''' FROM mission_tasks t JOIN missions m ON m.id=t.mission_id JOIN mission_attestation_bindings b ON b.mission_id=m.id AND b.project_id=m.project_id
                   WHERE m.project_id=? AND b.scope_digest=?'''
        total=conn.execute('SELECT count(*)'+source,(project_id,bound)).fetchone()[0]
        items=[]
        for t in conn.execute('SELECT t.id,t.mission_id,t.status'+source+' ORDER BY t.id DESC LIMIT ? OFFSET ?',(project_id,bound,limit,offset)):
            task,row=_task_record(conn,p,scope_token,t['id']);items.append(_task_view(conn,p,task,row,store,now))
        return {'items':items,'total':total,'limit':limit,'offset':offset,'next_offset':offset+len(items) if items and offset+len(items)<total else None,'legacy_excluded':True}


def set_availability(conn,credential,org_id,project_id,scope_token,member_id,*,away_until,expected_revision,approve=False,now=None):
    _explicit(approve);access._member(member_id);now=access._now(now)
    need(away_until is None or type(away_until) is int and now<away_until<=min(now+MAX_AWAY,access.MAX_TIMESTAMP),'invalid_away_window')
    with access._write(conn):
        p=_principal(conn,credential,org_id,project_id,scope_token,'project.read',now)
        if member_id!=p['actor_id']:p=_principal(conn,credential,org_id,project_id,scope_token,'project.configure',now)
        store=runtime_manifest._store_identity(conn)
        need(_eligible(conn,p,member_id,'project.read',store,now) in ('eligible','declared-away'),'selected_member_not_eligible')
        _initialize(conn);reg=p['registration_digest'];old=_latest(conn,'team_availability_versions',reg,member_id);rev=_cas(old,expected_revision)
        if old and old['store_digest']==store and old['away_until']==away_until:return {'changed':False,'revision':old['revision'],'away_until':away_until}
        conn.execute('INSERT INTO team_availability_versions VALUES(?,?,?,?,?,?,?)',(reg,member_id,rev,store,away_until,p['actor_id'],now))
        _audit(conn,p,scope_token,'membership.update','membership',member_id,now)
        return {'changed':True,'revision':rev,'away_until':away_until}


def _subject(conn,p,subject_id):
    _subject_id(subject_id)
    row=conn.execute('''SELECT s.*,a.author_id FROM team_review_ownership_subjects s JOIN team_access_review_subjects a
        ON a.registration_digest=s.registration_digest AND a.subject_key=s.subject_key
        JOIN team_access_members u ON u.member_id=a.author_id AND u.org_id=s.org_id
        WHERE s.registration_digest=? AND s.subject_id=? AND s.org_id=? AND s.project_id=?''',
        (p['registration_digest'],subject_id,p['org_id'],p['project_id'])).fetchone() if _ready(conn) else None
    need(row and row['subject_key']==access._target(subject_id),'review_subject_outside_registration')
    return row


def _current(conn,p,token,s,store):
    if s['store_digest']!=store:return False
    try:c,digest=_review_context(conn,p['project_id'],token,s['attempt_id'])
    except OwnershipError:return False
    return (c['mission'],c['task'],c['head'],digest)==(s['mission_id'],s['task_id'],s['checkpoint'],s['state_digest'])


def _decision(conn,s):
    return conn.execute('SELECT reviewer_id,decision,decided_at FROM team_access_review_decisions WHERE registration_digest=? AND subject_key=?',
                        (s['registration_digest'],s['subject_key'])).fetchone()


def _contributors(conn,reg,tid):
    found=set()
    if _ready(conn):
        for row in conn.execute('SELECT DISTINCT owner_id,backup_id FROM team_task_ownership_versions WHERE registration_digest=? AND task_id=?',(reg,tid)):
            found.update(x for x in row if x is not None)
    return found


def assign_task(conn,credential,org_id,project_id,scope_token,task_id,*,owner_id,backup_id=None,due_at=_UNSET,expected_revision,approve=False,now=None):
    _explicit(approve);now=access._now(now)
    with access._write(conn):
        p=_principal(conn,credential,org_id,project_id,scope_token,'project.configure',now);store=runtime_manifest._store_identity(conn)
        task,old=_task_record(conn,p,scope_token,task_id);rev=_cas(old,expected_revision)
        due_at=_due((old['due_at'] if old else None) if due_at is _UNSET else due_at)
        _members(conn,p,owner_id,backup_id,'mission.write',store,now);_initialize(conn);reg=p['registration_digest']
        # Never turn the assigned independent reviewer into a contributor while
        # that exact undecided review remains current. Explicit reassignment first.
        moving={m for m in (owner_id,backup_id) if m is not None}
        for raw in conn.execute('SELECT subject_id FROM team_review_ownership_subjects WHERE registration_digest=? AND task_id=? AND store_digest=?',(reg,task_id,store)):
            s=_subject(conn,p,raw[0]);r=_latest(conn,'team_review_ownership_versions',reg,s['subject_id'])
            if r and not _decision(conn,s) and _current(conn,p,scope_token,s,store):
                need(not moving.intersection((r['reviewer_id'],r['backup_id'])),'owner_conflicts_with_pending_review_assignment')
        if old and old['store_digest']==store and (old['owner_id'],old['backup_id'],old['due_at'])==(owner_id,backup_id,due_at):
            return dict(_task_view(conn,p,task,old,store,now),changed=False)
        conn.execute('INSERT INTO team_task_ownership_versions VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                     (reg,org_id,project_id,task['mission_id'],task_id,rev,store,owner_id,backup_id,due_at,p['actor_id'],now))
        _audit(conn,p,scope_token,'mission_task.update','mission_task',task_id,now)
        return dict(_task_view(conn,p,task,_latest(conn,'team_task_ownership_versions',reg,task_id),store,now),changed=True)


def prepare_review(conn,credential,org_id,project_id,scope_token,attempt_id,*,now=None):
    now=access._now(now)
    with access._snapshot(conn):
        p=_principal(conn,credential,org_id,project_id,scope_token,'review.submit',now);store=runtime_manifest._store_identity(conn)
        c,digest=_review_context(conn,project_id,scope_token,attempt_id);_,row=_task_record(conn,p,scope_token,c['task'])
        need(row and row['store_digest']==store and row['owner_id']==p['actor_id'] and _eligible(conn,p,p['actor_id'],'mission.write',store,now)=='eligible','current_task_owner_must_submit')
        return {'task_id':c['task'],'mission_id':c['mission'],'attempt_id':attempt_id,'checkpoint':c['head'],'state_digest':digest,
                'expected_ownership_revision':row['revision'],'source':'recorded_checkpoint_and_local_review_state','source_rechecked':False,'execution_authorized':False}


def _review_view(conn,p,token,s,store,now):
    r=_latest(conn,'team_review_ownership_versions',s['registration_digest'],s['subject_id']);need(r is not None,'review_assignment_missing')
    current=_current(conn,p,token,s,store);dec=_decision(conn,s)
    status=_eligible(conn,p,r['reviewer_id'],'review.decide',store,now) if current else 'stale-context'
    backup=_eligible(conn,p,r['backup_id'],'review.decide',store,now) if current else 'stale-context'
    prohibited=_contributors(conn,s['registration_digest'],s['task_id'])|{s['author_id']}
    if r['reviewer_id'] in prohibited:status='author-conflict'
    if r['backup_id'] in prohibited:backup='author-conflict'
    attention=[]
    if not current:attention.append('review-context-changed')
    elif dec is None:
        if status!='eligible':attention.append('reviewer-'+status)
        if r['due_at'] is not None and now>=r['due_at']:attention.append('review-deadline-passed')
    state='stale' if not current else 'decided' if dec is not None else 'waiting' if not attention else 'attention'
    can=bool(current and dec is None and status=='eligible' and r['reviewer_id']==p['actor_id'] and 'review.decide' in access.PROJECT_PERMISSIONS[p['role']])
    return {'subject_id':s['subject_id'],'task_id':s['task_id'],'mission_id':s['mission_id'],'attempt_id':s['attempt_id'],'checkpoint':s['checkpoint'],
            'state_digest':s['state_digest'],'revision':r['revision'],'author_id':s['author_id'],'reviewer_id':r['reviewer_id'],'backup_id':r['backup_id'],
            'reviewer_state':status,'backup_state':backup,'due_at':r['due_at'],'escalated_at':r['escalated_at'],'escalation_reason':r['escalation_reason'],
            'state':state,'context_current':current,'attention':attention,'assigned_to_me':r['reviewer_id']==p['actor_id'],'can_decide':can,
            'recorded_decision':dict(dec) if dec else None,'current_decision':dec['decision'] if current and dec else None,
            'source':'authenticated local team submitter/reviewer; recorded checkpoint, not code-author or proof attestation',
            'execution_authorized':False,'merge_performed':False}


def open_review(conn,credential,org_id,project_id,scope_token,attempt_id,*,checkpoint,state_digest,expected_ownership_revision,due_at=None,approve=False,now=None):
    _explicit(approve);now=access._now(now);_due(due_at);_rev(expected_ownership_revision)
    need(type(state_digest) is str and _HEX.fullmatch(state_digest),'invalid_review_digest')
    with access._write(conn):
        p=_principal(conn,credential,org_id,project_id,scope_token,'review.submit',now);store=runtime_manifest._store_identity(conn)
        c,digest=_review_context(conn,project_id,scope_token,attempt_id);_,owner=_task_record(conn,p,scope_token,c['task'])
        need(c['head']==checkpoint and digest==state_digest,'review_context_changed')
        need(owner and owner['store_digest']==store and owner['revision']==expected_ownership_revision and owner['owner_id']==p['actor_id'] and
             _eligible(conn,p,p['actor_id'],'mission.write',store,now)=='eligible','current_task_owner_must_submit')
        _initialize(conn);reg=p['registration_digest']
        existing=conn.execute('SELECT subject_id FROM team_review_ownership_subjects WHERE registration_digest=? AND task_id=? AND attempt_id=? AND state_digest=? AND store_digest=?',
                              (reg,c['task'],attempt_id,digest,store)).fetchone()
        if existing:
            s=_subject(conn,p,existing[0]);need(s['author_id']==p['actor_id'],'immutable_review_author_changed')
            return dict(_review_view(conn,p,scope_token,s,store,now),changed=False)
        sid=MANAGED_PREFIX+secrets.token_hex((64-len(MANAGED_PREFIX))//2)
        need(access.submit_review_in_transaction(conn,credential,org_id,project_id,scope_token,sid,now=now,_managed=True)['changed'],'review_subject_collision')
        conn.execute('INSERT INTO team_review_ownership_subjects VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                     (reg,sid,access._target(sid),org_id,project_id,c['mission'],c['task'],attempt_id,checkpoint,digest,store,owner['revision'],now))
        conn.execute('INSERT INTO team_review_ownership_versions VALUES(?,?,?,?,?,?,?,?,?,?)',(reg,sid,1,None,None,due_at,None,None,p['actor_id'],now))
        return dict(_review_view(conn,p,scope_token,_subject(conn,p,sid),store,now),changed=True)


def _review_edit(conn,p,token,sid,expected,store):
    s=_subject(conn,p,sid);r=_latest(conn,'team_review_ownership_versions',p['registration_digest'],sid);rev=_cas(r,expected)
    need(r is not None and _current(conn,p,token,s,store),'review_context_changed')
    need(_decision(conn,s) is None,'review_decision_already_recorded')
    return s,r,rev


def assign_reviewer(conn,credential,org_id,project_id,scope_token,subject_id,*,reviewer_id,backup_id=None,due_at=_UNSET,expected_revision,approve=False,now=None):
    _explicit(approve);now=access._now(now)
    with access._write(conn):
        p=_principal(conn,credential,org_id,project_id,scope_token,'project.configure',now);store=runtime_manifest._store_identity(conn)
        s,r,rev=_review_edit(conn,p,scope_token,subject_id,expected_revision,store);reg=p['registration_digest']
        due_at=_due(r['due_at'] if due_at is _UNSET else due_at)
        _members(conn,p,reviewer_id,backup_id,'review.decide',store,now)
        need(not ({reviewer_id,backup_id}-{None}) & (_contributors(conn,reg,s['task_id'])|{s['author_id']}),'independent_reviewer_required')
        if (r['reviewer_id'],r['backup_id'],r['due_at'])==(reviewer_id,backup_id,due_at):return dict(_review_view(conn,p,scope_token,s,store,now),changed=False)
        conn.execute('INSERT INTO team_review_ownership_versions VALUES(?,?,?,?,?,?,?,?,?,?)',(reg,subject_id,rev,reviewer_id,backup_id,due_at,None,None,p['actor_id'],now))
        _audit(conn,p,scope_token,'review.attach','review',subject_id,now)
        return dict(_review_view(conn,p,scope_token,s,store,now),changed=True)


def escalate_review(conn,credential,org_id,project_id,scope_token,subject_id,*,expected_revision,approve=False,now=None):
    _explicit(approve);now=access._now(now)
    with access._write(conn):
        p=_principal(conn,credential,org_id,project_id,scope_token,'project.configure',now);store=runtime_manifest._store_identity(conn)
        s,r,rev=_review_edit(conn,p,scope_token,subject_id,expected_revision,store)
        view=_review_view(conn,p,scope_token,s,store,now);need(view['attention'],'review_no_escalation_condition')
        if r['escalated_at'] is not None:return dict(view,changed=False)
        conn.execute('INSERT INTO team_review_ownership_versions VALUES(?,?,?,?,?,?,?,?,?,?)',
                     (p['registration_digest'],subject_id,rev,r['reviewer_id'],r['backup_id'],r['due_at'],now,view['attention'][0],p['actor_id'],now))
        _audit(conn,p,scope_token,'review.attach','review',subject_id,now)
        return dict(_review_view(conn,p,scope_token,s,store,now),changed=True)


def _managed(conn,p,subject_id):
    # Legacy generic subjects remain independent metadata, not managed queue
    # entries or evidence for a task. A random full-length managed ID is one
    # immutable record, not an attacker-selected deterministic subject key.
    if not is_managed_subject_id(subject_id):
        _ready(conn)  # partial ownership schema fails closed
        return None
    # The reserved namespace survives a missing/corrupted assignment store.
    # Never downgrade a managed subject to the permissive legacy opaque flow.
    need(_ready(conn),'managed_review_assignment_store_unavailable')
    return _subject(conn,p,subject_id)


def require_assigned_reviewer_in_transaction(conn,p,scope_token,subject_id,now):
    """Narrow team_access authorization hook. No caller-supplied actor identity."""
    need(conn.in_transaction,'ownership_transaction_required');s=_managed(conn,p,subject_id)
    if s is None:return None
    store=runtime_manifest._store_identity(conn);r=_latest(conn,'team_review_ownership_versions',p['registration_digest'],subject_id)
    need(r and _current(conn,p,scope_token,s,store),'review_context_changed')
    need(r['reviewer_id']==p['actor_id'] and _eligible(conn,p,p['actor_id'],'review.decide',store,now)=='eligible' and
         p['actor_id'] not in (_contributors(conn,p['registration_digest'],s['task_id'])|{s['author_id']}),'independent_assigned_reviewer_required')
    return r['revision']


def require_decision_revision_in_transaction(conn,p,scope_token,subject_id,expected_revision,now):
    actual=require_assigned_reviewer_in_transaction(conn,p,scope_token,subject_id,now)
    if actual is None:need(expected_revision is None,'unexpected_managed_revision')
    else:need(expected_revision is not None and _rev(expected_revision)==actual,'managed_review_requires_current_assignment_revision')


def decide(conn,credential,org_id,project_id,scope_token,subject_id,decision,*,expected_revision,approve=False,now=None):
    _explicit(approve);_rev(expected_revision);now=access._now(now)
    with access._write(conn):
        # Scope before reading the managed subject. Authorization/assignment and
        # original team_access decision + typed audit append share this lock.
        p=_principal(conn,credential,org_id,project_id,scope_token,'review.decide',now,subject_id)
        s=_subject(conn,p,subject_id)
        result=access.decide_review_in_transaction(conn,credential,org_id,project_id,scope_token,subject_id,decision,now=now,_managed_revision=expected_revision)
        return dict(_review_view(conn,p,scope_token,s,runtime_manifest._store_identity(conn),now),changed=result['changed'])


def _review_read(conn,p,s):
    perms=access.PROJECT_PERMISSIONS[p['role']]
    need('review.read' in perms or ('review.submit' in perms and p['actor_id']==s['author_id']),'review_scope_denied')


def review_status(conn,credential,org_id,project_id,scope_token,subject_id,*,now=None):
    now=access._now(now)
    with access._snapshot(conn):
        p=_principal(conn,credential,org_id,project_id,scope_token,'project.read',now);s=_subject(conn,p,subject_id);_review_read(conn,p,s)
        return _review_view(conn,p,scope_token,s,runtime_manifest._store_identity(conn),now)


def review_assignments(conn,credential,org_id,project_id,scope_token,*,limit=MAX_PAGE,offset=0,now=None):
    now=access._now(now);need(type(limit) is int and 1<=limit<=MAX_PAGE and type(offset) is int and 0<=offset<=100000,'invalid_review_limit')
    with access._snapshot(conn):
        p=_principal(conn,credential,org_id,project_id,scope_token,'project.read',now);perms=access.PROJECT_PERMISSIONS[p['role']]
        need('review.read' in perms or 'review.submit' in perms,'review_scope_denied')
        if not _ready(conn):return {'items':[],'total':0,'limit':limit,'offset':offset,'next_offset':None,'execution_authorized':False}
        source=''' FROM team_review_ownership_subjects s JOIN team_access_review_subjects a ON a.registration_digest=s.registration_digest AND a.subject_key=s.subject_key
            LEFT JOIN team_access_review_decisions d ON d.registration_digest=s.registration_digest AND d.subject_key=s.subject_key
            LEFT JOIN team_review_ownership_versions v ON v.registration_digest=s.registration_digest AND v.subject_id=s.subject_id
              AND v.revision=(SELECT max(x.revision) FROM team_review_ownership_versions x WHERE x.registration_digest=s.registration_digest AND x.subject_id=s.subject_id)
            WHERE s.registration_digest=? AND s.org_id=? AND s.project_id=?''';args=[p['registration_digest'],org_id,project_id]
        if 'review.read' not in perms:source+=' AND a.author_id=?';args.append(p['actor_id'])
        total=conn.execute('SELECT count(*)'+source,args).fetchone()[0];store=runtime_manifest._store_identity(conn)
        # Assignment-order queue, not fabricated historical presence. The
        # exact context/availability is recomputed per returned item below.
        order=''' ORDER BY CASE WHEN d.decision IS NOT NULL THEN 3 WHEN v.reviewer_id=? THEN 0
              WHEN v.reviewer_id IS NULL OR v.due_at<=? THEN 1 ELSE 2 END,
              v.due_at IS NULL,v.due_at,s.created_at,s.subject_id LIMIT ? OFFSET ?'''
        items=[_review_view(conn,p,scope_token,_subject(conn,p,r[0]),store,now) for r in conn.execute('SELECT s.subject_id'+source+order,args+[p['actor_id'],now,limit,offset])]
        more=offset+len(items)<total
        return {'items':items,'total':total,'limit':limit,'offset':offset,'next_offset':offset+len(items) if more and items else None,'more':more,'execution_authorized':False}


def inspect_codeowners(conn,credential,org_id,project_id,scope_token,commit,*,now=None):
    """Bounded committed CODEOWNERS declaration only; never matches or grants."""
    now=access._now(now)
    with access._snapshot(conn):
        _principal(conn,credential,org_id,project_id,scope_token,'review.read',now)
        b=artifact_workbench._budget();root,ident=artifact_workbench._scope(conn,project_id,scope_token,b)
        artifact_workbench._commit(root,commit,b);record=None
        for candidate in CODEOWNERS_PATHS:
            rows=artifact_workbench._records(artifact_workbench._git(root,b,'--literal-pathspecs','ls-tree','-z','--full-tree',commit,'--',candidate,limit=8192))
            if rows:
                need(len(rows)==1 and rows[0][0]==candidate and rows[0][1] in ('100644','100755') and rows[0][2]=='blob','codeowners_not_regular_tracked_file')
                record=rows[0];break
        result={'commit':commit,'source':'exact_committed_git_blob','path':None,'blob':None,'sha256':None,'rules':[],
                'rule_count':0,'unsupported_lines':0,'unresolved_owner_refs':0,'truncated':False,'owner_identity_verified':False,
                'pattern_matching_performed':False,'automatic_assignment':False,'execution_authorized':False}
        if record:
            raw=artifact_workbench._blob(root,record,b,CODEOWNERS_LIMIT);text=artifact_workbench._text(raw,CODEOWNERS_LIMIT)
            result.update(path=record[0],blob=record[3],sha256=hashlib.sha256(raw).hexdigest())
            for i,line in enumerate(text.splitlines(),1):
                if not line.strip() or line.lstrip().startswith('#'):continue
                fields=line.split('#',1)[0].split()
                if not fields or not _PATTERN.fullmatch(fields[0]):result['unsupported_lines']+=1;continue
                owners=fields[1:];handles=[v for v in owners if _HANDLE.fullmatch(v)]
                unresolved=len(owners)-len(handles);result['unresolved_owner_refs']+=unresolved;result['rule_count']+=1
                if len(result['rules'])<MAX_PAGE:result['rules'].append({'line':i,'pattern':fields[0],'declared_handles':handles[:32],
                                                                        'handles_truncated':len(handles)>32,'unresolved_owner_count':unresolved})
            result['truncated']=result['rule_count']>len(result['rules'])
        result.update(artifact_workbench._revision(conn,project_id,scope_token,root,ident,commit,b))
        # This is untrusted declaration data, not a local identity or authority mapping.
        return result


def quarantine_after_restore_in_transaction(conn):
    """Fresh-path restore must leave all inherited assignments historical.

    Immutable revision rows are bound to physical durable store identity;
    preserve evidence. Existing team_access restore hook revokes credentials.
    Deny a purported restore into the same still-authoritative store.
    """
    need(conn.in_transaction,'ownership_restore_transaction_required')
    if not _ready(conn):return 0
    store=runtime_manifest._store_identity(conn);count=0
    for tbl in ('team_task_ownership_versions','team_review_ownership_subjects','team_availability_versions'):
        need(not conn.execute('SELECT 1 FROM '+tbl+' WHERE store_digest=? LIMIT 1',(store,)).fetchone(),'ownership_restore_store_not_replaced')
        count+=conn.execute('SELECT count(*) FROM '+tbl).fetchone()[0]
    return count
