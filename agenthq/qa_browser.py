"""Opt-in browser QA on exact committed, declared static bundles. No app build or remote HTTP."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from . import owned_lifecycle
from .review_git import git, require, trees
from .review_reports import canonical, digest, keys, load, read, summarize
from .qa_receipts import write_json

TYPES={".html":"text/html; charset=utf-8",".htm":"text/html; charset=utf-8",
       ".css":"text/css; charset=utf-8",".js":"application/javascript; charset=utf-8",
       ".mjs":"application/javascript; charset=utf-8",".json":"application/json",
       ".svg":"image/svg+xml",".png":"image/png",".jpg":"image/jpeg",".jpeg":"image/jpeg",
       ".webp":"image/webp",".woff":"font/woff",".woff2":"font/woff2"}
SAFE=re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*(?:/[A-Za-z0-9_][A-Za-z0-9_.-]*)*")
ENV=("HOME","PATH","TMPDIR","TMP","TEMP","LANG","LC_ALL","XDG_CACHE_HOME","PLAYWRIGHT_MODULE",
     "AXE_CORE_MODULE","PNGJS_MODULE","PLAYWRIGHT_BROWSERS_PATH")


def validate(spec):
    keys(spec,("schema","entry","files","matrix"))
    require(spec["schema"]=="agenthq.qa.browser/1","unknown browser manifest")
    files=spec["files"]
    require(isinstance(files,list) and 1<=len(files)<=64 and all(isinstance(p,str) and len(p)<=200 and SAFE.fullmatch(p) and
            Path(p).suffix.lower() in TYPES and not any(x.lower() in p.lower() for x in ("secret","credential","token","password")) for p in files) and len(set(files))==len(files),"declare unique safe static files")
    require(spec["entry"] in files and Path(spec["entry"]).suffix.lower() in (".html",".htm"),"entry must be a declared HTML file")
    matrix=spec["matrix"]
    require(isinstance(matrix,list) and 1<=len(matrix)<=6,"matrix requires one to six cases")
    seen=set()
    for case in matrix:
        keys(case,("browser","width","height","theme"),("axe","keyboard","min_input_height"))
        require(case["browser"] in ("chromium","webkit") and case["theme"] in ("light","dark") and
                type(case["width"]) is int and 320<=case["width"]<=1920 and type(case["height"]) is int and 320<=case["height"]<=1800,"invalid viewport")
        require(case.get("axe",True) is True,"a11y must be requested, never silently skipped")
        # Other field grammar is verified by the existing Visual Proof runner.
        key=canonical(case);require(key not in seen,"duplicate browser case");seen.add(key)


def bundle(repo, sha, files):
    entries=trees(repo,sha);data={};used=0;provenance=[]
    for path in files:
        row=entries.get(path)
        require(row and row[0] in ("100644","100755"),"declared file is missing or not an ordinary committed blob")
        value=git(repo,"cat-file","blob",row[2])
        used+=len(value);require(len(value)<=2*1024*1024 and used<=12*1024*1024,"static bundle limit exceeded")
        data["/"+path]=(value,TYPES[Path(path).suffix.lower()])
        provenance.append({"path":path,"blob":row[2],"sha256":digest(value)})
    return data,provenance


_CASE_TIMEOUT = 55


class _BrowserIncomplete(ValueError):
    """A case did not produce trustworthy native evidence."""

    def __init__(self, reason, *, stop_matrix=False):
        super().__init__(reason)
        self.stop_matrix=stop_matrix


def execute(args,env,cwd):
    # Never reap before deciding whether a timeout needs an owned-group stop.
    try:
        owned_lifecycle.child_preflight()
    except owned_lifecycle.LifecycleError:
        raise _BrowserIncomplete("browser process ownership unavailable",stop_matrix=True) from None
    p=subprocess.Popen(args,cwd=str(cwd),env=env,stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
    try:
        code=owned_lifecycle.wait_exit(p,_CASE_TIMEOUT)
    except owned_lifecycle.LifecycleError:
        raise _BrowserIncomplete("browser cleanup unconfirmed",stop_matrix=True) from None
    except BaseException as exc:
        try:
            owned_lifecycle.stop_group(p)
        except (OSError,ValueError,subprocess.SubprocessError):
            raise _BrowserIncomplete("browser cleanup unconfirmed",stop_matrix=True) from None
        if isinstance(exc,subprocess.TimeoutExpired):
            raise _BrowserIncomplete("browser timed out; no verification") from None
        raise
    try:
        return owned_lifecycle.reap_exit(p,code,2)
    except (OSError,ValueError,subprocess.SubprocessError):
        raise _BrowserIncomplete("browser cleanup unconfirmed",stop_matrix=True) from None


def run(c, spec, out):
    validate(spec)
    node=shutil.which("node")
    # Resolve and validate both exact immutable trees before booting any server.
    pinned=[(name,sha,*bundle(c["repo"],sha,spec["files"])) for name,sha in (("before",c["base"]),("after",c["head"]))]
    results=[]
    stop_matrix=False
    for name,sha,data,source in pinned:
        folder=out/name;folder.mkdir(mode=0o700)
        class Document(BaseHTTPRequestHandler):
            def log_message(self,*a):pass
            def serve_file(self,head=False):
                if self.path=="/favicon.ico" and self.path not in data:
                    self.send_response(204);self.end_headers();return
                item=data.get(self.path)
                if not item:self.send_error(404);return
                value,ctype=item
                self.send_response(200);self.send_header("Content-Type",ctype);self.send_header("Content-Length",str(len(value)))
                self.send_header("X-Content-Type-Options","nosniff")
                self.send_header("Content-Security-Policy","default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self' data:; connect-src 'self'; frame-src 'none'; form-action 'none'; base-uri 'none'")
                self.end_headers()
                if not head:self.wfile.write(value)
            def do_GET(self):self.serve_file()
            def do_HEAD(self):self.serve_file(True)
        cases=[]
        with ThreadingHTTPServer(("127.0.0.1",0),Document) as server:
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                for i,case in enumerate(spec["matrix"],1):
                    native={"schema":1,"url":"http://127.0.0.1:%d/%s"%(server.server_port,spec["entry"]),**case,"axe":True}
                    mpath=folder/("case-%02d.json"%i);write_json(mpath,native)
                    dest=folder/("case-%02d"%i)
                    rec={"case":i,"browser":case["browser"],"width":case["width"],"height":case["height"],"theme":case["theme"],
                         "status":"incomplete","reason":"browser unavailable or native report incomplete"}
                    if stop_matrix:
                        rec["reason"]="not started after browser lifecycle uncertainty"
                    elif node:
                        script=Path(__file__).resolve().parents[1]/"toolchain"/"visual-proof.cjs"
                        try:
                            rc=execute([node,str(script),"--manifest",str(mpath),"--output",str(dest),"--allow-execute"],{k:os.environ[k] for k in ENV if k in os.environ},folder)
                        except _BrowserIncomplete as exc:
                            rec["reason"]=str(exc)
                            stop_matrix=exc.stop_matrix
                            cases.append(rec)
                            continue
                        except OSError:
                            rec["reason"]="browser process unavailable"
                            cases.append(rec)
                            continue
                        if rc not in (0,1):
                            rec["reason"]="browser did not complete checks; no verification"
                            cases.append(rec)
                            continue
                        native_path=dest/"report.json"
                        if native_path.is_file():
                            raw=read(native_path);r=load(raw)
                            require(r.get("manifest_sha256")==digest(mpath.read_bytes()),"browser report manifest mismatch")
                            rec["report_sha256"]=digest(raw)
                            if (dest/"actual.png").is_file() and r.get("document_sha256"):
                                try:
                                    norm=summarize("visual",raw,digest(raw),dict(c,head=sha),screenshot=dest/"actual.png",document=spec["entry"])
                                    candidate=norm["observed"] if norm["observed"]!="unknown" else "incomplete"
                                    require((rc,candidate) in ((0,"pass"),(1,"fail")),"browser exit disagrees with report")
                                    rec.update(status=candidate,screenshot_sha256=norm["screenshot_sha256"],document_blob=norm["document_blob"],version=norm["version"],
                                               checks={key:v["status"] for key,v in r["checks"].items()})
                                    rec.pop("reason",None)
                                except ValueError:
                                    rec["reason"]="native report incomplete or inconsistent; no verification"
                    cases.append(rec)
            finally:server.shutdown();thread.join()
        results.append({"side":name,"commit":sha,"files":source,"cases":cases})
    all_after=results[1]["cases"]
    verdict="incomplete" if stop_matrix else "fail" if any(r["status"]=="fail" for r in all_after) else "pass" if all(r["status"]=="pass" for r in all_after) and all(r["status"] in ("pass","fail") for r in results[0]["cases"]) else "incomplete"
    return {"status":verdict,"source":"committed_static_browser_bundle","scope":"local browser emulation; not physical device or live dynamic deployment",
            "baseline":results[0],"candidate":results[1],"case_count":len(all_after),"comparison":"same reviewed matrix; PNGs are for visual review, not pixel equality proof"}
