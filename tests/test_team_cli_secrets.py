import getpass
import sys
import unittest
import warnings
from unittest.mock import patch

from agenthq import team_cli_secrets


class HiddenInputTests(unittest.TestCase):
    def test_getpass_fallback_warning_denied_before_input(self):
        with patch.object(sys.stdin,'isatty',return_value=True):
            def fallback(_):
                warnings.warn('potential terminal echo',getpass.GetPassWarning)
                raise AssertionError('must reject before fallback input')
            with patch.object(getpass,'getpass',side_effect=fallback):
                with self.assertRaisesRegex(ValueError,'private input unavailable'):
                    team_cli_secrets.read()
