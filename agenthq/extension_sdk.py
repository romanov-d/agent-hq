"""Versioned declarative extension SDK. Review and validation only, never execute.

This is the initial local metadata contract, not an installer, plugin loader,
provider gateway, publisher-authentication service, or OS sandbox. Bundle bytes
are hashed through a bounded descriptor-relative read; no source is imported,
evaluated, fetched or returned as a tool result. All effects remain blocked.
"""
import copy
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
from urllib.parse import urlsplit

from agenthq import audit_ledger, project_picker, runtime_manifest

SCHEMA = 'agenthq.extension/v1'
SDK_VERSION = '1.0.0'
MARKER = 'extension-sdk/1'
TABLES = frozenset(('extension_sdk_reviews','extension_sdk_versions'))
MAX_JSON = 65536
MAX_FILES = 64
MAX_FILE_BYTES = 4 * 1024 * 1024
MAX_TOTAL_BYTES = 16 * 1024 * 1024
MAX_TOOLS = 16
MAX_COMPONENTS = 12
MAX_PATH = 384
LICENSES = frozenset(('MIT','Apache-2.0','BSD-2-Clause','BSD-3-Clause','ISC','MPL-2.0',
                      'GPL-3.0-only','GPL-3.0-or-later','LGPL-3.0-only','LGPL-3.0-or-later','Unlicense','CC0-1.0'))
CAPABILITIES = frozenset(('metadata:read','artifact:read','snapshot:read','workflow:inspect'))
_SLUG = re.compile(r'[a-z][a-z0-9-]{0,31}\Z')
_HEX = re.compile(r'[0-9a-f]{64}\Z')
_OID = re.compile(r'(?:[0-9a-f]{40}|[0-9a-f]{64})\Z')
_SCOPE = re.compile(r'[0-9a-f]{32}\Z')
_VERSION = re.compile(r'(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})\Z')
_PART = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z')
_RESERVED = re.compile(r'(?:con|prn|aux|nul|com[1-9]|lpt[1-9])\Z',re.I)
_SENSITIVE = re.compile(r'(?:^|[._-])(?:credentials?|secrets?|tokens?|passwords?)(?:[._-]|$)',re.I)
_DENIED_SUFFIXES = ('.pem','.key','.pfx','.p12','.jks','.keystore','.db','.sqlite','.sqlite3','.zip','.tar','.tgz','.gz','.7z','.rar')
_DENIED_PARTS = frozenset(('node_modules','__pycache__','id_rsa','id_ed25519','auth.json','credentials.json'))


class ExtensionError(ValueError):
    """Fixed reason code, never source, paths or untrusted manifest text."""


def _need(value, reason):
    if not value:
        raise ExtensionError(reason)


def _fields(value, fields):
    _need(type(value) is dict and set(value) == set(fields.split()), 'invalid_fields')
    return value


def _int(value, low=0, high=2**63-1):
    _need(type(value) is int and low <= value <= high, 'invalid_number')
    return value


def _match(value, pattern, reason):
    _need(type(value) is str and pattern.fullmatch(value), reason)
    return value


def _sha(value):
    return _match(value,_HEX,'invalid_digest')


def _slug(value):
    return _match(value,_SLUG,'invalid_identifier')


def _version(value):
    _match(value,_VERSION,'invalid_version')
    return tuple(int(part) for part in value.split('.'))


def _hash(raw):
    return hashlib.sha256(raw).hexdigest()


def canonical(value):
    try:
        data=json.dumps(value,ensure_ascii=True,sort_keys=True,separators=(',',':'),allow_nan=False).encode('ascii')
    except (TypeError,ValueError,UnicodeError,RecursionError,OverflowError) as exc:
        raise ExtensionError('invalid_json') from exc
    _need(len(data)<=MAX_JSON,'manifest_too_large')
    return data


def load(raw):
    """SDK ingress is strict bounded JSON, duplicate keys and floats unsupported."""
    _need(type(raw) is bytes and 0<len(raw)<=MAX_JSON,'invalid_json_size')
    def pairs(items):
        data=dict(items)
        _need(len(data)==len(items),'duplicate_field')
        return data
    def reject(_value):
        raise ExtensionError('invalid_json_number')
    try:
        return json.loads(raw.decode('utf-8'),object_pairs_hook=pairs,parse_float=reject,parse_constant=reject)
    except ExtensionError:
        raise
    except (ValueError,TypeError,UnicodeError,RecursionError,OverflowError) as exc:
        raise ExtensionError('invalid_json') from exc


