"""Private cooperative lifecycle for the exact credential-free Mission Demo.

Only the shipped synthetic fixture is eligible; this is not an advertised
cancel protocol for Codex or arbitrary executables. Two inherited pipes bind
a nonce and the direct Popen child. No numerical process signal, adoption,
provider credential, disk PID, or external process inspection is used.
"""
import hashlib
import os
from pathlib import Path
import re
import secrets
import select
import signal
import stat
import subprocess
import sys
import time

# The reviewed synthetic fixture performs one deterministic edit per invocation.
# It does not launch descendants; it voluntarily exits on a private cancel
# command or when its controller disappears. The interpreter is selected by
# the approved fixture/app execution environment, not a user-supplied script.
FIXTURE_WORKER = """#!/usr/bin/env python3
from pathlib import Path
import hashlib, os, re, select, sys, time
if sys.argv[1:] != ["exec", "--sandbox", "workspace-write", "--ephemeral", "--json", "-"]:
    raise SystemExit(2)
nonce = os.environ.pop("AGENTHQ_FIXTURE_NONCE", "")
if not re.fullmatch(r"[a-f0-9]{32}", nonce):
    raise SystemExit(2)
control = int(os.environ.pop("AGENTHQ_FIXTURE_CONTROL"))
receipt = int(os.environ.pop("AGENTHQ_FIXTURE_RECEIPT"))
os.set_inheritable(control, False)
os.set_inheritable(receipt, False)
def ack(kind, extra=""):
    os.write(receipt, (kind + " " + nonce + extra + "\\n").encode("ascii"))
try:
    interpreter = hashlib.sha256(os.fsencode(os.path.realpath(sys.executable))).hexdigest()
    ack("HELLO", " " + str(os.getpid()) + " " + interpreter)
    sys.stdin.read()
    p = Path("counter.py")
    state = p.read_text()
    stages = ["COUNT = 0\\n", "COUNT = 1\\n", "COUNT = 2\\n", "COUNT = 3\\n"]
    index = stages.index(state)
    p.write_text(stages[index + 1])
    if index == 0:
        deadline = time.monotonic() + 15
        data = b""
        while time.monotonic() < deadline and len(data) <= 128:
            ready = select.select([control], [], [], max(0, deadline-time.monotonic()))[0]
            if not ready:
                break
            chunk = os.read(control, 129-len(data))
            if not chunk:
                break
            data += chunk
            if b"\\n" in data:
                if data == ("CANCEL " + nonce + "\\n").encode("ascii"):
                    ack("STOPPED")
                    raise SystemExit(75)
                break
        # Controller died, sent malformed input, or did not cancel within
        # the fixture's independent time limit. This is NOT success.
        ack("ABORT")
        raise SystemExit(76)
    print('{"type":"turn.completed"}', flush=True)
    ack("DONE")
finally:
    os.close(control)
    os.close(receipt)
"""

DEMO_TEST = ("import unittest\nfrom counter import COUNT\n\n"
             "class CounterTest(unittest.TestCase):\n"
             "    def test_completed_value(self):\n        self.assertEqual(COUNT, 3)\n")
_TOKEN=object()
_CLEANUP_SECONDS=3
_START_SECONDS=2
_MAX_RECEIPT=512
_EXPECTED_ARGV=("exec","--sandbox","workspace-write","--ephemeral","--json","-")


class LifecycleError(ValueError):
    """A fixed diagnostic; uncertain cooperative cleanup never succeeds."""


def need(ok,message):
    if not ok:raise LifecycleError(message)



def _darwin_waitid():
    """Bind the Darwin libc primitive when CPython lacks os.waitid."""
    import ctypes as c

    # Darwin SDK sys/signal.h: siginfo_t, including reserved space.
    class SigInfo(c.Structure):
        _fields_ = [
            ("si_signo", c.c_int), ("si_errno", c.c_int), ("si_code", c.c_int),
            ("si_pid", c.c_int), ("si_uid", c.c_uint), ("si_status", c.c_int),
            ("si_addr", c.c_void_p), ("si_value", c.c_void_p),
            ("si_band", c.c_long), ("padding", c.c_ulong * 7),
        ]

    call = c.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True).waitid
    call.argtypes = [c.c_int, c.c_uint, c.POINTER(SigInfo), c.c_int]
    call.restype = c.c_int

    def observe(kind, pid, options):
        info = SigInfo()
        if call(kind, pid, c.byref(info), options) != 0:
            err = c.get_errno()
            raise OSError(err, os.strerror(err))
        return info
    return observe


