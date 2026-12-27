"""POSIX synthetic interactive shell: send secrets only after hidden prompts."""
import errno
import os
import pty
import select
import signal
import time


def run_pty(argv,prompts,timeout=20):
    child,master=pty.fork()
    if child==0:
        os.execv(argv[0],argv)
    data=bytearray();sent=0;done=False;pending=list(prompts)
    deadline=time.monotonic()+timeout
    try:
        while time.monotonic()<deadline:
            if not select.select([master],[],[],max(0,min(.2,deadline-time.monotonic())))[0]:
                continue
            try:chunk=os.read(master,4096)
            except OSError as exc:
                if exc.errno!=errno.EIO:raise
                break
            if not chunk:break
            data.extend(chunk)
            if pending and pending[0][0].encode() in data[sent:]:
                sent=len(data);_,value=pending.pop(0)
                os.write(master,value.encode()+b'\n')
        else:raise AssertionError('PTY prompt timed out')
        if pending:raise AssertionError('PTY exited before all hidden prompts')
        while time.monotonic()<deadline:
            result,status=os.waitpid(child,os.WNOHANG)
            if result:
                done=True;return (os.WEXITSTATUS(status) if os.WIFEXITED(status) else -os.WTERMSIG(status)),data.decode('utf-8','replace')
            time.sleep(.02)
        raise AssertionError('PTY child did not exit')
    finally:
        os.close(master)
        if not done:
            try:os.kill(child,signal.SIGKILL)
            except ProcessLookupError:pass
            os.waitpid(child,0)