def _source_url(value):
    # Declared provenance only. No DNS, HTTP or repository access follows from this field.
    if value is None:return None
    _need(type(value) is str and len(value)<=512 and re.fullmatch(r'https://[a-z0-9.-]+(?:/[A-Za-z0-9._~-]+)+',value)
          and not any(p in ('.','..') for p in urlsplit(value).path.split('/')), 'invalid_source_url')
    u=urlsplit(value)
    _need(u.scheme=='https' and u.hostname and not u.username and not u.password and not u.query and not u.fragment
          and u.netloc==u.hostname and '.' in u.hostname and all(x and re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?',x)
              for x in u.hostname.split('.')), 'invalid_source_url')
    return value


def _parts(value):
    _need(type(value) is str and 0<len(value)<=MAX_PATH,'invalid_bundle_path')
    parts=value.split('/')
    _need(1<=len(parts)<=MAX_COMPONENTS,'invalid_bundle_path')
    for part in parts:
        low=part.lower()
        _need(_PART.fullmatch(part) and not part.endswith('.') and not _RESERVED.fullmatch(part.split('.')[0])
              and low not in _DENIED_PARTS and not low.endswith(_DENIED_SUFFIXES) and not _SENSITIVE.search(low),
              'invalid_bundle_path')
    return tuple(parts)


def _inventory(files):
    _need(type(files) is list and 1<=len(files)<=MAX_FILES,'invalid_inventory')
    seen=set()
    for item in files:
        _fields(item,'path bytes sha256');path=_parts(item['path']);_sha(item['sha256']);_int(item['bytes'],0,MAX_FILE_BYTES)
        _need(path not in seen,'duplicate_bundle_path');seen.add(path)
    _need([f['path'] for f in files]==sorted(f['path'] for f in files),'inventory_not_sorted')
    return files


def inventory_digest(files, group):
    """Canonical domain-separated source/artifact inventory digest (content pins)."""
    _need(group in ('source','artifacts'),'invalid_inventory_group')
    return _hash(b'agenthq.extension/inventory/v1\0'+group.encode('ascii')+b'\0'+canonical(_inventory(files)))


def _tree(files):
    aliases,leaves={},set()
    for item in files:
        parts=_parts(item['path'])
        _need(parts not in leaves,'duplicate_bundle_path');leaves.add(parts)
        for i in range(1,len(parts)+1):
            prefix=parts[:i]; key=tuple(p.casefold() for p in prefix)
            _need(aliases.setdefault(key,prefix)==prefix,'ambiguous_bundle_path')
    for p in leaves:
        _need(not any(p[:i] in leaves for i in range(1,len(p))),'bundle_file_directory_collision')
    root={}
    for f in files:
        parts=_parts(f['path']);node=root
        for part in parts[:-1]:node=node.setdefault(part,{})
        node[parts[-1]]=f
    return root


def _object(properties):
    return {'type':'object','properties':properties,'required':sorted(properties),'additionalProperties':False}


def _enum(values):return {'type':'string','enum':list(values)}
def _format(name):return {'type':'string','format':name}
def _integer_schema(high=2**53-1):return {'type':'integer','minimum':0,'maximum':high}


# Closed native *metadata* operation signatures. Adding a host operation requires
# SDK code review and independent runtime proof, not an extension-declared shell
# command or a permissive JSON Schema. Do not treat this as an execution table.
_CONTRACTS={
    'project.counts':dict(permissions=['metadata:read'],
        input_schema=_object({'section':_enum(('tasks','missions','attempts'))}),
        output_schema=_object({'count':_integer_schema()})),
    'artifact.inspect':dict(permissions=['artifact:read'],
        input_schema=_object({'sha256':_format('sha256')}),
        output_schema=_object({'sha256':_format('sha256'),'bytes':_integer_schema(MAX_FILE_BYTES)})),
    'snapshot.describe':dict(permissions=['snapshot:read'],
        input_schema=_object({'commit_sha':_format('git-oid')}),
        output_schema=_object({'manifest_sha256':_format('sha256'),'files':_integer_schema(1024)})),
    'workflow.inspect':dict(permissions=['workflow:inspect'],
        input_schema=_object({'workflow_sha256':_format('sha256')}),
        output_schema=_object({'valid':{'type':'boolean'}})),
}


def tool_contracts():
    """Return a defensive copy; metadata only, no callable handler."""
    return copy.deepcopy(_CONTRACTS)


def _permissions(values):
    _need(type(values) is list and 1<=len(values)<=len(CAPABILITIES) and
          all(type(v) is str and v in CAPABILITIES for v in values) and
          values==sorted(set(values)),'invalid_permissions')
    return values


