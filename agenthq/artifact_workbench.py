"""Local, exact-commit visual artifact metadata and inert declarative previews.

Trusted coordinator API. No HTML rendering, scripts, external assets or
arbitrary working-tree reads. Edits are explicit owner-reviewed local writes
only, never exposed to an agent, web endpoint, commit or push.
"""
import difflib
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import stat
import struct
import time
import zlib
from contextlib import contextmanager
from pathlib import Path

from . import project_picker, proof, terminal_session, workspace_context

TEXT_LIMIT=128*1024
IMAGE_LIMIT=2*1024*1024
MAX_TREE=2*1024*1024
MAX_LIST=200
MAX_DIFF=256*1024
MAX_NODES=200
_SHA=re.compile(r'(?:[a-f0-9]{40}|[a-f0-9]{64})\Z')
_HEX=re.compile(r'[a-f0-9]{64}\Z')
_ID=re.compile(r'[A-Za-z][A-Za-z0-9_]{0,63}\Z')
_HTML=re.compile(r'<\s*(?:[!?/]|[A-Za-z][A-Za-z0-9:-]*\b)')
_INLINE_LINK=re.compile(r'(!?)\[([^\[\]\n]{0,512})\]\(([^\n)]{0,2048})\)')
_TYPES={'.md':'markdown','.markdown':'markdown','.mmd':'mermaid','.mermaid':'mermaid',
        '.excalidraw':'excalidraw','.png':'image','.jpg':'image','.jpeg':'image','.gif':'image','.webp':'image'}


class ArtifactError(ValueError):
    """Fixed safe reason; never echo Git stderr, arbitrary paths or content."""


def _need(test,message):
    if not test: raise ArtifactError(message)


def _hash(raw): return hashlib.sha256(raw).hexdigest()


def _digest(value): return _hash(json.dumps(value,ensure_ascii=True,sort_keys=True,separators=(',',':'),allow_nan=False).encode('ascii'))


def _store_binding(conn):
    try:
        raw=next(row[2] for row in conn.execute('PRAGMA database_list') if row[1]=='main')
        path=Path(raw)
        _need(raw and path.is_absolute() and not path.is_symlink(),'Explicit durable workspace required for editing')
        path=path.resolve(strict=True); st=path.stat()
        _need(stat.S_ISREG(st.st_mode) and st.st_nlink==1,'Explicit durable workspace required for editing')
        return _digest(['artifact-edit-workspace',str(path),st.st_dev,st.st_ino])
    except (OSError,ValueError,TypeError,RuntimeError,StopIteration):
        raise ArtifactError('Explicit durable workspace required for editing') from None


def _id(value):
    _need(type(value) is str and _SHA.fullmatch(value),'Full Git commit required')
    return value


def _safe_path(value):
    try: return workspace_context.path_value(value)
    except (ValueError,TypeError,UnicodeError): raise ArtifactError('Unsafe repository path excluded') from None


def _kind(path):
    if path.lower().endswith('.excalidraw.json'): return 'excalidraw'
    return _TYPES.get(Path(path).suffix.lower())


def _budget(): return proof._Budget(deadline=time.monotonic()+15)


def _git(root,budget,*args,limit=MAX_TREE):
    env=proof._env('/nonexistent-agenthq-artifact-home')
    env.update(GIT_NO_LAZY_FETCH='1',GIT_ATTR_NOSYSTEM='1',GIT_PROTOCOL_FROM_USER='0',XDG_CONFIG_HOME='/nonexistent-agenthq-artifact-home')
    try:
        result,raw=proof._run(proof._git_argv(*args),root,env,5,limit,retain=True,budget=budget)
        _need(result['passed'],'Local Git inspection failed or exceeded its limit')
        return raw
    except proof.ProofError: raise ArtifactError('Local Git inspection failed or exceeded its limit') from None


