"""Project-local editable text rule library. No activation, tools or execution."""
from contextlib import contextmanager
import difflib
import hashlib
import json
import re
import secrets
import time

from . import community_registry, dashboard_catalog, project_picker, registry, runtime_manifest, workspace_context, playbook_catalog

MARKER='rule-library/1'
TABLES=frozenset(('rule_library_drafts','rule_library_versions','rule_library_archives'))
SCHEMA='agenthq.rule-library/1'
EXPORT_SCHEMA='agenthq.rule-export/1'
PROFILE_SCHEMA='agenthq.rule-profile/1'
KINDS=frozenset(('skill','rule','profile'))
MAIN={'skill':'SKILL.md','rule':'RULE.md','profile':'PROFILE.json'}
ORIGINS=frozenset(('authored','bundled','community','template','local-version'))
LICENSES=community_registry.LICENSES
MAX_FILES=16
MAX_FILE_BYTES=64*1024
MAX_TOTAL_BYTES=256*1024
MAX_JSON=2*1024*1024
MAX_ITEMS=128
MAX_ORIGINS=12
_SHA=re.compile(r'[a-f0-9]{64}\Z')
_TOKEN=re.compile(r'[a-f0-9]{32}\Z')
_ID=re.compile(r'local/[a-z][a-z0-9-]{0,40}\Z')
_VERSION=re.compile(r'(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})\Z')
_REF=re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:/-]{0,106}\Z')


class RuleLibraryError(ValueError):
    pass


def need(ok,message):
    if not ok:
        raise RuleLibraryError(message)


def _match(value,pattern,message):
    need(type(value) is str and pattern.fullmatch(value),message)
    return value


def _int(value,low,high):
    return type(value) is int and low<=value<=high


def _canonical(value):
    try:
        raw=json.dumps(value,ensure_ascii=True,sort_keys=True,separators=(',',':'),allow_nan=False).encode('ascii')
    except (ValueError,TypeError,OverflowError,RecursionError):
        raise RuleLibraryError('invalid rule-library JSON') from None
    need(len(raw)<=MAX_JSON,'rule-library JSON exceeds limit')
    return raw


def _digest(value):
    return hashlib.sha256(_canonical(value)).hexdigest()


def _hash(raw):
    return hashlib.sha256(raw).hexdigest()


def _decode(raw):
    need(type(raw) is bytes and 0<len(raw)<=MAX_JSON,'invalid bounded rule-library JSON')
    def pairs(items):
        result=dict(items)
        need(len(result)==len(items),'duplicate JSON field')
        return result
    def reject(_):
        raise RuleLibraryError('invalid JSON numeric value')
    def number(value):
        need(len(value)<=19,'oversized JSON number')
        return int(value)
    try:
        return json.loads(raw.decode('utf-8'),object_pairs_hook=pairs,parse_constant=reject,parse_float=reject,parse_int=number)
    except (ValueError,UnicodeError,TypeError,RecursionError,OverflowError):
        raise RuleLibraryError('invalid rule-library JSON') from None


def _fields(value,keys,message):
    need(type(value) is dict and set(value)==set(keys.split()),message)
    return value


def _version(value):
    _match(value,_VERSION,'invalid immutable version')
    return tuple(int(part) for part in value.split('.'))


def _path(value,kind):
    need(type(value) is str and (value in (MAIN[kind],'README.md','LICENSE') or
         re.fullmatch(r'references/[a-z][a-z0-9-]{0,60}\.md',value)),'unsupported rule-library text path')
    return value


def _text(value,path):
    need(type(value) is str,'expected inert UTF-8 text')
    try:
        raw=value.encode('utf-8','strict')
    except UnicodeError:
        raise RuleLibraryError('invalid UTF-8 rule text') from None
    need(0<len(raw)<=MAX_FILE_BYTES and all(ch in '\n\r\t' or ch.isprintable() for ch in value),
         'rule text byte/control limit')
    need(not workspace_context._SECRET.search(value),'possible credential in rule text')
    need(not re.search(r'<\s*/?\s*(?:script|iframe|object|embed|svg|style)\b',value,re.I),
         'active HTML is unsupported in rule text')
    return raw


