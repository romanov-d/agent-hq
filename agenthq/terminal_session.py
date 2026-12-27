"""Read-only local terminal-style inspection. No arbitrary commands or remote TTY.

This trusted local coordinator foundation never authenticates callers itself.
Bind identity from existing owner/worker authentication, not request payloads.
Only fixed Git object/index metadata actions; no paths/argv/output returned.
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import stat
import time
from contextlib import contextmanager
from pathlib import Path

from . import proof

MARKER = 'terminal-session/1'
TABLES = frozenset(('terminal_sessions','terminal_grants','terminal_clock'))
ACTIONS = frozenset(('index-status','checkpoint-diff'))
MAX_SESSION_TTL = 300
MAX_GRANT_TTL = 60
MAX_OUTPUT = 128 * 1024
MAX_CONFIG = 64 * 1024
MAX_GIT_ENTRIES = 20000
OP_SECONDS = 12
_SHA = re.compile(r'(?:[a-f0-9]{40}|[a-f0-9]{64})\Z')
_HEX = re.compile(r'[a-f0-9]{64}\Z')
_SCOPE = re.compile(r'[a-f0-9]{32}\Z')
_WORKER = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,95}\Z')
_DIF = re.compile(rb':[0-7]{6} [0-7]{6} (?:[0-9a-f]{40}|[0-9a-f]{64}) (?:[0-9a-f]{40}|[0-9a-f]{64}) ([ADMTUXB])\Z')
_NAMES = {b'A':'added',b'D':'deleted',b'M':'modified',b'T':'type_changed',b'U':'unmerged',b'X':'unknown',b'B':'broken'}


class TerminalError(Exception):
    """Fixed safe failure code. No repository path or command output."""


def _need(test, code):
    if not test: raise TerminalError(code)


def _eq(a,b):
    return type(a) is str and type(b) is str and hmac.compare_digest(a,b)


def _digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=True,sort_keys=True,separators=(',',':')).encode('ascii')).hexdigest()


def _hex(value):
    _need(type(value) is str and _HEX.fullmatch(value),'invalid_terminal_identifier')
    return value


def _number(value,lo,hi):
    _need(type(value) is int and lo<=value<=hi,'invalid_terminal_number')
    return value


def _identity(value, owner=False):
    # The caller is already trusted; these are typed input assertions, not auth.
    _need(type(value) is dict and set(value)=={'kind','id','key_id'},'invalid_terminal_principal')
    if value['kind']=='owner':
        _hex(value['id'])
        _need(value['key_id'] is None,'invalid_terminal_principal')
    else:
        _need(not owner and value['kind']=='worker' and type(value['id']) is str and _WORKER.fullmatch(value['id']),
              'invalid_terminal_principal')
        _hex(value['key_id'])  # verified enrollment public fingerprint, not credential
    return _digest(['agenthq/terminal/principal/1',value])


def _approve(owner,allow):
    _need(allow is True,'terminal_owner_approval_required')
    return _identity(owner, owner=True)


def _store(conn):
    try:
        raw=next(r[2] for r in conn.execute('PRAGMA database_list') if r[1]=='main')
        p=Path(raw)
        _need(raw and p.is_absolute() and not p.is_symlink(),'terminal_durable_store_required')
        p=p.resolve(strict=True); st=p.stat()
        _need(stat.S_ISREG(st.st_mode) and st.st_nlink==1,'terminal_durable_store_required')
        return _digest(['agenthq/terminal/store/1',str(p),st.st_dev,st.st_ino])
    except (OSError,ValueError,RuntimeError,StopIteration):
        raise TerminalError('terminal_durable_store_required') from None


@contextmanager
def _write(conn):
    _need(not conn.in_transaction,'terminal_unexpected_transaction')
    conn.execute('BEGIN IMMEDIATE')
    try:
        yield; conn.commit()
    except BaseException:
        conn.rollback(); raise


def _ready(conn):
    marker=conn.execute('SELECT value FROM meta WHERE key=?',(MARKER,)).fetchone()
    present={r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")} & TABLES
    _need((marker is None and not present) or (marker is not None and marker[0]=='1' and present==TABLES),
          'terminal_schema_invalid')
    return marker is not None


def migrate(conn):
    if _ready(conn): return
    with _write(conn):
        if _ready(conn): return
        conn.execute('''CREATE TABLE terminal_sessions (
            session_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, owner_id TEXT NOT NULL,
            subject_id TEXT NOT NULL, project_id INTEGER NOT NULL, scope_token TEXT NOT NULL,
            attempt_id INTEGER NOT NULL, context_digest TEXT NOT NULL,
            created_at INTEGER NOT NULL, expires_at INTEGER NOT NULL,
            state TEXT NOT NULL CHECK(state IN ('open','revoked')), revoked_at INTEGER)''')
        conn.execute('''CREATE TABLE terminal_grants (
            grant_id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES terminal_sessions(session_id),
            action TEXT NOT NULL, review_digest TEXT NOT NULL, issued_at INTEGER NOT NULL, expires_at INTEGER NOT NULL,
            state TEXT NOT NULL CHECK(state IN ('issued','consumed','revoked')), consumed_at INTEGER, revoked_at INTEGER)''')
        conn.execute('CREATE TABLE terminal_clock (singleton INTEGER PRIMARY KEY CHECK(singleton=1), floor INTEGER NOT NULL)')
        conn.execute('INSERT INTO terminal_clock VALUES(1,0)')
        conn.execute('INSERT INTO meta(key,value) VALUES(?,?)',(MARKER,'1'))


def _clock(conn, revoke=False):
    current=_number(int(time.time()),0,2**63-MAX_SESSION_TTL-1)
    row=conn.execute('SELECT floor FROM terminal_clock WHERE singleton=1').fetchone()
    _need(row is not None and type(row[0]) is int,'terminal_schema_invalid')
    _need(revoke or current>=row[0],'terminal_clock_rollback')
    current=max(current,row[0])
    conn.execute('UPDATE terminal_clock SET floor=? WHERE singleton=1',(current,))
    return current


def _observe(conn):
    with _write(conn): return _clock(conn)


def _directory(raw):
    try:
        _need(type(raw) is str and raw and len(raw)<=4096,'terminal_directory_invalid')
        p=Path(raw)
        _need(p.is_absolute() and str(p)==raw and p.resolve(strict=True)==p,'terminal_directory_invalid')
        st=p.lstat()
        _need(stat.S_ISDIR(st.st_mode) and st.st_uid==os.getuid() and st.st_mode & 0o022 == 0,'terminal_directory_invalid')
        return p,st
    except (OSError,RuntimeError,ValueError):
        raise TerminalError('terminal_directory_invalid') from None


def _read_known(path,limit=MAX_CONFIG):
    """Read only a fixed known Git control file, never a user-selected path."""
    try:
        fd=os.open(str(path),os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        try:
            st=os.fstat(fd)
            _need(stat.S_ISREG(st.st_mode) and st.st_nlink==1 and st.st_uid==os.getuid() and st.st_mode & 0o022 == 0 and st.st_size<=limit,
                  'terminal_git_metadata_unsafe')
            with os.fdopen(os.dup(fd),'rb') as f: value=f.read(limit+1)
            _need(len(value)<=limit and os.fstat(fd).st_size==len(value),'terminal_git_metadata_unsafe')
            return value
        finally: os.close(fd)
    except (OSError,ValueError):
        raise TerminalError('terminal_git_metadata_unsafe') from None


_BOOL=frozenset(('true','false','yes','no','on','off','0','1'))
_CORE_BOOL=frozenset(('filemode','logallrefupdates','ignorecase','precomposeunicode','symlinks','safecrlf'))


def _safe_config(data):
    """Conservative, bounded simple Git config subset. No includes, aliases,
    filters, commands, external attrs, custom worktree or promisor options.
    Unsafe/unrecognized syntax fails before Git parses it. Not a general parser.
    """
    try: content=data.decode('utf-8','strict')
    except UnicodeError: raise TerminalError('terminal_git_config_unsupported') from None
    _need(not any(c in content for c in ('\\','\x00','\r','\x0b','\x0c')),'terminal_git_config_unsupported')
    section=None
    for line in content.split('\n'):
        line=line.strip()
        if not line or line.startswith(('#',';')): continue
        header=re.fullmatch(r'\[([A-Za-z]+)(?: "([A-Za-z0-9_./-]{1,128})")?\]',line)
        if header:
            section=header.group(1).lower(); sub=header.group(2)
            _need((section in ('core','user','extensions','init') and sub is None) or
                  (section in ('remote','branch') and sub is not None),'terminal_git_config_unsupported')
            continue
        item=re.fullmatch(r'([A-Za-z][A-Za-z0-9-]*)\s*=\s*([^\x00-\x1f\x7f]*)',line)
        _need(item is not None and section is not None,'terminal_git_config_unsupported')
        key,val=item.group(1).lower(),item.group(2).strip()
        if section=='core':
            good=((key in _CORE_BOOL and val.lower() in _BOOL) or
                  (key=='repositoryformatversion' and val in ('0','1')) or
                  (key=='bare' and val.lower() in ('false','no','off','0')) or
                  (key=='autocrlf' and val.lower() in _BOOL|{'input'}) or
                  (key=='eol' and val.lower() in ('lf','crlf','native')))
        elif section=='user': good=key in ('name','email')
        elif section=='extensions': good=key=='objectformat' and val in ('sha1','sha256')
        elif section=='init': good=key=='defaultbranch'
        elif section=='remote': good=key in ('url','pushurl','fetch')
        elif section=='branch': good=key in ('remote','merge')
        else: good=False
        _need(good,'terminal_git_config_unsupported')
    return hashlib.sha256(data).hexdigest()


def _assert_git_tree(gitdir,budget,*,report_only=False):
    # Inspect only metadata entry types, not contents. Bound traversal (even
    # many object files); no symlinks/hardlinks, alternates or promisor packs.
    stack=[gitdir]; count=0
    forbidden={'alternates','http-alternates','grafts','config.worktree'}
    try:
        while stack:
            budget.check()
            root=stack.pop()
            with os.scandir(root) as items:
                for item in items:
                    budget.check(); count+=1
                    _need(count<=MAX_GIT_ENTRIES,'terminal_git_metadata_limit')
                    st=item.stat(follow_symlinks=False)
                    _need(st.st_uid==os.getuid() and st.st_mode & 0o022 == 0 and item.name not in forbidden and
                          not item.name.endswith(('.promisor','.lock')),
                          'terminal_git_metadata_unsafe')
                    if stat.S_ISDIR(st.st_mode): stack.append(Path(item.path))
                    else:
                        # Local clones share immutable objects via hard links.
                        # Never extend this exception to refs, config or write paths.
                        shared = (report_only and not st.st_mode & 0o222
                                  and root.parent == gitdir / 'objects'
                                  and ((re.fullmatch('[0-9a-f]{2}', root.name)
                                      and re.fullmatch('[0-9a-f]{38}|[0-9a-f]{62}', item.name))
                                       or (root.name == 'pack' and re.fullmatch(
                                           r'pack-[0-9a-f]{40}\.(pack|idx|rev)', item.name))))
                        _need(stat.S_ISREG(st.st_mode) and (st.st_nlink==1 or shared),'terminal_git_metadata_unsafe')
    except (OSError,ValueError):
        raise TerminalError('terminal_git_metadata_unsafe') from None


def _git(tree,admin,budget,*args):
    _need(proof._GIT is not None,'terminal_git_unavailable')
    env=proof._env('/nonexistent-agenthq-terminal-home')
    env.update(GIT_NO_LAZY_FETCH='1',GIT_ATTR_NOSYSTEM='1',XDG_CONFIG_HOME='/nonexistent-agenthq-terminal-home',
               GIT_PROTOCOL_FROM_USER='0',GIT_CONFIG_COUNT='0')
    try:
        command=proof._git_argv('--git-dir='+str(admin),'--work-tree='+str(tree),*args)
        result,raw=proof._run(command,tree,env,3,MAX_OUTPUT,retain=True,budget=budget)
        _need(result['passed'],'terminal_git_read_failed_or_limited')
        return raw
    except proof.ProofError:
        raise TerminalError('terminal_git_read_failed_or_limited') from None


def _project(conn,pid,scope):
    _number(pid,1,2**63-1)
    _need(type(scope) is str and _SCOPE.fullmatch(scope),'terminal_scope_invalid')
    marker=conn.execute("SELECT value FROM meta WHERE key='project-scope/1'").fetchone()
    _need(marker is not None and marker[0]=='1','terminal_project_scope_required')
    row=conn.execute('SELECT path,scope_token FROM projects WHERE id=?',(pid,)).fetchone()
    _need(row is not None and _eq(row[1],scope),'terminal_scope_changed')
    return row[0]


def _context(conn,pid,scope,attempt_id,budget):
    _number(attempt_id,1,2**63-1)
    repo,rs=_directory(_project(conn,pid,scope))
    a=conn.execute('''SELECT a.task_id,t.mission_id,m.project_id,a.status,t.status,a.checkpoint_sha,
          a.worktree,m.base_sha,a.lease_expires_at,a.lease_digest,
          (SELECT max(other.id) FROM mission_attempts other WHERE other.task_id=a.task_id)
        FROM mission_attempts a JOIN mission_tasks t ON t.id=a.task_id JOIN missions m ON m.id=t.mission_id
        WHERE a.id=?''',(attempt_id,)).fetchone()
    _need(a is not None and a[2]==pid and a[10]==attempt_id and a[3] in ('running','review','verified') and a[3]==a[4],
          'terminal_attempt_not_current')
    _need(a[3]!='running' or (a[9] and isinstance(a[8],(int,float)) and a[8]>time.time()),'terminal_attempt_lease_expired')
    commit,base=a[5],a[7]
    _need(type(commit) is str and _SHA.fullmatch(commit) and type(base) is str and _SHA.fullmatch(base) and len(commit)==len(base),
          'terminal_checkpoint_required')
    tree,ts=_directory(a[6]); name='m%d-t%d-a%d'%(a[1],a[0],attempt_id)
    _need(tree.name==name and tree!=repo and repo not in tree.parents and tree not in repo.parents,
          'terminal_worktree_not_owned')
    gitdir,gs=_directory(str(repo/'.git'))
    admin,ads=_directory(str(gitdir/'worktrees'/name))
    # No arbitrary Git discovery or following a forged link before validation.
    _assert_git_tree(gitdir,budget)
    _need(_read_known(tree/'.git',4096)==b'gitdir: '+os.fsencode(str(admin))+b'\n' and
          _read_known(admin/'gitdir',4096)==os.fsencode(str(tree/'.git'))+b'\n' and
          _read_known(admin/'commondir',256)==b'../..\n', 'terminal_worktree_not_owned')
    branch=b'refs/heads/agent-hq/'+name.encode('ascii')
    _need(_read_known(admin/'HEAD',256)==b'ref: '+branch+b'\n','terminal_branch_changed')
    config=_safe_config(_read_known(gitdir/'config'))
    _need(_git(tree,admin,budget,'rev-parse','--verify','HEAD^{commit}')==commit.encode('ascii')+b'\n' and
          _git(tree,admin,budget,'symbolic-ref','--quiet','HEAD')==branch+b'\n','terminal_checkpoint_changed')
    _need(_git(tree,admin,budget,'cat-file','-t',base)==b'commit\n','terminal_checkpoint_required')
    _git(tree,admin,budget,'merge-base','--is-ancestor',base,commit)
    # Don't pin mutable index timestamps: index-only reports are observations.
    # Pin all root/admin identities, recorded checkpoint and safe config bytes.
    digest=_digest(['agenthq/terminal/context/1',_store(conn),pid,scope,attempt_id,a[3],base,commit,
                    str(repo),rs.st_dev,rs.st_ino,str(tree),ts.st_dev,ts.st_ino,
                    str(gitdir),gs.st_dev,gs.st_ino,str(admin),ads.st_dev,ads.st_ino,config])
    return digest,tree,admin,base,commit


def _budget(): return proof._Budget(deadline=time.monotonic()+OP_SECONDS)


def _safe_context(conn,pid,scope,attempt_id,budget):
    try: return _context(conn,pid,scope,attempt_id,budget)
    except (proof.ProofError,OSError,ValueError,RuntimeError):
        raise TerminalError('terminal_context_unavailable') from None


def _review_session(conn,pid,scope,attempt_id,owner,subject,ttl):
    owner_id=_identity(owner,owner=True); subject_id=_identity(subject)
    _need(subject['kind']!='owner' or _eq(owner_id,subject_id),'terminal_owner_mismatch')
    _number(ttl,1,MAX_SESSION_TTL)
    context,_,_,base,commit=_safe_context(conn,pid,scope,attempt_id,_budget())
    review=_digest(['agenthq/terminal/session-review/1',context,owner_id,subject_id,ttl])
    return review,context,owner_id,subject_id,base,commit


def review_session(conn,*,project_id,scope_token,attempt_id,owner,subject,ttl=120):
    """Trusted owner's preview; no command or credential appears in result."""
    review,_,_,_,base,commit=_review_session(conn,project_id,scope_token,attempt_id,owner,subject,ttl)
    return {'review_digest':review,'base_commit':base,'checkpoint_commit':commit,'actions':sorted(ACTIONS),'ttl':ttl}


