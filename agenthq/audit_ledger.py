"""Scoped, append-only mutation evidence for trusted HQ callers.

A hash chain detects accidental/tail edits relative to an independently kept
anchor. It is not a signature, remote authentication or tamper-proof storage.
An attacker controlling the entire DB can rewrite any unanchored history.
"""
from contextlib import contextmanager
import hashlib
import json
import re
import time

from . import project_picker

SCHEMA = 'agenthq.audit-ledger/v1'
MAX_SEQ = 2**63 - 1
MAX_TIMESTAMP = 4102444800
MAX_PAGE = 500
ROLES = frozenset(('owner', 'admin', 'operator', 'reviewer', 'worker', 'member', 'viewer', 'system'))
OUTCOMES = frozenset(('committed', 'denied', 'failed'))
# Expand only in reviewed code. No user-provided action descriptions, payload,
# arbitrary tags, transcript, file path, URL, or credentials in the event.
ACTIONS = {
    'organization': ('create', 'update', 'delete'),
    'project': ('create', 'update', 'delete', 'import', 'rebind', 'archive', 'restore'),
    'board_task': ('create', 'update', 'delete', 'move', 'archive', 'restore'),
    'mission': ('create', 'update', 'delete', 'pin', 'archive', 'restore'),
    'mission_task': ('create', 'update', 'delete', 'claim', 'requeue', 'cancel', 'verify'),
    'attempt': ('claim', 'start', 'finish', 'cancel', 'expire', 'checkpoint', 'verify', 'accept'),
    'job': ('enqueue', 'claim', 'dispatch', 'cancel', 'settle', 'expire', 'recover', 'retry'),
    'worker': ('register', 'enable', 'disable', 'revoke', 'update'),
    'policy': ('create', 'update', 'delete', 'approve', 'revoke'),
    'budget': ('configure', 'reserve', 'start', 'cancel', 'settle', 'expire'),
    'receipt': ('attach', 'verify'),
    'session': ('start', 'end', 'archive', 'restore', 'revoke'),
    'snapshot': ('create', 'materialize', 'verify', 'archive'),
    'runtime_manifest': ('approve', 'consume', 'revoke', 'cancel'),
    'review': ('create', 'decide', 'attach', 'revoke'),
    'workspace': ('create', 'update', 'delete', 'archive', 'restore'),
    'membership': ('invite', 'add', 'update', 'remove', 'revoke'),
    'backup': ('create', 'restore', 'verify', 'archive'),
    'settings': ('update', 'reset'),
    'service': ('configure', 'start', 'stop', 'restart'),
    'schedule': ('create', 'update', 'enable', 'disable', 'delete'),
    'registry': ('add', 'update', 'remove', 'enable', 'disable'),
    'artifact': ('attach', 'verify', 'archive'),
    'integration': ('configure', 'enable', 'disable', 'revoke'),
    'audit': ('archive', 'anchor', 'verify'),
}
PROJECT_REQUIRED = frozenset(('project','board_task','mission','mission_task','attempt','job','receipt',
                              'snapshot','runtime_manifest','review','artifact','schedule'))
SCOPE_FIELDS = {'org_id', 'project_id', 'scope_token'}
EVENT_FIELDS = {'event_id', 'actor_id', 'actor_role', 'action', 'target_kind', 'target_id', 'outcome'}
ANCHOR_FIELDS = {'schema', 'scope', 'stream_id', 'head_seq', 'head_hash'}
PAGE_FIELDS = {'schema', 'anchor', 'after_seq', 'events', 'next_after_seq', 'complete'}
RECORD_FIELDS = {'seq', 'previous_hash', 'event_hash', 'occurred_at', 'event'}


class AuditDenied(ValueError):
    pass


def need(ok, message):
    if not ok:
        raise AuditDenied(message)


def _int(value, low, high):
    return type(value) is int and low <= value <= high


def _hex(value, size=64):
    return isinstance(value, str) and re.fullmatch(r'[0-9a-f]{%d}' % size, value) is not None


def _opaque(value):
    return isinstance(value, str) and re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,95}', value) is not None


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True)


def _hash(value):
    return hashlib.sha256(_canonical(value).encode('ascii')).hexdigest()


def _timestamp(value):
    if value is None:
        value = int(time.time())
    need(_int(value, 0, MAX_TIMESTAMP), 'expected bounded UTC timestamp')
    return value


