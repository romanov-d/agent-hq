"""Owner-invoked, foreground preview of a declared static Git snapshot.

Not a project server, a general HTML renderer, or an authentication service.
No browser, worker or agent command dispatch; the local OS account is trusted.
"""
import argparse
from contextlib import closing
from html import escape
from html.parser import HTMLParser
import json
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import socket
import sqlite3
import stat
import sys
import time

from . import artifact_workbench as artifact, project_picker, workspace_context

MAX_FILES=24
MAX_BYTES=8*1024*1024
MAX_FILE=2*1024*1024
MAX_HTML=128*1024
MAX_REQUESTS=128
MAX_HEADERS=8192
PATH=re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*(?:/[A-Za-z0-9_][A-Za-z0-9_.-]*)*\Z")
MIMES={".html":"text/html; charset=utf-8",".htm":"text/html; charset=utf-8",
       ".css":"text/css; charset=utf-8",".png":"image/png",".jpg":"image/jpeg",
       ".jpeg":"image/jpeg",".gif":"image/gif",".webp":"image/webp",
       ".woff":"font/woff",".woff2":"font/woff2"}
VOID={"img","link","meta","br","hr","wbr","col"}
TAGS=VOID|set("html head title body main article section header footer aside nav div span h1 h2 h3 h4 h5 h6 p pre code blockquote strong em b i small s u mark sub sup ul ol li dl dt dd figure figcaption table caption thead tbody tfoot tr td th colgroup time abbr kbd samp address style".split())
GLOBAL=set("id class style title lang dir role tabindex hidden".split())
CSP=("default-src 'none'; script-src 'none'; style-src 'self' 'unsafe-inline'; "
     "img-src 'self'; font-src 'self'; connect-src 'none'; form-action 'none'; "
     "frame-src 'none'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; sandbox")


class PreviewError(ValueError):
    """Fixed error; never echo file contents, arbitrary paths or HTTP requests."""


def require(ok,message):
    if not ok:raise PreviewError(message)


def path_value(value):
    # Only explicitly declared, non-hidden, non-credential-like display paths.
    require(type(value) is str and len(value)<=180 and PATH.fullmatch(value) and
            not any(part in (".","..") for part in value.split("/")) and
            not any(word in value.lower() for word in ("secret","credential","password","token")),
            "unsafe preview path")
    return artifact._safe_path(value)


class StaticHTML(HTMLParser):
    """Re-serialize a narrow HTML subset; reject rather than execute active markup."""

    def __init__(self,entry,paths):
        super().__init__(convert_charrefs=True)
        self.entry=entry
        self.paths=paths
        self.stack=[]
        self.output=["<!doctype html>"]

    def handle_decl(self,decl):
        require(decl.lower()=="doctype html","unsupported HTML declaration")

    def unknown_decl(self,decl):
        raise PreviewError("unsupported HTML declaration")

    def handle_pi(self,data):
        raise PreviewError("unsupported HTML directive")

    def handle_comment(self,data):pass

    def handle_data(self,data):
        if self.stack and self.stack[-1]=="style":
            require("<" not in data,"unsupported inline stylesheet")
            self.output.append(data)
        else:self.output.append(escape(data,quote=False))

    def _asset(self,value,extensions):
        path_value(value)
        resolved=str(PurePosixPath(self.entry).parent/PurePosixPath(value))
        require(resolved in self.paths and PurePosixPath(resolved).suffix.lower() in extensions,
                "reference must identify a declared relative static asset")
        return value

    def handle_starttag(self,tag,attrs):
        require(tag in TAGS and len(self.stack)<64 and len(attrs)<=32,"unsupported preview HTML element")
        values=dict(attrs)
        require(len(values)==len(attrs),"duplicate HTML attribute")
        if tag=="meta":
            require(set(values)=={"charset"} and values.get("charset","").lower()=="utf-8" or
                    set(values)=={"name","content"} and values.get("name","").lower() in ("viewport","theme-color","description"),
                    "unsupported HTML metadata")
        if tag=="link":
            require(set(values)=={"rel","href"} and values["rel"]=="stylesheet","only declared stylesheets are allowed")
            self._asset(values["href"],{".css"})
        if tag=="img":
            require("src" in values,"image source must be declared")
            self._asset(values["src"],{".png",".jpg",".jpeg",".gif",".webp"})
        permitted={"img":{"src","alt","height","width"},"link":{"href","rel"},"meta":{"charset","name","content"},
                   "td":{"colspan","rowspan"},"th":{"colspan","rowspan","scope"},"col":{"span"},"time":{"datetime"}}
        clean=[]
        for name,value in attrs:
            require(name in GLOBAL or name in permitted.get(tag,set()) or re.fullmatch(r"(?:aria|data)-[a-z0-9_-]{1,40}",name),
                    "unsupported HTML attribute")
            if value is None:
                require(name=="hidden","unsupported empty attribute")
                clean.append(name);continue
            require(len(value)<=4096 and not any(ord(x)<32 and x not in "\t\r\n" for x in value),"invalid HTML attribute")
            clean.append(name+'="'+escape(value,quote=True)+'"')
        self.output.append("<"+tag+(" "+" ".join(clean) if clean else "")+">")
        if tag not in VOID:self.stack.append(tag)

    def handle_startendtag(self,tag,attrs):
        require(tag in VOID,"unsupported self-closing HTML element")
        self.handle_starttag(tag,attrs)

    def handle_endtag(self,tag):
        require(self.stack and self.stack[-1]==tag,"HTML tags must be explicitly balanced")
        self.stack.pop();self.output.append("</"+tag+">")

    def render(self,raw):
        try:self.feed(raw.decode("utf-8","strict"));self.close()
        except (UnicodeError,TypeError,AttributeError):
            raise PreviewError("invalid UTF-8 or HTML") from None
        require(not self.stack,"HTML tags must be explicitly balanced")
        result="".join(self.output).encode("utf-8")
        require(len(result)<=MAX_FILE,"preview HTML exceeds limit")
        return result


