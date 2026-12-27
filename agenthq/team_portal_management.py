"""Typed local team-management adapter over the single existing team authority.

Only internal authenticated portal transport calls this module. Membership,
exact project registration, current role, CAS and audit remain owned by the
existing native team domains in the same SQLite transaction. No raw project
scope token, access credential or invitation hash is returned to the browser.
"""
import re

from . import private_access as private, team_access as access, team_admin, team_branding

MEMBER_WRITES = frozenset(('invite','set-org-role','set-project-role','remove-project-role','revoke-member'))
MEMBER_ACTIONS = MEMBER_WRITES | {'list','inspect'}
BRAND_ACTIONS = frozenset(('view','preview','apply'))


class Conflict(ValueError):
    """An exact reviewed revision changed; no action was committed."""


def _fields(value, required, optional=()):
    if (type(value) is not dict or not set(required) <= set(value)
            or not set(value) <= set(required) | set(optional)):
        raise ValueError('Unexpected management fields')


def operation(value, actions):
    if type(value) is not dict or type(value.get('action')) is not str or value['action'] not in actions:
        raise ValueError('Unknown team management action')
    return value['action']


def _principal(conn, credential, org, now, *, admin):
    try:
        principal = access.authorize_in_transaction(conn,credential,org,'org.read',now=now)
    except access.AccessDenied:
        raise private.InvalidSession('Invalid team session') from None
    if admin and principal['org_role'] != 'admin':
        raise private.Forbidden('Organization administrator required')
    return principal


def _project(conn, org, ref):
    """Exact tenant-owned registration selector; server resolves internal token."""
    if ref is None:
        return None,None
    _fields(ref,('project_id','registration_digest'))
    pid,digest = ref['project_id'],ref['registration_digest']
    if not access._int(pid,1,2**63-1) or type(digest) is not str or not re.fullmatch(r'[a-f0-9]{64}',digest):
        raise ValueError('Expected exact project registration selector')
    row = conn.execute('''SELECT p.scope_token FROM team_access_projects t
        JOIN team_access_project_ids o ON o.project_id=t.project_id
        JOIN projects p ON p.id=t.project_id
        WHERE t.project_id=? AND t.registration_digest=? AND t.org_id=? AND o.org_id=?''',
        (pid,digest,org,org)).fetchone()
    if not row or access._live_project(conn,org,pid,row['scope_token']) != digest:
        raise private.Forbidden('Project registration unavailable')
    return pid,row['scope_token']


def _invite_meta(conn, org, member, now):
    # The existing invitation/member ledger owns status. Never return hashed
    # or raw invitations in an inspection or roster, even to administrators.
    rows = conn.execute('''SELECT i.issued_at,i.expires_at,i.consumed_at,i.revoked_at
        FROM team_access_invitations i JOIN team_access_members m ON m.member_id=i.member_id
        WHERE m.member_id=? AND m.org_id=? LIMIT 2''',(member,org)).fetchall()
    if not rows:
        return None
    if len(rows) != 1:
        raise private.AccessError('Invitation history unavailable')
    value = dict(rows[0])
    status = ('revoked' if value['revoked_at'] is not None else 'consumed' if value['consumed_at'] is not None
              else 'expired' if now >= value['expires_at'] else 'pending')
    return dict(value,status=status)


def _member_meta(conn, org, result, now):
    result = dict(result)
    for key in ('items','member'):
        if key in result:
            items = result[key] if key == 'items' else [result[key]]
            value = [dict(member,invitation=_invite_meta(conn,org,member['member_id'],now)) for member in items]
            result[key] = value if key == 'items' else value[0]
    return result


def _invitation_grants(conn, org, rows):
    if type(rows) is not list or len(rows) > access.MAX_GRANTS:
        raise ValueError('Invalid invitation grant selection')
    result = []
    for row in rows:
        _fields(row,('project_id','registration_digest','role'))
        pid,scope = _project(conn,org,{k:row[k] for k in ('project_id','registration_digest')})
        result.append({'project_id':pid,'scope_token':scope,'role':access._role(row['role'])})
    return result