def _tool(tool):
    _fields(tool,'name operation permissions input_schema output_schema')
    _slug(tool['name']);operation=tool['operation']
    _need(type(operation) is str and operation in _CONTRACTS,'unsupported_operation')
    declared=_permissions(tool['permissions']);expected=_CONTRACTS[operation]
    _need(declared==sorted(expected['permissions']),'capability_mismatch')
    # Exact canonical comparison rejects bool/int coercion, extra JSON keywords,
    # arbitrary regular expressions, unknown schema formats and permissive types.
    _need(canonical(tool['input_schema'])==canonical(expected['input_schema']) and
          canonical(tool['output_schema'])==canonical(expected['output_schema']),'tool_signature_mismatch')
    return tool


def validate_manifest(manifest):
    """Parse strict schema and compatibility; no files, DB or runtime opened."""
    if type(manifest) is bytes:manifest=load(manifest)
    _fields(manifest,'schema publisher name id version license provenance compatibility source artifacts permissions tools')
    _need(manifest['schema']==SCHEMA,'unsupported_schema')
    publisher,name=_slug(manifest['publisher']),_slug(manifest['name'])
    _need(publisher!='agenthq' and manifest['id']==publisher+'/'+name,'invalid_extension_id')
    _version(manifest['version'])
    _need(type(manifest['license']) is str and manifest['license'] in LICENSES,'unsupported_license')
    provenance=_fields(manifest['provenance'],'source_url revision')
    _source_url(provenance['source_url']);_match(provenance['revision'],_OID,'invalid_source_revision')
    compat=_fields(manifest['compatibility'],'min_sdk max_sdk')
    low,high,current=_version(compat['min_sdk']),_version(compat['max_sdk']),_version(SDK_VERSION)
    _need(low<=current<=high and low[0]==high[0]==current[0],'incompatible_sdk')
    all_files=[]
    for group in ('source','artifacts'):
        item=_fields(manifest[group],'files sha256');files=_inventory(item['files'])
        _need(hmac.compare_digest(_sha(item['sha256']),inventory_digest(files,group)),'inventory_digest_mismatch')
        all_files+=files
    _need(len(all_files)<=MAX_FILES and sum(f['bytes'] for f in all_files)<=MAX_TOTAL_BYTES,'bundle_limit')
    _tree(all_files)
    permissions=_permissions(manifest['permissions'])
    _need(type(manifest['tools']) is list and 1<=len(manifest['tools'])<=MAX_TOOLS,'invalid_tools')
    tools=[_tool(t) for t in manifest['tools']]
    names=[t['name'] for t in tools]
    _need(names==sorted(set(names)),'duplicate_or_unsorted_tools')
    _need(permissions==sorted({p for tool in tools for p in tool['permissions']}),'capability_mismatch')
    canonical(manifest)
    return copy.deepcopy(manifest)


def manifest_digest(manifest):
    return _hash(b'agenthq.extension/manifest/v1\0'+canonical(validate_manifest(manifest)))


def _identity(st):
    return (st.st_dev,st.st_ino,st.st_mode,st.st_nlink,st.st_size,st.st_mtime_ns,st.st_ctime_ns)


def _dir_identity(st):
    return (st.st_dev,st.st_ino,st.st_mode,st.st_mtime_ns,st.st_ctime_ns)


def _directory(st):
    _need(stat.S_ISDIR(st.st_mode) and st.st_uid==os.getuid() and st.st_mode & 0o022 == 0,'unsafe_bundle_directory')


def _file(st):
    _need(stat.S_ISREG(st.st_mode) and st.st_nlink==1 and st.st_uid==os.getuid() and st.st_mode & 0o022 == 0,
          'unsafe_bundle_file')


def _verify_file(fd,name,expected,initial):
    _file(initial)
    _need(initial.st_size==expected['bytes'],'bundle_size_mismatch')
    file_fd=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd)
    with os.fdopen(file_fd,'rb') as handle:
        actual=os.fstat(handle.fileno());_file(actual)
        _need(_identity(initial)==_identity(actual),'bundle_file_changed')
        digest=hashlib.sha256();count=0
        while True:
            raw=handle.read(65536)
            if not raw:break
            count+=len(raw);_need(count<=expected['bytes'],'bundle_size_mismatch');digest.update(raw)
        _need(count==expected['bytes'] and hmac.compare_digest(digest.hexdigest(),expected['sha256']),
              'bundle_digest_mismatch')
        _need(_identity(os.fstat(handle.fileno()))==_identity(actual) and
              _identity(os.stat(name,dir_fd=fd,follow_symlinks=False))==_identity(actual),'bundle_file_changed')