_waitid = getattr(os, "waitid", None)
if _waitid is None and sys.platform == "darwin":
    try:
        _waitid = _darwin_waitid()
    except (ImportError, OSError, AttributeError):
        pass  # child_preflight refuses execution without the primitive


def observation_supported():
    return (os.name == "posix" and _waitid is not None and
            all(hasattr(os, k) for k in ("P_PID", "WNOWAIT", "WEXITED", "WNOHANG")))


def child_preflight():
    need(observation_supported() and
         signal.getsignal(signal.SIGCHLD)==signal.SIG_DFL,
         "exclusive unreaped direct child observation unavailable")


def peek_exit(proc):
    """Non-reaping exact direct-child observation, no other process query."""
    child_preflight()
    need(proc.returncode is None,"direct child already reaped")
    try:event=_waitid(os.P_PID,proc.pid,os.WEXITED|os.WNOHANG|os.WNOWAIT)
    except OSError:raise LifecycleError("unreaped direct child identity unavailable") from None
    if event is None or not event.si_pid:return None
    need(event.si_pid==proc.pid,"unexpected direct child identity")
    if event.si_code==os.CLD_EXITED:return event.si_status
    # Python 3.8 on Linux exposes CLD_EXITED but omits these two constants.
    killed = getattr(os, "CLD_KILLED", 2 if sys.platform.startswith("linux") else None)
    dumped = getattr(os, "CLD_DUMPED", 3 if sys.platform.startswith("linux") else None)
    need(event.si_code in (killed, dumped), "unexpected direct child exit event")
    return -event.si_status


def wait_exit(proc,timeout):
    end=time.monotonic()+timeout
    while True:
        code=peek_exit(proc)
        if code is not None:return code
        left=end-time.monotonic()
        if left<=0:raise subprocess.TimeoutExpired("owned direct child",timeout)
        time.sleep(min(left,.05))


def reap_exit(proc,expected,timeout):
    need(type(expected) is int and proc.returncode is None,"direct child exit was not exclusively observed")
    code=proc.wait(timeout=timeout)
    need(code==expected,"direct child wait disagrees with exit observation")
    return code


def _darwin_exited_group(proc, error):
    """Darwin can return EPERM for a group containing only a zombie.
    Require a separate kernel inventory and the unreaped leader on both sides.
    No fallback signal, no success for a missing, truncated or ambiguous list.
    """
    import errno
    if sys.platform != 'darwin' or error.errno != errno.EPERM:
        return False
    import ctypes
    try:
        status = peek_exit(proc)
        if status is None:
            return False
        members = (ctypes.c_int * 32)()
        lib = ctypes.CDLL('/usr/lib/libproc.dylib')
        # PROC_PGRP_ONLY = 2. proc_listpids returns bytes, including zombies.
        size = lib.proc_listpids(2, proc.pid, members, ctypes.sizeof(members))
        return (size == ctypes.sizeof(ctypes.c_int) and members[0] == proc.pid
                and peek_exit(proc) == status)
    except (OSError, AttributeError, LifecycleError):
        return False


