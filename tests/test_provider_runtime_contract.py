"""Actual local synthetic subprocesses. No accounts, model APIs or private source."""
from contextlib import closing
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from agenthq import core, mission, providers, run_monitor, runner


class Contract(unittest.TestCase):
    def test_explicit_authorization_and_no_adapter_fallback(self):
        for approved in (False,None,1,"true"):
            with self.assertRaises(PermissionError):
                providers.runtime_contract({},allow_execute=approved,timeout_seconds=5)
        for provider in providers.NAMES:
            if provider!="codex":
                with self.assertRaisesRegex(ValueError,"no fallback"):
                    providers.runtime_contract({"provider":provider},allow_execute=True,timeout_seconds=5)
        for t in (False,0,-1,float("nan"),float("inf"),86401,10**1000):
            with self.assertRaises(ValueError):
                providers.runtime_contract({},allow_execute=True,timeout_seconds=t)
        for cap in (True,0,providers.MAX_RUNTIME_STDOUT+1):
            with self.assertRaises(ValueError):
                providers.runtime_contract({},allow_execute=True,timeout_seconds=5,max_stdout_bytes=cap)
        c=providers.runtime_contract({},allow_execute=True,timeout_seconds=5,max_stdout_bytes=2048)
        self.assertEqual(c.public()["provider_authorization"],"unverified")
        self.assertEqual(c.public()["model_access"],"unverified")
        self.assertEqual(c.public()["billing"],"unverified")
        self.assertEqual(c.public()["credential_source"],"cli_managed_session_only")
        self.assertEqual(c.max_stdout_bytes,2048)
        self.assertEqual(providers.runtime_contract({},allow_execute=True,timeout_seconds=5).max_stdout_bytes,
                         16*1024*1024)
        with self.assertRaises(ValueError):
            providers.runtime_contract({"model":"fixture"},allow_execute=True,timeout_seconds=5,
                                       synthetic_cooperative=True)
        with self.assertRaises(PermissionError):
            runner._invoke("unused","unused","unused",lambda:None,5,1,None,None,
                           providers.adapter_for({}),providers.validate_profile())

    def test_environment_exact_allowlist_and_cooperative_scratch_home(self):
        env={"PATH":"/trusted/bin","HOME":"/owner/home","CODEX_HOME":"/owner/account",
             "OPENAI_API_KEY":"synthetic-openai-key","CODEX_API_KEY":"synthetic-codex-key",
             "HTTPS_PROXY":"https://synthetic:secret@proxy.invalid","ALL_PROXY":"http://synthetic:secret@proxy.invalid",
             "LC_SECRET":"private","AWS_SECRET_ACCESS_KEY":"synthetic-value","LC_ALL":"C",
             "XDG_DATA_HOME":"/owner/cache","SSL_CERT_FILE":"/owner/cert"}
        normal=providers.runtime_contract({},allow_execute=True,timeout_seconds=2)
        with providers.runtime_environment(normal,env) as prepared:
            self.assertEqual(prepared,{"PATH":"/trusted/bin","HOME":"/owner/home","CODEX_HOME":"/owner/account",
                                       "LC_ALL":"C","XDG_DATA_HOME":"/owner/cache","SSL_CERT_FILE":"/owner/cert",
                                       "GIT_TERMINAL_PROMPT":"0"})
        self.assertFalse(normal.public()["ambient_api_keys"])
        self.assertFalse(normal.public()["ambient_proxy_credentials"])
        fixture=providers.runtime_contract({},allow_execute=True,timeout_seconds=2,synthetic_cooperative=True)
        with providers.runtime_environment(fixture,env) as isolated:
            home=Path(isolated["HOME"])
            self.assertTrue(home.is_dir())
            self.assertEqual(stat.S_IMODE(home.stat().st_mode),0o700)
            self.assertEqual(isolated["CODEX_HOME"],str(home))
            self.assertEqual(isolated["XDG_DATA_HOME"],str(home))
            self.assertEqual(isolated["TMPDIR"],str(home))
            self.assertNotIn("/owner",json.dumps(isolated))
        self.assertFalse(home.exists())
        self.assertEqual(fixture.public()["credential_source"],"none")
        self.assertEqual(fixture.public()["provider_authorization"],"not_applicable")


