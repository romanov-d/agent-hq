"""Real detached Ed25519 with disposable local fixture keys, no marketplace."""
import copy
import sqlite3
import unittest

from agenthq import community_registry as reg, community_signatures as s, proof_attestation as crypto
import test_community_registry as fixture


class SignedImports(unittest.TestCase):
    setUp_registry=fixture.CommunityRegistry.setUp
    project=fixture.CommunityRegistry.project
    package=fixture.CommunityRegistry.package
    write_manifest=fixture.CommunityRegistry.write_manifest

    def setUp(self):
        self.setUp_registry()
        try:self.exe=crypto._openssl_path()
        except (OSError,ValueError):self.skipTest("local OpenSSL Ed25519 required")
        self.private,self.public=self.gen_key("fixture")
        self.policy=dict(schema=s.POLICY,publisher="fixture-publisher",key_id=crypto.public_key_id(self.public,openssl_bin=self.exe),
                         key_revoked=False,revoked_manifest_digests=[])
        self.path,self.manifest=self.package("signed")
        self.envelope=self.sign(self.manifest)

    def gen_key(self,name):
        private=self.root/(name+".pem");public=self.root/(name+"-public.pem")
        try:
            crypto._openssl(self.exe,self.root,["genpkey","-algorithm","ED25519","-out",str(private)])
            private.chmod(0o600)
            crypto._openssl(self.exe,self.root,["pkey","-in",str(private),"-pubout","-out",str(public)])
        except crypto.AttestationError:self.skipTest("local OpenSSL lacks Ed25519 support")
        return private,public

    def sign(self,manifest,private=None):
        private=private or self.private
        message=self.root/"fixture-message.bin";message.write_bytes(s.signing_bytes(manifest,self.policy["key_id"]))
        sig=crypto._openssl(self.exe,self.root,["pkeyutl","-sign","-rawin","-inkey",str(private),"-in",str(message)],limit=64)
        return {"body":s.signature_body(manifest,self.policy["key_id"]),"signature":sig.hex()}

    def preview(self,**kw):
        return s.prepare_signed_import(kw.get("conn",self.conn),kw.get("pid",self.pid),kw.get("token",self.token),
            kw.get("path",self.path),kw.get("envelope",self.envelope),kw.get("public",self.public),kw.get("policy",self.policy),openssl_bin=self.exe)

    def stage(self,review,**kw):
        return s.stage_signed_package(kw.get("conn",self.conn),kw.get("pid",self.pid),kw.get("token",self.token),
            kw.get("path",self.path),kw.get("envelope",self.envelope),kw.get("public",self.public),kw.get("policy",self.policy),
            reviewed_digest=review["review_digest"],approve=kw.get("approve",True),openssl_bin=self.exe)

    def test_signature_receipt_actual_stage_and_irreversible_version_revoke(self):
        before=self.conn.total_changes
        review=self.preview()
        self.assertEqual(self.conn.total_changes,before)
        self.assertTrue(review["verification"]["signature_verified"])
        self.assertFalse(review["verification"]["publisher_identity_verified"])
        self.assertEqual(review["verification"]["manifest_digest"],self.manifest["manifest_digest"])
        with self.assertRaises(ValueError):self.stage(review,approve=False)
        result=self.stage(review);package=result["package"]
        self.assertEqual(package["state"],"staged")
        self.assertFalse(package["active"])
        self.assertEqual(package["execution"],"none")
        self.assertFalse(package["signature_verified"]) # no claim of current durable trust
        self.assertTrue(result["verification"]["signature_verified"])
        history=reg.list_history(self.conn,self.pid,self.token)
        self.assertEqual([x["action"] for x in history],["signed-import-checked","staged"])
        self.assertTrue(history[0]["actor_label"].endswith(review["review_digest"]))
        with self.assertRaises(ValueError):self.stage(review) # prior pre-stage review token cannot be replayed
        version=reg.revoke_package(self.conn,self.pid,self.token,package["ref"],package["version"],expected_digest=package["manifest_digest"],
                                  expected_revision=package["revision"],reason="Local security revocation fixture",approve=True)
        self.assertEqual(version["state"],"revoked")
        with self.assertRaises(ValueError):self.preview()
        with self.assertRaises(ValueError):self.stage(review)
        self.assertFalse(reg.inspect_version(self.conn,self.pid,self.token,package["ref"],package["version"])["active"])

    def test_wrong_keys_forgery_publisher_policy_and_revocation(self):
        private2,public2=self.gen_key("other")
        bad=copy.deepcopy(self.envelope);bad["signature"]="0"*128
        forged=self.sign(self.manifest,private=private2)
        malformed={**self.envelope,"public_key":"must not be supplied by package"}
        cases=[{"envelope":bad},{"envelope":forged},{"envelope":malformed},{"public":public2},
               {"policy":{**self.policy,"publisher":"another"}},{"policy":{**self.policy,"key_revoked":True}},
               {"policy":{**self.policy,"revoked_manifest_digests":[self.manifest["manifest_digest"]]}}]
        for case in cases:
            with self.subTest(case=list(case)),self.assertRaises(ValueError):self.preview(**case)
        self.assertFalse(reg._ready(self.conn))

    def test_exact_signed_bytes_and_policy_review_binding(self):
        review=self.preview()
        with self.assertRaises(ValueError):self.stage(review,policy={**self.policy,"revoked_manifest_digests":["f"*64]})
        changed_path,changed=self.package("new",version="1.0.1")
        # Even a different valid publisher-signed package is not the reviewed one.
        with self.assertRaises(ValueError):self.stage(review,path=changed_path,envelope=self.sign(changed))
        with self.assertRaises(ValueError):self.preview(path=changed_path)
        (self.path/"README.md").write_text("different bytes")
        with self.assertRaises(ValueError):self.stage(review)
        self.assertFalse(reg._ready(self.conn))

    def test_review_not_reusable_in_other_scope_or_copy(self):
        review=self.preview()
        with self.assertRaises(ValueError):self.stage(review,pid=self.b["id"],token=self.b["scope_token"])
        copy_path=self.root/"copied.sqlite";conn=sqlite3.connect(str(copy_path))
        self.addCleanup(conn.close)
        self.conn.backup(conn);conn.row_factory=sqlite3.Row
        with self.assertRaises(ValueError):self.stage(review,conn=conn)
        self.assertFalse(reg._ready(conn))
        self.assertFalse(reg._ready(self.conn))

    def test_existing_unsigned_stage_requires_new_revision_review(self):
        review=self.preview()
        unsigned=reg.stage_package(self.conn,self.pid,self.token,self.path,expected_digest=self.manifest["manifest_digest"],approve=True)
        self.assertFalse(unsigned["signature_verified"])
        with self.assertRaises(ValueError):self.stage(review)
        review=self.preview()
        signed=self.stage(review)
        self.assertEqual(signed["package"]["revision"],unsigned["revision"])
        self.assertTrue(signed["verification"]["signature_verified"])
        self.assertFalse(signed["package"]["active"])
        self.assertFalse(signed["package"]["publisher_verified"])
