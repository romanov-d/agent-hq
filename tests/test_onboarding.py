"""Owner-reviewed first-run flow on a temporary local profile."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import subprocess
import shutil
from agenthq import core, onboarding

@unittest.skipUnless(os.name=="posix", "Source-managed setup uses POSIX file ownership and project instructions")
class Setup(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name).resolve()
        self.home=self.root/'owner';self.home.mkdir()
        self.cx=self.home/'codex'; self.cx.mkdir()
        self.db=self.home/'workspace.db'
        changes={'HOME':str(self.home),'CODEX_HOME':str(self.cx),'CLAUDE_CONFIG_DIR':str(self.home/'claude'),
                 'AGENTHQ_DB':str(self.db),'AGENTHQ_CODEX_LIMITS':'0','AGENTHQ_CLAUDE_LIMITS':'0'}
        p=patch.dict(os.environ,changes);p.start();self.addCleanup(p.stop)
        p=patch('agenthq.codex_install.executable',return_value='/usr/bin/codex');p.start();self.addCleanup(p.stop)
        which=shutil.which
        p=patch('agenthq.onboarding.limit_setup.shutil.which',side_effect=lambda name,*a,**kw: None if name in ('codex','claude') else which(name,*a,**kw));p.start();self.addCleanup(p.stop)
        onboarding._pending.clear()

    def preview(self,selected):
        return onboarding.action({'operation':'preview','selected':selected})
    def apply(self,r,consent=True):
        return onboarding.action({'operation':'apply','review':r['review'],'consent':consent})

    def test_detect_and_preview_no_write(self):
        s=onboarding.status()
        self.assertTrue(s['providers']['codex']['detected'])
        self.assertFalse(s['providers']['claude']['cli'])
        r=self.preview({'limits':{'codex':True},'codex':'connect'})
        self.assertEqual(len(r['items']),2)
        self.assertEqual(list(self.cx.iterdir()),[])
        self.assertFalse((self.home/'.agent-hq').exists())

    def test_stamp_without_posix_uid(self):
        target=self.home/'settings.json'; target.write_text('{}')
        with patch.object(os,'getuid',None):
            self.assertIsNotNone(onboarding._stamp(target))

    def test_manual_registration_skips_setup(self):
        config=self.cx/'config.toml'
        original='[mcp_servers.agent-hq]\ncommand="fixture"\n'
        config.write_text(original)
        before=config.read_bytes()
        s=onboarding.status()
        self.assertFalse(s['autoprompt'])
        self.assertFalse(s['providers']['codex']['can_setup'])
        self.assertFalse(s['providers']['codex']['existing'])
        self.assertEqual(config.read_bytes(),before)
        with patch('agenthq.codex_install.configure') as work:
            with self.assertRaises(ValueError):self.preview({'codex':'connect'})
            work.assert_not_called()
        self.assertFalse((self.cx/'agent-hq-install.json').exists())

    def test_explicit_and_no_replay(self):
        p=self.preview({'limits':{'codex':True}})
        for val in (0,1,False,'true',None):
            with self.assertRaises(ValueError):self.apply(p,val)
        self.assertTrue(self.apply(p)['results'][0]['ok'])
        with self.assertRaises(ValueError):self.apply(p)

    def test_changed_files(self):
        p=self.preview({'codex':'connect'})
        (self.cx/'config.toml').write_text('# external edit')
        with patch('agenthq.codex_install.configure') as work:
            with self.assertRaises(ValueError):self.apply(p)
            work.assert_not_called()

    def test_no_claude_without_cli(self):
        (self.home/'claude').mkdir()
        (self.home/'claude'/'settings.json').write_text('{}')
        with self.assertRaises(ValueError):self.preview({'limits':{'claude':True}})
        self.assertFalse((self.home/'.agent-hq').exists())

    def test_project_round_trip(self):
        repo=self.root/'source';repo.mkdir()
        subprocess.run(['git','init','-q',str(repo)],check=True)
        with core.connect(str(self.db)) as conn:
            core.register(conn,str(repo))
            project=conn.execute('SELECT id,scope_token FROM projects').fetchone()
        f=repo/'AGENTS.md'
        f.write_text('# keep me\n')
        selected={'id':project['id'],'token':project['scope_token'],'file':'AGENTS.md','operation':'install'}
        p=self.preview({'memory':selected})
        self.assertEqual(f.read_text(),'# keep me\n')
        self.assertTrue(self.apply(p)['results'][0]['ok'])
        self.assertIn('agent-hq agent brief',f.read_text())
        selected['operation']='uninstall'
        self.assertTrue(self.apply(self.preview({'memory':selected}))['results'][0]['ok'])
        self.assertEqual(f.read_text(),'# keep me\n')

    def test_partial_result_not_all_success(self):
        p=self.preview({'codex':'connect','limits':{'codex':True}})
        with patch('agenthq.codex_install.configure',side_effect=ValueError('conflict')):
            self.assertEqual([r['ok'] for r in self.apply(p)['results']],[False,True])