def open_session(conn,*,project_id,scope_token,attempt_id,owner,subject,reviewed_digest,ttl=120,allow_owner=False):
    _approve(owner,allow_owner); migrate(conn)
    with _write(conn):
        review,ctx,oid,sid,_,_=_review_session(conn,project_id,scope_token,attempt_id,owner,subject,ttl)
        _need(_eq(_hex(reviewed_digest),review),'terminal_session_review_changed')
        now=_clock(conn); session=secrets.token_hex(32)
        conn.execute("INSERT INTO terminal_sessions VALUES(?,?,?,?,?,?,?,?,?,?,'open',NULL)",
            (session,_store(conn),oid,sid,project_id,scope_token,attempt_id,ctx,now,now+ttl))
    return session


def _session(conn,session,pid,scope,subject,now):
    _hex(session); _project(conn,pid,scope)
    row=conn.execute('''SELECT workspace_id,owner_id,subject_id,project_id,scope_token,attempt_id,
        context_digest,created_at,expires_at,state FROM terminal_sessions WHERE session_id=?''',(session,)).fetchone()
    _need(row is not None and row[9]=='open' and row[3]==pid and _eq(row[4],scope) and
          _eq(row[0],_store(conn)) and _eq(row[2],_identity(subject)),'terminal_session_not_authorized')
    _need(row[7]<=now<row[8],'terminal_session_expired')
    return row


