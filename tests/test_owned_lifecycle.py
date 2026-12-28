"""Exact synthetic fixture cooperative cancel and uncertainty fencing, no OS signals."""
import contextlib
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from agenthq import core, mission, owned_lifecycle as lifecycle, runner
from demo import mission_demo


class CooperativeFixtureTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(prefix="hq-owned-fixture-");self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name).resolve();self.worker=lifecycle.create_fixture(self.base/"fixture-codex")
        self.tree=self.base/"tree";self.tree.mkdir()
        self.argv=[str(self.worker.path),"exec","--sandbox","workspace-write","--ephemeral","--json","-"]

    def child(self,count,wrong_nonce=False):
        (self.tree/"counter.py").write_text("COUNT = %d\n"%count)
        c=lifecycle.Channel(self.worker,str(self.worker.path),self.argv)
        env=c.spawn_env(os.environ)
        if wrong_nonce:env["AGENTHQ_FIXTURE_NONCE"]="f"*32
        try:
            proc=subprocess.Popen(self.argv,cwd=self.tree,env=env,stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                                  pass_fds=c.child_fds(),start_new_session=True)
        except BaseException:c.close();raise
        c.attach(proc)
        def finish():
            c.close()
            # Never signal a PID from a test cleanup. The exact fixture exits
            # on control EOF or its own maximum lifetime.
            proc.wait(timeout=16)
            proc.stdout.close()
        self.addCleanup(finish)
        return c,proc

    def test_actual_private_cancel_receipt_exit_no_signal(self):
        c,proc=self.child(0)
        c.hello(time.monotonic()+2)
        end=time.monotonic()+2
        while (self.tree/"counter.py").read_text()!="COUNT = 1\n" and time.monotonic()<end:time.sleep(.02)
        self.assertEqual((self.tree/"counter.py").read_text(),"COUNT = 1\n")
        with patch.object(os,"killpg",side_effect=AssertionError("no signals")),patch.object(os,"kill",side_effect=AssertionError("no signals")):
            self.assertEqual(c.finish(None),75)
        self.assertEqual(proc.returncode,75);self.assertTrue(c.hello_verified)

    def test_normal_completion_receipt_and_direct_exit(self):
        c,proc=self.child(1);c.hello(time.monotonic()+2)
        observed=proc.wait(timeout=4)
        with patch.object(os,"killpg",side_effect=AssertionError("no signals")):
            self.assertEqual(c.finish(observed),0)
        self.assertEqual((self.tree/"counter.py").read_text(),"COUNT = 2\n")

    def test_eof_abort_is_not_a_cancel_receipt(self):
        c,proc=self.child(0);c.hello(time.monotonic()+2)
        c._close("command_w")
        observed=proc.wait(timeout=4);self.assertEqual(observed,76)
        with self.assertRaises(lifecycle.LifecycleError):c.finish(observed)

    def test_wrong_nonce_fails_identity_and_cleanup_without_signals(self):
        c,proc=self.child(0,wrong_nonce=True)
        with self.assertRaises(lifecycle.LifecycleError):c.hello(time.monotonic()+2)
        with patch.object(os,"killpg",side_effect=AssertionError("no signals")):
            with self.assertRaises(lifecycle.LifecycleError):c.finish(None)
        self.assertEqual(proc.wait(timeout=4),76)

    def test_tamper_and_wrong_scope_denied_before_spawn(self):
        with self.assertRaises(lifecycle.LifecycleError):
            self.worker.scope(self.base/"other.db",self.base/"example",self.base/"worktrees",str(self.worker.path))
        self.worker.path.write_text("not the reviewed fixture")
        with self.assertRaises(lifecycle.LifecycleError):self.worker.verify(str(self.worker.path))
        with self.assertRaises(FileExistsError):lifecycle.create_fixture(self.worker.path)


class RunnerFenceTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(prefix="hq-owned-runner-");self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name).resolve()
        self.repo=self.base/"example";self.repo.mkdir()
        mission_demo.git(self.repo,"init","-q")
        (self.repo/"counter.py").write_text("COUNT = 0\n")
        mission_demo.git(self.repo,"add","counter.py")
        mission_demo.git(self.repo,"commit","-qm","synthetic base")
        self.initial=mission_demo.git(self.repo,"rev-parse","HEAD")
        self.fixture=lifecycle.create_fixture(self.base/"fixture-codex")
        self.db=self.base/"missions.db";self.conn=core.connect(str(self.db));self.addCleanup(self.conn.close)
        self.pid=core.register(self.conn,str(self.repo))["id"]
        self.mid=mission.create_mission(self.conn,self.pid,"fixture")["id"]
        self.tid=mission.add_task(self.conn,self.mid,"fixture")["id"]

    def run_fixture(self,**kw):
        args=dict(project_root=self.repo,worktree_root=self.base/"worktrees",allow_execute=True,
                  timeout=1.8,lease_seconds=10,codex_bin=str(self.fixture.path),cooperative_fixture=self.fixture)
        args.update(kw);return runner.run_next(str(self.db),self.mid,"fixture",**args)

    def test_actual_runner_cancel_checkpoints_and_ends_runtime(self):
        with patch.object(os,"killpg",side_effect=AssertionError("no signals")),patch.object(os,"kill",side_effect=AssertionError("no signals")):
            result=self.run_fixture()
        self.assertEqual(result["status"],"interrupted")
        snap=mission.snapshot(self.conn,self.mid)
        a=snap["attempts"][0];self.assertEqual(a["runtime"]["exit_code"],75)
        self.assertIsNotNone(a["runtime"]["ended_at"])
        self.assertEqual(mission_demo.git(self.repo,"show",a["checkpoint_sha"]+":counter.py"),"COUNT = 1")
        self.assertNotEqual(a["checkpoint_sha"],self.initial)
        mission.requeue(self.conn,self.tid)

    def test_lost_cleanup_receipt_preserves_checkpoint_and_fences_expiry_requeue(self):
        # Simulate loss AFTER the real exact direct worker has voluntarily
        # exited; don't leave a live process merely to test error bookkeeping.
        real=lifecycle.Channel.finish
        def lose(channel,observed_exit):
            real(channel,observed_exit)
            raise lifecycle.LifecycleError("synthetic receipt sink failure")
        with patch.object(lifecycle.Channel,"finish",side_effect=None,autospec=True) as method:
            method.side_effect=lose
            with patch.object(os,"killpg",side_effect=AssertionError("no signals")):
                with self.assertRaises(runner.CleanupUncertain):self.run_fixture()
        snap=mission.snapshot(self.conn,self.mid);a=snap["attempts"][0]
        self.assertEqual(a["status"],"running");self.assertEqual(a["checkpoint_sha"],self.initial)
        self.assertIsNone(a["runtime"]["ended_at"])
        self.assertEqual([x["kind"] for x in snap["events"]].count("runtime_cleanup_uncertain"),1)
        with self.assertRaisesRegex(ValueError,"cleanup unconfirmed"):mission.requeue(self.conn,self.tid)
        self.conn.execute("UPDATE mission_attempts SET lease_expires_at=0 WHERE id=?",(a["id"],));self.conn.commit()
        self.assertEqual(mission.expire_leases(self.conn,self.mid),1)
        self.assertEqual(mission.get_task(self.conn,self.tid)["status"],"interrupted")
        self.assertEqual(mission.get_attempt(self.conn,a["id"])["checkpoint_sha"],self.initial)
        with self.assertRaisesRegex(ValueError,"cleanup unconfirmed"):mission.requeue(self.conn,self.tid)
        self.assertIsNone(mission.claim_next(self.conn,self.mid,"replacement"))
        # Even a forced queued status in this disposable fixture cannot bypass
        # the explicit known-uncertain runtime marker in the claim path.
        self.conn.execute("UPDATE mission_tasks SET status='queued' WHERE id=?",(self.tid,));self.conn.commit()
        self.assertIsNone(mission.claim_next(self.conn,self.mid,"replacement"))

    def test_synthetic_fixture_cannot_be_a_signed_or_foreign_dispatch(self):
        with self.assertRaises(runner.RunnerError):
            self.run_fixture(dispatcher_before_spawn=lambda *a:time.time()+5)
        self.assertEqual(mission.get_task(self.conn,self.tid)["status"],"queued")

    def test_failed_uncertainty_event_sink_still_fenced_by_open_runtime(self):
        real=lifecycle.Channel.finish
        def lose(channel,observed_exit):
            real(channel,observed_exit)
            raise lifecycle.LifecycleError("synthetic receipt lost")
        with patch.object(lifecycle.Channel,"finish",autospec=True,side_effect=lose), \
             patch.object(runner.run_monitor.Observation,"uncertain",side_effect=ValueError("fixture event sink failure")):
            with self.assertRaises(runner.CleanupUncertain):self.run_fixture()
        snap=mission.snapshot(self.conn,self.mid);a=snap["attempts"][0]
        self.assertIsNone(a["runtime"]["ended_at"])
        self.assertNotIn("runtime_cleanup_uncertain",[e["kind"] for e in snap["events"]])
        self.conn.execute("UPDATE mission_attempts SET lease_expires_at=0 WHERE id=?",(a["id"],));self.conn.commit()
        mission.expire_leases(self.conn,self.mid)
        with self.assertRaisesRegex(ValueError,"cleanup unconfirmed"):mission.requeue(self.conn,self.tid)
        self.assertIsNone(mission.claim_next(self.conn,self.mid,"replacement"))

    def test_pre_spawn_intent_crash_and_malformed_exit_fence(self):
        j=mission.claim_next(self.conn,self.mid,"fixture",lease_seconds=10)
        observation=runner.run_monitor.Observation(self.conn,j)
        observation.intent()
        self.conn.execute("UPDATE mission_attempts SET lease_expires_at=0 WHERE id=?",(j["attempt_id"],));self.conn.commit()
        self.assertEqual(mission.expire_leases(self.conn,self.mid),1)
        with self.assertRaisesRegex(ValueError,"cleanup unconfirmed"):mission.requeue(self.conn,self.tid)
        self.assertIsNone(mission.claim_next(self.conn,self.mid,"replacement"))
        # An exact known-no-spawn refusal is a distinct receipt; not a fake end.
        observation.refused()
        mission.requeue(self.conn,self.tid)
        j=mission.claim_next(self.conn,self.mid,"fixture",lease_seconds=10)
        observation=runner.run_monitor.Observation(self.conn,j);observation.intent();observation.start()
        self.conn.execute("UPDATE mission_runtime SET ended_at=1,exit_code=NULL WHERE attempt_id=?",(j["attempt_id"],))
        self.conn.execute("UPDATE mission_attempts SET lease_expires_at=0 WHERE id=?",(j["attempt_id"],));self.conn.commit()
        mission.expire_leases(self.conn,self.mid)
        with self.assertRaisesRegex(ValueError,"cleanup unconfirmed"):mission.requeue(self.conn,self.tid)

    def test_old_uncertain_attempt_fences_even_if_current_attempt_changed(self):
        j=mission.claim_next(self.conn,self.mid,"fixture",lease_seconds=10)
        observation=runner.run_monitor.Observation(self.conn,j);observation.start()
        # Force a historic inconsistent transition in this *synthetic* DB to
        # simulate the old admission race; it must never bypass the new guard.
        self.conn.execute("UPDATE mission_attempts SET status='interrupted',lease_expires_at=NULL,lease_digest=NULL WHERE id=?",(j["attempt_id"],))
        self.conn.execute("UPDATE mission_tasks SET status='queued' WHERE id=?",(self.tid,));self.conn.commit()
        self.assertIsNone(mission.claim_next(self.conn,self.mid,"replacement"))
        observation.uncertain()
        self.assertTrue(mission._cleanup_uncertain(self.conn,self.tid))