def _scope(scope):
    need(type(scope) is dict and set(scope) == SCOPE_FIELDS and _opaque(scope['org_id']), 'invalid scoped audit identity')
    project, token = scope['project_id'], scope['scope_token']
    need((project is None and token is None) or (_int(project, 1, MAX_SEQ) and _hex(token, 32)),
         'exact project registration or explicit organization scope required')
    need(token is None or token not in scope['org_id'], 'raw project token is not an audit identifier')
    # Store only a domain-separated digest of the project incarnation token.
    normalized = {'org_id':scope['org_id'],'project_id':project,
                  'project_token_digest':None if token is None else _hash([SCHEMA,'project-token',token])}
    return normalized


def _stream_id(scope):
    return _hash([SCHEMA,'stream',scope])


def _genesis(stream):
    return _hash([SCHEMA,'genesis',stream])


def _event(event, normalized):
    need(type(event) is dict and set(event) == EVENT_FIELDS, 'unsupported audit event fields')
    need(_hex(event['event_id'], 32) or _hex(event['event_id']), 'event id must be opaque 32/64 lowercase hex')
    need(_opaque(event['actor_id']) and isinstance(event['actor_role'], str) and event['actor_role'] in ROLES,
         'opaque actor id and declared role required')
    kind = event['target_kind']
    need(isinstance(kind,str) and kind in ACTIONS and isinstance(event['action'],str) and
         event['action'] in {kind + '.' + op for op in ACTIONS[kind]}, 'unrecognized typed audit action/target')
    need(_int(event['target_id'],1,MAX_SEQ) or _opaque(event['target_id']), 'opaque target id required')
    need(isinstance(event['outcome'],str) and event['outcome'] in OUTCOMES, 'unrecognized outcome')
    if kind in PROJECT_REQUIRED:
        need(normalized['project_id'] is not None, 'project mutation needs exact project stream')
    if kind == 'project':
        need(normalized['project_id'] is not None and type(event['target_id']) is int and
             event['target_id'] == normalized['project_id'], 'project target outside exact audit stream')
    if kind == 'organization':
        need(normalized['project_id'] is None and event['target_id'] == normalized['org_id'],
             'organization target outside exact audit stream')
    # This records only identity, not proof of actor authorization; caller must
    # enforce actual target/role permissions on the same mutation transaction.
    return dict(event)


def _record_hash(stream, seq, previous, occurred_at, event):
    return _hash([SCHEMA,'event',stream,seq,previous,occurred_at,event])


@contextmanager
def _write(conn):
    need(not conn.in_transaction, 'use caller-owned *_in_transaction API')
    conn.execute('BEGIN IMMEDIATE')
    try:
        yield
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


@contextmanager
def _snapshot(conn):
    own = not conn.in_transaction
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