def _profile(text):
    doc=_decode(text.encode('utf-8'))
    _fields(doc,'schema rules','invalid profile document')
    need(doc['schema']==PROFILE_SCHEMA and type(doc['rules']) is list and 1<=len(doc['rules'])<=32,
         'invalid bounded profile pins')
    seen=set()
    for pin in doc['rules']:
        _fields(pin,'source ref version digest','invalid exact profile pin')
        need(pin['source'] in ('bundled','library'),'unsupported profile pin source')
        if pin['source']=='bundled':
            need(type(pin['ref']) is str and re.fullmatch(r'skill:[a-z][a-z0-9-]{0,40}',pin['ref']),
                 'invalid bundled profile reference')
        else:
            _match(pin['ref'],_ID,'invalid custom profile reference')
        _version(pin['version']);_match(pin['digest'],_SHA,'invalid exact profile digest')
        identity=(pin['source'],pin['ref'])
        need(identity not in seen,'duplicate profile rule reference')
        seen.add(identity)
    return doc


def _files(value,kind):
    need(type(value) is dict and all(type(k) is str for k in value) and 1<=len(value)<=MAX_FILES and MAIN[kind] in value,'required main rule document missing')
    rows=[];total=0
    for path in sorted(value):
        _path(path,kind)
        raw=_text(value[path],path);total+=len(raw)
        need(total<=MAX_TOTAL_BYTES,'rule-library aggregate text limit')
        rows.append({'path':path,'bytes':len(raw),'sha256':_hash(raw)})
    if kind=='profile':
        _profile(value[MAIN[kind]])
    return rows


def _origin(rows,license):
    need(type(rows) is list and 1<=len(rows)<=MAX_ORIGINS,'invalid origin provenance chain')
    for origin in rows:
        _fields(origin,'kind ref version digest license source_url','invalid declared origin')
        kind=origin['kind'];need(type(kind) is str and kind in ORIGINS and origin['license']==license,'incompatible or unknown origin license')
        if kind=='authored':
            need(all(origin[k] is None for k in ('ref','version','digest','source_url')),'invalid authored origin')
        else:
            _match(origin['ref'],_REF,'invalid origin reference');need(not workspace_context._SECRET.search(origin['ref']),'possible credential in origin reference');_version(origin['version'])
            _match(origin['digest'],_SHA,'exact origin digest required')
            if kind=='community':
                try:community_registry._source(origin['source_url'])
                except ValueError:raise RuleLibraryError('invalid declared community source URL') from None
            else:
                need(origin['source_url'] is None,'unexpected origin URL')
    return rows


def _manifest(rule_id,kind,version,license,origin,files):
    _match(rule_id,_ID,'custom identifiers must use local namespace')
    need(type(kind) is str and kind in KINDS,'unsupported rule-library kind');_version(version)
    need(type(license) is str and license in LICENSES,'unsupported or unknown license')
    _origin(origin,license)
    doc={'schema':SCHEMA,'id':rule_id,'kind':kind,'version':version,'license':license,
         'origin':origin,'files':_files(files,kind)}
    doc['manifest_digest']=_digest(doc)
    return doc


def _validate_bundle(bundle):
    if type(bundle) is bytes:
        bundle=_decode(bundle)
    _fields(bundle,'schema manifest files','invalid rule export envelope')
    need(bundle['schema']==EXPORT_SCHEMA,'unsupported rule export schema')
    manifest=_fields(bundle['manifest'],'schema id kind version license origin files manifest_digest','invalid rule manifest')
    need(manifest['schema']==SCHEMA,'unsupported rule manifest schema')
    expected=_manifest(manifest['id'],manifest['kind'],manifest['version'],manifest['license'],manifest['origin'],bundle['files'])
    need(_canonical(expected)==_canonical(manifest),'rule manifest/content hash mismatch')
    return {'schema':EXPORT_SCHEMA,'manifest':expected,'files':dict(bundle['files'])}


def inspect_import(bundle):
    value=_validate_bundle(bundle)
    return {'review_digest':_digest(value),'manifest':value['manifest'],'file_count':len(value['files']),
            'provenance_authenticated':False,'imported':False,'activation_performed':False}


