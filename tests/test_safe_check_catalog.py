"""Exact synthetic Git scope; all plans only inspect metadata."""
import json
import os
import shutil
import unittest
from unittest.mock import patch

from agenthq import playbook_catalog, safe_check_catalog as checks
import test_stack_detection as stack_fixture


@unittest.skipUnless(shutil.which("git") and os.name=="posix","local Git fixture required")
class SafeCheckTests(unittest.TestCase):
    def setUp(self):
        self.fixture=stack_fixture.StackTests()
        self.addCleanup(self.fixture.doCleanups); self.fixture.setUp()
        self.conn=self.fixture.conn
        # Package script cannot escape. These are intentionally inert manifest
        # entries that must never be returned as a selectable command.
        marker=self.fixture.root/"must-not-execute"
        self.repo,self.project,self.sha=self.fixture.create("checks",{
            "README.md":"synthetic project",
            "apps/web/package.json":json.dumps({"dependencies":{"next":"1","react":"2"},"scripts":{"test":"touch "+str(marker)}}),
            "apps/backend/requirements.txt":"fastapi>=1\n",
            "apps/ios/App.xcodeproj/project.pbxproj":"IPHONEOS_DEPLOYMENT_TARGET = 17.0;",
            "apps/android/build.gradle.kts":'plugins { id("com.android.application") }',
            "apps/rust/Cargo.toml":'[package]\nname="fixture"\n[dependencies]\nclap="4"\n',
            "infra/.terraform.lock.hcl":"fixture dependency lock\n"})
        self.marker=marker

    def plan(self,pack,target,root=".",**kwargs):
        return checks.plan(self.conn,self.project["id"],self.project["scope_token"],
            self.sha,pack=pack,target=target,component_root=root,**kwargs)

    def test_all_playbooks_have_exact_gate_adapters_and_explicit_targets(self):
        catalog={p["pack"]:p for p in checks.catalog()}
        self.assertEqual(len(catalog),23)
        for row in playbook_catalog.catalog():
            entry=catalog[row["id"]]
            self.assertEqual(entry["playbook_digest"],row["digest"])
            self.assertEqual(len(entry["gates"]),row["gate_count"])
            self.assertTrue(entry["targets"])
            self.assertTrue(all(g["review_required"] for g in entry["gates"]))
        # Crosscutting and manually selected packs may be reviewed against a
        # component without a detected stack, never treated as active.
        from agenthq import stack_detection
        detection=stack_detection.detect(self.conn,self.project["id"],self.project["scope_token"],self.sha)
        # Reuse a genuine EXACT observation to keep the 23-plan matrix cheap,
        # while the individual end-to-end tests perform full Git observation.
        with patch("agenthq.safe_check_catalog.stacks.detect",return_value=detection):
            for key,entry in catalog.items():
                result=self.plan(key,entry["targets"][0])
                self.assertEqual(len(result["checks"]),len(entry["gates"]))
                self.assertTrue(all(g["status"] in ("human","unverified") for g in result["checks"]))
                self.assertFalse(result["execution_authorized"] or result["release_ready"])

    def test_exact_scoped_component_and_existing_qa_only_no_project_scripts(self):
        before=self.conn.total_changes
        a=self.plan("web-app","web-browser","apps/web")
        b=self.plan("backend-api","local-service","apps/backend")
        self.assertEqual(a["source_declaration"]["status"],"present")
        self.assertEqual(a["source_declaration"]["basis"],"declared")
        self.assertEqual({x["id"] for x in a["prerequisites"]},{"node"})
        self.assertEqual({x["id"] for x in b["prerequisites"]},{"python"})
        self.assertEqual(b["source_declaration"]["status"],"present")
        self.assertEqual(b["checks"][1]["existing_adapter"],"agenthq.qa_plan.generate")
        self.assertEqual(self.conn.total_changes,before)
        self.assertFalse(self.marker.exists())
        self.assertNotIn(str(self.marker),json.dumps(a))
        self.assertNotIn(self.project["scope_token"],json.dumps(a))
        self.assertEqual(a,self.plan("web-app","web-browser","apps/web"))
        self.assertNotEqual(a["plan_digest"],b["plan_digest"])

    def test_historical_and_dirty_checkout_do_not_change_evidence(self):
        a=self.plan("web-app","web-browser","apps/web")
        (self.repo/"apps/web/package.json").write_text('{"dependencies":{"expo":"1"}}')
        self.assertEqual(self.plan("web-app","web-browser","apps/web"),a)
        self.fixture.git(self.repo,"add",".");self.fixture.git(self.repo,"commit","-qm","synthetic second commit")
        b=self.plan("web-app","web-browser","apps/web")
        self.assertTrue(b["stale"])
        self.assertEqual(a["source_declaration"],b["source_declaration"])
        self.assertNotEqual(a["plan_digest"],b["plan_digest"])
        self.assertFalse(b["execution_authorized"])

    def test_native_and_infra_prerequisites_only_no_version_probe(self):
        with patch("agenthq.safe_check_catalog.platform.system",return_value="Linux"),patch("agenthq.safe_check_catalog.shutil.which",
                side_effect=lambda binary: "/candidate/"+binary if binary in ("java","terraform") else None) as probe:
            ios=self.plan("mobile-ios","ios-device","apps/ios",probe_local_tools=True)
            android=self.plan("mobile-android","android-emulator","apps/android",probe_local_tools=True)
            infra=self.plan("infra-runbook","local-infra-fixture","infra",probe_local_tools=True)
        self.assertEqual(ios["prerequisites"][0]["basis"],"requires_macOS")
        self.assertTrue(any(row["status"]=="human" for row in ios["checks"]))
        self.assertEqual({x["id"]:x["status"] for x in android["prerequisites"]},{"adb":"missing","java":"present"})
        self.assertEqual(infra["source_declaration"]["status"],"present")
        self.assertEqual(infra["source_declaration"]["basis"],"presence")
        self.assertIsNone(infra["prerequisites"][0]["command"])
        self.assertEqual({c.args[0] for c in probe.call_args_list},{"java","adb","terraform"})
        self.assertFalse(any(p["sdk_verified"] or p["version_verified"] or p["executable_reviewed"] for p in android["prerequisites"]))
        self.assertNotIn("/candidate/",json.dumps(android))
        self.assertFalse(android["runtime_verified"])

    def test_invalid_target_scope_and_traversal_fail_before_any_probes(self):
        with patch("agenthq.safe_check_catalog.shutil.which",side_effect=AssertionError):
            for pack,target,root in (
                    ("mobile-ios","ios-execute","apps/ios"),
                    ("backend-api","https://private","apps/backend"),
                    ("shell","local-fixture","."),
                    (["mobile-ios"],"ios-device","apps/ios"),
                    ("web-app","web-browser","../other"),
                    ("web-app","web-browser","/tmp"),
                    ("web-app","web-browser","apps/nonexistent"),
                    ("web-app","web-browser","apps/web/package.json")):
                with self.assertRaises(ValueError):self.plan(pack,target,root,probe_local_tools=True)
            kwargs={"pack":"web-app","target":"web-browser","component_root":"apps/web","probe_local_tools":True}
            with self.assertRaises(ValueError):checks.plan(self.conn,self.project["id"],"0"*32,self.sha,**kwargs)
            with self.assertRaises(ValueError):checks.plan(self.conn,self.project["id"],self.project["scope_token"],"HEAD",**kwargs)

    def test_explicit_unproved_or_unobserved_stack_is_not_detection(self):
        one=self.plan("mobile-ios","ios-simulator","apps/web")
        two=self.plan("ai-eval","local-fixture","apps/web")
        self.assertEqual(one["source_declaration"]["status"],"missing")
        self.assertEqual(two["source_declaration"]["status"],"unverified")
        self.assertEqual(one["source_declaration"]["evidence"],[])
        self.assertFalse(one["runtime_verified"])

    def test_cli_requires_explicit_scope_and_no_execution_or_plaintext_pipe(self):
        import subprocess
        import sys
        db=str(self.fixture.root/"stack.db")
        args=[sys.executable,"-B","-m","agenthq.safe_check_catalog","--db",db,
            "--project",str(self.project["id"]),"--commit",self.sha,"--pack","web-app",
            "--target","web-browser","--component","apps/web"]
        token=self.project["scope_token"]
        for tail,code in (([],1),(["--execute"],2),(["--scope-token",token],2)):
            cp=subprocess.run(args+tail,input=token+"\n",capture_output=True,text=True,timeout=10)
            self.assertEqual(cp.returncode,code)
            self.assertNotIn(token,cp.stdout+cp.stderr)
            self.assertFalse(cp.stdout)
        cp=subprocess.run([sys.executable,"-B","-m","agenthq.safe_check_catalog","--pack","web-app"],
                          capture_output=True,text=True,timeout=10)
        self.assertEqual(cp.returncode,2)

    def test_cli_readonly_owner_workspace_and_foreign_token_no_disclosure(self):
        import io
        from contextlib import redirect_stdout,redirect_stderr
        from agenthq import team_cli
        db=str(self.fixture.root/"stack.db")
        args=["--db",db,"--project",str(self.project["id"]),"--commit",self.sha,
            "--pack","web-app","--target","web-browser","--component","apps/web"]
        _,foreign,foreign_sha=self.fixture.create("foreign-cli",{"package.json":'{"dependencies":{"next":"1"}}'})
        # Use the real second registration instead of a randomly invalid token.
        for token,extra,code in ((foreign["scope_token"],[],1),
                                 (self.project["scope_token"],["--commit",foreign_sha],1),
                                 (self.project["scope_token"],[],0)):
            out,err=io.StringIO(),io.StringIO()
            with patch.object(team_cli,"_secret",return_value=token),redirect_stdout(out),redirect_stderr(err):
                rc=checks.main(args+extra)
            self.assertEqual(rc,code)
            self.assertNotIn(token,out.getvalue()+err.getvalue())
            if rc==0:
                self.assertFalse(err.getvalue())
                self.assertEqual(json.loads(out.getvalue())["commit"],self.sha)
            else:
                self.assertFalse(out.getvalue())
        # Real read-only connection boundary, not an apparent no-op transaction.
        import sqlite3
        from contextlib import closing
        with closing(team_cli._open(db,False)) as ro,self.assertRaises(sqlite3.OperationalError):
            ro.execute("CREATE TABLE unintended_write(n)")
        missing=self.fixture.root/"missing.db"
        out,err=io.StringIO(),io.StringIO()
        with patch.object(team_cli,"_secret",return_value=self.project["scope_token"]),redirect_stdout(out),redirect_stderr(err):
            self.assertEqual(checks.main(args+["--db",str(missing)]),1)
        self.assertFalse(missing.exists());self.assertFalse(out.getvalue())

    @unittest.skipUnless(os.name=="posix","requires local POSIX terminal")
    def test_cli_real_pty_no_echo_exact_historical_sha(self):
        import errno
        import pty
        import select
        import signal
        import sys
        import time
        self.fixture.git(self.repo,"commit","--allow-empty","-qm","later commit")
        token=self.project["scope_token"]
        pid,fd=pty.fork()
        if pid==0:
            try:os.execv(sys.executable,[sys.executable,"-B","-m","agenthq.safe_check_catalog",
                "--db",str(self.fixture.root/"stack.db"),"--project",str(self.project["id"]),
                "--commit",self.sha,"--pack","web-app","--target","web-browser","--component","apps/web"])
            except BaseException:os._exit(127)
        seen=b""
        deadline=time.monotonic()+15
        def more():
            remain=deadline-time.monotonic()
            self.assertGreater(remain,0,"CLI plan timed out")
            self.assertTrue(select.select([fd],[],[],remain)[0],"no terminal response")
            try:return os.read(fd,8192)
            except OSError as exc:
                if exc.errno==errno.EIO:return b""
                raise
        try:
            while b"Project registration token:" not in seen:
                data=more();self.assertTrue(data,"terminal closed before prompt");seen+=data
            os.write(fd,(token+"\n").encode())
            while True:
                data=more()
                if not data:break
                seen+=data
            _,status=os.waitpid(pid,0);pid=None
            self.assertEqual((os.WEXITSTATUS(status) if os.WIFEXITED(status) else -os.WTERMSIG(status)),0)
            self.assertNotIn(token.encode(),seen)
            self.assertIn(b'"stale": true',seen)
            self.assertIn(b'"execution_authorized": false',seen)
            self.assertIn(self.sha.encode(),seen)
        finally:
            os.close(fd)
            if pid is not None:
                try:os.kill(pid,signal.SIGKILL)
                except ProcessLookupError:pass
                os.waitpid(pid,0)

    def test_expo_native_only_flutter_target_specific_without_rewriting_pinned_playbook(self):
        self.assertNotIn("web-browser",checks.TARGETS["mobile-expo"])
        with self.assertRaises(ValueError):
            self.plan("mobile-expo","web-browser")
        expected={row["id"]:row["digest"] for row in playbook_catalog.catalog()}
        flutter=next(row for row in checks.catalog() if row["pack"]=="mobile-flutter")
        self.assertEqual(flutter["playbook_digest"],expected["mobile-flutter"])
        for target,adapter in (("web-browser","browser-evidence"),("linux","native-integration"),("ios-device","native-integration")):
            result=self.plan("mobile-flutter",target)
            self.assertEqual(result["checks"][1]["adapter"],adapter)
            self.assertEqual(result["playbook_digest"],expected["mobile-flutter"])
            words=result["checks"][2]["evidence_required"]
            if target=="web-browser":
                self.assertIn("exact web assets",words)
                self.assertIn("separate native targets",words)
                self.assertNotIn("xcode",{p["id"] for p in result["prerequisites"]})
            elif target=="linux":
                self.assertIn("exact desktop artifact",words)
                self.assertIn("gates are separate",words)
            self.assertFalse(result["release_ready"] or result["execution_authorized"])

    def test_cli_public_catalog_has_no_workspace_or_prompt(self):
        import subprocess
        import sys
        cp=subprocess.run([sys.executable,"-B","-m","agenthq.safe_check_catalog","catalog"],
                          capture_output=True,text=True,timeout=10)
        self.assertEqual(cp.returncode,0)
        self.assertFalse(cp.stderr)
        raw=json.loads(cp.stdout)
        self.assertEqual(len(raw["playbooks"]),23)
        self.assertFalse(raw["execution_authorized"])
        self.assertNotIn(self.project["scope_token"],cp.stdout)
