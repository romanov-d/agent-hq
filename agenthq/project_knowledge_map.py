"""Bounded architecture map from exact, explicitly selected committed sources.

Recorded = a syntactic declaration in source, not a runtime fact. Inferred =
heuristic candidate or path grouping. No execution, network or raw source.
"""
import ast
import posixpath
import re
from pathlib import PurePosixPath

from . import artifact_workbench as a

MAX_SOURCES=32
MAX_SOURCE_BYTES=48*1024
MAX_TOTAL_BYTES=384*1024
MAX_NODES=200
MAX_EDGES=300
_JS=frozenset(('.js','.jsx','.ts','.tsx','.mjs','.cjs'))
_PACKAGE=re.compile(r'(?:@[a-zA-Z0-9._-]{1,80}/)?[a-zA-Z0-9._-]{1,100}\Z')
_JS_IMPORT=re.compile(r'''^\s*(?:import\s+(?:[^;'"`]+?\s+from\s+)?|export\s+[^;'"`]+?\s+from\s+)['"](\.{1,2}/[^'"`\r\n]{1,256})['"]\s*;?\s*(?://.*)?$''')


def _type(path):
    p=PurePosixPath(path)
    if p.name=='package.json': return 'package-manifest'
    kind=a._kind(path)
    if kind=='mermaid': return 'diagram'
    if kind=='markdown': return 'documentation'
    if kind=='excalidraw': return 'canvas'
    if p.suffix.lower()=='.py': return 'python'
    if p.suffix.lower() in _JS: return 'javascript-candidate'
    return None


def _priority(path):
    kind=_type(path)
    return ({'package-manifest':0,'diagram':1,'documentation':2,'canvas':3,'python':4,'javascript-candidate':5}.get(kind,9),path)


def _safe_relative(base,value):
    if type(value) is not str or '\\' in value or not value.startswith(('./','../')): return None
    candidate=posixpath.normpath(posixpath.join(base,value))
    if candidate.startswith('../') or candidate in ('.','..') or candidate.startswith('/'): return None
    try: return a._safe_path(candidate)
    except a.ArtifactError: return None


def _resolve(candidates,tracked):
    found=[]
    for value in candidates:
        if value in tracked and value not in found: found.append(value)
    return found[0] if len(found)==1 else None


def _python_targets(path,module,level,tracked):
    bits=(module or '').split('.') if module else []
    if any(not x.isidentifier() for x in bits): return None
    if level:
        parent=PurePosixPath(path).parent.parts
        ascend=level-1
        if ascend>len(parent): return None
        root='/'.join(parent[:len(parent)-ascend] if ascend else parent)
        prefixes=[posixpath.join(root,*bits)]
    else:
        if not bits: return None
        name='/'.join(bits)
        prefixes=[name,'src/'+name]
    candidates=[]
    for prefix in prefixes:
        if prefix:
            candidates.extend((prefix+'.py',prefix+'/__init__.py'))
    return _resolve(candidates,tracked)


def _js_target(path,value,tracked):
    prefix=_safe_relative(posixpath.dirname(path),value)
    if not prefix: return None
    candidates=[prefix]
    if not PurePosixPath(prefix).suffix:
        for suffix in sorted(_JS): candidates.extend((prefix+suffix,prefix+'/index'+suffix))
    return _resolve(candidates,tracked)