_DDL = (
    '''CREATE TABLE IF NOT EXISTS audit_ledger_project_bindings(
       token_digest TEXT PRIMARY KEY, project_id INTEGER NOT NULL, org_id TEXT NOT NULL) WITHOUT ROWID''',
    '''CREATE TABLE IF NOT EXISTS audit_ledger_streams(
       stream_id TEXT PRIMARY KEY, scope_json TEXT NOT NULL, head_seq INTEGER NOT NULL,
       head_hash TEXT NOT NULL) WITHOUT ROWID''',
    '''CREATE TABLE IF NOT EXISTS audit_ledger_events(
       stream_id TEXT NOT NULL REFERENCES audit_ledger_streams(stream_id), seq INTEGER NOT NULL,
       event_id TEXT UNIQUE NOT NULL, occurred_at INTEGER NOT NULL, event_json TEXT NOT NULL,
       previous_hash TEXT NOT NULL, event_hash TEXT NOT NULL, PRIMARY KEY(stream_id,seq)) WITHOUT ROWID''',
    '''CREATE TRIGGER IF NOT EXISTS audit_ledger_events_no_replace BEFORE INSERT ON audit_ledger_events
       WHEN EXISTS(SELECT 1 FROM audit_ledger_events WHERE event_id=NEW.event_id OR (stream_id=NEW.stream_id AND seq=NEW.seq))
       BEGIN SELECT RAISE(ABORT,'audit events cannot be replaced'); END''',
    '''CREATE TRIGGER IF NOT EXISTS audit_ledger_stream_no_replace BEFORE INSERT ON audit_ledger_streams
       WHEN EXISTS(SELECT 1 FROM audit_ledger_streams WHERE stream_id=NEW.stream_id)
       BEGIN SELECT RAISE(ABORT,'audit streams cannot be replaced'); END''',
    '''CREATE TRIGGER IF NOT EXISTS audit_ledger_binding_no_replace BEFORE INSERT ON audit_ledger_project_bindings
       WHEN EXISTS(SELECT 1 FROM audit_ledger_project_bindings WHERE token_digest=NEW.token_digest)
       BEGIN SELECT RAISE(ABORT,'audit bindings cannot be replaced'); END''',
    '''CREATE TRIGGER IF NOT EXISTS audit_ledger_head_forward BEFORE UPDATE OF head_seq,head_hash ON audit_ledger_streams
       WHEN NEW.head_seq != OLD.head_seq + 1 OR NOT EXISTS(SELECT 1 FROM audit_ledger_events WHERE stream_id=OLD.stream_id
            AND seq=NEW.head_seq AND event_hash=NEW.head_hash AND previous_hash=OLD.head_hash)
       BEGIN SELECT RAISE(ABORT,'audit head must advance to next event'); END''',
    '''CREATE TRIGGER IF NOT EXISTS audit_ledger_events_no_update BEFORE UPDATE ON audit_ledger_events
       BEGIN SELECT RAISE(ABORT,'audit events are append-only'); END''',
    '''CREATE TRIGGER IF NOT EXISTS audit_ledger_events_no_delete BEFORE DELETE ON audit_ledger_events
       BEGIN SELECT RAISE(ABORT,'audit events are append-only'); END''',
    '''CREATE TRIGGER IF NOT EXISTS audit_ledger_stream_no_delete BEFORE DELETE ON audit_ledger_streams
       BEGIN SELECT RAISE(ABORT,'audit streams are retained'); END''',
    '''CREATE TRIGGER IF NOT EXISTS audit_ledger_stream_scope_fixed BEFORE UPDATE OF stream_id,scope_json ON audit_ledger_streams
       BEGIN SELECT RAISE(ABORT,'audit scope is immutable'); END''',
    '''CREATE TRIGGER IF NOT EXISTS audit_ledger_binding_no_delete BEFORE DELETE ON audit_ledger_project_bindings
       BEGIN SELECT RAISE(ABORT,'audit scope bindings are retained'); END''',
    '''CREATE TRIGGER IF NOT EXISTS audit_ledger_binding_no_update BEFORE UPDATE ON audit_ledger_project_bindings
       BEGIN SELECT RAISE(ABORT,'audit scope bindings are immutable'); END''',
)
_TABLES = frozenset(('audit_ledger_project_bindings','audit_ledger_streams','audit_ledger_events'))


def _exists(conn):
    found = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name IN "
                                       "('audit_ledger_project_bindings','audit_ledger_streams','audit_ledger_events')")}
    need(not found or found == _TABLES, 'audit storage is incomplete')
    return bool(found)


def initialize_in_transaction(conn):
    need(conn.in_transaction, 'caller must hold write transaction')
    _exists(conn)  # partial schema must not be silently reconstructed
    for ddl in _DDL:
        conn.execute(ddl)


def initialize(conn):
    with _write(conn):
        initialize_in_transaction(conn)


def _bound(conn, supplied, normalized, *, live, create=False):
    pid, token_digest = normalized['project_id'], normalized['project_token_digest']
    if pid is None:
        return
    if live:
        project_picker.require_scope(conn,pid,supplied['scope_token'])
    row = None
    if _exists(conn):
        row = conn.execute('SELECT project_id,org_id FROM audit_ledger_project_bindings WHERE token_digest=?',
                           (token_digest,)).fetchone()
    if row:
        need(row['project_id']==pid and row['org_id']==normalized['org_id'],
             'project registration belongs to another audit namespace')
        return
    # Historical exports need the exact already recorded binding. A current
    # never-audited registration can be read as empty, without a write.
    if not live:
        project_picker.require_scope(conn,pid,supplied['scope_token'])
    if create:
        conn.execute('INSERT INTO audit_ledger_project_bindings VALUES(?,?,?)',
                     (token_digest,pid,normalized['org_id']))


