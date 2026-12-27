"""Real fixture worker roundtrip with separate process and coordinator recompute."""
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

from agenthq import mission, remote_receipts as rr, remote_worker as rw, runtime_manifest as guard, workspace_snapshot as snapshots
import test_remote_worker as fixture

CLIENT="""import json,sys
from agenthq import remote_receipts as r
request=json.load(sys.stdin)
result=r.produce_local_fixture_receipt(request["delivery"],request["credential"],request["worker"],request["archive"],
expected_scope_token=request["scope"],allow_local_fixture=True)
print(json.dumps(result))"""


class LocalFixtureReceipts(unittest.TestCase):
    setUp_fixture=fixture.RemoteWorkerTests.setUp
    git=fixture.RemoteWorkerTests.git
    issue=fixture.RemoteWorkerTests.issue
    enroll=fixture.RemoteWorkerTests.enroll
    plan=fixture.RemoteWorkerTests.plan
    approval=fixture.RemoteWorkerTests.approval
    offer=fixture.RemoteWorkerTests.offer
    get_job=fixture.RemoteWorkerTests.get_job
    pull=fixture.RemoteWorkerTests.pull
    heartbeat=fixture.RemoteWorkerTests.heartbeat

    def setUp(self):
        self.setUp_fixture()
        self.worker=self.enroll()
        self.current_plan=self.plan(self.worker)
        self.approved=self.approval(self.current_plan)
        self.offered,_=self.offer(self.worker,self.current_plan,self.approved)
        self.delivery=self.pull(self.worker)

    def produce(self,delivery=None,**kw):
        return rr.produce_local_fixture_receipt(delivery or self.delivery,kw.get("credential",self.worker["credential"]),
            kw.get("worker",self.worker),kw.get("archive",self.archive),
            expected_scope_token=kw.get("scope",self.scope),allow_local_fixture=kw.get("allow",True))

    def verify(self,receipt,delivery=None,**kw):
        return rr.verify_local_fixture_receipt(self.conn,kw.get("worker_id",self.worker["worker_id"]),
            kw.get("credential",self.worker["credential"]),delivery or self.delivery,receipt,
            kw.get("archive",self.archive),approval_envelope=kw.get("approval",self.approved),
            current_plan=kw.get("plan",self.current_plan),authority=kw.get("authority",self.authority),allow_local_fixture=kw.get("allow",True))

    def test_real_isolated_worker_process_and_independent_coordinator_checksum(self):
        request=dict(delivery=self.delivery,credential=self.worker["credential"],worker=self.worker,
                     archive=str(self.archive),scope=self.scope)
        env={k:os.environ[k] for k in ("HOME","PATH","TMPDIR","LANG") if k in os.environ}
        env["PYTHONDONTWRITEBYTECODE"]="1"
        # Credential, archive and scope are stdin only, as in a local
        # trusted fixture handoff. No shell, HTTP, or arbitrary child command.
        run=subprocess.run([sys.executable,"-c",CLIENT],input=json.dumps(request),text=True,capture_output=True,
                           cwd=Path(rr.__file__).resolve().parents[1],env=env,timeout=10,check=True)
        received=rw.load(run.stdout.strip().encode("ascii"))
        job_before=self.get_job()
        self.assertEqual(received,self.produce())
        observed=self.verify(received)
        self.assertTrue(observed["match"])
        self.assertEqual(observed["result"]["file_count"],1)
        label=snapshots.canonical(self.snapshot["files"][0])
        raw=(self.repo/"sample.py").read_bytes()
        expected=hashlib.sha256(b"AgentHQ/local-worker-snapshot-content/v1\0"+len(label).to_bytes(4,"big")+label+
                                len(raw).to_bytes(8,"big")+raw).hexdigest()
        self.assertEqual(observed["result"],{"file_count":1,"total_bytes":len(raw),"content_sha256":expected})
        for key in ("execution_authorized","process_execution_verified","remote_execution_verified","approval_consumed",
                    "job_completed","lease_renewed","proof_accepted"):
            self.assertIs(observed[key],False)
        self.assertEqual(self.get_job(),job_before)
        self.assertEqual(guard.status(self.conn,self.approved["nonce"])["state"],"issued")
        self.assertEqual(mission.snapshot(self.conn,self.mid)["attempts"],[])
        self.assertEqual(self.verify(received),observed)  # repeat observation, no replay side effect
        serialized=rw.canonical(received)+rw.canonical(observed)
        for private in (self.worker["credential"],self.scope,str(self.archive),str(self.repo),"sample.py",fixture.PROMPT):
            self.assertNotIn(private.encode(),serialized)

    def test_false_checksum_with_valid_worker_mac_denied(self):
        receipt=self.produce()
        malicious=copy.deepcopy(receipt);malicious["result"]["total_bytes"]+=1
        malicious["signature"]=rr._signature({k:v for k,v in malicious.items() if k!="signature"},self.worker["credential"])
        with self.assertRaisesRegex(ValueError,"fixture_checksum_mismatch"):self.verify(malicious)
        with self.assertRaises(ValueError):self.verify({**receipt,"signature":"0"*64})
        with self.assertRaises(ValueError):self.verify({**receipt,"execution_authorized":True})
        self.assertEqual(self.get_job()["state"],"leased")

    def test_forged_delivery_mac_and_stale_sequence_are_rejected_before_archive_read(self):
        forged={**self.delivery,"plan_digest":"8"*64}
        forged["signature"]=rw._signature({k:v for k,v in forged.items() if k!="signature"},self.worker["credential"])
        # A worker knowing the symmetric key can fabricate the MAC, but
        # coordinator must check the independently recorded exact delivery.
        receipt=self.produce(forged)
        with patch.object(rr,"_checksum",side_effect=AssertionError("no archive read for invalid reservation")):
            with self.assertRaises(ValueError):self.verify(receipt,forged)
        old=self.produce()
        refreshed=self.heartbeat(self.worker,self.delivery)
        with patch.object(rr,"_checksum",side_effect=AssertionError("no archive read for stale receipt")):
            with self.assertRaises(ValueError):self.verify(old)
        new=self.produce(refreshed)
        self.assertTrue(self.verify(new,refreshed)["match"])

    def test_snapshot_mutation_and_scope_and_opt_in(self):
        receipt=self.produce()
        changed=self.root/"corrupt.zip";shutil.copyfile(self.archive,changed)
        raw=bytearray(changed.read_bytes())
        pos=raw.find(b"def calc(): return 42")
        self.assertGreaterEqual(pos,0);raw[pos]=ord("x");changed.write_bytes(raw)
        for params in ({"archive":changed},{"scope":"0"*32},{"allow":False}):
            with self.subTest(params=tuple(params)),self.assertRaises(ValueError):self.produce(**params)
        with self.assertRaises(ValueError):self.verify(receipt,archive=changed)
        with self.assertRaises(ValueError):self.verify(receipt,allow=False)
        with patch.object(rr,"MAX_ARCHIVE",10):
            with self.assertRaisesRegex(ValueError,"fixture_archive_limit"):self.produce()

    def test_revoked_approval_and_worker_credential_prevent_receipt(self):
        receipt=self.produce()
        guard.revoke(self.conn,self.approved["nonce"],actor="owner-fixture",allow_manage=True)
        with patch.object(rr,"_checksum",side_effect=AssertionError("no archive for revoked approval")):
            with self.assertRaises(ValueError):self.verify(receipt)
        rw.revoke(self.conn,self.pid,self.scope,self.worker["worker_id"],actor="owner-fixture",allow_revoke=True)
        with self.assertRaises(ValueError):self.verify(receipt)
        self.assertEqual(self.get_job()["state"],"cancelled")

    def test_expired_delivery_and_unreviewed_snapshot_read(self):
        unsigned={**self.delivery,"capabilities":["proof.run"]}
        unsigned["signature"]=rw._signature({k:v for k,v in unsigned.items() if k!="signature"},self.worker["credential"])
        with self.assertRaisesRegex(ValueError,"fixture_snapshot_read_not_reviewed"):self.produce(unsigned)
        short=self.heartbeat(self.worker,self.delivery,lease_seconds=3)
        receipt=self.produce(short)
        time.sleep(3.1)
        with patch.object(rr,"_checksum",side_effect=AssertionError("no archive after expiry")):
            with self.assertRaises(ValueError):self.verify(receipt,short)

    def test_independent_approval_authority_and_plan_are_required(self):
        receipt=self.produce()
        with self.assertRaises(ValueError):self.verify(receipt,authority=guard.LocalAuthority(b"Y"*32))
        with self.assertRaises(ValueError):self.verify(receipt,plan={**self.current_plan,"runtime_id":"not-reviewed"})
        with self.assertRaises(ValueError):self.verify(receipt,approval={**self.approved,"signature":"0"*64})
        self.assertEqual(self.get_job()["effect_at"],None)
