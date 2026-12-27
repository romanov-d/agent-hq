"""Synthetic local team scope, actual Git artifact record & SQLite transaction races."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from agenthq import audit_ledger, core, mission, team_access as teams, team_coordination as c, workspace_records

NOW=1700000000


def rid(value):return hashlib.sha256(value.encode()).hexdigest()[:32]


class CoordinationTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(prefix='coordination-fixture-');self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve();self.path=str(self.root/'fixture.db');self.db=core.connect(self.path);self.addCleanup(self.db.close)
        clock=patch.object(time,'time',return_value=NOW);clock.start();self.addCleanup(clock.stop)
        self.a='org-a';self.b='org-b';self.admin=teams.bootstrap(self.db,self.a,owner_authorized=True);self.other_admin=teams.bootstrap(self.db,self.b,owner_authorized=True)
        self.p=self.project('repo-one');self.other=self.project('repo-two');self.foreign=self.project('repo-foreign')
        for org,admin,p in ((self.a,self.admin,self.p),(self.a,self.admin,self.other),(self.b,self.other_admin,self.foreign)):
            teams.register_project(self.db,admin['credential'],org,*p,owner_authorized=True)
            teams.change_project_role(self.db,admin['credential'],org,*p,admin['member_id'],'admin')
        self.operator=self.member(self.a,self.admin,self.p,'operator');self.viewer=self.member(self.a,self.admin,self.p,'viewer')
        self.reviewer=self.member(self.a,self.admin,self.p,'reviewer');self.second=self.member(self.a,self.admin,self.p,'operator')
        self.wrong_project=self.member(self.a,self.admin,self.other,'operator');self.foreign_user=self.member(self.b,self.other_admin,self.foreign,'operator')
        self.task=self.mission_task(self.p);self.old_task=self.mission_task(self.other);self.foreign_task=self.mission_task(self.foreign)
        self.spec={'kind':'task','id':self.task}

    def project(self,name):
        root=self.root/name;root.mkdir();pid=self.db.execute('INSERT INTO projects(slug,name,path) VALUES(?,?,?)',(name,name,str(root))).lastrowid;self.db.commit()
        return pid,self.db.execute('SELECT scope_token FROM projects WHERE id=?',(pid,)).fetchone()[0]

    def member(self,org,admin,p,role):
        invite=teams.invite(self.db,admin['credential'],org,role,project_grants=[{'project_id':p[0],'scope_token':p[1],'role':role}])
        return teams.activate(self.db,org,invite['invitation'])

    def mission_task(self,p,mid=None):
        mid=mid or mission.create_mission(self.db,p[0],'PRIVATE-MISSION')['id']
        return mission.add_task(self.db,mid,'PRIVATE-TASK',body='private source task body',checks=[{'argv':['private-command']}])['id']

    def create(self,label='one',kind='handoff',who=None,p=None,org=None,**changes):
        who=who or self.operator;p=p or self.p;args={'kind':kind,'source':self.spec,'title':'Review needed','note':'Please inspect the recorded result',
            'recipient_id':self.viewer['member_id'] if kind=='handoff' else None,'request_id':rid(label),'allow_share':True}
        args.update(changes);return c.create(self.db,who['credential'],org or self.a,*p,**args)

    def transition(self,record,label,action,who=None,**kw):
        who=who or self.operator
        return c.transition(self.db,who['credential'],self.a,*self.p,item_id=record['item_id'],expected_revision=record['revision'],
                            action=action,request_id=rid(label),allow_change=True,**kw)

    def hist(self,record,who=None,p=None,org=None):return c.history(self.db,(who or self.viewer)['credential'],org or self.a,*(p or self.p),item_id=record['item_id'])

    def test_share_idempotency_acknowledge_roles_and_immutable_audit(self):
        with self.assertRaises(c.CoordinationError):self.create(allow_share=False)
        for who in (self.viewer,self.reviewer,self.wrong_project,self.foreign_user):
            with self.subTest(who=who['member_id']),self.assertRaises(teams.AccessDenied):self.create(who=who)
        rec=self.create();self.assertEqual(rec['revision'],1);self.assertEqual(rec['state'],'pending');self.assertEqual(rec['source']['task_id'],self.task)
        self.assertTrue(rec['receipt_verified']);self.assertFalse(rec['task_verified_or_executed']);self.assertFalse(rec['outbound_delivered'])
        again=self.create();self.assertTrue(again['replayed']);self.assertEqual(again['receipt_digest'],rec['receipt_digest'])
        with self.assertRaises(c.CoordinationError):self.create(note='Different shared note')
        for who in (self.operator,self.admin,self.reviewer,self.second):
            with self.assertRaises(c.CoordinationError):self.transition(rec,'bad-ack','acknowledge',who=who)
        ack=self.transition(rec,'ack','acknowledge',who=self.viewer);self.assertEqual((ack['state'],ack['revision']),('acknowledged',2))
        self.assertFalse(ack['task_verified_or_executed']);self.assertTrue(self.transition(rec,'ack','acknowledge',who=self.viewer)['replayed'])
        with self.assertRaises(c.CoordinationError):self.transition(rec,'stale','withdraw')
        hist=self.hist(rec);self.assertEqual([r['state'] for r in hist['revisions']],['pending','acknowledged'])
        self.assertEqual(self.db.execute('SELECT count(*) FROM team_coordination_events').fetchone()[0],2)
        with self.assertRaises(sqlite3.IntegrityError):
            with self.db:self.db.execute('UPDATE team_coordination_events SET state=? WHERE item_id=?',('cancelled',rec['item_id']))
        with self.assertRaises(sqlite3.IntegrityError):
            with self.db:self.db.execute('DELETE FROM team_coordination_events WHERE item_id=?',(rec['item_id'],))
        self.assertEqual(mission.get_task(self.db,self.task)['status'],'queued')
        audit=audit_ledger.verify(self.db,{'org_id':self.a,'project_id':self.p[0],'scope_token':self.p[1]});self.assertTrue(audit['valid']);self.assertGreater(audit['anchor']['head_seq'],0)
        data=json.dumps(hist);rows=' '.join(r[0] for r in self.db.execute('SELECT body FROM team_coordination_events'))
        for value in (self.operator['credential'],self.viewer['credential'],self.p[1],str(self.root),'PRIVATE-TASK','private source task body','private-command'):
            self.assertNotIn(value,data);self.assertNotIn(value,rows)

    def test_project_and_tenant_exact_source_recipient_and_rebind(self):
        for source in ({'kind':'task','id':self.old_task},{'kind':'task','id':self.foreign_task}):
            with self.assertRaises(c.CoordinationError):self.create(source=source)
        # Legacy/unbound mission does not gain authority from numeric project ID.
        mid=self.db.execute('INSERT INTO missions(project_id,title,created_at) VALUES (?,?,?)',(self.p[0],'Unbound',NOW)).lastrowid;self.db.commit()
        task=mission.add_task(self.db,mid,'Legacy')['id']
        with self.assertRaises(c.CoordinationError):self.create(source={'kind':'task','id':task})
        for member in (self.wrong_project['member_id'],self.foreign_user['member_id'],self.operator['member_id']):
            with self.assertRaises(c.CoordinationError):self.create(recipient_id=member)
        rec=self.create()
        for who,p,org in ((self.admin,self.other,self.a),(self.other_admin,self.foreign,self.b),(self.wrong_project,self.p,self.a)):
            with self.assertRaises((teams.AccessDenied,c.CoordinationError)):self.hist(rec,who,p,org)
        with self.db:self.db.execute('UPDATE projects SET path=? WHERE id=?',(str(self.root/'new-repo'),self.p[0]))
        with self.assertRaises(teams.AccessDenied):self.hist(rec)
        fresh=(self.p[0],self.db.execute('SELECT scope_token FROM projects WHERE id=?',(self.p[0],)).fetchone()[0])
        teams.register_project(self.db,self.admin['credential'],self.a,*fresh,owner_authorized=True)
        teams.change_project_role(self.db,self.admin['credential'],self.a,*fresh,self.admin['member_id'],'admin')
        with self.assertRaises(c.CoordinationError):self.hist(rec,self.admin,fresh)
        self.assertEqual(c.list_items(self.db,self.admin['credential'],self.a,*fresh)['items'],[])
        with self.assertRaises(c.CoordinationError):self.create('new',who=self.admin,p=fresh,recipient_id=self.admin['member_id'])
        self.assertEqual(self.db.execute('SELECT count(*) FROM team_coordination_events').fetchone()[0],1)

    def test_revocation_assignment_blocker_decision_and_page_filters(self):
        rec=self.create();block=self.create('block','blocker',recipient_id=self.second['member_id']);decision_node=workspace_records.create_node(self.db,*self.p,'decision','Private note','Private source decision')
        d=self.create('decide','decision',source={'kind':'decision_node','id':decision_node['id']},title='Chosen path',note='Keep the local behavior')
        self.assertEqual(d['source']['origin'],'operator_recorded_decision');self.assertNotIn('Private source decision',json.dumps(d))
        with self.assertRaises(c.CoordinationError):self.transition(d,'revise-wrong','revise',who=self.second,title='No',note='Changed')
        updated=self.transition(d,'revision','revise',title='Updated choice',note='Use the revised implementation')
        self.assertEqual(updated['revision'],2);self.assertEqual([x['note'] for x in self.hist(d)['revisions']],['Keep the local behavior','Use the revised implementation'])
        self.assertEqual(self.transition(block,'resolve','resolve',who=self.second)['state'],'resolved')
        with self.assertRaises(c.CoordinationError):self.transition(block,'stale-reopen','reopen')
        b2=self.hist(block)['revisions'][-1];self.assertEqual(self.transition(b2,'reopen','reopen')['state'],'open')
        teams.change_project_role(self.db,self.admin['credential'],self.a,*self.p,self.viewer['member_id'],None)
        with self.assertRaises(teams.AccessDenied):self.transition(rec,'revoked-ack','acknowledge',who=self.viewer)
        self.assertFalse(self.hist(rec,self.admin)['revisions'][-1]['recipient_current'])
        reassigned=self.transition(rec,'assign','assign',recipient_id=self.reviewer['member_id']);self.assertEqual(reassigned['revision'],2)
        ack=self.transition(reassigned,'acknowledge','acknowledge',who=self.reviewer);self.assertEqual(ack['state'],'acknowledged')
        q=c.list_items(self.db,self.admin['credential'],self.a,*self.p,kind='blocker',state='open');self.assertEqual([x['item_id'] for x in q['items']],[block['item_id']])
        with patch.object(c,'MAX_SCAN',1):
            seen=[];cursor=None
            while True:
                q=c.list_items(self.db,self.admin['credential'],self.a,*self.p,limit=1,before=cursor);seen.extend(x['item_id'] for x in q['items']);cursor=q['next_before']
                if q['complete']:break
                self.assertIsNotNone(cursor)
            self.assertEqual(set(seen),{rec['item_id'],block['item_id'],d['item_id']});self.assertEqual(len(seen),3)

    def test_notification_optin_is_self_only_metadata_and_replay(self):
        self.assertEqual(c.notification_preference(self.db,self.viewer['credential'],self.a,*self.p)['enabled'],False)
        initial=self.create('notify-disabled',notify=True);self.assertFalse(initial['notification']['recipient_opted_in_at_recording'])
        pref=c.set_notifications(self.db,self.viewer['credential'],self.a,*self.p,enabled=True,expected_revision=0,request_id=rid('enable'),allow_change=True)
        self.assertEqual(pref['state'],'enabled');self.assertEqual(pref['revision'],1)
        self.assertEqual(c.notification_preference(self.db,self.viewer['credential'],self.a,*self.p)['enabled'],True)
        with self.assertRaises(c.CoordinationError):self.hist(pref,self.admin)
        with self.assertRaises(c.CoordinationError):c.set_notifications(self.db,self.viewer['credential'],self.a,*self.p,enabled=False,expected_revision=0,request_id=rid('stale-pref'),allow_change=True)
        r=self.create('notify-enabled',notify=True);self.assertTrue(r['notification']['recipient_opted_in_at_recording']);self.assertEqual(r['notification']['preference_revision'],1)
        self.assertEqual(r['notification']['delivery'],'not_sent');self.assertFalse(r['outbound_delivered'])
        # A later preference change doesn't alter an immutable historical intent.
        c.set_notifications(self.db,self.viewer['credential'],self.a,*self.p,enabled=False,expected_revision=1,request_id=rid('disable'),allow_change=True)
        same=self.create('notify-enabled',notify=True);self.assertTrue(same['notification']['recipient_opted_in_at_recording']);self.assertTrue(same['replayed'])
        self.assertFalse(self.create('now-disabled',notify=True)['notification']['recipient_opted_in_at_recording'])
        self.assertEqual([x[0] for x in self.db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'notification_%'")],[])

    def test_worker_message_and_exact_recorded_artifact_no_raw_source(self):
        repo=self.root/'repo-one'
        def git(*args):return subprocess.check_output(['git','-C',str(repo),*args],stderr=subprocess.DEVNULL,text=True).strip()
        git('init','-q');git('config','user.name','Fixture');git('config','user.email','fixture@example.test');(repo/'example.md').write_text('Synthetic private source artifact')
        git('add','example.md');git('commit','-qm','Fixture');sha=git('rev-parse','HEAD')
        mid=mission.get_task(self.db,self.task)['mission_id'];recipient=self.mission_task(self.p,mid)
        job=mission.claim_next(self.db,mid,'worker-fixture',task_id=self.task)
        mission.checkpoint(self.db,self.task,job['lease_token'],sha,str(repo),summary='Private checkpoint')
        artifact=workspace_records.create_node(self.db,*self.p,'artifact','Private artifact label',commit=sha,file='example.md')
        msg=workspace_records.send(self.db,*self.p,self.task,recipient,job['lease_token'],'handoff','Private thread title','Private worker note',artifact_id=artifact['id'])
        shared=self.create('message',source={'kind':'worker_message','id':msg['id']})
        self.assertEqual(shared['source']['artifact_id'],artifact['id']);self.assertEqual(shared['source']['checkpoint_sha'],sha);self.assertFalse(shared['source']['artifact_content_verified'])
        self.assertTrue(shared['source']['source_current'])
        for v in ('Private worker note','Private thread title','Private artifact label','example.md','Synthetic private source artifact',job['lease_token']):
            self.assertNotIn(v,json.dumps(shared))
        # Checkpoint changed; immutable receipt stays, provenance becomes historical.
        mission.checkpoint(self.db,self.task,job['lease_token'],'2'*40,str(repo),summary='New checkpoint')
        self.assertFalse(self.hist(shared)['revisions'][0]['source']['source_current'])
        with self.assertRaises(c.CoordinationError):self.create('changed-message',source={'kind':'worker_message','id':msg['id']})

    def test_audit_rolls_back_receipt_reject_private_text_and_request_secrets(self):
        for changes in ({'note':self.operator['credential']},{'title':self.p[1]},{'note':'Open /private/folder'},{'note':'<script>bad</script>'},{'request_id':self.p[1]}):
            with self.assertRaises(c.CoordinationError):self.create(**changes)
        with patch.object(audit_ledger,'append_in_transaction',side_effect=RuntimeError('test audit failure')):
            with self.assertRaises(RuntimeError):self.create('auditfail')
        self.assertFalse(c._ready(self.db));rec=self.create('auditfail');self.assertEqual(rec['revision'],1)
        with patch.object(audit_ledger,'_check_record',side_effect=audit_ledger.AuditDenied('test invalid audit')):
            with self.assertRaises(audit_ledger.AuditDenied):self.hist(rec)

    def test_stored_audit_head_cannot_be_rolled_back_and_receipt_stay_green(self):
        record=self.create()
        scope={'org_id':self.a,'project_id':self.p[0],'scope_token':self.p[1]}
        norm=audit_ledger._scope(scope);stream=audit_ledger._stream_id(norm)
        # Simulate hostile/offline database rewriting after bypassing the
        # ordinary SQL guard; current receipt must still refuse green.
        with self.db:
            self.db.execute('DROP TRIGGER audit_ledger_head_forward')
            self.db.execute('UPDATE audit_ledger_streams SET head_seq=0, head_hash=? WHERE stream_id=?',(audit_ledger._genesis(stream),stream))
        with self.assertRaises((audit_ledger.AuditDenied,c.CoordinationError)):self.hist(record)

    def test_copy_store_has_no_fresh_coordination_and_restore_credentials_revoked(self):
        record=self.create()
        copied=core.connect(str(self.root/'restore.db'))
        try:
            self.db.backup(copied)
            self.assertEqual(c.list_items(copied,self.viewer['credential'],self.a,*self.p)['items'],[])
            with self.assertRaises(c.CoordinationError):c.history(copied,self.viewer['credential'],self.a,*self.p,item_id=record['item_id'])
            copied.execute('BEGIN IMMEDIATE');teams.quarantine_after_restore_in_transaction(copied);copied.commit()
            with self.assertRaises(teams.AccessDenied):c.list_items(copied,self.viewer['credential'],self.a,*self.p)
            self.assertEqual(copied.execute('SELECT count(*) FROM team_coordination_events').fetchone()[0],1)
        finally:copied.close()

    def test_same_revision_concurrency_idempotent_create(self):
        barrier=threading.Barrier(2)
        def create_race(_):
            db=core.connect(self.path)
            try:
                barrier.wait(timeout=5)
                return c.create(db,self.operator['credential'],self.a,*self.p,kind='blocker',source=self.spec,
                    title='Concurrent blocker',note='Local issue',request_id=rid('same-create'),allow_share=True)
            finally:db.close()
        with ThreadPoolExecutor(max_workers=2) as pool:a,b=pool.map(create_race,range(2))
        self.assertEqual(a['receipt_digest'],b['receipt_digest']);self.assertEqual({a['replayed'],b['replayed']},{False,True})
        barrier=threading.Barrier(2)
        def revise_race(i):
            db=core.connect(self.path)
            try:
                barrier.wait(timeout=5)
                try:return c.transition(db,self.operator['credential'],self.a,*self.p,item_id=a['item_id'],expected_revision=1,action='revise',
                            title='Changed '+str(i),note='Different revision',request_id=rid('rev-'+str(i)),allow_change=True)['revision']
                except c.CoordinationError:return None
            finally:db.close()
        with ThreadPoolExecutor(max_workers=2) as pool:out=list(pool.map(revise_race,range(2)))
        self.assertEqual(out.count(2),1);self.assertEqual(out.count(None),1);self.assertEqual(self.hist(a)['current_revision'],2)


if __name__=='__main__':unittest.main()