def _linked_head(root, budget):
    """Allow reciprocal local worktree links only for read-only report lookup."""
    terminal_session._directory(str(root))
    pointer = terminal_session._read_known(root / '.git', 4096)
    match = re.fullmatch(rb'gitdir: ([^\r\n]+)\n', pointer)
    if not match:
        raise ValueError('Invalid worktree pointer')
    admin, _ = terminal_session._directory(os.fsdecode(match[1]))
    common = admin.parent.parent
    if (admin.parent.name != 'worktrees' or common.name != '.git'
            or terminal_session._read_known(admin / 'commondir') != b'../..\n'
            or terminal_session._read_known(admin / 'gitdir') != os.fsencode(root / '.git') + b'\n'):
        raise ValueError('Worktree registration mismatch')
    terminal_session._directory(str(common))
    terminal_session._assert_git_tree(common, budget, report_only=True)
    terminal_session._safe_config(terminal_session._read_known(common / 'config'))
    for flag, expected in [('--show-toplevel', root), ('--absolute-git-dir', admin)]:
        if _git(root, budget, 'rev-parse', flag, limit=4096) != os.fsencode(expected) + b'\n':
            raise ValueError('Unexpected worktree identity')
    return _head(root, budget)


def report_head(conn, pid, token, budget):
    """Linked checkout reads do not grant an artifact editing identity."""
    raw = project_picker.require_scope(conn, pid, token)['path']
    try:
        if raw and (Path(raw) / '.git').is_file():
            root = Path(raw)
            return root, None, _linked_head(root, budget)
    except (OSError, RuntimeError, terminal_session.TerminalError):
        raise ArtifactError('Cannot verify linked checkout metadata') from None
    root, identity = _scope(conn, pid, token, budget)
    return root, identity, _head(root, budget)


def _scope(conn,pid,token,budget):
    try:
        row=project_picker.require_scope(conn,pid,token)
        raw=row['path']; root=Path(raw)
        st=root.lstat()
        _need(root.is_absolute() and str(root)==raw and root.resolve(strict=True)==root and stat.S_ISDIR(st.st_mode)
              and st.st_uid==os.getuid() and (root/'.git').is_dir() and not (root/'.git').is_symlink(),
              'Registered repository unavailable')
        # Reuse the conservative P2 read-only metadata guard. A forged linked
        # .git pointer, alternates, includes/filter/custom worktrees, unsafe
        # metadata links or unknown config cannot redirect exact blob reads.
        gitdir,_=terminal_session._directory(str(root/'.git'))
        terminal_session._assert_git_tree(gitdir,budget)
        terminal_session._safe_config(terminal_session._read_known(gitdir/'config'))
        _need(_git(root,budget,'rev-parse','--show-toplevel',limit=4096)==os.fsencode(str(root))+b'\n',
              'Registered repository unavailable')
        return root,(st.st_dev,st.st_ino)
    except ArtifactError: raise
    except (ValueError,TypeError,OSError,RuntimeError,terminal_session.TerminalError): raise ArtifactError('Project scope or repository changed') from None


def _commit(root,sha,budget):
    _id(sha)
    _need(_git(root,budget,'cat-file','-t',sha,limit=128)==b'commit\n','Commit unavailable')
    return sha


def _head(root,budget):
    try:
        value=_git(root,budget,'rev-parse','--verify','HEAD^{commit}',limit=128).decode('ascii').strip()
        return _id(value)
    except (ArtifactError,UnicodeError): return None


def _revision(conn,pid,token,root,identity,commit,budget):
    now,ident=_scope(conn,pid,token,budget)
    _need(now==root and ident==identity,'Project scope or repository changed')
    head=_head(root,budget)
    return {'commit':commit,'head_commit':head,'stale':None if head is None else head!=commit}


def _records(raw):
    if not raw: return []
    _need(raw.endswith(b'\0'),'Invalid Git tree metadata')
    records=[]
    for item in raw[:-1].split(b'\0'):
        try:
            meta,name=item.split(b'\t',1); mode,kind,oid=meta.decode('ascii').split(' ')
            path=name.decode('utf-8','strict')
            _need(_SHA.fullmatch(oid),'Invalid Git tree metadata')
            records.append((path,mode,kind,oid))
        except (ValueError,UnicodeError): raise ArtifactError('Unsupported Git tree record') from None
    return records


def _tree(root,commit,budget):
    return _records(_git(root,budget,'ls-tree','-r','-z','--full-tree',commit))


def _record(root,commit,path,budget):
    path=_safe_path(path)
    rows=_records(_git(root,budget,'--literal-pathspecs','ls-tree','-z','--full-tree',commit,'--',path,limit=8192))
    _need(len(rows)==1 and rows[0][0]==path and rows[0][1] in ('100644','100755') and rows[0][2]=='blob',
          'Only exact regular tracked files are permitted')
    return rows[0]


