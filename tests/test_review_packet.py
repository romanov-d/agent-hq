"""Review gate, real Git/SQLite/proof and export. All inputs are disposable and synthetic."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch
import test_proof as fixture
from agenthq import mission, run_monitor, review_packet as rp, review_ui
from agenthq.review_git import diff, readiness
from agenthq.review_reports import canonical, digest, summarize

ROOT=Path(__file__).resolve().parents[1]


def read_native(path):
    return (ROOT/"docs/examples/toolchain"/path).read_bytes()


class Review(unittest.TestCase):
    setUp=fixture.Proof.setUp
    git=fixture.Proof.git
    prepare=fixture.Proof.prepare
    verify=fixture.Proof.verify

    def init(self, kinds=(), failing=False):
        self.base=self.git(self.repo,"rev-parse","HEAD")
        mission.pin_base(self.conn,self.mid,self.base)
        self.prepare(test="self.fail('fixture')" if failing else "self.assertTrue(True)",
                     files={"ui.html":"<h1>Synthetic sample</h1>","private.env":"PRIVATE_FIXTURE_ONLY=1",
                            "section/<sample>.txt":"local fixture only"})
        if kinds is not None: rp.declare(self.conn,self.aid,kinds)
        return rp.context(self.conn,self.aid)

    def supersede_fixture(self):
        # A normal verified task cannot be requeued. Simulate an imported ledger
        # that intentionally kept historical success when starting a new attempt.
        with self.conn:
            self.conn.execute("UPDATE mission_tasks SET status='failed' WHERE id=?",(self.tid,))
        mission.requeue(self.conn,self.tid)
        job=mission.claim_next(self.conn,self.mid,"new-worker")
        aid=job["attempt_id"]
        old=self.sha
        (self.tree/"ui.html").write_text("<h1>New synthetic candidate</h1>")
        self.git(self.tree,"add",".")
        self.git(self.tree,"commit","-qm","new candidate")
        sha=self.git(self.tree,"rev-parse","HEAD")
        # No execution is authorized on the old worktree; preserve the exact
        # commits but only record the next attempt's review checkpoint.
        mission.checkpoint(self.conn,self.tid,job["lease_token"],sha,str(self.tree))
        mission.finish_attempt(self.conn,self.tid,job["lease_token"],"review")
        return aid,sha,old

    def test_historical_success_is_not_current_or_green(self):
        self.init();self.verify()
        before=run_monitor.handoff(self.conn,self.tid,self.aid)
        self.assertTrue(before["proof_current"]);self.assertFalse(before["historical"])
        aid,sha,old=self.supersede_fixture()
        previous=run_monitor.handoff(self.conn,self.tid,self.aid)
        self.assertTrue(previous["historical"])
        self.assertFalse(previous["proof_current"])
        e=previous["evidence"][0];self.assertTrue(e["passed"]);self.assertTrue(e["historical"]);self.assertFalse(e["proof_current"])
        self.assertEqual(e["sha"],old)
        self.assertTrue(rp.packet(self.conn,self.aid)["historical"])
        self.assertEqual(rp.packet(self.conn,self.aid)["verdict"],"incomplete")
        current=run_monitor.handoff(self.conn,self.tid,aid)
        self.assertEqual(current["checkpoint_sha"],sha);self.assertFalse(current["historical"])
        self.assertFalse(current["proof_current"]);self.assertEqual(current["evidence"],[])
        self.assertEqual(mission.get_mission(self.conn,self.mid)["verified_count"],0)
        self.assertEqual(rp.packet(self.conn,aid)["tests"]["status"],"unknown")

    def test_stale_sha_handoff_preserves_raw_record_without_current_proof(self):
        self.init();self.verify()
        with self.conn:
            self.conn.execute("UPDATE mission_attempts SET checkpoint_sha=? WHERE id=?",(self.base,self.aid))
        stale=run_monitor.handoff(self.conn,self.tid,self.aid)
        self.assertFalse(stale["historical"]);self.assertFalse(stale["proof_current"])
        self.assertTrue(stale["evidence"][0]["historical"])
        self.assertFalse(stale["evidence"][0]["proof_current"])
        self.assertEqual(mission.get_mission(self.conn,self.mid)["verified_count"],0)

    def test_exact_git_readiness_and_diff(self):
        self.init()
        ss=readiness(self.repo,self.sha)["categories"]
        self.assertEqual(len(ss),9)
        self.assertEqual({s["category"] for s in ss if s["state"]=="observed"},{"tests","documentation"})
        self.assertEqual(self.git(self.repo,"rev-parse",self.sha+":README.md"),next(s for s in ss if s["category"]=="documentation")["anchors"][0]["blob"])
        rows={r["path"]:r for r in diff(self.repo,self.base,self.sha,True)["files"]}
        self.assertEqual(rows["ui.html"]["additions"],1)
        self.assertIn("@@",rows["ui.html"]["hunks"])
        self.assertIn("omitted",rows["private.env"])
        self.assertNotIn("hunks",rows["private.env"])
        self.assertRaises(ValueError,readiness,self.repo,"HEAD")
        self.assertRaises(ValueError,readiness,self.repo,rows["ui.html"]["after"])

    def test_note_exact_blob_and_no_transfer_or_export(self):
        self.init()
        oid=self.git(self.repo,"rev-parse",self.sha+":ui.html")
        note=dict(head=self.sha,path="ui.html",blob=oid,line=1,message="review <synthetic marker>")
        rp.add_note(self.conn,self.aid,**note)
        self.assertIn(b"review &lt;synthetic marker&gt;",review_ui.dashboard(self.conn,self.aid))
        self.assertNotIn("synthetic marker",canonical(rp.packet(self.conn,self.aid)).decode())
        self.assertEqual(rp.notes(self.conn,self.aid,self.base),[])
        for key,bad in (("blob","0"*40),("head",self.base),("line",45)):
            with self.assertRaises(ValueError):rp.add_note(self.conn,self.aid,**dict(note,**{key:bad}))

    def test_gate_requires_declared_checks_and_current_attempt(self):
        self.init(kinds=None)
        self.assertEqual(rp.packet(self.conn,self.aid)["verdict"],"incomplete")
        self.verify()
        self.assertEqual(rp.packet(self.conn,self.aid)["verdict"],"incomplete")
        rp.declare(self.conn,self.aid,[])
        good=rp.packet(self.conn,self.aid)
        self.assertEqual(good["verdict"],"pass")
        self.assertNotIn("PRIVATE_FIXTURE_ONLY",canonical(good).decode())
        self.assertTrue(all(i["output_sha256"] for i in good["tests"]["runs"]))
        self.assertRegex(good["tests"]["runs"][0]["version"],r"Python [0-9]")
        # Replacing a checkpoint can never inherit the old proof.
        self.conn.execute("UPDATE mission_attempts SET checkpoint_sha=? WHERE id=?",(self.base,self.aid))
        with self.assertRaisesRegex(ValueError,"stale"): rp.packet(self.conn,self.aid)

    def test_red_gate_wont_be_green(self):
        self.init(failing=True); self.verify()
        self.assertEqual(rp.packet(self.conn,self.aid)["verdict"],"fail")
        with self.assertRaises(ValueError):rp.declare(self.conn,self.aid,["security"])

    def test_partial_security_with_known_findings_is_red(self):
        c=self.init(kinds=["security"]);self.verify()
        sample={"schema":1,"source_sha":self.sha,"snapshot_files":3,"status":"not_verified",
                "known_findings":2,"scanners":[
                    {"name":"gitleaks","status":"findings","findings":2,"version":"8.30.1","scope":"NOT_EXPORT_FIXTURE"},
                    {"name":"semgrep","status":"not_verified","findings":None},
                    {"name":"osv-scanner","status":"not_verified","findings":None}]}
        p=self.root/"partial.json";raw=canonical(sample);p.write_bytes(raw)
        record=rp.import_report(self.conn,self.aid,"security",p,digest(raw),self.sha,fixture=True)
        self.assertEqual((record["observed"],record["coverage"],record["known_findings"]),("fail","incomplete",2))
        self.assertEqual({x["name"]:x["status"] for x in record["scanners"]},
                         {"gitleaks":"findings","semgrep":"not_verified","osv-scanner":"not_verified"})
        packet=rp.packet(self.conn,self.aid)
        self.assertEqual(packet["verdict"],"fail")
        self.assertNotIn("NOT_EXPORT_FIXTURE",str(packet))
        self.assertIn("Known findings: 2",review_ui.page(packet))
        self.assertIn("Coverage: incomplete",review_ui.page(packet))

    def test_security_native_fixture_binding_and_forgery(self):
        ctx=self.init(kinds=["security"])
        # Real Native v0.6 fixture shape; remap its test SHA, explicitly synthetic.
        reference=json.loads((ROOT/"docs/examples/toolchain/security-report.json").read_text())["after"]
        def write(obj):
            raw=canonical(obj);p=self.root/"report.json";p.write_bytes(raw);return p,digest(raw)
        p,h=write(reference)
        with self.assertRaisesRegex(ValueError,"another checkpoint"):rp.import_report(self.conn,self.aid,"security",p,h,self.sha,True)
        reference["source_sha"]=self.sha;p,h=write(reference)
        with self.assertRaisesRegex(ValueError,"digest mismatch"):rp.import_report(self.conn,self.aid,"security",p,"0"*64,self.sha)
        original=rp.import_report(self.conn,self.aid,"security",p,h,self.sha,True)
        self.assertEqual(original["origin"],"fixture");self.assertEqual(original["observed"],"pass")
        self.verify();self.assertEqual(rp.packet(self.conn,self.aid)["verdict"],"incomplete")
        reference["scanners"][0]["evidence"]["timed_out"]=True
        raw=canonical(reference)
        with self.assertRaises(ValueError):summarize("security",raw,digest(raw),ctx)
        with self.assertRaisesRegex(ValueError,"already bound"):rp.import_report(self.conn,self.aid,"security",p,h,self.sha)
        with self.assertRaisesRegex(ValueError,"permission"):rp.collect(self.conn,self.aid,"security")

    def test_recheck_exports_before_and_after_tampering(self):
        self.init();self.verify()
        p=self.root/"export.json";packet=rp.packet(self.conn,self.aid);p.write_bytes(canonical(packet))
        fresh=self.root/"checkout";self.git(self.repo,"worktree","add","--detach","--quiet",str(fresh),self.sha)
        self.assertEqual(rp.recheck(self.conn,self.aid,p,fresh),"pass")
        md=review_ui.markdown(packet);html=review_ui.page(packet)
        self.assertIn("Declared test plan",md)
        self.assertNotIn("<sample>.txt",html);self.assertIn("&lt;sample&gt;.txt",html)
        packet["verdict"]="fail";p.write_bytes(canonical(packet))
        with self.assertRaisesRegex(ValueError,"differs"):rp.recheck(self.conn,self.aid,p,fresh)

    def test_visual_report_missing_document_is_rejected(self):
        c=self.init(kinds=["visual"]);raw=read_native("visual/chromium-after.json")
        with self.assertRaisesRegex(ValueError,"document does not match"):summarize("visual",raw,digest(raw),c,
            document="ui.html",screenshot=ROOT/"docs/examples/toolchain/visual/after.png")
        with self.assertRaisesRegex(ValueError,"static|committed HTML"):summarize("visual",raw,digest(raw),c)

    def test_native_crash_import_and_matrix_coverage(self):
        from test_crash_lab import CrashLabTests
        from agenthq.crash_lab import run_manifest
        maker=CrashLabTests();maker.setUp();self.addCleanup(maker.doCleanups)
        maker.setup_custom()
        native=run_manifest(maker.manifest_path,allow_execute=True)
        checks={v["variant"]:v["sha"] for v in native["producer_checks"]}
        ctx=dict(base=checks["base"],head=checks["head"])
        raw=canonical(native)
        self.assertEqual(summarize("crash",raw,digest(raw),ctx)["observed"],"fail")
        native["rows"].pop()
        raw=canonical(native)
        with self.assertRaisesRegex(ValueError,"missing matrix"):summarize("crash",raw,digest(raw),ctx)

    def test_local_visual_capture_when_explicitly_requested(self):
        if not os.environ.get("AGENTHQ_TEST_REVIEW_VISUAL"):self.skipTest("explicit opt-in for real local browser")
        self.init(kinds=["visual"]);self.verify()
        manifest=self.root/"capture.json"
        manifest.write_text(json.dumps({"schema":1,"browser":"chromium","width":390,"height":844,"theme":"dark"}))
        a=rp.collect(self.conn,self.aid,"visual",allow_execute=True,manifest=manifest,document="ui.html")
        self.assertEqual(a["observed"],"pass")
        self.assertEqual(a["origin"],"local_runner")
        self.assertEqual(rp.packet(self.conn,self.aid)["verdict"],"pass")

    def test_cli_and_dashboard(self):
        self.init();self.verify()
        env=dict(os.environ,AGENTHQ_DB=str(self.root/"db"),PYTHONDONTWRITEBYTECODE="1")
        ret=subprocess.run([sys.executable,str(ROOT/"bin/agent-hq"),"review","export",str(self.aid)],
                capture_output=True,text=True,env=env)
        self.assertEqual(ret.returncode,0,ret.stderr);self.assertEqual(json.loads(ret.stdout)["head"],self.sha)
        page=review_ui.dashboard(self.conn,self.aid)
        self.assertIn(b"@@",page);self.assertNotIn(b"PRIVATE_FIXTURE_ONLY",page)


if __name__=="__main__": unittest.main()
