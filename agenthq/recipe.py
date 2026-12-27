"""Reviewed, bounded local workspace recipes. Trusted code, not an OS sandbox."""
from hashlib import sha256
import http.client
import os
from pathlib import Path
import re
import socket
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import uuid

from . import crash_lab, proof, runner, review_git
from .review_reports import canonical, load, read

PHASES=("setup","build","run","test","archive")
MAX_SCRIPTS=8


def require(ok, message):
    if not ok:
        raise ValueError(message)


def script_path(value):
    require(isinstance(value,str) and len(value)<=256 and value.endswith(".py"), "expected a local Python script")
    require(all(re.fullmatch(r"[a-zA-Z0-9._-]{1,128}", p) and p not in (".","..") and
                p.casefold()!=".git" for p in value.split("/")), "unsafe script path")
    return value


def inspect(spec):
    require(type(spec) is dict and set(spec)=={"schema","repo","commit","timeout_seconds","stages"},
            "invalid recipe fields")
    require(type(spec["schema"]) is int and spec["schema"]==1, "unsupported recipe schema")
    require(isinstance(spec["repo"],str) and Path(spec["repo"]).is_absolute(), "canonical repository required")
    root=Path(spec["repo"]).resolve(strict=True)
    require(str(root)==spec["repo"] and root.is_dir(), "canonical repository required")
    require(review_git.git(root,"rev-parse","--show-toplevel")==os.fsencode(root)+b"\n", "expected exact Git root")
    sha=review_git.commit(root,spec["commit"])
    require(type(spec["timeout_seconds"]) is int and 1<=spec["timeout_seconds"]<=60, "timeout must be 1..60 seconds")
    stages=spec["stages"]
    require(type(stages) is dict and set(stages)==set(PHASES), "expected setup/build/run/test/archive")
    records=review_git.trees(root,sha)
    require(0<len(records)<=512, "unsupported repository size")
    # Check every path before materializing any files. No working tree, Git
    # credentials, environment files or special entries are copied.
    for path, obj in records.items():
        crash_lab._safe_tree_path(path.encode("utf-8"))
        require(obj[0] in ("100644","100755") and obj[1]=="blob", "links or special entries unsupported")
        require(not runner._secret_path(path.encode("utf-8")), "tracked credential-like file; recipe refused")
    script_digests={}
    for phase in PHASES:
        values=[stages[phase]] if phase=="run" else stages[phase]
        require(type(values) is list and len(values)<=MAX_SCRIPTS, "invalid stage scripts")
        require(phase!="test" or values, "a test script is required")
        for value in values:
            require(script_path(value) in records, "script is not a committed regular file")
            script_digests[value]=sha256(review_git.git(root,"cat-file","blob",records[value][2])).hexdigest()
    st=root.stat()
    digest=sha256(canonical(["workspace-recipe-v1",spec,st.st_dev,st.st_ino])).hexdigest()
    return {"schema":1,"recipe_digest":digest,"repo":str(root),"commit":sha,"stages":stages,
            "timeout_seconds":spec["timeout_seconds"],"script_sha256":script_digests,"execution":"explicit_review_required",
            "os_sandbox":False}


def _env(home, db, port, instance):
    return {"PATH":os.defpath,"HOME":str(home),"TMPDIR":str(home),"TMP":str(home),"TEMP":str(home),
            "LANG":"C","LC_ALL":"C","PYTHONDONTWRITEBYTECODE":"1",
            "AGENTHQ_RECIPE_DB":str(db),"AGENTHQ_RECIPE_PORT":str(port),
            "AGENTHQ_RECIPE_HOST":"127.0.0.1","AGENTHQ_RECIPE_ID":instance,
            # Keep even accidental AGENTHQ CLI calls away from the personal store.
            "AGENTHQ_DB":str(db),"CODEX_HOME":str(home/"codex")}


