"""Real, local two-workspace smoke tests using only synthetic standard-library servers."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time
from unittest.mock import patch
import unittest

from agenthq import recipe

SERVER = """import os, socket, sqlite3, time
from http.server import BaseHTTPRequestHandler, HTTPServer
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        with sqlite3.connect(os.environ['AGENTHQ_RECIPE_DB']) as db:
            value=db.execute('SELECT value FROM marker').fetchone()[0]
        self.send_response(200);self.end_headers();self.wfile.write(value.encode())
    def log_message(self,*a): pass
s=HTTPServer(('127.0.0.1',0),Handler,bind_and_activate=False)
s.socket.close()
s.socket=socket.socket(fileno=int(os.environ['AGENTHQ_RECIPE_LISTEN_FD']))
s.timeout=.1
deadline=time.monotonic()+3
while time.monotonic()<deadline: s.handle_request()
s.server_close()
"""
SETUP = """import os, sqlite3
from pathlib import Path
assert not Path('.env').exists()
assert 'UNRELATED_TEST_SECRET' not in os.environ
with sqlite3.connect(os.environ['AGENTHQ_RECIPE_DB']) as db:
    db.execute('CREATE TABLE marker(value TEXT)')
    db.execute('INSERT INTO marker VALUES(?)',(os.environ['AGENTHQ_RECIPE_ID'],))
"""
TEST = """import http.client, os, sqlite3, time
with sqlite3.connect(os.environ['AGENTHQ_RECIPE_DB']) as db:
    expected=db.execute('SELECT value FROM marker').fetchone()[0]
assert expected==os.environ['AGENTHQ_RECIPE_ID']
h=http.client.HTTPConnection('127.0.0.1',int(os.environ['AGENTHQ_RECIPE_PORT']),timeout=2)
h.request('GET','/health')
r=h.getresponse()
assert r.status==200 and r.read().decode()==expected
h.close()
time.sleep(.3)
"""
ARCHIVE = """import os, sqlite3
with sqlite3.connect(os.environ['AGENTHQ_RECIPE_DB']) as db:
    assert db.execute('SELECT count(*) FROM marker').fetchone()[0]==1
