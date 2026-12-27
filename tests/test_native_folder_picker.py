import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from agenthq import native_folder_picker as picker, server


class NativeFolderTests(unittest.TestCase):
    def test_exact_native_invocation_returns_folder_no_import(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);root=Path(tmp.name).resolve()/'repo with spaces';root.mkdir()
        with mock.patch.object(picker,'available',return_value=True),mock.patch.object(picker.subprocess,'run',return_value=subprocess.CompletedProcess([],0,(str(root)+'/\n').encode())) as run:
            with mock.patch.object(server.core,'connect',side_effect=AssertionError('folder picker must not open workspace database')):
                result=server.do_action({'action':'project_choose_folder'})
        self.assertEqual(result,{'status':'selected','path':str(root),'native':True})
        args,kw=run.call_args;self.assertEqual(args[0],[picker._OSASCRIPT,'-e',picker._SCRIPT]);self.assertNotIn(str(root),picker._SCRIPT);self.assertEqual(kw['timeout'],120);self.assertNotIn('shell',kw)
    def test_no_arbitrary_path_script_parameters(self):
        for extra in ({'path':'/tmp'},{'script':'bad'},{'args':['x']}):
            with mock.patch.object(picker,'choose_folder',side_effect=AssertionError('must not launch')):
                with self.assertRaises(ValueError):server.do_action({'action':'project_choose_folder',**extra})
    def test_cancel_unavailable_and_timeout_do_not_import(self):
        with mock.patch.object(picker,'available',return_value=False):self.assertEqual(picker.choose_folder()['status'],'unavailable')
        with mock.patch.object(picker,'available',return_value=True):
            with mock.patch.object(picker.subprocess,'run',return_value=subprocess.CompletedProcess([],0,b'\n')):self.assertEqual(picker.choose_folder()['status'],'cancelled')
            with mock.patch.object(picker.subprocess,'run',side_effect=subprocess.TimeoutExpired([],120)):self.assertEqual(picker.choose_folder()['status'],'unavailable')
            with mock.patch.object(picker.subprocess,'run',return_value=subprocess.CompletedProcess([],0,b'not/absolute\n')):self.assertEqual(picker.choose_folder()['status'],'unavailable')
            with mock.patch.object(picker.subprocess,'run',return_value=subprocess.CompletedProcess([],0,b'/tmp\x00\n')):self.assertEqual(picker.choose_folder()['status'],'unavailable')
    def test_only_one_dialog_in_flight(self):
        with mock.patch.object(picker,'available',return_value=True),mock.patch.object(picker.subprocess,'run',side_effect=AssertionError('busy must not launch')):
            self.assertTrue(picker._BUSY.acquire(blocking=False))
            try:self.assertEqual(picker.choose_folder()['status'],'busy')
            finally:picker._BUSY.release()


    def test_packaged_or_uncertain_git_never_opens_legacy_dialog(self):
        from agenthq import bundled_git
        for resolver in [mock.Mock(return_value=object()),
                         mock.Mock(side_effect=bundled_git.BundleError('changed'))]:
            with self.subTest(),mock.patch.object(picker.sys,'platform','darwin'),mock.patch.object(bundled_git,'resolve',resolver),mock.patch.object(picker.subprocess,'run',side_effect=AssertionError('unexpected dialog')):
                self.assertFalse(picker.available())
                self.assertEqual(picker.choose_folder(),{'status':'unavailable','path':None,'native':False})

    def test_legacy_picker_does_not_canonicalize_alias_or_nonexact_selection(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp).resolve();real=base/'real';real.mkdir();alias=base/'alias';alias.symlink_to(real,target_is_directory=True)
            for raw in [str(alias)+'/',str(alias)+'/../real',str(base)+'/./real',
                        str(real)+'//',str(real)+'/\n',str(real)+'/\r','/']:
                with self.subTest(raw=raw),mock.patch.object(picker,'available',return_value=True),mock.patch.object(picker.subprocess,'run',return_value=subprocess.CompletedProcess([],0,(raw+'\n').encode())):
                    self.assertEqual(picker.choose_folder(),{'status':'unavailable','path':None,'native':True})