def _scope(conn,pid,token):
    need(_int(pid,1,2**63-1),'invalid project identity')
    _match(token,_TOKEN,'invalid project registration')
    project_picker.require_scope(conn,pid,token)
    return _digest(['rule-library-scope/1',token])


@contextmanager
def _read(conn):
    own=not conn.in_transaction
    if own:conn.execute('BEGIN')
    try:yield
    finally:
        if own:conn.rollback()


@contextmanager
def _write(conn):
    need(not conn.in_transaction,'unexpected rule-library transaction')
    conn.execute('BEGIN IMMEDIATE')
    try:yield;conn.commit()
    except BaseException:conn.rollback();raise


def _ready(conn):
    marker=conn.execute('SELECT value FROM meta WHERE key=?',(MARKER,)).fetchone()
    tables={r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND substr(name,1,13)='rule_library_'")}
    need((not tables and marker is None) or (tables==TABLES and marker is not None and marker[0]=='1'),
         'unknown or partial rule-library schema')
    return bool(tables)


def _migrate(conn):
    need(conn.in_transaction,'rule-library transaction required')
    if _ready(conn):return
    conn.execute('''CREATE TABLE rule_library_drafts(
        draft_id TEXT PRIMARY KEY,project_id INTEGER NOT NULL,scope_digest TEXT NOT NULL,rule_id TEXT NOT NULL,version TEXT NOT NULL,
        manifest_json TEXT NOT NULL,files_json TEXT NOT NULL,base_bundle_json TEXT NOT NULL,base_digest TEXT NOT NULL,
        revision TEXT NOT NULL,state TEXT NOT NULL CHECK(state IN ('draft','published','archived')),updated_at INTEGER NOT NULL,
        UNIQUE(project_id,scope_digest,rule_id,version)) WITHOUT ROWID''')
    conn.execute('''CREATE TABLE rule_library_versions(
        project_id INTEGER NOT NULL,scope_digest TEXT NOT NULL,rule_id TEXT NOT NULL,version TEXT NOT NULL,
        manifest_digest TEXT NOT NULL,manifest_json TEXT NOT NULL,files_json TEXT NOT NULL,review_digest TEXT NOT NULL,
        published_at INTEGER NOT NULL,PRIMARY KEY(project_id,scope_digest,rule_id,version)) WITHOUT ROWID''')
    conn.execute('''CREATE TABLE rule_library_archives(
        project_id INTEGER NOT NULL,scope_digest TEXT NOT NULL,rule_id TEXT NOT NULL,version TEXT NOT NULL,
        manifest_digest TEXT NOT NULL,archived_at INTEGER NOT NULL,
        PRIMARY KEY(project_id,scope_digest,rule_id,version)) WITHOUT ROWID''')
    for table in ('rule_library_versions','rule_library_archives'):
        conn.execute('CREATE TRIGGER '+table+'_no_update BEFORE UPDATE ON '+table+
                     " BEGIN SELECT RAISE(ABORT,'immutable rule library version history'); END")
        conn.execute('CREATE TRIGGER '+table+'_no_delete BEFORE DELETE ON '+table+
                     " BEGIN SELECT RAISE(ABORT,'retained rule library version history'); END")
        conn.execute('CREATE TRIGGER '+table+'_no_replace BEFORE INSERT ON '+table+
                     ' WHEN EXISTS(SELECT 1 FROM '+table+' WHERE project_id=NEW.project_id AND scope_digest=NEW.scope_digest '
                     "AND rule_id=NEW.rule_id AND version=NEW.version) BEGIN SELECT RAISE(ABORT,'immutable rule history'); END")
    conn.execute('INSERT INTO meta(key,value) VALUES(?,?)',(MARKER,'1'))


def _now():
    return int(time.time())


def _revision():
    return secrets.token_hex(16)


def _read_row(row):
    manifest=_decode(row['manifest_json'].encode('ascii'))
    files=_decode(row['files_json'].encode('ascii'))
    bundle=_validate_bundle({'schema':EXPORT_SCHEMA,'manifest':manifest,'files':files})
    need(_canonical(bundle['manifest']).decode('ascii')==row['manifest_json'] and
         _canonical(bundle['files']).decode('ascii')==row['files_json'] and row['rule_id']==manifest['id'] and
         row['version']==manifest['version'],'stored rule manifest identity changed')
    if 'manifest_digest' in row.keys():
        need(row['manifest_digest']==manifest['manifest_digest'],'stored rule digest changed')
    return bundle


def _draft(conn,pid,sh,draft_id):
    _match(draft_id,_TOKEN,'invalid draft identifier')
    need(_ready(conn),'unknown draft')
    row=conn.execute('SELECT * FROM rule_library_drafts WHERE draft_id=? AND project_id=? AND scope_digest=?',(draft_id,pid,sh)).fetchone()
    need(row is not None,'unknown draft in selected project')
    bundle=_read_row(row)
    need(_TOKEN.fullmatch(row['revision']) and row['state'] in ('draft','published','archived'),'stored draft state invalid')
    base=_validate_bundle(_decode(row['base_bundle_json'].encode('ascii')))
    need(_digest(base)==row['base_digest'],'draft baseline changed')
    # The editable content may change; identity/provenance of the draft may not.
    for field in ('id','kind','version','license','origin'):
        need(base['manifest'][field]==bundle['manifest'][field],'draft identity changed from baseline')
    return row,bundle,base


def _version_row(conn,pid,sh,rule_id,version):
    _match(rule_id,_ID,'invalid custom identifier');_version(version)
    need(_ready(conn),'unknown rule version')
    row=conn.execute('SELECT * FROM rule_library_versions WHERE project_id=? AND scope_digest=? AND rule_id=? AND version=?',
                     (pid,sh,rule_id,version)).fetchone()
    need(row is not None,'unknown rule version in selected project')
    bundle=_read_row(row)
    old=conn.execute('SELECT manifest_digest FROM rule_library_archives WHERE project_id=? AND scope_digest=? AND rule_id=? AND version=?',
                     (pid,sh,rule_id,version)).fetchone()
    need(old is None or old[0]==bundle['manifest']['manifest_digest'],'archive digest changed')
    return row,bundle,bool(old)


def _summary(bundle):
    m=bundle['manifest']
    return dict({k:m[k] for k in ('id','kind','version','manifest_digest','license','origin')},provenance_authenticated=False)


def _draft_public(row,bundle,include=False):
    result=dict(_summary(bundle),draft_id=row['draft_id'],revision=row['revision'],state=row['state'],
                updated_at=row['updated_at'],activation_performed=False,execution_authorized=False)
    if include:
        result.update(manifest=bundle['manifest'],files=bundle['files'])
    return result


def _new_draft(conn,pid,sh,bundle):
    _migrate(conn)
    m=bundle['manifest']
    need(conn.execute('SELECT COUNT(*) FROM rule_library_drafts WHERE project_id=? AND scope_digest=?',(pid,sh)).fetchone()[0]<MAX_ITEMS,
         'project draft limit')
    need(not conn.execute('SELECT 1 FROM rule_library_versions WHERE project_id=? AND scope_digest=? AND rule_id=? AND version=?',
                         (pid,sh,m['id'],m['version'])).fetchone(),'rule version is immutable')
    need(not conn.execute('SELECT 1 FROM rule_library_drafts WHERE project_id=? AND scope_digest=? AND rule_id=? AND version=?',
                         (pid,sh,m['id'],m['version'])).fetchone(),'draft/version already exists')
    did=_revision();rev=_revision()
    conn.execute('INSERT INTO rule_library_drafts VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                 (did,pid,sh,m['id'],m['version'],_canonical(m).decode('ascii'),_canonical(bundle['files']).decode('ascii'),
                  _canonical(bundle).decode('ascii'),_digest(bundle),rev,'draft',_now()))
    row,data,_=_draft(conn,pid,sh,did)
    return _draft_public(row,data,True)


