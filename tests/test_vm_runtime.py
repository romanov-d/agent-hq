"""Synthetic VM intent preflights; no VM/provider, image downloads or host inspection."""
import copy
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from agenthq import core, project_picker, runtime_manifest, vm_runtime as v, workspace_snapshot as b


class VMRuntimeTests(unittest.TestCase):
    def setUp(self):
        td=tempfile.TemporaryDirectory();self.addCleanup(td.cleanup)
        self.root=Path(td.name).resolve();self.repo=self.root/"source";self.repo.mkdir()
        self.disposable=self.root/"disposable";self.disposable.mkdir()
        self.proof=self.root/"proof";self.proof.mkdir()
        self.git("init","-q")
        (self.repo/"example.txt").write_text("fictional content\n")
        self.git("add",".")
        self.git("-c","user.name=Fixture","-c","user.email=fixture@localhost","-c","commit.gpgSign=false","commit","-qm","Fixture")
        self.sha=self.git("rev-parse","HEAD")
        self.conn=core.connect(str(self.root/"fixture.sqlite"));self.addCleanup(self.conn.close)
        rec=project_picker.import_root(self.conn,str(self.repo));self.pid,self.scope=rec["id"],rec["scope_token"]
        self.image=self.root/"tiny-fixture.img"
        self.content=b"Synthetic bytes; deliberately not a bootable image"
        self.image.write_bytes(self.content)
        self.image_digest="sha256:"+hashlib.sha256(self.content).hexdigest()
        self.archive=self.root/"source.zip"
        self.manifest=b.create_snapshot(self.conn,self.pid,self.scope,self.sha,str(self.archive),image_digest=self.image_digest)
        self.request=dict(schema=1,project_id=self.pid,commit_sha=self.sha,snapshot_manifest_digest=self.manifest["manifest_digest"],
             provider="apple-vz",image_digest=self.image_digest,image_format="raw-file",
             limits=dict(vcpus=2,memory_mib=1024,disk_mib=1024,deadline_seconds=30,max_proof_bytes=4096),
             network="none",host_mounts=[],secrets=[],clipboard=False,destroy_policy="always-owned-instance")
        self.args=dict(scope_token=self.scope,snapshot_archive=str(self.archive),image_path=str(self.image),
                       disposable_root=str(self.disposable),proof_root=str(self.proof))

    def git(self,*args):
        return subprocess.check_output(["git","-C",str(self.repo),*args],stderr=subprocess.DEVNULL,
            env=dict(os.environ,GIT_CONFIG_NOSYSTEM="1",GIT_CONFIG_GLOBAL=os.devnull)).decode().strip()

    def prep(self,request=None,**kwargs):
        return v.prepare(self.conn,self.request if request is None else request,**dict(self.args,**kwargs))

    def reject(self,reason,fn,*args,**kw):
        with self.assertRaisesRegex(v.VMError,"^"+reason+"$"):fn(*args,**kw)

    def test_exact_hashes_and_reviewed_but_blocked_no_side_effect(self):
        p=self.prep();plan=p.plan
        self.assertEqual(len(p.plan_digest),64)
        self.assertEqual(plan["tree_oid"],self.git("rev-parse","HEAD^{tree}"))
        self.assertEqual(plan["image"]["content_sha256"],self.image_digest)
        self.assertEqual(plan["image"]["bytes"],len(self.content))
        self.assertFalse(plan["image"]["boot_verified"])
        self.assertEqual(plan["request"]["network"],"none")
        self.assertNotIn(self.scope,runtime_manifest.canonical(plan).decode())
        self.assertEqual(p.status["state"],"blocked")
        self.assertTrue(p.status["source_snapshot_verified"])
        self.assertTrue(p.status["image_content_verified"])
        self.assertEqual(p.attempt(self.conn,p.plan_digest)["reason"],"explicit_vm_execution_review_required")
        actual=p.attempt(self.conn,p.plan_digest,allow_execute=True)
        self.assertTrue(actual["exact_plan_review_matched"])
        self.assertEqual(actual["state"],"blocked")
        self.assertIn(actual["reason"],("vm_provider_metadata_absent","native_vm_adapter_not_implemented"))
        for forbidden in ("executed","vm_allocated","boot_verified","os_sandbox","network_none_enforced",
                          "resource_limits_enforced","proof_retained"):
            self.assertFalse(actual[forbidden])
        for unknown in ("actual_vm_identity","destroyed","proof_receipt"):
            self.assertIsNone(actual[unknown])
        self.assertFalse(list(self.disposable.iterdir()))
        self.assertFalse(list(self.proof.iterdir()))
        self.assertEqual(self.image.read_bytes(),self.content)
        # Exported copy cannot mutate the private review plan.
        plan["request"]["limits"]["vcpus"]=12
        self.assertEqual(p.plan["request"]["limits"]["vcpus"],2)
        self.assertEqual(p.attempt(self.conn,"0"*64,allow_execute=True)["reason"],"vm_reviewed_plan_changed")

    def test_missing_image_not_downloaded_and_known_present_tool_is_not_execution(self):
        # Synthetic capability fixture only tests the negative implication;
        # no tool is run or represented as a real launch.
        with patch.object(v.platform,"system",return_value="Linux"),patch.object(v.shutil,"which",return_value="/opt/homebrew/bin/fixture"):
            request=dict(self.request,provider="tart")
            plan=self.prep(request,image_path=None)
            obs=plan.attempt(self.conn,plan.plan_digest,allow_execute=True)
            self.assertEqual(obs["reason"],"vm_image_not_supplied")
            self.assertFalse(obs["image_content_verified"])
            self.assertFalse(obs["executed"])
            p=self.prep(request);res=p.attempt(self.conn,p.plan_digest,allow_execute=True)
            self.assertEqual(res["reason"],"native_vm_adapter_not_implemented")
            self.assertFalse(res["vm_allocated"])

    def test_capability_probe_fixed_sysctl_metadata_only_and_permission_unknown(self):
        with patch.object(v.platform,"system",return_value="Darwin"),patch.object(v.platform,"machine",return_value="arm64"),\
                patch.object(v.subprocess,"run",return_value=subprocess.CompletedProcess([],1,b"",b"denied")) as call,\
                patch.object(v.shutil,"which",return_value=None):
            evidence=v.capabilities()
            self.assertEqual(evidence["apple_hypervisor"],"unknown")
            call.assert_called_once()
            self.assertEqual(call.call_args[0][0],["/usr/sbin/sysctl","-n","kern.hv_support"])
            self.assertEqual(call.call_args[1]["timeout"],2)
            self.assertFalse(evidence["vm_enumeration_performed"])
            self.assertFalse(evidence["vm_execution_performed"])
            self.assertTrue(all(not p["actual_launch_verified"] and not p["adapter_implemented"] for p in evidence["providers"]))
        real=v.capabilities()
        self.assertEqual(real["source"],"local_host_metadata_only")
        self.assertFalse(real["vm_execution_performed"])

    def test_strict_closed_policy_no_mount_secret_egress_clipboard_or_arbitrary_commands(self):
        for k,bad in (("network","host"),("network","nat"),("host_mounts",["/Users"]),("secrets",["key"]),
                      ("clipboard",True),("destroy_policy","keep"),("provider","sh"),("image_format","bundle"),
                      ("image_digest","https://example.invalid/image"),("schema",True)):
            with self.subTest(key=k),self.assertRaises(v.VMError):v.validate_request(dict(self.request,**{k:bad}))
        with self.assertRaises(v.VMError):v.validate_request(dict(self.request,argv=["sh","-c","echo"]))
        for k,bad in (("vcpus",True),("vcpus",17),("memory_mib",0),("disk_mib",0),("deadline_seconds",3601),
                      ("max_proof_bytes",0),("max_proof_bytes",16*1024*1024+1)):
            with self.subTest(limit=k),self.assertRaises(v.VMError):
                v.validate_request(dict(self.request,limits=dict(self.request["limits"],**{k:bad})))

    def test_image_and_archive_identity_changes_reject_old_exact_review(self):
        intent=self.prep();self.image.write_bytes(b"not the pinned image")
        self.assertEqual(intent.attempt(self.conn,intent.plan_digest,allow_execute=True)["reason"],"image_digest_mismatch")
        self.image.write_bytes(self.content)
        self.assertEqual(intent.attempt(self.conn,intent.plan_digest,allow_execute=True)["reason"],"vm_reviewed_plan_changed")
        intent=self.prep();self.archive.write_bytes(b"invalid ZIP")
        result=intent.attempt(self.conn,intent.plan_digest,allow_execute=True)
        self.assertEqual(result["reason"],"vm_source_scope_or_snapshot_unavailable")
        self.assertFalse(result["source_snapshot_verified"])

    def test_image_pin_conflict_or_wrong_source_expected_digest(self):
        self.reject("vm_snapshot_image_pin_mismatch",self.prep,dict(self.request,image_digest="sha256:"+"1"*64))
        self.reject("vm_source_scope_or_snapshot_unavailable",self.prep,dict(self.request,snapshot_manifest_digest="0"*64))
        self.reject("vm_source_scope_or_snapshot_unavailable",self.prep,dict(self.request,commit_sha="0"*40))
        self.reject("vm_source_scope_or_snapshot_unavailable",self.prep,scope_token="0"*32)

    def test_no_arbitrary_roots_symlinks_hardlinks_or_overlaps(self):
        self.reject("vm_roots_not_separate",self.prep,proof_root=str(self.repo))
        self.reject("vm_roots_not_separate",self.prep,proof_root=str(self.disposable))
        symlink=self.root/"link";symlink.symlink_to(self.image)
        self.reject("noncanonical_vm_path",self.prep,image_path=str(symlink))
        twin=self.root/"hardlink";os.link(self.image,twin)
        self.reject("vm_file_changed",self.prep,image_path=str(twin))
        twin.unlink()
        self.reject("vm_image_not_separate",self.prep,image_path=str(self.archive))
        self.assertFalse(list(self.proof.iterdir()))
        self.assertFalse(list(self.disposable.iterdir()))

    def test_planned_instance_collision_never_deletes_foreign_resource_and_proof_outside(self):
        intent=self.prep();p=self.disposable/intent.plan["planned_instance_id"]
        p.write_text("unrelated existing local file")
        res=intent.attempt(self.conn,intent.plan_digest,allow_execute=True)
        self.assertEqual(res["reason"],"planned_instance_collision")
        self.assertEqual(p.read_text(),"unrelated existing local file")
        self.assertIsNone(res["destroyed"])
        p.unlink()
        proof_alias=self.root/"previous-proof";self.proof.rename(proof_alias);self.proof.mkdir()
        self.assertEqual(intent.attempt(self.conn,intent.plan_digest,allow_execute=True)["reason"],"vm_reviewed_plan_changed")

    def test_project_rebind_and_image_hash_limit_fail_closed(self):
        p=self.prep()
        new=self.root/"other";new.mkdir()
        self.conn.execute("UPDATE projects SET path=? WHERE id=?",(str(new),self.pid));self.conn.commit()
        self.assertEqual(p.attempt(self.conn,p.plan_digest,allow_execute=True)["reason"],"vm_source_scope_or_snapshot_unavailable")
        # Test cap without reading a huge file.
        with patch.object(v,"MAX_IMAGE_BYTES",4):
            self.reject("image_size_or_identity_invalid",v._inspect_image,self.image,self.image_digest,1024)