def _action(action):
    _need(type(action) is str and action in ACTIONS,'terminal_action_not_allowed')
    return action


def _review_action(conn,session,pid,scope,subject,action,ttl,now):
    _action(action); _number(ttl,1,MAX_GRANT_TTL)
    row=_session(conn,session,pid,scope,subject,now)
    _need(now+ttl<=row[8],'terminal_grant_exceeds_session')
    context,*_rest=_safe_context(conn,pid,scope,row[5],_budget())
    _need(_eq(context,row[6]),'terminal_context_changed')
    return _digest(['agenthq/terminal/action-review/1',session,context,row[2],action,ttl]),row


def review_action(conn,*,session_id,project_id,scope_token,subject,action,ttl=30):
    _need(_ready(conn),'terminal_not_migrated')
    now=_observe(conn)
    digest,_row=_review_action(conn,session_id,project_id,scope_token,subject,action,ttl,now)
    return digest


def approve_action(conn,*,session_id,project_id,scope_token,owner,subject,action,reviewed_digest,ttl=30,allow_owner=False):
    oid=_approve(owner,allow_owner); _need(_ready(conn),'terminal_not_migrated')
    now=_observe(conn)
    with _write(conn):
        review,row=_review_action(conn,session_id,project_id,scope_token,subject,action,ttl,now)
        _need(_eq(row[1],oid),'terminal_owner_mismatch')
        _need(_eq(_hex(reviewed_digest),review),'terminal_action_review_changed')
        issued=_clock(conn)
        _need(issued+ttl<=row[8],'terminal_grant_exceeds_session')
        grant=secrets.token_hex(32)
        conn.execute("INSERT INTO terminal_grants VALUES(?,?,?,?,?,?,'issued',NULL,NULL)",
                     (grant,session_id,action,review,issued,issued+ttl))
    return grant