def stop_group(proc,timeout=5):
    """One hard stop only after an immediate unreaped direct-child fence.

    Success describes the owned group signal/absence and direct exit, not
    detached descendants. Permission or identity uncertainty is not retried.
    """
    peek_exit(proc)  # fail before numeric signal if ownership unavailable
    failure=None
    try:os.killpg(proc.pid,signal.SIGKILL)
    except ProcessLookupError:
        try:need(peek_exit(proc) is not None,"owned group absence unconfirmed")
        except LifecycleError as exc:failure=exc
    except OSError as exc:failure=exc
    try:
        # Darwin may return EPERM just before the leader becomes waitable.
        # Keep its PID reserved through the independent group inventory.
        expected = wait_exit(proc, timeout)
        if isinstance(failure, PermissionError) and _darwin_exited_group(proc, failure):
            failure = None
        code = reap_exit(proc, expected, timeout)
    except (LifecycleError,OSError,subprocess.TimeoutExpired) as exc:failure=exc;code=None
    if failure is not None:
        raise LifecycleError("owned process-group cleanup unconfirmed") from None
    return code

def _identity(path):
    s=path.lstat()
    need(stat.S_ISREG(s.st_mode) and s.st_uid==os.getuid() and s.st_nlink==1 and
         stat.S_IMODE(s.st_mode)==0o700,"synthetic fixture identity unavailable")
    return (s.st_dev,s.st_ino,s.st_uid,s.st_mode,s.st_nlink,s.st_size,s.st_mtime_ns,s.st_ctime_ns)


def _private_dir(path):
    s=path.lstat()
    need(stat.S_ISDIR(s.st_mode) and s.st_uid==os.getuid() and not(s.st_mode&0o022)
         and path.resolve(strict=True)==path,"synthetic fixture requires its private directory")


class FixtureAuthority:
    __slots__=("path","base","identity","_token")

    def __init__(self,path,identity,token):
        need(token is _TOKEN,"not a built-in fixture authority")
        self.path,self.base,self.identity,self._token=path,path.parent,identity,token

    def verify(self,exe):
        need(self._token is _TOKEN and Path(exe)==self.path,"synthetic fixture executable changed")
        _private_dir(self.base)
        need(_identity(self.path)==self.identity and self.path.resolve(strict=True)==self.path,
             "synthetic fixture changed")
        fd=os.open(self.path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        try:
            s=os.fstat(fd)
            need((s.st_dev,s.st_ino,s.st_uid,s.st_mode,s.st_nlink,s.st_size,s.st_mtime_ns,s.st_ctime_ns)==
                 self.identity,"synthetic fixture replaced")
            with os.fdopen(fd,"rb",closefd=False) as h:data=h.read(len(FIXTURE_WORKER.encode())+1)
            need(data==FIXTURE_WORKER.encode() and _identity(self.path)==self.identity,
                 "synthetic fixture contents changed")
        finally:os.close(fd)

    def scope(self,db_path,project_root,worktree_root,exe):
        self.verify(exe)
        # The cooperative path is strictly the disposable built-in demo,
        # not a new provider command or general user project execution API.
        for value,name in ((db_path,"missions.db"),(project_root,"example"),(worktree_root,"worktrees")):
            p=Path(value)
            need(p.is_absolute() and p.resolve()==self.base/name,"cooperative worker requires exact demo scope")


    def proof_scope(self,conn,repo,tree,checks):
        self.verify(str(self.path))
        db=next((r[2] for r in conn.execute("PRAGMA database_list") if r[1]=="main"),"")
        need(Path(db)==self.base/"missions.db" and repo==self.base/"example" and
             tree.parent==self.base/"worktrees" and re.fullmatch(r"m[1-9][0-9]*-t[1-9][0-9]*-a[1-9][0-9]*",tree.name)
             and checks==[{"argv":["python3","-m","unittest","discover","-s","tests"],"timeout":15}],
             "finite proof requires exact built-in fixture scope")
        for path,values in ((repo,{b"COUNT = 0\n"}),(tree,{b"COUNT = 1\n",b"COUNT = 2\n",b"COUNT = 3\n"})):
            _private_dir(path)
            need(set(p.name for p in path.iterdir())=={".git","counter.py","tests"} and
                 set(p.name for p in (path/"tests").iterdir())=={"test_answer.py"},
                 "finite proof fixture tree changed")
            a,b=path/"counter.py",path/"tests"/"test_answer.py"
            need(all(p.is_file() and p.resolve()==p for p in (a,b)) and
                 a.read_bytes() in values and b.read_bytes()==DEMO_TEST.encode(),
                 "finite proof fixture contents changed")


def create_fixture(path):
    path=Path(path)
    need(path.is_absolute() and path.name=="fixture-codex","exact synthetic fixture path required")
    _private_dir(path.parent)
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o700)
    try:
        os.fchmod(fd,0o700)
        with os.fdopen(fd,"wb",closefd=False) as h:h.write(FIXTURE_WORKER.encode())
    finally:os.close(fd)
    authority=FixtureAuthority(path,_identity(path),_TOKEN);authority.verify(str(path))
    return authority