def _allow(value):
    need(value is True,'explicit local rule-library operation approval required')


def _entry(kind,ref,version,digest,license,url=None):
    return {'kind':kind,'ref':ref,'version':version,'digest':digest,'license':license,'source_url':url}


def create_draft(conn,project_id,scope_token,rule_id,kind,version,license,files,*,allow_create=False):
    _allow(allow_create)
    origin=[_entry('authored',None,None,None,license)]
    bundle=_validate_bundle({'schema':EXPORT_SCHEMA,'manifest':_manifest(rule_id,kind,version,license,origin,files),'files':files})
    with _write(conn):
        return _new_draft(conn,project_id,_scope(conn,project_id,scope_token),bundle)


def edit_draft(conn,project_id,scope_token,draft_id,expected_revision,files,*,allow_edit=False):
    _allow(allow_edit)
    with _write(conn):
        sh=_scope(conn,project_id,scope_token);row,bundle,_=_draft(conn,project_id,sh,draft_id)
        need(row['state']=='draft' and expected_revision==row['revision'],'draft revision changed or not editable')
        m=bundle['manifest']
        manifest=_manifest(m['id'],m['kind'],m['version'],m['license'],m['origin'],files)
        conn.execute('UPDATE rule_library_drafts SET manifest_json=?,files_json=?,revision=?,updated_at=? WHERE draft_id=?',
                     (_canonical(manifest).decode('ascii'),_canonical(files).decode('ascii'),_revision(),_now(),draft_id))
        row,bundle,_=_draft(conn,project_id,sh,draft_id)
        return _draft_public(row,bundle,True)


