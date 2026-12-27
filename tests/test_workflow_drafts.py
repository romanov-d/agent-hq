"""Persistence is local editing state, not a workflow run or owner approval."""
from contextlib import closing
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from agenthq import core, server, workflow_builder as w
from test_workflow_builder import fixture


class WorkflowDraftTest(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.conn, self.db, self.pid, self.token, self.other, self.other_token = fixture(root.name)
        self.addCleanup(self.conn.close)
        self.graph = w.native_templates()[0]

    def action(self, kind, **fields):
        return {"action": kind, "project_id": self.pid, "project_token": self.token, **fields}

    def save(self, graph, revision=0):
        digest = w.review_workflow(self.conn, self.pid, self.token, graph)["review_digest"]
        return self.action("workflow_save_draft", expected_revision=revision, workflow=graph,
                           reviewed_digest=digest)

    def test_reopen_separate_connection_and_no_approval(self):
        saved = server._apply_action(self.conn, self.save(self.graph))
        self.assertEqual((saved["revision"], saved["approved"], saved["execution_authorized"]), (1,False,False))
        with closing(core.connect(str(self.db))) as fresh:
            record = server._apply_action(fresh, self.action("workflow_marketplace"))["saved_draft"]
            self.assertEqual(record, {"revision": 1, "workflow": self.graph})
            self.assertIsNone(w.status(fresh, self.pid, self.token, self.graph["name"]))
            self.assertIsNone(w.marketplace(fresh, self.other, self.other_token)["saved_draft"])
            with self.assertRaises(ValueError):
                w.marketplace(fresh, self.pid, self.other_token)
        changed = deepcopy(self.graph); changed["nodes"][0]["label"] = "Updated"
        server._apply_action(self.conn, self.save(changed, 1))
        with self.assertRaisesRegex(ValueError, "workflow_draft_conflict"):
            server._apply_action(self.conn, self.save(self.graph, 1))
        self.assertEqual(w.marketplace(self.conn, self.pid, self.token)["saved_draft"]["workflow"], changed)

    def test_inputs_and_scope_fail_closed(self):
        original = self.save(self.graph)
        bad_graph = deepcopy(self.graph)
        bad_graph["edges"].append({"from": "handoff", "to": "inspect"})
        for payload in [dict(original, workflow=bad_graph), dict(original, expected_revision=True),
                        dict(original, project_token=self.other_token), dict(original, project_id=self.other,
                        project_token=self.other_token), dict(original, allow_owner=True),
                        dict(original, reviewed_digest="a"*64)]:
            with self.subTest(case=tuple(payload)), self.assertRaises(ValueError):
                server._apply_action(self.conn, payload)
        self.assertIsNone(w.marketplace(self.conn, self.pid, self.token)["saved_draft"])
        self.assertIsNone(w.marketplace(self.conn, self.other, self.other_token)["saved_draft"])
        self.assertIsNone(w.status(self.conn, self.pid, self.token, self.graph["name"]))

    def test_backup_retains_editing_content_but_needs_fresh_review(self):
        from agenthq import selfhost_backup
        root = Path(self.db).parent; archive = root/"archive"; copied = root/"restored"
        original = self.save(self.graph)
        server._apply_action(self.conn, original)
        selfhost_backup.create_backup(self.db,archive)
        selfhost_backup.restore_backup(archive,copied)
        with closing(core.connect(str(copied/selfhost_backup.DATABASE))) as restored:
            self.assertEqual(w.marketplace(restored,self.pid,self.token)["saved_draft"]["workflow"],self.graph)
            self.assertIsNone(w.status(restored,self.pid,self.token,self.graph["name"]))
            with self.assertRaisesRegex(ValueError, "workflow_review_changed"):
                server._apply_action(restored,dict(original,expected_revision=1))
            review = w.review_workflow(restored,self.pid,self.token,self.graph)
            self.assertFalse(review["execution_authorized"])
            self.assertNotEqual(original["reviewed_digest"], review["review_digest"])

    def test_same_backup_quarantines_review_without_losing_distinct_editor_version(self):
        from agenthq import selfhost_backup
        root = Path(self.db).parent
        approved = w.review_workflow(self.conn,self.pid,self.token,self.graph)
        w.approve_workflow(self.conn,self.pid,self.token,self.graph,expected_revision=0,
                           reviewed_digest=approved["review_digest"],allow_owner=True)
        edited = deepcopy(self.graph)
        edited["nodes"][0]["label"] = "Unapproved editor change"
        server._apply_action(self.conn,self.save(edited))
        self.assertEqual(w.status(self.conn,self.pid,self.token,self.graph["name"])["workflow"],self.graph)
        backup,copy = root/"backup",root/"copy"
        selfhost_backup.create_backup(self.db,backup)
        report = selfhost_backup.restore_backup(backup,copy)
        self.assertEqual(report["quarantined_workflow_reviews"],1)
        with closing(core.connect(str(copy/selfhost_backup.DATABASE))) as restored:
            self.assertFalse(restored.execute("PRAGMA foreign_key_check").fetchall())
            self.assertEqual(w.marketplace(restored,self.pid,self.token)["saved_draft"]["workflow"],edited)
            state = w.status(restored,self.pid,self.token,self.graph["name"])
            self.assertEqual(state["state"],"revoked")
            self.assertFalse(state["execution_authorized"])
            self.assertFalse(state["executed"])
        self.assertEqual(w.status(self.conn,self.pid,self.token,self.graph["name"])["state"],"reviewed")
