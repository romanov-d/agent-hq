"""The loopback diagnostics never configure network access or authorize agents."""
from contextlib import closing
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agenthq import core, providers, server


class ModeReadinessTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(prefix='agenthq-mode-')
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.root.chmod(0o700)
        self.db=self.root/'workspace.sqlite'
        old=os.umask(0o077)
        try:self.conn=core.connect(str(self.db))
        finally:os.umask(old)
        self.addCleanup(self.conn.close)
        self.db.chmod(0o600)

    def test_readiness_is_local_and_does_not_save_mode(self):
        before=self.db.read_bytes()
        def detected(cmd):
            return '/synthetic/'+cmd if cmd in ('git','codex','opencode') else None
        with mock.patch.object(providers.shutil,'which',side_effect=detected), mock.patch.object(providers,'probe',side_effect=AssertionError('Never launch provider')):
            for mode in ('solo','private','team'):
                data=server._apply_action(self.conn,{'action':'selfhost_mode_readiness','mode':mode})
                self.assertEqual(data['mode'],mode)
                self.assertEqual(data['scope'],'local-read-only')
                self.assertEqual(data['mode_prerequisites_ready'],mode=='solo')
                for key in ('mode_runtime_ready','public_listener_authorized','network_boundary_verified','agent_execution_verified','external_backup_verified'):
                    self.assertFalse(data[key])
                rows={r['provider']:r for r in data['agent_availability']}
                self.assertTrue(rows['codex']['present'])
                self.assertTrue(rows['opencode']['present'])
                self.assertEqual(rows['opencode']['execution'],'not_enabled')
                for row in rows.values():
                    self.assertEqual(row['authorization'],'unverified')
                    self.assertEqual(row['model_access'],'unverified')
                self.assertNotIn(str(self.db),json.dumps(data))
        self.assertEqual(self.db.read_bytes(),before)
        self.assertFalse(self.conn.in_transaction)

    def test_rejects_unscoped_parameters_and_checks_actual_permissions(self):
        for bad in ({'mode':'public'},{'mode':[]},{'mode':'solo','bundle':'arbitrary'},
                    {'mode':'solo','path':'arbitrary'},{'mode':'team','allow_owner':True},{}):
            with self.assertRaises(ValueError):
                server._apply_action(self.conn,dict(action='selfhost_mode_readiness',**bad))
        self.db.chmod(0o644)
        result=server._apply_action(self.conn,{'action':'selfhost_mode_readiness','mode':'solo'})
        self.assertFalse(result['mode_prerequisites_ready'])
        self.assertTrue(any(b['check']=='private_storage' for b in result['blocking_prerequisites']))
