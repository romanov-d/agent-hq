"""Private trace opt-in through real local Git/SQLite fixture and Playwright."""
from copy import deepcopy
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

import test_journey_gate as fixture
from agenthq import qa_cli,qa_journey_trace,review_packet

ROOT=Path(__file__).resolve().parents[1]
MATRIX=[{"browser":"chromium","width":1280,"height":900,"theme":"light"},{"browser":"webkit","width":390,"height":844,"theme":"dark"}]


def fixture_env(root):
    # No provider/account environment; local pinned tool/cache paths only.
    env={"PATH":os.environ.get("PATH",os.defpath),"HOME":str(root),"TMPDIR":str(root),"CODEX_HOME":str(root/"unused-codex"),
         "AGENTHQ_DB":str(root/"db"),"PYTHONDONTWRITEBYTECODE":"1","LC_ALL":"C",
         "GIT_CONFIG_NOSYSTEM":"1","GIT_CONFIG_GLOBAL":os.devnull,"GIT_TERMINAL_PROMPT":"0","GIT_ALLOW_PROTOCOL":""}
    for key in ("PLAYWRIGHT_MODULE","PLAYWRIGHT_BROWSERS_PATH","HS_TRACE_VIEWER_SCREENSHOT"):
        if key in os.environ:env[key]=os.environ[key]
    return env


