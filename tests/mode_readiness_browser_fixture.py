"""Real loopback dashboard, disposable workspace, zero provider launches."""
import json
import os
from pathlib import Path
import sys
import tempfile
from http.server import ThreadingHTTPServer

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from agenthq import core,server


def main():
    with tempfile.TemporaryDirectory(prefix='agenthq-mode-browser-') as temp:
        root=Path(temp).resolve()
        db=root/'workspace.sqlite'
        os.environ['HOME']=str(root)
        os.environ['AGENTHQ_DB']=str(db)
        os.umask(0o077)
        bin_dir=root/'bin'
        bin_dir.mkdir()
        marker=root/'provider-called'
        # Detection alone must never run this sentinel.
        for name in ('codex','opencode'):
            exe=bin_dir/name
            exe.write_text('#!/bin/sh\ntouch "$HOME/provider-called"\nexit 1\n')
            exe.chmod(0o700)
        os.environ['PATH']=str(bin_dir)+os.pathsep+os.environ.get('PATH','')
        core.connect(str(db)).close()
        http=ThreadingHTTPServer(('127.0.0.1',0),server.Handler)
        print(json.dumps({'origin':f'http://127.0.0.1:{http.server_port}','db':str(db),'marker':str(marker)}),flush=True)
        try:http.serve_forever()
        finally:http.server_close()


if __name__=='__main__':main()
