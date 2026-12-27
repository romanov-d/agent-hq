import contextlib
import io
import unittest
from unittest.mock import patch

from agenthq import core, doctor


class DoctorSummary(unittest.TestCase):
    def inspect(self, git_available):
        with contextlib.closing(core.connect(":memory:")) as conn, \
                patch.object(doctor.sys, "platform", "darwin"), \
                patch.object(doctor.shutil, "which", return_value="/usr/bin/test" if git_available else None), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            result = doctor.run(conn)
        return result, output.getvalue()

    def test_warnings_do_not_claim_worker_readiness_or_request_install(self):
        code, text = self.inspect(True)
        self.assertEqual(code, 0)
        self.assertIn("Background worker cleanup", text)
        self.assertIn("warnings", text)
        self.assertNotIn("All good", text)
        self.assertNotIn("run agent-hq install", text)

    def test_failure_overrides_warning_summary(self):
        code, text = self.inspect(False)
        self.assertEqual(code, 1)
        self.assertIn("Setup needs attention", text)
        self.assertNotIn("Local checks passed", text)