def _blob(root,record,budget,limit):
    try: size=int(_git(root,budget,'cat-file','-s',record[3],limit=64))
    except ValueError: raise ArtifactError('Artifact size unavailable') from None
    _need(0<=size<=limit,'Artifact exceeds byte limit')
    raw=_git(root,budget,'cat-file','blob',record[3],limit=limit+1)
    _need(len(raw)==size,'Incomplete artifact read')
    return raw


def _text(raw,limit=TEXT_LIMIT):
    try: value=raw.decode('utf-8','strict')
    except UnicodeError: raise ArtifactError('Artifact must contain UTF-8 text') from None
    _need(len(raw)<=limit and not any(ord(c)<32 and c not in '\n\r\t' or ord(c)==127 for c in value),
          'Invalid or oversized artifact text')
    # Conservative credential exclusion, not a guarantee or full scanner.
    _need(not workspace_context._SECRET.search(value),'Possible credential material excluded')
    return value


def _label(value,maximum=512):
    _need(type(value) is str and len(value)<=maximum and not any(ord(c)<32 and c not in '\n\t' or ord(c)==127 for c in value),
          'Invalid preview label')
    _need(not workspace_context._SECRET.search(value),'Possible credential material excluded')
    return value


def _markdown(text):
    blocks=[]; lines=text.splitlines(); pending=[]; fence=None; code=[]
    def inline(value):
        _need(not _HTML.search(value),'Raw HTML is excluded from Markdown preview')
        # Destinations are never forwarded or requested; reference-style links
        # remain inert text, never live DOM attributes (raw angle syntax is rejected).
        return _INLINE_LINK.sub(lambda m: ('[Image: ' if m[1] else '[Link: ')+m[2]+']',value)
    def flush():
        if pending:
            blocks.append({'type':'paragraph','text':inline('\n'.join(pending))}); pending.clear()
    for line in lines:
        match=re.fullmatch(r'\s*(`{3,}|~{3,})([A-Za-z0-9_-]{0,32})\s*',line)
        if fence is not None:
            if match and match[1][0]==fence[0][0] and len(match[1])>=len(fence[0]) and not match[2]:
                value='\n'.join(code)
                if fence[1].lower()=='mermaid': blocks.append({'type':'diagram','graph':_mermaid(value)})
                else: blocks.append({'type':'code','language':fence[1],'text':value})
                fence=None; code=[]
            else: code.append(line)
            continue
        if match:
            flush(); fence=(match[1],match[2]); continue
        if not line.strip(): flush(); continue
        heading=re.fullmatch(r'\s*(#{1,6})\s+(.+?)\s*#*\s*',line)
        bullet=re.fullmatch(r'\s*(?:[-*+] |\d+\. )(.+)',line)
        if heading:
            flush(); blocks.append({'type':'heading','level':len(heading[1]),'text':inline(heading[2])})
        elif bullet:
            flush(); blocks.append({'type':'list-item','text':inline(bullet[1])})
        else: pending.append(line)
        _need(len(blocks)<=1000,'Markdown block limit exceeded')
    _need(fence is None,'Unclosed Markdown code block')
    flush(); _need(len(blocks)<=1000,'Markdown block limit exceeded')
    return {'format':'markdown-blocks','blocks':blocks,'rendering':'inert-text-only','external_assets':'omitted'}


_NODE=r'([A-Za-z][A-Za-z0-9_]{0,63})(?:\[([^\[\]\n<>]{1,160})\]|\{([^{}\n<>]{1,160})\}|\(([^()\n<>]{1,160})\))?'
_EDGE=re.compile(r'^'+_NODE+r'\s*(-->|---|-.->|==>)\s*(?:\|([^|\n<>]{1,120})\|\s*)?'+_NODE+r'$')
_NODE_LINE=re.compile(r'^'+_NODE+r'$')


