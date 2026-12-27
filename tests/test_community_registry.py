"""Local text-package lifecycle, integrity and scope tests. No installation."""
import copy
import hashlib
import json
from pathlib import Path
import shutil
import os
import subprocess
import tempfile
import unittest
from unittest import mock

from agenthq import community_registry as registry, core, project_picker, dashboard_catalog
from agenthq.workbench import Conflict


@unittest.skipUnless(shutil.which("git"), "Git required for synthetic registered projects")
class CommunityRegistry(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="agenthq-community-fixture-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.env = {"PATH": os.defpath, "HOME": str(self.root), "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
                    "GIT_TERMINAL_PROMPT": "0", "GIT_ALLOW_PROTOCOL": ""}
        self.conn = core.connect(str(self.root / "registry-fixture.db"))
        self.addCleanup(self.conn.close)
        self.a = self.project("project-a")
        self.b = self.project("project-b")
        self.pid, self.token = self.a["id"], self.a["scope_token"]
        self.current = dashboard_catalog._version()
        self.assertRegex(self.current, registry.VERSION)

    def project(self, name):
        root = self.root / name
        root.mkdir()
        subprocess.check_call([shutil.which("git"), "-C", str(root), "init", "-q"], env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return project_picker.import_root(self.conn, str(root))

    def package(self, title, *, version="1.0.0", kind="skill", name="local-review", compat=None, capabilities=None, text=None, workflow=None, overrides=None):
        rooted = self.root / title
        rooted.mkdir()
        contents = {"LICENSE": "MIT license fixture, local synthetic example.\n", "README.md": "# Community package fixture\n"}
        if kind == "skill":
            contents["SKILL.md"] = text or ("---\nname: " + name + "\ndescription: Review a synthetic change once.\nlicense: MIT\n---\n# Reviewed reference\nInspect the local evidence. No automatic action.\n")
            contents["references/example.md"] = "Synthetic example, no external requests.\n"
        else:
            if workflow is None:
                workflow = {"schema": registry.WORKFLOW_SCHEMA, "name": name, "steps": [
                    {"id": "collect", "kind": "checklist", "description": "Read the reviewed evidence", "depends_on": [], "capabilities": ["metadata:read"]},
                    {"id": "check", "kind": "review", "description": "Independently verify", "depends_on": ["collect"], "capabilities": []}]}
            contents["WORKFLOW.json"] = json.dumps(workflow)
        for path, body in contents.items():
            dest = rooted / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(body.encode("utf-8"))
            dest.chmod(0o644)
        entries = [{"path": path, "bytes": len(body.encode("utf-8")), "sha256": hashlib.sha256(body.encode("utf-8")).hexdigest()} for path, body in sorted(contents.items())]
        manifest = {"schema": registry.SCHEMA, "id": "fixture-publisher/" + name, "publisher": "fixture-publisher", "name": name, "kind": kind,
                    "version": version, "license": "MIT", "provenance": {"source_url": "https://example.invalid/fixture/community", "revision": "a" * 40},
                    "compatibility": compat or {"min_hq": "0.0.0", "max_hq_exclusive": "100.0.0"},
                    "capabilities": ["metadata:read"] if capabilities is None else capabilities, "files": entries}
        if overrides:
            manifest.update(overrides)
        self.write_manifest(rooted, manifest)
        return rooted, manifest

    def write_manifest(self, directory, manifest):
        manifest["manifest_digest"] = registry.manifest_digest(manifest)
        (directory / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        (directory / "manifest.json").chmod(0o644)

    def stage(self, path, manifest, project=None):
        project = project or self.a
        return registry.stage_package(self.conn, project["id"], project["scope_token"], path,
                                      expected_digest=manifest["manifest_digest"], approve=True)

    def review(self, staged, project=None):
        project = project or self.a
        return registry.review_package(self.conn, project["id"], project["scope_token"], staged["ref"], staged["version"],
                                       expected_digest=staged["manifest_digest"], expected_revision=staged["revision"], reviewer="local-reviewer-label", approve=True)

    def activate(self, reviewed, project=None, head_revision=None):
        project = project or self.a
        expected_head = reviewed["head_revision"] if head_revision is None else head_revision
        return registry.activate_package(self.conn, project["id"], project["scope_token"], reviewed["ref"], reviewed["version"],
                                         expected_digest=reviewed["manifest_digest"], expected_revision=reviewed["revision"],
                                         expected_head_revision=expected_head, approve=True)

    def list(self, project=None):
        project = project or self.a
        return registry.list_packages(self.conn, project["id"], project["scope_token"])

    def test_real_package_inspect_stage_review_and_activate_separately(self):
        path, manifest = self.package("first")
        self.assertEqual(self.list()["packages"], [])
        self.assertIsNone(self.conn.execute("SELECT value FROM meta WHERE key=?", (registry.MARKER,)).fetchone())
        preview = registry.inspect_package(path)
        self.assertEqual(preview["manifest"], manifest)
        self.assertIn("Reviewed reference", preview["files"]["SKILL.md"])
        self.assertFalse(preview["publisher_verified"])
        self.assertFalse(preview["signature_verified"])
        self.assertEqual(preview["capabilities_granted"], [])
        self.assertTrue(preview["compatible"])
        self.assertEqual(preview["execution"], "none")
        self.assertIsNone(self.conn.execute("SELECT value FROM meta WHERE key=?", (registry.MARKER,)).fetchone())
        with self.assertRaisesRegex(registry.CommunityRegistryError, "approval"):
            registry.stage_package(self.conn, self.pid, self.token, path, expected_digest=manifest["manifest_digest"])
        with self.assertRaisesRegex(registry.CommunityRegistryError, "changed since inspection"):
            registry.stage_package(self.conn, self.pid, self.token, path, expected_digest="b" * 64, approve=True)
        staged = self.stage(path, manifest)
        self.assertEqual(staged["state"], "staged")
        self.assertFalse(staged["active"])
        self.assertEqual(staged["revision"], self.stage(path, manifest)["revision"])
        with self.assertRaisesRegex(registry.CommunityRegistryError, "explicit review"):
            self.activate(staged)
        with self.assertRaisesRegex(registry.CommunityRegistryError, "approval"):
            registry.review_package(self.conn, self.pid, self.token, staged["ref"], staged["version"],
                expected_digest=staged["manifest_digest"], expected_revision=staged["revision"], reviewer="local")
        reviewed = self.review(staged)
        self.assertEqual(reviewed["state"], "reviewed")
        self.assertFalse(reviewed["effective"])
        self.assertEqual(reviewed["reviewed_by"], "local-reviewer-label")
        active = self.activate(reviewed)
        self.assertTrue(active["active"])
        self.assertTrue(active["effective"])
        self.assertEqual(active["capabilities_granted"], [])
        self.assertEqual(active["execution"], "none")
        listed = self.list()
        self.assertEqual(listed["packages"], [active])
        self.assertNotIn("files", listed["packages"][0])
        self.assertEqual(listed["heads"][0]["active_digest"], manifest["manifest_digest"])
        self.assertEqual(self.list(self.b)["packages"], [])
        # Removing/changing the source file after staging cannot alter the
        # reviewed immutable package bytes stored inside the local registry.
        (path / "SKILL.md").write_text("changed externally", encoding="utf-8")
        read = registry.inspect_version(self.conn, self.pid, self.token, active["ref"], active["version"])
        self.assertEqual(read["files"], preview["files"])
        self.assertNotIn(str(path), json.dumps(read["manifest"]))
        self.assertEqual([x["action"] for x in registry.list_history(self.conn, self.pid, self.token)], ["activated", "reviewed", "staged"])
        # No bundled registry activation, scheduler, worktree or model calls.
        self.assertIsNone(self.conn.execute("SELECT name FROM sqlite_master WHERE name='registry_pins'").fetchone())
        self.assertIsNone(self.conn.execute("SELECT name FROM sqlite_master WHERE name='workflow_schedules'").fetchone())

    def test_update_requires_new_review_head_cas_no_downgrade_and_irreversible_revoke(self):
        first_path, first = self.package("v1")
        old = self.activate(self.review(self.stage(first_path, first)))
        second_path, second = self.package("v2", version="1.1.0")
        staged = self.stage(second_path, second)
        self.assertEqual(staged["active_digest"], first["manifest_digest"])
        reviewed = self.review(staged)
        self.assertFalse(reviewed["active"])
        # Concurrent pointer mutation invalidates the displayed head revision.
        registry.deactivate_package(self.conn, self.pid, self.token, old["ref"], expected_digest=old["manifest_digest"],
                                    expected_head_revision=old["head_revision"], approve=True)
        with self.assertRaisesRegex(registry.CommunityRegistryError, "pointer changed"):
            self.activate(reviewed)
        refreshed = registry.inspect_version(self.conn, self.pid, self.token, reviewed["ref"], reviewed["version"])
        newer = self.activate(refreshed)
        self.assertTrue(newer["active"])
        old_refreshed = registry.inspect_version(self.conn, self.pid, self.token, old["ref"], old["version"])
        self.assertFalse(old_refreshed["active"])
        with self.assertRaisesRegex(registry.CommunityRegistryError, "downgrade"):
            self.activate(old_refreshed)
        # Same version changed bytes remain immutable, including after revoke.
        counterfeit_path, counterfeit = self.package("counterfeit", version="1.1.0", text="---\nname: local-review\ndescription: Changed.\n---\nDifferent body\n")
        with self.assertRaisesRegex(registry.CommunityRegistryError, "immutable"):
            self.stage(counterfeit_path, counterfeit)
        revoked = registry.revoke_package(self.conn, self.pid, self.token, newer["ref"], newer["version"],
            expected_digest=newer["manifest_digest"], expected_revision=newer["revision"], reason="Local suspected vulnerability; hold for review", approve=True)
        self.assertEqual(revoked["state"], "revoked")
        self.assertFalse(revoked["effective"])
        self.assertIsNone(self.list()["heads"][0]["active_digest"])
        self.assertEqual(self.stage(second_path, second)["state"], "revoked")
        with self.assertRaisesRegex(registry.CommunityRegistryError, "revoked"):
            self.activate(revoked)
        with self.assertRaisesRegex(registry.CommunityRegistryError, "revoked"):
            self.review(revoked)
        fresh_old = registry.inspect_version(self.conn, self.pid, self.token, old["ref"], old["version"])
        with self.assertRaisesRegex(registry.CommunityRegistryError, "downgrade"):
            self.activate(fresh_old)

    def test_compatibility_is_observed_host_version_and_fences_old_effective_state(self):
        path, manifest = self.package("incompatible", compat={"min_hq": "900.0.0", "max_hq_exclusive": "901.0.0"})
        self.assertFalse(registry.inspect_package(path)["compatible"])
        staged = self.stage(path, manifest)
        self.assertFalse(staged["compatible"])
        with self.assertRaisesRegex(registry.CommunityRegistryError, "outside"):
            self.review(staged)
        good_path, good_manifest = self.package("compatible", version="2.0.0")
        active = self.activate(self.review(self.stage(good_path, good_manifest)))
        self.assertEqual(self.list()["installed_hq_version"], self.current)
        # Simulated a future host-version change in the pure compatibility
        # contract; this does not assert an actual upgrade has occurred.
        with mock.patch.object(dashboard_catalog, "_version", return_value="900.0.0"):
            record = registry.inspect_version(self.conn, self.pid, self.token, active["ref"], active["version"])
            self.assertTrue(record["active"])
            self.assertFalse(record["effective"])
            self.assertFalse(record["compatible"])
            with self.assertRaisesRegex(registry.CommunityRegistryError, "outside"):
                self.activate(record)

    def test_real_workflow_package_validates_dag_but_never_dispatches(self):
        path, manifest = self.package("workflow", kind="workflow", name="review-flow")
        metadata = self.activate(self.review(self.stage(path, manifest)))
        self.assertEqual(metadata["kind"], "workflow")
        self.assertTrue(metadata["effective"])
        self.assertEqual(metadata["capabilities_granted"], [])
        self.assertEqual(metadata["execution"], "none")
        self.assertIsNone(self.conn.execute("SELECT name FROM sqlite_master WHERE name='workflow_schedules'").fetchone())
        sample = {"schema": registry.WORKFLOW_SCHEMA, "name": "review-flow", "steps": [
            {"id": "a", "kind": "checklist", "description": "data only", "depends_on": [], "capabilities": []},
            {"id": "b", "kind": "review", "description": "data only", "depends_on": ["a"], "capabilities": []}]}
        for index, mutate in enumerate((lambda x: x["steps"][0].update(depends_on=["b"]),
                                       lambda x: x["steps"][1].update(depends_on=["missing"]),
                                       lambda x: x["steps"][0].update(capabilities=["artifact:read"]),
                                       lambda x: x["steps"][0].update(command=["sh"]),
                                       lambda x: x["steps"][0].update(kind="execute"),
                                       lambda x: x["steps"][1].update(id="a"))):
            invalid = copy.deepcopy(sample); mutate(invalid)
            with self.subTest(case=index):
                bad_path, _ = self.package("bad-flow-" + str(index), kind="workflow", name="review-flow", workflow=invalid)
                with self.assertRaises(registry.CommunityRegistryError):
                    registry.inspect_package(bad_path)

    def test_unsafe_local_files_manifests_source_and_signatures_rejected(self):
        for index, override in enumerate(({"license": "UNLICENSED"}, {"signature": "fake"}, {"id": "other/local-review"},
                                         {"capabilities": ["execute:shell"]}, {"capabilities": ["metadata:read", "metadata:read"]},
                                         {"provenance": {"source_url": "https://user:pass@example.invalid/path", "revision": "a"*40}},
                                         {"provenance": {"source_url": "https://example.invalid/path?secret=foo", "revision": "a"*40}},
                                         {"compatibility": {"min_hq": "01.0.0", "max_hq_exclusive": "2.0.0"}})):
            path, _ = self.package("bad-manifest-" + str(index), overrides=override)
            with self.subTest(index=index), self.assertRaises(registry.CommunityRegistryError):
                registry.inspect_package(path)
        # Local symbolic/hard links, executable and unknown source files are
        # never followed, imported or installed; actual synthetic paths.
        for kind in ("unlisted", "symlink", "hardlink", "exec", "missing", "digest", "path", "secret", "allowed-tools", "duplicate-json", "too-large"):
            with self.subTest(kind=kind):
                path, man = self.package("bad-file-" + kind)
                if kind == "unlisted":
                    (path / "run.py").write_text("raise Exception()", encoding="utf-8")
                elif kind == "symlink":
                    marker = self.root / "outside-marker"; marker.write_text("never open", encoding="utf-8")
                    (path / "README.md").unlink(); (path / "README.md").symlink_to(marker)
                elif kind == "hardlink":
                    marker = self.root / "hard-marker"; marker.write_text("never open", encoding="utf-8")
                    (path / "README.md").unlink(); os.link(marker, path / "README.md")
                elif kind == "exec":
                    (path / "SKILL.md").chmod(0o755)
                elif kind == "missing":
                    (path / "LICENSE").unlink()
                elif kind == "digest":
                    (path / "SKILL.md").write_text("wrong digest", encoding="utf-8")
                elif kind == "path":
                    man["files"][0]["path"] = "../outside"; self.write_manifest(path, man)
                elif kind in ("secret", "allowed-tools", "too-large"):
                    body = {"secret": "fixture shaped credential ghp_" + "Z" * 36,
                            "allowed-tools": "---\nname: local-review\ndescription: Fake\nallowed-tools: Bash\n---\nnot executed",
                            "too-large": "x" * (registry.MAX_FILE_BYTES + 1)}[kind].encode()
                    (path / "SKILL.md").write_bytes(body)
                    for row in man["files"]:
                        if row["path"] == "SKILL.md": row.update(bytes=len(body), sha256=hashlib.sha256(body).hexdigest())
                    self.write_manifest(path, man)
                elif kind == "duplicate-json":
                    raw = (path / "manifest.json").read_text(encoding="utf-8")
                    (path / "manifest.json").write_text(raw.replace('{', '{"schema":"duplicate",', 1), encoding="utf-8")
                with self.assertRaises(registry.CommunityRegistryError):
                    registry.inspect_package(path)
        self.assertIsNone(self.conn.execute("SELECT value FROM meta WHERE key=?", (registry.MARKER,)).fetchone())

    def test_scope_and_stored_content_mismatch_fail_closed(self):
        path, manifest = self.package("scope")
        active = self.activate(self.review(self.stage(path, manifest)))
        with self.assertRaises(registry.CommunityRegistryError):
            registry.inspect_version(self.conn, self.b["id"], self.b["scope_token"], active["ref"], active["version"])
        with self.assertRaises(Conflict):
            registry.list_packages(self.conn, self.pid, self.b["scope_token"])
        staged_b = self.stage(path, manifest, self.b)
        self.assertFalse(staged_b["active"])
        self.assertTrue(self.list()["packages"][0]["active"])
        # Corrupt B's exact stored content, no fake effective package from B.
        row = self.conn.execute("SELECT contents_json FROM community_package_versions WHERE project_id=?", (self.b["id"],)).fetchone()
        changed = json.loads(row[0]); changed["SKILL.md"] += "tamper"
        self.conn.execute("UPDATE community_package_versions SET contents_json=? WHERE project_id=?", (registry.canonical(changed).decode(), self.b["id"]))
        self.conn.commit()
        with self.assertRaisesRegex(registry.CommunityRegistryError, "digest mismatch"):
            self.list(self.b)
        self.assertTrue(self.list()["packages"][0]["effective"])
        # Rebind same project ID. The old token/pins can never apply to new root.
        self.conn.execute("UPDATE projects SET path=? WHERE id=?", (str(self.root / "replacement"), self.pid))
        self.conn.commit()
        token = self.conn.execute("SELECT scope_token FROM projects WHERE id=?", (self.pid,)).fetchone()[0]
        self.assertNotEqual(token, self.token)
        with self.assertRaises(Conflict):
            self.list()
        self.assertEqual(registry.list_packages(self.conn, self.pid, token)["packages"], [])

    def test_restore_hook_invalidates_reviews_actives_and_keeps_revocation_history(self):
        path1, manifest1 = self.package("restored-v1")
        old = self.review(self.stage(path1, manifest1))
        revoked = registry.revoke_package(self.conn, self.pid, self.token, old["ref"], old["version"], expected_digest=old["manifest_digest"],
                                         expected_revision=old["revision"], reason="revoked before backup", approve=True)
        path2, manifest2 = self.package("restored-v2", version="1.1.0")
        active = self.activate(self.review(self.stage(path2, manifest2)))
        with self.assertRaisesRegex(registry.CommunityRegistryError, "transaction required"):
            registry.quarantine_after_restore_in_transaction(self.conn)
        self.conn.execute("BEGIN IMMEDIATE")
        self.assertEqual(registry.quarantine_after_restore_in_transaction(self.conn), 2)
        self.conn.rollback()
        self.assertTrue(registry.inspect_version(self.conn, self.pid, self.token, active["ref"], active["version"])["effective"])
        self.conn.execute("BEGIN IMMEDIATE")
        self.assertEqual(registry.quarantine_after_restore_in_transaction(self.conn), 2)
        self.conn.commit()
        restored = registry.inspect_version(self.conn, self.pid, self.token, active["ref"], active["version"])
        self.assertEqual(restored["state"], "staged")
        self.assertFalse(restored["active"])
        self.assertIsNone(restored["reviewed_by"])
        self.assertNotEqual(restored["revision"], active["revision"])
        self.assertNotEqual(restored["head_revision"], active["head_revision"])
        self.assertEqual(registry.inspect_version(self.conn, self.pid, self.token, revoked["ref"], revoked["version"])["state"], "revoked")
        self.assertEqual(self.list()["heads"][0]["highest_version"], "1.1.0")
        with self.assertRaisesRegex(registry.CommunityRegistryError, "revision changed"):
            self.activate(active)
        self.assertTrue(self.activate(self.review(restored))["effective"])
        self.assertEqual(registry.list_history(self.conn, self.pid, self.token)[-1]["action"], "staged")

    def test_corrupted_head_and_review_state_do_not_hide_failure(self):
        path, manifest = self.package("pointer")
        active = self.activate(self.review(self.stage(path, manifest)))
        self.conn.execute("UPDATE community_package_heads SET highest_version='0.0.0' WHERE project_id=?", (self.pid,))
        self.conn.commit()
        with self.assertRaisesRegex(registry.CommunityRegistryError, "version floor"):
            self.list()
        self.conn.execute("UPDATE community_package_heads SET highest_version=? WHERE project_id=?", (active["version"], self.pid))
        self.conn.execute("DELETE FROM community_package_heads WHERE project_id=?", (self.pid,))
        self.conn.commit()
        with self.assertRaisesRegex(registry.CommunityRegistryError, "activation history"):
            self.list()
        # Revoked status cannot silently disappear while stale revocation
        # evidence remains in the immutable row (local corruption fixture).
        b = self.stage(path, manifest, self.b)
        registry.revoke_package(self.conn, self.b["id"], self.b["scope_token"], b["ref"], b["version"],
                                expected_digest=b["manifest_digest"], expected_revision=b["revision"], reason="test revocation", approve=True)
        self.conn.execute("UPDATE community_package_versions SET state='staged' WHERE project_id=?", (self.b["id"],))
        self.conn.commit()
        with self.assertRaisesRegex(registry.CommunityRegistryError, "revocation record"):
            self.list(self.b)

    def test_deactivation_restore_pointer_and_historical_digest_integrity(self):
        first_path, first_manifest = self.package("transition-v1")
        first = self.activate(self.review(self.stage(first_path, first_manifest)))
        off = registry.deactivate_package(self.conn, self.pid, self.token, first["ref"], expected_digest=first["manifest_digest"],
                                          expected_head_revision=first["head_revision"], approve=True)
        self.assertFalse(off["effective"])
        self.assertEqual(registry.list_history(self.conn, self.pid, self.token)[0]["action"], "deactivated")

        def corrupt_pointer(version):
            self.conn.execute("""UPDATE community_package_heads SET version_id=(SELECT id FROM community_package_versions
                WHERE project_id=? AND scope_token=? AND ref=? AND version=?) WHERE project_id=? AND scope_token=? AND ref=?""",
                (self.pid, self.token, first["ref"], version, self.pid, self.token, first["ref"]))
            self.conn.commit()
            with self.assertRaisesRegex(registry.CommunityRegistryError, "lifecycle transition"):
                self.list()
            with self.assertRaisesRegex(registry.CommunityRegistryError, "lifecycle transition"):
                registry.inspect_version(self.conn, self.pid, self.token, first["ref"], version)
            self.conn.execute("UPDATE community_package_heads SET version_id=NULL WHERE project_id=? AND scope_token=? AND ref=?",
                              (self.pid, self.token, first["ref"]))
            self.conn.commit()

        # A stale pointer cannot silently re-enable a deactivated package.
        corrupt_pointer(first["version"])
        self.assertTrue(self.activate(off)["effective"])
        second_path, second_manifest = self.package("transition-v2", version="1.1.0")
        second = self.activate(self.review(self.stage(second_path, second_manifest)))
        self.conn.execute("UPDATE community_package_events SET manifest_digest=? WHERE action='activated' AND version=? AND project_id=?",
                          ("f" * 64, first["version"], self.pid))
        self.conn.commit()
        with self.assertRaisesRegex(registry.CommunityRegistryError, "unknown version"):
            self.list()
        self.conn.execute("UPDATE community_package_events SET manifest_digest=? WHERE action='activated' AND version=? AND project_id=?",
                          (first["manifest_digest"], first["version"], self.pid))
        self.conn.commit()
        prior = registry.inspect_version(self.conn, self.pid, self.token, first["ref"], first["version"])
        registry.revoke_package(self.conn, self.pid, self.token, prior["ref"], prior["version"], expected_digest=prior["manifest_digest"],
                                expected_revision=prior["revision"], reason="older version revoked", approve=True)
        self.assertEqual(self.list()["heads"][0]["active_version"], second["version"])
        # Restore has its own durable pointer transition and cannot be undone
        # by a stale head pointer. Only a fresh review + activation can resume.
        self.conn.execute("BEGIN IMMEDIATE")
        self.assertEqual(registry.quarantine_after_restore_in_transaction(self.conn), 2)
        self.conn.commit()
        history = registry.list_history(self.conn, self.pid, self.token)
        self.assertEqual(history[0]["action"], "restore-quarantined")
        self.assertEqual(history[0]["version"], second["version"])
        corrupt_pointer(second["version"])
        restored = registry.inspect_version(self.conn, self.pid, self.token, second["ref"], second["version"])
        self.assertEqual(restored["state"], "staged")
        self.assertFalse(restored["effective"])
        with self.assertRaisesRegex(registry.CommunityRegistryError, "revision changed"):
            self.activate(second)
        again = self.activate(self.review(restored))
        registry.revoke_package(self.conn, self.pid, self.token, again["ref"], again["version"], expected_digest=again["manifest_digest"],
                                expected_revision=again["revision"], reason="active version revoked", approve=True)
        corrupt_pointer(again["version"])
        self.assertIsNone(self.list()["heads"][0]["active_version"])

    def test_partial_marker_or_tables_fail_closed_without_silent_migration(self):
        self.conn.execute("INSERT INTO meta(key,value) VALUES(?, '1')", (registry.MARKER,))
        self.conn.commit()
        with self.assertRaisesRegex(registry.CommunityRegistryError, "marker/table"):
            self.list()
        self.conn.execute("BEGIN IMMEDIATE")
        with self.assertRaisesRegex(registry.CommunityRegistryError, "marker/table"):
            registry.quarantine_after_restore_in_transaction(self.conn)
        self.conn.rollback()
        self.assertIsNone(self.conn.execute("SELECT name FROM sqlite_master WHERE name='community_package_versions'").fetchone())


if __name__ == "__main__":
    unittest.main()