def _head(conn, normalized):
    stream = _stream_id(normalized)
    empty = (0,_genesis(stream))
    if not _exists(conn):
        return empty
    row = conn.execute('SELECT * FROM audit_ledger_streams WHERE stream_id=?',(stream,)).fetchone()
    if row is None:
        need(not conn.execute('SELECT 1 FROM audit_ledger_events WHERE stream_id=? LIMIT 1',(stream,)).fetchone(),
             'audit events have no stream')
        return empty
    need(row['scope_json']==_canonical(normalized) and _int(row['head_seq'],0,MAX_SEQ) and _hex(row['head_hash']),
         'invalid audit stream head/scope')
    return row['head_seq'],row['head_hash']


def _row_record(row, normalized):
    try:
        event = json.loads(row['event_json'])
    except (ValueError,TypeError) as exc:
        raise AuditDenied('audit event JSON damaged') from exc
    event = _event(event,normalized)
    need(row['event_id']==event['event_id'] and row['event_json']==_canonical(event),
         'audit event canonical identity mismatch')
    return {'seq':row['seq'],'previous_hash':row['previous_hash'],'event_hash':row['event_hash'],
            'occurred_at':row['occurred_at'],'event':event}


def _check_record(record, normalized, sequence, previous):
    need(type(record) is dict and set(record)==RECORD_FIELDS and _int(record['seq'],1,MAX_SEQ) and
         record['seq']==sequence and record['previous_hash']==previous and _hex(record['event_hash']) and
         _int(record['occurred_at'],0,MAX_TIMESTAMP), 'audit chain sequence/previous hash/timestamp mismatch')
    event = _event(record['event'],normalized)
    expected = _record_hash(_stream_id(normalized),sequence,previous,record['occurred_at'],event)
    need(record['event_hash']==expected,'audit event hash mismatch')
    return expected


def _hash_at(conn, normalized, seq):
    stream=_stream_id(normalized)
    if seq==0:
        return _genesis(stream)
    if not _exists(conn):
        raise AuditDenied('audit anchor missing from storage')
    row=conn.execute('SELECT event_hash FROM audit_ledger_events WHERE stream_id=? AND seq=?',(stream,seq)).fetchone()
    need(row and _hex(row['event_hash']), 'audit anchor sequence missing')
    return row['event_hash']


def _tail(conn, normalized):
    head_seq, head_hash = _head(conn,normalized)
    row=conn.execute('SELECT * FROM audit_ledger_events WHERE stream_id=? ORDER BY seq DESC LIMIT 1',
                     (_stream_id(normalized),)).fetchone()
    if row is None:
        need(head_seq==0 and head_hash==_genesis(_stream_id(normalized)), 'audit head has no final event')
    else:
        need(row['seq']==head_seq and row['event_hash']==head_hash,'audit head does not match final event')
        _check_record(_row_record(row,normalized),normalized,head_seq,_hash_at(conn,normalized,head_seq-1))
    return head_seq,head_hash


def append_in_transaction(conn,scope,event,*,occurred_at=None):
    """Append with the authorized mutation in caller's same BEGIN IMMEDIATE.

    Caller's scope/actor/role and mutation outcome must come from trusted
    authorization and exact object fencing. Roll back on any mutation failure.
    The ledger does not authorize or execute the recorded action.
    """
    normalized = _scope(scope)
    event = _event(event,normalized)
    raw_token = scope['scope_token']
    need(raw_token is None or all(raw_token not in v for v in event.values() if isinstance(v,str)),
         'raw project token is not an audit identifier')
    timestamp = _timestamp(occurred_at)
    initialize_in_transaction(conn)
    _bound(conn,scope,normalized,live=True,create=True)
    stream = _stream_id(normalized)
    seq, previous = _tail(conn,normalized)
    existing = conn.execute('SELECT * FROM audit_ledger_events WHERE event_id=?',(event['event_id'],)).fetchone()
    if existing:
        need(existing['stream_id']==stream and existing['event_json']==_canonical(event) and
             (occurred_at is None or existing['occurred_at']==timestamp),'event id already bound to another mutation')
        record = _row_record(existing,normalized)
        _check_record(record,normalized,existing['seq'],_hash_at(conn,normalized,existing['seq']-1))
        return {'stream_id':stream,'seq':existing['seq'],'event_hash':existing['event_hash'],'replayed':True}
    need(seq<MAX_SEQ,'audit sequence exhausted')
    # Only the tail is checked on append; full verification scans the whole
    # chain, preferably against an independently retained external anchor.
    if not conn.execute('SELECT 1 FROM audit_ledger_streams WHERE stream_id=?',(stream,)).fetchone():
        conn.execute('INSERT INTO audit_ledger_streams VALUES(?,?,?,?)',
                     (stream,_canonical(normalized),seq,previous))
    next_seq=seq+1
    event_hash=_record_hash(stream,next_seq,previous,timestamp,event)
    conn.execute('INSERT INTO audit_ledger_events VALUES(?,?,?,?,?,?,?)',
                 (stream,next_seq,event['event_id'],timestamp,_canonical(event),previous,event_hash))
    changed=conn.execute('UPDATE audit_ledger_streams SET head_seq=?,head_hash=? WHERE stream_id=? AND head_seq=? AND head_hash=?',
                         (next_seq,event_hash,stream,seq,previous))
    need(changed.rowcount==1,'audit head changed concurrently')
    return {'stream_id':stream,'seq':next_seq,'event_hash':event_hash,'replayed':False}


