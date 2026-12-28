"""Opt-in account usage via the installed Codex app-server's read-only method.

Only normalized window numbers leave this module. No model turn, login method,
account identity, raw JSON, secret or session message is retained.
"""
import json
import os
from pathlib import Path
import queue
import signal
import subprocess
import tempfile
import threading
import time

from agenthq import codex_install

_MAX_LINE = 1024 * 1024
_TIMEOUT = 7
_INTERVAL = 60
_lock = threading.Lock()
_cache = {}
_last = {}
_inflight = set()


def parse(response, observed):
    result = response.get("result") if isinstance(response,dict) else None
    if not isinstance(result,dict):
        return []
    by_id=result.get("rateLimitsByLimitId")
    row=by_id.get("codex") if isinstance(by_id,dict) else None
    if row is None:
        row=result.get("rateLimits")
        if not isinstance(row,dict) or row.get("limitId")!="codex":
            return []
    if not isinstance(row,dict) or row.get("limitId") not in (None,"codex"):
        return []
    out=[]
    for key in ("primary","secondary"):
        w=row.get(key)
        if not isinstance(w,dict):continue
        used,reset,minutes=w.get("usedPercent"),w.get("resetsAt"),w.get("windowDurationMins")
        if (type(used) not in (int,float) or not 0<=used<=100
                or type(reset) is not int or not observed<reset<observed+366*86400
                or type(minutes) is not int or minutes not in (300,10080)):
            continue
        if any(r["minutes"]==minutes for r in out):
            continue
        out.append(dict(provider="Codex",minutes=minutes,used=round(used,1),
                        reset=reset,observed=int(observed),source="codex_app_server"))
    return out


def _terminate(proc):
    if proc.poll() is not None:return
    try:
        if os.name=="posix":os.killpg(proc.pid,signal.SIGTERM)
        else:proc.terminate()
        proc.wait(timeout=1)
    except subprocess.TimeoutExpired:
        try:
            if os.name=="posix":os.killpg(proc.pid,signal.SIGKILL)
            else:proc.kill()
        except ProcessLookupError:pass
        proc.wait(timeout=1)
    except ProcessLookupError:pass


def read(executable):
    """Use only the provider-owned CLI account read; fail closed on unsupported auth."""
    if not executable:return []
    env={k:os.environ[k] for k in ("HOME","USERPROFILE","SystemRoot","PATH","CODEX_HOME") if k in os.environ}
    # Explicitly avoid forwarding API keys, proxy credentials, or arbitrary app env.
    with tempfile.TemporaryDirectory(prefix="agenthq-quota-") as work:
        proc=subprocess.Popen([executable,"app-server","--stdio","--log-dir",work],
            cwd=work,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,start_new_session=os.name=="posix")
        inbox=queue.Queue(maxsize=4)
        end=time.monotonic()+_TIMEOUT
        def reader():
            try:
                for _ in range(256):
                    raw=proc.stdout.readline(_MAX_LINE+1)
                    if not raw or len(raw)>_MAX_LINE:break
                    try:m=json.loads(raw)
                    except (ValueError,RecursionError):continue
                    if isinstance(m,dict) and type(m.get("id")) is int and m["id"] in (1,2):
                        if "result" in m or "error" in m:
                            try:inbox.put_nowait(m)
                            except queue.Full:break
            except (OSError,ValueError):
                pass
            finally:
                try:inbox.put_nowait(None)
                except queue.Full:pass
        threading.Thread(target=reader,daemon=True).start()
        def send(msg):
            proc.stdin.write(json.dumps(msg).encode()+b"\n")
            proc.stdin.flush()
        def wait(id_):
            while time.monotonic()<end:
                try:m=inbox.get(timeout=max(.01,end-time.monotonic()))
                except queue.Empty:return {}
                if m is None:return {}
                if m.get("id")==id_:return m
            return {}
        try:
            send({"id":1,"method":"initialize","params":{"clientInfo":{"name":"agent-hq","version":"0.8.0"}}})
            if "result" not in wait(1):return []
            send({"method":"initialized","params":{}})
            send({"id":2,"method":"account/rateLimits/read"})
            return parse(wait(2),time.time())
        finally:
            _terminate(proc)
            proc.stdin.close()
            proc.stdout.close()


def cached(now):
    executable=codex_install.executable()
    if not executable:return []
    key=(executable,str(Path(os.getenv("CODEX_HOME") or Path.home()/".codex").expanduser()))
    stamp=time.monotonic()
    def valid(rows, allowance=1):
        return [r.copy() for r in rows if r["observed"]<=now+allowance and r["reset"]>now]
    with _lock:
        rows=_cache.get(key,[])
        if key in _inflight or stamp-_last.get(key,float("-inf"))<_INTERVAL:
            return valid(rows)
        _inflight.add(key);_last[key]=stamp
    try:
        latest=read(executable)
        with _lock:
            if latest:
                _cache[key]=latest
                rows=latest
            else:
                rows=_cache.get(key,[])
        return valid(rows, allowance=_TIMEOUT+1)
    except (OSError,ValueError,subprocess.SubprocessError):
        return valid(rows)
    finally:
        with _lock:_inflight.discard(key)