def fork_bundled(conn,project_id,scope_token,ref,expected_digest,rule_id,version,*,allow_fork=False):
    _allow(allow_fork)
    with _write(conn):
        sh=_scope(conn,project_id,scope_token)
        need(type(ref) is str,'invalid bundled reference')
        item=registry.catalog().get(ref)
        need(item and item['kind']=='skill' and item['sha256']==expected_digest,'bundled skill pin changed')
        raw=dashboard_catalog.read_packaged(('skills',item['name'],'SKILL.md'),16384)
        need(raw is not None and _hash(raw)==item['content_sha256'],'bundled skill content changed')
        files={'SKILL.md':raw.decode('utf-8')}
        license=item['license'];origin=[_entry('bundled',ref,item['version'],expected_digest,license)]
        bundle={'schema':EXPORT_SCHEMA,'manifest':_manifest(rule_id,'skill',version,license,origin,files),'files':files}
        return _new_draft(conn,project_id,sh,_validate_bundle(bundle))


def fork_community(conn,project_id,scope_token,ref,source_version,expected_digest,rule_id,version,*,allow_fork=False):
    _allow(allow_fork)
    with _write(conn):
        sh=_scope(conn,project_id,scope_token)
        item=community_registry.inspect_version(conn,project_id,scope_token,ref,source_version)
        need(item['kind']=='skill' and item['state']=='reviewed' and item['integrity_verified'] and
             item['manifest_digest']==expected_digest,'community skill not reviewed or changed')
        license=item['license'];files=item['files']
        origin=[_entry('community',ref,source_version,expected_digest,license,item['manifest']['provenance']['source_url'])]
        bundle={'schema':EXPORT_SCHEMA,'manifest':_manifest(rule_id,'skill',version,license,origin,files),'files':files}
        return _new_draft(conn,project_id,sh,_validate_bundle(bundle))


def fork_version(conn,project_id,scope_token,source_id,source_version,expected_digest,rule_id,version,*,allow_fork=False):
    _allow(allow_fork)
    with _write(conn):
        sh=_scope(conn,project_id,scope_token)
        _,bundle,_archived=_version_row(conn,project_id,sh,source_id,source_version)
        m=bundle['manifest'];need(m['manifest_digest']==expected_digest,'source version changed')
        origin=m['origin']+[_entry('local-version',source_id,source_version,expected_digest,m['license'])]
        data={'schema':EXPORT_SCHEMA,'manifest':_manifest(rule_id,m['kind'],version,m['license'],origin,bundle['files']),'files':bundle['files']}
        return _new_draft(conn,project_id,sh,_validate_bundle(data))


_TEMPLATES={
    'web-review': '# Web review\nInspect the committed stack and actual browser evidence. Review keyboard, mobile, empty, loading and error states. Record unknowns; no automatic execution.\n',
    'api-review': '# API review\nReview typed request/response, authorization, idempotency, domain invariants and fixture tests. No automatic external calls.\n',
    'mobile-review': '# Mobile review\nIdentify the actual platform and target. Record physical-device, simulator and network checks separately; unsupported stays unknown.\n',
}
_TEMPLATES.update(playbook_catalog.templates())


