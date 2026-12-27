"""Synthetic, offline exact source snapshot and materialization admission tests."""
import hashlib
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import unittest
from unittest import mock
import zipfile

from agenthq import core, project_picker, workspace_snapshot as snapshots
from agenthq.workbench import Conflict


@unittest.skipUnless(shutil.which("git"), "Git required for synthetic snapshot fixture")
class WorkspaceSnapshot(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="agenthq-snapshot-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        self.env = {"PATH": os.defpath, "HOME": str(self.home), "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
                    "GIT_TERMINAL_PROMPT": "0", "GIT_ALLOW_PROTOCOL": ""}
        self.repo = self.root / "source"
        self.repo.mkdir()
        self.git(self.repo, "init", "-q")
        self.git(self.repo, "config", "user.name", "Snapshot fixture")
        self.git(self.repo, "config", "user.email", "snapshot@example.invalid")
        self.git(self.repo, "config", "commit.gpgsign", "false")
        (self.repo / "src").mkdir()
        (self.repo / "src" / "app.py").write_text("def operation():\n    return 'synthetic'\n", encoding="utf-8")
        (self.repo / "src" / "run.sh").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        (self.repo / "src" / "run.sh").chmod(0o755)
        (self.repo / "README.md").write_text("# Synthetic snapshot\n", encoding="utf-8")
        (self.repo / "package-lock.json").write_text('{"lockfileVersion":3}\n', encoding="utf-8")
        (self.repo / ".python-version").write_text("3.12.0\n", encoding="utf-8")
        (self.repo / ".gitignore").write_text("ignored-dir/\n", encoding="utf-8")
        self.commit_all(self.repo, "Initial synthetic source")
        self.initial = self.git(self.repo, "rev-parse", "HEAD").strip()
        self.tree = self.git(self.repo, "rev-parse", "HEAD^{tree}").strip()
        self.db = self.root / "synthetic.db"
        self.conn = core.connect(str(self.db))
        self.addCleanup(self.conn.close)
        selected = project_picker.import_root(self.conn, str(self.repo))
        self.pid, self.token = selected["id"], selected["scope_token"]
        self.archive = self.root / "snapshot.zip"

    def git(self, repo, *argv):
        return subprocess.check_output([shutil.which("git"), "-C", str(repo), *argv], env=self.env,
                                       stderr=subprocess.STDOUT, text=True, timeout=15)

    def commit_all(self, repo, msg):
        self.git(repo, "add", "-A", "--", ".")
        self.git(repo, "commit", "-qm", msg)

    def create(self, sha=None, archive=None, **kw):
        return snapshots.create_snapshot(self.conn, self.pid, self.token, sha or self.initial,
                                         archive or self.archive, **kw)

    def expected(self, manifest):
        return dict(expected_digest=manifest["manifest_digest"], expected_scope_token=self.token,
                    expected_commit_sha=manifest["commit_sha"])

    def assert_no_output(self):
        self.assertFalse(self.archive.exists())
        self.assertEqual(list(self.root.glob(".agenthq-snapshot-*.tmp")), [])

    def modify_zip(self, path, manifest, entries=None, *, extra=False, duplicate=False, symlink=False, compress=False):
        """Construct an isolated malformed ZIP; never extract to outside paths."""
        with zipfile.ZipFile(self.archive, "r") as original, zipfile.ZipFile(path, "w", allowZip64=False) as out:
            info = snapshots._zip_info("manifest.json", 0o600)
            out.writestr(info, snapshots.canonical(manifest))
            for f in manifest["files"]:
                name = "files/" + f["path"]
                raw = entries[name] if entries is not None and name in entries else original.read(name)
                entry = snapshots._zip_info(name, int(f["mode"], 8) & 0o777)
                if symlink and name.endswith("README.md"):
                    entry.external_attr = (stat.S_IFLNK | 0o777) << 16
                if compress and name.endswith("README.md"):
                    entry.compress_type = zipfile.ZIP_DEFLATED
                out.writestr(entry, raw)
            if extra:
                out.writestr(snapshots._zip_info("files/../../escape", 0o644), b"not allowed")
            if duplicate:
                import warnings
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", UserWarning)
                    out.writestr(snapshots._zip_info("manifest.json", 0o600), snapshots.canonical(manifest))

    def test_exact_snapshot_materializes_in_independent_fixture_repository(self):
        declared = "sha256:" + "a" * 64
        manifest = self.create(image_digest=declared)
        self.assertEqual(manifest["schema"], snapshots.SCHEMA)
        self.assertEqual(manifest["tree_oid"], self.tree)
        self.assertEqual(manifest["commit_sha"], self.initial)
        self.assertEqual(manifest["scope_token"], self.token)
        self.assertEqual(manifest["image_digest"], declared)
        self.assertEqual(manifest["image_status"], "declared_not_observed")
        self.assertEqual(manifest["manifest_digest"], snapshots._manifest_digest(manifest))
        self.assertEqual({f["path"] for f in manifest["pin_files"]}, {"package-lock.json", ".python-version"})
        self.assertTrue(manifest["toolchain"]["git"].startswith("git version "))
        self.assertNotIn(str(self.repo), snapshots.canonical(manifest).decode("utf-8"))
        self.assertEqual(snapshots.verify_snapshot(self.archive, **self.expected(manifest)), manifest)
        self.assertEqual(snapshots.verify_for_project(self.conn, self.pid, self.token, self.archive,
                                                      expected_digest=manifest["manifest_digest"], expected_commit_sha=self.initial), manifest)
        # Never checkout source. Build a fresh independent local repository
        # over the materialized tree, then compare its actual Git tree ID.
        target = self.root / "second"
        receipt = snapshots.materialize_snapshot(self.archive, target, **self.expected(manifest))
        self.assertTrue(receipt["source_tree_verified"])
        self.assertTrue(receipt["observed_toolchain_match"])
        self.assertFalse(receipt["environment_reproduced"])
        self.assertFalse(receipt["image_verified"])
        self.assertFalse(receipt["execution_verified"])
        self.assertFalse((target / ".git").exists())
        self.assertEqual((target / "src" / "app.py").read_bytes(), (self.repo / "src" / "app.py").read_bytes())
        self.assertEqual(stat.S_IMODE((target / "src" / "run.sh").stat().st_mode), 0o755)
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o700)
        self.git(target, "init", "-q", "--object-format=" + manifest["object_format"])
        self.git(target, "add", "-A", "--", ".")
        self.assertEqual(self.git(target, "write-tree").strip(), self.tree)
        with self.assertRaises(snapshots.SnapshotError):
            snapshots.materialize_snapshot(self.archive, target, **self.expected(manifest))
        self.assertTrue((target / ".git").exists())
        self.assertEqual(self.git(self.repo, "rev-parse", "HEAD").strip(), self.initial)
        self.assertEqual(self.git(self.repo, "status", "--porcelain"), "")
        # Repeat same input: deterministic manifest and actual ZIP bytes.
        other = self.root / "repeat.zip"
        self.assertEqual(self.create(archive=other, image_digest=declared), manifest)
        self.assertEqual(hashlib.sha256(other.read_bytes()).digest(), hashlib.sha256(self.archive.read_bytes()).digest())

    def test_owned_checkout_guard_hashes_manifest_and_rejects_dirt_identity(self):
        manifest = self.create()
        checkout = self.root / "owned-checkout"
        self.git(self.repo, "worktree", "add", "--detach", str(checkout), self.initial)
        identity = checkout.stat()
        expect = self.expected(manifest)
        kw = dict(expect, expected_root_identity=(identity.st_dev, identity.st_ino))
        checked = snapshots.verify_checkout(checkout, manifest, **kw)
        self.assertTrue(checked["source_tree_verified"])
        self.assertFalse(checked["execution_verified"])
        self.assertEqual(checked["tree_oid"], self.tree)
        with self.assertRaisesRegex(snapshots.SnapshotError, "identity"):
            snapshots.verify_checkout(checkout, manifest, **dict(kw, expected_root_identity=(0, 0)))
        invalid = dict(manifest, files=[dict(f) for f in manifest["files"]])
        for f in invalid["files"]:
            if f["path"] == "README.md":
                f["sha256"] = "0" * 64
        invalid["pin_files"] = snapshots._pins(invalid["files"])
        invalid["manifest_digest"] = snapshots._manifest_digest(invalid)
        with self.assertRaisesRegex(snapshots.SnapshotError, "dirty"):
            snapshots.verify_checkout(checkout, invalid, **dict(kw, expected_digest=invalid["manifest_digest"]))
        tracked = checkout / "README.md"
        original = tracked.read_bytes()
        tracked.write_bytes(b"!" + original[1:])  # Same length, altered hash.
        with self.assertRaisesRegex(snapshots.SnapshotError, "dirty"):
            snapshots.verify_checkout(checkout, manifest, **kw)
        tracked.write_bytes(original)
        (checkout / "extra.txt").write_text("untracked", encoding="utf-8")
        with self.assertRaisesRegex(snapshots.SnapshotError, "untracked"):
            snapshots.verify_checkout(checkout, manifest, **kw)
        (checkout / "extra.txt").unlink()
        self.assertTrue(snapshots.verify_checkout(checkout, manifest, **kw)["source_tree_verified"])
        self.assertEqual(self.git(self.repo, "status", "--porcelain"), "")
        self.git(self.repo, "worktree", "remove", str(checkout))

    def test_producer_rejects_noncommit_and_missing_full_git_object(self):
        blob = self.git(self.repo, "rev-parse", "HEAD:README.md").strip()
        for invalid in (blob, "f" * len(self.initial), "HEAD"):
            with self.subTest(invalid=invalid), self.assertRaises((snapshots.SnapshotError, ValueError)):
                self.create(sha=invalid)
            self.assert_no_output()

    def test_historical_commit_uses_pinned_objects_not_current_worktree(self):
        (self.repo / "src" / "app.py").write_text("# newer source\n", encoding="utf-8")
        self.commit_all(self.repo, "Second synthetic checkpoint")
        self.assertNotEqual(self.git(self.repo, "rev-parse", "HEAD").strip(), self.initial)
        manifest = self.create(sha=self.initial)
        self.assertIsNone(manifest["image_digest"])
        self.assertEqual(manifest["image_status"], "not_declared")
        dest = self.root / "historical"
        snapshots.materialize_snapshot(self.archive, dest, **self.expected(manifest))
        self.assertIn(b"return 'synthetic'", (dest / "src" / "app.py").read_bytes())
        self.assertEqual((self.repo / "src" / "app.py").read_bytes(), b"# newer source\n")

    def test_staged_unstaged_ignored_untracked_and_filter_not_executed(self):
        app = self.repo / "src" / "app.py"
        original = app.read_bytes()
        app.write_bytes(original + b"# dirty\n")
        with self.assertRaisesRegex(snapshots.SnapshotError, "dirty"):
            self.create()
        self.assert_no_output()
        self.git(self.repo, "add", "src/app.py")
        with self.assertRaisesRegex(snapshots.SnapshotError, "index"):
            self.create()
        self.git(self.repo, "reset", "--quiet", "HEAD", "--", "src/app.py")
        app.write_bytes(original)
        untracked = self.repo / "untracked.txt"
        untracked.write_text("never export this", encoding="utf-8")
        with self.assertRaisesRegex(snapshots.SnapshotError, "untracked"):
            self.create()
        untracked.unlink()
        ignored = self.repo / "ignored-dir"
        ignored.mkdir()
        (ignored / "data").write_text("ignored user fixture", encoding="utf-8")
        self.assertEqual(self.git(self.repo, "status", "--porcelain"), "")
        with self.assertRaisesRegex(snapshots.SnapshotError, "untracked"):
            self.create()
        shutil.rmtree(ignored)
        self.assert_no_output()
        # Git metadata-only commands must never invoke a repo-configured
        # clean/smudge program. Set a synthetic clean-filter AFTER committing
        # attributes. It would create a marker if a checkout/status hashed it.
        (self.repo / ".gitattributes").write_text("*.py filter=fixture\n", encoding="utf-8")
        self.commit_all(self.repo, "Attributes fixture")
        self.git(self.repo, "config", "filter.fixture.clean", "touch " + str(self.root / "filter-was-called") + "; cat")
        app.write_bytes(original + b"# changed after configured filter\n")
        with self.assertRaisesRegex(snapshots.SnapshotError, "dirty"):
            self.create()
        self.assertFalse((self.root / "filter-was-called").exists())
        app.write_bytes(original)
        current = self.git(self.repo, "rev-parse", "HEAD").strip()
        self.create(sha=current)
        self.assertFalse((self.root / "filter-was-called").exists())

    def test_tracked_secret_name_content_symlink_submodule(self):
        # Reject committed sensitive names before contents are exported.
        secret = self.repo / ".env"
        secret.write_text("synthetic secret placeholder", encoding="utf-8")
        self.commit_all(self.repo, "Sensitive path fixture")
        with self.assertRaisesRegex(snapshots.SnapshotError, "Sensitive"):
            self.create()
        secret.unlink()
        self.commit_all(self.repo, "Remove sensitive path")
        secret_bytes = self.repo / "example.txt"
        secret_bytes.write_text("credential pattern for denial only: " + "ghp_" + "A" * 36 + "\n", encoding="utf-8")
        self.commit_all(self.repo, "Sensitive pattern fixture")
        current = self.git(self.repo, "rev-parse", "HEAD").strip()
        with self.assertRaisesRegex(snapshots.SnapshotError, "credential"):
            self.create(sha=current)
        secret_bytes.unlink()
        self.commit_all(self.repo, "Remove pattern")
        link = self.repo / "link"
        link.symlink_to(self.root / "host-private-no-read")
        self.commit_all(self.repo, "Symlink fixture")
        with self.assertRaisesRegex(snapshots.SnapshotError, "submodule or nonregular"):
            self.create()
        link.unlink()
        self.commit_all(self.repo, "Remove symlink")
        # A Gitlink object is enough to test submodule fail-closed; do not
        # create/fetch an uncontrolled submodule or .gitmodules endpoint.
        self.git(self.repo, "update-index", "--add", "--cacheinfo", "160000," + self.initial + ",submodule")
        self.git(self.repo, "commit", "-qm", "Gitlink fixture")
        with self.assertRaisesRegex(snapshots.SnapshotError, "submodule or nonregular"):
            self.create()
        self.assert_no_output()

    def test_corrupt_wrong_scope_commit_and_digest_fail_before_materializing(self):
        manifest = self.create()
        expect = self.expected(manifest)
        for change in ({"expected_scope_token": "b" * 32}, {"expected_commit_sha": "b" * len(self.initial)}, {"expected_digest": "b" * 64}):
            with self.subTest(change=change), self.assertRaises(snapshots.SnapshotError):
                snapshots.verify_snapshot(self.archive, **dict(expect, **change))
        for kind in ("corrupt", "trailing", "traversal", "duplicate", "symlink", "compressed"):
            with self.subTest(kind=kind):
                candidate = self.root / (kind + ".zip")
                if kind in ("corrupt", "trailing"):
                    body = self.archive.read_bytes()
                    if kind == "corrupt":
                        marker = body.index(b"# Synthetic snapshot\n")
                        body = body[:marker] + b"!" + body[marker + 1:]
                    else:
                        body += b"unexpected trailing bytes"
                    candidate.write_bytes(body)
                else:
                    self.modify_zip(candidate, manifest, extra=kind == "traversal", duplicate=kind == "duplicate",
                                    symlink=kind == "symlink", compress=kind == "compressed")
                dest = self.root / (kind + "-out")
                with self.assertRaises(snapshots.SnapshotError):
                    snapshots.materialize_snapshot(candidate, dest, **expect)
                self.assertFalse(dest.exists())
        # A correctly rehashed manifest is still not the reviewed manifest;
        # even by choosing its new hash, dry validation rejects wrong Git tree.
        edited = dict(manifest, tree_oid="b" * len(self.tree))
        edited["manifest_digest"] = snapshots._manifest_digest(edited)
        forged = self.root / "forged.zip"
        self.modify_zip(forged, edited)
        with self.assertRaises(snapshots.SnapshotError):
            snapshots.verify_snapshot(forged, **expect)
        with self.assertRaisesRegex(snapshots.SnapshotError, "tree digest"):
            snapshots.verify_snapshot(forged, **dict(expect, expected_digest=edited["manifest_digest"]))
        self.assertFalse((self.root / "escape").exists())

    def test_stale_registration_id_reuse_and_read_only_verification(self):
        manifest = self.create()
        self.conn.execute("DELETE FROM projects WHERE id=?", (self.pid,))
        self.conn.commit()
        replacement = project_picker.import_root(self.conn, str(self.repo))
        # SQLite reuses the deleted highest numeric ID here; the immutable
        # registration token must still fence the stale artifact.
        self.assertEqual(replacement["id"], self.pid)
        self.assertNotEqual(replacement["scope_token"], self.token)
        with self.assertRaises(Conflict):
            snapshots.verify_for_project(self.conn, self.pid, self.token, self.archive,
                                         expected_digest=manifest["manifest_digest"], expected_commit_sha=self.initial)
        with self.assertRaises((Conflict, snapshots.SnapshotError)):
            self.create(archive=self.root / "stale.zip")
        self.assertFalse((self.root / "stale.zip").exists())
        with self.assertRaises(snapshots.SnapshotError):
            snapshots.verify_for_project(self.conn, replacement["id"], replacement["scope_token"], self.archive,
                                         expected_digest=manifest["manifest_digest"], expected_commit_sha=self.initial)
        # Immutable artifact alone isn't a current authorization; remote
        # verification requires caller's separately trusted scope and digest.
        self.assertEqual(snapshots.verify_snapshot(self.archive, **self.expected(manifest)), manifest)

    def test_rebind_during_creation_is_fenced_before_publication(self):
        original_clean = snapshots._clean
        calls = []
        alternate = self.root / "new-registration"
        alternate.mkdir()
        self.git(alternate, "init", "-q")

        def changed(*args, **kwargs):
            value = original_clean(*args, **kwargs)
            calls.append(value)
            if len(calls) == 2:
                self.conn.execute("UPDATE projects SET path=? WHERE id=?", (str(alternate), self.pid))
                self.conn.commit()
            return value

        with mock.patch.object(snapshots, "_clean", side_effect=changed), self.assertRaises(Conflict):
            self.create()
        self.assertEqual(len(calls), 2)
        self.assert_no_output()
        self.assertNotEqual(self.conn.execute("SELECT scope_token FROM projects WHERE id=?", (self.pid,)).fetchone()[0], self.token)

    def test_materialization_concurrent_unexpected_entry_no_receipt_or_unrelated_delete(self):
        manifest = self.create()
        target = self.root / "fresh"
        unrelated = self.root / "unrelated"
        unrelated.write_bytes(b"outside marker")
        original = snapshots._directory_entries

        def inject(fd, paths):
            # Simulate another same-UID process racing in the private new
            # root. The layout check must fail, and cleanup must not follow
            # or remove an unrelated link or its target.
            os.symlink(unrelated, "unexpected-link", dir_fd=fd)
            return original(fd, paths)

        with mock.patch.object(snapshots, "_directory_entries", side_effect=inject), self.assertRaises(snapshots.SnapshotError):
            snapshots.materialize_snapshot(self.archive, target, **self.expected(manifest))
        self.assertEqual(unrelated.read_bytes(), b"outside marker")
        self.assertTrue((target / "unexpected-link").is_symlink())
        self.assertEqual({p.name for p in target.iterdir()}, {"unexpected-link"})

    def test_bounded_file_archive_and_sha256_git_tree(self):
        with mock.patch.object(snapshots, "MAX_FILES", 3), self.assertRaises(snapshots.SnapshotError):
            self.create()
        with mock.patch.object(snapshots, "MAX_FILE_BYTES", 8), self.assertRaises(snapshots.SnapshotError):
            self.create()
        with mock.patch.object(snapshots, "MAX_TREE_BYTES", 12), self.assertRaises(snapshots.SnapshotError):
            self.create()
        self.assert_no_output()
        manifest = self.create()
        with mock.patch.object(snapshots, "MAX_ARCHIVE_BYTES", 22), self.assertRaises(snapshots.SnapshotError):
            snapshots.verify_snapshot(self.archive, **self.expected(manifest))
        # Git SHA-256 support is optional on older installations. On a
        # supporting Git, verify actual alternate tree format, not a mock.
        repo256 = self.root / "sha256-source"
        repo256.mkdir()
        try:
            self.git(repo256, "init", "-q", "--object-format=sha256")
        except subprocess.CalledProcessError:
            return
        self.git(repo256, "config", "user.name", "SHA256 fixture")
        self.git(repo256, "config", "user.email", "snapshot@example.invalid")
        (repo256 / "empty.txt").write_bytes(b"")
        self.commit_all(repo256, "SHA256 repository")
        selected = project_picker.import_root(self.conn, str(repo256))
        sha = self.git(repo256, "rev-parse", "HEAD").strip()
        other = self.root / "sha256.zip"
        man = snapshots.create_snapshot(self.conn, selected["id"], selected["scope_token"], sha, other)
        self.assertEqual(man["object_format"], "sha256")
        self.assertEqual(man["tree_oid"], self.git(repo256, "rev-parse", "HEAD^{tree}").strip())
        out = self.root / "sha256-destination"
        r = snapshots.materialize_snapshot(other, out, expected_digest=man["manifest_digest"],
                                           expected_scope_token=selected["scope_token"], expected_commit_sha=sha)
        self.assertTrue(r["source_tree_verified"])
        self.assertEqual((out / "empty.txt").read_bytes(), b"")

    def test_unsafe_paths_atomic_no_overwrite_and_invalid_image(self):
        for paths in (["../escape"], ["a/../b"], [".git/config"], [".env.production"], ["A/x", "a/y"], ["foo", "foo/bar"],
                      ["x\\y"], ["foo/CON.txt"], ["e\u0301.txt"], ["ghp_" + "Z" * 36 + ".txt"]):
            with self.subTest(paths=paths), self.assertRaises(snapshots.SnapshotError):
                snapshots._path_set(paths)
        with self.assertRaisesRegex(snapshots.SnapshotError, "Image pin"):
            self.create(image_digest="docker:latest")
        with self.assertRaisesRegex(snapshots.SnapshotError, "outside"):
            self.create(archive=self.repo / "output.zip")
        self.archive.write_bytes(b"existing file must remain")
        with self.assertRaisesRegex(snapshots.SnapshotError, "already exists"):
            self.create()
        self.assertEqual(self.archive.read_bytes(), b"existing file must remain")
        self.archive.unlink()
        manifest = self.create()
        outside = self.root / "not-target"
        outside.mkdir()
        linked = self.root / "link-output"
        linked.symlink_to(outside, target_is_directory=True)
        with self.assertRaises(snapshots.SnapshotError):
            snapshots.materialize_snapshot(self.archive, linked / "tree", **self.expected(manifest))
        self.assertFalse((outside / "tree").exists())
        linked_archive = self.root / "link.zip"
        linked_archive.symlink_to(self.archive)
        with self.assertRaises(snapshots.SnapshotError):
            snapshots.verify_snapshot(linked_archive, **self.expected(manifest))
        hard = self.root / "hard.zip"
        os.link(self.archive, hard)
        with self.assertRaises(snapshots.SnapshotError):
            snapshots.verify_snapshot(hard, **self.expected(manifest))
        hard.unlink()
        self.assertEqual(snapshots.verify_snapshot(self.archive, **self.expected(manifest)), manifest)


if __name__ == "__main__":
    unittest.main()