def _verify_dir(fd,tree):
    initial=os.fstat(fd);_directory(initial)
    found=set();observations={}
    # Never walk/read an undisclosed entry. Stop at the first mismatch rather
    # than allocating the entire inventory of a huge untrusted directory.
    with os.scandir(fd) as entries:
        for entry in entries:
            name=entry.name
            _need(name in tree and name not in found,'unexpected_bundle_entry');found.add(name)
            expected=tree[name]
            item=os.stat(name,dir_fd=fd,follow_symlinks=False)
            if 'path' in expected and 'bytes' in expected and 'sha256' in expected and type(expected['path']) is str:
                _verify_file(fd,name,expected,item)
                observations[name]=('file',_identity(item),None)
            else:
                _directory(item)
                child=os.open(name,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd)
                try:
                    _need(_dir_identity(os.fstat(child))==_dir_identity(item),'bundle_directory_changed')
                    children=_verify_dir(child,expected)
                    observations[name]=('dir',_dir_identity(item),children)
                    _need(_dir_identity(os.stat(name,dir_fd=fd,follow_symlinks=False))==_dir_identity(item),'bundle_directory_changed')
                finally:os.close(child)
    _need(found==set(tree),'missing_bundle_entry')
    _need(_dir_identity(os.fstat(fd))==_dir_identity(initial),'bundle_directory_changed')
    return observations


def _recheck_dir(fd,observations):
    # Catch ordinary source edits during later artifact hashing without
    # pretending a local directory is an atomic snapshot or OS sandbox.
    prior=_dir_identity(os.fstat(fd))
    for name,(kind,identity,children) in observations.items():
        st=os.stat(name,dir_fd=fd,follow_symlinks=False)
        if kind=='file':
            _file(st);_need(_identity(st)==identity,'bundle_file_changed')
        else:
            _directory(st);_need(_dir_identity(st)==identity,'bundle_directory_changed')
            child=os.open(name,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd)
            try:
                _need(_dir_identity(os.fstat(child))==identity,'bundle_directory_changed')
                _recheck_dir(child,children)
                _need(_dir_identity(os.stat(name,dir_fd=fd,follow_symlinks=False))==identity,'bundle_directory_changed')
            finally:os.close(child)
    _need(_dir_identity(os.fstat(fd))==prior,'bundle_directory_changed')


