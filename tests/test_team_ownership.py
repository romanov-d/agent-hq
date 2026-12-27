"""Synthetic tenant/role fixtures, exact Git objects and SQLite races; no remote use."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from agenthq import audit_ledger, core, mission, team_access as t, team_ownership as o


class OwnershipTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(prefix='agenthq-team-ownership-');self.addCleanup(temp.cleanup);self.root=Path(temp.name).resolve()
        self.db=self.root/'workspace.db';self.conn=core.connect(str(self.db));self.addCleanup(self.conn.close)
        self.home=self.root/'home';self.home.mkdir();self.env={'PATH':os.defpath,'HOME':str(self.home),'GIT_CONFIG_NOSYSTEM':'1','GIT_CONFIG_GLOBAL':os.devnull,'GIT_TERMINAL_PROMPT':'0','GIT_ALLOW_PROTOCOL':''}
        self.admin=t.bootstrap(self.conn,'alpha',owner_authorized=True,now=100);self.other_admin=t.bootstrap(self.conn,'beta',owner_authorized=True,now=100)
        self.repo=self.repo_fixture();self.p=core.register(self.conn,str(self.repo));self.pid,self.token=self.p['id'],self.p['scope_token']
        foreign=self.root/'other';foreign.mkdir();self.q=core.register(self.conn,str(foreign));self.qid,self.qtoken=self.q['id'],self.q['scope_token']
        for org,admin,pid,token in [('alpha',self.admin,self.pid,self.token),('beta',self.other_admin,self.qid,self.qtoken)]:
            t.register_project(self.conn,admin['credential'],org,pid,token,owner_authorized=True,now=101)
            t.change_project_role(self.conn,admin['credential'],org,pid,token,admin['member_id'],'admin',now=101)
        self.owner=self.member('operator');self.backup=self.member('operator');self.r1=self.member('reviewer');self.r2=self.member('reviewer');self.viewer=self.member('viewer');self.foreign=self.member('operator','beta')
        self.mid=mission.create_mission(self.conn,self.pid,'Scoped mission')['id'];mission.pin_base(self.conn,self.mid,self.sha)
        self.tid=mission.add_task(self.conn,self.mid,'Tracked fixture task',body='PRIVATE-TASK-BODY',checks=[{'argv':['private-fixture-check']}])['id']
        self.foreign_mid=mission.create_mission(self.conn,self.qid,'Foreign mission')['id'];self.foreign_tid=mission.add_task(self.conn,self.foreign_mid,'Foreign secret task')['id']

    def git(self,*argv):
        return subprocess.check_output(['git','-c','commit.gpgSign=false','-C',str(self.repo),*argv],env=self.env,stderr=subprocess.DEVNULL,text=True,timeout=10).strip()
    def repo_fixture(self):
        self.repo=self.root/'repo';self.repo.mkdir();self.git('init','-q');self.git('config','user.name','Synthetic owner');self.git('config','user.email','fixture@localhost')
        (self.repo/'.github').mkdir();(self.repo/'.github/CODEOWNERS').write_text('# Declaration fixture\n* @example-team/backend private-owner@example.invalid\n/docs/ @docs-team\n[bad] @nope\n')
        (self.repo/'CODEOWNERS').write_text('* @fallback\n');(self.repo/'README.md').write_text('Synthetic repo\n');self.git('add','--','.');self.git('commit','-qm','Initial fixture');self.sha=self.git('rev-parse','HEAD');return self.repo

    def member(self,role,org='alpha'):
        admin=self.admin if org=='alpha' else self.other_admin;pid,token=(self.pid,self.token) if org=='alpha' else (self.qid,self.qtoken)
        invite=t.invite(self.conn,admin['credential'],org,role,project_grants=[{'project_id':pid,'scope_token':token,'role':role}],now=102)
        return t.activate(self.conn,org,invite['invitation'],now=103)
    def args(self,user=None):return (self.conn,(user or self.admin)['credential'],'alpha',self.pid,self.token)
    def assign(self,owner=None,revision=0,**kw):
        return o.assign_task(*self.args(),self.tid,**dict(dict(owner_id=(owner or self.owner)['member_id'],expected_revision=revision,approve=True,now=110),**kw))
    def checkpoint(self,status='review'):
        job=mission.claim_next(self.conn,self.mid,'unverified-local-worker-label',task_id=self.tid)
        mission.checkpoint(self.conn,self.tid,job['lease_token'],self.sha,str(self.repo),summary='PRIVATE-ATTEMPT-SUMMARY',session_id='PRIVATE-SESSION-ID')
        mission.finish_attempt(self.conn,self.tid,job['lease_token'],status);return job['attempt_id']
    def open(self,aid,owner=None,**kw):
        user=owner or self.owner;plan=o.prepare_review(*self.args(user),aid,now=kw.get('now',112)-1)
        return o.open_review(*self.args(user),aid,checkpoint=plan['checkpoint'],state_digest=plan['state_digest'],expected_ownership_revision=plan['expected_ownership_revision'],**dict(dict(approve=True,now=112,due_at=150),**kw))
    def reviewer(self,s,reviewer=None,**kw):
        return o.assign_reviewer(*self.args(),s['subject_id'],**dict(dict(reviewer_id=(reviewer or self.r1)['member_id'],expected_revision=s['revision'],approve=True,now=113),**kw))

    def test_scoped_ownership_role_cas_reassign_and_no_implicit_authority(self):
        changes=self.conn.total_changes;unassigned=o.list_tasks(*self.args(self.viewer),now=110);self.assertEqual(unassigned['items'][0]['owner_state'],'unassigned')
        self.assertEqual(self.conn.total_changes,changes);self.assertFalse(o._ready(self.conn))
        for user in (self.viewer,self.owner,self.r1):
            with self.assertRaises(t.AccessDenied):o.assign_task(*self.args(user),self.tid,owner_id=self.owner['member_id'],expected_revision=0,approve=True,now=110)
        with self.assertRaisesRegex(o.OwnershipError,'selected_member_not_eligible'):self.assign(self.foreign)
        with self.assertRaisesRegex(o.OwnershipError,'selected_member_not_eligible'):self.assign(self.viewer)
        with self.assertRaisesRegex(o.OwnershipError,'selected_backup_not_eligible'):self.assign(self.owner,backup_id=self.owner['member_id'])
        a=self.assign(backup_id=self.backup['member_id'],due_at=175);self.assertEqual(a['revision'],1);self.assertFalse(a['assignment_authorizes_execution'])
        self.assertFalse(self.assign(revision=1,backup_id=self.backup['member_id'])['changed'])
        with self.assertRaisesRegex(o.OwnershipError,'revision_changed'):self.assign(self.backup,revision=0)
        b=self.assign(self.backup,revision=1);self.assertEqual((b['revision'],b['owner_id'],b['due_at']),(2,self.backup['member_id'],175))
        self.assertEqual(o.task_status(*self.args(self.viewer),self.tid,now=111)['owner_id'],self.backup['member_id'])
        self.assertEqual(mission.get_task(self.conn,self.tid)['status'],'queued')
        with self.assertRaises(t.AccessDenied):o.task_status(*self.args(),self.foreign_tid,now=111)
        with self.assertRaises(t.AccessDenied):o.task_status(self.conn,self.other_admin['credential'],'beta',self.pid,self.token,self.tid,now=111)
        rowcount=self.conn.execute('SELECT count(*) FROM team_task_ownership_versions').fetchone()[0];self.assertEqual(rowcount,2)
        with self.assertRaises(sqlite3.IntegrityError):self.conn.execute("UPDATE team_task_ownership_versions SET owner_id=NULL WHERE revision=1")
        self.conn.rollback()
        for private in (self.token,self.admin['credential'],str(self.repo),'PRIVATE-TASK-BODY','private-fixture-check'):
            self.assertNotIn(private,json.dumps(b))

    def test_managed_review_direct_guard_absence_escalation_reassignment_and_decision(self):
        self.assign();aid=self.checkpoint();s=self.open(aid)
        self.assertEqual(s['state'],'attention');self.assertEqual(s['revision'],1);self.assertIn('reviewer-unassigned',s['attention'])
        self.assertFalse(self.open(aid)['changed']);self.assertEqual(o.review_assignments(*self.args(self.owner),now=113)['total'],1)
        self.assertEqual(o.review_assignments(*self.args(self.backup),now=113)['total'],0)
        with self.assertRaises(t.AccessDenied):o.review_assignments(*self.args(self.viewer),now=113)
        with self.assertRaises(t.AccessDenied):o.review_status(*self.args(self.backup),s['subject_id'],now=113)
        with self.assertRaises(t.AccessDenied):t.decide_review(*self.args(self.r1),s['subject_id'],'accepted',now=113)
        r=self.reviewer(s,backup_id=self.r2['member_id']);self.assertEqual((r['revision'],r['due_at']),(2,150));self.assertEqual(r['state'],'waiting')
        # Assigned reviewer can inspect, but original public decision endpoint
        # cannot bypass the managed CAS and cannot use a caller-supplied actor.
        t.authorize(self.conn,self.r1['credential'],'alpha','review.decide',project_id=self.pid,scope_token=self.token,subject_id=s['subject_id'],now=114)
        with self.assertRaisesRegex(o.OwnershipError,'managed_review_requires_current_assignment_revision'):t.decide_review(*self.args(self.r1),s['subject_id'],'accepted',now=114)
        with self.assertRaises(t.AccessDenied):o.decide(*self.args(self.r2),s['subject_id'],'accepted',expected_revision=2,approve=True,now=114)
        with self.assertRaisesRegex(o.OwnershipError,'no_escalation_condition'):o.escalate_review(*self.args(),s['subject_id'],expected_revision=2,approve=True,now=114)
        absence=o.set_availability(*self.args(self.r1),self.r1['member_id'],away_until=170,expected_revision=0,approve=True,now=115);self.assertEqual(absence['revision'],1)
        waiting=o.review_status(*self.args(self.admin),s['subject_id'],now=116);self.assertEqual(waiting['reviewer_state'],'declared-away');self.assertEqual(waiting['backup_state'],'eligible')
        with self.assertRaises(t.AccessDenied):o.decide(*self.args(self.r1),s['subject_id'],'accepted',expected_revision=2,approve=True,now=116)
        esc=o.escalate_review(*self.args(),s['subject_id'],expected_revision=2,approve=True,now=116);self.assertEqual((esc['revision'],esc['reviewer_id']),(3,self.r1['member_id']));self.assertIn('reviewer-declared-away',esc['attention'])
        self.assertFalse(o.escalate_review(*self.args(),s['subject_id'],expected_revision=3,approve=True,now=117)['changed'])
        new=self.reviewer(esc,self.r2,now=118);self.assertEqual(new['revision'],4);self.assertIsNone(new['escalated_at'])
        with self.assertRaises(t.AccessDenied):o.decide(*self.args(self.r1),s['subject_id'],'accepted',expected_revision=4,approve=True,now=119)
        with self.assertRaisesRegex(o.OwnershipError,'current_assignment_revision'):o.decide(*self.args(self.r2),s['subject_id'],'accepted',expected_revision=3,approve=True,now=119)
        final=o.decide(*self.args(self.r2),s['subject_id'],'accepted',expected_revision=4,approve=True,now=120)
        self.assertEqual(final['current_decision'],'accepted');self.assertFalse(final['merge_performed']);self.assertFalse(final['execution_authorized'])
        self.assertEqual(mission.get_task(self.conn,self.tid)['status'],'review')
        self.assertEqual(self.conn.execute('SELECT count(*) FROM team_access_review_decisions').fetchone()[0],1)
        self.assertFalse(o.decide(*self.args(self.r2),s['subject_id'],'accepted',expected_revision=4,approve=True,now=121)['changed'])
        with self.assertRaises(t.AccessDenied):o.decide(*self.args(self.r2),s['subject_id'],'changes',expected_revision=4,approve=True,now=121)
        with self.assertRaises(o.OwnershipError):self.reviewer(final,self.r1,now=122)
        verified=audit_ledger.verify(self.conn,{'org_id':'alpha','project_id':self.pid,'scope_token':self.token});self.assertTrue(verified['valid'])
        self.assertNotIn('PRIVATE-SESSION-ID',json.dumps(final))

    def test_deadline_and_owner_away_attention_without_automatic_reassignment(self):
        a=self.assign(backup_id=self.backup['member_id'],due_at=130)
        o.set_availability(*self.args(self.owner),self.owner['member_id'],away_until=140,expected_revision=0,approve=True,now=111)
        state=o.task_status(*self.args(),self.tid,now=131)
        self.assertEqual(state['owner_state'],'declared-away');self.assertEqual(state['backup_state'],'eligible')
        self.assertEqual(state['owner_id'],self.owner['member_id']);self.assertIn('task-deadline-passed',state['attention'])
        with self.assertRaisesRegex(o.OwnershipError,'selected_member_not_eligible'):self.assign(self.owner,revision=a['revision'],now=132)
        with self.assertRaisesRegex(o.OwnershipError,'revision_changed'):o.set_availability(*self.args(self.owner),self.owner['member_id'],away_until=None,expected_revision=0,approve=True,now=132)
        self.assertEqual(o.task_status(*self.args(),self.tid,now=140)['owner_state'],'eligible')
        s=self.reviewer(self.open(self.checkpoint(),now=141,due_at=150),now=142)
        overdue=o.review_status(*self.args(),s['subject_id'],now=150);self.assertEqual(overdue['attention'],['review-deadline-passed'])
        escalation=o.escalate_review(*self.args(),s['subject_id'],expected_revision=s['revision'],approve=True,now=150)
        self.assertEqual(escalation['escalation_reason'],'review-deadline-passed');self.assertEqual(escalation['reviewer_id'],self.r1['member_id'])
        self.assertEqual(o.review_assignments(*self.args(self.r1),limit=1,now=151)['items'][0]['subject_id'],s['subject_id'])
        # Direct trusted transaction API still cannot omit/change the managed
        # assignment revision. Public legacy path has no revision parameter.
        self.conn.execute('BEGIN IMMEDIATE')
        with self.assertRaisesRegex(o.OwnershipError,'current_assignment_revision'):
            t.decide_review_in_transaction(*self.args(self.r1),s['subject_id'],'accepted',now=151,_managed_revision=s['revision'])
        self.conn.rollback()
        self.assertEqual(self.conn.execute('SELECT count(*) FROM team_access_review_decisions').fetchone()[0],0)

    def test_prior_owner_and_pending_reviewer_ownership_conflict(self):
        self.assign();self.assign(self.backup,revision=1)
        aid=self.checkpoint();s=self.open(aid,self.backup)
        # Local labels are not identities. Even after role promotion, a
        # previously assigned owner cannot be a reviewer of this task.
        for user in (self.owner,self.backup,self.r1):t.change_project_role(*self.args(),user['member_id'],'admin',now=113)
        with self.assertRaisesRegex(o.OwnershipError,'independent_reviewer'):self.reviewer(s,self.owner)
        with self.assertRaisesRegex(o.OwnershipError,'independent_reviewer'):self.reviewer(s,self.backup)
        r=self.reviewer(s,self.r1)
        with self.assertRaisesRegex(o.OwnershipError,'conflicts_with_pending_review'):self.assign(self.r1,revision=2,now=114)
        self.assertEqual(o.task_status(*self.args(),self.tid,now=114)['owner_id'],self.backup['member_id'])
        t.change_project_role(*self.args(),self.r1['member_id'],None,now=115)
        out=o.review_status(*self.args(),r['subject_id'],now=116);self.assertEqual(out['reviewer_state'],'role-unavailable')
        with self.assertRaises(t.AccessDenied):o.decide(*self.args(self.r1),r['subject_id'],'accepted',expected_revision=r['revision'],approve=True,now=116)

    def test_changed_checkpoint_and_rebound_registration_deny_old_subject(self):
        self.assign();aid=self.checkpoint('failed');s=self.reviewer(self.open(aid))
        mission.requeue(self.conn,self.tid);retry=self.checkpoint()
        stale=o.review_status(*self.args(self.r1),s['subject_id'],now=114);self.assertEqual(stale['state'],'stale');self.assertFalse(stale['can_decide']);self.assertIsNone(stale['current_decision'])
        with self.assertRaisesRegex(o.OwnershipError,'review_context_changed'):o.decide(*self.args(self.r1),s['subject_id'],'accepted',expected_revision=s['revision'],approve=True,now=114)
        fresh=self.open(retry,now=115);self.assertNotEqual(fresh['subject_id'],s['subject_id'])
        other=self.root/'rebound';other.mkdir();self.conn.execute('UPDATE projects SET path=? WHERE id=?',(str(other),self.pid));self.conn.commit()
        new=self.conn.execute('SELECT scope_token FROM projects WHERE id=?',(self.pid,)).fetchone()[0]
        with self.assertRaises(t.AccessDenied):o.task_status(*self.args(),self.tid,now=116)
        t.register_project(self.conn,self.admin['credential'],'alpha',self.pid,new,owner_authorized=True,now=116)
        t.change_project_role(self.conn,self.admin['credential'],'alpha',self.pid,new,self.admin['member_id'],'admin',now=116)
        self.assertEqual(o.list_tasks(self.conn,self.admin['credential'],'alpha',self.pid,new,now=117)['total'],0)
        self.assertEqual(o.review_assignments(self.conn,self.admin['credential'],'alpha',self.pid,new,now=117)['total'],0)
        with self.assertRaises(t.AccessDenied):o.review_status(self.conn,self.admin['credential'],'alpha',self.pid,new,s['subject_id'],now=117)

    def test_two_writers_one_revision_and_audit_rollback(self):
        with patch.object(audit_ledger,'append_in_transaction',side_effect=ValueError('fixture audit failure')):
            with self.assertRaises(ValueError):self.assign()
        self.assertFalse(o._ready(self.conn));self.assertEqual(o.task_status(*self.args(),self.tid,now=110)['revision'],0)
        barrier=threading.Barrier(2)
        def attempt(member):
            with closing(core.connect(str(self.db))) as conn:
                barrier.wait(timeout=5)
                try:return o.assign_task(conn,self.admin['credential'],'alpha',self.pid,self.token,self.tid,owner_id=member['member_id'],expected_revision=0,approve=True,now=110)['changed']
                except o.OwnershipError:return False
        with ThreadPoolExecutor(max_workers=2) as pool:out=list(pool.map(attempt,(self.owner,self.backup)))
        self.assertEqual(sorted(out),[False,True]);self.assertEqual(self.conn.execute('SELECT count(*) FROM team_task_ownership_versions').fetchone()[0],1)

    def test_copy_restore_fences_managed_assignment_and_review_authority(self):
        self.assign();s=self.reviewer(self.open(self.checkpoint()))
        copied_path=self.root/'restore.db'
        with closing(sqlite3.connect(str(copied_path))) as dst:self.conn.backup(dst)
        with closing(core.connect(str(copied_path))) as copied:
            ca=(copied,self.admin['credential'],'alpha',self.pid,self.token)
            self.assertEqual(o.task_status(*ca,self.tid,now=114)['owner_state'],'stale-store')
            self.assertEqual(o.review_status(*ca,s['subject_id'],now=114)['state'],'stale')
            with self.assertRaises(t.AccessDenied):o.decide(copied,self.r1['credential'],'alpha',self.pid,self.token,s['subject_id'],'accepted',expected_revision=s['revision'],approve=True,now=114)
            copied.execute('BEGIN IMMEDIATE');self.assertEqual(o.quarantine_after_restore_in_transaction(copied),2)
            t.quarantine_after_restore_in_transaction(copied,now=115);copied.commit()
            with self.assertRaises(t.AccessDenied):o.task_status(*ca,self.tid,now=116)
        self.assertEqual(o.review_status(*self.args(),s['subject_id'],now=116)['state'],'waiting')
        self.conn.execute('BEGIN IMMEDIATE')
        with self.assertRaisesRegex(o.OwnershipError,'store_not_replaced'):o.quarantine_after_restore_in_transaction(self.conn)
        self.conn.rollback()

    def test_reserved_subject_namespace_fails_closed_even_if_registry_missing(self):
        reserved=o.MANAGED_PREFIX+'a'*(64-len(o.MANAGED_PREFIX))
        with self.assertRaisesRegex(t.AccessDenied,'managed review subject requires ownership'):t.submit_review(*self.args(self.owner),reserved,now=110)
        self.assign();s=self.reviewer(self.open(self.checkpoint()))
        self.assertTrue(o.is_managed_subject_id(s['subject_id']))
        # Synthetic severe schema loss: original team review subject still
        # exists, but dropping the whole assignment schema must not downgrade.
        for table in ('team_review_ownership_versions','team_review_ownership_subjects','team_task_ownership_versions','team_availability_versions'):
            self.conn.execute('DROP TABLE '+table)
        self.conn.execute('DELETE FROM meta WHERE key=?',(o.MARKER,));self.conn.commit()
        with self.assertRaisesRegex(o.OwnershipError,'assignment_store_unavailable'):
            t.decide_review(*self.args(self.r1),s['subject_id'],'accepted',now=114)
        self.assertEqual(self.conn.execute('SELECT count(*) FROM team_access_review_decisions').fetchone()[0],0)

    def test_codeowners_exact_tracked_object_no_mapping_no_worktree_reads(self):
        (self.repo/'.github/CODEOWNERS').write_text('* @DIRTY-WORKTREE\n')
        first=o.inspect_codeowners(*self.args(self.r1),self.sha,now=110)
        self.assertEqual(first['path'],'.github/CODEOWNERS');self.assertEqual(first['rules'][0]['declared_handles'],['@example-team/backend'])
        self.assertEqual(first['unresolved_owner_refs'],1);self.assertEqual(first['unsupported_lines'],1)
        for value in ('DIRTY-WORKTREE','private-owner@example.invalid',str(self.repo),self.token):self.assertNotIn(value,json.dumps(first))
        self.assertFalse(first['automatic_assignment']);self.assertFalse(first['owner_identity_verified']);self.assertFalse(first['pattern_matching_performed'])
        with self.assertRaises(t.AccessDenied):o.inspect_codeowners(*self.args(self.viewer),self.sha,now=110)
        with self.assertRaises(t.AccessDenied):o.inspect_codeowners(self.conn,self.other_admin['credential'],'beta',self.pid,self.token,self.sha,now=110)
        (self.repo/'.github/CODEOWNERS').unlink();self.git('add','-u');self.git('commit','-qm','Use fallback');new=self.git('rev-parse','HEAD')
        self.assertEqual(o.inspect_codeowners(*self.args(self.r1),new,now=111)['rules'][0]['declared_handles'],['@fallback'])
        self.assertEqual(o.inspect_codeowners(*self.args(self.r1),self.sha,now=111)['rules'][0]['declared_handles'],['@example-team/backend'])
        (self.repo/'.github/CODEOWNERS').symlink_to('../README.md');self.git('add','--','.github/CODEOWNERS');self.git('commit','-qm','Unsafe declaration');bad=self.git('rev-parse','HEAD')
        with self.assertRaisesRegex(o.OwnershipError,'not_regular_tracked_file'):o.inspect_codeowners(*self.args(self.r1),bad,now=112)

if __name__=='__main__':unittest.main()
