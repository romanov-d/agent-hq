"""Private archive/restore tests. All data and leases are local synthetic fixtures."""
import hashlib
import importlib.util
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from agenthq import core, mission, run_monitor, selfhost_backup as b


class SelfhostBackupTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.source = self.root / "source.sqlite"
        self.bundle = self.root / "backup"
        self.dest = self.root / "restore"
        self.conn = core.connect(str(self.source))
        self.addCleanup(self.conn.close)
        self.pid = self.conn.execute("INSERT INTO projects(slug,name) VALUES('sample','Sample')").lastrowid
        self.conn.commit()

    def backup(self):
        return b.create_backup(self.source, self.bundle)

    def verify(self):
        return b.inspect_backup(self.bundle)

    def restore(self, **kw):
        return b.restore_backup(self.bundle, self.dest, **kw)

    def assert_private(self, path, mode):
        self.assertEqual(path.stat().st_mode & 0o777, mode)

    def count(self, file, table):
        with closing(sqlite3.connect(file.as_uri()+"?mode=ro", uri=True)) as conn:
            return conn.execute("SELECT COUNT(*) FROM " + table).fetchone()[0]

    def modified_manifest(self, func):
        p = self.bundle / b.MANIFEST
        manifest = json.loads(p.read_text())
        func(manifest)
        p.write_text(json.dumps(manifest), "utf-8")

    def test_committed_wal_included_open_transaction_excluded(self):
        self.assertEqual(self.conn.execute("PRAGMA journal_mode").fetchone()[0], "wal")
        self.conn.execute("INSERT INTO projects(slug,name) VALUES('committed','Committed')")
        self.conn.commit()
        self.assertGreater(Path(str(self.source)+"-wal").stat().st_size, 0)
        self.conn.execute("BEGIN IMMEDIATE")
        self.conn.execute("INSERT INTO projects(slug,name) VALUES('uncommitted','Uncommitted')")
        metadata = self.backup()
        self.assertTrue(self.conn.in_transaction)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0], 3)
        self.conn.rollback()
        self.assertEqual(self.count(self.bundle / b.DATABASE, "projects"), 2)
        self.assertEqual(metadata, self.verify())
        self.assert_private(self.bundle, 0o700)
        self.assert_private(self.bundle / b.DATABASE, 0o600)
        self.assert_private(self.bundle / b.MANIFEST, 0o600)
        result = self.restore()
        self.assertEqual(self.count(self.dest / b.DATABASE, "projects"), 2)
        self.assertEqual(result["schema_version"], core.SCHEMA_VERSION)
        self.assertEqual(result["restore_state"], "operator-review-required")
        self.assertEqual(set(x.name for x in self.dest.iterdir()), {b.DATABASE})
        self.assert_private(self.dest, 0o700)
        self.assert_private(self.dest / b.DATABASE, 0o600)
        self.assertEqual(result["sha256"], hashlib.sha256((self.dest / b.DATABASE).read_bytes()).hexdigest())
        # Restoring never rewrites the original snapshot.
        self.assertEqual(metadata, self.verify())
        self.assertEqual(self.count(self.source, "projects"), 2)

    def test_restore_fences_active_lease_and_runtime_without_fabricating_exit(self):
        mid = mission.create_mission(self.conn, self.pid, "Fixture")["id"]
        tid = mission.add_task(self.conn, mid, "Restore")["id"]
        run = mission.claim_next(self.conn, mid, "fixture", lease_seconds=600)
        mission.checkpoint(self.conn, tid, run["lease_token"], "a"*40, str(self.root / "worktree"))
        observer = run_monitor.Observation(self.conn, run)
        observer.start()
        self.conn.execute("""CREATE TABLE workflow_schedules(id INTEGER PRIMARY KEY, enabled INTEGER NOT NULL)""")
        self.conn.execute("INSERT INTO workflow_schedules VALUES(1,1)")
        self.conn.commit()
        self.backup()
        result = self.restore()
        self.assertEqual(result["interrupted_mission_attempts"], 1)
        self.assertEqual(result["discarded_incomplete_runtime_handles"], 1)
        self.assertEqual(result["disabled_schedules"], 1)
        with closing(core.connect(str(self.dest / b.DATABASE))) as restored:
            task, attempt = restored.execute("SELECT status FROM mission_tasks WHERE id=?", (tid,)).fetchone()[0], restored.execute(
                "SELECT * FROM mission_attempts WHERE id=?", (run["attempt_id"],)).fetchone()
            self.assertEqual(task, "interrupted")
            self.assertEqual(attempt["status"], "interrupted")
            self.assertIsNone(attempt["lease_digest"])
            self.assertIsNone(attempt["lease_expires_at"])
            self.assertEqual(attempt["checkpoint_sha"], "a"*40)
            self.assertEqual(restored.execute("SELECT COUNT(*) FROM mission_runtime").fetchone()[0], 0)
            self.assertEqual(restored.execute("SELECT enabled FROM workflow_schedules").fetchone()[0], 0)
            self.assertFalse(mission.heartbeat(restored, tid, run["lease_token"], lease_seconds=30))
            self.assertIsNone(mission.claim_next(restored, mid, "new-owner"))
        # Original source worker's authority was never touched.
        self.assertTrue(mission.heartbeat(self.conn, tid, run["lease_token"], lease_seconds=600))
        self.assertEqual(self.conn.execute("SELECT enabled FROM workflow_schedules").fetchone()[0], 1)
        self.assertEqual(self.verify()["schema_version"], core.SCHEMA_VERSION)

    def test_restore_quarantines_additional_p2_authority_without_claiming_process_stopped(self):
        from agenthq import notification_outbox as notices, runtime_budget as budget, secret_registry as registry
        from test_secret_registry import MemoryFixture
        scope=self.conn.execute('SELECT scope_token FROM projects WHERE id=?',(self.pid,)).fetchone()[0]
        key=bytes(range(32));spec=notices.build_spec(self.conn,self.pid,scope,
            'http://127.0.0.1:12345/agenthq-test-webhook',['job_finished'],notices.signing_key_digest(key))
        digest=notices.spec_digest(spec);sub=notices.register(self.conn,spec,digest,scope_token=scope,allow_register=True)
        notices.set_enabled(self.conn,self.pid,scope,sub['id'],digest,sub['generation'],True,allow_change=True)
        mem=MemoryFixture();reference=registry.register_reference(self.conn,project_id=self.pid,scope_token=scope,slot='OPENAI_API_KEY',backend=mem,allow_owner=True)
        bs=dict(org_id='local',project_id=self.pid,scope_token=scope,worker_id='fixture-worker')
        budget.bind_project(self.conn,bs)
        request=dict(job_id=1,lease_generation=1,reviewed_digest='a'*64,duration_seconds=120,billing_mode='unknown',estimated_cost_usd_micros=None)
        budget.reserve(self.conn,bs,'fixture-hold',request);budget.mark_started(self.conn,bs,'fixture-hold','a'*64)
        self.backup();self.restore()
        with closing(core.connect(str(self.dest/b.DATABASE))) as restored:
            self.assertEqual(restored.execute('SELECT enabled FROM notification_subscriptions').fetchone()[0],0)
            self.assertEqual(restored.execute('SELECT state FROM secret_references WHERE reference_id=?',(reference,)).fetchone()[0],'revoked')
            record=restored.execute('SELECT state,stopped_at,actual_cost_usd_micros FROM runtime_budget_reservations').fetchone()
            self.assertEqual(tuple(record),('stopping',None,None))
        self.assertEqual(self.conn.execute('SELECT enabled FROM notification_subscriptions').fetchone()[0],1)
        self.assertEqual(self.conn.execute('SELECT state FROM secret_references').fetchone()[0],'active')
        self.assertEqual(self.conn.execute('SELECT state FROM runtime_budget_reservations').fetchone()[0],'started')

    def test_completed_evidence_and_session_history_untouched(self):
        mid = mission.create_mission(self.conn, self.pid, "Completed")["id"]
        checks=[{"argv":["python3","-m","unittest"],"timeout":30}]
        tid = mission.add_task(self.conn, mid, "Verify", checks=checks)["id"]
        run = mission.claim_next(self.conn, mid, "fixture")
        mission.checkpoint(self.conn, tid, run["lease_token"], "a"*40, str(self.root / "checkpoint"))
        obs = run_monitor.Observation(self.conn, run)
        obs.start()
        obs.stopped(0)
        mission.finish_attempt(self.conn, tid, run["lease_token"], "review")
        mission.record_verification(self.conn, tid, run["attempt_id"], "a"*40, True,
                                    [{"argv":checks[0]["argv"],"exit_code":0}])
        self.backup()
        self.restore()
        with closing(core.connect(str(self.dest / b.DATABASE))) as restored:
            self.assertEqual(restored.execute("SELECT status FROM mission_tasks WHERE id=?", (tid,)).fetchone()[0], "verified")
            self.assertEqual(restored.execute("SELECT sha FROM mission_evidence").fetchone()[0], "a"*40)
            self.assertEqual(restored.execute("SELECT exit_code FROM mission_runtime").fetchone()[0], 0)

    def test_no_overwrites_existing_directory_database_or_symlink(self):
        self.bundle.mkdir()
        marker = self.bundle/"untouched"
        marker.write_text("sentinel")
        with self.assertRaises(FileExistsError):
            self.backup()
        self.assertEqual(marker.read_text(), "sentinel")
        self.bundle = self.root/"fresh"
        self.backup()
        self.dest.symlink_to(self.source)
        before = self.source.read_bytes()
        with self.assertRaises(FileExistsError):
            self.restore()
        self.assertEqual(self.source.read_bytes(), before)
        self.assertTrue(self.dest.is_symlink())
        with self.assertRaises(FileExistsError):
            b.restore_backup(self.bundle, self.root)

    def test_refuses_linked_source_or_archive_sidecars_and_relative_paths(self):
        alias = self.root/"alias"
        alias.symlink_to(self.source)
        with self.assertRaises(OSError):
            b.create_backup(alias, self.bundle)
        os.link(self.source, self.root/"hardlink")
        with self.assertRaises(ValueError):
            self.backup()
        (self.root/"hardlink").unlink()
        with self.assertRaises(ValueError):
            b.create_backup("relative.db", self.bundle)
        self.backup()
        (self.bundle / (b.DATABASE+"-wal")).touch()
        with self.assertRaisesRegex(ValueError, "extra files"):
            self.verify()
        with self.assertRaises(ValueError):
            self.restore()
        self.assertFalse(self.dest.exists())

    def test_tampering_and_truncation_detected_before_open_migrate(self):
        self.backup()
        db = self.bundle / b.DATABASE
        data = bytearray(db.read_bytes())
        data[-1] ^= 0x01
        db.write_bytes(data)
        with mock.patch.object(core, "connect", side_effect=AssertionError("must not migrate corrupt bytes")):
            with self.assertRaisesRegex(ValueError, "checksum"):
                self.restore()
        self.assertFalse(self.dest.exists())
        with self.assertRaisesRegex(ValueError, "checksum"):
            self.verify()
        db.write_bytes(data[:-1])
        with self.assertRaisesRegex(ValueError, "size mismatch"):
            self.restore()
        self.assertFalse(self.dest.exists())

    def test_refuses_unknown_schema_and_bad_manifest(self):
        self.backup()
        self.modified_manifest(lambda m: m.update(schema_version="99999"))
        with self.assertRaisesRegex(ValueError, "unsupported"):
            self.restore()
        self.assertFalse(self.dest.exists())
        self.modified_manifest(lambda m: m.update(schema_version="1"))
        with self.assertRaisesRegex(ValueError, "schema differs"):
            self.restore()
        self.modified_manifest(lambda m: m["database"].update(filename="../source.sqlite"))
        with self.assertRaisesRegex(ValueError, "metadata"):
            self.verify()

    def test_old_schema_migrates_copy_not_source_or_archive(self):
        # A current DB with an older accepted base marker provides an additive
        # migration fixture without modifying production migration code.
        self.conn.execute("UPDATE meta SET value='3' WHERE key='schema'")
        self.conn.commit()
        metadata = self.backup()
        self.assertEqual(metadata["schema_version"], "3")
        result = self.restore()
        self.assertEqual(result["source_schema"], "3")
        self.assertEqual(result["schema_version"], core.SCHEMA_VERSION)
        self.assertEqual(self.conn.execute("SELECT value FROM meta WHERE key='schema'").fetchone()[0], "3")
        self.assertEqual(self.verify()["schema_version"], "3")

    def test_unrelated_or_fk_inconsistent_db_rejected_without_partial_bundle(self):
        bad = self.root / "unrelated.db"
        with closing(sqlite3.connect(str(bad))) as conn, conn:
            conn.execute("CREATE TABLE secrets(token TEXT)")
        with self.assertRaisesRegex(ValueError, "Not an Agent HQ"):
            b.create_backup(bad, self.bundle)
        self.assertFalse(self.bundle.exists())
        self.conn.execute("PRAGMA foreign_keys=OFF")
        self.conn.execute("INSERT INTO projects(slug,name,parent_id) VALUES('orphan','Orphan',999)")
        self.conn.commit()
        with self.assertRaisesRegex(ValueError, "reference integrity"):
            self.backup()
        self.assertFalse(self.bundle.exists())

    def test_extension_fencing_transaction_and_failure_cleanup(self):
        self.backup()
        def bad_hook(conn):
            conn.execute("UPDATE projects SET name='wrong'")
            raise ValueError("fixture failed")
        with self.assertRaisesRegex(ValueError, "fixture failed"):
            self.restore(revoke=bad_hook)
        self.assertFalse(self.dest.exists())
        def improperly_commit(conn):
            conn.commit()
        with self.assertRaisesRegex(ValueError, "must not commit"):
            self.restore(revoke=improperly_commit)
        self.assertFalse(self.dest.exists())
        def hook(conn):
            self.assertTrue(conn.in_transaction)
            conn.execute("INSERT INTO meta(key,value) VALUES('fixture_revoke','yes')")
        self.restore(revoke=hook)
        with closing(core.connect(str(self.dest/b.DATABASE))) as conn:
            self.assertEqual(conn.execute("SELECT value FROM meta WHERE key='fixture_revoke'").fetchone()[0], "yes")
        self.assertEqual(self.conn.execute("SELECT name FROM projects").fetchone()[0], "Sample")
        self.assertEqual(self.verify()["schema_version"], core.SCHEMA_VERSION)

    def test_missing_durable_queue_marker_fails_closed(self):
        self.conn.execute("CREATE TABLE durable_jobs(id INTEGER PRIMARY KEY)")
        self.conn.commit()
        self.backup()
        with self.assertRaisesRegex(ValueError, "Durable job"):
            self.restore()
        self.assertFalse(self.dest.exists())

    def test_missing_runtime_approval_marker_fails_closed(self):
        self.conn.execute("CREATE TABLE runtime_manifest_approvals(id INTEGER PRIMARY KEY)")
        self.conn.commit()
        self.backup()
        with self.assertRaisesRegex(ValueError, "Runtime approval"):
            self.restore()
        self.assertFalse(self.dest.exists())

    @unittest.skipUnless(importlib.util.find_spec("agenthq.durable_jobs"), "durable job lane not integrated")
    def test_actual_durable_queue_quarantine_in_restored_copy(self):
        from agenthq import durable_jobs as q
        token = self.conn.execute("SELECT scope_token FROM projects WHERE id=?", (self.pid,)).fetchone()[0]
        mid = mission.create_mission(self.conn, self.pid, "Queue fixture")["id"]
        mission.pin_base(self.conn, mid, "a"*40)
        jobs = []
        for n in range(3):
            tid = mission.add_task(self.conn, mid, "Task " + str(n))["id"]
            spec = q.build_spec(self.conn, self.pid, token, mid, tid)
            digest = q.spec_digest(spec)
            jobs.append((q.submit(self.conn, spec, digest, "fixture"+str(n),
                                  scope_token=token, allow_submit=True), digest))
        lease = q.claim(self.conn, self.pid, token, "fixture", job_id=jobs[1][0]["id"], allow_claim=True)
        uncertain = q.claim(self.conn, self.pid, token, "fixture", job_id=jobs[2][0]["id"], allow_claim=True)
        q.begin_effect(self.conn, jobs[2][0]["id"], self.pid, token, jobs[2][1], "fixture",
                       uncertain["generation"], uncertain["lease_token"], allow_execute=True)
        self.backup()
        result = self.restore()
        self.assertEqual(result["quarantined_durable_jobs"], 3)
        with closing(core.connect(str(self.dest/b.DATABASE))) as restored:
            rows = restored.execute("SELECT state,lease_digest,lease_expires_at,generation FROM durable_jobs ORDER BY id").fetchall()
            self.assertEqual([r[0] for r in rows], ["cancelled", "cancelled", "uncertain"])
            self.assertTrue(all(r[1] is None and r[2] is None for r in rows))
            self.assertGreater(rows[1][3], lease["generation"])
            self.assertGreater(rows[2][3], uncertain["generation"])
            self.assertEqual(restored.execute("SELECT COUNT(*) FROM durable_job_events WHERE kind='restore_quarantined'").fetchone()[0], 3)
        self.assertEqual([r[0] for r in self.conn.execute("SELECT state FROM durable_jobs ORDER BY id")],
                         ["queued", "leased", "dispatched"])

    @unittest.skipUnless(importlib.util.find_spec("agenthq.runtime_manifest"), "runtime manifest lane not integrated")
    def test_actual_manifest_fence_preserves_historic_approval_audit(self):
        from agenthq import runtime_manifest as rm
        rm.migrate(self.conn)
        # Construct only synthetic metadata using the real migrated table; the
        # policy lane independently verifies exact signatures and one-time use.
        values = [("a"*64,"issued",None), ("b"*64,"consumed",2), ("c"*64,"cancelled",None)]
        self.conn.executemany("""INSERT INTO runtime_manifest_approvals
            (nonce,envelope_digest,plan_digest,authority_key_id,worker_key_id,project_id,issued_at,expires_at,
             state,updated_at,changed_by,consumed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [(key,"d"*64,"e"*64,"f"*64,"1"*64,self.pid,1,1000,state,2,"fixture",consumed)
             for key,state,consumed in values])
        self.conn.execute("INSERT INTO runtime_manifest_key_revocations VALUES ('worker', ?, 2, 'fixture')", ("2"*64,))
        self.conn.commit()
        self.backup()
        result = self.restore()
        self.assertEqual(result["quarantined_runtime_approvals"], 2)
        with closing(core.connect(str(self.dest/b.DATABASE))) as restored:
            rows = restored.execute("SELECT state,changed_by,consumed_at FROM runtime_manifest_approvals ORDER BY nonce").fetchall()
            self.assertEqual([r[0] for r in rows], ["revoked", "revoked", "cancelled"])
            self.assertEqual(rows[1][1], "restore-quarantine")
            self.assertEqual(rows[1][2], 2)
            self.assertEqual(restored.execute("SELECT COUNT(*) FROM runtime_manifest_key_revocations").fetchone()[0], 1)
        self.assertEqual([r[0] for r in self.conn.execute("SELECT state FROM runtime_manifest_approvals ORDER BY nonce")],
                         ["issued", "consumed", "cancelled"])

    @unittest.skipUnless(importlib.util.find_spec("agenthq.private_access"), "private access lane not integrated")
    def test_auth_credentials_are_not_in_workspace_archive(self):
        from agenthq import private_access as auth
        # A's explicit owner-only permission contract includes SQLite sidecars.
        for file in (self.source, Path(str(self.source)+"-wal"), Path(str(self.source)+"-shm")):
            if file.exists():
                file.chmod(0o600)
        old_file = self.root/"old-credential"
        old = auth.Access.provision(self.root/"old-auth", self.source, [self.pid], old_file)
        old_credential = json.loads(old_file.read_text())["credential"]
        old_session, _, _ = old.login(old_credential)
        self.backup()
        self.assertEqual(set(x.name for x in self.bundle.iterdir()), {b.MANIFEST,b.DATABASE})
        self.restore()
        new_file = self.root/"new-credential"
        new = auth.Access.provision(self.root/"new-auth", self.dest/b.DATABASE, [self.pid], new_file)
        # New store does not inherit old credentials or sessions. The source
        # store remains bound to the source file for this read-only rehearsal.
        with self.assertRaises(auth.InvalidSession):
            new.projects(old_session)
        with self.assertRaises(auth.InvalidSession):
            new.login(old_credential)
        fresh_session, _, _ = new.login(json.loads(new_file.read_text())["credential"])
        self.assertEqual(len(new.projects(fresh_session)["projects"]), 1)
        self.assertEqual(len(old.projects(old_session)["projects"]), 1)
        self.verify()


if __name__ == "__main__":
    unittest.main()
