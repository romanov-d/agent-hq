"""No real provider, external requests, denied signals or browser install needed."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from agenthq import owned_lifecycle, providers, qa_browser


class ProviderCapture(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home=Path(temp.name).resolve()
        self.binary=self.home/"fixture"

    def fixture(self,body):
        self.binary.write_text("#!"+sys.executable+"\n"+body)
        self.binary.chmod(0o700)

    def test_inherited_stdout_is_drained_to_eof_before_reporting_flags(self):
        self.fixture("""import os,sys,time
if sys.argv[1:] == ["--version"]:
    print("fixture 1.2.3")
else:
    os.write(1,b"--json\\n")
    if os.fork()==0:
        time.sleep(.25)
        os.write(1,b"--model\\n")
    os._exit(0)
""")
        with patch.object(owned_lifecycle,"stop_group",side_effect=AssertionError("no stop on natural EOF")):
            r=providers.probe("codex",str(self.binary))
        self.assertEqual(r["status"],"metadata_observed",r)
        self.assertTrue(r["flags"]["json"] and r["flags"]["model"])

    def test_incomplete_stream_never_promoted_by_zero_exit_and_prefix(self):
        self.fixture("""import os,sys,time
if sys.argv[1:] == ["--version"]:
    print("fixture 1.2.3")
else:
    os.write(1,b"--json\\n")
    if os.fork()==0:time.sleep(.7)
    os._exit(0)
""")
        # Finite fixture: model a successful stop by observing/reaping only our
        # short-lived leader. The inherited writer exits naturally on its timer.
        def finite_stop(p):
            return owned_lifecycle.reap_exit(p,owned_lifecycle.wait_exit(p,2),2)
        with patch.object(providers,"_PROBE_TIMEOUT",.4), patch.object(owned_lifecycle,"stop_group",side_effect=finite_stop) as stop:
            r=providers.probe("codex",str(self.binary))
        self.assertEqual(r["status"],"probe_incomplete",r)
        self.assertEqual(r["reason"],"metadata_output_timeout")
        self.assertEqual(r["flags"],{})
        stop.assert_called_once()

    def test_unrecognized_version_does_not_advertise_help_flags(self):
        self.fixture('import sys\nprint("unknown" if sys.argv[1]=="--version" else "--json")')
        r=providers.probe("codex",str(self.binary))
        self.assertEqual((r["status"],r["flags"]),("probe_incomplete",{}))

    def test_nonzero_drops_all_flags(self):
        self.fixture("""import sys
print("1.2.3" if sys.argv[1]=="--version" else "--json")
sys.exit(0 if sys.argv[1]=="--version" else 2)
""")
        r=providers.probe("codex",str(self.binary))
        self.assertEqual((r["status"],r["reason"],r["flags"]),("probe_incomplete","metadata_nonzero_exit",{}))

    def test_output_cap_plus_uncertain_cleanup_never_returns_partial_flags(self):
        self.fixture('print("fixture 1.2.3 --json " * 20)')
        def uncertain(p):
            # No actual signal; reap finite test process, then inject failure.
            p.wait(timeout=2)
            raise owned_lifecycle.LifecycleError("fixture cleanup unconfirmed")
        with patch.object(providers,"_PROBE_LIMIT",10), patch.object(owned_lifecycle,"stop_group",side_effect=uncertain) as stop:
            r=providers.probe("codex",str(self.binary))
        self.assertEqual((r["reason"],r["flags"]),("metadata_cleanup_unconfirmed",{}))
        stop.assert_called_once()


class BrowserExecution(unittest.TestCase):
    def test_actual_direct_child_exit_no_signal(self):
        with patch.object(owned_lifecycle,"stop_group",side_effect=AssertionError("must not signal")):
            rc=qa_browser.execute([sys.executable,"-I","-c","raise SystemExit(1)"],{},str(Path.cwd()))
        self.assertEqual(rc,1)

    def test_timeout_checks_stop_outcome_no_retry_no_unbounded_wait(self):
        for uncertain in (False,True):
            child=Mock()
            with self.subTest(uncertain=uncertain), patch.object(qa_browser.subprocess,"Popen",return_value=child), \
                 patch.object(owned_lifecycle,"wait_exit",side_effect=subprocess.TimeoutExpired("fixture",1)), \
                 patch.object(owned_lifecycle,"stop_group",side_effect=owned_lifecycle.LifecycleError("denied") if uncertain else None) as stop:
                with self.assertRaises(qa_browser._BrowserIncomplete) as ctx:
                    qa_browser.execute(["fixture"],{},".")
                self.assertEqual(ctx.exception.stop_matrix,uncertain)
                stop.assert_called_once_with(child)
                child.wait.assert_not_called()

    def test_identity_loss_does_not_attempt_signal(self):
        with patch.object(qa_browser.subprocess,"Popen"), \
             patch.object(owned_lifecycle,"wait_exit",side_effect=owned_lifecycle.LifecycleError("uncertain")), \
             patch.object(owned_lifecycle,"stop_group") as stop:
            with self.assertRaisesRegex(qa_browser._BrowserIncomplete,"unconfirmed"):
                qa_browser.execute(["fixture"],{},".")
            stop.assert_not_called()

    def run_matrix(self, execute):
        case={"browser":"chromium","width":390,"height":844,"theme":"light"}
        spec={"schema":"agenthq.qa.browser/1","entry":"index.html","files":["index.html"],"matrix":[case,{**case,"width":500}]}
        with tempfile.TemporaryDirectory() as tmp, patch.object(qa_browser,"bundle",return_value=({},[])), \
             patch.object(qa_browser.shutil,"which",return_value="fixture"), patch.object(qa_browser,"ThreadingHTTPServer") as server, \
             patch.object(qa_browser,"execute",side_effect=execute) as calls:
            server.return_value.__enter__.return_value.server_port=12345
            r=qa_browser.run({"repo":"fixture","base":"a"*40,"head":"b"*40},spec,Path(tmp))
            return r,calls.call_count

    def test_uncertain_case_aborts_matrix_and_returns_no_evidence(self):
        r,n=self.run_matrix(qa_browser._BrowserIncomplete("browser cleanup unconfirmed",stop_matrix=True))
        self.assertEqual((n,r["status"]),(1,"incomplete"))
        self.assertTrue(all(x["status"]=="incomplete" for side in ("baseline","candidate") for x in r[side]["cases"]))
        self.assertEqual(r["candidate"]["cases"][0]["reason"],"not started after browser lifecycle uncertainty")

    def test_abnormal_native_exit_ignores_even_existing_report(self):
        def incomplete(args,*rest):
            dest=Path(args[args.index("--output")+1]);dest.mkdir()
            (dest/"report.json").write_text("deliberately invalid; must never be parsed")
            return 3
        r,n=self.run_matrix(incomplete)
        self.assertEqual((n,r["status"]),(4,"incomplete"))
        self.assertTrue(all("report_sha256" not in x for side in ("baseline","candidate") for x in r[side]["cases"]))


if __name__=="__main__":
    unittest.main()