def append(conn,scope,event,*,occurred_at=None):
    with _write(conn):
        return append_in_transaction(conn,scope,event,occurred_at=occurred_at)


def _anchor(normalized,seq,digest):
    return {'schema':SCHEMA,'scope':normalized,'stream_id':_stream_id(normalized),'head_seq':seq,'head_hash':digest}


def _validate_anchor(value,normalized=None):
    need(type(value) is dict and set(value)==ANCHOR_FIELDS and value['schema']==SCHEMA and
         type(value['scope']) is dict and set(value['scope'])=={'org_id','project_id','project_token_digest'},
         'invalid audit anchor schema')
    s=value['scope']
    need(_opaque(s['org_id']) and ((s['project_id'] is None and s['project_token_digest'] is None) or
         (_int(s['project_id'],1,MAX_SEQ) and _hex(s['project_token_digest']))) and
         (normalized is None or s==normalized) and value['stream_id']==_stream_id(s) and
         _int(value['head_seq'],0,MAX_SEQ) and _hex(value['head_hash']), 'audit anchor scope or head mismatch')
    if value['head_seq']==0:
        need(value['head_hash']==_genesis(value['stream_id']), 'invalid empty audit anchor')
    return value


def _full_verify(conn,normalized,trusted_anchor):
    head_seq, head_hash = _head(conn,normalized)
    if trusted_anchor is not None:
        _validate_anchor(trusted_anchor,normalized)
        need(trusted_anchor['head_seq']<=head_seq,'audit history truncated before trusted anchor')
    previous=_genesis(_stream_id(normalized))
    seq=0
    checked_anchor=trusted_anchor is None or trusted_anchor['head_seq']==0
    seen=set()
    if _exists(conn):
        cursor=conn.execute('SELECT * FROM audit_ledger_events WHERE stream_id=? ORDER BY seq',(_stream_id(normalized),))
        for row in cursor:
            seq+=1
            record=_row_record(row,normalized)
            previous=_check_record(record,normalized,seq,previous)
            need(record['event']['event_id'] not in seen,'duplicate audit id in chain')
            seen.add(record['event']['event_id'])
            if trusted_anchor is not None and seq==trusted_anchor['head_seq']:
                need(previous==trusted_anchor['head_hash'],'audit history does not match trusted anchor')
                checked_anchor=True
    need(checked_anchor and seq==head_seq and previous==head_hash,'audit final head or trusted anchor mismatch')
    return {'valid':True,'anchor':_anchor(normalized,seq,previous),
            'externally_anchored_through':None if trusted_anchor is None else trusted_anchor['head_seq'],
            'unanchored_suffix':None if trusted_anchor is None else seq-trusted_anchor['head_seq'],
            'tamper_proof':False}


def verify(conn,scope,*,trusted_anchor=None):
    """Verify complete local history against independently retained anchor."""
    normalized=_scope(scope)
    with _snapshot(conn):
        _bound(conn,scope,normalized,live=False)
        return _full_verify(conn,normalized,trusted_anchor)


def anchor(conn,scope):
    """Return verified current head; caller must retain it OUTSIDE this DB."""
    return verify(conn,scope)['anchor']