def _start(tree, script, env, expected, fd=None):
    target=tree/script
    require(target.is_file() and not target.is_symlink() and target.resolve()==target,
            "script changed or unavailable")
    require(target.stat().st_size <= 2*1024*1024 and sha256(target.read_bytes()).hexdigest()==expected,
            "committed script changed during recipe")
    return subprocess.Popen([sys.executable,"-B",str(target)],cwd=tree,env=env,
        stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
        start_new_session=True,close_fds=True,pass_fds=() if fd is None else (fd,))


class _Cleanup:
    """Track uncertainty across the entire disposable workspace."""
    def __init__(self):
        self.uncertain=False

    def stop(self,proc):
        # One attempt via the shared ownership fence; never substitute a PID
        # signal or retry after group stop denial/identity ambiguity.
        try:
            runner._stop_group(proc)
            if type(proc.returncode) is not int:
                raise runner.CleanupUncertain("Owned child exit unconfirmed")
            return True
        except BaseException as exc:
            self.uncertain=True
            if isinstance(exc,(KeyboardInterrupt,SystemExit,GeneratorExit)):
                raise
            return False


def _one(tree,script,env,deadline,stage,expected,cleanup):
    started=time.monotonic()
    proc=_start(tree,script,env,expected)
    code=None
    timed=False
    unknown_exit=False
    try:
        try:
            code=runner._wait_child(proc,max(0,deadline-time.monotonic()))
        except subprocess.TimeoutExpired:
            timed=True
        except runner.CleanupUncertain:
            unknown_exit=True
            cleanup.uncertain=True
    finally:
        # An already-lost unreaped identity is not eligible for another probe
        # or group signal, even through the normal cleanup helper.
        cleaned=False if unknown_exit else cleanup.stop(proc)
    return {"phase":stage,"script":script,"exit_code":code,"timed_out":timed,
            "duration_ms":round((time.monotonic()-started)*1000),
            "cleanup":"owned_group_confirmed" if cleaned and not unknown_exit else "unconfirmed",
            "passed":code==0 and not timed and cleaned and not unknown_exit}


def _ready(proc,port,deadline):
    while time.monotonic()<deadline:
        try:
            runner._wait_child(proc,0)
            return False
        except subprocess.TimeoutExpired:
            pass
        h=http.client.HTTPConnection("127.0.0.1",port,timeout=max(.02,min(.2,deadline-time.monotonic())))
        try:
            h.request("GET","/health")
            response=h.getresponse()
            # No redirects or server output ingested. HTTP readiness only.
            if response.status==200:
                return True
        except (OSError,http.client.HTTPException):
            pass
        finally:
            h.close()
        time.sleep(.025)
    return False


def execute(spec, reviewed_digest, allow_execute=False):
    require(allow_execute is True, "explicit permission to execute trusted committed scripts required")
    plan=inspect(spec)
    require(reviewed_digest==plan["recipe_digest"], "recipe changed after review")
    timeout=plan["timeout_seconds"]
    phases=plan["stages"]
    instance=uuid.uuid4().hex
    report={"schema":1,"recipe_digest":reviewed_digest,"commit":plan["commit"],"instance":instance,
            "state":"incomplete","executed":False,"stages":[],"cleanup":"not_started","os_sandbox":False}
    deadline=time.monotonic()+timeout
    base=Path(tempfile.mkdtemp(prefix="agent-hq-recipe-")).resolve()
    original=base.lstat()
    cleanup=_Cleanup()
    try:
        _execute_workspace(plan,report,deadline,phases,instance,base,cleanup)
    except runner.CleanupUncertain:
        cleanup.uncertain=True
    except BaseException:
        # If another failure coincided with unconfirmed owned cleanup, retain
        # the workspace and emit actionable structured uncertainty, not PASS.
        if not cleanup.uncertain:
            raise
    finally:
        if cleanup.uncertain:
            report.update(state="cleanup_uncertain",cleanup="unconfirmed",
                          workspace_removed=False,retained_workspace=str(base))
        else:
            try:
                current=base.lstat()
                require(stat.S_ISDIR(current.st_mode) and
                        (current.st_dev,current.st_ino)==(original.st_dev,original.st_ino),
                        "owned workspace identity changed")
                shutil.rmtree(base)
                report["workspace_removed"]=True
            except (OSError,ValueError):
                report.update(state="failed_or_incomplete",workspace_removed=False,
                              workspace_removal="unconfirmed",retained_workspace=str(base))
    return report


