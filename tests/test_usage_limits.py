import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from agenthq import limits


class LimitSnapshots(unittest.TestCase):
    def test_only_valid_live_windows(self):
        for used in [-1, 200, True, float('nan'), '80']:
            self.assertEqual(limits.windows({'primary':dict(used_percent=used, resets_at=210)}, 'Codex', 100, 200),[])
        self.assertEqual(limits.windows({'primary':dict(used_percent=80, resets_at=199)}, 'Codex', 100, 200),[])

    def test_opt_in_and_minimal_output(self):
        with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, {'HOME': home, 'CODEX_HOME': home, 'USERPROFILE':home}, clear=False):
            os.environ.pop('AGENTHQ_CODEX_LIMITS',None)
            os.environ.pop('AGENTHQ_CLAUDE_LIMITS',None)
            now=limits.datetime.now(limits.timezone.utc)
            reset=int(now.timestamp())+3600
            folder=Path(home)/'sessions'/now.strftime('%Y/%m/%d')
            folder.mkdir(parents=True)
            data={'limit_id':'codex','primary':{'used_percent':32,'resets_at':reset},'private':'hidden'}
            entry=dict(timestamp=now.isoformat(),type='event_msg',payload=dict(type='token_count',rate_limits=data))
            (folder/'sample.jsonl').write_text(json.dumps(entry)+'\ninvalid\n')
            raw={'private':'hidden','rate_limits':{'seven_day':{'used_percentage':12,'resets_at':reset,'note':'hidden'}}}
            subprocess.run([sys.executable,'bin/claude-limits.py'],input=json.dumps(raw),text=True,check=True,capture_output=True)
            self.assertNotIn('hidden',(Path(home)/'.agent-hq'/'claude-limits.json').read_text())
            self.assertEqual(limits.snapshot(),[])
            os.environ.update(AGENTHQ_CODEX_LIMITS='1',AGENTHQ_CLAUDE_LIMITS='1')
            with patch('agenthq.quota_rpc.cached',return_value=[]):
                rows=limits.snapshot()
            self.assertEqual([(r['provider'],r['minutes'],r['used']) for r in rows],[('Codex',300,32),('Claude Code',10080,12)])
            self.assertNotIn('hidden',json.dumps(rows))


class LimitConnections(unittest.TestCase):
    def setUp(self):
        from agenthq import limit_setup
        self.setup = limit_setup
        tmp = tempfile.TemporaryDirectory(prefix='hq connection ')
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, {'HOME':tmp.name, 'USERPROFILE':tmp.name,
                                     'CODEX_HOME':tmp.name+'/codex',
                                     'CLAUDE_CONFIG_DIR':tmp.name+'/claude'})
        env.start()
        self.addCleanup(env.stop)
        for key in ('AGENTHQ_CODEX_LIMITS','AGENTHQ_CLAUDE_LIMITS'):
            os.environ.pop(key, None)
        commands = patch('agenthq.limit_setup.shutil.which', return_value=None)
        commands.start()
        self.addCleanup(commands.stop)
        bundled = patch('agenthq.codex_install.executable', return_value=None)
        bundled.start()
        self.addCleanup(bundled.stop)
        self.path = self.root/'claude/settings.json'
        self.path.parent.mkdir()

    def change(self, connect, *names):
        return self.setup.configure({'connect':connect,'providers':list(names)})

    def test_detect_only_then_persist(self):
        (self.path.parent/'ide').mkdir()
        self.assertFalse(any(v['detected'] for v in self.setup.status().values()))
        (self.root/'codex/sessions').mkdir(parents=True)
        (self.path.parent/'projects').mkdir()
        self.assertTrue(all(v['detected'] and not v['connected'] for v in self.setup.status().values()))
        self.assertFalse(self.path.exists())
        self.assertFalse((self.root/'.agent-hq').exists())
        self.change(True,'codex','claude')
        self.assertTrue(all(v['connected'] for v in self.setup.status().values()))
        self.assertTrue(self.setup.enabled('codex'))
        self.assertIn('statusLine',json.loads(self.path.read_text()))
        self.change(False,'claude')
        self.assertNotIn('statusLine',json.loads(self.path.read_text()))
        self.assertTrue(self.setup.enabled('codex'))
        self.change(False,'codex')
        self.assertFalse(self.setup.enabled('codex'))

    @unittest.skipIf(os.name=='nt','POSIX shell fixture')
    def test_forward_existing_status_line_and_restore(self):
        original={'theme':'light','statusLine':{'type':'command','command':'cat','padding':2}}
        self.path.write_text(json.dumps(original))
        self.change(True,'claude')
        self.change(True,'claude')
        configured=json.loads(self.path.read_text())
        self.assertEqual(configured['statusLine']['padding'],2)
        raw=json.dumps({'private':'never-store','rate_limits':{'five_hour':{
            'used_percentage':12,'resets_at':int(limits.time.time())+600}}})
        res=subprocess.run(['/bin/sh','-c',configured['statusLine']['command']],input=raw,
                           text=True,capture_output=True,check=True)
        self.assertEqual(res.stdout,raw)
        self.assertEqual(limits.snapshot()[0]['used'],12)
        self.assertNotIn('never-store',(self.root/'.agent-hq/claude-limits.json').read_text())
        self.change(False,'claude')
        self.assertEqual(json.loads(self.path.read_text()),original)

    def test_invalid_settings_and_external_edit(self):
        self.path.write_text('broken')
        with self.assertRaises(ValueError):
            self.change(True,'claude')
        self.assertEqual(self.path.read_text(),'broken')
        self.path.write_text('{}')
        self.change(True,'claude')
        self.path.write_text('{"theme":"dark"}')
        self.change(False,'claude')
        self.assertEqual(self.path.read_text(),'{"theme":"dark"}')
        with self.assertRaises(ValueError):
            self.change(True,'custom')