class JourneyTrace(unittest.TestCase):
    setUp=fixture.JourneyGate.setUp
    git=fixture.JourneyGate.git
    prepare=fixture.JourneyGate.prepare
    init=fixture.JourneyGate.init
    manifest=fixture.JourneyGate.manifest
    declare=fixture.JourneyGate.declare
    verify=fixture.JourneyGate.verify
    packet=fixture.JourneyGate.packet

    def scenario(self):
        inner=deepcopy(fixture.JOURNEY);inner["matrix"]=MATRIX;return inner

    def test_refused_without_both_consents_or_private_destination(self):
        self.init();self.prepare(files={"status.js":fixture.GREEN});m=self.manifest(inner=self.scenario())
        with patch.object(qa_journey_trace.qa_journey,"run") as runner:
            for opts in ({},{"allow_execute":True},{"allow_private_trace":True}):
                with self.assertRaises(ValueError):qa_journey_trace.collect(self.conn,self.aid,*m,self.root/"denied",**opts)
            self.assertFalse((self.root/"denied").exists());runner.assert_not_called()
            public=self.root/"public";public.mkdir()
            public.chmod(0o755)  # Exercise the rejection even under an owner-only umask.
            with self.assertRaises(ValueError):qa_journey_trace.collect(self.conn,self.aid,*m,public/"denied",allow_execute=True,allow_private_trace=True)
            runner.assert_not_called();self.assertFalse((public/"denied").exists())
            with self.assertRaises(ValueError):qa_journey_trace.collect(self.conn,self.aid,*m,self.repo/"denied",allow_execute=True,allow_private_trace=True)
            runner.assert_not_called()

    def test_trace_cli_has_no_gate_binding_option(self):
        import argparse
        parser=argparse.ArgumentParser();qa_cli.configure(parser.add_subparsers(dest="command",required=True))
        args=parser.parse_args(["qa","trace","1","manifest.json","--sha256","a"*64,"--output","/private/fixture/new","--allow-execute","--allow-private-trace"])
        self.assertTrue(args.allow_execute and args.allow_private_trace)
        with self.assertRaises(SystemExit):parser.parse_args(["qa","trace","1","manifest.json","--sha256","a"*64,"--output","/private/fixture/new","--bind-gate"])

    def test_missing_runtime_trace_is_incomplete_and_never_binds(self):
        import shutil
        self.init();self.prepare(files={"status.js":fixture.GREEN});m=self.manifest(inner=self.scenario());self.declare(m)
        self.assertEqual(self.verify()["status"],"verified")
        real=shutil.which
        with patch.object(qa_journey_trace.qa_journey.shutil,"which",side_effect=lambda name:None if name=="node" else real(name)):
            value=qa_journey_trace.collect(self.conn,self.aid,*m,self.root/"no-node",allow_execute=True,allow_private_trace=True)
        self.assertEqual(value["journey_receipt"]["result"]["status"],"incomplete")
        self.assertEqual(value["trace_receipt"]["status"],"incomplete")
        self.assertTrue(all(x["status"]=="incomplete" for x in value["trace_receipt"]["cases"]))
        self.assertFalse(list((self.root/"no-node").rglob("trace.zip")))
        self.assertEqual(self.packet()["journey_gate"]["status"],"incomplete")

    @unittest.skipUnless(os.environ.get("AGENTHQ_TEST_PRIVATE_JOURNEY_TRACE")=="1","explicit local browser/trace consent for disposable fixture")
    def test_actual_cli_trace_and_check(self):
        import json,sys
        self.init();self.prepare(files={"status.js":fixture.GREEN});m=self.manifest();self.declare(m)
        self.assertEqual(self.verify()["status"],"verified")
        env=fixture_env(self.root)
        command=[sys.executable,str(ROOT/"bin"/"agent-hq"),"qa"]
        output=self.root/"cli-trace"
        native=subprocess.run([*command,"trace",str(self.aid),str(m[0]),"--sha256",m[1],"--output",str(output),"--allow-execute","--allow-private-trace"],env=env,capture_output=True,text=True,timeout=140)
        self.assertEqual(native.returncode,0,native.stderr);value=json.loads(native.stdout)
        trace=value["trace_receipt"];self.assertEqual(trace["status"],"recorded");self.assertEqual(len(trace["cases"]),2)
        check=subprocess.run([*command,"trace-check",str(output),"--receipt-sha256",trace["trace_receipt_sha256"]],env=env,capture_output=True,text=True,timeout=30)
        self.assertEqual(check.returncode,0,check.stderr);self.assertEqual(json.loads(check.stdout),trace)
        self.assertEqual(self.packet()["journey_gate"]["status"],"incomplete")

    @unittest.skipUnless(os.environ.get("AGENTHQ_TEST_PRIVATE_JOURNEY_TRACE")=="1","explicit local browser/trace consent for disposable fixture")
    def test_actual_private_trace_red_green_reintroduced_and_no_default_trace(self):
        self.init()
        for label,script,expected in (("baseline",fixture.GREEN,"pass"),("red",fixture.RED,"fail"),("fixed",fixture.GREEN,"pass"),("recurrence",fixture.RED,"fail")):
            with self.subTest(revision=label):
                self.prepare(files={"status.js":script,"README.md":"Ordinary local fixture revision "+label})
                m=self.manifest(inner=self.scenario(),name=label+"-manifest");self.declare(m)
                self.assertEqual(self.verify()["status"],"verified")
                output=self.root/label;value=qa_journey_trace.collect(self.conn,self.aid,*m,output,allow_execute=True,allow_private_trace=True)
                receipt=value["journey_receipt"];trace=value["trace_receipt"]
                self.assertEqual(receipt["result"]["status"],expected)
                self.assertEqual(trace["status"],"recorded",trace)
                self.assertEqual(trace["journey_receipt_sha256"],receipt["receipt_sha256"])
                self.assertEqual(trace["head"],self.sha);self.assertEqual(len(trace["cases"]),4)
                self.assertEqual([x["journey_status"] for x in trace["cases"]],["pass","pass",expected,expected])
                self.assertTrue(all(x["status"]=="recorded" and x["artifact"]["bytes"]>0 for x in trace["cases"]))
                for case in trace["cases"]:
                    p=output/case["relative_file"];self.assertEqual(qa_journey_trace.zip_evidence(p),case["artifact"])
                    self.assertFalse((p.parent/"trace-work").exists());self.assertEqual(p.stat().st_mode&0o077,0)
                self.assertEqual(qa_journey_trace.inspect(self.conn,output,trace["trace_receipt_sha256"]),trace)
                # Supplemental trace and journey do not bind mandatory evidence.
                packet=self.packet();self.assertEqual(packet["journey_gate"]["status"],"incomplete")
                self.assertEqual(packet["verdict"],"incomplete")
                self.assertNotIn("trace.zip",str(packet));self.assertNotIn("trace_receipt_sha256",str(packet));self.assertNotIn("trace.zip",str(receipt))
                if label=="red":
                    # Open the actual upstream local trace viewer in a fresh
                    # headless context, not a reconstruction or owner's browser.
                    from shutil import which
                    case=trace["cases"][2];p=output/case["relative_file"]
                    viewer=subprocess.run([which("node"),str(ROOT/"tests"/"private_journey_trace_viewer.cjs"),str(p)],
                                          check=False,capture_output=True,text=True,timeout=45,env=fixture_env(self.root))
                    self.assertEqual(viewer.returncode,0,viewer.stderr);self.assertIn('Native Trace Viewer loaded',viewer.stdout)
                    data=p.read_bytes();p.write_bytes(data+b"x")
                    try:
                        with self.assertRaises(ValueError):qa_journey_trace.inspect(self.conn,output,trace["trace_receipt_sha256"])
                    finally:p.write_bytes(data)
                    self.assertEqual(qa_journey_trace.inspect(self.conn,output,trace["trace_receipt_sha256"]),trace)
                if label=="fixed":
                    normal=self.root/"normal-no-trace"
                    result=qa_cli.collect(self.conn,self.aid,"journey",*m,normal,allow_execute=True,bind=True)
                    self.assertEqual(result["result"]["status"],"pass")
                    self.assertEqual(self.packet()["verdict"],"pass")
                    self.assertFalse(list(normal.rglob("trace.zip")));self.assertFalse(list(normal.rglob("native-trace.json")))
                    self.assertFalse((normal/"trace-receipt.json").exists())