def curated_templates():
    # Metadata comes only from the shipped primary-source catalogue, not
    # a project's drafts/imports. Bind it to the exact unchanged template.
    metadata={item['id']:item for item in playbook_catalog.catalog()}
    result=[]
    for key,value in sorted(_TEMPLATES.items()):
        item={'id':key,'kind':'rule','version':'1.0.0','license':'MIT','digest':_hash(value.encode('utf-8')),
              'activation_performed':False}
        playbook=metadata.get(key)
        if playbook is not None:
            need(all(playbook[k]==item[k] for k in ('digest','version','license')),'curated playbook metadata changed')
            item.update(title=playbook['title'],gate_count=playbook['gate_count'],
                        sources=list(playbook['sources']),execution_authorized=False)
        result.append(item)
    return result


def _template_bundle(template_id,expected_digest,rule_id,version):
    need(type(template_id) is str,'invalid curated template identifier')
    text=_TEMPLATES.get(template_id);need(text is not None and _hash(text.encode())==expected_digest,'curated template changed')
    files={'RULE.md':text}
    origin=[_entry('template',template_id,'1.0.0',expected_digest,'MIT')]
    return _validate_bundle({'schema':EXPORT_SCHEMA,'manifest':_manifest(rule_id,'rule',version,'MIT',origin,files),'files':files})


def create_template_draft(conn,project_id,scope_token,template_id,expected_digest,rule_id,version,*,allow_create=False):
    _allow(allow_create)
    bundle=_template_bundle(template_id,expected_digest,rule_id,version)
    with _write(conn):
        return _new_draft(conn,project_id,_scope(conn,project_id,scope_token),bundle)


def import_draft(conn,project_id,scope_token,bundle,reviewed_digest,*,allow_import=False):
    _allow(allow_import)
    value=_validate_bundle(bundle)
    need(_digest(value)==reviewed_digest,'import changed after exact review')
    with _write(conn):
        return _new_draft(conn,project_id,_scope(conn,project_id,scope_token),value)


def inspect_draft(conn,project_id,scope_token,draft_id):
    with _read(conn):
        row,bundle,_=_draft(conn,project_id,_scope(conn,project_id,scope_token),draft_id)
        return _draft_public(row,bundle,True)


def inspect_version(conn,project_id,scope_token,rule_id,version):
    with _read(conn):
        row,bundle,archived=_version_row(conn,project_id,_scope(conn,project_id,scope_token),rule_id,version)
        return dict(_summary(bundle),manifest=bundle['manifest'],files=bundle['files'],archived=archived,
                    published_at=row['published_at'],activation_performed=False,execution_authorized=False)


def export_version(conn,project_id,scope_token,rule_id,version):
    """Portable inert text envelope; no scope/token/permission metadata."""
    with _read(conn):
        _,bundle,_=_version_row(conn,project_id,_scope(conn,project_id,scope_token),rule_id,version)
        return bundle


def _diff(base,current):
    changes=[]
    remaining=32768
    for path in sorted(set(base)|set(current)):
        lhs,rhs=base.get(path),current.get(path)
        if lhs==rhs:continue
        row={'path':path,'change':'added' if lhs is None else 'removed' if rhs is None else 'modified',
             'before_sha256':None if lhs is None else _hash(lhs.encode()),'after_sha256':None if rhs is None else _hash(rhs.encode())}
        left,right=(lhs or '').splitlines(keepends=True),(rhs or '').splitlines(keepends=True)
        if max(len(left),len(right))>2000:
            row['diff']='';row['truncated']=True
            changes.append(row);continue
        diff=''.join(difflib.unified_diff(left,right,fromfile='before/'+path,tofile='after/'+path,n=2))
        row['diff']=diff[:remaining];row['truncated']=len(diff)>remaining
        remaining=max(0,remaining-len(row['diff']))
        changes.append(row)
    return {'changes':changes,'truncated':any(r['truncated'] for r in changes)}


