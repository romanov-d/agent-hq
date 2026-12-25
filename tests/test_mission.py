"""Public persistence contract only. No shell, network, real repositories, or paid agents."""
import concurrent.futures
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest import mock

from agenthq import core, mission as m

CHECKS = [{"argv": ["python3", "-m", "unittest"], "timeout": 30},
          {"argv": ["python3", "lint.py"], "timeout": 10}]
SHA = "a" * 40


def result(check, code=0, **extra):
    return dict(argv=check["argv"], exit_code=code, **extra)


class MissionTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = str(Path(self.temp.name) / "hq.sqlite")
        self.conn = core.connect(self.path)
        self.addCleanup(self.conn.close)
        self.project = self.conn.execute("INSERT INTO projects(slug,name) VALUES('sample','Sample')").lastrowid
        self.conn.commit()
        self.mid = m.create_mission(self.conn, self.project, "Local acceptance")["id"]

    def add(self, **kw):
        kw.setdefault("checks", CHECKS)
        return m.add_task(self.conn, self.mid, "Implement", **kw)["id"]

    def claim(self, **kw):
        return m.claim_next(self.conn, self.mid, "worker", **kw)

    def review(self, tid):
        run = self.claim()
        self.assertEqual(tid, run["id"])
        m.checkpoint(self.conn, tid, run["lease_token"], SHA, "/tmp/synthetic-checkpoint",
                     summary="Synthetic local test", session_id="s1")
        m.finish_attempt(self.conn, tid, run["lease_token"], "review")
        return run

    def test_base_race_pins_one_sha_for_all_runs(self):
        gate = threading.Barrier(8)
        hashes = ["%040x" % (i+1) for i in range(8)]
        def pin(sha):
            c = core.connect(self.path)
            try:
                gate.wait(5)
                return m.pin_base(c, self.mid, sha)
            finally:
                c.close()
        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            pinned = set(pool.map(pin, hashes))
        self.assertEqual(len(pinned), 1)
        sha = pinned.pop()
        self.assertIn(sha, hashes)
        self.assertEqual(m.pin_base(self.conn, self.mid, SHA), sha)
        self.assertEqual(m.get_mission(self.conn, self.mid)["base_sha"], sha)
        events = [e for e in m.snapshot(self.conn, self.mid)["events"] if e["kind"] == "base_pinned"]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["metadata"], {"sha": sha})
        with self.assertRaises(ValueError):
            m.pin_base(self.conn, self.mid, "bad")

    def test_ids_not_recycled_after_project_removed(self):
        first = self.add()
        old = self.claim()
        # Simulate explicit offline deletion of the mission itself before legacy
        # project removal. No public project action deletes mission history.
        self.conn.execute("DELETE FROM missions WHERE id=?", (self.mid,))
        self.conn.commit()
        core.forget_project(self.conn, self.project)
        new_project = self.conn.execute("INSERT INTO projects(slug,name) VALUES('sample2','Sample 2')").lastrowid
        self.conn.commit()
        new_mid = m.create_mission(self.conn, new_project, "Fresh project")["id"]
        new_tid = m.add_task(self.conn, new_mid, "Fresh task")["id"]
        new_attempt = m.claim_next(self.conn, new_mid, "new")
        # Worktree names carry these IDs. Never recycle them, even after archival
        # records were explicitly removed using legacy project removal.
        self.assertGreater(new_mid, self.mid)
        self.assertGreater(new_tid, first)
        self.assertGreater(new_attempt["attempt_id"], old["attempt_id"])

    def test_mission_history_cannot_be_forgotten_or_rebound(self):
        tid = self.add()
        old = self.review(tid)
        m.record_verification(self.conn, tid, old["attempt_id"], SHA, True,
                              [result(c) for c in CHECKS])
        expected = m.snapshot(self.conn, self.mid)
        with self.assertRaisesRegex(ValueError, "Archive"):
            core.forget_project(self.conn, self.project)
        with self.assertRaisesRegex(ValueError, "new project"):
            core.set_project(self.conn, self.project, name="unintended", path="/tmp/different-repo")
        self.assertEqual(self.conn.execute("SELECT name FROM projects WHERE id=?", (self.project,)).fetchone()[0],
                         "Sample")
        self.assertFalse(self.conn.in_transaction)
        self.assertEqual(m.snapshot(self.conn, self.mid), expected)
        self.assertFalse(self.conn.execute("SELECT * FROM ignored").fetchall())
        core.set_project(self.conn, self.project, status="archive")
        self.assertEqual(m.snapshot(self.conn, self.mid), expected)
        self.assertEqual(core.resolve_project(self.conn, self.project)["status"], "archive")

    def test_mission_creation_serialized_with_forgetting_project(self):
        project = self.conn.execute("INSERT INTO projects(slug,name) VALUES('race','Race')").lastrowid
        self.conn.commit()
        gate = threading.Barrier(2)
        def race(create):
            c = core.connect(self.path)
            try:
                gate.wait(5)
                if create:
                    m.create_mission(c, project, "New")
                else:
                    core.forget_project(c, project)
                return True
            except ValueError:
                return False
            finally:
                c.close()
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            created, forgotten = list(pool.map(race, (True, False)))
        self.assertNotEqual(created, forgotten)
        self.assertEqual(bool(m.list_missions(self.conn, project)), created)
        self.assertEqual(bool(self.conn.execute("SELECT id FROM projects WHERE id=?", (project,)).fetchone()),
                         created)

    def test_mission_creation_serialized_with_repository_rebind(self):
        project = self.conn.execute("INSERT INTO projects(slug,name,path) VALUES('race','Race','/tmp/old')").lastrowid
        self.conn.commit()
        gate = threading.Barrier(2)
        def race(create):
            c = core.connect(self.path)
            try:
                gate.wait(5)
                if create:
                    m.create_mission(c, project, "New")
                else:
                    core.set_project(c, project, path="/tmp/new")
                return True
            except ValueError:
                return False
            finally:
                c.close()
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            created, moved = list(pool.map(race, (True, False)))
        self.assertTrue(created)
        self.assertEqual(core.resolve_project(self.conn, project)["path"], "/tmp/new" if moved else "/tmp/old")
        with self.assertRaises(ValueError):
            core.set_project(self.conn, project, path="/tmp/third")

    def test_dependency_waits_for_verified_proof_not_worker_or_legacy_done(self):
        first = self.add(priority=3)
        second = self.add(priority=0, depends_on=[first, first])
        self.conn.execute("INSERT INTO tasks(project_id,title,status) VALUES(?,'legacy','done')", (self.project,))
        self.conn.commit()
        attempt = self.review(first)
        self.assertIsNone(self.claim())
        m.record_verification(self.conn, first, attempt["attempt_id"], SHA, True, [result(x) for x in CHECKS])
        self.assertEqual(self.claim()["id"], second)
        self.assertEqual(m.get_task(self.conn, second)["depends_on"], [first])
        self.assertEqual(m.get_mission(self.conn, self.mid)["verified_count"], 1)

    def test_claim_race_has_one_owner_and_one_event(self):
        tid = self.add()
        gate = threading.Barrier(8)
        def race(i):
            c = core.connect(self.path)
            try:
                gate.wait(5)
                return m.claim_next(c, self.mid, "worker-%s" % i)
            finally:
                c.close()
        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            wins = [r for r in pool.map(race, range(8)) if r]
        self.assertEqual(len(wins), 1)
        self.assertEqual(wins[0]["id"], tid)
        snap = m.snapshot(self.conn, self.mid)
        self.assertEqual([e["kind"] for e in snap["events"]].count("claimed"), 1)
        self.assertEqual(len(snap["attempts"]), 1)

    def test_expiry_retry_is_explicit_and_old_worker_fenced(self):
        tid = self.add()
        with mock.patch.object(m.time, "time", return_value=1000):
            old = self.claim(lease_seconds=10)
        with mock.patch.object(m.time, "time", return_value=1008):
            m.checkpoint(self.conn, tid, old["lease_token"], SHA, "/tmp/checkpoint", session_id="session")
            self.assertTrue(m.heartbeat(self.conn, tid, old["lease_token"], lease_seconds=12))
            self.assertEqual(m.expire_leases(self.conn), 0)
        with mock.patch.object(m.time, "time", return_value=1020):
            self.assertFalse(m.heartbeat(self.conn, tid, old["lease_token"]))
            with self.assertRaises(ValueError):
                m.finish_attempt(self.conn, tid, old["lease_token"], "review")
            snap = m.snapshot(self.conn, self.mid)
            self.assertEqual(snap["tasks"][0]["status"], "running")
            self.assertTrue(snap["tasks"][0]["lease_expired"])
            self.assertTrue(snap["attempts"][0]["lease_expired"])
            self.assertEqual(len([e for e in snap["events"] if e["kind"] == "lease_expired"]), 0)
            self.assertIsNone(self.claim())  # implicit sweep, never implicit retry
            self.assertEqual(m.get_task(self.conn, tid)["status"], "interrupted")
            self.assertEqual(m.expire_leases(self.conn, self.mid), 0)
            self.assertIsNone(self.claim())
            m.requeue(self.conn, tid)
            new = self.claim()
            self.assertNotEqual(old["lease_token"], new["lease_token"])
            self.assertFalse(m.heartbeat(self.conn, tid, old["lease_token"]))
            self.assertEqual(new["previous_checkpoint"], {
                "attempt_id": old["attempt_id"], "sha": SHA, "worktree": "/tmp/checkpoint",
                "session_id": "session", "summary": ""})
            with self.assertRaises(ValueError):
                m.checkpoint(self.conn, tid, old["lease_token"], "b"*40, "/tmp/stale")
            self.assertEqual(m.get_attempt(self.conn, new["attempt_id"])["checkpoint_sha"], "")

    def test_requeue_actually_expired_running_task_is_atomic(self):
        tid = self.add()
        with mock.patch.object(m.time, "time", return_value=2000):
            old = self.claim(lease_seconds=10)
            other = self.add()
            another = self.claim(lease_seconds=10)
            self.assertEqual(another["id"], other)
            self.assertFalse(m.get_task(self.conn, tid)["lease_expired"])
            with self.assertRaises(ValueError):
                m.requeue(self.conn, tid)
        with mock.patch.object(m.time, "time", return_value=2010):
            self.assertEqual(m.requeue(self.conn, tid)["status"], "queued")
            self.assertEqual(m.get_attempt(self.conn, old["attempt_id"])["status"], "interrupted")
            self.assertFalse(m.get_task(self.conn, tid)["lease_expired"])
            events = m.snapshot(self.conn, self.mid)["events"]
            self.assertEqual([e["kind"] for e in events][-2:], ["lease_expired", "requeued"])
            self.assertEqual(m.get_task(self.conn, other)["status"], "running")
            self.assertTrue(m.get_task(self.conn, other)["lease_expired"])
            self.assertEqual(m.expire_leases(self.conn, self.mid), 1)
            self.assertFalse(m.get_attempt(self.conn, another["attempt_id"])["lease_expired"])
            self.assertFalse(m.heartbeat(self.conn, tid, old["lease_token"]))

    def test_claim_sweeps_only_selected_mission_and_bypasses_interrupted(self):
        tid = self.add()
        next_tid = self.add()
        other_mid = m.create_mission(self.conn, self.project, "Independent")["id"]
        other_tid = m.add_task(self.conn, other_mid, "Other task")["id"]
        with mock.patch.object(m.time, "time", return_value=3000):
            self.claim(lease_seconds=10)
            m.claim_next(self.conn, other_mid, "other", lease_seconds=10)
        with mock.patch.object(m.time, "time", return_value=3010):
            self.assertEqual(self.claim()["id"], next_tid)
            self.assertEqual(m.get_task(self.conn, tid)["status"], "interrupted")
            self.assertEqual(m.get_task(self.conn, other_tid)["status"], "running")
            self.assertEqual(m.expire_leases(self.conn, other_mid), 1)
            self.assertIsNone(self.claim())

    def test_expired_last_attempt_preserved_without_auto_retry(self):
        tid = self.add(max_attempts=1)
        with mock.patch.object(m.time, "time", return_value=4000):
            self.claim(lease_seconds=10)
        with mock.patch.object(m.time, "time", return_value=4010):
            with self.assertRaisesRegex(ValueError, "limit"):
                m.requeue(self.conn, tid)
            self.assertIsNone(self.claim())
            self.assertEqual(m.get_task(self.conn, tid)["status"], "interrupted")
            with self.assertRaisesRegex(ValueError, "limit"):
                m.requeue(self.conn, tid)

    def test_attempt_limit_priority_and_restart(self):
        self.add(priority=1)
        tid = self.add(priority=0, max_attempts=2)
        first = self.claim()
        self.assertEqual(first["id"], tid)
        m.finish_attempt(self.conn, tid, first["lease_token"], "blocked")
        reopened = core.connect(self.path)
        self.addCleanup(reopened.close)
        m.requeue(reopened, tid)
        second = m.claim_next(reopened, self.mid, "other")
        self.assertEqual(second["attempt_count"], 2)
        m.finish_attempt(reopened, tid, second["lease_token"], "failed")
        with self.assertRaisesRegex(ValueError, "limit"):
            m.requeue(reopened, tid)
        self.assertEqual(m.get_task(self.conn, tid)["status"], "failed")

    def test_invalid_or_cross_mission_dependency_rolls_back(self):
        first = self.add()
        other = m.create_mission(self.conn, self.project, "Other")["id"]
        for deps in ([first], [23], [True], [0]):
            with self.assertRaises(ValueError):
                m.add_task(self.conn, other, "invalid", depends_on=deps)
        self.assertEqual(m.snapshot(self.conn, other)["tasks"], [])
        self.assertEqual(len(m.snapshot(self.conn, other)["events"]), 1)
        self.assertEqual(len(m.list_missions(self.conn, self.project)), 2)
        self.assertEqual(m.list_missions(self.conn, self.project + 1), [])

    def test_cannot_mark_verified_directly_review_without_checkpoint_or_requeue_live(self):
        tid = self.add()
        r = self.claim()
        for status in ("review", "verified", "done"):
            with self.assertRaises(ValueError):
                m.finish_attempt(self.conn, tid, r["lease_token"], status)
        with self.assertRaises(ValueError):
            m.requeue(self.conn, tid)
        for sha, path in (("bad", "/tmp/a"), (SHA, "relative")):
            with self.assertRaises(ValueError):
                m.checkpoint(self.conn, tid, r["lease_token"], sha, path)
        self.assertEqual(m.get_task(self.conn, tid)["status"], "running")

    def test_verification_rejects_mismatches_without_mutation(self):
        tid = self.add()
        r = self.review(tid)
        aid = r["attempt_id"]
        full = [result(c) for c in CHECKS]
        for old_id, wrong_sha, passed, rows in (
            (aid+1, SHA, True, full), (aid, "b"*40, True, full), (aid, SHA, True, []),
            (aid, SHA, True, full[:1]), (aid, SHA, True, full[::-1]), (aid, SHA, False, full),
            (aid, SHA, True, [result(CHECKS[0], 1), full[1]]),
            (aid, SHA, True, [result(CHECKS[0], None), full[1]]),
            (aid, SHA, True, [result(CHECKS[0], False), full[1]]),
            (aid, SHA, True, [result(CHECKS[0], 0, timed_out=True), full[1]]),
            (aid, SHA, True, [result(CHECKS[0], 0, output_truncated=True), full[1]]),
            (aid, SHA, True, [dict(argv=CHECKS[0]["argv"]), full[1]])):
            with self.subTest(aid=old_id, sha=wrong_sha, rows=rows):
                with self.assertRaises(ValueError):
                    m.record_verification(self.conn, tid, old_id, wrong_sha, passed, rows)
        self.assertEqual(m.get_task(self.conn, tid)["status"], "review")
        self.assertFalse(m.snapshot(self.conn, self.mid)["evidence"])

    def test_agent_cost_never_discovers_transcripts_implicitly(self):
        with mock.patch.dict(core.os.environ, {"AGENTHQ_TRANSCRIPTS": ""}):
            with mock.patch.object(core.glob, "glob", side_effect=AssertionError("unexpected scan")):
                self.assertEqual(core.agent_cost(self.conn)["calls"], 0)

    def test_new_sessions_default_to_current_provider(self):
        self.conn.execute("INSERT INTO sessions(session_id,cwd) VALUES('sample','/tmp/sample')")
        self.conn.commit()
        self.assertEqual(self.conn.execute("SELECT provider FROM sessions WHERE session_id='sample'").fetchone()[0],
                         "codex")

    def test_no_checks_never_produces_verified(self):
        tid = self.add(checks=[])
        r = self.review(tid)
        with self.assertRaises(ValueError):
            m.record_verification(self.conn, tid, r["attempt_id"], SHA, True, [])
        self.assertEqual(m.get_mission(self.conn, self.mid)["verified_count"], 0)

    def test_failed_proof_preserved_after_retry_and_new_proof(self):
        tid = self.add()
        r = self.review(tid)
        first = result(CHECKS[0], 0, output_truncated=True, passed=False)
        m.record_verification(self.conn, tid, r["attempt_id"], SHA, False, [first])
        m.requeue(self.conn, tid)
        new = self.review(tid)
        with self.assertRaises(ValueError):
            m.record_verification(self.conn, tid, r["attempt_id"], SHA, True, [result(c) for c in CHECKS])
        m.record_verification(self.conn, tid, new["attempt_id"], SHA, True, [result(c) for c in CHECKS])
        with self.assertRaises(ValueError):
            m.record_verification(self.conn, tid, new["attempt_id"], SHA, True, [result(c) for c in CHECKS])
        s = m.snapshot(self.conn, self.mid)
        self.assertEqual([e["passed"] for e in s["evidence"]], [False, True])
        self.assertEqual(s["missions"][0]["status"], "verified")
        self.assertEqual(s["missions"][0]["verified_count"], 1)

    def test_snapshot_filters_consistent_and_redacts_raw_data_and_capabilities(self):
        marker = "sensitive-test-string"
        tid = self.add(body=marker)
        r = self.review(tid)
        rows = [result(c, stderr=marker, stdout=marker) for c in CHECKS]
        m.record_verification(self.conn, tid, r["attempt_id"], SHA, True, rows)
        other = m.create_mission(self.conn, self.project, "Other")["id"]
        self.assertFalse(m.snapshot(self.conn, other)["attempts"])
        public = json.dumps(m.snapshot(self.conn))
        self.assertNotIn(r["lease_token"], public)
        self.assertNotIn(marker, public)
        self.assertNotIn("lease_digest", public)
        self.assertEqual(m.get_task(self.conn, tid)["body"], marker)
        with self.assertRaises(ValueError):
            m.snapshot(self.conn, 10**8)
        self.assertFalse(self.conn.in_transaction)


class MigrationTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = str(Path(self.temp.name) / "v2.sqlite")

    def v2(self):
        conn = sqlite3.connect(self.path)
        with conn:
            conn.executescript(Path(core.SCHEMA).read_text().split("-- Mission proof")[0])
            conn.execute("INSERT INTO meta VALUES('schema','2')")
            conn.execute("INSERT INTO projects(slug,name) VALUES('p','project')")
            conn.execute("INSERT INTO tasks(project_id,title,status) VALUES(1,'old','done')")
            conn.execute("INSERT INTO sessions(project_id,session_id,provider) VALUES(1,'legacy','previous-provider')")
            conn.execute("INSERT INTO codex_turn_events VALUES('s','t','u',1,'edit')")
        conn.close()

    def test_v2_history_is_preserved_and_bootstrap_idempotent(self):
        self.v2()
        for _ in range(2):
            c = core.connect(self.path)
            try:
                self.assertEqual(c.execute("SELECT value FROM meta WHERE key='schema'").fetchone()[0], core.SCHEMA_VERSION)
                self.assertEqual(c.execute("SELECT status FROM tasks").fetchone()[0], "done")
                self.assertEqual(c.execute("SELECT provider FROM sessions").fetchone()[0], "previous-provider")
                self.assertEqual(c.execute("SELECT tool_kind FROM codex_turn_events").fetchone()[0], "edit")
                self.assertEqual(m.snapshot(c)["tasks"], [])
                self.assertFalse(c.execute("PRAGMA foreign_key_check").fetchall())
            finally:
                c.close()

    def test_v3_attempts_survive_runtime_migration_without_fabricated_pings(self):
        c = core.connect(self.path)
        try:
            project = core.register(c, self.temp.name)
            mid = m.create_mission(c, project["id"], "Migration")["id"]
            m.add_task(c, mid, "Queued")
            job = m.claim_next(c, mid, "Manual")
            c.execute("DROP TABLE mission_runtime")
            c.execute("UPDATE meta SET value='3' WHERE key='schema'")
            c.commit()
        finally:
            c.close()
        c = core.connect(self.path)
        try:
            attempt, = m.snapshot(c, mid)["attempts"]
            self.assertEqual(attempt["id"], job["attempt_id"])
            self.assertEqual(attempt["status"], "running")
            self.assertEqual(attempt["runtime"]["health"], "unobserved")
            self.assertFalse(c.execute("PRAGMA foreign_key_check").fetchall())
        finally:
            c.close()

    def test_incomplete_migration_is_atomic(self):
        self.v2()
        bad = Path(self.temp.name) / "fail.sql"
        bad.write_text(Path(core.SCHEMA).read_text() + "\nINVALID SYNTAX;\n")
        with mock.patch.object(core, "SCHEMA", str(bad)), self.assertRaises(sqlite3.DatabaseError):
            core.connect(self.path)
        with context_connection(self.path) as c:
            self.assertEqual(c.execute("SELECT value FROM meta WHERE key='schema'").fetchone()[0], "2")
            self.assertFalse(c.execute("SELECT name FROM sqlite_master WHERE name='missions'").fetchone())
            self.assertEqual(c.execute("SELECT title FROM tasks").fetchone()[0], "old")

    def test_newer_unknown_schema_not_downgraded(self):
        self.v2()
        with context_connection(self.path) as c:
            c.execute("UPDATE meta SET value='32' WHERE key='schema'")
            c.commit()
        with self.assertRaisesRegex(ValueError, "Unsupported"):
            core.connect(self.path)
        with context_connection(self.path) as c:
            self.assertEqual(c.execute("SELECT value FROM meta WHERE key='schema'").fetchone()[0], "32")

    def test_simultaneous_cold_start(self):
        gate = threading.Barrier(8)
        def initial(_):
            gate.wait(5)
            c = core.connect(self.path)
            try:
                return c.execute("SELECT value FROM meta WHERE key='schema'").fetchone()[0]
            finally:
                c.close()
        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            self.assertEqual(set(pool.map(initial, range(8))), {core.SCHEMA_VERSION})


def context_connection(path):
    from contextlib import closing
    return closing(sqlite3.connect(path))


if __name__ == "__main__":
    unittest.main()