def _grant(conn,grant,session,action,now,state):
    _hex(grant); _action(action)
    row=conn.execute('SELECT session_id,action,issued_at,expires_at,state FROM terminal_grants WHERE grant_id=?',(grant,)).fetchone()
    _need(row is not None and _eq(row[0],session) and row[1]==action and row[4]==state,'terminal_grant_not_authorized')
    _need(row[2]<=now<row[3],'terminal_grant_expired')


def _parse_changes(raw):
    counts={v:0 for v in _NAMES.values()}
    if raw:
        _need(raw.endswith(b'\0'),'terminal_git_output_invalid')
        fields=raw[:-1].split(b'\0')
        _need(len(fields)%2==0,'terminal_git_output_invalid')
        for i in range(0,len(fields),2):
            match=_DIF.fullmatch(fields[i])
            _need(match is not None and 0<len(fields[i+1])<=4096,'terminal_git_output_invalid')
            counts[_NAMES[match.group(1)]]+=1
    return counts


def execute_action(conn,*,session_id,grant_id,project_id,scope_token,subject,action):
    """Consume once before Git reads; only aggregate counts, no terminal stream."""
    _need(_ready(conn),'terminal_not_migrated'); _action(action)
    now=_observe(conn)
    with _write(conn):
        _session(conn,session_id,project_id,scope_token,subject,now)
        _grant(conn,grant_id,session_id,action,now,'issued')
        count=conn.execute("UPDATE terminal_grants SET state='consumed',consumed_at=? WHERE grant_id=? AND state='issued'",
                           (now,grant_id)).rowcount
        _need(count==1,'terminal_grant_not_authorized')
    # Revoke/rebind in the committed consumption gap wins; writer lock through
    # bounded read-only observation, never during a remote session or stream.
    with _write(conn):
        now=_clock(conn)
        row=_session(conn,session_id,project_id,scope_token,subject,now)
        _grant(conn,grant_id,session_id,action,now,'consumed')
        budget=_budget()
        context,tree,admin,base,commit=_safe_context(conn,project_id,scope_token,row[5],budget)
        _need(_eq(context,row[6]),'terminal_context_changed')
        options=('--raw','--no-abbrev','-z','--no-renames','--no-ext-diff','--no-textconv','--ignore-submodules=all')
        if action=='index-status':
            raw=_git(tree,admin,budget,'diff-index','--cached',*options,commit,'--')
            source='cached-index-versus-checkpoint'
        else:
            raw=_git(tree,admin,budget,'diff-tree','--no-commit-id','-r',*options,base,commit,'--')
            source='committed-base-versus-checkpoint'
        counts=_parse_changes(raw)
        # Revalidate exact registered context and expiry after observation.
        observed,*_rest=_safe_context(conn,project_id,scope_token,row[5],budget)
        _need(_eq(observed,context),'terminal_context_changed')
        now=_clock(conn)
        _session(conn,session_id,project_id,scope_token,subject,now)
        _grant(conn,grant_id,session_id,action,now,'consumed')
    return {'action':action,'source':source,'counts':counts,'changes':sum(counts.values()),
            'working_tree_included':False,'untracked_included':False,'submodules_included':False}


