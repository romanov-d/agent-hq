from contextlib import closing
import json,os,subprocess,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from agenthq import core,providers,selfhost_backup,selfhost_readiness

class Readiness(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.root=Path(tmp.name).resolve();self.root.chmod(0o700);self.db=self.root/'workspace.db'
        old=os.umask(0o077)
        try:
            with closing(core.connect(str(self.db))) as conn:
                conn.execute('INSERT INTO projects(slug,name) VALUES(?,?)',('secret-private-fixture','Private'));conn.commit()
        finally:os.umask(old)
        self.db.chmod(0o600)
    def test_solo_preflight_read_only_and_redacted(self):
        before=self.db.read_bytes();data=selfhost_readiness.report(self.db)
        self.assertEqual(data['checks']['database'],'pass');self.assertEqual(data['checks']['schema'],'current');self.assertEqual(data['checks']['private_storage'],'pass')
        self.assertFalse(data['mode_runtime_ready']);self.assertFalse(data['agent_execution_verified']);self.assertFalse(data['external_access_verified'])
        self.assertFalse(data['network_boundary_verified']);self.assertIn('local-service-smoke',data['remaining_runtime_checks'])
        self.assertEqual(data['mode_prerequisites_ready'],data['local_ready'])
        self.assertNotIn('network_boundary',[v['check'] for v in data['blocking_prerequisites']])
        self.assertNotIn(str(self.db),json.dumps(data));self.assertNotIn('secret-private-fixture',json.dumps(data));self.assertEqual(self.db.read_bytes(),before)
    def test_private_and_team_never_claim_auth(self):
        for mode in ('private','team'):
            data=selfhost_readiness.report(self.db,mode=mode);self.assertFalse(data['mode_prerequisites_ready']);self.assertFalse(data['public_listener_authorized'])
            self.assertFalse(data['network_boundary_verified'])
            self.assertIn('network_boundary',[v['check'] for v in data['blocking_prerequisites']])
            self.assertIn('private-tls-client-authentication',data['remaining_runtime_checks'])
            self.assertEqual('team-authenticated-ingress-and-role-revocation' in data['remaining_runtime_checks'],mode=='team')
        self.db.chmod(0o644);self.assertFalse(selfhost_readiness.report(self.db)['local_ready'])
        link=self.root/'link.db';link.symlink_to(self.db);self.assertEqual(selfhost_readiness.report(link)['checks']['database'],'unavailable')
    def test_backup_actual_restore_and_missing_path(self):
        bundle=self.root/'archive';target=self.root/'restore';selfhost_backup.create_backup(self.db,bundle)
        self.assertEqual(selfhost_readiness.report(self.db,bundle=bundle)['checks']['backup'],'integrity-pass-location-not-verified')
        selfhost_backup.restore_backup(bundle,target);data=selfhost_readiness.report(target/selfhost_backup.DATABASE);self.assertEqual(data['checks']['restore_state'],'review-required');self.assertFalse(data['local_ready'])
        self.assertIn('restore_state',[v['check'] for v in data['blocking_prerequisites']])
        missing=self.root/'new.db';self.assertEqual(selfhost_readiness.report(missing)['checks']['database'],'unavailable');self.assertFalse(missing.exists())
        invalid=selfhost_readiness.report(self.db,bundle=self.root/'missing-bundle')
        self.assertEqual(invalid['checks']['backup'],'invalid-or-unavailable')
        self.assertFalse(invalid['mode_prerequisites_ready'])
        self.assertIn('backup',[v['check'] for v in invalid['blocking_prerequisites']])
        self.assertFalse(invalid['external_backup_verified'])
    def test_provider_presence_is_neither_execution_nor_authority(self):
        # Exercise the real shared provider catalog without launching any
        # executables or reading any provider configuration/accounts.
        def which(cmd):
            return '/synthetic/path/'+cmd if cmd in ('git','codex','opencode') else None
        with patch.object(providers.shutil,'which',side_effect=which),patch.object(providers,'probe',side_effect=AssertionError('no runtime probe')):
            data=selfhost_readiness.report(self.db)
        rows={row['provider']:row for row in data['agent_availability']}
        self.assertTrue(rows['codex']['present'])
        self.assertTrue(rows['opencode']['present'])
        self.assertEqual(rows['opencode']['execution'],'not_enabled')
        self.assertIsNone(rows['acp']['present'])
        for row in rows.values():
            self.assertEqual(row['authorization'],'unverified')
            self.assertEqual(row['model_access'],'unverified')
        self.assertFalse(data['agent_execution_verified']);self.assertNotIn('/synthetic/path',json.dumps(data))
    def test_actual_cli_explicit_selected_db(self):
        cli=Path(__file__).resolve().parents[1]/'bin'/'agent-hq'
        unselected=self.root/'must-not-exist.db'
        env=dict(os.environ,AGENTHQ_DB=str(unselected),PYTHONDONTWRITEBYTECODE='1')
        def run(*args):
            return subprocess.run([str(cli),*args],env=env,text=True,capture_output=True,check=True,timeout=15).stdout
        selected=self.root/'new-sandbox.db'
        run('sandbox','init','--db',str(selected),'--example')
        before=selected.read_bytes()
        for mode in ('solo','private','team'):
            output=run('selfhost','readiness','--db',str(selected),'--mode',mode)
            data=json.loads(output);self.assertEqual(data['mode'],mode)
            self.assertFalse(data['mode_runtime_ready']);self.assertNotIn(str(selected),output)
            self.assertEqual(data['checks']['database'],'pass')
            self.assertEqual(data['checks']['private_storage'],'pass')
        bundle=self.root/'cli-bundle'
        run('selfhost','backup','--db',str(selected),'--out',str(bundle))
        run('selfhost','verify','--bundle',str(bundle))
        target=self.root/'cli-restored'
        run('selfhost','restore','--out',str(target),'--bundle',str(bundle),'--allow-restore')
        restored=json.loads(run('selfhost','readiness','--db',str(target/selfhost_backup.DATABASE)))
        self.assertEqual(restored['checks']['restore_state'],'review-required')
        self.assertFalse(restored['mode_prerequisites_ready'])
        self.assertEqual(before,selected.read_bytes())
        self.assertFalse(unselected.exists())
