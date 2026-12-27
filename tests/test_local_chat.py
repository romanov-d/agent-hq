"""Owner-private project fixture, no provider installation/auth/network."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from agenthq import core, local_chat as chat

ROOT=Path(__file__).resolve().parents[1]


class LocalChat(unittest.TestCase):
    def setUp(self):
        if not shutil.which("git"):self.skipTest("local Git required")
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name).resolve()
        self.repo=self.make_repo("project")
        self.other=self.make_repo("other")
        self.db=self.root/"workspace.sqlite"
        self.conn=core.connect(str(self.db));self.addCleanup(self.conn.close)
        self.project=core.register(self.conn,str(self.repo))
        self.other_project=core.register(self.conn,str(self.other))
        self.chatdb=self.root/"private-chat.sqlite"
        chat.initialize(str(self.db),str(self.chatdb),self.repo,allow_create=True)
        self.store=chat.Store(str(self.db),str(self.chatdb),self.repo)

    def make_repo(self,name):
        folder=self.root/name;folder.mkdir()
        subprocess.run([shutil.which("git"),"init","-q",str(folder)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                       env={"PATH":os.defpath,"HOME":str(self.root),"GIT_CONFIG_NOSYSTEM":"1","GIT_CONFIG_GLOBAL":os.devnull})
        return folder

    def draft(self,provider="fixture",message="Synthetic project question"):
        c=self.store.new(provider,allow_record=True)
        t=self.store.send(c["id"],message,expected_revision=c["revision"],allow_record=True)
        return c,t

    def approved(self,c,t):
        r=self.store.review(c["id"],t["turn"]["id"],expected_revision=t["revision"])
        return self.store.run(c["id"],t["turn"]["id"],expected_revision=t["revision"],
                              reviewed_digest=r["review_digest"],allow_run=True)

    def test_persistence_explicit_review_fixture_and_metadata_only(self):
        secretless="Synthetic private conversation text"
        c,t=self.draft(message=secretless)
        r=self.store.review(c["id"],t["turn"]["id"],expected_revision=t["revision"])
        self.assertFalse(r["live_model_execution_enabled"])
        self.assertNotIn(secretless,json.dumps(r))
        with self.assertRaises(ValueError):self.store.run(c["id"],t["turn"]["id"],expected_revision=t["revision"],reviewed_digest=r["review_digest"])
        with self.assertRaises(ValueError):self.store.run(c["id"],t["turn"]["id"],expected_revision=t["revision"],reviewed_digest="0"*64,allow_run=True)
        result=self.approved(c,t)
        self.assertEqual(result["turn"]["state"],"completed")
        self.assertFalse(result["provider_dispatched"])
        self.assertEqual(result["turn"]["result"],{"kind":"local_fixture_checksum","input_bytes":len(secretless),
                         "input_sha256":hashlib.sha256(secretless.encode()).hexdigest(),"model_response":False})
        with self.assertRaises(ValueError):self.store.run(c["id"],t["turn"]["id"],expected_revision=t["revision"],reviewed_digest=r["review_digest"],allow_run=True)
        reopened=chat.Store(str(self.db),str(self.chatdb),self.repo)
        self.assertNotIn(secretless,json.dumps(reopened.show(c["id"])))
        self.assertEqual(reopened.show(c["id"],include_messages=True)["turns"][0]["message"],secretless)
        self.assertEqual(stat.S_IMODE(self.chatdb.stat().st_mode),0o600)
        self.assertNotIn("run_hash",json.dumps(reopened.show(c["id"])))

    def test_real_provider_selection_is_honest_unavailable_and_no_dispatch(self):
        for provider in ("codex","claude-code","opencode","copilot","acp"):
            with self.subTest(provider=provider),patch.object(chat,"_fixture",side_effect=AssertionError("fixture not provider")):
                c,t=self.draft(provider)
                r=self.approved(c,t)
                self.assertEqual(r["turn"]["state"],"unavailable")
                self.assertEqual(r["turn"]["error_code"],"adapter_not_enabled")
                self.assertFalse(r["provider_dispatched"])
                self.assertIsNone(r["turn"]["result"])

    def test_cancel_before_run_and_stale_receipt(self):
        c,t=self.draft()
        review=self.store.review(c["id"],t["turn"]["id"],expected_revision=t["revision"])
        with self.assertRaises(ValueError):self.store.cancel(c["id"],t["turn"]["id"],expected_revision=t["revision"])
        cancelled=self.store.cancel(c["id"],t["turn"]["id"],expected_revision=t["revision"],allow_cancel=True)
        self.assertEqual(cancelled["turn"]["state"],"cancelled")
        self.assertFalse(cancelled["process_stop_claimed"])
        with self.assertRaises(ValueError):
            self.store.run(c["id"],t["turn"]["id"],expected_revision=cancelled["revision"],reviewed_digest=review["review_digest"],allow_run=True)
        later=self.store.send(c["id"],"Next message",expected_revision=cancelled["revision"],allow_record=True)
        self.assertEqual(later["turn"]["state"],"draft")

    def test_cancel_during_fixture_discards_late_result(self):
        c,t=self.draft()
        started=threading.Event();finish=threading.Event();out=[]
        original=chat._fixture
        def slow(message):
            started.set()
            self.assertTrue(finish.wait(3))
            return original(message)
        def run():
            try:out.append(self.approved(c,t))
            except Exception as exc:out.append(exc)
        with patch.object(chat,"_fixture",side_effect=slow):
            worker=threading.Thread(target=run);worker.start()
            try:
                self.assertTrue(started.wait(3))
                running=self.store.show(c["id"])
                self.assertEqual(running["turns"][0]["state"],"running")
                cancelled=self.store.cancel(c["id"],t["turn"]["id"],expected_revision=running["revision"],allow_cancel=True)
                self.assertEqual(cancelled["turn"]["state"],"cancelled")
            finally:finish.set();worker.join(3)
        self.assertFalse(worker.is_alive())
        self.assertTrue(out and isinstance(out[0],dict),out)
        self.assertTrue(out[0]["late_fixture_result_discarded"])
        self.assertIsNone(self.store.show(c["id"])["turns"][0]["result"])

    def test_fixture_error_is_fixed_and_repeat_run_denied(self):
        c,t=self.draft()
        with patch.object(chat,"_fixture",side_effect=RuntimeError("PRIVATE INTERNAL FAILURE DETAILS")):
            r=self.approved(c,t)
        self.assertEqual(r["turn"]["state"],"failed")
        self.assertEqual(r["turn"]["error_code"],"fixture_failed")
        self.assertNotIn("PRIVATE INTERNAL",json.dumps(r))

    def test_scope_permissions_copy_rebind_and_credential_like_content(self):
        c,t=self.draft()
        with self.assertRaises(ValueError):chat.Store(str(self.db),str(self.chatdb),self.other).show(c["id"])
        cp=self.root/"copy.sqlite";shutil.copyfile(self.chatdb,cp);cp.chmod(0o600)
        with self.assertRaises(ValueError):chat.Store(str(self.db),str(cp),self.repo).show(c["id"])
        dbcopy=self.root/"copied-workspace.sqlite"
        with sqlite3.connect(str(dbcopy)) as output:self.conn.backup(output)
        with self.assertRaises(ValueError):chat.Store(str(dbcopy),str(self.chatdb),self.repo).show(c["id"])
        self.chatdb.chmod(0o644)
        with self.assertRaises(ValueError):self.store.show(c["id"])
        self.chatdb.chmod(0o600)
        self.assertEqual(self.store.show(c["id"])["turns"][0]["state"],"draft")
        another=self.store.new("fixture",allow_record=True)
        with self.assertRaises(ValueError):
            self.store.send(another["id"],"API_KEY='synthetic-placeholder-key-value'",expected_revision=1,allow_record=True)
        with self.assertRaises(ValueError):
            chat.initialize(str(self.db),str(self.repo/"tracked-chat.sqlite"),self.repo,allow_create=True)
        self.assertFalse((self.repo/"tracked-chat.sqlite").exists())
        self.conn.execute("UPDATE projects SET scope_token=? WHERE id=?",("f"*32,self.project["id"]));self.conn.commit()
        with self.assertRaises(ValueError):self.store.show(c["id"])

    def test_cross_conversation_and_duplicate_pending_denied(self):
        c,t=self.draft();other,_=self.draft()
        with self.assertRaises(ValueError):self.store.review(other["id"],t["turn"]["id"],expected_revision=2)
        with self.assertRaises(ValueError):self.store.send(c["id"],"Another",expected_revision=t["revision"],allow_record=True)
        with self.assertRaises(ValueError):self.store.send(c["id"],"Another",expected_revision=1,allow_record=True)

    def test_actual_cli_input_via_stdin_and_real_fixture_flow(self):
        env={k:os.environ[k] for k in ("HOME","PATH","TMPDIR","LANG") if k in os.environ}
        env.update(PYTHONPATH=str(ROOT),PYTHONDONTWRITEBYTECODE="1")
        def run(*args,message=None):
            result=subprocess.run([sys.executable,"-m","agenthq.local_chat","--workspace-db",str(self.db),"--chat-db",str(self.chatdb),*args],
                                  cwd=self.repo,env=env,input=message,text=True,capture_output=True,timeout=10)
            self.assertEqual(result.returncode,0,result.stderr)
            return json.loads(result.stdout)
        c=run("new","--provider","fixture","--allow-record")
        t=run("send",c["id"],"--revision","1","--allow-record",message="CLI synthetic message")
        tid=t["turn"]["id"]
        r=run("review",c["id"],tid,"--revision","2")
        out=run("run",c["id"],tid,"--revision","2","--review-digest",r["review_digest"],"--allow-run")
        self.assertEqual(out["turn"]["state"],"completed")
        self.assertEqual(run("show",c["id"],"--include-messages")["turns"][0]["message"],"CLI synthetic message")