def inspect_bundle(manifest,bundle):
    """Verify exact declared regular bytes, no undisclosed paths or symlinks.

    This is trusted local POSIX filesystem inspection, not an adversarial host
    sandbox. Source revision, publisher and license are declared provenance.
    """
    manifest=validate_manifest(manifest)
    _need(os.name=='posix' and all(hasattr(os,k) for k in ('O_NOFOLLOW','O_DIRECTORY','O_NONBLOCK')),
          'local_bundle_inspection_unavailable')
    try:
        root=Path(bundle)
        _need(root.is_absolute() and root.resolve(strict=True)==root and root.parent!=root,'invalid_bundle_root')
        initial=root.lstat();_directory(initial)
        fd=os.open(str(root),os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            _need(_dir_identity(os.fstat(fd))==_dir_identity(initial),'bundle_directory_changed')
            files=manifest['source']['files']+manifest['artifacts']['files']
            observed=_verify_dir(fd,_tree(files))
            _recheck_dir(fd,observed)
            _need(_dir_identity(root.lstat())==_dir_identity(initial),'bundle_directory_changed')
        finally:os.close(fd)
    except ExtensionError:raise
    except (OSError,ValueError,RuntimeError,TypeError) as exc:
        raise ExtensionError('bundle_inspection_failed') from exc
    signatures=[{'name':t['name'],'operation':t['operation'],'permissions':t['permissions'],
                 'signature_digest':_hash(b'agenthq.extension/tool/v1\0'+canonical(t))} for t in manifest['tools']]
    return dict(schema=SCHEMA,extension_id=manifest['id'],version=manifest['version'],sdk_version=SDK_VERSION,
                manifest_digest=manifest_digest(manifest),source_digest=manifest['source']['sha256'],
                artifact_digest=manifest['artifacts']['sha256'],
                bundle_identity=_hash(b'agenthq.extension/bundle-identity/v1\0'+canonical([str(root),initial.st_dev,initial.st_ino])),
                bundle_digest=_hash(b'agenthq.extension/bundle/v1\0'+canonical([manifest['source']['sha256'],manifest['artifacts']['sha256']])),
                permissions=manifest['permissions'],tools=signatures,bytes_verified=sum(f['bytes'] for f in files),
                source_artifact_verified=True,publisher_authenticated=False,execution_authorized=False,
                runtime_state='blocked_unverified_runtime')


def _schema(value,schema):
    _need(type(value) is dict and set(value)==set(schema['required']),'tool_value_shape_mismatch')
    for key,prop in schema['properties'].items():
        item=value[key]
        if prop['type']=='integer':_int(item,prop['minimum'],prop['maximum'])
        elif prop['type']=='boolean':_need(type(item) is bool,'tool_value_type_mismatch')
        elif 'enum' in prop:_need(type(item) is str and item in prop['enum'],'tool_value_enum_mismatch')
        elif prop['format']=='sha256':_sha(item)
        elif prop['format']=='git-oid':_match(item,_OID,'invalid_commit')
        else:raise ExtensionError('unsupported_schema_format')
    canonical(value)


def validate_output(manifest,tool_name,value):
    """Candidate output shape only. Never marks it a genuine/verified result."""
    clean=validate_manifest(manifest);tool=_find(clean,tool_name)
    if type(value) is bytes:value=load(value)
    _schema(value,tool['output_schema'])
    return {'output_shape_valid':True,'executed':False,'verified_result':False}


def _find(manifest,tool_name):
    _slug(tool_name)
    tool=next((x for x in manifest['tools'] if x['name']==tool_name),None)
    _need(tool is not None,'unknown_tool')
    return tool


def _ready(conn):
    row=conn.execute('SELECT value FROM meta WHERE key=?',(MARKER,)).fetchone()
    tables={r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name IN ('extension_sdk_reviews','extension_sdk_versions')")}
    _need((row is None and not tables) or (row is not None and row[0]=='1' and tables==TABLES),'extension_store_invalid')
    return row is not None


@contextmanager
def _write(conn):
    _need(not conn.in_transaction,'unexpected_transaction')
    conn.execute('BEGIN IMMEDIATE')
    try:
        yield;conn.commit()
    except BaseException:
        conn.rollback();raise


def _migrate(conn):
    _need(conn.in_transaction,'transaction_required')
    if _ready(conn):return
    conn.execute('''CREATE TABLE extension_sdk_versions(project_id INTEGER NOT NULL,scope_digest TEXT NOT NULL,
        extension_id TEXT NOT NULL,version TEXT NOT NULL,manifest_digest TEXT NOT NULL,
        PRIMARY KEY(project_id,scope_digest,extension_id,version))''')
    conn.execute('''CREATE TABLE extension_sdk_reviews(project_id INTEGER NOT NULL,scope_digest TEXT NOT NULL,
        store_digest TEXT NOT NULL,extension_id TEXT NOT NULL,version TEXT NOT NULL,sdk_version TEXT NOT NULL,
        manifest_digest TEXT NOT NULL,source_digest TEXT NOT NULL,artifact_digest TEXT NOT NULL,bundle_digest TEXT NOT NULL,
        bundle_identity TEXT NOT NULL,tools_json TEXT NOT NULL,permissions_json TEXT NOT NULL,review_digest TEXT NOT NULL,
        revision INTEGER NOT NULL,state TEXT NOT NULL CHECK(state IN ('reviewed','revoked')),
        changed_at REAL NOT NULL, PRIMARY KEY(project_id,scope_digest,extension_id))''')
    conn.execute('INSERT INTO meta VALUES (?,?)',(MARKER,'1'))


def _scope(conn,pid,token):
    _int(pid,1);_match(token,_SCOPE,'invalid_scope')
    project_picker.require_scope(conn,pid,token)
    return _hash(token.encode('ascii')),runtime_manifest._store_identity(conn)


def _row(conn,pid,sh,ext):
    row=conn.execute('SELECT * FROM extension_sdk_reviews WHERE project_id=? AND scope_digest=? AND extension_id=?',
                        (pid,sh,ext)).fetchone() if _ready(conn) else None
    if row is not None:_stored_review(conn,row)
    return row


def _pin(conn,pid,sh,ext,version,digest):
    if not _ready(conn):return
    item=conn.execute('SELECT manifest_digest FROM extension_sdk_versions WHERE project_id=? AND scope_digest=? AND extension_id=? AND version=?',
                      (pid,sh,ext,version)).fetchone()
    _need(item is None or hmac.compare_digest(item[0],digest),'extension_version_equivocation')


def _review(conn,pid,scope_token,manifest,bundle,selected_tools):
    clean=validate_manifest(manifest);sh,store=_scope(conn,pid,scope_token)
    inspected=inspect_bundle(clean,bundle)
    _need(type(selected_tools) is list and 1<=len(selected_tools)<=MAX_TOOLS and
          all(type(name) is str and _SLUG.fullmatch(name) for name in selected_tools) and
          selected_tools==sorted(set(selected_tools)),'invalid_reviewed_tools')
    tools=[_find(clean,name) for name in selected_tools]
    permissions=sorted({p for tool in tools for p in tool['permissions']})
    row=_row(conn,pid,sh,clean['id'])
    _need(row is None or row['store_digest']==store or row['state']=='revoked','extension_store_replaced')
    _pin(conn,pid,sh,clean['id'],clean['version'],inspected['manifest_digest'])
    return dict(schema=SCHEMA,project_id=pid,scope_digest=sh,store_digest=store,extension_id=clean['id'],
                version=clean['version'],sdk_version=SDK_VERSION,manifest_digest=inspected['manifest_digest'],
                source_digest=inspected['source_digest'],artifact_digest=inspected['artifact_digest'],
                bundle_digest=inspected['bundle_digest'],bundle_identity=inspected['bundle_identity'],
                selected_tools=list(selected_tools),permissions=permissions,expected_revision=row['revision'] if row else 0,
                execution_authorized=False)


def review_digest(plan):
    return _hash(b'agenthq.extension/review/v1\0'+canonical(plan))


def _stored_review(conn,row):
    """Reconstruct the original approved plan, not a new plan at today's revision.

    Approval increments the reviewed predecessor once; revoke/quarantine add
    exactly one increment without changing the historical approval digest.
    Use the original stored registration/store identities so a fresh restore
    can correctly show stale/revoked provenance rather than re-authorize it.
    """
    try:
        state=row['state'];_need(state in ('reviewed','revoked'),'extension_review_integrity')
        revision=_int(row['revision'],1);previous=_int(revision-(1 if state=='reviewed' else 2))
        tools_raw=row['tools_json'];permissions_raw=row['permissions_json']
        selected=load(tools_raw.encode('ascii'));permissions=_permissions(load(permissions_raw.encode('ascii')))
        _need(type(selected) is list and 1<=len(selected)<=MAX_TOOLS and
              all(type(name) is str and _SLUG.fullmatch(name) for name in selected) and
              selected==sorted(set(selected)) and canonical(selected).decode('ascii')==tools_raw and
              canonical(permissions).decode('ascii')==permissions_raw,'extension_review_integrity')
        _version(row['version']);_version(row['sdk_version'])
        plan=dict(schema=SCHEMA,project_id=_int(row['project_id'],1),scope_digest=_sha(row['scope_digest']),
                  store_digest=_sha(row['store_digest']),extension_id=_extension_id(row['extension_id']),
                  version=row['version'],sdk_version=row['sdk_version'],manifest_digest=_sha(row['manifest_digest']),
                  source_digest=_sha(row['source_digest']),artifact_digest=_sha(row['artifact_digest']),
                  bundle_digest=_sha(row['bundle_digest']),bundle_identity=_sha(row['bundle_identity']),
                  selected_tools=selected,permissions=permissions,expected_revision=previous,execution_authorized=False)
        digest=_sha(row['review_digest'])
        _need(hmac.compare_digest(digest,review_digest(plan)),'extension_review_integrity')
        # A reviewed release must have exactly the original retained version pin;
        # unlike prepare_review of a new release, a missing pin is not allowed.
        pin=conn.execute('SELECT manifest_digest FROM extension_sdk_versions WHERE project_id=? AND scope_digest=? AND extension_id=? AND version=?',
                  (plan['project_id'],plan['scope_digest'],plan['extension_id'],plan['version'])).fetchone()
        _need(pin is not None and hmac.compare_digest(_sha(pin[0]),plan['manifest_digest']),'extension_review_history_changed')
        # Also match the immutable local audit approval for this exact digest.
        # Old registration rows can only be quarantined, never read/invoked; the
        # old raw token is deliberately unavailable in that case.
        current=conn.execute('SELECT scope_token FROM projects WHERE id=?',(plan['project_id'],)).fetchone()
        if current and type(current[0]) is str and _hash(current[0].encode('ascii'))==plan['scope_digest']:
            scope=dict(org_id='local',project_id=plan['project_id'],scope_token=current[0])
            _need(audit_ledger._exists(conn),'extension_review_history_changed')
            stream=audit_ledger._stream_id(audit_ledger._scope(scope))
            event=conn.execute("SELECT event_json FROM audit_ledger_events WHERE stream_id=? AND event_json LIKE ? ORDER BY seq DESC LIMIT 1",
                       (stream,'%"target_id":"'+digest+'"%')).fetchone()
            _need(event is not None,'extension_review_history_changed')
            recorded=load(event[0].encode('ascii'))
            _need(recorded.get('target_id')==digest and recorded.get('target_kind')=='registry' and recorded.get('outcome')=='committed'
                  and recorded.get('action') in ('registry.add','registry.update','registry.disable') and
                  (state=='revoked' or recorded['action']!='registry.disable'),'extension_review_history_changed')
            if recorded['action']=='registry.disable':
                original=conn.execute("SELECT event_json FROM audit_ledger_events WHERE stream_id=? AND event_json LIKE ? AND (event_json LIKE ? OR event_json LIKE ?) ORDER BY seq DESC LIMIT 1",
                          (stream,'%"target_id":"'+digest+'"%','%"action":"registry.add"%','%"action":"registry.update"%')).fetchone()
                _need(original is not None,'extension_review_history_changed')
                initial=load(original[0].encode('ascii'))
                _need(initial.get('target_id')==digest and initial.get('target_kind')=='registry' and
                      initial.get('outcome')=='committed' and initial.get('action') in ('registry.add','registry.update'),
                      'extension_review_history_changed')
        return plan
    except ExtensionError:raise
    except (ValueError,TypeError,AttributeError,UnicodeError,KeyError,OverflowError):
        raise ExtensionError('extension_review_integrity') from None


def prepare_review(conn,project_id,scope_token,manifest,bundle,*,selected_tools):
    """Read-only explicit review; never initializes a store or grants execution."""
    own=not conn.in_transaction
    if own:conn.execute('BEGIN')
    try:
        plan=_review(conn,project_id,scope_token,manifest,bundle,selected_tools)
        return {'plan':plan,'review_digest':review_digest(plan),'execution_authorized':False}
    finally:
        if own:conn.rollback()


def _public(row):
    return dict(project_id=row['project_id'],extension_id=row['extension_id'],version=row['version'],sdk_version=row['sdk_version'],
                manifest_digest=row['manifest_digest'],source_digest=row['source_digest'],artifact_digest=row['artifact_digest'],
                bundle_digest=row['bundle_digest'],selected_tools=json.loads(row['tools_json']),
                permissions=json.loads(row['permissions_json']),review_digest=row['review_digest'],revision=row['revision'],
                state=row['state'],changed_at=row['changed_at'],recorded_review_only=True,current_bundle_verified=False,
                publisher_authenticated=False,execution_authorized=False,runtime_state='blocked_unverified_runtime')


def _audit(conn,pid,token,action,target):
    # No free-form actor, path, source or tool args. Local OS owner is the trust
    # boundary; this is not remote identity or publisher authentication.
    return audit_ledger.append_in_transaction(conn,dict(org_id='local',project_id=pid,scope_token=token),
        dict(event_id=secrets.token_hex(16),actor_id='local-uid-%d'%os.geteuid(),actor_role='owner',
             action='registry.'+action,target_kind='registry',target_id=target,outcome='committed'))


def approve(conn,project_id,scope_token,manifest,bundle,*,selected_tools,reviewed_digest,allow_approve=False):
    """Trusted local owner acceptance of exact current plan, never executable authority."""
    _need(allow_approve is True,'explicit_extension_review_required');_sha(reviewed_digest)
    with _write(conn):
        plan=_review(conn,project_id,scope_token,manifest,bundle,selected_tools)
        _need(hmac.compare_digest(reviewed_digest,review_digest(plan)),'extension_review_changed')
        _migrate(conn)
        _pin(conn,project_id,plan['scope_digest'],plan['extension_id'],plan['version'],plan['manifest_digest'])
        conn.execute('INSERT INTO extension_sdk_versions VALUES (?,?,?,?,?) ON CONFLICT DO NOTHING',
                     (project_id,plan['scope_digest'],plan['extension_id'],plan['version'],plan['manifest_digest']))
        conn.execute('''INSERT INTO extension_sdk_reviews VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'reviewed',?)
            ON CONFLICT(project_id,scope_digest,extension_id) DO UPDATE SET store_digest=excluded.store_digest,
            version=excluded.version,sdk_version=excluded.sdk_version,manifest_digest=excluded.manifest_digest,
            source_digest=excluded.source_digest,artifact_digest=excluded.artifact_digest,bundle_digest=excluded.bundle_digest,
            bundle_identity=excluded.bundle_identity,tools_json=excluded.tools_json,permissions_json=excluded.permissions_json,
            review_digest=excluded.review_digest,revision=excluded.revision,state=excluded.state,changed_at=excluded.changed_at''',
            (project_id,plan['scope_digest'],plan['store_digest'],plan['extension_id'],plan['version'],SDK_VERSION,
             plan['manifest_digest'],plan['source_digest'],plan['artifact_digest'],plan['bundle_digest'],plan['bundle_identity'],
             canonical(plan['selected_tools']).decode('ascii'),canonical(plan['permissions']).decode('ascii'),reviewed_digest,
             plan['expected_revision']+1,time.time()))
        _audit(conn,project_id,scope_token,'add' if plan['expected_revision']==0 else 'update',reviewed_digest)
        return _public(_row(conn,project_id,plan['scope_digest'],plan['extension_id']))


def _extension_id(value):
    _need(type(value) is str and len(value.split('/'))==2,'invalid_extension_id')
    publisher,name=value.split('/');_slug(publisher);_slug(name)
    _need(publisher!='agenthq','invalid_extension_id')
    return value


def _record(row,store):
    result=_public(row)
    if row['store_digest']!=store:result['state']='revoked' if row['state']=='revoked' else 'stale_store'
    elif row['sdk_version']!=SDK_VERSION and row['state']=='reviewed':result['state']='stale_sdk'
    return result


@contextmanager
def _snapshot(conn):
    own=not conn.in_transaction
    if own:conn.execute('BEGIN')
    try:yield
    finally:
        if own:conn.rollback()


def status(conn,project_id,scope_token,extension_id):
    """Exact local scoped metadata, including explicitly recorded revocations."""
    with _snapshot(conn):
        sh,store=_scope(conn,project_id,scope_token)
        row=_row(conn,project_id,sh,_extension_id(extension_id))
        return _record(row,store) if row is not None else None


def list_reviews(conn,project_id,scope_token,*,limit=100):
    """Read-only bounded reviewed/revoked metadata for one current project."""
    _int(limit,1,128)
    with _snapshot(conn):
        sh,store=_scope(conn,project_id,scope_token)
        reviews=[]
        if _ready(conn):
            rows=conn.execute('''SELECT * FROM extension_sdk_reviews
                WHERE project_id=? AND scope_digest=? ORDER BY changed_at DESC,extension_id LIMIT ?''',(project_id,sh,limit))
            for row in rows:
                _stored_review(conn,row);reviews.append(_record(row,store))
        return {'project_id':project_id,'reviews':reviews,'limit':limit,'sdk_version':SDK_VERSION,
                'execution_authorized':False,'runtime_state':'blocked_unverified_runtime'}


def revoke(conn,project_id,scope_token,extension_id,*,expected_revision,allow_revoke=False):
    _need(allow_revoke is True,'explicit_extension_revocation_required');_int(expected_revision,1)
    with _write(conn):
        sh,_=_scope(conn,project_id,scope_token);row=_row(conn,project_id,sh,_extension_id(extension_id))
        _need(row is not None and row['revision']==expected_revision and row['state']=='reviewed','extension_review_changed')
        conn.execute("UPDATE extension_sdk_reviews SET state='revoked',revision=revision+1,changed_at=? WHERE project_id=? AND scope_digest=? AND extension_id=?",
                     (time.time(),project_id,sh,extension_id))
        _audit(conn,project_id,scope_token,'disable',row['review_digest'])
        return _public(_row(conn,project_id,sh,extension_id))


def validate_invocation(conn,project_id,scope_token,manifest,bundle,tool_name,args,*,expected_revision):
    """Revalidate review, actual exact bytes and typed arguments; no effect.

    An apparently valid invocation is not approval for execution and never
    invokes the indicated operation. Only typed metadata shape is evaluated.
    """
    _int(expected_revision,1)
    with _write(conn):
        clean=validate_manifest(manifest);sh,store=_scope(conn,project_id,scope_token)
        row=_row(conn,project_id,sh,clean['id'])
        _need(row is not None and row['state']=='reviewed' and row['store_digest']==store and
              row['revision']==expected_revision and row['sdk_version']==SDK_VERSION,'extension_review_changed')
        plan=_stored_review(conn,row)
        selected=plan['selected_tools'];permissions=sorted({p for name in selected for p in _find(clean,name)['permissions']})
        _need(permissions==plan['permissions'],'extension_review_integrity')
        tool=_find(clean,tool_name)
        _need(tool_name in selected and set(tool['permissions'])<=set(permissions),'tool_not_reviewed')
        inspected=inspect_bundle(clean,bundle)
        for key in ('version','sdk_version','manifest_digest','source_digest','artifact_digest','bundle_digest','bundle_identity'):
            _need(row[key]==inspected[key],'extension_bundle_changed')
        if type(args) is bytes:args=load(args)
        _schema(args,tool['input_schema'])
        if tool['operation']=='artifact.inspect':
            _need(args['sha256'] in {f['sha256'] for f in clean['artifacts']['files']},'artifact_not_declared')
        return dict(extension_id=clean['id'],project_id=project_id,tool=tool_name,operation=tool['operation'],
                    permissions=tool['permissions'],revision=expected_revision,review_digest=row['review_digest'],
                    tool_signature_digest=_hash(b'agenthq.extension/tool/v1\0'+canonical(tool)),
                    input_digest=_hash(b'agenthq.extension/input/v1\0'+canonical(args)),input_shape_valid=True,
                    source_artifact_verified=True,execution_authorized=False,executed=False,runtime_state='blocked_unverified_runtime')


def quarantine_after_restore_in_transaction(conn):
    """Trusted restored copy: keep version history, revoke all inherited reviews."""
    _need(conn.in_transaction,'transaction_required')
    if not _ready(conn):return 0
    for row in conn.execute('SELECT * FROM extension_sdk_reviews'):_stored_review(conn,row)
    return conn.execute("UPDATE extension_sdk_reviews SET state='revoked',revision=revision+1,changed_at=? WHERE state='reviewed'",
                        (time.time(),)).rowcount
