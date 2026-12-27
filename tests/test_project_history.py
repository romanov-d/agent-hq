"""Large deterministic synthetic histories, no production DB or source reads."""
from contextlib import closing
from datetime import date,timedelta
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from agenthq import core, mission, project_history as h, project_picker, providers, run_monitor, usage_ledger, workbench


class ProjectHistoryTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.path=Path(temp.name)/'synthetic.db'
        self.conn=core.connect(str(self.path));self.addCleanup(self.conn.close)
        self.pid,self.scope=self.project('orbit-support','Orbit Support')
        self.other,self.other_scope=self.project('orbit-support-alt','Orbit Support Alt')
        self.board(self.pid,335,225,75)
        self.board(self.other,351,231,80)
        self.mid,self.aid,self.tid=self.mission(self.pid,self.scope,'Local delivery',True)
        self.other_mid,self.other_aid,self.other_tid=self.mission(self.other,self.other_scope,'Foreign history',True)
        # Legacy/unbound mission is visible only as coverage count, never
        # returned as a creation-attested mission or proof in the new scope.
        self.unbound=self.conn.execute('INSERT INTO missions(project_id,title,created_at) VALUES (?,?,?)',
                                       (self.pid,'Legacy private work',100)).lastrowid
        self.conn.commit()

    def project(self,slug,name):
        with self.conn:
            pid=self.conn.execute('''INSERT INTO projects(slug,name,path,summary,note,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?)''',(slug,name,'/private/fixture/'+slug,'Useful local summary','Latest known work',
                                        '2025-01-01 10:00:00','2025-12-01 10:00:00')).lastrowid
        return pid,self.conn.execute('SELECT scope_token FROM projects WHERE id=?',(pid,)).fetchone()[0]

    def board(self,pid,journal,sessions,closed):
        start=date(2025,1,1)
        with self.conn:
            root=self.conn.execute('INSERT INTO tasks(project_id,title,status,priority,due,created_at,body) VALUES(?,?,?,?,?,?,?)',
                (pid,'Open blocker','blocked',0,'2025-01-01','2025-01-01 10:00:00','private hidden raw prompt')).lastrowid
            self.conn.execute('INSERT INTO tasks(project_id,parent_id,title,status,created_at) VALUES(?,?,?,?,?)',
                (pid,root,'Subtask','todo','2025-01-01 10:00:00'))
            for i in range(closed):
                when=str(start+timedelta(days=i))+' 10:00:00'
                self.conn.execute('INSERT INTO tasks(project_id,title,status,created_at,done_at) VALUES(?,?,?,?,?)',
                    (pid,'Closed item %s'%i,'done' if i%2 else 'drop',when,when))
            for i in range(journal):
                when=str(start+timedelta(days=i//4))+' 10:00:00'
                self.conn.execute('''INSERT INTO entries(ts,project_id,task_id,kind,text,actor,session_id,turn_id)
                    VALUES(?,?,?,?,?,?,?,?)''',(when,pid,root,'result' if i%2 else 'note','Journal item %s'%i,'codex',
                                               'private session identifier','private turn identifier'))
            for i in range(sessions):
                when=str(start+timedelta(days=i//3))+' 10:00:00'
                self.conn.execute('''INSERT INTO sessions(project_id,session_id,cwd,started_at,ended_at,provider,archived,imported)
                    VALUES(?,?,?,?,?,?,?,?)''',(pid,'private native session /'+str(i),'/private/fixture/working',when,
                                               when if i%2 else None,'codex' if i%3 else 'opencode',i%2,i%3==0))

    def mission(self,pid,scope,title,passed):
        mid=mission.create_mission(self.conn,pid,title)['id']
        tid=mission.add_task(self.conn,mid,'Typed work',body='private raw prompt /private/fixture',
                             checks=[{'argv':['fixture-check','private-command'], 'timeout':5}])['id']
        job=mission.claim_next(self.conn,mid,'private-worker-identifier')
        obs=run_monitor.Observation(self.conn,job);obs.start();obs.stopped(0 if passed else 1)
        providers.record_run(self.conn,job,{'provider':'codex','model':'gpt-fixture','role':'tester'},
                             {'session_id':'private provider session','outcome':'completed','events':3,'observed_terminal':True,
                              'native_usage':{'input_tokens':17,'output_tokens':7,'cached_input_tokens':2,'reasoning_output_tokens':1}})
        sha=('%040x'%job['attempt_id']);mission.checkpoint(self.conn,tid,job['lease_token'],sha,'/private/fixture/attempt',
                                                         summary='private checkpoint summary',session_id='private native session')
        mission.finish_attempt(self.conn,tid,job['lease_token'],'review')
        mission.record_verification(self.conn,tid,job['attempt_id'],sha,passed,[{'argv':['fixture-check','private-command'],
              'exit_code':0 if passed else 1,'output':'private command output'}])
        record={'provider':'openai','receipt_sha256':'%064x'%job['attempt_id'],'attempt_id':job['attempt_id'],
                'reported_at':100,'input_tokens':10,'output_tokens':3,'cached_input_tokens':None,'cost_usd_micros':None}
        bundle={'schema':1,'source':'normalized_provider_export','project_id':pid,'project_token':scope,'records':[record]}
        usage_ledger.attach(self.conn,bundle,usage_ledger.digest(bundle))
        return mid,job['attempt_id'],tid

    def page(self,stream,**kw):return h.page(self.conn,self.pid,self.scope,stream,**kw)
    def summary(self):return h.summary(self.conn,self.pid,self.scope)

    def walk(self,stream,filters=None,limit=31):
        seen=[];cursor=None
        while True:
            value=self.page(stream,cursor=cursor,limit=limit,filters=filters)
            seen.extend(value['items']);cursor=value['next_cursor']
            if cursor is None:
                self.assertEqual(value['total'],len(seen));break
            self.assertLessEqual(len(seen),value['total'])
        ids=[r['id'] for r in seen]
        self.assertEqual(len(ids),len(set(ids)))
        return seen

    def test_large_history_counts_and_pages_never_global_cap(self):
        summary=self.summary();counts=summary['counts']
        expected={'tasks':77,'journal':335,'sessions':225,'missions':1,'mission_tasks':1,'runs':1,'proofs':1,
                  'usage_imports':1,'usage_native':1}
        for stream,count in expected.items():
            with self.subTest(stream=stream):
                all_rows=self.walk(stream)
                self.assertEqual(len(all_rows),count)
                self.assertEqual(counts[stream],count)
                if stream in ('tasks','journal','sessions'):
                    direct=[r[0] for r in self.conn.execute('SELECT id FROM '+{'tasks':'tasks','journal':'entries','sessions':'sessions'}[stream]+' WHERE project_id=? ORDER BY id DESC',(self.pid,))]
                    self.assertEqual([r['id'] for r in all_rows],direct)
        self.assertEqual(counts['closed_tasks'],75)
        self.assertEqual(counts['open_tasks'],2)
        self.assertEqual(counts['root_tasks'],76)
        self.assertEqual(counts['subtasks'],1)
        self.assertEqual(counts['current_verified_tasks'],1)
        self.assertEqual(summary['coverage']['mission_history_withheld_count'],1)
        self.assertEqual(summary['attention'][0]['status'],'blocked')
        self.assertEqual(summary['project']['name'],'Orbit Support')
        self.assertEqual(summary['project']['summary'],'Useful local summary')
        self.assertEqual(summary['recent_activity']['journal'],self.page('journal',limit=5)['items'])

    def test_filters_and_ties_before_pagination(self):
        data=self.walk('journal',{'start':'2025-01-05','end':'2025-01-05','kind':'result'},limit=1)
        self.assertEqual(len(data),2)
        self.assertTrue(all(x['ts'].startswith('2025-01-05') and x['kind']=='result' for x in data))
        self.assertEqual(len(self.walk('tasks',{'start':'2025-03-01','end':'2025-03-20'},limit=3)),16)
        self.assertEqual(len(self.walk('sessions',{'provider':'opencode'},limit=7)),75)
        self.assertEqual(len(self.walk('journal',{'query':'Journal item 123'},limit=2)),1)
        for filters in ({'start':'2025-02-31'},{'start':'2025-02-01','end':'2025-01-01'},
                        {'provider':'codex'},{'status':'bogus'},{'kind':'bogus'},{'something':'hidden'}):
            with self.subTest(filters=filters),self.assertRaises(ValueError):self.page('journal',filters=filters)

    def test_scope_and_cursor_cross_stream_filters_limit_db_and_rebind(self):
        first=self.page('journal',limit=9);cursor=first['next_cursor']
        self.assertIsNotNone(cursor)
        for params in ({'stream':'tasks','cursor':cursor,'limit':9}, {'stream':'journal','cursor':cursor,'limit':8},
                       {'stream':'journal','cursor':cursor,'limit':9,'filters':{'kind':'result'}}):
            with self.assertRaises(workbench.Conflict):h.page(self.conn,self.pid,self.scope,**params)
        with self.assertRaises(workbench.Conflict):h.page(self.conn,self.other,self.other_scope,'journal',cursor=cursor,limit=9)
        with self.assertRaises(workbench.Conflict):h.page(self.conn,self.pid,self.other_scope,'journal',cursor=cursor,limit=9)
        with self.assertRaises(ValueError):self.page('journal',cursor=cursor+'?')
        import base64
        decoded=json.loads(base64.urlsafe_b64decode(cursor+'='*((-len(cursor))%4)))
        decoded['after']=1
        forged=base64.urlsafe_b64encode(json.dumps(decoded,sort_keys=True,separators=(',',':')).encode()).decode().rstrip('=')
        with self.assertRaises(ValueError):self.page('journal',cursor=forged,limit=9)
        with patch.object(h,'_CURSOR_KEY',bytes(32)):
            with self.assertRaises(ValueError):self.page('journal',cursor=cursor,limit=9)
        with closing(core.connect(str(self.path.parent/'copy.db'))) as copied:
            self.conn.backup(copied)
            with self.assertRaises(workbench.Conflict):h.page(copied,self.pid,self.scope,'journal',cursor=cursor,limit=9)
        # Simulate historical rebind through a synthetic direct DB write. The
        # old registration is denied, and creation-bound missions now withheld.
        with self.conn:self.conn.execute('UPDATE projects SET path=? WHERE id=?',('/private/fixture/replaced',self.pid))
        new=self.conn.execute('SELECT scope_token FROM projects WHERE id=?',(self.pid,)).fetchone()[0]
        with self.assertRaises(workbench.Conflict):self.summary()
        with self.assertRaises(workbench.Conflict):h.page(self.conn,self.pid,new,'journal',cursor=cursor,limit=9)
        value=h.summary(self.conn,self.pid,new)
        self.assertEqual(value['counts']['missions'],0)
        self.assertEqual(value['counts']['runs'],0)
        self.assertEqual(value['counts']['proofs'],0)
        self.assertEqual(value['coverage']['mission_history_withheld_count'],2)

    def test_delete_recreate_same_id_invalidates_old_cursor(self):
        pid,scope=self.project('replaceable','Replaceable')
        self.board(pid,4,0,0)
        cursor=h.page(self.conn,pid,scope,'journal',limit=2)['next_cursor']
        core.forget_project(self.conn,pid,expected_scope_token=scope)
        with self.assertRaises(workbench.Conflict):h.page(self.conn,pid,scope,'journal',cursor=cursor,limit=2)
        with self.conn:self.conn.execute('INSERT INTO projects(id,name,slug) VALUES(?,?,?)',(pid,'Replaceable','replaceable'))
        fresh=self.conn.execute('SELECT scope_token FROM projects WHERE id=?',(pid,)).fetchone()[0]
        self.assertNotEqual(fresh,scope)
        with self.assertRaises(workbench.Conflict):h.page(self.conn,pid,fresh,'journal',cursor=cursor,limit=2)
        self.assertEqual(h.page(self.conn,pid,fresh,'journal')['total'],0)

    def test_mutation_between_pages_fails_closed_instead_of_skipping_or_duplicating(self):
        first=self.page('tasks',limit=10)
        with self.conn:self.conn.execute('UPDATE tasks SET title=? WHERE id=?',('Changed',first['items'][0]['id']))
        with self.assertRaisesRegex(workbench.Conflict,'changed'):self.page('tasks',limit=10,cursor=first['next_cursor'])
        fresh=self.page('tasks',limit=10)
        with self.conn:self.conn.execute('INSERT INTO tasks(project_id,title) VALUES(?,?)',(self.pid,'New work'))
        with self.assertRaises(workbench.Conflict):self.page('tasks',limit=10,cursor=fresh['next_cursor'])
        # Other-project changes don't invalidate this project's history.
        first=self.page('tasks',limit=10)
        with self.conn:self.conn.execute('INSERT INTO tasks(project_id,title) VALUES(?,?)',(self.other,'Foreign work'))
        self.assertEqual(len(self.page('tasks',limit=10,cursor=first['next_cursor'])['items']),10)

    def test_safe_labels_no_foreign_relationships_no_hidden_data_or_oracle(self):
        foreign=self.conn.execute('SELECT id FROM tasks WHERE project_id=? ORDER BY id LIMIT 1',(self.other,)).fetchone()[0]
        with self.conn:
            local=self.conn.execute('''INSERT INTO tasks(project_id,parent_id,title,body) VALUES(?,?,?,?)''',
                    (self.pid,foreign,'Bearer secret-value','unexposed raw prompt')).lastrowid
            self.conn.execute('''INSERT INTO entries(project_id,task_id,kind,text,actor,ts) VALUES(?,?,?,?,?,?)''',
                    (self.pid,foreign,'note','Open /private/secret-location','ak-raw-actor','2025-01-01 10:00:00'))
            self.conn.execute('UPDATE projects SET note=? WHERE id=?',('api_key=private-secret',self.pid))
        summary=self.summary();self.assertIsNone(summary['project']['note'])
        task=self.page('tasks')['items'][0];self.assertEqual(task['id'],local);self.assertIsNone(task['parent_id'])
        self.assertEqual(task['title'],'Task #%s'%local)
        note=self.page('journal')['items'][0];self.assertIsNone(note['task_id']);self.assertIsNone(note['preview']);self.assertTrue(note['preview_withheld'])
        self.assertEqual(self.page('journal',filters={'query':'location'})['total'],0)
        with self.assertRaises(ValueError):self.page('journal',filters={'query':'secret-location'})
        combined=json.dumps([summary]+[self.page(s) for s in h.STREAMS])
        for secret in ('/private/','Bearer secret-value','private-secret','secret-location','raw prompt','private command',
                       'private-command','private native session','private checkpoint summary','private provider session',
                       'private-worker-identifier','ak-raw-actor','private turn identifier'):
            self.assertNotIn(secret,combined)

    def test_proof_latest_and_usage_separate_sources(self):
        proof=self.page('proofs')['items'][0]
        self.assertTrue(proof['current_verified']);self.assertTrue(proof['exact_review_packet'])
        self.assertEqual(proof['sha'],proof['checkpoint_sha'])
        self.assertEqual(self.page('proofs',filters={'query':proof['sha']})['total'],1)
        run=self.page('runs')['items'][0]
        self.assertEqual(run['id'],self.aid);self.assertTrue(run['proof_current']);self.assertEqual(run['runtime']['health'],'ended')
        self.assertEqual(self.page('usage_imports')['items'][0]['input_tokens'],10)
        self.assertEqual(self.page('usage_native')['items'][0]['input_tokens'],17)
        self.assertIsNone(self.page('usage_native')['items'][0]['cost_usd_micros'])
        self.assertFalse(self.summary()['coverage']['usage_sources_combined'])
        # Old verified verdict is historical if a newer attempt or checkpoint exists.
        with self.conn:self.conn.execute('UPDATE mission_attempts SET checkpoint_sha=? WHERE id=?',('1'*40,self.aid))
        proof=self.page('proofs')['items'][0]
        self.assertFalse(proof['current_verified']);self.assertFalse(proof['exact_review_packet'])
        self.assertEqual(self.summary()['counts']['current_verified_tasks'],0)

    def test_read_only_no_mutation_and_unknown_empty(self):
        pid,scope=self.project('empty','Empty')
        before=self.conn.total_changes;dump='\n'.join(self.conn.iterdump())
        with patch.object(project_picker,'_git',side_effect=AssertionError('unexpected Git')):
            for stream in h.STREAMS:self.assertEqual(h.page(self.conn,pid,scope,stream)['total'],0)
            empty=h.summary(self.conn,pid,scope)
            self.assertEqual(empty['counts']['tasks'],0);self.assertIsNone(empty['coverage']['human_acceptance'])
            self.summary();self.walk('journal',limit=17)
        self.assertEqual(self.conn.total_changes,before)
        self.assertEqual('\n'.join(self.conn.iterdump()),dump)
        self.assertFalse(self.conn.in_transaction)
        self.conn.execute('BEGIN')
        self.summary()
        self.assertTrue(self.conn.in_transaction)
        self.conn.rollback()


if __name__=='__main__':unittest.main()