class OwnedIdentityPreflightTests(unittest.TestCase):
    def test_denial_requires_independent_inventory_before_reap(self):
        from unittest.mock import Mock
        import errno
        for alone in (False, True):
            proc = Mock(pid=1234, returncode=None)
            events = []
            def inventory(child, error):
                events.append("inventory")
                return alone
            with patch.object(lifecycle, "peek_exit", return_value=None), \
                 patch.object(os, "killpg", side_effect=PermissionError(errno.EPERM, "denied")) as signal_group, \
                 patch.object(lifecycle, "wait_exit", side_effect=lambda *a: events.append("exit") or 0), \
                 patch.object(lifecycle, "_darwin_exited_group", side_effect=inventory), \
                 patch.object(lifecycle, "reap_exit", side_effect=lambda *a: events.append("reap") or 0):
                if alone:
                    self.assertEqual(lifecycle.stop_group(proc), 0)
                else:
                    with self.assertRaises(lifecycle.LifecycleError):
                        lifecycle.stop_group(proc)
                self.assertEqual(events, ["exit", "inventory", "reap"])
                signal_group.assert_called_once()

    def test_denied_unreaped_identity_never_signals(self):
        from unittest.mock import Mock
        proc=Mock(pid=1234,returncode=None)
        with patch.object(lifecycle,"peek_exit",side_effect=lifecycle.LifecycleError("identity denied")), \
             patch.object(os,"killpg",side_effect=AssertionError("must not signal denied identity")) as sig:
            with self.assertRaises(lifecycle.LifecycleError):lifecycle.stop_group(proc)
        sig.assert_not_called();proc.kill.assert_not_called()

    def test_nondefault_sigchld_rejects_owned_execution(self):
        import signal
        with patch.object(signal,"getsignal",return_value=signal.SIG_IGN):
            with self.assertRaises(lifecycle.LifecycleError):lifecycle.child_preflight()