@unittest.skipUnless(os.name=="posix","owned local synthetic process")
class Runtime(unittest.TestCase):
    def setUp(self):
        scratch=tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root=Path(scratch.name).resolve()
        self.repo=self.root/"source";self.repo.mkdir()
        def git(*args):
            subprocess.run(["git","-C",str(self.repo),*args],check=True,capture_output=True,env=runner._git_env())
        git("init","-q");git("config","user.name","Offline fixture");git("config","user.email","fixture@localhost")
        (self.repo/"input").write_text("baseline")
        git("add",".");git("commit","-qm","fixture")
        self.db=self.root/"hq.sqlite";self.conn=core.connect(str(self.db));self.addCleanup(self.conn.close)
        self.pid=core.register(self.conn,str(self.repo))["id"]
        self.mid=mission.create_mission(self.conn,self.pid,"Offline provider fixture")["id"]
        self.tid=mission.add_task(self.conn,self.mid,"Synthetic task")["id"]
        self.exe=self.root/"synthetic-cli"
        self.executable("print('{\"type\":\"turn.completed\"}')")
    def executable(self,source):
        self.exe.write_text("#!"+sys.executable+"\nimport os,sys,time,json\nfrom pathlib import Path\n"
             "assert sys.argv[1:]==['exec','--sandbox','workspace-write','--ephemeral','--json','-']\n"
             "assert 'Synthetic task' in sys.stdin.read()\n"+source+"\n")
        self.exe.chmod(0o700)
    def run_task(self,**kw):
        options=dict(project_root=self.repo,worktree_root=self.root/"workers",
                     allow_execute=True,codex_bin=str(self.exe),timeout=10)
        options.update(kw)
        return runner.run_next(str(self.db),self.mid,"offline-worker",**options)
    def rotate_registration(self):
        with self.conn:
            self.conn.execute("UPDATE projects SET path=? WHERE id=?",(str(self.root/"former"),self.pid))
            self.conn.execute("UPDATE projects SET path=? WHERE id=?",(str(self.repo),self.pid))
    def test_raw_ambient_keys_never_reach_actual_subprocess_or_ledger(self):
        keys={"OPENAI_API_KEY":"SYNTHETIC-OPENAI-DO-NOT-STORE","CODEX_API_KEY":"SYNTHETIC-CODEX-DO-NOT-STORE",
              "HTTPS_PROXY":"http://SYNTHETIC-PROXY-DO-NOT-STORE@fixture.invalid",
              "https_proxy":"http://SYNTHETIC-lower-DO-NOT-STORE@fixture.invalid",
              "LC_PRIVATE":"SYNTHETIC-MISNAMED-DO-NOT-STORE"}
        account=self.root/"account-path"; account.mkdir()
        self.executable("assert not any(k in os.environ for k in "+repr(list(keys))+")\n"
                        "assert os.environ['CODEX_HOME']=="+repr(str(account))+"\n"
                        "assert os.environ['GIT_TERMINAL_PROMPT']=='0'\n"
                        "Path('proof.txt').write_text('fixture only')\n"
                        "print(json.dumps({'type':'turn.failed','error':{'status':401,'message':'PRIVATE-ERROR'}}))\n"
                        "print('PRIVATE-STDERR',file=sys.stderr)\n"
                        "raise SystemExit(1)")
        with patch.dict(os.environ,{**keys,"CODEX_HOME":str(account)}):
            result=self.run_task()
            self.assertTrue(all(k not in runner._git_env() for k in keys))
        self.assertEqual(result["status"],"blocked")
        public=providers.run_public(self.conn,result["runner_attempt_id"])
        self.assertEqual(public["outcome"],"provider_auth_reported")
        ledger="\n".join(self.conn.iterdump())+json.dumps(public)+json.dumps(result)
        for value in [*keys.values(),str(account),"PRIVATE-ERROR","PRIVATE-STDERR"]:
            self.assertNotIn(value,ledger)
        self.assertFalse(list(account.iterdir()))
    def test_scope_revoked_before_claim_neither_launches_nor_pins(self):
        self.rotate_registration()
        with patch("subprocess.Popen",wraps=subprocess.Popen) as spawn:
            with self.assertRaisesRegex(runner.RunnerError,"registration changed or unverified"):
                self.run_task()
        self.assertFalse(any("--ephemeral" in c.args[0] for c in spawn.call_args_list))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM mission_attempts").fetchone()[0],0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM mission_provider_runs").fetchone()[0],0)
        self.assertFalse(mission.get_mission(self.conn,self.mid)["base_sha"])
    def test_scope_revoked_after_runtime_intent_refuses_before_spawn(self):
        real=run_monitor.Observation.intent
        def rebind(observation):
            real(observation);self.rotate_registration()
        with patch.object(run_monitor.Observation,"intent",rebind),patch("subprocess.Popen",wraps=subprocess.Popen) as spawn:
            with self.assertRaisesRegex(runner.LeaseLost,"registration changed or unverified"):
                self.run_task()
        self.assertFalse(any("--ephemeral" in c.args[0] for c in spawn.call_args_list))
        rows=self.conn.execute("SELECT kind FROM mission_events ORDER BY id").fetchall()
        kinds=[r[0] for r in rows]
        self.assertEqual(kinds.count("runtime_launch_intent"),1)
        self.assertEqual(kinds.count("runtime_launch_refused"),1)
        self.assertNotIn("runtime_started",kinds)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM mission_provider_runs").fetchone()[0],0)
    def test_unsigned_stdout_budget_stops_real_process_and_keeps_review_blocked(self):
        # Keep the actual process/pipe/owned cleanup real; scale only the test
        # default so slow hosts cannot hit time limit before output limit.
        self.executable("os.write(sys.stdout.fileno(),b'x'*65536)\n"
                        "time.sleep(5)")
        with patch.object(providers,"MAX_RUNTIME_STDOUT",4096):
            result=self.run_task()
        self.assertEqual(result["status"],"blocked")
        self.assertIn("stdout limit exceeded",result["runner_message"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM mission_provider_runs").fetchone()[0],0)
        self.assertIsNotNone(self.conn.execute("SELECT ended_at FROM mission_runtime").fetchone()[0])


if __name__=="__main__":unittest.main()