def members(conn, credential, org, value):
    action = operation(value,MEMBER_ACTIONS)
    transaction = access._write if action in MEMBER_WRITES else access._snapshot
    try:
        with transaction(conn):
            now = access._now(None)
            _principal(conn,credential,org,now,admin=True)
            if action == 'list':
                _fields(value,('action',),('project_ref','after','limit'))
                if 'project_ref' in value and value['project_ref'] is None:
                    raise ValueError('Expected exact project registration selector')
                pid,scope = _project(conn,org,value.get('project_ref'))
                result = team_admin.listing(conn,credential,org,project_id=pid,scope=scope,
                                            after=value.get('after'),limit=value.get('limit',25),now=now)
            elif action == 'inspect':
                _fields(value,('action','member_id'),('project_ref',))
                if 'project_ref' in value and value['project_ref'] is None:
                    raise ValueError('Expected exact project registration selector')
                pid,scope = _project(conn,org,value.get('project_ref'))
                result = team_admin.inspect(conn,credential,org,value['member_id'],project_id=pid,scope=scope,now=now)
            elif action == 'invite':
                _fields(value,('action','role','apply'),('project_grants','ttl_seconds'))
                if value['apply'] is not True:
                    raise ValueError('Explicit invitation creation required')
                grants = _invitation_grants(conn,org,value.get('project_grants',[]))
                result = access.invite_in_transaction(conn,credential,org,value['role'],project_grants=grants,
                                                       ttl_seconds=value.get('ttl_seconds',3600),now=now)
                # Deliberate one-time secret delivery to the authenticated admin.
                # Do not log, persist in browser storage, include in URLs, auto
                # resend, or permit later retrieval. The DB stores only its hash.
                result.update(delivery='copy_once',invitation_status='pending')
            else:
                required = {'action','member_id','revision','apply'}
                if action.startswith('set-'):
                    required.add('role')
                if action in ('set-project-role','remove-project-role'):
                    required.add('project_ref')
                _fields(value,required)
                if value['apply'] is not True:
                    raise ValueError('Explicit membership change required')
                if 'project_ref' in value and value['project_ref'] is None:
                    raise ValueError('Expected exact project registration selector')
                pid,scope = _project(conn,org,value.get('project_ref'))
                result = team_admin.change_in_transaction(conn,credential,org,value['member_id'],action,value['revision'],
                         role=value.get('role'),project_id=pid,scope=scope,apply=value['apply'],now=now)
            return dict(_member_meta(conn,org,result,now),action=action)
    except team_admin.MemberRevisionConflict:
        raise Conflict('Member changed; inspect again') from None
    except access.AccessDenied:
        # Auth checked with current role inside this transaction. Domain denial
        # does not invalidate the browser session or reveal another tenant row.
        raise private.Forbidden('Membership or project operation denied') from None


def brand(conn, credential, org, value):
    action = operation(value,BRAND_ACTIONS)
    transaction = access._write if action == 'apply' else access._snapshot
    try:
        with transaction(conn):
            now = access._now(None)
            _principal(conn,credential,org,now,admin=action!='view')
            if action == 'view':
                _fields(value,('action',))
                result = team_branding.inspect(conn,credential,org,now=now)
            elif action == 'preview':
                _fields(value,('action','expected_revision','theme','brand'))
                current = team_branding.inspect(conn,credential,org,now=now)
                if type(value['expected_revision']) is not int or current['revision'] != value['expected_revision']:
                    raise Conflict('Team appearance changed; inspect again')
                proposal = team_branding._proposal(org,value['expected_revision'],value['theme'],value['brand'])
                result = {'proposal':proposal,'expected_revision':value['expected_revision'],
                          'reviewed_digest':team_branding._sha(proposal),'changed':False}
            else:
                _fields(value,('action','expected_revision','theme','brand','reviewed_digest','apply'))
                if value['apply'] is not True:
                    raise ValueError('Explicit appearance change required')
                result = team_branding.set_defaults_in_transaction(conn,credential,org,value['expected_revision'],
                            value['theme'],value['brand'],value['reviewed_digest'],allow_update=value['apply'],now=now)
            return dict(result,action=action,local_shared_defaults_available=True)
    except team_branding.BrandingRevisionConflict:
        raise Conflict('Team appearance changed; inspect again') from None
    except access.AccessDenied:
        raise private.Forbidden('Team appearance operation denied') from None
