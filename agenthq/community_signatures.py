"""Explicit local detached Ed25519 verification and reviewed community import.

The policy and pinned public key must come independently from the trusted local
operator, never from a package, external feed or untrusted request. This is not
publisher identity verification or authority to install/activate/run anything.
"""
import hashlib
import hmac
from pathlib import Path
import re
import stat
import tempfile

from . import community_registry as registry, proof_attestation as crypto

SCHEMA="agenthq.community-package-signature/v1"
POLICY="agenthq.community-publisher-policy/v1"
BODY_FIELDS={"schema","publisher","ref","version","manifest_digest","key_id"}
HEX64=re.compile(r"[a-f0-9]{64}\Z")
HEX128=re.compile(r"[a-f0-9]{128}\Z")


class SignatureError(ValueError):
    """Fixed local refusal; no key path, subprocess output or package content."""


def need(value,reason):
    if not value:raise SignatureError(reason)


def _hex(value,pattern=HEX64):
    need(type(value) is str and pattern.fullmatch(value),"Invalid signature or digest encoding")
    return value


def _same(a,b):
    return type(a) is str and type(b) is str and hmac.compare_digest(a,b)


def _policy(value):
    need(type(value) is dict and set(value)=={"schema","publisher","key_id","key_revoked","revoked_manifest_digests"}
         and value["schema"]==POLICY,"Explicit pinned publisher policy required")
    publisher=registry._slug(value["publisher"])
    key=_hex(value["key_id"])
    need(type(value["key_revoked"]) is bool,"Explicit key revocation status required")
    revoked=value["revoked_manifest_digests"]
    need(type(revoked) is list and len(revoked)<=256,"Bounded manifest revocation list required")
    revoked=[_hex(item) for item in revoked]
    need(revoked==sorted(set(revoked)),"Unique sorted revoked manifest digests required")
    return dict(schema=POLICY,publisher=publisher,key_id=key,key_revoked=value["key_revoked"],revoked_manifest_digests=revoked)


def signature_body(manifest,key_id):
    manifest=registry._validate_manifest(manifest)
    return dict(schema=SCHEMA,publisher=manifest["publisher"],ref=registry._ref(manifest),version=manifest["version"],
                manifest_digest=manifest["manifest_digest"],key_id=_hex(key_id))


def signing_bytes(manifest,key_id):
    """Canonical bytes for an independent publisher signer; no signing action."""
    return b"AgentHQ/community-package-signature/v1\0"+registry.canonical(signature_body(manifest,key_id))


def _verify(manifest,envelope,public_key,trust_policy,openssl_bin):
    policy=_policy(trust_policy)
    need(not policy["key_revoked"] and manifest["manifest_digest"] not in policy["revoked_manifest_digests"],
         "Pinned key or manifest revoked by supplied local policy")
    need(manifest["publisher"]==policy["publisher"],"Package publisher differs from supplied local policy")
    body=signature_body(manifest,policy["key_id"])
    need(type(envelope) is dict and set(envelope)=={"body","signature"} and type(envelope["body"]) is dict
         and set(envelope["body"])==BODY_FIELDS and envelope["body"]==body,
         "Detached signature does not identify this exact manifest and key")
    signature=_hex(envelope["signature"],HEX128)
    # Convert independently selected public key into exact canonical SPKI,
    # then verify both its pre-pinned fingerprint and the actual Ed25519 value.
    try:
        exe=crypto._openssl_path(openssl_bin)
        with tempfile.TemporaryDirectory(prefix="hq-community-signature-") as home,crypto._key_fd(public_key,False) as fd:
            der=crypto._public_der(exe,home,fd,False)
            need(_same(hashlib.sha256(der).hexdigest(),policy["key_id"]),"Pinned public verification key mismatch")
            message=Path(home)/"message";message.write_bytes(signing_bytes(manifest,policy["key_id"]))
            sig=Path(home)/"signature";sig.write_bytes(bytes.fromhex(signature))
            pub=Path(home)/"public.der";pub.write_bytes(der)
            crypto._openssl(exe,home,["pkeyutl","-verify","-rawin","-pubin","-keyform","DER","-inkey",str(pub),
                                      "-sigfile",str(sig),"-in",str(message)],limit=1024)
    except SignatureError:raise
    except (OSError,ValueError,RuntimeError):raise SignatureError("Local Ed25519 signature unavailable or invalid") from None
    return dict(signature_verified=True,key_id=policy["key_id"],manifest_digest=manifest["manifest_digest"],
                envelope_digest=registry.digest(registry.canonical({"body":body,"signature":signature})),
                policy_digest=registry.digest(registry.canonical(policy)),scope="local_pinned_key_at_verification",
                publisher_identity_verified=False,external_revocation_checked=False,capabilities_granted=[],execution="none")


