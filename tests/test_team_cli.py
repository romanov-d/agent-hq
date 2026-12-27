"""Real authorization, SQLite and synthetic Git; no network, provider, user DB or OS worker."""
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import unittest
from contextlib import closing, redirect_stdout, redirect_stderr
from unittest.mock import patch

from agenthq import audit_ledger, team_cli as cli
import test_team_ownership as fixture


class TeamCLITests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.OwnershipTests()
        self.addCleanup(self.f.doCleanups); self.f.setUp()
        clock=patch("time.time",return_value=115);clock.start();self.addCleanup(clock.stop)

    def call(self,user,*command,project=None,token=None,org="alpha",extra=(),expected=0):
        f=self.f
        args=["--db",str(f.db),"--project",str(project or f.pid),"--org",org,*map(str,command)]
        prompts=[user["credential"],token or f.token,*extra]
        out,err=io.StringIO(),io.StringIO()
        with patch.object(cli,"_secret",side_effect=prompts),redirect_stdout(out),redirect_stderr(err):
            rc=cli.main(args)
        self.assertEqual(rc,expected,err.getvalue())
        for secret in (user["credential"],f.token,"PRIVATE-TASK-BODY","PRIVATE-SESSION-ID",str(f.repo)):
            self.assertNotIn(secret,out.getvalue()+err.getvalue())
        if rc:
            self.assertFalse(out.getvalue());return err.getvalue()
        self.assertFalse(err.getvalue());return json.loads(out.getvalue())

    def test_task_review_and_decision_through_cli_with_independent_reviewer(self):
        f=self.f
        self.assertEqual(self.call(f.viewer,"task",f.tid)["revision"],0)
        assign=("assign-task",f.tid,f.owner["member_id"],"--no-backup","--revision",0,"--apply")
        self.call(f.viewer,*assign,expected=1)
        self.assertEqual(self.call(f.admin,*assign)["revision"],1)
        self.call(f.admin,*assign,expected=1)  # stale revision
        attempt=f.checkpoint()
        reviewed=self.call(f.owner,"prepare-review",attempt)
        sr=self.call(f.owner,"open-review",attempt,"--checkpoint",reviewed["checkpoint"],
            "--state-digest",reviewed["state_digest"],"--revision",1,"--apply")
        sub=sr["subject_id"]
        assigned=self.call(f.admin,"assign-reviewer",sub,f.r1["member_id"],"--no-backup","--revision",1,"--apply")
        self.assertEqual(assigned["revision"],2)
        self.call(f.r2,"decide",sub,"accepted","--revision",2,"--apply",expected=1)
        self.call(f.r1,"decide",sub,"accepted","--revision",1,"--apply",expected=1)
        done=self.call(f.r1,"decide",sub,"accepted","--revision",2,"--apply")
        self.assertEqual(done["current_decision"],"accepted")
        self.assertFalse(done["merge_performed"] or done["execution_authorized"])
        self.assertEqual(self.call(f.r1,"review",sub)["current_decision"],"accepted")

    def test_share_ack_replay_history_and_audit_without_delivery(self):
        f=self.f
        self.call(f.r1,"set-preference","on","--request-id","1"*32,"--revision",0,"--apply")
        opts=("share","handoff","--source-id",f.tid,"--recipient",f.r1["member_id"],
              "--record-intent","--request-id","a"*32,"--apply")
        text=("Review needed","Please inspect the fixture.")
        new=self.call(f.owner,*opts,extra=text)
        self.assertTrue(self.call(f.owner,*opts,extra=text)["replayed"])
        self.assertTrue(new["notification"]["requested"])
        self.assertEqual(new["notification"]["delivery"],"not_sent")
        self.assertFalse(new["outbound_delivered"])
        iid=new["item_id"]
        self.assertEqual(self.call(f.r1,"inbox","--mine")["items"][0]["item_id"],iid)
        self.call(f.r2,"change",iid,"acknowledge","--revision",1,"--request-id","b"*32,"--apply",expected=1)
        ack=self.call(f.r1,"change",iid,"acknowledge","--revision",1,"--request-id","c"*32,"--apply")
        self.assertEqual((ack["state"],ack["revision"]),("acknowledged",2))
        self.assertEqual(self.call(f.admin,"history",iid)["current_revision"],2)
        self.assertTrue(audit_ledger.verify(f.conn,dict(org_id="alpha",project_id=f.pid,scope_token=f.token))["valid"])

    def test_scope_credential_and_unprivileged_reads(self):
        f=self.f
        self.call(f.other_admin,"tasks",org="beta",expected=1)
        self.call(f.admin,"tasks",token=f.qtoken,expected=1)
        self.call(f.viewer,"task",f.foreign_tid,expected=1)
        self.call(f.viewer,"share","decision","--source-id",f.tid,"--request-id","a"*32,"--apply",expected=1)
        self.assertEqual(self.call(f.viewer,"tasks")["items"][0]["task_id"],f.tid)
        self.assertEqual(self.call(f.viewer,"preference")["enabled"],False)
        self.assertTrue(self.call(f.r1,"availability","--revision",0,"--away-until",150,"--apply")["changed"])
        self.call(f.r1,"availability","--revision",0,"--available","--apply",expected=1)

    def test_missing_apply_unknown_arguments_or_non_tty_never_prompt_or_connect(self):
        f=self.f
        prefix=["--db",str(f.db),"--project",str(f.pid),"--org","alpha"]
        for tail in (["assign-task",str(f.tid),"member","--no-backup","--revision","0"],
                     ["tasks","--credential",f.admin["credential"]]):
            err=io.StringIO()
            with redirect_stderr(err),patch.object(cli,"_secret",side_effect=AssertionError),self.assertRaises(SystemExit):
                cli.main(prefix+tail)
            self.assertNotIn(f.admin["credential"],err.getvalue())
        nofile=f.root/"does-not-exist.db"
        argv=[sys.executable,"-B","-m","agenthq.team_cli","--db",str(nofile),"--org","alpha","--project","1","tasks"]
        cp=subprocess.run(argv,input="not-a-credential\n",capture_output=True,text=True,timeout=10)
        self.assertEqual(cp.returncode,1)
        self.assertFalse(cp.stdout);self.assertFalse(nofile.exists());self.assertNotIn("not-a-credential",cp.stderr)
        alias=f.root/"db-link"
        alias.symlink_to(f.db)
        with self.assertRaises(ValueError): cli._open(str(alias),True)
        with closing(cli._open(str(f.db),False)) as db, self.assertRaises(sqlite3.OperationalError):
            db.execute("CREATE TABLE may_not_write(n)")

    @unittest.skipUnless(os.name=="posix","requires a local POSIX terminal")
    def test_real_interactive_terminal_read_no_echo(self):
        import datetime
        import errno
        import pty
        import select
        import signal
        import time
        from agenthq import core, team_access
        f=self.f
        now=int(datetime.datetime.now(datetime.timezone.utc).timestamp())
        admin=team_access.bootstrap(f.conn,"terminal-fixture",owner_authorized=True,now=now)
        repo=f.root/"pty-repo";repo.mkdir()
        project=core.register(f.conn,str(repo))
        pid,token=project["id"],project["scope_token"]
        team_access.register_project(f.conn,admin["credential"],"terminal-fixture",pid,token,owner_authorized=True,now=now)
        team_access.change_project_role(f.conn,admin["credential"],"terminal-fixture",pid,token,admin["member_id"],"admin",now=now)
        worker,fd=pty.fork()
        if worker==0:
            try:
                os.execv(sys.executable,[sys.executable,"-B","-m","agenthq.team_cli","--db",str(f.db),
                                        "--org","terminal-fixture","--project",str(pid),"inbox"])
            except BaseException:
                os._exit(127)
        seen=b""
        deadline=time.monotonic()+10
        def more():
            remain=deadline-time.monotonic()
            self.assertGreater(remain,0,"CLI terminal timed out")
            self.assertTrue(select.select([fd],[],[],remain)[0],"no terminal response")
            try:return os.read(fd,8192)
            except OSError as exc:
                if exc.errno==errno.EIO:return b""
                raise
        try:
            for label,value in ((b"Team access credential:",admin["credential"]),(b"Project registration token:",token)):
                while label not in seen:
                    data=more()
                    self.assertTrue(data,"terminal closed before prompt")
                    seen+=data
                os.write(fd,(value+"\n").encode())
            while True:
                data=more()
                if not data:break
                seen+=data
            _,status=os.waitpid(worker,0)
            worker=None
            self.assertEqual((os.WEXITSTATUS(status) if os.WIFEXITED(status) else -os.WTERMSIG(status)),0)
            self.assertIn(b'"items": []',seen)
            self.assertNotIn(admin["credential"].encode(),seen)
            self.assertNotIn(token.encode(),seen)
        finally:
            os.close(fd)
            if worker is not None:
                try:os.kill(worker,signal.SIGKILL)
                except ProcessLookupError:pass
                os.waitpid(worker,0)
