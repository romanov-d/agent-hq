"""Fresh Codex MCP processes, one local store. No account or model calls."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from agenthq import core


class Resume(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.repo = root / 'source'
        self.db = root / 'test.db'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        self.env = dict(os.environ, AGENTHQ_DB=str(self.db), AGENTHQ_PROJECT_DIR=str(self.repo))
        with closing(core.connect(str(self.db))) as conn:
            p = core.register(conn, str(self.repo))
            self.slug = p['slug']
            self.parent = core.add_task(conn, 'Prepare release', p['id'])
            self.child = core.add_task(conn, 'Check upgrade', p['id'], parent_id=self.parent, priority=0)
            other = root / 'other'
            other.mkdir()
            subprocess.run(['git','init','-q',str(other)],check=True)
            self.foreign = core.register(conn,str(other))['slug']

    def call(self, name, **args):
        args.setdefault('project', self.slug)
        messages = [
            dict(jsonrpc='2.0',id=1,method='initialize',params={}),
            dict(jsonrpc='2.0',method='notifications/initialized'),
            dict(jsonrpc='2.0',id=2,method='tools/call',params=dict(name=name,arguments=args))]
        result = subprocess.run([sys.executable, str(Path(core.HERE)/'codex_mcp.py')],
            input=''.join(json.dumps(m)+'\n' for m in messages), text=True, capture_output=True,
            env=self.env, cwd=self.repo, check=True, timeout=15)
        response = json.loads(result.stdout.splitlines()[-1])['result']
        return response['isError'],response['content'][0]['text']

    def test_claim_once_and_resume_active_child_in_new_process(self):
        with ThreadPoolExecutor(2) as pool:
            outcomes = list(pool.map(lambda who:self.call('task_claim',id=self.child,assignee=who),
                                     ['first','second']))
        self.assertCountEqual([e for e,_ in outcomes],[True,False])
        self.assertIn('unavailable',next(t for e,t in outcomes if e))
        self.assertFalse(self.call('log',text='Upgrade check needs verification',kind='result',task_id=self.child)[0])
        error, summary = self.call('briefing')
        self.assertFalse(error)
        self.assertIn('Upgrade check needs verification',summary)
        self.assertIn(f'#{self.child} Check upgrade',summary)
        self.assertIn(f'parent #{self.parent}',summary)
        self.assertTrue(self.call('briefing',project=self.foreign)[0])
        self.assertTrue(self.call('task_claim',id=self.child,assignee='third')[0])
        with closing(core.connect(str(self.db))) as conn:
            self.assertEqual(core.get_task(conn,self.child)['status'],'doing')
            self.assertEqual(conn.execute('SELECT count(*) FROM tasks').fetchone()[0],2)
