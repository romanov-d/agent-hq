"""Loopback HTTP contract using only synthetic mission data."""
import http.client
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
import tempfile
import threading
import time
import unittest
from unittest import mock

from agenthq import core, mission, server


class MissionWeb(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, {"AGENTHQ_DB": os.path.join(tmp.name, "db.sqlite"),
                                           "AGENTHQ_TRANSCRIPTS": ""})
        env.start()
        self.addCleanup(env.stop)
        self.conn = core.connect()
        self.addCleanup(self.conn.close)
        self.project = core.register(self.conn, tmp.name)["id"]
        self.mid = mission.create_mission(self.conn, self.project, "Synthetic release")["id"]
        self.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        t = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": .025}, daemon=True)
        t.start()
        self.addCleanup(t.join, 2)
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def call(self, method="GET", path="/api/state", payload=None, headers=None):
        data = json.dumps(payload) if payload is not None else None
        client = http.client.HTTPConnection(*self.httpd.server_address, timeout=5)
        try:
            client.request(method, path, body=data, headers=headers or {})
            response = client.getresponse()
            body = response.read().decode()
            return response.status, response.headers, (json.loads(body) if path != "/" else body)
        finally:
            client.close()

    def action(self, payload, headers=None):
        return self.call("POST", "/api/action", payload,
                         headers if headers is not None else {"X-AgentHQ": "1"})[0]

    def test_only_verified_progress_and_proof_metadata_are_visible(self):
        legacy = core.add_task(self.conn, "Legacy done", self.project)
        core.set_task(self.conn, legacy, status="done")
        cmd = ["python3", "private-argv-marker"]
        first = mission.add_task(self.conn, self.mid, "Test proof", body="private-task-prompt",
                                 checks=[{"argv": cmd}])["id"]
        mission.add_task(self.conn, self.mid, "Wait for review")
        claim = mission.claim_next(self.conn, self.mid, "Fixture worker")
        sha = "a" * 40
        mission.checkpoint(self.conn, first, claim["lease_token"], sha, "/private-parent/t1",
                           "private-checkpoint-summary", "private-session")
        mission.finish_attempt(self.conn, first, claim["lease_token"], "review")
        self.assertEqual(self.call()[2]["mission_control"]["missions"][0]["verified_count"], 0)
        mission.record_verification(self.conn, first, claim["attempt_id"], sha, True, [
            {"argv": cmd, "exit_code": 0, "timed_out": False, "duration_ms": 24}])
        code, _, data = self.call()
        self.assertEqual(code, 200)
        snap = data["mission_control"]
        self.assertEqual((snap["missions"][0]["task_count"], snap["missions"][0]["verified_count"]), (2, 1))
        self.assertEqual(snap["attempts"][0]["worktree_name"], "t1")
        self.assertEqual(snap["evidence"][0]["sha"], sha)
        check = snap["evidence"][0]["results"][0]
        self.assertEqual((check["label"], check["exit_code"], check["duration_ms"]), ("Python check", 0, 24))
        self.assertTrue(snap["events"][-1]["passed"])
        self.assertEqual(snap["tasks"][0]["check_count"], 1)
        for hidden in [claim["lease_token"], "lease_digest", "private-argv-marker", "private-task-prompt",
                       "private-session", "private-checkpoint-summary", "/private-parent"]:
            self.assertNotIn(hidden, json.dumps(snap))

    def test_requeue_never_runs_or_verifies_and_respects_budget(self):
        tid = mission.add_task(self.conn, self.mid, "Interrupt me", max_attempts=2)["id"]
        packet = {"action": "mission_requeue", "task_id": tid}
        self.assertEqual(self.action(packet), 400)  # not interrupted yet
        for expected in [200, 400]:
            claim = mission.claim_next(self.conn, self.mid, "Fixture worker")
            mission.finish_attempt(self.conn, tid, claim["lease_token"], "interrupted")
            with mock.patch("subprocess.Popen", side_effect=AssertionError("web must never execute")):
                self.assertEqual(self.action(packet), expected)
        self.assertEqual(mission.get_task(self.conn, tid)["status"], "interrupted")
        for bad in [{"task_id": True}, {"task_id": -1}, {"task_id": 2**64}, {"argv": ["python"]},
                    {"status": "verified"}]:
            self.assertEqual(self.action(dict(packet, **bad)), 400)
        for unsupported in ["mission_run", "mission_verify", "mission_checkpoint", "record_verification"]:
            self.assertEqual(self.action({"action": unsupported, "task_id": tid}), 400)
        self.assertEqual(self.action(["not an object"]), 400)
        self.assertEqual(mission.get_task(self.conn, tid)["attempt_count"], 2)

    def test_expired_running_task_is_actionable_without_get_mutation(self):
        tid = mission.add_task(self.conn, self.mid, "Crash recovery", max_attempts=2)["id"]
        lease = mission.claim_next(self.conn, self.mid, "Lost worker", lease_seconds=0.1)
        packet = {"action": "mission_requeue", "task_id": tid}
        self.assertEqual(self.action(packet), 400)
        time.sleep(0.13)
        before = mission.snapshot(self.conn)
        for _ in range(2):
            snap = self.call()[2]["mission_control"]
            self.assertEqual(snap["tasks"][0]["status"], "running")
            self.assertTrue(snap["tasks"][0]["lease_expired"])
            self.assertTrue(snap["attempts"][0]["lease_expired"])
        after = mission.snapshot(self.conn)
        self.assertEqual(before, after)
        self.assertEqual(self.action(packet), 200)
        snap = self.call()[2]["mission_control"]
        self.assertEqual(snap["tasks"][0]["status"], "queued")
        self.assertEqual(snap["tasks"][0]["attempt_count"], 1)
        self.assertFalse(snap["tasks"][0]["lease_expired"])
        self.assertEqual(snap["attempts"][0]["status"], "interrupted")
        self.assertFalse(snap["attempts"][0]["lease_expired"])
        self.assertFalse(mission.heartbeat(self.conn, tid, lease["lease_token"]))
        self.assertEqual([e["kind"] for e in snap["events"][-2:]], ["lease_expired", "requeued"])

    def test_concurrent_worker_claims_have_exact_metadata_and_no_tokens(self):
        tids = {mission.add_task(self.conn, self.mid, "Claim " + str(i))["id"] for i in range(2)}
        barrier = threading.Barrier(2)
        def claim(i):
            with closing(core.connect()) as conn:
                barrier.wait(timeout=3)
                return mission.claim_next(conn, self.mid, "Worker " + str(i))
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = list(pool.map(claim, range(2)))
        self.assertEqual({job["task_id"] for job in jobs}, tids)
        expired = mission.add_task(self.conn, self.mid, "Expired worker")["id"]
        lease = mission.claim_next(self.conn, self.mid, "Expired", lease_seconds=.01)
        time.sleep(.025)
        snap = self.call()[2]["mission_control"]
        attempts = snap["attempts"]
        self.assertEqual(len(attempts), 3)
        self.assertEqual({a["task_id"] for a in attempts if a["lease_expired"]}, {expired})
        self.assertEqual({a["task_id"] for a in attempts if not a["lease_expired"]}, tids)
        self.assertTrue(all(a["created_at"] <= snap["observed_at"] for a in attempts))
        for job in [lease, *jobs]:
            self.assertNotIn(job["lease_token"], json.dumps(snap))
        self.assertEqual(self.action({"action": "mission_requeue", "task_id": expired}), 200)
        snap = self.call()[2]["mission_control"]
        self.assertEqual({a["task_id"] for a in snap["attempts"] if a["status"] == "running"}, tids)
        self.assertEqual(len(snap["attempts"]), 3)

    def test_state_never_scans_historical_transcripts(self):
        with mock.patch.dict(os.environ, {"AGENTHQ_TRANSCRIPTS": "irrelevant/*"}):
            with mock.patch.object(core, "agent_cost", side_effect=AssertionError("unexpected scan")):
                code, _, data = self.call()
                self.assertEqual(code, 200)
                self.assertNotIn("cost", data)

    def test_rejects_non_local_read_or_cross_origin_action(self):
        self.assertEqual(self.call(headers={"Host": "example.invalid:3434"})[0], 403)
        self.assertEqual(self.call(headers={"Host": "127.0.0.1:22:30"})[0], 403)
        for bad in [{}, {"X-AgentHQ": "1", "Origin": "https://example.invalid"},
                    {"X-AgentHQ": "1", "Sec-Fetch-Site": "cross-site"}]:
            self.assertEqual(self.action({"action": "mission_requeue", "task_id": 1}, bad), 403)
        status, headers, page = self.call(path="/")
        self.assertEqual(status, 200)
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertIn("Mission control", page)
        self.assertEqual(int(headers["Content-Length"]), len(page.encode("utf-8")))
        self.assertIsNone(headers.get("Access-Control-Allow-Origin"))