def prepare(conn,pid,token,commit,entry,files):
    entry=path_value(entry)
    require(type(files) is list and 1<=len(files)<=MAX_FILES,"declare one to 24 display files")
    paths=[path_value(p) for p in files]
    require(len(paths)==len(set(paths)) and entry in paths and Path(entry).suffix.lower() in (".html",".htm"),
            "declare one exact HTML entry and unique files")
    require(all(Path(p).suffix.lower() in MIMES and (p==entry or Path(p).suffix.lower() not in (".html",".htm")) for p in paths),
            "only one HTML entry, CSS, raster images and fonts are supported")
    budget=artifact._budget()
    root,ident=artifact._scope(conn,pid,token,budget)
    commit=artifact._commit(root,commit,budget)
    data={};blobs=[];total=0
    for p in paths:
        record=artifact._record(root,commit,p,budget)
        raw=artifact._blob(root,record,budget,MAX_HTML if p==entry else MAX_FILE)
        total+=len(raw)
        require(total<=MAX_BYTES,"static preview bundle exceeds limit")
        if p==entry or Path(p).suffix.lower()==".css":
            try:decoded=raw.decode("utf-8","strict")
            except UnicodeError:raise PreviewError("HTML and stylesheet must be UTF-8") from None
            require(not workspace_context._SECRET.search(decoded),"credential-like text excluded from preview")
            content=StaticHTML(entry,set(paths)).render(raw) if p==entry else raw
        else:content=raw
        data[p]=(MIMES[Path(p).suffix.lower()],content)
        blobs.append({"path":p,"blob":record[3],"source_sha256":artifact._hash(raw),
                      "served_sha256":artifact._hash(content)})
    require(sum(len(content) for _,content in data.values())<=MAX_BYTES,"served static preview bundle exceeds limit")
    revision=artifact._revision(conn,pid,token,root,ident,commit,budget)

    def guard():
        try:
            row=project_picker.require_scope(conn,pid,token)
            info=root.lstat()
            return row["path"]==str(root) and (info.st_dev,info.st_ino)==ident and stat.S_ISDIR(info.st_mode)
        except (OSError,ValueError,sqlite3.Error):return False

    return data,dict(revision,files=blobs,mode="static_markup_projection"),guard


def _response(sock,code,body=b"",mime="text/plain; charset=utf-8",head=False):
    reason={200:"OK",400:"Bad Request",403:"Forbidden",404:"Not Found",405:"Method Not Allowed"}.get(code,"Bad Request")
    headers=(f"HTTP/1.1 {code} {reason}\r\nContent-Type: {mime}\r\nContent-Length: {len(body)}\r\n"
             f"Content-Security-Policy: {CSP}\r\n"
             "X-Content-Type-Options: nosniff\r\nX-Frame-Options: DENY\r\n"
             "Referrer-Policy: no-referrer\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n")
    sock.sendall(headers.encode("ascii")+(b"" if head else body))


