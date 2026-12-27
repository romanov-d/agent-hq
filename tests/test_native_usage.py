"""Native numeric token evidence from actual local CLI fixture, never provider API."""
import json
import unittest

from agenthq import providers, usage_ledger


def terminal(value):
    return json.dumps({"type":"turn.completed","usage":value}).encode()+b"\n"


class NativeUsage(unittest.TestCase):
    def test_numeric_fields_only_partial_and_zero_valid(self):
        for usage,expected in [
            ({"input_tokens":10,"output_tokens":5,"cached_input_tokens":3,"reasoning_output_tokens":2,
              "unrelated":"do not persist"},(10,5,3,2)),
            ({"input_tokens":0},(0,None,None,None)),
        ]:
            events=providers.CodexEvents()
            raw=terminal(usage)
            events.feed(raw[:11])
            events.feed(raw[11:])
            report=events.result(0)
            self.assertEqual(report["outcome"],"completed")
            self.assertEqual(tuple(report["native_usage"][k] for k in providers.USAGE_FIELDS),expected)
            self.assertNotIn("do not persist",str(report))

    def test_invalid_or_multiple_terminal_observations_are_unknown(self):
        for value in [
            {"input_tokens":True,"output_tokens":5},{"input_tokens":-1},{"input_tokens":1.5},
            {"input_tokens":10**12+1},{"input_tokens":5,"cached_input_tokens":6},
            {"output_tokens":5,"reasoning_output_tokens":6},{"reasoning_output_tokens":4},
            "unknown",{},None,
        ]:
            with self.subTest(value=value):
                events=providers.CodexEvents();events.feed(terminal(value))
                self.assertIsNone(events.result(0)["native_usage"])
        events=providers.CodexEvents()
        events.feed(terminal({"input_tokens":10,"output_tokens":5})*2)
        self.assertIsNone(events.result(0)["native_usage"])
        events=providers.CodexEvents()
        events.feed(b'{"type":"item.completed","usage":{"input_tokens":10}}\n')
        self.assertIsNone(events.result(0)["native_usage"])
        events=providers.CodexEvents()
        events.feed(terminal({"input_tokens":10})+b'{"type":"turn.failed","error":{}}\n')
        self.assertIsNone(events.result(1)["native_usage"])
        events=providers.CodexEvents()
        events.feed(b'{"type":"turn.completed","usage":{"input_tokens":9,"input_tokens":10}}\n')
        self.assertIsNone(events.result(0)["native_usage"])
        events=providers.CodexEvents()
        events.feed(terminal({"input_tokens":10})+b'{"type":"turn.completed"')
        self.assertIsNone(events.result(0)["native_usage"])
        from unittest.mock import patch
        events=providers.CodexEvents()
        with patch.object(providers,"MAX_EVENTS",1):
            events.feed(terminal({"input_tokens":10})*2)
        self.assertIsNone(events.result(0)["native_usage"])

    def test_real_cli_native_observation_and_overlapping_operator_import_are_not_summed(self):
        from test_providers import Providers
        fixture=Providers("test_profile_probe_and_real_fixture_session_separation")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.fake()
        _,run=fixture.run_task()
        aid=run["runner_attempt_id"]
        pid=fixture.project["id"]
        conn=fixture.conn
        token=conn.execute("SELECT scope_token FROM projects WHERE id=?",(pid,)).fetchone()[0]
        report=usage_ledger.report(conn,pid,token)
        self.assertEqual(report["native_usage_observations"],1)
        self.assertEqual(report["native_reported"]["input_tokens"]["reported_subset_sum"],10)
        self.assertEqual(report["native_reported"]["output_tokens"]["reported_subset_sum"],5)
        self.assertIsNone(report["native_reported"]["cached_input_tokens"]["reported_subset_sum"])
        self.assertIsNone(report["reported"]["input_tokens"]["reported_subset_sum"])
        self.assertEqual(report["attempts_with_native_reported_usage"],1)
        self.assertEqual(report["attempts_with_reported_usage"],1)
        self.assertEqual(report["attempts_without_reported_usage"],0)
        self.assertIsNone(report["total_cost_usd_micros"])
        self.assertIsNone(report["total_tokens"])
        self.assertNotIn("SECRET", "\n".join(conn.iterdump()))
        bundle={"schema":1,"source":"normalized_provider_export","project_id":pid,
          "project_token":token,"records":[
            {"receipt_sha256":"a"*64,"provider":"openai","attempt_id":aid,"reported_at":100,
             "input_tokens":10,"output_tokens":5,"cached_input_tokens":None,"cost_usd_micros":None}]}
        usage_ledger.attach(conn,bundle,usage_ledger.digest(bundle))
        report=usage_ledger.report(conn,pid,token)
        self.assertEqual(report["attempts_with_overlapping_sources"],1)
        self.assertEqual(report["attempts_with_operator_imported_usage"],1)
        self.assertEqual(report["attempts_with_reported_usage"],1)
        self.assertFalse(report["cross_source_totals_combined"])
        self.assertEqual(report["native_reported"]["input_tokens"]["reported_subset_sum"],10)
        self.assertEqual(report["operator_import"]["input_tokens"]["reported_subset_sum"],10)
        self.assertIsNone(report["total_tokens"])
        self.assertIsNone(report["total_cost_usd_micros"])
        other=conn.execute("INSERT INTO projects(slug,name) VALUES('other-fixture','Other fixture')").lastrowid
        conn.commit()
        other_token=conn.execute("SELECT scope_token FROM projects WHERE id=?",(other,)).fetchone()[0]
        other_report=usage_ledger.report(conn,other,other_token)
        self.assertEqual(other_report["native_usage_observations"],0)
        self.assertIsNone(other_report["native_reported"]["input_tokens"]["reported_subset_sum"])