"""


class RecipeTests(unittest.TestCase):
    def setUp(self):
        td=tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root=Path(td.name).resolve()
        # Keep retained synthetic workspaces within the test-owned temporary
        # root. Fixture server naturally exits within 3s and never forks.
        scratch=self.root/"fixture-workspaces"
        scratch.mkdir(mode=0o700)
        patcher=patch.object(recipe.tempfile,"tempdir",str(scratch))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.git("init","-q")
        (self.root/"setup.py").write_text(SETUP)
        (self.root/"server.py").write_text(SERVER)
        (self.root/"test.py").write_text(TEST)
        (self.root/"archive.py").write_text(ARCHIVE)
        (self.root/"build.py").write_text("assert 2+2==4\n")
        self.git("add",".")
        self.git("commit","-qm","fixture")
        self.spec={"schema":1,"repo":str(self.root),"commit":self.git("rev-parse","HEAD").strip(),
          "timeout_seconds":15,"stages":{"setup":["setup.py"],"build":["build.py"],"run":"server.py",
          "test":["test.py"],"archive":["archive.py"]}}

    def git(self,*args):
        return subprocess.check_output(["git","-c","user.name=Recipe fixture","-c","user.email=fixture@localhost",
          *args],cwd=self.root,env={"PATH":os.defpath,"HOME":str(self.root),"GIT_CONFIG_NOSYSTEM":"1"},text=True)

    def assert_uncertain(self,result):
        self.assertEqual(result["state"],"cleanup_uncertain")
        self.assertEqual(result["cleanup"],"unconfirmed")
        self.assertFalse(result["workspace_removed"])
        retained=Path(result["retained_workspace"])
        self.assertTrue(retained.is_dir())
        self.assertEqual(retained.parent,self.root/"fixture-workspaces")
        self.assertEqual(retained.stat().st_mode&0o777,0o700)
        self.assertNotIn("archive",[x["phase"] for x in result["stages"]])
        if result["stages"] and result["stages"][-1].get("cleanup")=="unconfirmed":
            self.assertFalse(result["stages"][-1]["passed"])
        return retained

    def test_natural_stage_cleanup_denial_preserves_tree_and_stops_next_launch(self):
        # Real finite, no-fork child. Mock denied group stop, then reap only
        # our independently observed naturally exited fixture in that test
        # adapter. The application must not retry or claim group cleanup.
        from agenthq import owned_lifecycle
        calls=[]
        def denied(proc):
            calls.append(proc.pid)
            observed=recipe.runner._wait_child(proc,2)
            self.assertEqual(observed,0)
            owned_lifecycle.reap_exit(proc,observed,2)
            raise recipe.runner.CleanupUncertain("synthetic group denial")
        digest=recipe.inspect(self.spec)["recipe_digest"]
        with patch.object(recipe.runner,"_stop_group",side_effect=denied):
            result=recipe.execute(self.spec,digest,True)
        retained=self.assert_uncertain(result)
        self.assertEqual(len(calls),1)
        self.assertEqual([r["phase"] for r in result["stages"]],["setup"])
        self.assertEqual(result["stages"][0]["exit_code"],0)
        self.assertTrue((retained/"workspace.sqlite").is_file())

    def test_lost_stage_identity_never_reinspects_or_signals(self):
        # Only the test retains a handle to its known finite no-fork child
        # for teardown. The recipe loses its inspection authority.
        handles=[]
        original=recipe._start
        def start(*args,**kwargs):
            proc=original(*args,**kwargs)
            handles.append(proc)
            return proc
        digest=recipe.inspect(self.spec)["recipe_digest"]
        with patch.object(recipe,"_start",side_effect=start), \
             patch.object(recipe.runner,"_wait_child",side_effect=recipe.runner.CleanupUncertain("fixture identity lost")) as wait, \
             patch.object(recipe.runner,"_stop_group") as stop:
            try:
                result=recipe.execute(self.spec,digest,True)
                self.assert_uncertain(result)
                self.assertEqual([x["phase"] for x in result["stages"]],["setup"])
                self.assertIsNone(result["stages"][0]["exit_code"])
                self.assertEqual(wait.call_count,1)
                stop.assert_not_called()
                self.assertEqual(len(handles),1)
            finally:
                for proc in handles:proc.wait(timeout=5)

    def test_lost_server_identity_skips_only_its_own_cleanup(self):
        from agenthq import owned_lifecycle
        original_start=recipe._start
        original_wait=recipe.runner._wait_child
        digest=recipe.inspect(self.spec)["recipe_digest"]
        for when in ("readiness","liveness"):
            with self.subTest(when=when):
                handles=[]
                test_started=False
                lost=[]
                stopped=[]
                def start(*args,**kwargs):
                    nonlocal test_started
                    proc=original_start(*args,**kwargs)
                    handles.append((proc,args[1]))
                    if args[1]=="test.py":test_started=True
                    return proc
                def name(proc):
                    return next(n for child,n in handles if child is proc)
                def wait(proc,timeout):
                    if name(proc)=="server.py" and (when=="readiness" or test_started):
                        lost.append(proc.pid)
                        raise recipe.runner.CleanupUncertain("fixture server identity lost")
                    return original_wait(proc,timeout)
                def stop(proc):
                    stopped.append(name(proc))
                    if name(proc)=="server.py":
                        self.fail("server stop must be skipped after identity loss")
                    # Controlled known no-descendants fixture only.
                    code=original_wait(proc,5)
                    owned_lifecycle.reap_exit(proc,code,2)
                with patch.object(recipe,"_start",side_effect=start), \
                     patch.object(recipe.runner,"_wait_child",side_effect=wait), \
                     patch.object(recipe.runner,"_stop_group",side_effect=stop):
                    try:
                        result=recipe.execute(self.spec,digest,True)
                        self.assert_uncertain(result)
                        self.assertEqual(len(lost),1)
                        self.assertEqual(stopped,["setup.py","build.py"]+(["test.py"] if when=="liveness" else []))
                        self.assertNotIn("server.py",stopped)
                        self.assertIn("run",[r["phase"] for r in result["stages"]])
                    finally:
                        # All children in this test are finite no-fork fixtures.
                        for proc,_ in handles:
                            if proc.returncode is None:proc.wait(timeout=5)

    def test_real_finite_server_cleanup_uncertainty_never_archives(self):
        # Test-only cooperative adapter for the known no-descendants fixtures,
        # NOT proof of production group termination. The adapter waits on each
        # exact naturally exiting child to avoid signaling on the test host;
        # after the real bounded HTTP fixture exits, it reports uncertainty.
        from agenthq import owned_lifecycle
        handles=[]
        original=recipe._start
        def start(*args,**kwargs):
            proc=original(*args,**kwargs)
            handles.append((proc,args[1]))
            return proc
        def stop(proc):
            script=next(name for child,name in handles if child is proc)
            observed=recipe.runner._wait_child(proc,5)
            owned_lifecycle.reap_exit(proc,observed,2)
            if script=="server.py":
                raise recipe.runner.CleanupUncertain("synthetic server denial")
        digest=recipe.inspect(self.spec)["recipe_digest"]
        with patch.object(recipe,"_start",side_effect=start),patch.object(recipe.runner,"_stop_group",side_effect=stop) as stopped:
            report=recipe.execute(self.spec,digest,True)
        self.assert_uncertain(report)
        self.assertEqual([r["phase"] for r in report["stages"]],["setup","build","run","test"])
        self.assertTrue(report["stages"][2]["passed"])
        self.assertTrue(report["stages"][3]["passed"])
        self.assertEqual(len(handles),4)
        self.assertEqual(stopped.call_count,4)
        with socket.socket() as sock:
            sock.settimeout(.3)
            self.assertNotEqual(sock.connect_ex(("127.0.0.1",report["port"])),0)

    def test_two_real_concurrent_servers_own_db_and_cleanup(self):
        # Untracked synthetic file must not cross into either workspace.
        (self.root/".env").write_text("SYNTHETIC=fixture-only")
        from unittest.mock import patch
        digest=recipe.inspect(self.spec)["recipe_digest"]
        with patch.dict(os.environ,{"UNRELATED_TEST_SECRET":"fixture-only"}):
            with ThreadPoolExecutor(max_workers=2) as pool:
                reports=list(pool.map(lambda _: recipe.execute(self.spec,digest,True),range(2)))
        self.assertEqual(len({r["port"] for r in reports}),2)
        self.assertEqual(len({r["instance"] for r in reports}),2)
        for r in reports:
            if r["state"]=="cleanup_uncertain":
                self.assert_uncertain(r)
                print("Actual two-recipe fixture:",r["state"])
                continue
            self.assertEqual(r["state"],"pass")
            self.assertTrue(r["workspace_removed"])
            self.assertEqual(r["cleanup"],"child_reaped")
            self.assertEqual([x["phase"] for x in r["stages"]],["setup","build","run","test","archive"])
            with socket.socket() as sock:
                sock.settimeout(.3)
                self.assertNotEqual(sock.connect_ex(("127.0.0.1",r["port"])),0)

    def test_failed_real_test_still_cleans_server(self):
        (self.root/"test.py").write_text("raise RuntimeError('synthetic failing test')\n")
        self.git("add","test.py")
        self.git("commit","-qm","fixture failure")
        self.spec["commit"]=self.git("rev-parse","HEAD").strip()
        digest=recipe.inspect(self.spec)["recipe_digest"]
        result=recipe.execute(self.spec,digest,True)
        if result["state"]=="cleanup_uncertain":
            self.assert_uncertain(result)
            print("Actual failing recipe fixture:",result["state"])
            return
        self.assertEqual(result["state"],"failed_or_incomplete")
        self.assertEqual(result["cleanup"],"child_reaped")
        self.assertTrue(result["workspace_removed"])
        self.assertNotIn("archive",[x["phase"] for x in result["stages"]])
        with socket.socket() as sock:
            sock.settimeout(.3)
            self.assertNotEqual(sock.connect_ex(("127.0.0.1",result["port"])),0)

    def test_explicit_review_and_path_boundaries(self):
        digest=recipe.inspect(self.spec)["recipe_digest"]
        with self.assertRaisesRegex(ValueError,"permission"):
            recipe.execute(self.spec,digest)
        self.spec["timeout_seconds"]=10
        with self.assertRaisesRegex(ValueError,"changed"):
            recipe.execute(self.spec,digest,True)
        self.spec["stages"]["run"]="../server.py"
        with self.assertRaises(ValueError):
            recipe.inspect(self.spec)

    def test_tracked_secret_like_name_refused(self):
        (self.root/".env").write_text("fixture=not-a-secret")
        self.git("add",".env")
        self.git("commit","-qm","fixture named config")
        self.spec["commit"]=self.git("rev-parse","HEAD").strip()
        with self.assertRaisesRegex(ValueError,"credential-like"):
            recipe.inspect(self.spec)

    def test_modified_script_in_earlier_stage_refused(self):
        (self.root/"build.py").write_text("from pathlib import Path\nPath('test.py').write_text('pass')\n")
        self.git("add","build.py")
        self.git("commit","-qm","fixture stage modifies another script")
        self.spec["commit"]=self.git("rev-parse","HEAD").strip()
        digest=recipe.inspect(self.spec)["recipe_digest"]
        # Known finite fixture scripts: natural direct exit adapter only, to
        # test the digest fence independently of host group-stop availability.
        # No assertion here that real worker group cleanup is supported.
        from agenthq import owned_lifecycle
        def natural(proc):
            code=recipe.runner._wait_child(proc,5)
            owned_lifecycle.reap_exit(proc,code,2)
        with patch.object(recipe.runner,"_stop_group",side_effect=natural):
            with self.assertRaisesRegex(ValueError,"script changed"):
                recipe.execute(self.spec,digest,True)
