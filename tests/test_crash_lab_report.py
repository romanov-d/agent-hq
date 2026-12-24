"""Standalone rendering tests: untrusted report strings must remain data."""
import copy
import unittest
from html.parser import HTMLParser

from agenthq.crash_report import render_report


class _Inspector(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tags = []
        self.attrs = []
        self.data = []

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        self.attrs.extend(attrs)

    def handle_data(self, data):
        self.data.append(data)


def sample():
    malicious = '</script><img src=x onerror=alert(1)><iframe src="https://example.invalid">'
    failed = {"id": "tiny", "input": {"q": malicious}, "expected": "expected & <b>safe</b>",
              "actual": "actual & <video>", "status": "mismatch"}
    errored = {"id": "runtime error", "input": {}, "expected": "ok", "actual": None,
               "status": "error", "error": "error & <details>"}
    return {"schema": 1, "title": "<svg onload=alert(1)>Crash Lab & example", "producer_checks": [
            {"variant": "base", "sha": "a" * 40, "status": "pass"},
            {"variant": "head", "sha": "b" * 40, "status": "pass"},
            {"variant": "compatible", "sha": "c" * 40, "status": "pass"}],
            "rows": [
               {"consumer": "<object>Client & X", "producer_variant": "head", "producer_sha": "b" * 40,
                "consumer_variant": "base", "consumer_sha": "1" * 40, "status": "mismatch", "cases": [failed],
                "counterexample": failed},
               {"consumer": "Clean control", "producer_variant": "base", "producer_sha": "a" * 40,
                "consumer_variant": "base", "consumer_sha": "2" * 40, "status": "pass", "cases": [
                     {"id": "works", "input": {}, "expected": "ok", "actual": "ok", "status": "pass"}], "counterexample": None},
               {"consumer": "Broken adapter", "producer_variant": "head", "producer_sha": "b" * 40,
                "consumer_variant": "head", "consumer_sha": "3" * 40, "status": "error", "cases": [errored], "counterexample": None}]}


def matrix_report(*, include_fixes=True):
    report = sample()
    report["source"] = "synthetic"
    report["rows"] = []
    expected = {"charge": 649}
    for p, c, passed in [("base", "base", True), ("head", "base", False)] + (
            [("compatible", "base", True), ("head", "head", True)] if include_fixes else []):
        cases = [{"id": case_id, "input": {"quantity": qty}, "expected": expected,
                  "actual": expected if passed else {"charge": 0}, "status": "pass" if passed else "mismatch"}
                 for case_id, qty in [("small", 1), ("large", 10)]]
        report["rows"].append({"consumer": "checkout", "producer_variant": p,
              "producer_sha": {"base": "a", "head": "b", "compatible": "c"}[p] * 40,
              "consumer_variant": c, "consumer_sha": {"base": "1", "head": "2"}[c] * 40,
              "status": "pass" if passed else "mismatch", "cases": cases,
              "counterexample": None if passed else cases[0]})
    return report


class CrashLabReportTests(unittest.TestCase):
    def test_html_escapes_payload_in_title_labels_and_observations(self):
        result = render_report(sample())
        inspector = _Inspector()
        inspector.feed(result)
        for tag in ["img", "iframe", "object", "video"]:
            self.assertNotIn(tag, inspector.tags)
        for name, value in inspector.attrs:
            self.assertNotEqual(name, "onerror")
            self.assertNotEqual(name, "onload")
            self.assertNotIn("example.invalid", value or "")
        self.assertNotIn("<svg onload=", result)
        self.assertNotIn("<img src=x onerror=", result)
        self.assertIn("&lt;", result)
        self.assertNotIn("script", inspector.tags)
        self.assertNotIn("link", inspector.tags)
        self.assertTrue(all(value.startswith("#") for name, value in inspector.attrs if name == "href"))
        text = " ".join(inspector.data)
        self.assertIn("Crash Lab", text)
        self.assertIn("Client & X", text)
        self.assertIn("expected & <b>safe</b>", text)
        self.assertIn("actual & <video>", text)

    def test_all_statuses_and_controls_render_as_distinct_observations(self):
        html = render_report(sample())
        inspector = _Inspector()
        inspector.feed(html)
        joined = " ".join(inspector.data).lower()
        self.assertIn("clean control", joined)
        self.assertIn("broken adapter", joined)
        self.assertIn("mismatch", joined)
        self.assertIn("error", joined)
        self.assertIn("pass", joined)
        self.assertIn("tiny", joined)
        self.assertIn("head", joined)
        self.assertIn("base", joined)
        self.assertIn("error & <details>", joined)

    def test_no_fix_candidate_does_not_invent_remedy_from_baseline(self):
        rendered = render_report(matrix_report(include_fixes=False))
        self.assertIn("No verified one-axis remedy", rendered)
        self.assertNotIn('class="remedy"', rendered)
        self.assertIn("No verified evidence for: compatible/base, head/head.", rendered)

    def test_two_measured_remedies_and_synthetic_label(self):
        report = matrix_report()
        rendered = render_report(report)
        self.assertIn("SYNTHETIC FIXTURE", rendered)
        self.assertIn("not a model benchmark", rendered)
        self.assertEqual(rendered.count('class="remedy"'), 2)
        self.assertIn("Producer change", rendered)
        self.assertIn("Consumer change", rendered)
        self.assertIn("2 observed", rendered)
        self.assertNotIn("No verified evidence for", rendered)

    def test_remedy_must_retain_all_cases_expected_value_and_valid_smoke(self):
        # A partial subset, changed expectation, type-collapsed output, failed smoke,
        # or both source axes changed must not be presented as a verified fix.
        for variant in ("removed-case", "changed-expected", "wrong-type", "smoke-error", "two-axes"):
            with self.subTest(variant=variant):
                report = copy.deepcopy(matrix_report())
                report["rows"].pop()  # remove the otherwise valid consumer migration
                compatible = report["rows"][-1]
                if variant == "removed-case":
                    compatible["cases"].pop()
                elif variant == "changed-expected":
                    compatible["cases"][0]["expected"] = compatible["cases"][0]["actual"] = {"charge": 0}
                elif variant == "wrong-type":
                    compatible["cases"][0]["actual"] = {"charge": 649.0}
                elif variant == "smoke-error":
                    report["producer_checks"][-1]["status"] = "error"
                elif variant == "two-axes":
                    compatible["consumer_variant"] = "head"
                    compatible["consumer_sha"] = "2" * 40
                rendered = render_report(report)
                self.assertIn("No verified one-axis remedy", rendered)
                self.assertNotIn('class="remedy"', rendered)

    def test_render_is_deterministic(self):
        report = sample()
        self.assertEqual(render_report(report), render_report(report))
