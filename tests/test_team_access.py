"""Synthetic local authentication/RBAC tests. No real account, keys or network."""
from concurrent.futures import ThreadPoolExecutor
import os
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from agenthq import audit_ledger, core, mission, team_access as t


class TeamTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path=os.path.join(self.temp.name,'team.db')
        self.db=core.connect(self.path)
        self.addCleanup(self.db.close)
        self.orgs=('org-a','org-b')
        self.admins={org:t.bootstrap(self.db,org,owner_authorized=True,now=100) for org in self.orgs}
        self.projects={org:[self.project(org+'-one',1),self.project(org+'-two',2)] for org in self.orgs}
        for org in self.orgs:
            for p in self.projects[org]:
                t.register_project(self.db,self.admins[org]['credential'],org,*p,owner_authorized=True,now=101)

    def project(self,name,count=0):
        pid=self.db.execute('INSERT INTO projects(slug,name) VALUES(?,?)',(name,'private-'+name)).lastrowid
        token=self.db.execute('SELECT scope_token FROM projects WHERE id=?',(pid,)).fetchone()[0]
        for i in range(count):
            self.db.execute('INSERT INTO tasks(project_id,title) VALUES(?,?)',(pid,'private-task-'+str(i)))
        self.db.commit()
        return pid,token

    def credential(self,org):
        return self.admins[org]['credential']

    def grant(self,org,p,member,role,now=110):
        return t.change_project_role(self.db,self.credential(org),org,*p,member,role,now=now)

    def member(self,org,role,p=None,project_role=None,now=102):
        grants=[] if p is None else [{'project_id':p[0],'scope_token':p[1],'role':project_role or role}]
        invite=t.invite(self.db,self.credential(org),org,role,project_grants=grants,now=now)
        user=t.activate(self.db,org,invite['invitation'],now=now+1)
        return user,invite

    def auth(self,user,org,permission,p=None,now=110,subject_id=None):
        return t.authorize(self.db,user['credential'],org,permission,
                           project_id=p[0] if p else None,scope_token=p[1] if p else None,subject_id=subject_id,now=now)

    def scope(self,org,p=None):
        return {'org_id':org,'project_id':p[0] if p else None,'scope_token':p[1] if p else None}

    def test_owner_bootstrap_admin_no_implicit_project_access(self):
        with self.assertRaisesRegex(t.AccessDenied,'owner bootstrap'):
            t.bootstrap(self.db,'new-org',now=100)
        with self.assertRaisesRegex(t.AccessDenied,'already exists'):
            t.bootstrap(self.db,'org-a',owner_authorized=True,now=100)
        a=self.admins['org-a']
        p=self.projects['org-a'][0]
        self.assertEqual(self.auth(a,'org-a','projects.grant')['role'],'admin')
        with self.assertRaisesRegex(t.AccessDenied,'permission denied'):
            self.auth(a,'org-a','project.read',p)
        self.grant('org-a',p,a['member_id'],'admin')
        self.assertEqual(self.auth(a,'org-a','project.configure',p)['role'],'admin')
        with self.assertRaises(t.AccessDenied):
            self.auth(a,'org-a','project.read',self.projects['org-a'][1])
        with self.assertRaises(t.AccessDenied):
            self.auth(a,'org-b','org.read')
        self.assertEqual(t.org_counts(self.db,a['credential'],'org-a',now=110)['registered_projects'],2)

    def test_two_orgs_two_projects_four_roles_complete_matrix(self):
        # Pin the public contract independently. Deriving the expected role
        # matrix from the code under test also approves accidental policy drift.
        read={'project.read','project.counts'}
        review={'review.read','review.decide'}
        operations={'mission.write','job.enqueue','job.dispatch','job.cancel','review.submit','provider.observe','provider.apply_issue'}
        admin={'project.configure','policy.configure','budget.configure','audit.read'}
        allowed={'viewer':read,'reviewer':read|review,'operator':read|operations,
                 'admin':read|review|operations|admin}
        project_actions=read|review|operations|admin
        admin_org={'org.counts','org.audit.read','members.manage','projects.register','projects.grant'}
        org_actions={'org.read'}|admin_org
        self.assertEqual(t.ROLES,set(allowed))
        self.assertEqual(t.PROJECT_ACTIONS,project_actions)
        self.assertEqual(set(t.ORG_PERMISSIONS),org_actions)
        cases=0
        for org in self.orgs:
            other='org-b' if org=='org-a' else 'org-a'
            for index,p in enumerate(self.projects[org]):
                author,_=self.member(org,'operator',p)
                subject=10+index
                t.submit_review(self.db,author['credential'],org,*p,subject,now=106)
                for role in sorted(allowed):
                    user,_=self.member(org,role,p)
                    valid=self.auth(user,org,'project.read',p)
                    self.assertEqual(valid['actor_id'],user['member_id'])
                    self.assertEqual(valid['role'],role)
                    for action in sorted(project_actions):
                        with self.subTest(org=org,project=index,role=role,action=action):
                            subject_id=subject if action=='review.decide' else None
                            if action in allowed[role]:
                                self.assertEqual(self.auth(user,org,action,p,subject_id=subject_id)['permission'],action)
                            else:
                                with self.assertRaises(t.AccessDenied):
                                    self.auth(user,org,action,p,subject_id=subject_id)
                            cases+=1
                    for action in sorted(org_actions):
                        with self.subTest(org=org,role=role,action=action):
                            if action=='org.read' or role=='admin':
                                self.assertEqual(self.auth(user,org,action)['permission'],action)
                            else:
                                with self.assertRaises(t.AccessDenied):
                                    self.auth(user,org,action)
                            cases+=1
                    with self.assertRaises(t.AccessDenied):
                        self.auth(user,org,'project.read',self.projects[org][1-index])
                    for foreign in self.projects[other]:
                        with self.assertRaises(t.AccessDenied):
                            self.auth(user,org,'project.read',foreign)
                        with self.assertRaises(t.AccessDenied):
                            self.auth(user,other,'project.read',foreign)
                    counts=t.project_counts(self.db,user['credential'],org,*p,now=110)
                    self.assertIsNone(counts['counts']['board_tasks'])
                    self.assertEqual(counts['coverage']['board_scope'],'unavailable_legacy_registration_not_attested')
                    self.assertNotIn('private-',str(counts))
                    self.assertNotIn(p[1],str(counts))
                    # No cache/principal dictionary or caller-supplied role can authenticate.
                    with self.assertRaises(t.AccessDenied):
                        t.authorize(self.db,valid,org,'project.read',project_id=p[0],scope_token=p[1],now=110)
                    if role!='admin':
                        with self.assertRaises(t.AccessDenied):
                            self.auth(user,org,'members.manage')
                        with self.assertRaises(t.AccessDenied):
                            t.org_counts(self.db,user['credential'],org,now=110)
        self.assertEqual(cases,2*2*4*(len(project_actions)+len(org_actions)))

    def test_missing_expired_revoked_credentials_and_invite_mismatch(self):
        org,p='org-a',self.projects['org-a'][0]
        for invalid in (None,'','hqa_'+'A'*43,{'role':'admin'},self.admins['org-b']['credential']):
            with self.assertRaises(t.AccessDenied):
                t.authorize(self.db,invalid,org,'project.read',project_id=p[0],scope_token=p[1],now=110)
        inv=t.invite(self.db,self.credential(org),org,'viewer',now=102,ttl_seconds=2)
        with self.assertRaises(t.AccessDenied):
            t.authorize(self.db,inv['invitation'],org,'org.read',now=103)
        with self.assertRaises(t.AccessDenied):
            t.activate(self.db,'org-b',inv['invitation'],now=103)
        with self.assertRaises(t.AccessDenied):
            t.activate(self.db,org,inv['invitation'],now=104)
        user=t.activate(self.db,org,inv['invitation'],ttl_seconds=2,now=103)
        with self.assertRaises(t.AccessDenied):
            t.activate(self.db,org,inv['invitation'],now=103)
        self.auth(user,org,'org.read',now=104)
        with self.assertRaises(t.AccessDenied):
            self.auth(user,org,'org.read',now=105)
        with self.assertRaises(t.AccessDenied):
            self.auth(user,org,'org.read',now=102)
        invited=t.invite(self.db,self.credential(org),org,'viewer',now=110)
        t.revoke_member(self.db,self.credential(org),org,invited['member_id'],now=111)
        with self.assertRaises(t.AccessDenied):
            t.activate(self.db,org,invited['invitation'],now=112)

    def test_live_grant_change_org_role_independent_and_revocation(self):
        org,p='org-a',self.projects['org-a'][0]
        user,_=self.member(org,'viewer',p,'operator')
        self.auth(user,org,'job.enqueue',p)
        with self.assertRaises(t.AccessDenied):
            self.auth(user,org,'projects.grant')
        self.grant(org,p,user['member_id'],'viewer')
        with self.assertRaises(t.AccessDenied):
            self.auth(user,org,'job.enqueue',p,now=111)
        self.auth(user,org,'project.read',p,now=111)
        self.grant(org,p,user['member_id'],None,now=112)
        with self.assertRaises(t.AccessDenied):
            self.auth(user,org,'project.read',p,now=113)
        self.grant(org,p,user['member_id'],'admin',now=114)
        self.auth(user,org,'project.configure',p,now=115)
        with self.assertRaises(t.AccessDenied):
            self.auth(user,org,'projects.grant',now=115)
        t.change_org_role(self.db,self.credential(org),org,user['member_id'],'admin',now=116)
        self.auth(user,org,'projects.grant',now=117)
        t.change_org_role(self.db,self.credential(org),org,user['member_id'],'viewer',now=118)
        with self.assertRaises(t.AccessDenied):
            self.auth(user,org,'projects.grant',now=119)
        # Explicit project admin grant is separate from org administration.
        self.auth(user,org,'project.configure',p,now=119)
        t.revoke_member(self.db,self.credential(org),org,user['member_id'],now=120)
        with self.assertRaises(t.AccessDenied):
            self.auth(user,org,'project.read',p,now=121)
        with self.assertRaises(t.AccessDenied):
            self.auth(user,org,'org.read',now=121)
        self.assertFalse(t.revoke_member(self.db,self.credential(org),org,user['member_id'],now=122)['changed'])

    def test_cross_org_member_grants_and_project_adoption_denied(self):
        org,p='org-a',self.projects['org-a'][0]
        outsider,_=self.member('org-b','admin',self.projects['org-b'][0])
        for action in (lambda:t.change_org_role(self.db,self.credential(org),org,outsider['member_id'],'admin',now=110),
                       lambda:t.revoke_member(self.db,self.credential(org),org,outsider['member_id'],now=110),
                       lambda:self.grant(org,p,outsider['member_id'],'viewer'),
                       lambda:t.register_project(self.db,self.credential('org-b'),'org-b',*p,owner_authorized=True,now=110),
                       lambda:t.invite(self.db,self.credential(org),org,'viewer',project_grants=[{'project_id':self.projects['org-b'][0][0],
                           'scope_token':self.projects['org-b'][0][1],'role':'viewer'}],now=110)):
            with self.assertRaises(t.AccessDenied):
                action()
        fresh=self.project('unregistered')
        with self.assertRaisesRegex(t.AccessDenied,'owner project admission'):
            t.register_project(self.db,self.credential(org),org,*fresh,now=110)
        user,_=self.member(org,'operator',p)
        with self.assertRaises(t.AccessDenied):
            t.register_project(self.db,user['credential'],org,*fresh,owner_authorized=True,now=110)
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute("UPDATE team_access_project_ids SET org_id='org-b' WHERE project_id=?",(p[0],))
        self.db.rollback()

    def test_recycled_project_id_and_stale_invitation_fail_closed(self):
        org,p='org-a',self.projects['org-a'][0]
        user,_=self.member(org,'viewer',p)
        inv=t.invite(self.db,self.credential(org),org,'viewer',project_grants=[{'project_id':p[0],'scope_token':p[1],'role':'viewer'}],now=110)
        self.db.execute('DELETE FROM tasks WHERE project_id=?',(p[0],))
        self.db.execute('DELETE FROM projects WHERE id=?',(p[0],))
        self.db.execute("INSERT INTO projects(id,slug,name) VALUES(?,'replacement','Replacement')",(p[0],))
        new=(p[0],self.db.execute('SELECT scope_token FROM projects WHERE id=?',(p[0],)).fetchone()[0])
        self.db.commit()
        with self.assertRaises(t.AccessDenied):
            self.auth(user,org,'project.read',p,now=111)
        with self.assertRaises(t.AccessDenied):
            self.auth(user,org,'project.read',new,now=111)
        with self.assertRaisesRegex(t.AccessDenied,'project access denied'):
            t.register_project(self.db,self.credential('org-b'),'org-b',*new,owner_authorized=True,now=111)
        with self.assertRaisesRegex(t.AccessDenied,'replaced project'):
            t.activate(self.db,org,inv['invitation'],now=111)
        t.register_project(self.db,self.credential(org),org,*new,owner_authorized=True,now=112)
        with self.assertRaises(t.AccessDenied):
            self.auth(user,org,'project.read',new,now=113)
        self.grant(org,new,user['member_id'],'viewer',now=114)
        self.auth(user,org,'project.read',new,now=115)
        self.assertTrue(audit_ledger.verify(self.db,self.scope(org,p))['valid'])
        self.assertTrue(audit_ledger.verify(self.db,self.scope(org,new))['valid'])

    def test_counts_never_include_legacy_or_previous_registration_history(self):
        org,p='org-a',self.projects['org-a'][0]
        user,_=self.member(org,'viewer',p)
        mid=mission.create_mission(self.db,p[0],'Prior exact mission')['id']
        task=mission.add_task(self.db,mid,'Prior exact task')['id']
        mission.claim_next(self.db,mid,'fixture-worker',task_id=task)
        legacy=self.db.execute('INSERT INTO missions(project_id,title,created_at) VALUES(?,?,?)',(p[0],'Unbound mission',100)).lastrowid
        self.db.commit();mission.add_task(self.db,legacy,'Unbound task')
        counts=t.project_counts(self.db,user['credential'],org,*p,now=110)
        self.assertEqual(counts['counts'],{'board_tasks':None,'missions':1,'mission_tasks':1,'attempts':1,
                                          'review_subjects':0,'review_decisions':0})
        self.db.execute('UPDATE projects SET path=? WHERE id=?',('/synthetic/rebound',p[0]));self.db.commit()
        new=(p[0],self.db.execute('SELECT scope_token FROM projects WHERE id=?',(p[0],)).fetchone()[0])
        self.assertNotEqual(p[1],new[1])
        t.register_project(self.db,self.credential(org),org,*new,owner_authorized=True,now=111)
        fresh,_=self.member(org,'viewer',new,now=112)
        for scope in (p,new):
            with self.assertRaises(t.AccessDenied):t.project_counts(self.db,user['credential'],org,*scope,now=114)
        current=t.project_counts(self.db,fresh['credential'],org,*new,now=114)
        self.assertEqual(current['counts'],{'board_tasks':None,'missions':0,'mission_tasks':0,'attempts':0,
                                          'review_subjects':0,'review_decisions':0})
        now_mid=mission.create_mission(self.db,p[0],'New independently bound mission')['id']
        mission.add_task(self.db,now_mid,'New task')
        current=t.project_counts(self.db,fresh['credential'],org,*new,now=115)
        self.assertEqual(current['counts'],{'board_tasks':None,'missions':1,'mission_tasks':1,'attempts':0,
                                          'review_subjects':0,'review_decisions':0})
        self.assertEqual(current['coverage']['mission_scope'],'exact_creation_registration_only')

    def test_independent_review_actor_not_caller_claim_and_exact_scope(self):
        org,p='org-a',self.projects['org-a'][0]
        actor,_=self.member(org,'operator',p)
        reviewer,_=self.member(org,'reviewer',p)
        viewer,_=self.member(org,'viewer',p)
        for invalid in (actor['credential'],p[1],'/tmp/file'):
            with self.assertRaises(t.AccessDenied):
                t.submit_review(self.db,actor['credential'],org,*p,invalid,now=110)
        self.assertTrue(t.submit_review(self.db,actor['credential'],org,*p,1,now=110)['changed'])
        self.assertFalse(t.submit_review(self.db,actor['credential'],org,*p,1,now=111)['changed'])
        with self.assertRaises(t.AccessDenied):
            t.submit_review(self.db,reviewer['credential'],org,*p,2,now=111)
        # Even if the submitter is promoted to project admin, he cannot review himself.
        self.grant(org,p,actor['member_id'],'admin',now=112)
        with self.assertRaisesRegex(t.AccessDenied,'independent review'):
            t.decide_review(self.db,actor['credential'],org,*p,1,'accepted',now=113)
        with self.assertRaises(t.AccessDenied):
            t.decide_review(self.db,viewer['credential'],org,*p,1,'accepted',now=113)
        with self.assertRaisesRegex(t.AccessDenied,'independent review'):
            self.auth(reviewer,org,'review.decide',p,now=113,subject_id=2)
        self.assertTrue(t.decide_review(self.db,reviewer['credential'],org,*p,1,'accepted',now=114)['changed'])
        self.assertFalse(t.decide_review(self.db,reviewer['credential'],org,*p,1,'accepted',now=115)['changed'])
        with self.assertRaisesRegex(t.AccessDenied,'already recorded'):
            t.decide_review(self.db,reviewer['credential'],org,*p,1,'changes',now=115)
        self.assertEqual(t.project_counts(self.db,viewer['credential'],org,*p,now=115)['counts']['review_decisions'],1)
        page=audit_ledger.export_page(self.db,self.scope(org,p))
        decision=[r['event'] for r in page['events'] if r['event']['action']=='review.decide']
        self.assertEqual(len(decision),1)
        self.assertEqual(decision[0]['actor_id'],reviewer['member_id'])
        self.assertEqual(decision[0]['actor_role'],'reviewer')

    def test_last_admin_guard_and_session_rotation(self):
        org='org-a'
        admin=self.admins[org]
        with self.assertRaisesRegex(t.AccessDenied,'last active'):
            t.change_org_role(self.db,admin['credential'],org,admin['member_id'],'viewer',now=110)
        with self.assertRaisesRegex(t.AccessDenied,'last active'):
            t.revoke_member(self.db,admin['credential'],org,admin['member_id'],now=110)
        new=t.rotate_access(self.db,admin['credential'],org,now=111,ttl_seconds=10)
        with self.assertRaises(t.AccessDenied):
            self.auth(admin,org,'org.read',now=112)
        self.auth(new,org,'members.manage',now=112)
        t.revoke_access(self.db,new['credential'],org,now=113)
        with self.assertRaises(t.AccessDenied):
            self.auth(new,org,'org.read',now=114)

    def test_mutation_and_audit_atomic_rollback_and_history(self):
        org,p='org-a',self.projects['org-a'][0]
        user,_=self.member(org,'viewer',p)
        initial=audit_ledger.anchor(self.db,self.scope(org,p))
        self.db.execute('BEGIN IMMEDIATE')
        t.change_project_role_in_transaction(self.db,self.credential(org),org,*p,user['member_id'],'operator',now=110)
        self.assertEqual(t.authorize_in_transaction(self.db,user['credential'],org,'job.enqueue',project_id=p[0],scope_token=p[1],now=110)['role'],'operator')
        self.db.rollback()
        self.assertEqual(audit_ledger.anchor(self.db,self.scope(org,p)),initial)
        with self.assertRaises(t.AccessDenied):
            self.auth(user,org,'job.enqueue',p,now=111)
        # Force audit append failure; no role or typed history may persist.
        count=self.db.execute('SELECT COUNT(*) FROM team_access_role_history').fetchone()[0]
        with patch.object(audit_ledger,'append_in_transaction',side_effect=ValueError('fixture audit failure')):
            with self.assertRaisesRegex(ValueError,'fixture audit'):
                self.grant(org,p,user['member_id'],'operator',now=112)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM team_access_role_history').fetchone()[0],count)
        with self.assertRaises(t.AccessDenied):
            self.auth(user,org,'job.enqueue',p,now=113)
        self.grant(org,p,user['member_id'],'operator',now=114)
        row=self.db.execute('SELECT * FROM team_access_role_history WHERE member_id=? AND new_role=?',(user['member_id'],'operator')).fetchone()
        self.assertEqual((row['previous_role'],row['new_role']),('viewer','operator'))
        pages=audit_ledger.export_page(self.db,self.scope(org,p))['events']
        record=[r['event'] for r in pages if r['event']['event_id']==row['event_id']][0]
        self.assertEqual(record['target_id'],user['member_id'])
        self.assertEqual(record['actor_id'],self.admins[org]['member_id'])
        self.assertEqual(record['action'],'membership.update')
        self.grant(org,p,self.admins[org]['member_id'],'admin',now=115)
        anchor=audit_ledger.anchor(self.db,self.scope(org,p))
        self.assertTrue(t.verify_role_history(self.db,self.credential(org),org,project_id=p[0],scope_token=p[1],trusted_anchor=anchor,now=116)['valid'])
        self.assertTrue(t.verify_role_history(self.db,self.credential(org),org,now=116)['valid'])
        with self.assertRaises(t.AccessDenied):
            t.verify_role_history(self.db,user['credential'],org,project_id=p[0],scope_token=p[1],now=116)
        self.db.execute('DROP TRIGGER team_access_history_no_update')
        self.db.execute("UPDATE team_access_role_history SET new_role='admin' WHERE event_id=?",(row['event_id'],))
        self.db.commit()
        # Audit chain still intact, but exact role commitment flags tampering.
        self.assertTrue(audit_ledger.verify(self.db,self.scope(org,p),trusted_anchor=anchor)['valid'])
        with self.assertRaisesRegex(t.AccessDenied,'commitment mismatch'):
            t.verify_role_history(self.db,self.credential(org),org,project_id=p[0],scope_token=p[1],trusted_anchor=anchor,now=117)

    def test_invite_activation_race_one_credential_and_revocation_race(self):
        org='org-a'
        inv=t.invite(self.db,self.credential(org),org,'viewer',now=102)
        barrier=threading.Barrier(2)
        def activate():
            db=core.connect(self.path)
            try:
                barrier.wait(timeout=5)
                try:
                    return t.activate(db,org,inv['invitation'],now=103)
                except t.AccessDenied:
                    return None
            finally:
                db.close()
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures=[pool.submit(activate),pool.submit(activate)]
            users=[r for r in (f.result(timeout=10) for f in futures) if r]
        self.assertEqual(len(users),1)
        self.auth(users[0],org,'org.read',now=104)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM team_access_credentials WHERE member_id=?',(inv['member_id'],)).fetchone()[0],1)
        # Concurrent demotions of two active admins cannot leave zero admins.
        second,_=self.member(org,'admin',now=105)
        first=self.admins[org]
        barrier=threading.Barrier(2)
        def demote(user):
            db=core.connect(self.path)
            try:
                barrier.wait(timeout=5)
                try:
                    return t.change_org_role(db,user['credential'],org,user['member_id'],'viewer',now=110)['changed']
                except t.AccessDenied:
                    return False
            finally:
                db.close()
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures=[pool.submit(demote,first),pool.submit(demote,second)]
            self.assertCountEqual([f.result(timeout=10) for f in futures],[True,False])
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM team_access_members WHERE org_id=? AND org_role='admin' AND state='active'",(org,)).fetchone()[0],1)

    def test_restore_copy_quarantines_all_authorities_atomically_source_unchanged(self):
        org,p='org-a',self.projects['org-a'][0]
        user,used=self.member(org,'viewer',p)
        pending=t.invite(self.db,self.credential(org),org,'operator',now=110)
        expired=t.invite(self.db,self.credential(org),org,'viewer',ttl_seconds=1,now=110)
        source_anchor=audit_ledger.anchor(self.db,self.scope(org))
        source_proj_anchor=audit_ledger.anchor(self.db,self.scope(org,p))
        history=self.db.execute('SELECT COUNT(*) FROM team_access_role_history').fetchone()[0]
        grants=self.db.execute('SELECT COUNT(*) FROM team_access_grants').fetchone()[0]
        path=os.path.join(self.temp.name,'restored.db')
        copied=core.connect(path)
        self.addCleanup(copied.close)
        self.db.backup(copied)  # real SQLite snapshot, source remains open
        copied.execute('BEGIN IMMEDIATE')
        provisional=t.quarantine_after_restore_in_transaction(copied,now=120)
        self.assertEqual(provisional,{'present':True,'credentials_revoked':3,'invitations_revoked':2,'organizations_affected':2})
        with self.assertRaises(t.AccessDenied):
            t.authorize_in_transaction(copied,user['credential'],org,'project.read',project_id=p[0],scope_token=p[1],now=121)
        copied.rollback()
        self.assertEqual(t.authorize(copied,user['credential'],org,'project.read',project_id=p[0],scope_token=p[1],now=121)['role'],'viewer')
        self.assertEqual(audit_ledger.anchor(copied,self.scope(org)),source_anchor)
        copied.execute('BEGIN IMMEDIATE')
        self.assertEqual(t.quarantine_after_restore_in_transaction(copied,now=120),provisional)
        copied.commit()
        for credential,tenant in ((user['credential'],org),(self.credential(org),org),(self.credential('org-b'),'org-b')):
            with self.assertRaises(t.AccessDenied):
                t.authorize(copied,credential,tenant,'org.read',now=121)
        for invitation in (pending,expired,used):
            with self.assertRaises(t.AccessDenied):
                t.activate(copied,org,invitation['invitation'],now=121)
        self.assertEqual(copied.execute('SELECT COUNT(*) FROM team_access_role_history').fetchone()[0],history)
        self.assertEqual(copied.execute('SELECT COUNT(*) FROM team_access_grants').fetchone()[0],grants)
        self.assertEqual(copied.execute("SELECT COUNT(*) FROM team_access_members WHERE state='active'").fetchone()[0],3)
        self.assertEqual(copied.execute('SELECT consumed_at FROM team_access_invitations WHERE token_digest=?',(t._token_hash('invite',used['invitation']),)).fetchone()[0],103)
        self.assertEqual(copied.execute('SELECT revoked_at FROM team_access_invitations WHERE token_digest=?',(t._token_hash('invite',expired['invitation']),)).fetchone()[0],120)
        result=audit_ledger.verify(copied,self.scope(org),trusted_anchor=source_anchor)
        self.assertEqual(result['unanchored_suffix'],1)
        event=audit_ledger.export_page(copied,self.scope(org),after_seq=source_anchor['head_seq'])['events'][0]['event']
        self.assertEqual((event['actor_id'],event['actor_role'],event['action']),('restore-local-system','system','backup.restore'))
        self.assertEqual(audit_ledger.anchor(copied,self.scope(org,p)),source_proj_anchor)
        copied.execute('BEGIN IMMEDIATE')
        self.assertEqual(t.quarantine_after_restore_in_transaction(copied,now=121),{'present':True,'credentials_revoked':0,'invitations_revoked':0,'organizations_affected':0})
        copied.commit()
        self.assertEqual(audit_ledger.anchor(copied,self.scope(org)),result['anchor'])
        # Source authorization, unused invitation and source audit remain unchanged.
        self.auth(user,org,'project.read',p,now=121)
        self.assertEqual(audit_ledger.anchor(self.db,self.scope(org)),source_anchor)
        self.assertIsNone(self.db.execute('SELECT revoked_at FROM team_access_invitations WHERE token_digest=?',(t._token_hash('invite',pending['invitation']),)).fetchone()[0])

    def test_restore_absent_group_noop_partial_unknown_schema_denied(self):
        empty=core.connect(':memory:')
        self.addCleanup(empty.close)
        empty.execute('BEGIN IMMEDIATE')
        self.assertEqual(t.quarantine_after_restore_in_transaction(empty,now=120),{'present':False,'credentials_revoked':0,'invitations_revoked':0,'organizations_affected':0})
        empty.rollback()
        self.assertFalse(t._exists(empty))
        empty.execute('CREATE TABLE team_access_credentials(id INTEGER)')
        empty.commit()
        empty.execute('BEGIN IMMEDIATE')
        with self.assertRaisesRegex(t.AccessDenied,'partial restored team'):
            t.quarantine_after_restore_in_transaction(empty,now=120)
        empty.rollback()
        self.db.execute('CREATE TABLE team_access_unknown(id INTEGER)')
        self.db.commit()
        self.db.execute('BEGIN IMMEDIATE')
        with self.assertRaisesRegex(t.AccessDenied,'partial restored team'):
            t.quarantine_after_restore_in_transaction(self.db,now=120)
        self.db.rollback()
        self.db.execute('DROP TABLE team_access_unknown')
        self.db.execute('ALTER TABLE team_access_members ADD COLUMN future_schema TEXT')
        self.db.commit()
        self.db.execute('BEGIN IMMEDIATE')
        with self.assertRaisesRegex(t.AccessDenied,'unknown restored team access table columns'):
            t.quarantine_after_restore_in_transaction(self.db,now=120)
        self.db.rollback()
        self.auth(self.admins['org-a'],'org-a','org.read',now=121)

    def test_credentials_and_raw_scope_tokens_not_in_audit_or_team_storage(self):
        org,p='org-a',self.projects['org-a'][0]
        user,invite=self.member(org,'viewer',p)
        rows=[]
        for table in sorted(t._TABLES):
            rows.extend(str(tuple(r)) for r in self.db.execute('SELECT * FROM '+table))
        for scoped in (None,p):
            page=audit_ledger.export_page(self.db,self.scope(org,scoped))
            serialized=str(page)+'\n'+'\n'.join(rows)
            for raw in (user['credential'],invite['invitation'],self.credential(org),p[1]):
                self.assertNotIn(raw,serialized)
        self.assertTrue(audit_ledger.verify(self.db,self.scope(org,p))['valid'])
        self.assertTrue(audit_ledger.verify(self.db,self.scope(org))['valid'])
        self.assertEqual(len(t._token_hash('access',user['credential'])),64)


if __name__=='__main__':
    unittest.main()