def _request(sock,deadline,port,prefix,data,guard):
    raw=b""
    # Every client gets a small absolute header budget, even if it drips bytes.
    end=min(deadline,time.monotonic()+1)
    while b"\r\n\r\n" not in raw:
        left=end-time.monotonic()
        if left<=0 or len(raw)>=MAX_HEADERS:return
        sock.settimeout(left)
        chunk=sock.recv(min(1024,MAX_HEADERS-len(raw)))
        if not chunk:return
        raw+=chunk
    block,extra=raw.split(b"\r\n\r\n",1)
    if extra:return
    lines=block.split(b"\r\n")
    match=re.fullmatch(rb"(GET|HEAD) ([!-~]{1,512}) HTTP/1\.[01]",lines[0])
    if not match:return
    headers={}
    for line in lines[1:]:
        item=re.fullmatch(rb"([A-Za-z0-9-]+):[ \t]*([\x20-\x7e\t]*)",line)
        if not item:return
        key,val=item[1].lower(),item[2].strip()
        if key in headers:return
        headers[key]=val
    sock.settimeout(max(.001,min(.5,deadline-time.monotonic())))
    if time.monotonic()>=deadline:return
    if not guard():return "scope_changed"
    if headers.get(b"host")!=f"127.0.0.1:{port}".encode() or b"transfer-encoding" in headers or headers.get(b"content-length",b"0")!=b"0":
        _response(sock,403);return
    target=match[2].decode("ascii")
    if not target.startswith(prefix) or target[len(prefix):] not in data:
        _response(sock,404,head=match[1]==b"HEAD");return
    mime,body=data[target[len(prefix):]]
    _response(sock,200,body,mime,head=match[1]==b"HEAD")


def serve(data,entry,guard,seconds,announce):
    """Only one foreground loop. No child processes, background thread or app server."""
    require(type(seconds) is int and 1<=seconds<=120,"preview duration must be 1 to 120 seconds")
    prefix="/"+secrets.token_urlsafe(24)+"/"
    deadline=time.monotonic()+seconds
    with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1",0));listener.listen(8)
        port=listener.getsockname()[1]
        announce(f"http://127.0.0.1:{port}{prefix}{entry}")
        for _ in range(MAX_REQUESTS):
            while time.monotonic()<deadline:
                if not guard():return "scope_changed"
                listener.settimeout(min(.2,max(.001,deadline-time.monotonic())))
                try:client,_=listener.accept();break
                except socket.timeout:continue
            else:return "expired"
            with client:
                if not guard():return "scope_changed"
                try:
                    if _request(client,deadline,port,prefix,data,guard)=="scope_changed":return "scope_changed"
                except OSError:pass
        return "request_limit"


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db",required=True)
    parser.add_argument("--project-id",required=True,type=int)
    parser.add_argument("--project-token",required=True)
    parser.add_argument("--commit",required=True)
    parser.add_argument("--entry",required=True)
    parser.add_argument("--file",required=True,action="append")
    parser.add_argument("--seconds",type=int,default=60)
    parser.add_argument("--allow-local-preview",action="store_true")
    args=parser.parse_args(argv)
    try:
        require(args.allow_local_preview and sys.stdin.isatty() and sys.stdout.isatty(),
                "use an explicitly approved local interactive terminal")
        require(1<=args.seconds<=120,"preview duration must be 1 to 120 seconds")
        db=Path(args.db)
        require(db.is_absolute() and db.resolve(strict=True)==db and stat.S_ISREG(db.lstat().st_mode),
                "select the existing absolute workspace database")
        db_stat=db.stat()
        with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True,timeout=.2)) as conn:
            conn.row_factory=sqlite3.Row
            data,revision,scope_guard=prepare(conn,args.project_id,args.project_token,args.commit,args.entry,args.file)
            def guard():
                try:
                    now=db.lstat()
                    return (now.st_dev,now.st_ino)==(db_stat.st_dev,db_stat.st_ino) and scope_guard()
                except OSError:return False
            print(json.dumps(revision,indent=2),flush=True)
            def announce(url):
                print("Open this private local URL; expires in %d seconds:\n%s"%(args.seconds,url),flush=True)
            reason=serve(data,args.entry,guard,args.seconds,announce)
            print("Preview closed: "+reason,flush=True)
    except KeyboardInterrupt:
        print("\nPreview closed.",flush=True)
    except (PreviewError,artifact.ArtifactError,sqlite3.Error,OSError,ValueError):
        print("Preview refused or unavailable. Check approved scope, snapshot, supported HTML and local terminal.",file=sys.stderr)
        return 2
    return 0


if __name__=="__main__":
    raise SystemExit(main())
