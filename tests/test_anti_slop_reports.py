"""Actual owner static audit -> durable project observation -> bounded read projection."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import unittest
from unittest import mock

from agenthq import anti_slop as slop, anti_slop_reports as reports, core, qa_receipts, review_reports
from test_artifact_workbench import RepoFixture
from test_anti_slop import function,ROOT


class SlopObservationTests(RepoFixture):
    def setUp(self):
        super().setUp()
        self.write("app.py",function("first")+"\n"+function("second"))
        self.x=self.commit()

    def policy(self,sha=None,paths=None,*,spaces=0):
        reg=qa_receipts.registration(self.conn,self.pid,self.scope)
        spec={"schema":slop.POLICY_SCHEMA,"project_id":self.pid,"registration":reg,"commit":sha or self.x,
              "paths":paths or ["app.py"],"rules":[slop.DUPLICATE],"marker_paths":[],"allowlist":[]}
        raw=review_reports.canonical(spec)+b" "*spaces
        return raw,review_reports.digest(raw)

    def record(self,sha=None,paths=None,*,spaces=0,allow=True):
        return slop.record_audit(self.conn,self.pid,self.scope,*self.policy(sha,paths,spaces=spaces),allow_record=allow)

    def test_real_audit_once_explicit_approval_dedupe_and_read_only_empty(self):
        empty=slop.project_reports(self.conn,self.pid,self.scope,self.x)
        self.assertEqual(empty["current"],[]);self.assertEqual(empty["archive"],[])
        self.assertFalse(reports._ready(self.conn))
        with mock.patch.object(slop,"audit",wraps=slop.audit) as actual:
            with self.assertRaises(ValueError):self.record(allow=False)
            actual.assert_not_called();self.assertFalse(reports._ready(self.conn))
            first=self.record();self.assertEqual(actual.call_count,1)
            second=self.record();self.assertEqual(actual.call_count,2)
        self.assertFalse(first["deduplicated"]);self.assertTrue(second["deduplicated"])
        self.assertEqual(first["observation_id"],second["observation_id"])
        self.assertEqual(first["record_sha256"],second["record_sha256"])
        self.assertEqual(first["report"]["status"],"fail")
        current=slop.project_reports(self.conn,self.pid,self.scope,self.x)
        self.assertEqual(len(current["current"]),1);self.assertEqual(current["archive"],[])
        row=current["current"][0]
        self.assertEqual(row["report_sha256"],first["report"]["report_sha256"])
        self.assertEqual(row["unsuppressed_count"],1);self.assertTrue(row["coverage"]["complete"])
        self.assertEqual(len(row["findings"][0]["anchors"]),2);self.assertFalse(row["stale"])
        self.assertTrue(row["supplemental"]);self.assertFalse(row["release_authorized"])
        self.assertNotIn("item.strip",json.dumps(current));self.assertNotIn(self.scope,json.dumps(current))
        self.assertEqual(self.git("status","--porcelain"),b"")

    def test_competing_actual_records_deduplicate_atomically(self):
        from concurrent.futures import ThreadPoolExecutor
        raw,digest=self.policy()
        def run(_):
            with closing(sqlite3.connect(str(self.db),timeout=10)) as conn:
                conn.row_factory=sqlite3.Row
                conn.execute("PRAGMA foreign_keys=ON")
                return slop.record_audit(conn,self.pid,self.scope,raw,digest,allow_record=True)
        with mock.patch.object(slop,"audit",wraps=slop.audit) as actual:
            with ThreadPoolExecutor(max_workers=2) as pool:
                results=list(pool.map(run,range(2)))
            self.assertEqual(actual.call_count,2)
        self.assertEqual(sorted(r["deduplicated"] for r in results),[False,True])
        self.assertEqual(results[0]["observation_id"],results[1]["observation_id"])
        self.assertEqual(self.conn.execute("SELECT count(*) FROM anti_slop_observations").fetchone()[0],1)

    def test_head_movement_archives_previous_observation_and_incomplete_is_not_pass(self):
        bad=self.record()
        self.write("app.py",function("shared")+"\ndef first(items):\n    return shared(items)\n"
                       "\ndef second(items):\n    return shared(items)\n")
        fixed=self.commit()
        past=slop.project_reports(self.conn,self.pid,self.scope,fixed)
        self.assertEqual(past["current"],[]);self.assertEqual(len(past["archive"]),1)
        self.assertEqual(past["archive"][0]["commit"],self.x);self.assertTrue(past["archive"][0]["stale"])
        with self.assertRaises(ValueError):slop.project_reports(self.conn,self.pid,self.scope,self.x)
        with mock.patch.object(slop,"audit",wraps=slop.audit) as actual:
            with self.assertRaises(ValueError):self.record(self.x)
            actual.assert_not_called()
        clean=self.record(fixed);view=slop.project_reports(self.conn,self.pid,self.scope,fixed)
        self.assertEqual(clean["report"]["status"],"pass")
        self.assertEqual(view["current"][0]["status"],"pass");self.assertEqual(view["archive"][0]["status"],"fail")
        self.write("bad.py","def syntax")
        broken=self.commit();partial=self.record(broken,paths=["app.py","bad.py"])
        self.assertEqual(partial["report"]["status"],"incomplete")
        view=slop.project_reports(self.conn,self.pid,self.scope,broken)
        self.assertEqual(view["current"][0]["status"],"incomplete")
        self.assertFalse(view["current"][0]["coverage"]["complete"])
        self.assertEqual({x["status"] for x in view["archive"]},{"fail","pass"})
        self.assertEqual(bad["report"]["commit"],self.x)

    def test_changed_head_or_registration_after_actual_run_refuses_write(self):
        policy=self.policy()
        original=slop.audit
        def drift(*a,**kw):
            result=original(*a,**kw)
            self.write("next.txt","synthetic subsequent commit");self.commit()
            return result
        with mock.patch.object(slop,"audit",side_effect=drift) as actual:
            with self.assertRaises(ValueError):slop.record_audit(self.conn,self.pid,self.scope,*policy,allow_record=True)
            self.assertEqual(actual.call_count,1)
        self.assertFalse(reports._ready(self.conn))
        head=self.git("rev-parse","HEAD").decode().strip();policy=self.policy(head)
        def rebind(*a,**kw):
            result=original(*a,**kw)
            with sqlite3.connect(str(self.db)) as other:
                other.execute("UPDATE projects SET scope_token=? WHERE id=?",("b"*32,self.pid))
            return result
        with mock.patch.object(slop,"audit",side_effect=rebind) as actual:
            with self.assertRaises(ValueError):slop.record_audit(self.conn,self.pid,self.scope,*policy,allow_record=True)
            self.assertEqual(actual.call_count,1)
        self.assertFalse(reports._ready(self.conn))

    def test_project_and_restored_db_identity_fences(self):
        self.record()
        with self.assertRaises(ValueError):slop.project_reports(self.conn,self.other,self.scope,self.x)
        copy=self.root/"copied.sqlite"
        with sqlite3.connect(str(copy)) as copied:self.conn.backup(copied)
        with closing(sqlite3.connect(str(copy))) as copied:
            copied.row_factory=sqlite3.Row
            view=slop.project_reports(copied,self.pid,self.scope,self.x)
            self.assertEqual(view["current"],[]);self.assertEqual(view["archive"],[])
            self.assertEqual(view["excluded_registration"],1)
        with self.conn:self.conn.execute("UPDATE projects SET scope_token=? WHERE id=?",("c"*32,self.pid))
        with self.assertRaises(ValueError):slop.project_reports(self.conn,self.pid,self.scope,self.x)
        view=slop.project_reports(self.conn,self.pid,"c"*32,self.x)
        self.assertEqual(view["current"],[]);self.assertEqual(view["archive"],[])
        self.assertEqual(view["excluded_registration"],1)

    def test_immutable_row_and_forged_hashes_not_displayed_as_green(self):
        receipt=self.record()
        with self.assertRaises(sqlite3.IntegrityError):
            with self.conn:self.conn.execute("UPDATE anti_slop_observations SET recorded_at=0")
        # A local DB administrator can remove an application trigger and recompute
        # unsigned hashes. Typed consistency checks still reject the forged green.
        with self.conn:
            self.conn.execute("DROP TRIGGER anti_slop_observation_no_update")
            raw=self.conn.execute("SELECT record_json FROM anti_slop_observations").fetchone()[0]
            value=json.loads(raw);value["report"]["status"]="pass"
            value["report"]["report_sha256"]=slop.digest({k:v for k,v in value["report"].items() if k!="report_sha256"})
            value["record_sha256"]=slop.digest({k:v for k,v in value.items() if k!="record_sha256"})
            self.conn.execute("UPDATE anti_slop_observations SET record_json=?,report_sha256=?,record_sha256=? WHERE id=?",
                              (review_reports.canonical(value).decode(),value["report"]["report_sha256"],value["record_sha256"],receipt["observation_id"]))
        view=slop.project_reports(self.conn,self.pid,self.scope,self.x)
        self.assertEqual(view["current"],[]);self.assertEqual(view["excluded_invalid"],1)

    def test_bounded_projection_preserves_counts_and_exact_anchors(self):
        self.write("third.py",function("third"));sha=self.commit()
        for i in range(3):self.record(sha,paths=["app.py","third.py"],spaces=i)
        with mock.patch.object(reports,"REPORT_LIMIT",1),mock.patch.object(reports,"READ_LIMIT",2),mock.patch.object(reports,"DISPLAY_ANCHORS",2):
            view=slop.project_reports(self.conn,self.pid,self.scope,sha)
        self.assertTrue(view["history_truncated"]);self.assertEqual(len(view["current"]),1)
        row=view["current"][0];self.assertEqual(row["unsuppressed_count"],1);self.assertTrue(row["findings_limited"])
        group=row["findings"][0];self.assertEqual(group["anchor_count"],3);self.assertEqual(len(group["anchors"]),2)
        self.assertTrue(group["anchors_limited"])
        for anchor in group["anchors"]:
            self.assertEqual(anchor["blob_oid"],self.git("rev-parse",sha+":"+anchor["path"]).decode().strip())

    def test_partial_schema_fail_closed_and_no_implicit_migration(self):
        with self.conn:self.conn.execute("CREATE TABLE anti_slop_observations(x TEXT)")
        with self.assertRaises(ValueError):slop.project_reports(self.conn,self.pid,self.scope,self.x)
        with self.assertRaises(ValueError):self.record()
        self.assertIsNone(self.conn.execute("SELECT value FROM meta WHERE key=?",(reports.MARKER,)).fetchone())

    def test_real_cli_record_requires_reviewed_policy_and_chooses_project(self):
        raw,digest=self.policy();path=self.root/"reviewed-policy.json";path.write_bytes(raw)
        cmd=[sys.executable,"-m","agenthq.anti_slop","--workspace-db",str(self.db),"--policy",str(path),"--sha256",digest]
        env={"PATH":os.defpath,"HOME":str(self.root),"PYTHONPATH":str(ROOT),"PYTHONDONTWRITEBYTECODE":"1",
             "AGENTHQ_DB":str(self.root/"never.sqlite")}
        observed=subprocess.run(cmd,cwd=self.repo,env=env,capture_output=True,timeout=25)
        self.assertEqual(observed.returncode,1);self.assertFalse(reports._ready(self.conn))
        saved=subprocess.run(cmd+["--record-reviewed"],cwd=self.repo,env=env,capture_output=True,timeout=25)
        self.assertEqual(saved.returncode,1,saved.stderr.decode());row=json.loads(saved.stdout)
        self.assertFalse(row["deduplicated"]);self.assertEqual(row["report"],json.loads(observed.stdout))
        view=slop.project_reports(self.conn,self.pid,self.scope,self.x)
        self.assertEqual(view["current"][0]["id"],row["observation_id"])
        denied=subprocess.run(cmd+["--record-reviewed"],cwd=self.root,env=env,capture_output=True,timeout=10)
        self.assertEqual(denied.returncode,2);self.assertEqual(denied.stdout,b"")
        self.assertFalse((self.root/"never.sqlite").exists());self.assertEqual(self.git("status","--porcelain"),b"")


if __name__=="__main__":
    unittest.main()