def build_map(conn,project_id,scope_token,commit_sha,*,paths=None,limit=MAX_SOURCES):
    """Return source-linked graph and explicit missing/stale coverage.

    `paths` is an optional bounded selection of exact supported tracked files;
    otherwise choose a deterministic capped subset. Never reads untracked
    source or returns raw code. Unresolved/unsupported inputs are gaps.
    """
    a._need(type(limit) is int and 1<=limit<=MAX_SOURCES,'Invalid architecture source limit')
    budget=a._budget(); root,identity=a._scope(conn,project_id,scope_token,budget); commit=a._commit(root,commit_sha,budget)
    tracked={}; unsafe=0; eligible={}
    for rec in a._tree(root,commit,budget):
        path,mode,kind,oid=rec
        try: a._safe_path(path)
        except a.ArtifactError: unsafe+=1; continue
        if mode not in ('100644','100755') or kind!='blob':
            unsafe+=1; continue
        tracked[path]=rec
        if _type(path): eligible[path]=rec
    if paths is None:
        selected=sorted(eligible,key=_priority)[:limit]
    else:
        a._need(type(paths) is list and 1<=len(paths)<=limit and all(type(p) is str for p in paths) and len(set(paths))==len(paths),
                'Select unique bounded source paths')
        selected=[]
        for path in paths:
            path=a._safe_path(path); a._need(path in eligible,'Selected architecture source unavailable or unsupported'); selected.append(path)
    nodes={}; edges=[]; edge_keys=set(); observed=[]; omitted_edges=0; missing=[]; unresolved=0; total=0
    def evidence(path,line,method):
        rec=tracked[path]
        return {'path':path,'blob_oid':rec[3],'commit':commit,'line':line,'method':method}
    def add_node(id,label,kind,path=None,coverage='observed'):
        if id in nodes: return True
        if len(nodes)>=MAX_NODES: return False
        item={'id':id,'label':label,'kind':kind,'coverage':coverage}
        if path is not None: item['source']=evidence(path,None,'tracked-path')
        nodes[id]=item; return True
    def file_node(path,coverage='source-not-inspected'):
        return add_node('file:'+path,path,'file',path,coverage)
    def add_edge(src,dst,relation,confidence,ev):
        nonlocal omitted_edges
        if src not in nodes or dst not in nodes: omitted_edges+=1; return
        key=(src,dst,relation,confidence,ev['path'],ev['line'],ev['method'])
        if key in edge_keys: return
        if len(edges)>=MAX_EDGES: omitted_edges+=1; return
        edge_keys.add(key); edges.append({'source':src,'target':dst,'relation':relation,'confidence':confidence,'evidence':ev})
    # Preserve node budget for every explicitly selected source before adding
    # inferred groups, imports or potentially numerous declared dependencies.
    for path in selected: file_node(path)
    for path in selected:
        kind=_type(path); rec=tracked[path]
        try:
            left=MAX_TOTAL_BYTES-total
            a._need(left>0,'Architecture source byte budget exhausted')
            raw=a._blob(root,rec,budget,min(MAX_SOURCE_BYTES,left)); total+=len(raw)
            text=a._text(raw,MAX_SOURCE_BYTES)
        except a.ArtifactError:
            missing.append({'path':path,'reason':'source-unavailable-oversized-or-excluded'}); continue
        try:
            if kind=='python':
                parsed=ast.parse(text,filename='committed-source',mode='exec')
                for obj in ast.walk(parsed):
                    if isinstance(obj,ast.Import):
                        imports=[(n.name,0) for n in obj.names]
                    elif isinstance(obj,ast.ImportFrom):
                        imports=[(obj.module,obj.level)] if obj.module else [(n.name,obj.level) for n in obj.names]
                    else: continue
                    for module,level in imports:
                        target=_python_targets(path,module,level,tracked)
                        if target is None: unresolved+=1; continue
                        file_node(target); add_edge('file:'+path,'file:'+target,'declared-python-import','recorded',evidence(path,obj.lineno,'python-ast-static-import'))
            elif kind=='javascript-candidate':
                # No JS parser dependency: anchored lexical candidates only.
                # Never claim syntax/runtime verification, even when resolved.
                for num,line in enumerate(text.splitlines(),1):
                    m=_JS_IMPORT.fullmatch(line)
                    if not m: continue
                    target=_js_target(path,m[1],tracked)
                    if target is None: unresolved+=1; continue
                    file_node(target); add_edge('file:'+path,'file:'+target,'possible-relative-import','inferred',evidence(path,num,'js-lexical-candidate-not-parser-verified'))
            elif kind=='package-manifest':
                parsed=a._json(text); a._need(type(parsed) is dict,'Invalid package declaration')
                fields=('dependencies','devDependencies','peerDependencies','optionalDependencies')
                a._need(all(type(parsed.get(field,{})) is dict for field in fields),'Invalid package dependency declaration')
                for field in fields:
                    values=parsed.get(field,{})
                    for name,version in sorted(values.items()):
                        if type(name) is not str or not _PACKAGE.fullmatch(name) or type(version) is not str:
                            unresolved+=1; continue
                        dep='package:'+name
                        add_node(dep,name,'declared-package',coverage='declared-not-installed')
                        add_edge('file:'+path,dep,'declared-'+field,'recorded',evidence(path,None,'package-json-field:'+field))
            elif kind=='diagram':
                graph=a._mermaid(text)
                for n in graph['nodes']:
                    ident='diagram:'+path+'#'+n['id']
                    add_node(ident,n['label'],'documented-component',path,'diagram-declaration-not-runtime')
                    add_edge('file:'+path,ident,'declares-diagram-node','recorded',evidence(path,None,'mermaid-flowchart-declaration'))
                for e in graph['edges']:
                    add_edge('diagram:'+path+'#'+e['source'],'diagram:'+path+'#'+e['target'],'documented-diagram-edge','recorded',evidence(path,None,'mermaid-flowchart-edge-not-runtime'))
            elif kind in ('documentation','canvas'):
                # Validate actual supported artifact. No free-text architecture
                # claims or LLM interpretation; documentation presence only.
                a._preview(raw,path,a._kind(path))
            nodes['file:'+path]['coverage']='source-inspected'
            observed.append(evidence(path,None,kind))
        except (a.ArtifactError,SyntaxError,ValueError,TypeError,RecursionError):
            missing.append({'path':path,'reason':'unsupported-or-invalid-source'}); continue
        # Explicitly inferred component grouping from the directory path. Not
        # a claim about a service, deployed process, dependency or data flow.
        dirname=posixpath.dirname(path)
        group=dirname.split('/')[0] if dirname else '(root)'
        group_id='group:'+group
        add_node(group_id,group,'path-group',coverage='inferred-directory-convention')
        add_edge(group_id,'file:'+path,'path-group-membership','inferred',evidence(path,None,'relative-directory-name'))
    info=a._revision(conn,project_id,scope_token,root,identity,commit,budget)
    coverage={'eligible_sources':len(eligible),'selected_sources':len(selected),'inspected_sources':len(observed),
              'not_selected':max(0,len(eligible)-len(selected)),'excluded_unsafe_tree_entries':unsafe,
              'unresolved_candidates':unresolved,'omitted_edges':omitted_edges,'source_bytes':total,
              'source_byte_limit':MAX_TOTAL_BYTES,'source_limit':limit,'node_limit':MAX_NODES,'edge_limit':MAX_EDGES,
              'missing':missing,'sources':observed,'runtime_verified':False,
              'gaps':['Static declarations only; no runtime/deployment validation','Computed imports, dynamic calls and cross-language connections may be absent',
                      'JavaScript imports are lexical candidates, not parser-verified','Documentation diagrams are authored declarations, not observed runtime links']}
    return dict(info,nodes=list(nodes.values()),edges=edges,coverage=coverage,
                confidence_labels={'recorded':'Source declaration at this commit; not runtime proof','inferred':'Heuristic candidate; not verified'})
