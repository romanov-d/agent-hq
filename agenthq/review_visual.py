"""Explicit capture of a single committed, self-contained HTML page on disposable loopback."""
import os
import shutil
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from .review_git import git, require, trees
from .review_reports import canonical, digest, load, read, summarize


def capture(c, manifest, document):
    require(manifest and document, "visual capture needs --manifest and --document")
    item=trees(c["repo"],c["head"]).get(document)
    require(item and item[0] in ("100644","100755") and document.lower().endswith((".htm",".html")), "expected a committed HTML page")
    html=git(c["repo"],"cat-file","blob",item[2])
    spec=load(read(manifest,32768))
    require(isinstance(spec,dict) and "baseline" not in spec, "self-contained visual capture does not support external baselines")
    class Document(BaseHTTPRequestHandler):
        def log_message(self,*args): pass
        def do_GET(self):
            if self.path=="/favicon.ico":
                self.send_response(204);self.end_headers();return
            if self.path!="/index.html":
                self.send_error(404);return
            self.send_response(200);self.send_header("Content-Type","text/html; charset=utf-8")
            self.send_header("Content-Length",str(len(html)))
            self.send_header("Content-Security-Policy","default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; font-src data:; connect-src 'none'; frame-src 'none'; form-action 'none'; base-uri 'none'")
            self.end_headers();self.wfile.write(html)
    require(shutil.which("node"),"Node is unavailable")
    script=Path(__file__).resolve().parents[1]/"toolchain"/"visual-proof.cjs"
    allowed=("HOME","PATH","TMPDIR","TMP","TEMP","LANG","LC_ALL","XDG_CACHE_HOME","PLAYWRIGHT_MODULE","AXE_CORE_MODULE","PNGJS_MODULE","PLAYWRIGHT_BROWSERS_PATH")
    with ThreadingHTTPServer(("127.0.0.1",0),Document) as server, tempfile.TemporaryDirectory() as td:
        t=threading.Thread(target=server.serve_forever,daemon=True);t.start()
        folder=Path(td);spec["url"]="http://127.0.0.1:%d/index.html"%server.server_port
        manifest_data=canonical(spec);(folder/"manifest.json").write_bytes(manifest_data)
        out=folder/"proof"
        try:
            rc=subprocess.run([shutil.which("node"),str(script),"--manifest",str(folder/"manifest.json"),
                    "--output",str(out),"--allow-execute"],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,env={k:os.environ[k] for k in allowed if k in os.environ},timeout=90).returncode
        except subprocess.TimeoutExpired:
            raise ValueError("visual capture timed out") from None
        finally:
            server.shutdown();t.join()
        require(rc in (0,1,3) and (out/"report.json").is_file(),"visual capture unavailable or incomplete")
        raw=read(out/"report.json")
        result=summarize("visual",raw,digest(raw),c,screenshot=out/"actual.png",document=document)
        require(result["manifest_sha256"]==digest(manifest_data),"manifest digest mismatch")
        if result["observed"]=="pass":
            report=load(raw)
            require(rc==0 and report["checks"]["browser_errors"]["requests"]>=1, "visual capture incomplete")
        return result