def diff_draft(conn,project_id,scope_token,draft_id):
    with _read(conn):
        row,bundle,base=_draft(conn,project_id,_scope(conn,project_id,scope_token),draft_id)
        return dict(_diff(base['files'],bundle['files']),draft_id=draft_id,revision=row['revision'],activation_performed=False)


def _profile_refs(conn,pid,sh,bundle,*,strict):
    if bundle['manifest']['kind']!='profile':return []
    result=[]
    catalog=registry.catalog()
    for pin in _profile(bundle['files']['PROFILE.json'])['rules']:
        ok=False
        if pin['source']=='bundled':
            item=catalog.get(pin['ref'])
            ok=bool(item and item['kind']=='skill' and item['version']==pin['version'] and item['sha256']==pin['digest'])
        else:
            try:
                _,stored,archived=_version_row(conn,pid,sh,pin['ref'],pin['version'])
                ok=not archived and stored['manifest']['kind'] in ('skill','rule') and stored['manifest']['manifest_digest']==pin['digest']
            except RuleLibraryError:
                ok=False
        if strict:need(ok,'profile references an unavailable, archived or changed rule version')
        result.append(dict(pin,available=ok))
    return result


def inspect_profile(conn,project_id,scope_token,rule_id,version):
    with _read(conn):
        sh=_scope(conn,project_id,scope_token);_,bundle,archived=_version_row(conn,project_id,sh,rule_id,version)
        need(bundle['manifest']['kind']=='profile','selected version is not a profile')
        refs=_profile_refs(conn,project_id,sh,bundle,strict=False)
        return dict(_summary(bundle),archived=archived,rules=refs,all_available=not archived and all(r['available'] for r in refs),
                    activation_performed=False,execution_authorized=False)


def _plan(conn,pid,token,draft_id,expected_revision):
    sh=_scope(conn,pid,token);row,bundle,base=_draft(conn,pid,sh,draft_id)
    need(row['state']=='draft' and row['revision']==expected_revision,'draft revision changed or not editable')
    m=bundle['manifest'];refs=_profile_refs(conn,pid,sh,bundle,strict=True)
    versions=[r[0] for r in conn.execute('SELECT version FROM rule_library_versions WHERE project_id=? AND scope_digest=? AND rule_id=?',(pid,sh,m['id']))]
    latest=max(versions,key=_version) if versions else None
    need(latest is None or _version(m['version'])>_version(latest),'publish a new higher version; prior versions are immutable')
    publication_base=None
    if latest is not None:
        _,head,archived=_version_row(conn,pid,sh,m['id'],latest)
        publication_base={'version':latest,'manifest_digest':head['manifest']['manifest_digest'],'archived':archived}
    body={'project_id':pid,'scope_digest':sh,'store_digest':runtime_manifest._store_identity(conn),
          'draft_id':draft_id,'expected_revision':expected_revision,'manifest_digest':m['manifest_digest'],'base_digest':row['base_digest'],
          'publication_base':publication_base,'profile_refs':refs}
    body['review_digest']=_digest(body)
    return row,bundle,dict(body,diff=_diff(base['files'],bundle['files']),published=False,activation_performed=False)


def preview_publish(conn,project_id,scope_token,draft_id,expected_revision):
    with _read(conn):
        return _plan(conn,project_id,scope_token,draft_id,expected_revision)[2]


def publish(conn,project_id,scope_token,draft_id,expected_revision,reviewed_digest,*,allow_publish=False):
    _allow(allow_publish)
    with _write(conn):
        row,bundle,plan=_plan(conn,project_id,scope_token,draft_id,expected_revision)
        need(plan['review_digest']==reviewed_digest,'publish review changed')
        sh=plan['scope_digest'];m=bundle['manifest']
        need(conn.execute('SELECT COUNT(*) FROM rule_library_versions WHERE project_id=? AND scope_digest=?',(project_id,sh)).fetchone()[0]<MAX_ITEMS,
             'project published version limit')
        conn.execute('INSERT INTO rule_library_versions VALUES(?,?,?,?,?,?,?,?,?)',
                     (project_id,sh,m['id'],m['version'],m['manifest_digest'],_canonical(m).decode('ascii'),
                      _canonical(bundle['files']).decode('ascii'),reviewed_digest,_now()))
        conn.execute("UPDATE rule_library_drafts SET state='published',revision=?,updated_at=? WHERE draft_id=?",(_revision(),_now(),draft_id))
        return dict(_summary(bundle),published=True,archived=False,activation_performed=False,execution_authorized=False)