def _mermaid(text):
    rows=[line.strip().rstrip(';').strip() for line in text.splitlines() if line.strip()]
    _need(0<len(rows)<=400,'Mermaid statement limit exceeded')
    head=re.fullmatch(r'(?:flowchart|graph)\s+(TD|TB|LR|RL|BT)',rows[0])
    _need(head is not None,'Only safe Mermaid flowchart declarations are supported')
    nodes={}; edges=[]
    def node(parts):
        ident=parts[0]; shape='rectangle'; label=ident
        for i,k in ((1,'rectangle'),(2,'diamond'),(3,'rounded')):
            if parts[i] is not None: shape=k; label=_label(parts[i].strip(),160)
        _need(label and not re.search(r'(?:https?://|javascript:|data:)',label,re.I),'External Mermaid content excluded')
        previous=nodes.get(ident)
        if previous is None or any(x is not None for x in parts[1:]):
            _need(previous is None or previous['label']==ident or previous['label']==label,'Conflicting Mermaid node declarations')
            nodes[ident]={'id':ident,'label':label,'shape':shape}
        _need(len(nodes)<=MAX_NODES,'Mermaid node limit exceeded')
        return ident
    for line in rows[1:]:
        match=_EDGE.fullmatch(line)
        if match:
            groups=match.groups(); src=node(groups[:4]); dst=node(groups[6:10]); label=_label(groups[5] or '',120)
            _need(not re.search(r'(?:https?://|javascript:|data:)',label,re.I),'External Mermaid content excluded')
            edges.append({'source':src,'target':dst,'label':label,'style':{'-->':'arrow','---':'line','-.->':'dotted','==>':'thick'}[groups[4]]})
        else:
            single=_NODE_LINE.fullmatch(line)
            _need(single is not None and not line.startswith(('click','style','classDef','class','linkStyle','subgraph','end')),
                  'Unsupported or unsafe Mermaid statement')
            node(single.groups())
        _need(len(edges)<=MAX_NODES,'Mermaid edge limit exceeded')
    return {'format':'mermaid-graph','direction':head[1],'nodes':list(nodes.values()),'edges':edges,'external_assets':'none'}


def _unique(pairs):
    result={}
    for key,value in pairs:
        _need(key not in result,'Duplicate JSON key excluded'); result[key]=value
    return result


def _json(text):
    def integer(v):
        _need(len(v)<=18,'JSON integer exceeds limit'); return int(v)
    def floating(v):
        _need(len(v)<=64,'JSON number exceeds limit'); value=float(v)
        _need(math.isfinite(value),'Invalid JSON number'); return value
    def constant(_): raise ArtifactError('Invalid JSON number')
    try: return json.loads(text,object_pairs_hook=_unique,parse_int=integer,parse_float=floating,parse_constant=constant)
    except (ValueError,RecursionError,OverflowError): raise ArtifactError('Invalid or ambiguous artifact JSON') from None


def _finite(value,low=-1000000,high=1000000):
    _need(type(value) in (int,float) and low<=value<=high and math.isfinite(value),'Invalid canvas geometry')
    return value


def _color(value):
    _need(type(value) is str and (value=='transparent' or re.fullmatch(r'#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3}(?:[0-9a-fA-F]{2})?)?',value)),
          'Unsupported canvas color')
    return value


def _excalidraw(text):
    data=_json(text)
    _need(type(data) is dict and data.get('type')=='excalidraw' and type(data.get('elements')) is list and
          len(data['elements'])<=MAX_NODES and not data.get('files'),'Unsupported Excalidraw document or embedded asset')
    shapes=[]; ids=set()
    for e in data['elements']:
        _need(type(e) is dict and e.get('type') in ('rectangle','ellipse','diamond','text','line','arrow','freedraw') and
              not e.get('link') and not e.get('customData') and not e.get('fileId'),'Unsupported canvas element or external asset')
        ident=e.get('id'); _need(type(ident) is str and re.fullmatch(r'[A-Za-z0-9_-]{1,128}',ident) and ident not in ids,'Invalid canvas ID')
        ids.add(ident)
        if e.get('isDeleted') is True: continue
        shape={'id':ident,'type':e['type'],'x':_finite(e.get('x')),'y':_finite(e.get('y')),
              'width':_finite(e.get('width'),0,1000000),'height':_finite(e.get('height'),0,1000000),
              'angle':_finite(e.get('angle',0),-100,100),'stroke':_color(e.get('strokeColor','#1b1b1f')),
              'fill':_color(e.get('backgroundColor','transparent')),'stroke_width':_finite(e.get('strokeWidth',1),0,32),
              'opacity':_finite(e.get('opacity',100),0,100)}
        if e['type']=='text':
            shape['text']=_label(e.get('text'),2048); shape['font_size']=_finite(e.get('fontSize',20),1,256)
        if e['type'] in ('line','arrow','freedraw'):
            points=e.get('points'); _need(type(points) is list and 2<=len(points)<=512,'Invalid canvas line points')
            _need(all(type(p) is list and len(p)==2 for p in points),'Invalid canvas line points')
            shape['points']=[[_finite(p[0]),_finite(p[1])] for p in points]
        shapes.append(shape)
    return {'format':'excalidraw-shapes','elements':shapes,'external_assets':'none','rendering':'declarative-primitives-only'}


