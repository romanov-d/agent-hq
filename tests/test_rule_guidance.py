"""Reviewed suggestions and inert portable instructions on actual Git commits."""
import json
import unittest

import test_stack_detection as fixtures
from agenthq import rule_guidance as guidance, rule_library as rules, registry, server


class Guidance(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.StackTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fixture = fixture
        self.repo, project, self.sha = fixture.create("web", {
            "package.json": '{"dependencies":{"next":"^15.0.0"}}'
        })
        self.base = (fixture.conn, project["id"], project["scope_token"])

    def test_suggestion_requires_confirmation_and_current_source(self):
        report = guidance.stack_report(*self.base, self.sha)
        choice = report["selected_templates"][0]
        args = (*self.base, self.sha, None, report["detection_digest"],
                report["selection_review_digest"], choice["id"], choice["digest"],
                "local/web", "1.0.0")
        with self.assertRaises((ValueError, PermissionError)):
            guidance.fork_stack_template(*args)
        with self.assertRaises(ValueError):
            guidance.fork_stack_template(*args[:6], "0"*64, *args[7:], allow_fork=True)
        self.assertEqual(rules.list_library(*self.base)["drafts"], [])
        draft = guidance.fork_stack_template(*args, allow_fork=True)
        self.assertEqual(draft["state"], "draft")
        self.fixture.git(self.repo, "commit", "--allow-empty", "-qm", "new head")
        with self.assertRaises(ValueError):
            guidance.fork_stack_template(*args[:-2], "local/new", "1.0.0", allow_fork=True)
        self.assertEqual(len(rules.list_library(*self.base)["drafts"]), 1)

    def test_export_requires_matching_profile_review_and_stays_inert(self):
        item = registry.catalog()["skill:spec-first"]
        profile = {"schema":rules.PROFILE_SCHEMA, "rules":[dict(
            source="bundled",ref="skill:spec-first",version=item["version"],digest=item["sha256"])]}
        d = rules.create_draft(*self.base, "local/profile", "profile", "1.0.0", "MIT",
                               {"PROFILE.json":json.dumps(profile)}, allow_create=True)
        args = (*self.base,d["draft_id"],d["revision"])
        review = rules.preview_publish(*args)
        v = rules.publish(*args,review["review_digest"],allow_publish=True)
        args = (*self.base,v["id"],v["version"],v["manifest_digest"],self.sha)
        preview = guidance.preview_export(*args)
        self.assertFalse(preview["exported"])
        req = dict(project_id=self.base[1],project_token=self.base[2],rule_id=v["id"],
                   version=v["version"],expected_digest=v["manifest_digest"],commit_sha=self.sha)
        preview_ui = server._apply_action(self.base[0],dict(req,action="rule_library_guidance_preview"))
        self.assertEqual(preview_ui["review_digest"],preview["review_digest"])
        req.update(action="rule_library_guidance_export",reviewed_digest=preview["review_digest"])
        with self.assertRaises(ValueError):
            server._apply_action(self.base[0],req)
        ui_packet = server._apply_action(self.base[0],dict(req,confirm=True))
        self.assertEqual(ui_packet["packet_sha256"],preview["packet_sha256"])
        with self.assertRaises(ValueError):
            guidance.export_guidance(*args,"0"*64,allow_export=True)
        out = guidance.export_guidance(*args,preview["review_digest"],allow_export=True)
        self.assertEqual(rules._hash(rules._canonical(out["packet"])),preview["packet_sha256"])
        self.assertFalse(out["execution_authorized"])
        self.assertFalse(out["activation_performed"])
        rules.archive_version(*args[:-1],allow_archive=True)
        with self.assertRaises(ValueError):
            guidance.export_guidance(*args,preview["review_digest"],allow_export=True)
