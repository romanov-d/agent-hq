"""Synthetic local approvals; no provider, network, actual worker, or user repo."""
import copy
import hashlib
import hmac
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from contextlib import closing
from unittest.mock import patch

from agenthq import core, project_picker, runtime_manifest as m


N = 1819200000


class RuntimeManifestTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name).resolve()
        self.repo = self.root / "fictional"
        self.repo.mkdir()
        self.db = str(self.root / "synthetic.sqlite")
        self.git("init", "-q")
        self.git("config", "user.name", "Synthetic Test")
        self.git("config", "user.email", "fixture@localhost")
        (self.repo / "src").mkdir()
        (self.repo / "src" / "one.txt").write_text("one\n")
        (self.repo / "src" / "two.txt").write_text("two\n")
        (self.repo / "src" / "link.txt").symlink_to("one.txt")
        self.git("add", ".")
        self.git("commit", "-qm", "Initial synthetic")
        self.sha = self.git("rev-parse", "HEAD")
        self.conn = core.connect(self.db)
        self.addCleanup(self.conn.close)
        recorded = project_picker.import_root(self.conn, str(self.repo))
        self.pid, self.scope = recorded["id"], recorded["scope_token"]
        self.key = b"A" * 32  # intentionally fake deterministic test key
        self.authority = m.LocalAuthority(self.key)
        self.args = dict(project_id=self.pid, scope_token=self.scope, commit_sha=self.sha,
            spec_digest="1"*64, snapshot_manifest_digest="2"*64, worker_id="fixture-worker",
            worker_key_id="3"*64, runtime_id="fixture-runtime", toolchain_id="4"*64,
            actions=[dict(kind="blob-read",cwd=".",path="src/one.txt",argv=[]),
                     dict(kind="proof",cwd=".",path=None,argv=["git","diff","--check"])],
            capabilities=["proof.run", "snapshot.read"],
            limits=dict(timeout_seconds=30,max_output_bytes=65536,max_actions=2))

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.repo), *args],
                                       env=dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull),
                                       stderr=subprocess.DEVNULL).decode().strip()

    def plan(self, **overrides):
        return m.build_plan(self.conn, **dict(copy.deepcopy(self.args), **overrides))

    def issue(self, plan=None, **kw):
        if plan is None:
            plan = self.plan()
        return m.approve(self.conn, plan, m.plan_digest(plan), authority=self.authority, actor="local-owner",
                         **dict(dict(allow_approve=True, now=N), **kw))

    def consume(self, envelope, expected=None, **kw):
        if expected is None:
            expected = self.plan()
        return m.verify_and_consume(self.conn, envelope, expected,
                 **dict(dict(authority=self.authority, now=N+1), **kw))

    def assert_rejection(self, reason, operation, *args, **kwargs):
        with self.assertRaisesRegex(m.ManifestError, "^"+reason+"$"):
            operation(*args, **kwargs)

    def test_exact_plan_real_hmac_and_one_use(self):
        plan = self.plan()
        self.assertEqual(plan["repo"]["tree_oid"], self.git("rev-parse", "HEAD^{tree}"))
        self.assertEqual(plan["scope_sha256"], hashlib.sha256(self.scope.encode()).hexdigest())
        self.assertNotIn(self.scope, m.canonical(plan).decode())
        self.assertEqual(plan["actions"][1]["argv_sha256"],
                         hashlib.sha256(m.canonical(["git","diff","--check"])).hexdigest())
        envelope = self.issue(plan)
        body = {k:v for k,v in envelope.items() if k != "signature"}
        signed = hmac.new(self.key,b"agenthq/runtime-manifest/envelope/1\0"+m.canonical(body),hashlib.sha256).hexdigest()
        self.assertEqual(signed, envelope["signature"])
        self.assertEqual(envelope, m.load(m.canonical(envelope)))
        self.assertNotIn(self.key, m.canonical(envelope))
        self.assertEqual(m.status(self.conn,envelope["nonce"],now=N)["state"], "issued")
        receipt = self.consume(envelope, plan)
        self.assertEqual(receipt["state"], "consumed")
        self.assertFalse(receipt["executed"])
        self.assertEqual(m.status(self.conn,envelope["nonce"],now=N+1)["execution"], "not_attested")
        self.assert_rejection("approval_not_issued", self.consume, envelope,plan)
        self.assertEqual(m.revalidate_consumed(self.conn,envelope,plan,authority=self.authority,now=N+2)["state"],"consumed")
        self.assertEqual(self.git("status","--porcelain"), "")

    def test_review_is_explicit_and_plan_digest_is_not_authority(self):
        plan = self.plan()
        self.assert_rejection("explicit_approval_required", self.issue, plan, allow_approve=False)
        self.assert_rejection("review_digest_mismatch", m.approve,self.conn,plan,"0"*64,
                              authority=self.authority,actor="local-owner",allow_approve=True,now=N)
        forged=copy.deepcopy(plan)
        forged["actions"][0]["argv_sha256"]="0"*64
        self.assert_rejection("plan_changed", self.issue, forged)
        self.assert_rejection("unsupported_schema", self.issue,dict(plan,schema=True))

    def test_tampering_and_key_rotation(self):
        envelope=self.issue()
        for field,value in (("actor","other"),("expires_at",N+999),("nonce","9"*64),
                            ("plan_digest","0"*64),("signature","8"*64)):
            with self.subTest(field=field):
                self.assert_rejection("bad_signature",self.consume,dict(envelope,**{field:value}))
        bad=copy.deepcopy(envelope);bad["plan"]["repo"]["path"]="/outside"
        self.assert_rejection("bad_signature",self.consume,bad)
        self.assert_rejection("authority_changed",self.consume,envelope,authority=m.LocalAuthority(b"B"*32))
        # Even a locally valid HMAC is insufficient without the persisted issue row.
        body={k:v for k,v in envelope.items() if k!="signature"};body["nonce"]="f"*64
        self.assert_rejection("unknown_approval",self.consume,dict(body,signature=self.authority._sign(body)))
        body["nonce"]=envelope["nonce"];body["actor"]="different"
        self.assert_rejection("stored_envelope_mismatch",self.consume,dict(body,signature=self.authority._sign(body)))
        self.assertEqual(self.consume(envelope)["state"],"consumed")

    def test_changed_trusted_spec_snapshot_worker_runtime_toolchain_argv_path_or_limits(self):
        envelope = self.issue()
        changed_path = copy.deepcopy(self.args["actions"]);changed_path[0]["path"]="src/two.txt"
        changed_argv = copy.deepcopy(self.args["actions"]);changed_argv[1]["argv"]=["python3","-m","unittest"]
        for key,value in (("spec_digest","8"*64),("snapshot_manifest_digest","8"*64),
            ("worker_id","other-worker"),("worker_key_id","8"*64),("runtime_id","new-runtime"),
            ("toolchain_id","8"*64),("actions",changed_path),("actions",changed_argv),
            ("limits",dict(self.args["limits"],timeout_seconds=31))):
            with self.subTest(key=key):
                self.assert_rejection("plan_changed",self.consume,envelope,self.plan(**{key:value}))
        (self.repo/"src/one.txt").write_text("changed\n")
        self.git("add",".");self.git("commit","-qm","new checkpoint")
        new_sha=self.git("rev-parse","HEAD")
        self.assert_rejection("plan_changed",self.consume,envelope,self.plan(commit_sha=new_sha))
        # A pinned old immutable commit remains an explicit valid input. The
        # coordinator, not mutable HEAD, selects the current approved job base.
        self.assertEqual(self.consume(envelope,self.plan())["state"],"consumed")

    def test_repo_replaced_same_path_inode_and_registered_scope_changed(self):
        plan=self.plan();envelope=self.issue(plan)
        old = self.root/"old"
        self.repo.rename(old)
        self.repo.mkdir()
        # Same commit, different filesystem identity.
        subprocess.check_call(["git","clone","-q","--no-local",str(old),str(self.repo)],stderr=subprocess.DEVNULL)
        self.assertEqual(self.git("rev-parse","HEAD"),self.sha)
        self.assert_rejection("plan_changed",self.consume,envelope,plan)
        self.assert_rejection("plan_changed",self.consume,envelope,self.plan())
        self.conn.execute("UPDATE projects SET path=? WHERE id=?",(str(old),self.pid));self.conn.commit()
        self.assert_rejection("scope_changed",self.consume,envelope,plan)

    def test_allowlisted_operations_and_paths(self):
        for argv in (["sh","-c","echo"],["python3","-c","pass"],["git","-c","alias.foo=!echo","foo"],
                     ["node","--test"],["node","--test","../a.js"],["node","--test","--import"],
                     ["python3","-m","unittest","discover","-s","../tests"],
                     ["python3","-m","unittest","discover","-p"], ["python3","-m","unittest","-v"]):
            with self.subTest(argv=argv), self.assertRaises(m.ManifestError):
                self.plan(actions=[dict(kind="proof",cwd=".",path=None,argv=argv)],capabilities=["proof.run"],
                          limits=dict(self.args["limits"],max_actions=1))
        for path in ("../x","/etc/passwd","src/link.txt","src/no-file","src/.git/token",".ssh/id_ed25519"):
            with self.subTest(path=path), self.assertRaises(m.ManifestError):
                self.plan(actions=[dict(kind="blob-read",cwd=".",path=path,argv=[])],capabilities=["snapshot.read"],
                          limits=dict(self.args["limits"],max_actions=1))
        self.assert_rejection("capability_mismatch",self.plan,capabilities=["proof.run","snapshot.read","network.egress"])
        self.assert_rejection("action_limit_mismatch",self.plan,limits=dict(self.args["limits"],max_actions=3))
        acts=copy.deepcopy(self.args["actions"]);acts[0]["cwd"]="src"
        self.assert_rejection("unsupported_cwd",self.plan,actions=acts)
        fixed=["codex","exec","--sandbox","workspace-write","--ephemeral","--json"]
        plan=self.plan(actions=[dict(kind="codex-start",cwd=".",path=None,argv=fixed+["--model","fixture-model","--effort","high","-"])],
                       capabilities=["provider.codex"],limits=dict(self.args["limits"],max_actions=1))
        self.assertEqual(plan["actions"][0]["kind"],"codex-start")
        with self.assertRaises(m.ManifestError):
            self.plan(actions=[dict(kind="codex-start",cwd=".",path=None,argv=fixed+["--dangerously-bypass-approvals-and-sandbox","-"])],
                       capabilities=["provider.codex"],limits=dict(self.args["limits"],max_actions=1))

    def test_expired_future_and_wallclock_expiry_during_recheck(self):
        envelope=self.issue(ttl_seconds=10)
        self.assert_rejection("approval_expired_or_future",self.consume,envelope,now=N+10)
        self.assert_rejection("approval_expired_or_future",self.consume,envelope,now=N-1)
        # The real-clock path must re-check after potentially slow Git validation.
        with patch.object(m.time,"time",side_effect=[N+9,N+10]):
            self.assert_rejection("approval_expired_or_future",self.consume,envelope,now=None)
        self.assertEqual(m.status(self.conn,envelope["nonce"],now=N+10)["state"],"expired")

    def test_cancellation_and_key_revocation_before_or_after_use(self):
        plan=self.plan();env=self.issue(plan)
        self.assert_rejection("explicit_management_required",m.cancel,self.conn,env["nonce"],actor="local-owner")
        m.cancel(self.conn,env["nonce"],actor="local-owner",allow_manage=True,now=N+1)
        self.assert_rejection("approval_not_issued",self.consume,env,plan)
        env=self.issue();self.consume(env)
        m.revoke(self.conn,env["nonce"],actor="local-owner",allow_manage=True,now=N+2)
        self.assert_rejection("approval_not_consumed",m.revalidate_consumed,self.conn,env,plan,authority=self.authority,now=N+2)
        env=self.issue();m.revoke_key(self.conn,"worker",plan["worker_key_id"],actor="local-owner",allow_manage=True,now=N+1)
        self.assert_rejection("key_revoked",self.consume,env)
        self.assert_rejection("key_revoked",self.issue)
        self.assertEqual(m.status(self.conn,env["nonce"],now=N+1)["state"],"key_revoked")
        plan=self.plan(worker_key_id="f"*64);env=self.issue(plan)
        m.revoke_key(self.conn,"authority",self.authority.key_id,actor="local-owner",allow_manage=True,now=N+1)
        self.assert_rejection("key_revoked",self.consume,env,plan)

    def test_one_winner_across_separate_connections(self):
        plan=self.plan();env=self.issue(plan)
        barrier=threading.Barrier(6);results=[];lock=threading.Lock()
        def actor():
            with closing(core.connect(self.db)) as conn:
                barrier.wait(timeout=10)
                try:
                    r=m.verify_and_consume(conn,env,plan,authority=self.authority,now=N+1)
                    v=r["state"]
                except m.ManifestError as exc:
                    v=str(exc)
                with lock:results.append(v)
        threads=[threading.Thread(target=actor) for _ in range(6)]
        for t in threads:t.start()
        for t in threads:t.join(timeout=15)
        self.assertFalse(any(t.is_alive() for t in threads))
        self.assertEqual(results.count("consumed"),1,results)
        self.assertEqual(results.count("approval_not_issued"),5,results)

    def test_queue_transaction_consumption_rolls_back_with_effect_fence(self):
        plan=self.plan();env=self.issue(plan)
        self.conn.execute("CREATE TABLE fixture_queue (state TEXT)")
        self.conn.commit()
        self.assert_rejection("queue_transaction_required",self.consume,env,plan,in_transaction=True)
        self.conn.execute("BEGIN IMMEDIATE")
        self.consume(env,plan,in_transaction=True)
        self.conn.execute("INSERT INTO fixture_queue VALUES('claimed')")
        self.conn.rollback()
        self.assertEqual(m.status(self.conn,env["nonce"],now=N)["state"],"issued")
        self.assertEqual(self.conn.execute("SELECT count(*) FROM fixture_queue").fetchone()[0],0)
        self.conn.execute("BEGIN IMMEDIATE")
        self.consume(env,plan,in_transaction=True)
        self.conn.execute("INSERT INTO fixture_queue VALUES('effect-fenced')")
        self.conn.commit()
        self.assertEqual(m.status(self.conn,env["nonce"],now=N+1)["state"],"consumed")
        self.assertEqual(self.conn.execute("SELECT state FROM fixture_queue").fetchone()[0],"effect-fenced")
        self.assert_rejection("approval_not_issued",self.consume,env,plan)

    def test_fresh_database_restore_refuses_old_approval_even_with_same_authority(self):
        plan=self.plan();env=self.issue(plan)
        restored=str(self.root/"restored.sqlite")
        with closing(core.connect(restored)) as other:
            self.conn.backup(other)
            self.assert_rejection("store_changed",m.verify_and_consume,other,env,plan,
                                  authority=self.authority,now=N+1)
            current=m.build_plan(other,**self.args)
            self.assertNotEqual(current["store_sha256"],plan["store_sha256"])
            self.assert_rejection("plan_changed",m.verify_and_consume,other,env,current,
                                  authority=self.authority,now=N+1)
        self.assertEqual(self.consume(env,plan)["state"],"consumed")

    def test_restore_quarantine_preserves_consumption_and_key_revocation_history(self):
        a=self.issue();b=self.issue();c=self.issue()
        self.consume(b)
        m.cancel(self.conn,c["nonce"],actor="local-owner",allow_manage=True,now=N+2)
        m.revoke_key(self.conn,"worker","a"*64,actor="local-owner",allow_manage=True,now=N+2)
        self.assert_rejection("queue_transaction_required",m.quarantine_after_restore_in_transaction,self.conn)
        self.conn.execute("BEGIN IMMEDIATE")
        self.assertEqual(m.quarantine_after_restore_in_transaction(self.conn),2)
        self.conn.rollback()
        self.assertEqual(m.status(self.conn,a["nonce"],now=N)["state"],"issued")
        self.conn.execute("BEGIN IMMEDIATE")
        self.assertEqual(m.quarantine_after_restore_in_transaction(self.conn),2)
        self.assertEqual(m.quarantine_after_restore_in_transaction(self.conn),0)
        self.conn.commit()
        self.assertEqual(m.status(self.conn,a["nonce"],now=N+1)["state"],"revoked")
        prior=m.status(self.conn,b["nonce"],now=N+1)
        self.assertEqual(prior["state"],"revoked");self.assertEqual(prior["consumed_at"],N+1)
        self.assertEqual(m.status(self.conn,c["nonce"],now=N+1)["state"],"cancelled")
        self.assertEqual(self.conn.execute("SELECT count(*) FROM runtime_manifest_key_revocations").fetchone()[0],1)

    def test_metadata_observation_does_not_consume_or_enable_effect(self):
        plan=self.plan();env=self.issue(plan)
        for _ in range(2):
            obs=m.verify_issued(self.conn,env,plan,authority=self.authority,now=N+1)
            self.assertEqual(obs["state"],"issued");self.assertFalse(obs["executed"])
        self.assertEqual(m.status(self.conn,env["nonce"],now=N+1)["state"],"issued")
        self.consume(env,plan)
        self.assert_rejection("approval_not_issued",m.verify_issued,self.conn,env,plan,
                              authority=self.authority,now=N+1)

    def test_strict_json_and_size_limits(self):
        for raw in (b'{"a":1,"a":2}',b'{"a":NaN}',b'{"a":1.0}',b'1'*65537,b'\xff'):
            with self.subTest(raw=raw[:20]),self.assertRaises(m.ManifestError):m.load(raw)
        self.assert_rejection("invalid_number",self.plan,limits=dict(self.args["limits"],timeout_seconds=True))
        self.assert_rejection("invalid_digest",self.plan,worker_key_id="bad")
        self.assert_rejection("invalid_authority_key",m.LocalAuthority,b"short")