def _image(raw,path):
    ext=Path(path).suffix.lower(); width=height=None; fmt=None
    if ext=='.png':
        _need(len(raw)>=45 and raw[:8]==b'\x89PNG\r\n\x1a\n' and raw[8:16]==b'\x00\x00\x00\rIHDR' and
              zlib.crc32(raw[12:29]) & 0xffffffff==struct.unpack('>I',raw[29:33])[0] and raw[-12:]==b'\x00\x00\x00\x00IEND\xaeB`\x82',
              'Invalid PNG header or ending')
        width,height=struct.unpack('>II',raw[16:24]); fmt='PNG'
    elif ext=='.gif':
        _need(len(raw)>=14 and raw[:6] in (b'GIF87a',b'GIF89a') and raw[-1:]==b';','Invalid GIF header or ending')
        width,height=struct.unpack('<HH',raw[6:10]); fmt='GIF'
    elif ext in ('.jpg','.jpeg'):
        _need(len(raw)>=12 and raw[:2]==b'\xff\xd8' and raw[-2:]==b'\xff\xd9','Invalid JPEG header or ending')
        at=2
        while at+4<=len(raw):
            _need(raw[at]==255,'Invalid JPEG segment')
            while at<len(raw) and raw[at]==255: at+=1
            _need(at+3<=len(raw),'Invalid JPEG segment')
            marker=raw[at]; at+=1
            if marker in (0xDA,0xD9): break
            length=int.from_bytes(raw[at:at+2],'big')
            _need(length>=2 and at+length<=len(raw),'Invalid JPEG segment')
            if marker in (0xC0,0xC1,0xC2,0xC3,0xC5,0xC6,0xC7,0xC9,0xCA,0xCB,0xCD,0xCE,0xCF):
                _need(length>=8,'Invalid JPEG frame'); height,width=struct.unpack('>HH',raw[at+3:at+7]); break
            at+=length
        fmt='JPEG'
    elif ext=='.webp':
        _need(len(raw)>=25 and raw[:4]==b'RIFF' and raw[8:12]==b'WEBP' and int.from_bytes(raw[4:8],'little')+8==len(raw),'Invalid WebP container')
        kind=raw[12:16]; size=int.from_bytes(raw[16:20],'little'); _need(size+20<=len(raw),'Invalid WebP chunk')
        if kind==b'VP8X':
            _need(size==10 and len(raw)>=30,'Invalid WebP extended header'); width=int.from_bytes(raw[24:27],'little')+1; height=int.from_bytes(raw[27:30],'little')+1
        elif kind==b'VP8L':
            _need(size>=5 and raw[20]==0x2f,'Invalid WebP lossless header'); bits=int.from_bytes(raw[21:25],'little'); width=(bits&0x3fff)+1; height=((bits>>14)&0x3fff)+1
        elif kind==b'VP8 ':
            _need(size>=10 and len(raw)>=30 and raw[23:26]==b'\x9d\x01\x2a','Invalid WebP frame'); width=int.from_bytes(raw[26:28],'little')&0x3fff; height=int.from_bytes(raw[28:30],'little')&0x3fff
        fmt='WebP'
    _need(type(width) is int and type(height) is int and 0<width<=16384 and 0<height<=16384 and width*height<=64000000,
          'Unsupported or oversized raster dimensions')
    return {'format':'image-metadata','media_type':fmt,'width':width,'height':height,'validation':'bounded-header-only','raw_image_returned':False}


def _preview(raw,path,kind):
    if kind=='image': return _image(raw,path)
    value=_text(raw)
    if kind=='markdown': return _markdown(value)
    if kind=='mermaid': return _mermaid(value)
    if kind=='excalidraw': return _excalidraw(value)
    raise ArtifactError('Artifact format unsupported')


