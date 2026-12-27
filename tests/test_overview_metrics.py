"""Overview analytics over real temporary SQLite ledgers; no model calls."""
from contextlib import closing
from datetime import date, timedelta
import tempfile
from pathlib import Path
import time
import unittest

from agenthq import core, mission, run_monitor, providers, usage_ledger, overview_metrics


def seed(conn):
    today = core.today()
    active = conn.execute("INSERT INTO projects(slug,name,status) VALUES('orbit','Orbit fixture','active')").lastrowid
    paused = conn.execute("INSERT INTO projects(slug,name,status) VALUES('paused','Paused fixture','paused')").lastrowid
    conn.commit()
    core.add_task(conn,"Task fixture",project_id=active)
    core.add_task(conn,"Blocked fixture",project_id=active,status="blocked")
    core.add_task(conn,"Done fixture",project_id=active,status="done")
    # Deliberately exceed the recent /api/state session window. Include several
    # providers and operator imports, not merely a recent Codex subset.
    yesterday=(date.fromisoformat(today)-timedelta(days=1)).isoformat()
    earlier=(date.fromisoformat(today)-timedelta(days=60)).isoformat()
    rows=[(active,str(i),earlier+'T09:00:00',earlier+'T10:00:00','legacy',0) for i in range(205)]
    rows += [(active,'current-codex',today+'T09:00:00',None,'codex',0),
             (active,'current-open-code',yesterday+'T09:00:00',today+'T09:00:00','opencode',0),
             (paused,'current-copilot',today+'T09:00:00',None,'copilot',1)]
    conn.executemany("""INSERT INTO sessions(project_id,session_id,started_at,ended_at,provider,imported)
                       VALUES(?,?,?,?,?,?)""",rows);conn.commit()
    # Three claims; only observed current attempts count as managed active.
    mid=mission.create_mission(conn,active,"Synthetic mission")["id"]
    for title in ("Running fixture","Lease alone","Reported fixture"):
        mission.add_task(conn,mid,title)
    jobs=[mission.claim_next(conn,mid,"fixture-worker",lease_seconds=120) for _ in range(3)]
    run_monitor.Observation(conn,jobs[0]).start()
    providers.record_run(conn,jobs[2],None,dict(session_id="fixture",outcome="completed",events=2,
        observed_terminal=True,native_usage=dict(input_tokens=10,output_tokens=5,cached_input_tokens=3,reasoning_output_tokens=1)))
    token=conn.execute("SELECT scope_token FROM projects WHERE id=?",(active,)).fetchone()[0]
    legacy=dict(schema=1,source="normalized_provider_export",project_id=active,project_token=token,
        records=[dict(receipt_sha256="a"*64,provider="openai",attempt_id=jobs[2]["attempt_id"],
                      reported_at=int(time.time()),input_tokens=10,output_tokens=5,cached_input_tokens=3,cost_usd_micros=None)])
    usage_ledger.attach(conn,legacy,usage_ledger.digest(legacy))
    return active


class OverviewMetricsTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.conn=core.connect(str(Path(tmp.name)/"fixture.sqlite"));self.addCleanup(self.conn.close)

    def test_empty_unknown_tokens_and_zero_measured_inventory(self):
        r=overview_metrics.report(self.conn)
        self.assertEqual((r["active_projects"],r["open_tasks"],r["managed_attempts"],r["valid_claims"]),(0,0,0,0))
        self.assertEqual(r["token_sources"],[])
        self.assertEqual(r["sessions"]["records"],0)
        self.assertEqual(len(r["sessions"]["daily"]),30)
        self.assertFalse(self.conn.in_transaction)

    def test_full_history_separate_usage_lanes_and_claim_liveness(self):
        seed(self.conn)
        before=self.conn.total_changes
        r=overview_metrics.report(self.conn)
        self.assertEqual((r["active_projects"],r["open_tasks"],r["managed_attempts"],r["valid_claims"]),(1,2,1,3))
        self.assertEqual(r["sessions"]["records"],208)
        self.assertEqual(r["sessions"]["imported"],1)
        self.assertEqual(r["sessions"]["open_records"],2)
        self.assertEqual(sum(x["starts"] for x in r["sessions"]["daily"]),3)
        self.assertEqual({x["provider"] for x in r["sessions"]["providers"]},{"legacy","codex","opencode","copilot"})
        self.assertEqual({x["source"]:x["known_tokens"] for x in r["token_sources"]},{"native":"15","legacy_import":"15"})
        self.assertEqual(self.conn.total_changes,before)
        self.assertFalse(self.conn.in_transaction)

    def test_failed_usage_report_is_unknown_not_zero(self):
        from unittest.mock import patch
        seed(self.conn)
        with patch.object(overview_metrics.usage_normalization,"report",side_effect=ValueError("fixture unavailable")):
            r=overview_metrics.report(self.conn)
        self.assertEqual(r["usage_status"],"unavailable")
        self.assertEqual(r["token_sources"],[])
        self.assertEqual(r["sessions"]["records"],208)
        self.assertEqual(r["managed_attempts"],1)

    def test_stale_heartbeat_not_counted_as_running_lease_still_valid(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        seed(self.conn)
        now=time.time()+run_monitor.STALE_AFTER+1
        with patch.object(overview_metrics,"time",SimpleNamespace(time=lambda:now)):
            r=overview_metrics.report(self.conn)
        self.assertEqual(r["managed_attempts"],0)
        self.assertEqual(r["valid_claims"],3)