class Channel:
    """One exact, in-memory direct-child control handle."""
    def __init__(self,authority,exe,argv):
        need(type(authority) is FixtureAuthority and tuple(argv[1:])==_EXPECTED_ARGV,
             "cooperative fixture authority or arguments unavailable")
        authority.verify(exe);child_preflight()
        self.nonce=secrets.token_hex(16)
        self.command_r,self.command_w=os.pipe()
        try:self.receipt_r,self.receipt_w=os.pipe()
        except BaseException:
            os.close(self.command_r);os.close(self.command_w);raise
        self.proc=None;self.hello_verified=False;self.failed=False
        self.buffer=bytearray();self.received=0
        os.set_blocking(self.receipt_r,False);os.set_blocking(self.command_w,False)

    def _close(self,name):
        fd=getattr(self,name,None)
        if fd is not None:
            setattr(self,name,None);os.close(fd)

    def close(self):
        failed=False
        for name in ("command_r","command_w","receipt_r","receipt_w"):
            try:self._close(name)
            except OSError:failed=True
        need(not failed,"synthetic private descriptors could not all be closed")

    def spawn_env(self,base):
        # No user model/proxy/key variables are needed by this synthetic worker.
        env={k:v for k,v in base.items() if k in ("PATH","HOME","TMPDIR","TMP","TEMP","LANG","LC_ALL")}
        env.update(AGENTHQ_FIXTURE_NONCE=self.nonce,AGENTHQ_FIXTURE_CONTROL=str(self.command_r),
                   AGENTHQ_FIXTURE_RECEIPT=str(self.receipt_w))
        return env

    def child_fds(self):
        return (self.command_r,self.receipt_w)

    def attach(self,proc):
        need(self.proc is None,"synthetic child handle already bound")
        self.proc=proc
        self._close("command_r");self._close("receipt_w")

    def _receive(self,deadline):
        left=deadline-time.monotonic()
        need(left>0,"synthetic child receipt timed out")
        try:
            ready=select.select([self.receipt_r],[],[],left)[0]
            need(bool(ready),"synthetic child receipt timed out")
            data=os.read(self.receipt_r,_MAX_RECEIPT-self.received+1)
        except (OSError,ValueError):
            raise LifecycleError("synthetic child receipt unavailable") from None
        self.received+=len(data)
        need(self.received<=_MAX_RECEIPT,"synthetic child receipt exceeds limit")
        return data

    def _line(self,deadline):
        while b"\n" not in self.buffer:
            data=self._receive(deadline)
            need(bool(data),"synthetic child receipt missing")
            self.buffer.extend(data)
        line,_,rest=self.buffer.partition(b"\n"); self.buffer=bytearray(rest)
        return bytes(line)

    def hello(self,deadline):
        try:
            if not self.hello_verified:
                need(self.proc is not None,"no direct synthetic child handle")
                interpreter=hashlib.sha256(os.fsencode(os.path.realpath(__import__("sys").executable))).hexdigest()
                expected=("HELLO "+self.nonce+" "+str(self.proc.pid)+" "+interpreter).encode("ascii")
                need(self._line(min(deadline,time.monotonic()+_START_SECONDS))==expected,
                     "synthetic direct child identity mismatch")
                self.hello_verified=True
        except BaseException:
            self.failed=True;raise

    def finish(self,observed_exit):
        """Confirm valid terminal ack, direct exit and receipt EOF, no signals."""
        deadline=time.monotonic()+_CLEANUP_SECONDS
        sent=False
        try:
            need(not self.failed,"synthetic child identity already uncertain")
            self.hello(deadline)
            if observed_exit is None:
                command=("CANCEL "+self.nonce+"\n").encode("ascii")
                try:sent=os.write(self.command_w,command)==len(command)
                except BrokenPipeError:pass # already-exiting direct child may have DONE ack
                except OSError:
                    raise LifecycleError("synthetic cancel receipt uncertain") from None
            self._close("command_w")
            line=self._line(deadline)
            allowed={("DONE "+self.nonce).encode("ascii"):0}
            if sent:allowed[("STOPPED "+self.nonce).encode("ascii")]=75
            need(line in allowed,"synthetic terminal receipt invalid or missing")
            if self.proc.returncode is None:
                expected=wait_exit(self.proc,max(0,deadline-time.monotonic()))
                code=reap_exit(self.proc,expected,max(0,deadline-time.monotonic()))
            else:
                # Only an explicit observation from this same owning caller
                # may describe a direct Popen wait it already performed.
                need(observed_exit is not None and observed_exit==self.proc.returncode,
                     "synthetic direct child already reaped without receipt")
                code=self.proc.returncode
            need(code==allowed[line] and (observed_exit is None or observed_exit==code),
                 "synthetic direct exit differs from receipt")
            need(not self.buffer and self._receive(deadline)==b"",
                 "synthetic receipt channel not closed cleanly")
            return code
        except BaseException as exc:
            self.failed=True
            # Close only our own private command pipe; reviewed fixture will
            # voluntarily stop on EOF. No alternate process signal or retry.
            self._close("command_w")
            if self.proc is not None:
                try:self.proc.wait(timeout=max(0,deadline-time.monotonic()))
                except (OSError,ValueError,subprocess.SubprocessError):pass
            if isinstance(exc,KeyboardInterrupt):raise
            raise LifecycleError("synthetic owned child cleanup unconfirmed") from exc
        finally:self.close()