def list_artifacts(conn,project_id,scope_token,commit_sha,*,limit=MAX_LIST):
    _need(type(limit) is int and 1<=limit<=MAX_LIST,'Invalid artifact listing limit')
    budget=_budget(); root,identity=_scope(conn,project_id,scope_token,budget); commit=_commit(root,commit_sha,budget)
    accepted=[]; skipped=0
    for path,mode,typ,oid in _tree(root,commit,budget):
        kind=_kind(path)
        if kind is None: continue
        try: _safe_path(path)
        except ArtifactError: skipped+=1; continue
        if mode not in ('100644','100755') or typ!='blob': skipped+=1; continue
        accepted.append({'path':path,'kind':kind,'blob_oid':oid})
    info=_revision(conn,project_id,scope_token,root,identity,commit,budget)
    return dict(info,artifacts=accepted[:limit],omitted_count=max(0,len(accepted)-limit),unsafe_count=skipped)


def preview_artifact(conn,project_id,scope_token,commit_sha,path):
    path=_safe_path(path); kind=_kind(path); _need(kind is not None,'Artifact format unsupported')
    budget=_budget(); root,identity=_scope(conn,project_id,scope_token,budget); commit=_commit(root,commit_sha,budget)
    record=_record(root,commit,path,budget); raw=_blob(root,record,budget,IMAGE_LIMIT if kind=='image' else TEXT_LIMIT)
    preview=_preview(raw,path,kind)
    info=_revision(conn,project_id,scope_token,root,identity,commit,budget)
    editable = False
    if kind == 'mermaid' and info['stale'] is False:
        try:
            mermaid_source(preview); editable = True
        except ArtifactError:
            pass
    return dict(info,path=path,kind=kind,blob_oid=record[3],sha256=_hash(raw),bytes=len(raw),preview=preview,
                visual_editor_supported=editable)


@contextmanager
def _target(root,identity,path):
    """Exact regular owner-controlled tracked target; walk dirfds without links."""
    fd=os.open(str(root),os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        st=os.fstat(fd); _need((st.st_dev,st.st_ino)==identity and st.st_uid==os.getuid() and st.st_mode&0o022==0,'Repository identity changed')
        parts=path.split('/')
        for part in parts[:-1]:
            nxt=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd)
            os.close(fd); fd=nxt
            directory=os.fstat(fd)
            _need(directory.st_uid==os.getuid() and directory.st_mode&0o022==0,'Edit directory is not owner-controlled')
        directory=os.fstat(fd)
        _need(directory.st_uid==os.getuid() and directory.st_mode&0o022==0,'Edit directory is not owner-controlled')
        yield fd,parts[-1]
    finally: os.close(fd)


def _working(parent,name):
    fd=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=parent)
    try:
        st=os.fstat(fd)
        _need(stat.S_ISREG(st.st_mode) and st.st_nlink==1 and st.st_uid==os.getuid() and st.st_mode&0o022==0 and st.st_size<=TEXT_LIMIT,
              'Edit requires an owner-controlled regular file')
        with os.fdopen(os.dup(fd),'rb') as f: raw=f.read(TEXT_LIMIT+1)
        _need(len(raw)==st.st_size and len(raw)<=TEXT_LIMIT,'Working artifact changed')
        return st,raw
    finally: os.close(fd)


def _clean_index(root,commit,record,budget):
    _need(_head(root,budget)==commit,'Edit requires current selected commit')
    raw=_git(root,budget,'--literal-pathspecs','ls-files','--stage','-z','--',record[0],limit=8192)
    expected=(record[1]+' '+record[3]+' 0\t').encode('ascii')+record[0].encode('utf-8')+b'\0'
    _need(raw==expected,'Edit requires unchanged tracked index entry')