def revoke_session(conn,session_id,*,owner,allow_owner=False):
    oid=_approve(owner,allow_owner); _hex(session_id); _need(_ready(conn),'terminal_not_migrated')
    with _write(conn):
        now=_clock(conn,revoke=True)
        row=conn.execute('SELECT owner_id FROM terminal_sessions WHERE session_id=?',(session_id,)).fetchone()
        _need(row is not None and _eq(row[0],oid),'terminal_owner_mismatch')
        count=conn.execute("UPDATE terminal_sessions SET state='revoked',revoked_at=? WHERE session_id=? AND state='open'",(now,session_id)).rowcount
        conn.execute("UPDATE terminal_grants SET state='revoked',revoked_at=? WHERE session_id=? AND state!='revoked'",(now,session_id))
        return count==1


def revoke_grant(conn,grant_id,*,owner,allow_owner=False):
    oid=_approve(owner,allow_owner); _hex(grant_id); _need(_ready(conn),'terminal_not_migrated')
    with _write(conn):
        now=_clock(conn,revoke=True)
        row=conn.execute('''SELECT s.owner_id FROM terminal_grants g JOIN terminal_sessions s ON s.session_id=g.session_id
            WHERE g.grant_id=?''',(grant_id,)).fetchone()
        _need(row is not None and _eq(row[0],oid),'terminal_owner_mismatch')
        return conn.execute("UPDATE terminal_grants SET state='revoked',revoked_at=? WHERE grant_id=? AND state!='revoked'",(now,grant_id)).rowcount==1


def quarantine_after_restore_in_transaction(conn):
    """Revoke inherited sessions/grants without touching Git or committing."""
    _need(conn.in_transaction,'terminal_restore_transaction_required')
    if not _ready(conn): return 0
    now=_clock(conn,revoke=True)
    grants=conn.execute("UPDATE terminal_grants SET state='revoked',revoked_at=? WHERE state!='revoked'",(now,)).rowcount
    sessions=conn.execute("UPDATE terminal_sessions SET state='revoked',revoked_at=? WHERE state='open'",(now,)).rowcount
    return grants+sessions
