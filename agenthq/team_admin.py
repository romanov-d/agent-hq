"""Authenticated, owner-local administration of existing team memberships.

No HTTP surface, implicit project access, workspace bootstrap or new identity
provider. The existing credential determines the actor and current org role.
"""
import argparse
from contextlib import closing
import getpass
import hashlib
import json
import sqlite3
import sys

from . import private_access as private, team_access as access
from .team_cli import Usage, _secret

ROLES = tuple(sorted(access.ROLES))


def parser():
    p = Usage(prog='python3 -m agenthq.team_admin', allow_abbrev=False,
              description='Manage an existing private organization from a local terminal')
    p.add_argument('--db', required=True, help='Existing private, absolute SQLite workspace path')
    p.add_argument('--org', required=True, help='Exact organization identifier')
    p.add_argument('--project', type=int, help='Restrict the operation to a live registered project')
    ops = p.add_subparsers(dest='op', required=True)

    def op(name, *, write=False, member=False, revision=False, secret=False):
        s = ops.add_parser(name, allow_abbrev=False)
        s.set_defaults(write=write)
        if member:
            s.add_argument('member_id', help='Exact target member identity, not actor')
        if revision:
            s.add_argument('--revision', required=True, help='Revision from inspect')
        if write:
            s.add_argument('--apply', required=True, action='store_true', help='Confirm this specific operation')
        if secret:
            s.add_argument('--out', required=True, help='NEW owner-only credential file (absolute path)')
        return s

    s=op('members')
    s.add_argument('--after', help='Previous member ID for bounded pagination')
    s.add_argument('--limit', type=int, default=25)
    op('inspect', member=True)
    op('set-org-role',write=True,member=True,revision=True).add_argument('role',choices=ROLES)
    op('set-project-role',write=True,member=True,revision=True).add_argument('role',choices=ROLES)
    op('remove-project-role',write=True,member=True,revision=True)
    op('revoke-member',write=True,member=True,revision=True)
    a=op('invite',write=True,secret=True)
    a.add_argument('--role',required=True,choices=ROLES,help='Initial organization role')
    a.add_argument('--project-role',choices=ROLES,help='Explicit grant, only if --project is selected')
    a.add_argument('--ttl',type=int,default=3600,help='Invitation seconds (at most 7 days)')
    a=op('activate',write=True,secret=True)
    a.add_argument('--ttl',type=int,default=86400,help='Access seconds (at most 30 days)')
    return p


def _admin(conn,credential,org,pid,scope,now):
    principal=access.authorize_in_transaction(conn,credential,org,'members.manage',now=now)
    if pid is None:
        access.need(scope is None,'Unexpected project scope')
        registration=None
    else:
        # Governance permissions are org-level, but the underlying registration
        # must be live and owned by this tenant. No project content is queried.
        access.authorize_in_transaction(conn,credential,org,'projects.grant',now=now)
        registration=access._live_project(conn,org,pid,scope)
    return principal,registration


def _member_view(conn,org,member,registration,pid):
    row=access._membership(conn,org,member)
    value={k:row[k] for k in ('member_id','state','org_role')}
    if registration is not None:
        grant=access._grant_role(conn,registration,member)
        value.update(project_id=pid,project_role=grant,
                     effective_project_role=grant if row['state']=='active' else None)
    # Hash exact current membership, selected registration and append-only role
    # event identities. Even a same-second A→B→A edit changes this revision.
    digest=hashlib.sha256(json.dumps([org,dict(row),registration,value],
                         sort_keys=True,separators=(',',':')).encode('ascii'))
    for history in conn.execute('''SELECT event_id FROM team_access_role_history
                                  WHERE org_id=? AND member_id=? ORDER BY event_id''',(org,member)):
        digest.update(history[0].encode('ascii'))
    value['revision']=digest.hexdigest()
    return value


def listing(conn,credential,org,*,project_id=None,scope=None,after=None,limit=25,now=None):
    access.need(access._int(limit,1,100),'Invalid page size')
    if after is not None:access._member(after)
    with access._snapshot(conn):
        principal,registration=_admin(conn,credential,org,project_id,scope,access._now(now))
        # No data about other orgs, repository paths, tokens, digests or plaintext secrets.
        members=[dict(r) for r in conn.execute('''SELECT member_id,state,org_role FROM team_access_members
             WHERE org_id=? AND member_id>? ORDER BY member_id LIMIT ?''',(org,after or '',limit+1))]
        cursor=members[limit-1]['member_id'] if len(members)>limit else None
        members=members[:limit]
        if registration is not None:
            for m in members:
                grant=access._grant_role(conn,registration,m['member_id'])
                m.update(project_role=grant,effective_project_role=grant if m['state']=='active' else None)
        return dict(org_id=org,actor_id=principal['actor_id'],project_id=project_id,items=members,next_after=cursor)


