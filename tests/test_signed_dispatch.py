"""Real B snapshots, C queue and native Git worktree; no model/worker launched."""
import copy
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from contextlib import closing

from agenthq import (core, durable_dispatch, durable_jobs as q, mission, project_picker, rule_resolver as rules, runner, team_access,
                     runtime_manifest as m, signed_dispatch as s, workspace_snapshot as b)


class SignedDispatchTests(unittest.TestCase):
    def setUp(self):
        td=tempfile.TemporaryDirectory();self.addCleanup(td.cleanup)
        self.root=Path(td.name).resolve();self.repo=self.root/"app";self.repo.mkdir()
        self.tree_root=self.root/"worktrees";self.tree_root.mkdir()
        self.db=str(self.root/"fixture.sqlite")
        self.exe=self.root/"fixture-codex"
        self.exe.write_text("#!/bin/sh\n# fictional executable; tests never run it\nexit 0\n")
        self.exe.chmod(0o700)
        self.git("init","-q")
        (self.repo/"example.txt").write_text("hello\n")
        self.git("add",".")
        self.git("-c","user.name=Fixture","-c","user.email=fixture@localhost","-c","commit.gpgSign=false","commit","-qm","Fixture")
        self.sha=self.git("rev-parse","HEAD")
        self.conn=core.connect(self.db);self.addCleanup(self.conn.close)
        p=project_picker.import_root(self.conn,str(self.repo));self.pid,self.scope=p["id"],p["scope_token"]
        self.mid=mission.create_mission(self.conn,self.pid,"Fixture mission")["id"]
        mission.pin_base(self.conn,self.mid,self.sha)
        self.tid=mission.add_task(self.conn,self.mid,"Fixture task",body="Synthetic task only")["id"]
        self.archive=self.root/"source.zip"
        self.snapshot=b.create_snapshot(self.conn,self.pid,self.scope,self.sha,str(self.archive))
        self.authority=m.LocalAuthority(b"T"*32)
        self.kw=dict(project_id=self.pid,scope_token=self.scope,mission_id=self.mid,task_id=self.tid,
                     snapshot_archive=str(self.archive),expected_snapshot_digest=self.snapshot["manifest_digest"],
                     executable=str(self.exe),worktree_root=str(self.tree_root),worker_id="local-fixture",
                     authority=self.authority,timeout_seconds=60,max_output_bytes=65536)

    def git(self,*args,repo=None):
        return subprocess.check_output(["git","-C",str(repo or self.repo),*args],env=runner._git_env(),
                                        stderr=subprocess.DEVNULL).decode().strip()

    def prepare(self,**kwargs):
        return s.prepare_guard(self.conn,**dict(self.kw,**kwargs))

    def issue(self,g):
        return g.approve(self.conn,g.plan_digest,actor="trusted-local-fixture",allow_approve=True)

    def claim(self):
        spec=q.build_spec(self.conn,self.pid,self.scope,self.mid,self.tid)
        job=q.submit(self.conn,spec,q.spec_digest(spec),"fixture-submission",scope_token=self.scope,allow_submit=True)
        return q.claim(self.conn,self.pid,self.scope,"local-fixture",job_id=job["id"],lease_seconds=120,allow_claim=True)

    def bind(self,g,env,claim,extra=None):
        def hook(conn,task):
            q.dispatch_and_bind_in_transaction(conn,claim["id"],self.pid,self.scope,claim["reviewed_digest"],
                claim["worker_id"],claim["generation"],claim["lease_token"],task["attempt_id"],allow_execute=True)
            g.consume_in_transaction(conn,env,claim,task)
            if extra:extra()
        return mission.claim_next(self.conn,self.mid,claim["worker_id"],lease_seconds=120,task_id=self.tid,
                                  expected_previous_attempt=None,claim_hook=hook)

    def setup_tree(self,task):
        name=runner._name(self.mid,self.tid,task["attempt_id"])
        worktree=self.tree_root/name
        self.git("worktree","add","-b","agent-hq/"+name,str(worktree),self.sha)
        mission.checkpoint(self.conn,self.tid,task["lease_token"],self.sha,str(worktree),summary="Fixture checkpoint")
        return worktree

    def spawn(self,g,env,claim,task,worktree,**kw):
        vals=dict(argv=[str(self.exe),"exec","--sandbox","workspace-write","--ephemeral","--json","-"],
                  tree=str(worktree),timeout_seconds=60,max_output_bytes=65536)
        return g.before_spawn(self.conn,env,claim,task,**dict(vals,**kw))

    def reject(self,reason,fn,*args,**kw):
        with self.assertRaisesRegex(s.GuardError,"^"+reason+"$"):fn(*args,**kw)

    def test_exact_native_claim_and_actual_checkout_guard_no_execution(self):
        g=self.prepare();env=self.issue(g);claim=self.claim();task=self.bind(g,env,claim)
        self.assertEqual(q.get_job(self.conn,self.pid,self.scope,claim["id"])["attempt_id"],task["attempt_id"])
        self.assertEqual(m.status(self.conn,env["nonce"])["state"],"consumed")
        tree=self.setup_tree(task)
        exp=self.spawn(g,env,claim,task,tree,timeout_seconds=59)
        self.assertEqual(exp,env["expires_at"])
        receipt=g.pre_spawn_receipt
        self.assertTrue(receipt["source_tree_verified"])
        self.assertFalse(receipt["executed"])
        self.assertFalse(receipt["os_sandbox"])
        self.assertEqual(g.check_live(self.conn),exp)
        self.reject("local_spawn_not_reserved_or_already_used",self.spawn,g,env,claim,task,tree)
        self.assertEqual(self.git("status","--porcelain",repo=tree),"")
        m.cancel(self.conn,env["nonce"],actor="trusted-local-fixture",allow_manage=True)
        self.reject("local_approval_no_longer_active",g.check_live,self.conn)

    def test_signed_consume_atomic_with_c_and_native_claim(self):
        g=self.prepare();env=self.issue(g);claim=self.claim()
        changed=dict(env,signature="0"*64)
        self.reject("bad_signature",self.bind,g,changed,claim)
        self.assertEqual(mission.get_task(self.conn,self.tid)["attempt_count"],0)
        self.assertEqual(q.get_job(self.conn,self.pid,self.scope,claim["id"])["state"],"leased")
        self.assertEqual(m.status(self.conn,env["nonce"])["state"],"issued")
        def abort():raise ValueError("synthetic abort")
        with self.assertRaisesRegex(ValueError,"synthetic abort"):self.bind(g,env,claim,abort)
        self.assertEqual(mission.get_task(self.conn,self.tid)["attempt_count"],0)
        self.assertEqual(m.status(self.conn,env["nonce"])["state"],"issued")
        task=self.bind(g,env,claim);tree=self.setup_tree(task)
        self.assertEqual(self.spawn(g,env,claim,task,tree),env["expires_at"])

    def test_reviewed_executable_or_archive_path_identity_changed(self):
        g=self.prepare();env=self.issue(g);claim=self.claim()
        self.exe.write_text("#!/bin/sh\nexit 2\n")
        self.reject("plan_changed",self.bind,g,env,claim)
        self.assertEqual(mission.get_task(self.conn,self.tid)["attempt_count"],0)
        self.assertEqual(m.status(self.conn,env["nonce"])["state"],"issued")
        g2=self.prepare();env2=self.issue(g2)
        raw=self.archive.read_bytes();self.archive.unlink();self.archive.write_bytes(raw)
        self.reject("plan_changed",self.bind,g2,env2,claim)
        self.assertEqual(q.get_job(self.conn,self.pid,self.scope,claim["id"])["state"],"leased")

    def test_actual_argv_limits_worktree_and_raw_content_changes_fail(self):
        g=self.prepare();env=self.issue(g);claim=self.claim();task=self.bind(g,env,claim);tree=self.setup_tree(task)
        self.reject("actual_argv_changed",self.spawn,g,env,claim,task,tree,argv=[str(self.exe),"--help"])
        self.reject("actual_runtime_limits_changed",self.spawn,g,env,claim,task,tree,max_output_bytes=99999)
        self.reject("actual_runtime_limits_changed",self.spawn,g,env,claim,task,tree,timeout_seconds=61)
        self.reject("actual_worktree_changed",self.spawn,g,env,claim,task,tree,tree=str(self.repo))
        (tree/"example.txt").write_text("other\n") # same length, changed bytes
        self.reject("native_spawn_scope_or_evidence_changed",self.spawn,g,env,claim,task,tree)
        (tree/"example.txt").write_text("hello\n")
        (tree/"extra.txt").write_text("unexpected")
        self.reject("native_spawn_scope_or_evidence_changed",self.spawn,g,env,claim,task,tree)
        (tree/"extra.txt").unlink()
        self.assertEqual(self.spawn(g,env,claim,task,tree),env["expires_at"])

    def test_cancel_before_spawn_and_rebuild_not_authority(self):
        g=self.prepare();env=self.issue(g);claim=self.claim()
        alternate=self.prepare() # identical reviewed plan, no prior consume on this instance
        task=self.bind(g,env,claim);tree=self.setup_tree(task)
        self.reject("local_spawn_not_reserved_or_already_used",self.spawn,alternate,env,claim,task,tree)
        m.revoke_key(self.conn,"worker",g.plan["worker_key_id"],actor="trusted-local-fixture",allow_manage=True)
        self.reject("key_revoked",self.spawn,g,env,claim,task,tree)
        self.assertIsNone(g.pre_spawn_receipt)

    def test_bound_job_cancellation_rejected(self):
        g=self.prepare();env=self.issue(g);claim=self.claim();task=self.bind(g,env,claim);tree=self.setup_tree(task)
        q.request_cancel(self.conn,claim["id"],self.pid,self.scope,claim["reviewed_digest"],claim["generation"],allow_cancel=True)
        self.reject("native_job_not_fenced",self.spawn,g,env,claim,task,tree)

    def test_no_dependency_resume_or_model_override_and_no_claim_on_prepare(self):
        t=mission.add_task(self.conn,self.mid,"Dependent",depends_on=[self.tid])["id"]
        self.reject("only_first_independent_attempt",self.prepare,task_id=t)
        t=mission.add_task(self.conn,self.mid,"Override",provider_profile={"model":"fixture-model"})["id"]
        self.reject("only_default_codex_profile",self.prepare,task_id=t)
        self.assertEqual(mission.get_task(self.conn,self.tid)["attempt_count"],0)
        g=self.prepare();self.reject("explicit_approval_required",g.approve,self.conn,g.plan_digest,actor="operator")
        self.assertEqual(mission.get_task(self.conn,self.tid)["status"],"queued")


    def reviewed(self, binding_ttl=120):
        member = team_access.bootstrap(self.conn, "fixture-org", owner_authorized=True)
        args = member["credential"], member["org_id"], self.pid, self.scope
        team_access.register_project(self.conn, *args, owner_authorized=True)
        team_access.change_project_role(self.conn, *args, member["member_id"], "admin")
        plan = self.prepare().plan
        preview = rules.preview_binding(self.conn, *args, plan)
        binding = rules.approve_binding(self.conn, *args, plan, preview["review_digest"],
                                       allow_approve=True, ttl_seconds=binding_ttl)
        guard = s.prepare_rule_guard(self.conn, credential=args[0], org_id=args[1],
                                     binding_id=binding["binding_id"], **self.kw)
        envelope = guard.approve(self.conn, guard.plan_digest, actor=member["member_id"],
                                 allow_approve=True, ttl_seconds=600)
        return guard, envelope, binding, args

    def deny_provider(self, args):
        policy = dict(allow_capabilities=None, deny_capabilities=["provider.codex"],
                      allow_actions=None, deny_actions=[], limits=dict.fromkeys(rules.LIMITS))
        return rules.configure_policy(self.conn, *args[:2], "org", policy, None, allow_change=True)

    def test_scoped_runner_earliest_expiry_and_live_revoke(self):
        g, env, binding, args = self.reviewed()
        claim = self.claim()
        task = self.bind(g, env, claim)
        expires = self.spawn(g, env, claim, task, self.setup_tree(task))
        self.assertEqual(expires, binding["expires_at"])
        self.assertLess(expires, env["expires_at"])
        self.assertEqual(g.check_live(self.conn), expires)
        self.assertIs(g.pre_spawn_receipt["scoped_rules_checked"], True)
        self.assertNotIn(args[0], repr(g.pre_spawn_receipt))
        rules.revoke_binding(self.conn, *args, binding["binding_id"], allow_revoke=True)
        self.reject("local_approval_no_longer_active", g.check_live, self.conn)

    def test_scoped_runner_reject_before_native_claim(self):
        g, env, binding, args = self.reviewed()
        self.deny_provider(args)
        self.reject("scoped_rule_binding_unavailable", s.prepare_rule_guard, self.conn,
                    credential=args[0],org_id=args[1],binding_id=binding["binding_id"],**self.kw)
        claim = self.claim()
        self.reject("native_claim_scope_or_evidence_changed", self.bind, g, env, claim)
        self.assertEqual(m.status(self.conn,env["nonce"])["state"],"issued")
        self.assertEqual(mission.get_task(self.conn,self.tid)["attempt_count"],0)
        self.assertEqual(q.get_job(self.conn,self.pid,self.scope,claim["id"])["state"],"leased")

    def test_durable_dispatch_recheck_changed_policy_before_worker_spawn(self):
        g, env, binding, args = self.reviewed()
        spec = q.build_spec(self.conn,self.pid,self.scope,self.mid,self.tid)
        digest = q.spec_digest(spec)
        job = q.submit(self.conn,spec,digest,"fixture-submission",scope_token=self.scope,allow_submit=True)
        before = g.before_spawn
        def changed(*a, **kw):
            self.deny_provider(args)
            return before(*a, **kw)
        real_popen = subprocess.Popen
        attempted = []
        def no_worker(argv, *a, **kw):
            if argv[0] == str(self.exe):
                attempted.append(True)
                self.fail("A denied worker reached the launch boundary")
            return real_popen(argv, *a, **kw)
        with patch.object(g, "before_spawn", side_effect=changed) as checked, patch("subprocess.Popen", side_effect=no_worker):
            result = durable_dispatch.run_job(self.db,self.pid,self.scope,job["id"],digest,"local-fixture",
                worktree_root=self.tree_root,codex_bin=str(self.exe),timeout=60,lease_seconds=60,
                allow_execute=True,signed_guard=g,signed_envelope=env,max_output_bytes=65536)
        checked.assert_called_once()
        self.assertFalse(attempted)
        self.assertEqual(result["job"]["state"], "blocked")
        self.assertIsNone(result["policy"])
        self.assertEqual(m.status(self.conn,env["nonce"])["state"],"consumed")
        self.assertEqual(self.conn.execute("SELECT state FROM rule_resolver_bindings WHERE binding_id=?",
                                          (binding["binding_id"],)).fetchone()[0], "consumed")


    def test_scoped_dispatch_reaches_exact_worker_boundary_without_launch(self):
        g, env, binding, args = self.reviewed()
        spec = q.build_spec(self.conn,self.pid,self.scope,self.mid,self.tid)
        digest = q.spec_digest(spec)
        job = q.submit(self.conn,spec,digest,"fixture-submission",scope_token=self.scope,allow_submit=True)
        real_popen = subprocess.Popen
        requests = []
        def intercept(argv, *pos, **kw):
            if argv[0] != str(self.exe):
                return real_popen(argv, *pos, **kw)
            requests.append((list(argv), str(kw["cwd"])))
            raise OSError("synthetic stop at Popen boundary")
        with patch("subprocess.Popen", side_effect=intercept):
            result = durable_dispatch.run_job(self.db,self.pid,self.scope,job["id"],digest,"local-fixture",
                worktree_root=self.tree_root,codex_bin=str(self.exe),timeout=60,lease_seconds=60,
                allow_execute=True,signed_guard=g,signed_envelope=env,max_output_bytes=65536)
        self.assertEqual(len(requests),1)
        argv,cwd=requests[0]
        self.assertEqual(argv, [str(self.exe),"exec","--sandbox","workspace-write","--ephemeral","--json","-"])
        self.assertEqual(Path(cwd).parent, self.tree_root)
        self.assertTrue(result["policy"]["scoped_rules_checked"])
        self.assertFalse(result["policy"]["executed"])
        self.assertEqual(result["policy"]["expires_at"],binding["expires_at"])
        self.assertEqual(result["job"]["state"], "blocked")
        self.assertEqual(self.conn.execute("SELECT org_id FROM runtime_budget_reservations").fetchone()[0],args[1])
