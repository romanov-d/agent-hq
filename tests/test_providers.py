"""Offline SDK contract and real subprocess fixture. No external account or model calls."""
import contextlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from agenthq import acp_contract, core, mission, providers, runner, server

NATIVE_ID="0199a213-81c0-7800-8aa1-bbab2a035a53"


class Providers(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.db=self.root/"hq.sqlite"
        self.conn=core.connect(str(self.db));self.addCleanup(self.conn.close)
        self.repo=self.root/"repo";self.repo.mkdir()
        def git(*args):
            subprocess.run(["git","-C",str(self.repo),*args],check=True,capture_output=True)
        git("init","-q");git("config","user.name","Synthetic");git("config","user.email","synthetic@localhost")
        (self.repo/"input").write_text("baseline")
        git("add",".");git("commit","-qm","baseline")
        self.project=core.register(self.conn,str(self.repo))
        self.mid=mission.create_mission(self.conn,self.project["id"],"Test provider")["id"]
        self.exe=self.root/"fixture"
    def fake(self, outcome="completed", want_model=False):
        self.exe.write_text("#!"+sys.executable+"\n"+'''
import json,sys
from pathlib import Path
if sys.argv[1:]==["--version"]:
    print("codex-cli 0.180.0")
elif sys.argv[1:]==["exec","--help"]:
    print("--json --ephemeral --sandbox --model --effort")
else:
    expected=["exec","--sandbox","workspace-write","--ephemeral","--json"]
    if '''+repr(want_model)+''':expected+=["--model","example-model","--effort","high"]
    assert sys.argv[1:]==expected+["-"],sys.argv
    prompt=sys.stdin.read()
    assert "Local HQ task role:" in prompt
    Path("artifact.txt").write_text("result")
    print(json.dumps({"type":"thread.started","thread_id":"'''+NATIVE_ID+'''"}))
    print(json.dumps({"type":"item.completed","item":{"type":"agent_message","text":"SECRET-DO-NOT-STORE","command":"SECRET-COMMAND"}}))
    if '''+repr(outcome)+'''=="completed":
        print(json.dumps({"type":"turn.completed","usage":{"input_tokens":10,"output_tokens":5}}))
    else:
        print(json.dumps({"type":"turn.failed","error":{"message":'''+repr(outcome)+'''+" PRIVATE-ERROR-DETAIL"}}))
        sys.exit(1)
''')
        self.exe.chmod(0o700)
    def run_task(self,profile=None):
        task=mission.add_task(self.conn,self.mid,"Synthetic task",provider_profile=profile)
        result=runner.run_next(self.db,self.mid,"fixture-worker",project_root=self.repo,worktree_root=self.root/"trees",
                               allow_execute=True,codex_bin=str(self.exe),timeout=10)
        return task,result
    def test_profile_probe_and_real_fixture_session_separation(self):
        self.fake(want_model=True)
        profile={"provider":"codex","model":"example-model","effort":"high","role":"tester"}
        cap=providers.probe("codex",str(self.exe))
        self.assertEqual(cap["status"],"metadata_observed")
        self.assertTrue(cap["flags"]["effort"])
        self.assertEqual(cap["auth"],"unverified")
        task,result=self.run_task(profile)
        self.assertEqual(task["provider_profile"],providers.validate_profile(profile))
        self.assertEqual(result["status"],"review")
        aid=result["runner_attempt_id"]
        a=mission.get_attempt(self.conn,aid)
        row=self.conn.execute("SELECT session_id,outcome,events FROM mission_provider_runs WHERE attempt_id=?", (aid,)).fetchone()
        self.assertEqual(tuple(row),(NATIVE_ID,"completed",3))
        self.assertNotEqual(a["session_id"],NATIVE_ID)
        self.assertTrue(a["checkpoint_sha"])
        public=json.dumps(server.dashboard_missions(self.conn))
        self.assertNotIn(NATIVE_ID,public);self.assertNotIn("SECRET",public)
        self.assertIn("example-model",public)
        self.assertNotIn("SECRET-COMMAND","\n".join(self.conn.iterdump()))
        # Existing profile is immutable. A second attempt must not replay the native session.
        self.assertEqual(providers.CodexAdapter().resume("codex",profile,a["checkpoint_sha"],cap),
                         providers.CodexAdapter().start("codex",profile,cap))
        self.assertNotIn("resume",providers.CodexAdapter().resume("codex",profile,a["checkpoint_sha"],cap))
    def test_auth_fail_is_blocked_and_redacted(self):
        self.fake("401 Unauthorized")
        _,result=self.run_task()
        self.assertEqual(result["status"],"blocked")
        public=providers.run_public(self.conn,result["runner_attempt_id"])
        self.assertEqual(public["outcome"],"provider_auth_suspected")
        self.assertNotIn("PRIVATE-ERROR-DETAIL","\n".join(self.conn.iterdump()))
    def test_unsupported_provider_blocks_without_launch_or_fallback(self):
        self.fake()
        _,result=self.run_task({"provider":"opencode","role":"reviewer"})
        self.assertEqual(result["status"],"blocked")
        self.assertIn("not validated",result["runner_message"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM mission_provider_runs").fetchone()[0],0)
        self.assertFalse(any((self.root/"trees").iterdir()))
    def test_profile_validator_and_adaptive_flags(self):
        for p in ({"provider":"unknown"},{"provider":"opencode","model":"x"},{"options":{"command":"ls"}},
                  {"effort":"ultra-anything"},{"role":"root"},{"model":"x --yolo"}):
            with self.assertRaises(ValueError):providers.validate_profile(p)
        with self.assertRaisesRegex(ValueError,"not confirmed"):
            providers.CodexAdapter().start("codex",{"model":"x"},{"flags":{"model":False}})
        with self.assertRaises(ValueError):providers.CodexAdapter().resume("codex",{},"not-sha")
    def test_stream_bounds_and_classification(self):
        e=providers.CodexEvents()
        e.feed(b"x"*(providers.MAX_LINE+8));e.feed(b"\n")
        data=(json.dumps({"type":"thread.started","thread_id":NATIVE_ID})+"\n").encode()
        e.feed(data[:10]);e.feed(data[10:])
        e.feed(b'{"type":"item.completed","item":{"text":"429 too many requests"}}\n')
        e.feed(b'{"type":"error","status":429,"message":"SECRET"}\n')
        report=e.result(1)
        self.assertEqual(report["outcome"],"provider_limit_reported")
        self.assertEqual(report["session_id"],NATIVE_ID);self.assertEqual(report["events"],3)
        self.assertNotIn("SECRET",str(report))
    def test_each_secondary_probe_is_independent_and_not_an_auth_test(self):
        for provider in ("opencode","claude-code","copilot"):
            self.exe.write_text("#!"+sys.executable+"\nimport sys\n"+
                                "if sys.argv[1:]==['--version']: print('runtime 1.2.3')\n"+
                                "elif '--help' in sys.argv: print('--model --output-format --acp')\n"+
                                "else: raise SystemExit(90)\n")
            self.exe.chmod(0o700)
            r=providers.probe(provider,str(self.exe))
            self.assertEqual((r["provider"],r["status"],r["version"]), (provider,"metadata_observed","1.2.3"))
            self.assertEqual(r["auth"],"unverified");self.assertFalse(r["native_launch_validated"])
            self.assertEqual(providers.probe(provider,str(self.root/"missing"))["status"],"missing")

    def test_profile_migration_is_additive(self):
        pid=mission.add_task(self.conn,self.mid,"Legacy")["id"]
        self.conn.execute("DELETE FROM mission_provider_profiles WHERE task_id=?", (pid,));self.conn.commit()
        self.assertEqual(mission.get_task(self.conn,pid)["provider_profile"],providers.validate_profile())
        with contextlib.closing(core.connect(str(self.db))) as second:
            self.assertEqual(providers.read_profile(second,pid),providers.validate_profile())


class ACPProtocol(unittest.TestCase):
    def test_stdio_fixture_never_approves_or_reads_files(self):
        script="""
import sys,json
def get():return json.loads(sys.stdin.readline())
def put(x):print(json.dumps(x),flush=True)
r=get();assert r['method']=='initialize' and r['params']['clientCapabilities']['terminal'] is False
put({'jsonrpc':'2.0','id':r['id'],'result':{'protocolVersion':1,'agentCapabilities':{'loadSession':True}}})
r=get();assert r['method']=='session/new'
put({'jsonrpc':'2.0','id':r['id'],'result':{'sessionId':'fixture-native-9'}})
r=get();assert r['method']=='session/prompt'
put({'jsonrpc':'2.0','id':91,'method':'session/request_permission','params':{'sessionId':'fixture-native-9'}})
assert get()['result']=={'outcome':{'outcome':'cancelled'}}
put({'jsonrpc':'2.0','id':92,'method':'fs/read_text_file','params':{'path':'/SECRET'}})
assert get()['error']['code']==-32601
put({'jsonrpc':'2.0','method':'session/update','params':{'sessionId':'fixture-native-9','update':{'text':'SECRET'}}})
cancel=get();assert cancel['method']=='session/cancel'
put({'jsonrpc':'2.0','id':r['id'],'result':{'stopReason':'cancelled'}})
"""
        c=acp_contract.ACPConversation()
        with subprocess.Popen([sys.executable,"-c",script],stdin=subprocess.PIPE,stdout=subprocess.PIPE) as p:
            def send(message):p.stdin.write(acp_contract.ndjson(message));p.stdin.flush()
            def accept():
                answer=c.accept(json.loads(p.stdout.readline()))
                if answer:send(answer)
            send(c.initialize());accept()
            self.assertTrue(c.load_session)
            send(c.resume("/tmp/example", "a"*40));accept()
            send(c.prompt("synthetic"));accept();accept();accept()
            send(c.cancel());accept()
            self.assertEqual(p.wait(timeout=5),0)
        self.assertTrue(c.finished);self.assertEqual(c.events,1)
        self.assertEqual(c.session_id,"fixture-native-9")
