"""Integration with an actual, disposable child, inactive sentinel and local HTTP.
The fake Codex executable uses no credentials, model, network or real projects.
"""
from contextlib import closing
import http.client
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from agenthq import core, mission, run_monitor, server


@unittest.skipUnless(os.name == "posix", "macOS/Linux runner")
class RunInspector(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.repo = self.root / "sample"
        self.repo.mkdir()
        self.db = str(self.root / "test.sqlite")
        self.cli = str(Path(__file__).resolve().parents[1] / "bin/agent-hq")
        self.env = dict(AGENTHQ_DB=self.db, PATH=str(self.root)+os.pathsep+os.environ["PATH"],
                        HOME=str(self.root), CODEX_HOME=str(self.root), GIT_CONFIG_NOSYSTEM="1",
                        PYTHONDONTWRITEBYTECODE="1")
        def git(*args):
            subprocess.run(["git", "-C", str(self.repo), *args], env=self.env, check=True, capture_output=True)
        git("init", "-q")
        git("-c", "user.name=Fixture", "-c", "user.email=fixture@localhost",
            "-c", "commit.gpgSign=false", "commit", "-qm", "base", "--allow-empty")
        self.conn = core.connect(self.db)
        self.addCleanup(self.conn.close)
        self.pid = core.register(self.conn, str(self.repo))["id"]
        self.mid = mission.create_mission(self.conn, self.pid, "Fixture release")["id"]
        self.tid = mission.add_task(self.conn, self.mid, "Recovery fixture", body="PRIVATE-PROMPT-DO-NOT-EXPORT",
                                    checks=[{"argv":["git","diff","--check"]}])["id"]
        env = patch.dict(os.environ, {"AGENTHQ_DB":self.db})
        env.start()
        self.addCleanup(env.stop)
        self.web = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        t = threading.Thread(target=self.web.serve_forever, kwargs={"poll_interval": .025}, daemon=True)
        t.start()
        self.addCleanup(self.web.server_close)
        self.addCleanup(self.web.shutdown)

    def state(self):
        with closing(http.client.HTTPConnection("127.0.0.1", self.web.server_port, timeout=3)) as c:
            c.request("GET", "/api/state")
            r = c.getresponse()
            self.assertEqual(r.status, 200)
            return json.loads(r.read())["mission_control"]

    def fake(self, body):
        p = self.root/"codex"
        p.write_text("#!"+sys.executable+"\nimport os, signal, sys, time\nfrom pathlib import Path\n"
                     "sys.stdin.read()\n"+body)
        p.chmod(0o700)

    def command(self, *args):
        return [sys.executable,self.cli,"mission",*[str(a) for a in args]]

    def cli_result(self, *args, ok=True):
        p=subprocess.run(self.command(*args),env=self.env,cwd=self.repo,text=True,capture_output=True,timeout=10)
        if ok:
            self.assertEqual(p.returncode,0,p.stderr)
            return json.loads(p.stdout)
        self.assertNotEqual(p.returncode,0)
        return p

    def execute(self):
        return subprocess.Popen(self.command("run",self.mid,"--project-root",self.repo,
            "--worktree-root",self.root/"trees","--owner","operator","--allow-execute","--timeout","45"),
            env=self.env,cwd=self.repo,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)

    def until(self, condition, timeout=10):
        end=time.monotonic()+timeout
        while time.monotonic()<end:
            result=condition()
            if result:return result
            time.sleep(.05)
        self.fail("Synthetic condition not observed")

    def test_scoped_cancel_observed_disconnect_retry_and_verified_handoff(self):
        self.fake("Path('partial.txt').write_text('retained')\ntime.sleep(35)")
        p=self.execute()
        sentinel=subprocess.Popen([sys.executable,"-c","import time;time.sleep(60)"])
        try:
            self.until(lambda: list((self.root/"trees").glob("*/partial.txt")))
            a=self.state()["attempts"][0]
            aid=a["id"]
            self.assertEqual(a["runtime"]["health"],"recent")
            self.assertFalse(a["lease_expired"])
            self.cli_result("cancel", self.tid, "--attempt", aid+1, ok=False)
            # Pause the *owning wrapper*, not the fixture child. A valid lease is
            # not evidence that the worker can currently report health.
            p.send_signal(signal.SIGSTOP)
            try:
                stale=self.until(lambda:next((a for a in self.state()["attempts"]
                                 if a["runtime"]["health"]=="stale"),None),timeout=10)
                self.assertFalse(stale["lease_expired"])
                first=self.cli_result("cancel",self.tid,"--attempt",aid)
                self.assertEqual(first,self.cli_result("cancel",self.tid,"--attempt",aid))
                self.assertEqual(self.state()["attempts"][0]["status"],"running")
            finally:
                p.send_signal(signal.SIGCONT)
            stdout,stderr=p.communicate(timeout=10)
            self.assertEqual(p.returncode,1,stderr)
            self.assertEqual(json.loads(stdout)["status"],"interrupted")
            self.assertIsNone(sentinel.poll())
            first=self.cli_result("handoff",self.tid,"--attempt",aid)
            self.assertEqual(first["runtime"]["health"],"ended")
            self.assertLess(first["runtime"]["exit_code"],0)
            self.assertFalse(first["evidence"])
            self.cli_result("requeue",self.tid,"--attempt",aid+1,ok=False)
            self.cli_result("requeue",self.tid,"--attempt",aid)
            self.fake("assert Path('partial.txt').read_text()=='retained'\nPath('done').touch()")
            retry=self.execute()
            _,err=retry.communicate(timeout=10)
            self.assertEqual(retry.returncode,0,err)
            self.cli_result("cancel",self.tid,"--attempt",aid,ok=False)
            self.cli_result("verify",self.tid,"--allow-execute")
            handoff=self.cli_result("inspect",self.tid)
            self.assertEqual(handoff["status"],"verified")
            self.assertNotEqual(handoff["runtime"]["handle"],first["runtime"]["handle"])
            self.assertEqual(handoff["evidence"][0]["sha"],handoff["checkpoint_sha"])
            self.assertTrue(handoff["evidence"][0]["passed"])
            self.assertIn(first["checkpoint_sha"],[e.get("sha") for e in handoff["events"]
                if e["attempt_id"]==handoff["attempt_id"] and e["kind"]=="checkpoint"])
            self.assertIn("requeued",[e["kind"] for e in handoff["events"]])
            for marker in ["PRIVATE-PROMPT","partial.txt","--check",str(self.root),"lease_token","lease_digest","session_id"]:
                self.assertNotIn(marker,json.dumps(handoff))
            with closing(http.client.HTTPConnection("127.0.0.1", self.web.server_port, timeout=3)) as c:
                c.request("GET", "/api/handoff/%d/%d" % (self.tid, aid))
                r = c.getresponse()
                self.assertEqual(r.status, 200)
                exported = json.loads(r.read())
                self.assertEqual(exported["checkpoint_sha"],first["checkpoint_sha"])
                self.assertEqual(exported["runtime"],first["runtime"])
                c.request("GET", "/api/handoff/%d/%d" % (self.tid+1, aid))
                self.assertEqual(c.getresponse().status, 404)
            self.assertIsNone(sentinel.poll())
        finally:
            if p.poll() is None:
                p.send_signal(signal.SIGCONT)
                p.terminate()
            p.communicate(timeout=10)
            sentinel.terminate()
            sentinel.wait(timeout=3)

    def test_real_child_kill_then_retry_timeline(self):
        self.fake("Path('before-kill').touch()\nos.kill(os.getpid(),signal.SIGKILL)")
        p=self.execute()
        _,err=p.communicate(timeout=10)
        self.assertEqual(p.returncode,1,err)
        first=self.cli_result("handoff",self.tid)
        self.assertEqual((first["status"],first["runtime"]["exit_code"]),("failed",-signal.SIGKILL))
        self.cli_result("requeue",self.tid)
        self.fake("assert Path('before-kill').exists()")
        p=self.execute()
        _,err=p.communicate(timeout=10)
        self.assertEqual(p.returncode,0,err)
        data=self.state()
        events=data["events"]
        kinds=[e["kind"] for e in events]
        for kind in ["runtime_started","checkpoint","runtime_stopped","attempt_finished","requeued"]:
            self.assertIn(kind,kinds)
        self.assertTrue(any(e.get("exit_code")==-signal.SIGKILL for e in events))
        self.assertEqual(first["checkpoint_sha"],data["attempts"][1]["checkpoint_sha"])
        self.assertEqual(len(data["evidence"]),0)

    @unittest.skipUnless(os.environ.get("PLAYWRIGHT_MODULE"), "optional local browser tooling")
    def test_browser_retains_prior_attempt_details_focus_and_redacted_export(self):
        self.fake("Path('partial.txt').touch()\nos.kill(os.getpid(),signal.SIGKILL)")
        first = self.execute()
        first.communicate(timeout=10)
        self.assertEqual(first.returncode, 1)
        self.cli_result("requeue", self.tid, "--attempt", 1)
        self.fake("assert Path('partial.txt').exists()\nPath('active.txt').touch()\ntime.sleep(40)")
        active = self.execute()
        try:
            self.until(lambda: list((self.root/"trees").glob("*/active.txt")))
            script = Path(__file__).with_name("inspect_run_browser.cjs")
            env = dict(os.environ, BASE="http://127.0.0.1:%s" % self.web.server_port)
            subprocess.run(["node", str(script)], env=env, check=True, timeout=32)
        finally:
            if active.poll() is None:
                active.terminate()
            active.communicate(timeout=10)

    def test_manual_lease_has_no_observation_and_no_cancel_target(self):
        job=mission.claim_next(self.conn,self.mid,"manual")
        self.assertEqual(self.state()["attempts"][0]["runtime"]["health"],"unobserved")
        self.cli_result("cancel",self.tid,"--attempt",job["attempt_id"],ok=False)
        self.assertNotIn(job["lease_token"],json.dumps(self.cli_result("handoff",self.tid)))
        with self.assertRaises(ValueError):
            run_monitor.handoff(self.conn,self.tid,job["attempt_id"]+1)