def inspect(conn,credential,org,member,*,project_id=None,scope=None,now=None):
    with access._snapshot(conn):
        principal,reg=_admin(conn,credential,org,project_id,scope,access._now(now))
        return dict(org_id=org,actor_id=principal['actor_id'],member=_member_view(conn,org,member,reg,project_id))


class MemberRevisionConflict(access.AccessDenied):
    """The administrator must inspect again before updating membership."""


def change_in_transaction(conn,credential,org,member,action,revision,*,role=None,project_id=None,scope=None,apply=False,now=None):
    access._require_tx(conn)
    access.need(apply is True,'Explicit scoped change required')
    access.need(action in ('set-org-role','set-project-role','remove-project-role','revoke-member'),'Invalid operation')
    project_action=action in ('set-project-role','remove-project-role')
    access.need((project_id is not None)==project_action,'Wrong mutation scope')
    if action.startswith('set-'):
        access._role(role)
    else:
        access.need(role is None,'Unexpected role')
    now=access._now(now)
    principal,reg=_admin(conn,credential,org,project_id,scope,now)
    old=_member_view(conn,org,member,reg,project_id)
    if type(revision) is not str or old['revision']!=revision:
        raise MemberRevisionConflict('Member changed; inspect again')
    if action=='revoke-member':
        result=access.revoke_member_in_transaction(conn,credential,org,member,now=now)
    elif action=='set-org-role':
        result=access.change_org_role_in_transaction(conn,credential,org,member,role,now=now)
    else:
        result=access.change_project_role_in_transaction(conn,credential,org,project_id,scope,member,role,now=now)
    return dict(result,org_id=org,actor_id=principal['actor_id'],member=_member_view(conn,org,member,reg,project_id))


def change(conn,credential,org,member,action,revision,*,role=None,project_id=None,scope=None,apply=False,now=None):
    with access._write(conn):
        return change_in_transaction(conn,credential,org,member,action,revision,role=role,project_id=project_id,
                                     scope=scope,apply=apply,now=now)


def _issue(conn,args,secret,scope):
    """File creation and DB issuance fail together for ordinary I/O errors.

    If a crash interrupts a completed file/DB handoff, fail closed and use the
    existing admin revocation flow. Never emit the invitation/access in stdout.
    """
    with private._fresh_private(args.out) as (path,fd):
        with access._write(conn):
            if args.op=='activate':
                result=access.activate_in_transaction(conn,args.org,secret,ttl_seconds=args.ttl)
                key='credential'
            else:
                grants=[] if args.project is None else [dict(project_id=args.project,scope_token=scope,role=args.project_role)]
                result=access.invite_in_transaction(conn,secret,args.org,args.role,project_grants=grants,ttl_seconds=args.ttl)
                key='invitation'
            # The file contains only this newly issued authority, never the administrator credential.
            private._write_credential(fd,result[key])
            public={k:v for k,v in result.items() if k!=key}
            public.update(secret_file_written=True,secret_kind=key)
            return public


def main(argv=None):
    p=parser()
    a=p.parse_args(argv)
    if ((a.op in ('set-project-role','remove-project-role') and a.project is None) or
        (a.op in ('set-org-role','revoke-member','activate') and a.project is not None) or
        (a.op=='invite' and (a.project is not None)!=(a.project_role is not None))):
        p.error('Invalid command scope')
    try:
        access._org(a.org)
        # The existing local terminal prompts are fail-closed on a non-TTY.
        secret=_secret('One-time team invitation: ' if a.op=='activate' else 'Team access credential: ')
        scope=_secret('Project registration token: ') if a.project is not None else None
        conn,_,_=private._private_db(a.db,'rw' if a.write else 'ro')
        with closing(conn):
            private._workspace(conn)
            if a.op=='members':result=listing(conn,secret,a.org,project_id=a.project,scope=scope,after=a.after,limit=a.limit)
            elif a.op=='inspect':result=inspect(conn,secret,a.org,a.member_id,project_id=a.project,scope=scope)
            elif a.op in ('invite','activate'):result=_issue(conn,a,secret,scope)
            else:result=change(conn,secret,a.org,a.member_id,a.op,a.revision,role=getattr(a,'role',None),
                               project_id=a.project,scope=scope,apply=a.apply)
        print(json.dumps(result,ensure_ascii=True,indent=2,allow_nan=False))
        return 0
    except (ValueError,private.AccessError,sqlite3.Error,OSError,EOFError,KeyboardInterrupt,getpass.GetPassWarning):
        print('Team admin command denied. Check authority, exact project, current revision and private paths.',file=sys.stderr)
        return 1


if __name__=='__main__':
    raise SystemExit(main())