def archive_version(conn,project_id,scope_token,rule_id,version,expected_digest,*,allow_archive=False):
    _allow(allow_archive)
    with _write(conn):
        sh=_scope(conn,project_id,scope_token);_,bundle,archived=_version_row(conn,project_id,sh,rule_id,version)
        need(bundle['manifest']['manifest_digest']==expected_digest,'archive version changed')
        if not archived:
            conn.execute('INSERT INTO rule_library_archives VALUES(?,?,?,?,?,?)',(project_id,sh,rule_id,version,expected_digest,_now()))
        return dict(_summary(bundle),archived=True,changed=not archived,activation_performed=False)


def archive_draft(conn,project_id,scope_token,draft_id,expected_revision,*,allow_archive=False):
    _allow(allow_archive)
    with _write(conn):
        sh=_scope(conn,project_id,scope_token);row,bundle,_=_draft(conn,project_id,sh,draft_id)
        need(row['state']=='draft' and row['revision']==expected_revision,'draft revision changed or not editable')
        conn.execute("UPDATE rule_library_drafts SET state='archived',revision=?,updated_at=? WHERE draft_id=?",(_revision(),_now(),draft_id))
        row,bundle,_=_draft(conn,project_id,sh,draft_id)
        return _draft_public(row,bundle)


def list_library(conn,project_id,scope_token,*,limit=100):
    need(_int(limit,1,MAX_ITEMS),'invalid rule-library list limit')
    with _read(conn):
        sh=_scope(conn,project_id,scope_token)
        data=registry.inspect(conn,project_id,expected_token=scope_token)
        bundled=[]
        for item in data['entries']:
            if item['kind']!='skill':continue
            bundled.append({'ref':item['ref'],'name':item['name'],'version':item['version'],'digest':item['sha256'],
                            'content_sha256':item['content_sha256'],'license':item['license'],'track':item['track'],
                            'pin_state':item['status']})
        drafts=[];published=[]
        if _ready(conn):
            for row in conn.execute('SELECT draft_id FROM rule_library_drafts WHERE project_id=? AND scope_digest=? ORDER BY updated_at DESC,draft_id LIMIT ?',
                                    (project_id,sh,limit)):
                found,bundle,_=_draft(conn,project_id,sh,row[0]);drafts.append(_draft_public(found,bundle))
            for row in conn.execute('SELECT rule_id,version FROM rule_library_versions WHERE project_id=? AND scope_digest=? '
                                    'ORDER BY published_at DESC,rule_id,version LIMIT ?',(project_id,sh,limit)):
                found,bundle,archived=_version_row(conn,project_id,sh,row[0],row[1])
                published.append(dict(_summary(bundle),archived=archived,published_at=found['published_at']))
        return {'bundled':bundled,'published':published,'drafts':drafts,'curated_templates':curated_templates(),
                'activation_performed':False,'execution_authorized':False}


def quarantine_after_restore_in_transaction(conn):
    """Keep immutable inert published/archive history; invalidate inherited draft CAS."""
    need(conn.in_transaction,'rule-library restore transaction required')
    if not _ready(conn):return 0
    expected={
        'rule_library_drafts':{'draft_id','project_id','scope_digest','rule_id','version','manifest_json','files_json','base_bundle_json','base_digest','revision','state','updated_at'},
        'rule_library_versions':{'project_id','scope_digest','rule_id','version','manifest_digest','manifest_json','files_json','review_digest','published_at'},
        'rule_library_archives':{'project_id','scope_digest','rule_id','version','manifest_digest','archived_at'},
    }
    for table,columns in expected.items():
        need({row[1] for row in conn.execute('PRAGMA table_info('+table+')')}==columns,'unknown restored rule-library schema')
    return conn.execute("UPDATE rule_library_drafts SET revision=lower(hex(randomblob(16))),updated_at=? WHERE state='draft'",(_now(),)).rowcount
