"""Local-only, deterministic snapshot checksum receipt over a reserved delivery.

No project execution, VM, provider, remote source transport, HTTP endpoint,
proof acceptance, job completion, effect authority or lease extension.
"""
import hashlib
import hmac
import os
import stat
import time

from . import mission, remote_worker as rw, runtime_manifest as approval, workspace_snapshot as snapshots

SCHEMA="agenthq.local-worker-checksum-receipt/v1"
MAX_ARCHIVE=8*1024*1024
MAX_SOURCE=4*1024*1024
MAX_FILES=128
_FIELDS={"schema","purpose","delivery_digest","result","execution_authorized","signature"}


def _body(delivery,result):
    return dict(schema=SCHEMA,purpose="local-synthetic-snapshot-checksum",
                delivery_digest=rw._hash(rw.canonical(delivery)),result=result,execution_authorized=False)


def _signature(body,credential):
    # Independently domain-separated *symmetric* key. Neither worker nor
    # coordinator MAC is proof of actual process execution or a new approval.
    key=hmac.new(rw._token(credential).encode("ascii"),b"agenthq/local-worker-checksum/key/v1",hashlib.sha256).digest()
    return hmac.new(key,b"agenthq/local-worker-checksum/receipt/v1\0"+rw.canonical(body),hashlib.sha256).hexdigest()


def _checksum(archive_path,delivery,scope_token):
    rw._need("snapshot.read" in delivery["capabilities"],"fixture_snapshot_read_not_reviewed")
    rw._need(type(scope_token) is str and snapshots.TOKEN.fullmatch(scope_token) and
             hmac.compare_digest(rw._hash(scope_token.encode("ascii")),delivery["scope_digest"]),"fixture_scope_mismatch")
    # The narrower fixture cap is checked on the *actual opened fd*, not a
    # path stat followed by reopen. Reuse the audited snapshot decoder and
    # exact Git object verification; never unpack or execute project files.
    archive=snapshots._target(archive_path)
    try:
        with snapshots._open_dir(archive.parent) as parent:
            fd=os.open(archive.name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=parent)
            with os.fdopen(fd,"rb") as handle:
                st=os.fstat(handle.fileno())
                rw._need(stat.S_ISREG(st.st_mode) and st.st_nlink==1 and 22<=st.st_size<=MAX_ARCHIVE,
                         "fixture_archive_limit")
                manifest,data=snapshots._read_archive(handle,delivery["snapshot_digest"],scope_token,delivery["commit_sha"])
    except OSError:raise rw.RemoteError("fixture_snapshot_unavailable") from None
    rw._need(manifest["project_id"]==delivery["project_id"] and manifest["tree_oid"]==delivery["tree_oid"] and
             len(manifest["files"])<=MAX_FILES and manifest["total_bytes"]<=MAX_SOURCE,
             "fixture_snapshot_mismatch_or_limit")
    checksum=hashlib.sha256(b"AgentHQ/local-worker-snapshot-content/v1\0")
    for file in manifest["files"]:
        # Fixed length framing prevents path, mode or content ambiguity.
        label=snapshots.canonical(file)
        raw=data[file["path"]]
        checksum.update(len(label).to_bytes(4,"big"));checksum.update(label)
        checksum.update(len(raw).to_bytes(8,"big"));checksum.update(raw)
    return dict(file_count=len(manifest["files"]),total_bytes=manifest["total_bytes"],content_sha256=checksum.hexdigest())


def produce_local_fixture_receipt(delivery,credential,expected_worker,archive_path,*,expected_scope_token,allow_local_fixture=False):
    """Run one deterministic local checksum, without materialization or project commands.

    The caller is trusted local fixture code; the independently selected local
    snapshot path and registration token are never sent over remote transport.
    A valid delivery is only a metadata reservation and remains so here.
    """
    rw._need(allow_local_fixture is True,"explicit_local_fixture_required")
    # Canonical roundtrip isolates the small transport message from mutation.
    delivery=rw.load(rw.canonical(delivery))
    now=time.time()
    rw.verify_delivery(delivery,credential,expected_worker,now=now)
    rw._need(expected_worker.get("state")=="active" and
             type(expected_worker.get("credential_expires_at")) in (int,float) and
             now<expected_worker["credential_expires_at"],"fixture_worker_unavailable")
    result=_checksum(archive_path,delivery,expected_scope_token)
    now=time.time()
    rw.verify_delivery(delivery,credential,expected_worker,now=now)
    rw._need(now<expected_worker["credential_expires_at"],"fixture_worker_unavailable")
    body=_body(delivery,result)
    return dict(body,signature=_signature(body,credential))


def verify_local_fixture_receipt(conn,worker_id,credential,delivery,receipt,archive_path,*,
                                 approval_envelope,current_plan,authority,allow_local_fixture=False):
    """Coordinator independently reproduces checksum under the exact current reservation.

    The trusted local coordinator independently supplies its signed approval,
    fresh expected plan, authority and approved archive. Accepting matching
    bits does not consume approval, mark a proof, renew the lease, or run any
    project code. No durable receipt ledger or remote transport is provided.
    """
    rw._need(allow_local_fixture is True,"explicit_local_fixture_required")
    delivery=rw.load(rw.canonical(delivery))
    receipt=rw.load(rw.canonical(receipt))
    rw._need(type(receipt) is dict and set(receipt)==_FIELDS and
             receipt["schema"]==SCHEMA and receipt["purpose"]=="local-synthetic-snapshot-checksum" and
             receipt["execution_authorized"] is False and
             hmac.compare_digest(rw._digest(receipt["delivery_digest"]),rw._hash(rw.canonical(delivery))),
             "fixture_receipt_mismatch")
    body={k:v for k,v in receipt.items() if k!="signature"}
    rw._need(hmac.compare_digest(rw._digest(receipt["signature"]),_signature(body,credential)),"fixture_receipt_bad_mac")
    with mission._write(conn):
        now,worker,scope,offer_row,row=rw._current_delivery_in_transaction(conn,worker_id,credential,delivery)
        rw._need(approval.plan_digest(current_plan)==offer_row["plan_digest"] and
                 rw._hash(approval.canonical(approval_envelope))==offer_row["approval_envelope_digest"],
                 "fixture_reviewed_approval_mismatch")
        checked=approval.verify_issued(conn,approval_envelope,current_plan,authority=authority,in_transaction=True)
        rw._need(checked["nonce"]==offer_row["approval_nonce"] and checked["plan_digest"]==delivery["plan_digest"],
                 "fixture_reviewed_approval_mismatch")
        result=_checksum(archive_path,delivery,scope)
        # A late checksum never escapes after the lease, offer, approval or
        # credential expires; recheck all original current-delivery fences.
        rw._current_delivery_in_transaction(conn,worker_id,credential,delivery)
        expected=_body(delivery,result)
        rw._need(hmac.compare_digest(rw.canonical(body),rw.canonical(expected)),"fixture_checksum_mismatch")
        return dict(schema=SCHEMA,scope="independently_recomputed_local_snapshot_checksum",match=True,
                    receipt_sha256=rw._hash(rw.canonical(receipt)),delivery_digest=receipt["delivery_digest"],result=result,
                    job_id=delivery["job_id"],generation=delivery["generation"],sequence=delivery["sequence"],
                    execution_authorized=False,process_execution_verified=False,remote_execution_verified=False,
                    approval_consumed=False,job_completed=False,lease_renewed=False,proof_accepted=False)