def _edit_plan(conn,pid,scope,commit,path,proposed):
    path=_safe_path(path); kind=_kind(path)
    _need(kind in ('markdown','mermaid','excalidraw') and type(proposed) is str,'Only supported text artifact edits permitted')
    try: new=proposed.encode('utf-8','strict')
    except UnicodeError: raise ArtifactError('Invalid proposed UTF-8') from None
    _need(len(new)<=TEXT_LIMIT,'Proposed artifact exceeds byte limit')
    budget=_budget(); root,identity=_scope(conn,pid,scope,budget); _commit(root,commit,budget)
    record=_record(root,commit,path,budget); old=_blob(root,record,budget,TEXT_LIMIT)
    _preview(old,path,kind); _preview(new,path,kind)
    _need(old!=new,'No artifact changes')
    _clean_index(root,commit,record,budget)
    try:
        with _target(root,identity,path) as (parent,name):
            st,working=_working(parent,name)
            _need(working==old and bool(st.st_mode&0o111)==(record[1]=='100755'),'Edit requires unchanged working artifact')
            file_identity=(st.st_dev,st.st_ino,st.st_mode&0o777)
    except OSError: raise ArtifactError('Edit target unavailable or unsafe') from None
    old_text=_text(old); new_text=_text(new)
    diff=''.join(line if line.endswith('\n') else line+'\n\\ No newline at end of file\n' for line in
                 difflib.unified_diff(old_text.splitlines(keepends=True),new_text.splitlines(keepends=True),fromfile='committed/'+path,tofile='proposed/'+path))
    _need(len(diff.encode('utf-8'))<=MAX_DIFF,'Artifact diff exceeds review limit')
    reviewed=_digest(['agenthq/artifact-edit/1',_store_binding(conn),pid,scope,commit,path,record[3],str(root),identity,file_identity,_hash(old),_hash(new),_hash(diff.encode('utf-8'))])
    return {'root':root,'identity':identity,'record':record,'file_identity':file_identity,'old':old,'new':new,
            'diff':diff,'review_digest':reviewed,'budget':budget}


def review_edit(conn,project_id,scope_token,commit_sha,path,proposed_text):
    plan=_edit_plan(conn,project_id,scope_token,commit_sha,path,proposed_text)
    return {'path':path,'commit':commit_sha,'blob_oid':plan['record'][3],'old_sha256':_hash(plan['old']),
            'new_sha256':_hash(plan['new']),'diff':plan['diff'],'review_digest':plan['review_digest'],'written':False}


# Visual authoring intentionally supports less than the read-only preview.
# Never send caller-provided Mermaid source or directives through this path.
EDITOR_NODES = 24
EDITOR_EDGES = 64
EDITOR_DIRECTIONS = frozenset(("TD", "TB", "LR", "RL", "BT"))
EDITOR_SHAPES = {"rectangle": ("[", "]"), "diamond": ("{", "}"), "rounded": ("(", ")")}
EDITOR_STYLES = {"arrow": "-->", "line": "---", "dotted": "-.->", "thick": "==>"}


def _editor_label(value, maximum, *, empty=False):
    value = _label(value, maximum)
    _need((value != "" or empty) and value == value.strip() and
          all(c.isprintable() and c not in '<>[]{}()|;%"\\`&#' for c in value) and
          not re.search(r'(?:https?:|javascript:|data:|file:|mailto:|ftp:)', value, re.I),
          "Unsupported visual label; use plain text only")
    return value


def mermaid_source(graph):
    """Serialize only a bounded declarative graph; reject extra fields/code."""
    _need(type(graph) is dict and set(graph) == {"format", "direction", "nodes", "edges", "external_assets"} and
          graph["format"] == "mermaid-graph" and graph["external_assets"] == "none" and
          type(graph["direction"]) is str and graph["direction"] in EDITOR_DIRECTIONS,
          "Invalid visual graph")
    nodes, edges = graph["nodes"], graph["edges"]
    _need(type(nodes) is list and 1 <= len(nodes) <= EDITOR_NODES and
          type(edges) is list and len(edges) <= EDITOR_EDGES, "Visual graph size limit")
    rows = ["flowchart " + graph["direction"]]
    ids = set()
    for node in nodes:
        _need(type(node) is dict and set(node) == {"id", "label", "shape"}, "Invalid visual node")
        ident, shape = node["id"], node["shape"]
        _need(type(ident) is str and _ID.fullmatch(ident) and ident not in ids and
              not ident.startswith(("click","style","classDef","class","linkStyle","subgraph","end")) and
              type(shape) is str and shape in EDITOR_SHAPES, "Invalid visual node")
        ids.add(ident)
        label = _editor_label(node["label"],160)
        opening, closing = EDITOR_SHAPES[shape]
        rows.append("    " + ident + opening + label + closing)
    for edge in edges:
        _need(type(edge) is dict and set(edge) == {"source", "target", "label", "style"} and
              type(edge["source"]) is str and type(edge["target"]) is str and
              edge["source"] in ids and edge["target"] in ids and
              type(edge["style"]) is str and edge["style"] in EDITOR_STYLES, "Invalid visual connection")
        label = _editor_label(edge["label"],120,empty=True)
        rows.append("    " + edge["source"] + " " + EDITOR_STYLES[edge["style"]] +
                    ( "|" + label + "|" if label else "") + " " + edge["target"])
    source = "\n".join(rows) + "\n"
    # Independent parser round trip preserves all supported declarations.
    _need(_mermaid(source) == graph, "Visual graph does not round trip")
    return source