class CrashFixtureAuthority:
    """Private authority issued only by the built-in Crash Lab fixture builder."""
    __slots__=("root","manifest","digest","trees","_token")

    def __init__(self,root,manifest,trees,token):
        need(token is _TOKEN,"not a built-in Crash Lab fixture authority")
        _private_dir(root)
        need(manifest==root/"manifest.json" and manifest.resolve()==manifest and manifest.is_file(),
             "invalid synthetic Crash Lab manifest")
        self.root,self.manifest,self.digest=root,manifest,hashlib.sha256(manifest.read_bytes()).hexdigest()
        self.trees={sha:{name:hashlib.sha256(body.encode("utf-8")).hexdigest() for name,body in files.items()}
                    for sha,files in trees.items()}
        self._token=token
        need(len(self.trees)==6,"unexpected built-in Crash Lab tree inventory")

    def validate(self,path,producer,consumers,digest):
        need(self._token is _TOKEN and Path(path).resolve()==self.manifest and digest==self.digest and
             hashlib.sha256(self.manifest.read_bytes()).hexdigest()==self.digest,"synthetic Crash Lab manifest changed")
        _private_dir(self.root)
        specs=[producer,*consumers]
        need([v["repo"] for v in specs]==[self.root/"producer",self.root/"checkout",self.root/"reporting"] and
             {sha for v in specs for sha in v["variants"].values()}==set(self.trees),
             "synthetic Crash Lab repository scope changed")

    def snapshot(self,sha,path):
        expected=self.trees.get(sha)
        need(expected is not None and path.resolve()==path and set(p.name for p in path.iterdir())==set(expected),
             "synthetic Crash Lab snapshot changed")
        for name,digest in expected.items():
            p=path/name
            need(p.is_file() and p.resolve()==p and len(p.read_bytes())<=65536 and
                 hashlib.sha256(p.read_bytes()).hexdigest()==digest,"synthetic Crash Lab contents changed")


def crash_fixture_authority(root,manifest,trees):
    """Internal reviewed fixture builder only; never an HTTP/CLI option."""
    return CrashFixtureAuthority(Path(root),Path(manifest),trees,_TOKEN)