def _execute_workspace(plan,report,deadline,phases,instance,base,cleanup):
    with runner._sigterm():
        home=base/"home"
        home.mkdir(mode=0o700)
        tree=base/"src"
        budget=proof._Budget(deadline=deadline)
        crash_lab._extract(Path(plan["repo"]),plan["commit"],tree,proof._env(str(home)),budget)
        # Bind once, pass the already bound local socket to the reviewed server.
        # Avoid "choose a free port, release it, then bind" races.
        with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as listener:
            listener.bind(("127.0.0.1",0))
            listener.listen(16)
            port=listener.getsockname()[1]
            report["port"]=port
            db=base/"workspace.sqlite"
            env=_env(home,db,port,instance)
            proc=None
            healthy=False
            server_identity_lost=False
            try:
                allowed=True
                for phase in ("setup","build"):
                    for script in phases[phase]:
                        if allowed and not cleanup.uncertain and time.monotonic()<deadline:
                            report["executed"]=True
                            result=_one(tree,script,env,deadline,phase,plan["script_sha256"][script],cleanup)
                            report["stages"].append(result)
                            allowed=result["passed"]
                        else:
                            allowed=False
                if allowed and not cleanup.uncertain and time.monotonic()<deadline:
                    start=time.monotonic()
                    proc=_start(tree,phases["run"],dict(env,AGENTHQ_RECIPE_LISTEN_FD=str(listener.fileno())),plan["script_sha256"][phases["run"]],listener.fileno())
                    report["executed"]=True
                    listener.close()
                    try:
                        healthy=_ready(proc,port,deadline)
                    except runner.CleanupUncertain:
                        server_identity_lost=True
                        cleanup.uncertain=True
                        healthy=False
                    report["stages"].append({"phase":"run","script":phases["run"],"passed":healthy,
                      "duration_ms":round((time.monotonic()-start)*1000),
                      "observation":"HTTP /health status 200" if healthy else "HTTP readiness unconfirmed"})
                    for script in phases["test"]:
                        if healthy and not cleanup.uncertain and time.monotonic()<deadline:
                            result=_one(tree,script,env,deadline,"test",plan["script_sha256"][script],cleanup)
                            report["stages"].append(result)
                            healthy=result["passed"]
                        else:
                            healthy=False
                    # A recipe server must remain available until the owned
                    # cleanup, not silently exit after its health check.
                    if healthy and not cleanup.uncertain:
                        try:
                            runner._wait_child(proc,0)
                            healthy=False
                            report["stages"].append({"phase":"run_liveness","passed":False,
                                "observation":"server exited before controlled cleanup"})
                        except subprocess.TimeoutExpired:
                            pass
                        except runner.CleanupUncertain:
                            server_identity_lost=True
                            cleanup.uncertain=True
                            healthy=False
                            report["stages"].append({"phase":"run_liveness","passed":False,
                                "observation":"owned server identity unavailable"})
            finally:
                # The finally block owns the child handle; no DB/PID lookup or
                # signal against a foreign port or process.
                try:
                    stopped = (cleanup.stop(proc) if not server_identity_lost else False) if proc is not None else True
                finally:
                    listener.close()
                report["cleanup"]="child_reaped" if proc is not None and stopped else "no_server_started"
            if healthy and not cleanup.uncertain:
                for script in phases["archive"]:
                    if time.monotonic()>=deadline:
                        healthy=False
                        break
                    result=_one(tree,script,env,deadline,"archive",plan["script_sha256"][script],cleanup)
                    report["stages"].append(result)
                    if not result["passed"]:
                        healthy=False
                        break
            expected=sum(len(phases[p]) for p in ("setup","build","test","archive"))+1
            if healthy and not cleanup.uncertain and len(report["stages"])==expected and all(r["passed"] for r in report["stages"]):
                report["state"]="pass"
            else:
                report["state"]="failed_or_incomplete"


def load_manifest(path):
    return load(read(path,65536))
