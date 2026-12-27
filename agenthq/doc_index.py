"""Deterministic, bounded documentation index from exact Git blobs. Never imports code."""
import ast
import re
from pathlib import Path
from .review_git import trees, git, commit
from .review_reports import canonical, digest
from .project_picker import require_scope

BLOB_LIMIT=128*1024
FILE_LIMIT=180
TOTAL_LIMIT=4*1024*1024
SYMBOL_LIMIT=3000
MARKER=re.compile(r"agenthq:symbol ([A-Za-z0-9_./-]{1,240})::([A-Za-z_][A-Za-z0-9_.]{0,180})")


def signature(node):
    # Exclude bodies and locations; hash defaults/annotations without exposing
    # their contents. Include async, roles and class bases.
    if isinstance(node,ast.ClassDef):
        value={"kind":"class","bases":[ast.dump(x) for x in node.bases]}
    else:
        value={"kind":"async" if isinstance(node,ast.AsyncFunctionDef) else "function",
               "args":ast.dump(node.args),"returns":ast.dump(node.returns) if node.returns else None}
    return digest(canonical(value))


def source_candidates(records):
    for path,member in sorted(records.items()):
        mode,kind,blob=member
        if mode not in ("100644","100755") or kind!="blob" or not path.endswith((".py",".md")):
            continue
        if any(s in path.lower() for s in ("secret","credential",".env","private","vendor/","node_modules/")):
            continue
        yield path,blob


def index(repo,sha):
    commit(repo,sha)
    symbols={};refs=[];docs={};skips=[];files=0;total=0
    records=trees(repo,sha)
    candidates=list(source_candidates(records))
    for path,blob in candidates:
        if files>=FILE_LIMIT:
            skips.append("file budget reached");break
        size=int(git(repo,"cat-file","-s",blob))
        if size>BLOB_LIMIT or total+size>TOTAL_LIMIT:
            skips.append(path+": size budget");continue
        raw=git(repo,"cat-file","blob",blob)
        if len(raw)!=size:
            raise ValueError("unexpected Git blob size")
        files+=1;total+=size
        try:
            content=raw.decode("utf-8")
        except UnicodeDecodeError:
            skips.append(path+": unsupported encoding");continue
        if path.endswith(".md"):
            docs[path]=blob
            for line,text in enumerate(content.splitlines(),1):
                for match in MARKER.finditer(text):
                    refs.append({"document":path,"line":line,"target":match[1]+"::"+match[2]})
        else:
            try:module=ast.parse(content)
            except (SyntaxError,ValueError):
                skips.append(path+": unsupported syntax");continue
            def add(node,name):
                if len(symbols)>=SYMBOL_LIMIT:
                    return
                key=path+"::"+name
                if key in symbols:
                    skips.append(path+": duplicate definition "+name)
                    return
                symbols[key]={"path":path,"name":name,"line":node.lineno,"kind":type(node).__name__,
                              "signature":signature(node),"blob":blob}
            for node in module.body:
                if isinstance(node,(ast.ClassDef,ast.FunctionDef,ast.AsyncFunctionDef)) and not node.name.startswith("_"):
                    add(node,node.name)
                    if isinstance(node,ast.ClassDef):
                        for method in node.body:
                            if isinstance(method,(ast.FunctionDef,ast.AsyncFunctionDef)) and not method.name.startswith("_"):
                                add(method,node.name+"."+method.name)
    if len(symbols)>=SYMBOL_LIMIT:skips.append("symbol budget reached")
    return {"schema":1,"commit":sha,"language":"Python AST; Markdown explicit markers","files":files,
            "symbols":symbols,"refs":refs,"docs":docs,"incomplete":bool(skips),"skipped":skips[:100],
            "scope_note":"No claims about other languages, prose correctness, deployment or execution."}


def compare(base,head):
    changes=[]
    for ref in base["refs"]:
        key=ref["target"]; old=base["symbols"].get(key);new=head["symbols"].get(key)
        if not new:
            changes.append(dict(ref,reason="symbol missing at candidate"))
        elif old and old["signature"]!=new["signature"]:
            changes.append(dict(ref,reason="documented API signature changed; review required"))
    base_refs={(r["document"],r["target"]) for r in base["refs"]}
    head_refs={(r["document"],r["target"]) for r in head["refs"]}
    for doc,key in sorted(base_refs-head_refs):
        changes.append({"document":doc,"target":key,"reason":"documented reference removed; review required"})
    for ref in head["refs"]:
        if ref["target"] not in head["symbols"]:
            row=dict(ref,reason="candidate reference unresolved")
            if row not in changes:changes.append(row)
    return {"base":base["commit"],"head":head["commit"],"drift":changes,
            "status":"partial" if base["incomplete"] or head["incomplete"] else ("review" if changes else "clean" if base["refs"] or head["refs"] else "unindexed"),
            "limits":head["scope_note"],"previous_skips":base["skipped"],"candidate_skips":head["skipped"]}


def scoped(conn,project,token,base,head):
    row=require_scope(conn,project,token)
    if not row["path"]:
        raise ValueError("project has no registered repository")
    repo=Path(row["path"])
    if not repo.is_absolute() or not repo.is_dir() or repo.resolve()!=repo or git(str(repo),"rev-parse","--show-toplevel").decode().strip()!=str(repo):
        raise ValueError("registered canonical repository unavailable")
    # require_scope and the immutable object IDs are the reviewed read boundary.
    old=index(row["path"],base)
    new=index(row["path"],head)
    require_scope(conn,project,token)
    return {"index":new,"drift":compare(old,new)}



def markdown(index):
    lines=["# AutoWiki", "", "Git commit: `"+index["commit"]+"`","",index["scope_note"],""]
    if index["incomplete"]:
        lines += ["Partial index; see skipped sources in the JSON report.",""]
    for row in sorted(index["symbols"].values(),key=lambda x:(x["path"],x["line"])):
        # URI encode path punctuation; never add a scheme or absolute URL.
        from urllib.parse import quote
        lines.append("- `"+row["name"]+"` ("+row["kind"]+") — ["+
                     row["path"].replace("[",r"\[").replace("]",r"\]")+":"+str(row["line"])+"]("+
                     quote(row["path"],safe="/") +"#L"+str(row["line"])+")")
    return "\n".join(lines)
