"""Real SQLite plan → schedule → durable queue; no provider or background service."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
import sqlite3
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from agenthq import core, durable_jobs as jobs, planner, selfhost_backup, workflow_schedule as schedule


class WorkflowQueue(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.db = str(self.root / 'local.db')
        self.conn = core.connect(self.db)
        self.addCleanup(self.conn.close)
        repo = self.root / 'repo'
        repo.mkdir()
        self.env = dict(PATH=os.environ['PATH'], HOME=str(self.root), AGENTHQ_DB=self.db,
                        PYTHONDONTWRITEBYTECODE='1', GIT_CONFIG_NOSYSTEM='1')
        def git(*args):
            return subprocess.check_output(['git', '-C', str(repo), *args], env=self.env, text=True).strip()
        git('init', '-q')
        git('-c', 'user.name=Fixture', '-c','user.email=fixture@localhost','-c','commit.gpgSign=false',
            'commit','-qm','fixture','--allow-empty')
        project = core.register(self.conn,str(repo))
        self.pid, self.token = project['id'], project['scope_token']
        base = dict(key='one',project_id=self.pid,scope_token=self.token,base_sha=git('rev-parse','HEAD'))
        def plan(label):
            return planner.apply_plan(self.conn, dict(schema=1,objective=label,repositories=[base],
                tasks=[dict(key='work',repository='one',title=label,
                            checks=[{'argv':['python3','-m','unittest']}])]), allow_create=True)
        self.plan, other = plan('first'), plan('other')
        self.mid,self.tid,self.digest = self.node(self.plan)
        self.other = self.node(other)
        self.slot = int(time.time())//60*60
        spec = dict(schema=1,key='local',plan_id=self.plan['id'],plan_digest=self.plan['digest'],
                    cron='* * * * *',start_at=self.slot-600,grace_seconds=240,max_attempts=2)
        self.spec = spec
        self.sd = schedule.spec_digest(spec)
        self.sid = schedule.register(self.conn,spec,self.sd)
    def node(self,plan):
        n=planner.inspect_plan(self.conn,plan['id'])['nodes'][0]
        mid,tid=n['mission_id'],n['task_id']
        return mid,tid,jobs.spec_digest(jobs.build_spec(self.conn,self.pid,self.token,mid,tid))
    def due(self):
        schedule.toggle(self.conn,self.sid,True,self.sd)
        return schedule.tick(self.conn,self.sid,self.sd,self.slot)
    def enqueue(self,conn=None,**kw):
        opts=dict(sid=self.sid,slot=self.slot,reviewed_digest=self.sd,project_id=self.pid,
                  scope_token=self.token,mission_id=self.mid,task_id=self.tid,
                  reviewed_job_digest=self.digest,allow_submit=True)
        opts.update(kw)
        return schedule.enqueue(conn or self.conn,**opts)
    def cli(self,*args,ok=True):
        cmd=[sys.executable,str(Path(__file__).resolve().parents[1]/'bin/agent-hq'),'workflow',*map(str,args)]
        r=subprocess.run(cmd,env=self.env,capture_output=True,text=True,timeout=20)
        self.assertEqual(r.returncode==0,ok,r.stderr)
        return json.loads(r.stdout) if ok else None
    def test_json_and_restricted_yaml_use_same_review_digest(self):
        text='\n'.join(f"{k}: {json.dumps(v)}" for k,v in self.spec.items())
        path=self.root/'schedule.yaml'
        path.write_text('# UTC only\n'+text)
        self.assertEqual(self.cli('explain',path)['digest'],self.sd)
        for bad in (text+'\nkey: "other"',text.replace('"local"','!tag "local"'),
                    text.replace('"local"','&id "local"'),text.replace('schema: 1','schema: 01'),
                    text.replace('schema: 1','  schema: 1'),text.replace('"local"','wrong')):
            path.write_text(bad)
            self.cli('explain',path,ok=False)

    def test_gates_and_missed_logs(self):
        with self.assertRaisesRegex(ValueError,'disabled'):self.enqueue()
        self.assertEqual(self.due()['recorded_missed']['count'],6)
        for opts in (dict(allow_submit=False),dict(scope_token='wrong'),dict(reviewed_job_digest='0'*64),
                     dict(reviewed_digest='f'*64),dict(slot=self.slot-600),
                     dict(mission_id=self.other[0],task_id=self.other[1],reviewed_job_digest=self.other[2])):
            with self.subTest(opts=list(opts)), self.assertRaises(ValueError):
                self.enqueue(**opts)
        with patch.object(schedule.time,'time',return_value=self.slot+241), self.assertRaisesRegex(ValueError,'window'):
            self.enqueue()
        self.assertEqual(schedule.history(self.conn,self.sid)['queued'],[])
        for n in (0,1):schedule.reserve(self.conn,self.sid,self.slot,n,self.sd,self.slot)
        with self.assertRaisesRegex(ValueError,'maximum attempts'):self.enqueue()
        self.assertEqual(jobs.list_jobs(self.conn,self.pid,self.token),[])
    def test_atomic_and_concurrent_queue(self):
        self.due()
        # Inject a constraint failure at the *last* write. Neither queue nor attempts may leak.
        jobs.migrate(self.conn)
        schedule._enqueue_schema(self.conn)
        self.conn.execute("CREATE TRIGGER injected BEFORE INSERT ON workflow_enqueued_slots BEGIN SELECT RAISE(ABORT,'fixture'); END")
        with self.assertRaises(sqlite3.IntegrityError):self.enqueue()
        self.assertEqual(jobs.list_jobs(self.conn,self.pid,self.token),[])
        self.assertEqual(schedule.history(self.conn,self.sid)['due'][0]['attempts'],0)
        self.conn.execute('DROP TRIGGER injected')
        barrier=threading.Barrier(4)
        def race(_):
            with closing(core.connect(self.db)) as c:
                barrier.wait(timeout=10)
                return self.enqueue(c)
        with ThreadPoolExecutor(max_workers=4) as pool: rows=list(pool.map(race,range(4)))
        self.assertEqual(len({r['job_id'] for r in rows}),1)
        self.assertEqual(sum(not r['replay'] for r in rows),1)
        history=schedule.history(self.conn,self.sid)
        self.assertEqual(len(history['queued']),1)
        self.assertEqual(history['due'][0]['attempts'],1)
        job,=jobs.list_jobs(self.conn,self.pid,self.token)
        self.assertEqual(job['state'],'queued')
        self.assertIsNone(job['attempt_id'])
        with self.assertRaisesRegex(ValueError,'different job'):
            self.enqueue(mission_id=self.other[0],task_id=self.other[1],reviewed_job_digest=self.other[2])
    def test_real_restore_keeps_slot_receipt_but_does_not_requeue(self):
        self.due()
        row=self.enqueue()
        foreign=core.register(self.conn,str(self.root/'other-project'))
        with self.assertRaisesRegex(ValueError,'Unknown job in selected project'):
            self.enqueue(project_id=foreign['id'],scope_token=foreign['scope_token'])
        # Both slots exist; the second slot still cannot claim the same job ID.
        with self.assertRaisesRegex(sqlite3.IntegrityError,'UNIQUE'):
            self.conn.execute('INSERT INTO workflow_enqueued_slots VALUES(?,?,?,?)',
                              (self.sid,self.slot-60,row['job_id'],self.slot))
        self.conn.rollback()
        bundle,dest=self.root/'bundle',self.root/'restored'
        selfhost_backup.create_backup(Path(self.db),bundle)
        selfhost_backup.restore_backup(bundle,dest)
        with closing(core.connect(str(dest/selfhost_backup.DATABASE))) as restored:
            self.assertEqual(restored.execute('PRAGMA foreign_key_check').fetchall(),[])
            history=schedule.history(restored,self.sid)
            self.assertFalse(history['enabled'])
            self.assertEqual([r['job_id'] for r in history['queued']],[row['job_id']])
            with self.assertRaisesRegex(ValueError,'disabled'):
                self.enqueue(restored)
            schedule.toggle(restored,self.sid,True,self.sd)
            replay=schedule.dispatch_slot(restored,self.sid,self.slot,self.sd,self.pid,self.token,self.mid,
                                          self.tid,self.digest,allow_submit=True,allow_watch=True)
            self.assertEqual((replay['reason'],replay['job_state'],replay['job_id']),
                             ('already_recorded','cancelled',row['job_id']))
            self.assertEqual(len(jobs.list_jobs(restored,self.pid,self.token)),1)
        self.assertEqual(jobs.get_job(self.conn,self.pid,self.token,row['job_id'])['state'],'queued')

    def test_foreground_cli_and_no_implicit_enqueue(self):
        schedule.toggle(self.conn,self.sid,True,self.sd)
        self.cli('watch',self.sid,'--reviewed-digest',self.sd,ok=False)
        self.cli('watch',self.sid,'--reviewed-digest',self.sd,'--ticks','61','--allow-watch',ok=False)
        out=self.cli('watch',self.sid,'--reviewed-digest',self.sd,'--ticks','2','--interval-seconds','1','--allow-watch')
        self.assertEqual(out['ticks'],2)
        self.assertGreater(out['missed'],0)
        self.assertEqual(jobs.list_jobs(self.conn,self.pid,self.token),[])
        args=('enqueue',self.sid,'--slot',self.slot,'--reviewed-digest',self.sd,'--project-id',self.pid,
              '--scope-token',self.token,'--mission-id',self.mid,'--task-id',self.tid,'--job-digest',self.digest)
        self.cli(*args,ok=False)
        self.assertEqual(self.cli(*args,'--allow-submit')['job_state'],'queued')
        self.assertTrue(self.cli(*args,'--allow-submit')['replay'])
        self.assertEqual(len(self.cli('history',self.sid)['queued']),1)
        self.assertTrue(self.cli('dispatch-slot',*args[1:],'--allow-submit','--allow-watch')['replay'])

    def test_prearmed_slot_waits_and_revalidates_before_dispatch(self):
        schedule.toggle(self.conn,self.sid,True,self.sd)
        target=self.slot+60
        args=(self.conn,self.sid,target,self.sd,self.pid,self.token,self.mid,self.tid,self.digest)
        clock=[target-2]
        def sleep(seconds):clock[0]+=seconds
        with patch.object(schedule.time,'time',side_effect=lambda:clock[0]), patch.object(schedule.time,'sleep',side_effect=sleep):
            with self.assertRaisesRegex(ValueError,'approvals'):
                schedule.dispatch_slot(*args,allow_submit=True)
            early=schedule.dispatch_slot(*args,allow_submit=True,allow_watch=True)
            self.assertEqual((early['reason'],early['job_id']),('poll_limit',None))
            self.assertEqual(jobs.list_jobs(self.conn,self.pid,self.token),[])
            def revoke(seconds):
                sleep(seconds)
                schedule.toggle(self.conn,self.sid,False,self.sd)
            with patch.object(schedule.time,'sleep',side_effect=revoke), self.assertRaisesRegex(ValueError,'disabled'):
                schedule.dispatch_slot(*args,ticks=2,interval_seconds=2,allow_submit=True,allow_watch=True)
            self.assertEqual(jobs.list_jobs(self.conn,self.pid,self.token),[])
            schedule.toggle(self.conn,self.sid,True,self.sd)
            clock[0]=target-2
            out=schedule.dispatch_slot(*args,ticks=3,interval_seconds=1,allow_submit=True,allow_watch=True)
            self.assertEqual((out['reason'],out['ticks'],out['job_state']),('queued',3,'queued'))
