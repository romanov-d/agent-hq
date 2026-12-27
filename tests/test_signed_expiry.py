"""Signed expiry during actual synthetic local subprocess, no provider calls."""
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from agenthq import providers, runner


@unittest.skipUnless(os.name=="posix" and all(hasattr(os,k) for k in ("waitid","P_PID","WNOWAIT","killpg")),
                     "owned unreaped POSIX fixture")
class SignedExpiryTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve();self.exe=self.root/"fixture"
        self.exe.write_text("#!"+sys.executable+"\nimport signal,sys,time\nfrom pathlib import Path\n"
             "signal.signal(signal.SIGTERM,signal.SIG_IGN)\nsys.stdin.read()\nPath('started').write_text('yes')\n"
             "time.sleep(1.0)\nPath('late').write_text('yes')\nprint('{\\\"type\\\":\\\"turn.completed\\\"}')\n")
        self.exe.chmod(0o700)
        self.profile=providers.validate_profile()
        self.adapter=providers.adapter_for(self.profile)
        class Observation:
            began=False;code=None
            def intent(self):pass
            def refused(self):pass
            def uncertain(self):pass
            def start(self):self.began=True
            def ping(self):return False
            def stopped(self,code,**kw):self.code=code
        self.observation=Observation()

    def test_watchdog_stops_ignoring_term_child_while_renew_is_blocked(self):
        calls=0;blocked=False;approval=[]
        def renew():
            nonlocal calls,blocked
            calls+=1
            if calls==3:
                # This stalls the main supervision loop past both the signed
                # expiry and the would-be forbidden late effect. The child
                # must still stop independently at the expiry deadline.
                blocked=True;time.sleep(1.4)
        def before(*_args):
            approval.append(time.time()+.7);return approval[0]
        state,msg,_=runner._invoke(str(self.exe),self.root,"Synthetic only",renew,5,.05,threading.Event(),
                                    self.observation,self.adapter,self.profile,before_spawn=before,max_output_bytes=8192,allow_execute=True)
        self.assertTrue(blocked)
        self.assertEqual(state,"interrupted");self.assertIn("approval expired",msg)
        self.assertTrue((self.root/"started").exists())
        self.assertFalse((self.root/"late").exists())
        self.assertEqual(self.observation.code,-9)

    def test_normal_leader_exit_hard_stops_owned_lingering_descendant(self):
        child="import signal,time; from pathlib import Path; signal.signal(signal.SIGTERM,signal.SIG_IGN); Path('descendant-started').write_text('yes'); time.sleep(1.2); Path('descendant-late').write_text('no')"
        self.exe.write_text("#!"+sys.executable+"\nimport subprocess,sys,time\nfrom pathlib import Path\nsys.stdin.read()\nsubprocess.Popen([sys.executable,'-c',"+repr(child)+"])\nend=time.monotonic()+.5\nwhile not Path('descendant-started').exists() and time.monotonic()<end:time.sleep(.01)\nprint('{\"type\":\"turn.completed\"}')\n")
        state,_,_=runner._invoke(str(self.exe),self.root,"Synthetic only",lambda:None,5,.05,None,
                   self.observation,self.adapter,self.profile,before_spawn=lambda *a:time.time()+1,max_output_bytes=8192,allow_execute=True)
        self.assertEqual(state,"review")
        self.assertTrue((self.root/"descendant-started").exists())
        self.assertEqual(self.observation.code,0)
        time.sleep(1.35)
        self.assertFalse((self.root/"descendant-late").exists())

    def test_approval_expired_during_pre_spawn_renew_never_launches(self):
        calls=0
        def renew():
            nonlocal calls
            calls+=1
            if calls==2:time.sleep(.12)
        def before(*_args):return time.time()+.03
        with self.assertRaisesRegex(runner.RunnerError,"approval expired"):
            runner._invoke(str(self.exe),self.root,"Fixture",renew,5,.05,None,self.observation,
                           self.adapter,self.profile,before_spawn=before,max_output_bytes=8192,allow_execute=True)
        self.assertFalse(self.observation.began)
        self.assertFalse((self.root/"started").exists())

    def test_unfinished_stop_attempt_is_not_success_or_retried(self):
        # If a stop attempt is interrupted unexpectedly, an idempotent close
        # cannot infer success merely because no ordinary OS error was stored.
        from types import SimpleNamespace
        child=SimpleNamespace(pid=42,returncode=None)
        fence=runner._SignedExpiry(time.time()+10)
        with patch.object(runner,'_wait_child',return_value=0), \
             patch.object(os,'killpg',side_effect=RuntimeError('fixture interruption')) as stop:
            with self.assertRaises(RuntimeError):fence.close(child)
            self.assertFalse(fence.close(child))
            self.assertEqual(fence.refusal,'stop_not_confirmed')
            self.assertEqual(stop.call_count,1)

    def test_monotonic_clamp_survives_wall_clock_changes(self):
        # Pure clock math; not an execution receipt. A backwards wall clock
        # cannot lengthen the originally approved monotonic window.
        with patch.object(runner.time,"monotonic",return_value=10.0),patch.object(runner.time,"time",return_value=100.0):
            fence=runner._SignedExpiry(101.0)
        with patch.object(runner.time,"monotonic",return_value=10.8),patch.object(runner.time,"time",return_value=20.0):
            self.assertAlmostEqual(fence.left(),.2,places=5)
        with patch.object(runner.time,"monotonic",return_value=10.2),patch.object(runner.time,"time",return_value=101.01):
            self.assertTrue(fence.expired())