def export_page(conn,scope,*,after_seq=0,limit=100,anchor=None):
    """Read exact stable prefix. Use first returned anchor for all next pages."""
    normalized=_scope(scope)
    need(_int(after_seq,0,MAX_SEQ) and _int(limit,1,MAX_PAGE),'invalid bounded audit pagination')
    with _snapshot(conn):
        _bound(conn,scope,normalized,live=False)
        current_seq,_=_head(conn,normalized)
        selected=_full_verify(conn,normalized,None)['anchor'] if anchor is None else _validate_anchor(anchor,normalized)
        need(after_seq<=selected['head_seq']<=current_seq and
             _hash_at(conn,normalized,selected['head_seq'])==selected['head_hash'],'audit export anchor absent or changed')
        previous=_hash_at(conn,normalized,after_seq)
        seq=after_seq
        records=[]
        if _exists(conn):
            stream=_stream_id(normalized)
            for row in conn.execute('SELECT * FROM audit_ledger_events WHERE stream_id=? AND seq>? AND seq<=? ORDER BY seq LIMIT ?',
                                    (stream,after_seq,selected['head_seq'],limit)):
                seq+=1
                record=_row_record(row,normalized)
                previous=_check_record(record,normalized,seq,previous)
                records.append(record)
        need(seq==min(after_seq+limit,selected['head_seq']),'audit export missing sequence')
        if seq==selected['head_seq']:
            need(previous==selected['head_hash'],'audit export head changed')
        return {'schema':SCHEMA,'anchor':selected,'after_seq':after_seq,'events':records,
                'next_after_seq':seq,'complete':seq==selected['head_seq']}


def verify_export(pages,trusted_anchor):
    """Offline streaming verification of a complete prefix, starting at genesis.

    The expected anchor MUST be obtained through an independent trusted channel;
    accepting an untrusted export's own anchor proves internal consistency only.
    """
    selected=_validate_anchor(trusted_anchor)
    normalized=selected['scope']
    previous=_genesis(selected['stream_id'])
    seq=0
    completed=False
    seen=set()
    for page in pages:
        need(not completed and type(page) is dict and set(page)==PAGE_FIELDS and page['schema']==SCHEMA and
             _validate_anchor(page['anchor'],normalized)==selected and _int(page['after_seq'],0,MAX_SEQ) and
             page['after_seq']==seq and type(page['events']) is list and len(page['events'])<=MAX_PAGE,
             'unexpected audit export page/anchor/order')
        for record in page['events']:
            seq+=1
            previous=_check_record(record,normalized,seq,previous)
            eid=record['event']['event_id']
            need(eid not in seen,'duplicate audit id in export')
            seen.add(eid)
        need(_int(page['next_after_seq'],0,MAX_SEQ) and page['next_after_seq']==seq and seq<=selected['head_seq'] and
             type(page['complete']) is bool and page['complete']==(seq==selected['head_seq']) and
             (bool(page['events']) or page['complete']), 'invalid audit export cursor/completion')
        completed=page['complete']
    need((completed or selected['head_seq']==0) and seq==selected['head_seq'] and previous==selected['head_hash'],
         'audit export truncated or hash does not match trusted anchor')
    return {'valid':True,'events':seq,'anchor':selected,'tamper_proof':False}


def retention_plan(conn,scope,*,before):
    """Identify a contiguous older prefix and its independently verifiable anchor.

    Never deletes chain data. Retention uses explicit export/archive, no local
    destructive compaction or mutation replay. Timestamps may regress, so old
    rows past the first newer row cannot be selected as a contiguous prefix.
    """
    need(_int(before,0,MAX_TIMESTAMP),'invalid retention cutoff')
    normalized=_scope(scope)
    with _snapshot(conn):
        _bound(conn,scope,normalized,live=False)
        verified=_full_verify(conn,normalized,None)
        seq,previous=0,_genesis(_stream_id(normalized))
        if _exists(conn):
            for row in conn.execute('SELECT seq,occurred_at,event_hash FROM audit_ledger_events WHERE stream_id=? ORDER BY seq',
                                    (_stream_id(normalized),)):
                if row['occurred_at']>=before:
                    break
                seq,previous=row['seq'],row['event_hash']
        return {'cutoff':before,'archive_anchor':_anchor(normalized,seq,previous),'eligible_prefix_events':seq,
                'current_head':verified['anchor'],'pruned':False,'requires_external_retention':True}