def _store(conn):
    try:
        raw=next(row[2] for row in conn.execute("PRAGMA database_list") if row[1]=="main")
        p=Path(raw)
        need(raw and p.is_absolute() and p.resolve(strict=True)==p,"Durable selected registry store required")
        info=p.lstat()
        need(stat.S_ISREG(info.st_mode) and info.st_nlink==1,"Durable selected registry store required")
        return registry.digest(registry.canonical(["community-signature-store/v1",str(p),info.st_dev,info.st_ino]))
    except (OSError,ValueError,RuntimeError,StopIteration):
        raise SignatureError("Durable selected registry store required") from None


def _review_context(conn,pid,token,manifest,verification):
    registry._scope(conn,pid,token)
    ref=registry._ref(manifest);version=manifest["version"]
    revision=None
    if registry._ready(conn):
        row=conn.execute("SELECT * FROM community_package_versions WHERE project_id=? AND scope_token=? AND ref=? AND version=?",
                         (pid,token,ref,version)).fetchone()
        if row:
            registry._decode(row)
            need(row["state"]!="revoked","Locally revoked package version cannot be imported again")
            need(_same(row["manifest_digest"],manifest["manifest_digest"]),"Immutable package version has different content")
            revision=row["revision"]
    body=dict(schema="agenthq.community-signed-import-review/v1",store=_store(conn),project_id=pid,scope_token=token,
              manifest_digest=manifest["manifest_digest"],ref=ref,version=version,current_revision=revision,
              envelope_digest=verification["envelope_digest"],policy_digest=verification["policy_digest"],
              key_id=verification["key_id"])
    return registry.digest(registry.canonical(body))


def prepare_signed_import(conn,project_id,scope_token,path,envelope,public_key,trust_policy,*,openssl_bin=None):
    """Read and verify exact bytes and local pins before returning a review digest."""
    registry._scope(conn,project_id,scope_token)
    manifest,texts=registry._read_package(path)
    verification=_verify(manifest,envelope,public_key,trust_policy,openssl_bin)
    with registry._read_tx(conn):
        review=_review_context(conn,project_id,scope_token,manifest,verification)
    compatible,reason,current=registry._compatibility(manifest)
    return dict(manifest=manifest,files=texts,ref=registry._ref(manifest),compatible=compatible,
                compatibility_reason=reason,installed_hq_version=current,review_digest=review,verification=verification,
                effect="preview_only")


def stage_signed_package(conn,project_id,scope_token,path,envelope,public_key,trust_policy,*,reviewed_digest,approve=False,openssl_bin=None):
    """Reverify reviewed bytes and exact pinned policy, then atomically stage them.

    The persistent registry remains its conservative reference-only registry.
    This result is a point-in-time cryptographic receipt, not ongoing trust.
    The existing review, activation and irreversible version revoke rules apply.
    """
    registry._approved(approve)
    _hex(reviewed_digest)
    registry._scope(conn,project_id,scope_token)
    manifest,texts=registry._read_package(path)
    verification=_verify(manifest,envelope,public_key,trust_policy,openssl_bin)
    with registry._write(conn):
        review=_review_context(conn,project_id,scope_token,manifest,verification)
        need(_same(reviewed_digest,review),"Signed import review changed; inspect again")
        staged=registry._stage_snapshot(conn,project_id,scope_token,manifest,texts)
        # A bounded audit label records this review digest, not a publisher
        # identity, public key, signature, source or permission claim.
        label="local-review:"+review
        if not conn.execute("""SELECT 1 FROM community_package_events WHERE project_id=? AND scope_token=? AND ref=? AND version=?
                               AND action='signed-import-checked' AND actor_label=?""",
                            (project_id,scope_token,registry._ref(manifest),manifest["version"],label)).fetchone():
            registry._event(conn,project_id,scope_token,manifest,"signed-import-checked",label)
        return dict(package=staged,verification=verification,review_digest=review,effect="staged_reference_only",activation_changed=False)
