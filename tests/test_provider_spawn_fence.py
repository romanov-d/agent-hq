"""Regression: local version/help probes never authorize a stale model process."""
import subprocess
import sys
import tempfile
from pathlib import Path
import threading
import unittest
from unittest.mock import patch

from agenthq import core, mission, runner, providers


class ProviderLaunchFence(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.repo=self.root/"project"
        self.repo.mkdir()
        def git(*args):
            subprocess.run(["git","-C",str(self.repo),*args],check=True,capture_output=True)
        git("init","-q");git("config","user.name","Synthetic");git("config","user.email","synthetic@localhost")
        (self.repo/"input").write_text("baseline")
        git("add",".");git("commit","-qm","fixture")
        self.db=self.root/"store.sqlite"
        self.conn=core.connect(str(self.db));self.addCleanup(self.conn.close)
        project=core.register(self.conn,str(self.repo))
        self.mid=mission.create_mission(self.conn,project["id"],"Launch fence fixture")["id"]
        self.task=mission.add_task(self.conn,self.mid,"Only synthetic test",provider_profile={"model":"fixture-model"})
        self.exe=self.root/"fixture"
        self.spawns=[]
    def fake(self, delay):
        self.exe.write_text("#!"+sys.executable+"\n"+"""
import sys,time,json
from pathlib import Path
if sys.argv[1:]==["--version"]:
    print("codex-cli 1.2.3")
elif "--help" in sys.argv:
    time.sleep("""+repr(delay)+""")
    print("--model --json --ephemeral --sandbox")
else:
    Path("launched.txt").write_text("synthetic execution")
    print(json.dumps({"type":"turn.completed","usage":{"input_tokens":1,"output_tokens":1}}))
""");self.exe.chmod(0o700)
    def run_worker(self, **kw):
        original=subprocess.Popen
        def observed(argv,*a,**kwargs):
            if "--ephemeral" in argv and "--json" in argv:
                self.spawns.append("actual worker subprocess launch")
            return original(argv,*a,**kwargs)
        args={"lease_seconds":10,"timeout":15};args.update(kw)
        with patch("subprocess.Popen",side_effect=observed):
            return runner.run_next(str(self.db),self.mid,"synthetic",project_root=self.repo,
                                   worktree_root=self.root/"trees",allow_execute=True,codex_bin=str(self.exe),**args)
    def test_slow_metadata_probe_expires_lease_before_spawn(self):
        self.fake(3)
        with self.assertRaises(runner.LeaseLost):
            self.run_worker(lease_seconds=2)
        self.assertEqual(self.spawns,[])
        current=mission.get_task(self.conn,self.task["id"])
        self.assertTrue(current["lease_expired"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM mission_provider_runs").fetchone()[0],0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM mission_runtime").fetchone()[0],0)
        self.assertEqual(mission.expire_leases(self.conn,self.mid),1)
        self.assertEqual(mission.get_task(self.conn,self.task["id"])["status"],"interrupted")
    def test_quick_probe_and_live_lease_launch_once(self):
        self.fake(.05)
        result=self.run_worker()
        self.assertEqual(result["status"],"review")
        self.assertEqual(len(self.spawns),1)
        self.assertEqual(self.conn.execute("SELECT outcome FROM mission_provider_runs").fetchone()[0],"completed")
    def test_deadline_exhausted_during_metadata_probe_never_launches(self):
        self.fake(.6)
        result=self.run_worker(timeout=.2)
        self.assertEqual(result["status"],"interrupted")
        self.assertIn("before worker launch",result["runner_message"])
        self.assertEqual(self.spawns,[])
    def test_cancellation_during_metadata_probe_never_launches(self):
        self.fake(.8)
        cancel=threading.Event()
        real_probe=providers.probe
        def cancelled_probe(*args):
            # Deterministic cancellation while the runner is waiting for metadata,
            # independent of the speed of Git setup or the test host.
            cancel.set()
            return real_probe(*args)
        with patch("agenthq.providers.probe",side_effect=cancelled_probe):
            result=self.run_worker(cancel_event=cancel)
        self.assertIsNotNone(result)
        self.assertEqual(result["status"],"interrupted")
        self.assertEqual(self.spawns,[])