def review_mermaid_graph(conn, project_id, scope_token, commit_sha, path, graph):
    _need(_kind(_safe_path(path)) == "mermaid", "Visual editing supports tracked Mermaid files only")
    original = preview_artifact(conn,project_id,scope_token,commit_sha,path)
    _need(original["stale"] is False, "Edit requires current selected commit")
    normalized = mermaid_source(graph)
    # Refuse source outside the strict visual subset rather than silently
    # dropping unsupported semantics from an existing document.
    mermaid_source(original["preview"])
    _need(original["preview"] != graph, "No visual changes")
    review = review_edit(conn,project_id,scope_token,commit_sha,path,normalized)
    return {"preview": _mermaid(normalized), "review": review,
            "proposal": {"schema":"agenthq.mermaid-proposal/v1","project_id":project_id,
                         "commit":commit_sha,"path":path,"graph":graph,"reviewed_digest":review["review_digest"]}}


def apply_edit(conn,project_id,scope_token,commit_sha,path,proposed_text,*,reviewed_digest,allow_owner=False):
    _need(allow_owner is True,'Explicit owner approval required')
    _need(type(reviewed_digest) is str and _HEX.fullmatch(reviewed_digest),'Exact review digest required')
    # Rebuild exact reviewed content and filesystem identity. Only trusted local
    # owner code may call this, never browser/model input. No git add/commit/push.
    plan=_edit_plan(conn,project_id,scope_token,commit_sha,path,proposed_text)
    _need(hmac.compare_digest(reviewed_digest,plan['review_digest']),'Artifact review changed')
    root,identity,record=plan['root'],plan['identity'],plan['record']; replaced=False
    _need(not conn.in_transaction,'Edit requires an independent workspace transaction')
    conn.execute('BEGIN IMMEDIATE')
    try:
        with _target(root,identity,path) as (parent,name):
            st,working=_working(parent,name)
            _need((st.st_dev,st.st_ino,st.st_mode&0o777)==plan['file_identity'] and working==plan['old'],'Artifact changed after review')
            temp='.agenthq-edit-'+secrets.token_hex(16)
            fd=os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=parent)
            try:
                with os.fdopen(fd,'wb') as out:
                    os.fchmod(out.fileno(),st.st_mode&0o777); out.write(plan['new']); out.flush(); os.fsync(out.fileno())
                now,raw=_working(parent,name)
                _need((now.st_dev,now.st_ino,now.st_mode&0o777)==plan['file_identity'] and raw==working,'Artifact changed after review')
                _revision(conn,project_id,scope_token,root,identity,commit_sha,plan['budget'])
                _clean_index(root,commit_sha,record,plan['budget'])
                with _target(root,identity,path) as (verify_parent,verify_name):
                    parent_now=os.fstat(verify_parent); parent_original=os.fstat(parent)
                    target_now,target_raw=_working(verify_parent,verify_name)
                    _need((parent_now.st_dev,parent_now.st_ino)==(parent_original.st_dev,parent_original.st_ino) and
                          (target_now.st_dev,target_now.st_ino,target_now.st_mode&0o777)==plan['file_identity'] and target_raw==working,
                          'Artifact path changed after review')
                # POSIX rename is atomic, but cannot CAS a hostile same-UID
                # concurrent writer. Owner must ensure exclusive checkout use.
                os.replace(temp,name,src_dir_fd=parent,dst_dir_fd=parent); replaced=True
                os.fsync(parent)
            finally:
                try: os.unlink(temp,dir_fd=parent)
                except FileNotFoundError: pass
    except OSError:
        raise ArtifactError('Artifact write durability uncertain' if replaced else 'Artifact write failed') from None
    finally:
        conn.rollback()  # lock only; no authority or state mutation in SQLite
    return {'path':path,'commit':commit_sha,'new_sha256':_hash(plan['new']),'written':True,'committed':False}
