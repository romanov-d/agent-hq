import os
import unittest
from unittest.mock import patch
from agenthq import bundled_git, project_picker


class PickerGitAuthority(unittest.TestCase):
    def test_checked_bundle_owns_binary_helpers_and_environment(self):
        rt=bundled_git.Runtime('/private/example/bin/git','/private/example/helpers','/private/example/templates')
        with patch.object(bundled_git,'resolve',return_value=rt),patch.object(project_picker.shutil,'which',side_effect=AssertionError('ambient PATH used')),patch.object(project_picker.subprocess,'run') as run:
            project_picker._git('/isolated','rev-parse','--show-toplevel')
        args,kw=run.call_args
        self.assertEqual(args[0],[rt.binary,'-C','/isolated','rev-parse','--show-toplevel'])
        self.assertEqual(kw['env']['GIT_EXEC_PATH'],rt.exec_path)
        self.assertEqual(kw['env']['GIT_TEMPLATE_DIR'],rt.templates)
        self.assertEqual(kw['env']['GIT_ALLOW_PROTOCOL'],'')
        self.assertEqual(kw['env']['GIT_CONFIG_GLOBAL'],os.devnull)

    def test_invalid_bundle_never_invokes_or_falls_back(self):
        with patch.object(bundled_git,'resolve',side_effect=bundled_git.BundleError()),patch.object(project_picker.shutil,'which',side_effect=AssertionError('fallback')),patch.object(project_picker.subprocess,'run',side_effect=AssertionError('execution')):
            with self.assertRaises(bundled_git.BundleError):
                project_picker._git('/isolated','symbolic-ref','HEAD')

    def test_source_mode_preserves_original_system_git(self):
        with patch.object(bundled_git,'resolve',return_value=None),patch.object(project_picker.shutil,'which',return_value='/source-mode/git'),patch.object(project_picker.subprocess,'run') as run:
            project_picker._git('/isolated','rev-parse','--show-toplevel')
        self.assertEqual(run.call_args.args[0][0],'/source-mode/git')
        self.assertNotIn('GIT_EXEC_PATH',run.call_args.kwargs['env'])
