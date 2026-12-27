"""Actual SQLite organization roles, published rules, Git and signed-plan tests."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from agenthq import core,proof,project_picker,registry,rule_library as lib,rule_resolver as r,runtime_manifest as m,selfhost_backup,team_access as t

N=1819200000


def policy(*,allow_caps=None,deny_caps=(),allow_actions=None,deny_actions=(),seconds=None,output=None,actions=None,cost=None):
    return {'allow_capabilities':allow_caps,'deny_capabilities':list(deny_caps),
            'allow_actions':allow_actions,'deny_actions':list(deny_actions),
            'limits':{'timeout_seconds':seconds,'max_output_bytes':output,'max_actions':actions,'max_provider_cost_usd_micros':cost}}


class ResolverTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.root=Path(tmp.name).resolve()
        self.db=str(self.root/'resolver.db');self.conn=core.connect(self.db);self.addCleanup(self.conn.close)
        self.admin=t.bootstrap(self.conn,'alpha',owner_authorized=True,now=N);self.other_admin=t.bootstrap(self.conn,'beta',owner_authorized=True,now=N)
        self.repo,self.p,self.sha=self.repo_fixture('alpha-one',self.admin)
        self.other_repo,self.other_p,self.other_sha=self.repo_fixture('beta-one',self.other_admin)
        self.alt_repo,self.alt_p,self.alt_sha=self.repo_fixture('alpha-two',self.admin)
        self.op=self.member(self.admin,self.p,'operator')
        self.viewer=self.member(self.admin,self.p,'viewer')
        self.authority=m.LocalAuthority(b'F'*32)

    def git(self,path,*args):
        return subprocess.check_output(proof._git_argv('-c','user.name=Fixture','-c','user.email=fixture@example.invalid','-c','commit.gpgsign=false',*args),
                                       cwd=str(path),env=proof._env(str(self.root)),stderr=subprocess.DEVNULL,timeout=10).decode().strip()

    def repo_fixture(self,name,admin):
        repo=self.root/name;repo.mkdir();self.git(repo,'init','-q');(repo/'README.md').write_text('# test\n')
        self.git(repo,'add','.');self.git(repo,'commit','-qm','fixture')
        p=project_picker.import_root(self.conn,str(repo));scope=(p['id'],p['scope_token'])
        t.register_project(self.conn,admin['credential'],admin['org_id'],*scope,owner_authorized=True,now=N)
        t.change_project_role(self.conn,admin['credential'],admin['org_id'],*scope,admin['member_id'],'admin',now=N)
        return repo,scope,self.git(repo,'rev-parse','HEAD')

    def member(self,admin,p,role):
        invite=t.invite(self.conn,admin['credential'],admin['org_id'],role,
                        project_grants=[{'project_id':p[0],'scope_token':p[1],'role':role}],now=N)
        return t.activate(self.conn,admin['org_id'],invite['invitation'],now=N)

    def plan(self,p=None,sha=None,timeout=30,provider=False,with_proof=False):
        p=p or self.p;sha=sha or self.sha
        actions=[dict(kind='git-status',cwd='.',path=None,argv=['git','status','--short'])]
        if with_proof:actions.append(dict(kind='proof',cwd='.',path=None,argv=['git','diff','--check']))
        if provider:actions=[dict(kind='codex-start',cwd='.',path=None,argv=['codex','exec','--sandbox','workspace-write','--ephemeral','--json','-'])]
        return m.build_plan(self.conn,project_id=p[0],scope_token=p[1],commit_sha=sha,spec_digest='1'*64,snapshot_manifest_digest='2'*64,
                           worker_id='fixture-worker',worker_key_id='3'*64,runtime_id='fixture-runtime',toolchain_id='4'*64,
                           actions=actions,capabilities=sorted({m._CAPABILITIES[a['kind']] for a in actions}),
                           limits=dict(timeout_seconds=timeout,max_output_bytes=65536,max_actions=len(actions)))

    def config(self,layer,policy_value,expected=None,*,user=None,team=None,p=None):
        user=user or self.admin
        return r.configure_policy(self.conn,user['credential'],user['org_id'],layer,policy_value,expected,team_id=team,
                                  project_id=p[0] if p else None,scope_token=p[1] if p else None,allow_change=True,now=N)

    def add_team(self,team='builders',active=True,expected=None):
        return r.set_team_member(self.conn,self.admin['credential'],'alpha',team,self.op['member_id'],active,expected,allow_change=True,now=N)

    def preview(self,plan=None,user=None,p=None):
        user=user or self.op;p=p or self.p
        return r.preview_binding(self.conn,user['credential'],user['org_id'],*p,plan or self.plan(),now=N)

    def issue(self,plan=None,preview=None,ttl=300,user=None):
        plan=plan or self.plan();user=user or self.op;preview=preview or self.preview(plan,user)
        b=r.approve_binding(self.conn,user['credential'],user['org_id'],*self.p,plan,preview['review_digest'],allow_approve=True,ttl_seconds=ttl,now=N)
        env=m.approve(self.conn,plan,m.plan_digest(plan),authority=self.authority,actor=user['member_id'],allow_approve=True,now=N)
        return b,env

    def consume(self,plan,b,env,*,now=N,commit=True,user=None):
        user=user or self.op;self.conn.execute('BEGIN IMMEDIATE')
        try:
            result=r.consume_binding_in_transaction(self.conn,user['credential'],'alpha',*self.p,plan,b['binding_id'],env,authority=self.authority,now=now)
            if commit:self.conn.commit()
            else:self.conn.rollback()
            return result
        except BaseException:self.conn.rollback();raise

    def revalidate(self,plan,b,env):
        self.conn.execute('BEGIN IMMEDIATE')
        try:return r.revalidate_binding_in_transaction(self.conn,self.op['credential'],'alpha',*self.p,plan,b['binding_id'],env,authority=self.authority,now=N)
        finally:self.conn.rollback()

    def profile(self,id_,pins):
        draft=lib.create_draft(self.conn,*self.p,id_,'profile','1.0.0','MIT',{'PROFILE.json':json.dumps({'schema':lib.PROFILE_SCHEMA,'rules':pins})},allow_create=True)
        review=lib.preview_publish(self.conn,*self.p,draft['draft_id'],draft['revision'])
        return {k:v for k,v in lib.publish(self.conn,*self.p,draft['draft_id'],draft['revision'],review['review_digest'],allow_publish=True).items()
                if k in ('id','version','manifest_digest')}

    def assign(self,layer,pin,expected=None,*,user=None,team=None):
        user=user or self.admin
        return r.assign_profile(self.conn,user['credential'],'alpha',*self.p,layer,pin,expected,team_id=team,allow_change=True,now=N)

    def test_intersection_deny_min_user_cannot_relax_and_money_unknown(self):
        original=self.preview();self.assertTrue(original['eligible']);self.assertFalse(original['execution_authorized'])
        self.assertIsNone(self.conn.execute('SELECT value FROM meta WHERE key=?',(r.MARKER,)).fetchone())
        org=self.config('org',policy(allow_caps=['snapshot.read','proof.run'],seconds=60,output=90000))
        self.add_team();self.config('team',policy(deny_actions=['proof'],seconds=20),team='builders')
        self.config('project',policy(allow_actions=['git-status','proof'],actions=1),p=self.p)
        personal=self.config('user',policy(allow_caps=['snapshot.read','proof.run','provider.codex'],seconds=3600),user=self.op,p=self.p)
        view=self.preview(self.plan(timeout=30,with_proof=True))
        self.assertFalse(view['eligible']);self.assertEqual(view['effective']['limits']['timeout_seconds'],20)
        self.assertEqual(view['effective']['allow_actions'],['git-status'])
        self.assertTrue({'action_denied','hard_limit_exceeded'}<={v['kind'] for v in view['denials']})
        self.assertTrue(self.preview(self.plan(timeout=20))['eligible'])
        self.assertNotEqual(view['review_digest'],original['review_digest'])
        with self.assertRaises((ValueError,TypeError)):self.config('org',policy(),org['revision'],user=self.op)
        with self.assertRaises(ValueError):self.config('team',policy(),team='builders',user=self.op)
        with self.assertRaises(ValueError):self.config('user',policy(),None,user=self.op,p=self.p)
        self.config('org',policy(cost=100),org['revision'])
        provider=self.preview(self.plan(provider=True))
        self.assertIn('provider_cost_binding_unavailable',{e['kind'] for e in provider['denials']})
        self.assertNotIn(self.op['credential'],json.dumps(provider));self.assertNotIn(self.p[1],json.dumps(provider))
        self.assertIsNotNone(personal['revision'])

    def test_team_membership_no_project_grant_scope_reject_before_git(self):
        self.add_team()
        with self.assertRaises(ValueError):self.preview(user=self.viewer)
        with self.assertRaises(ValueError):self.preview(self.plan(self.alt_p,self.alt_sha),p=self.alt_p)
        with self.assertRaises(ValueError):self.preview(self.plan(self.other_p,self.other_sha),p=self.other_p)
        foreign=self.plan(self.other_p,self.other_sha)
        with patch.object(m,'_current_plan',side_effect=AssertionError('foreign Git touched')):
            with self.assertRaisesRegex(r.ResolverError,'manifest project changed'):self.preview(foreign)
        with self.assertRaises(ValueError):
            r.set_team_member(self.conn,self.admin['credential'],'alpha','builders',self.other_admin['member_id'],True,None,allow_change=True,now=N)
        with self.assertRaises(ValueError):
            r.configure_policy(self.conn,self.op['credential'],'alpha','project',policy(),None,project_id=self.p[0],scope_token=self.p[1],allow_change=True,now=N)

    def test_guidance_exact_pin_conflict_archive_and_no_text_execution(self):
        bundled=registry.catalog()['skill:spec-first']
        bp={'source':'bundled','ref':'skill:spec-first','version':bundled['version'],'digest':bundled['sha256']}
        first=self.profile('local/org-profile',[bp]);self.assign('org',first)
        # Exact two local immutable versions of one rule, conflicting guidance.
        pins=[]
        for version in ('1.0.0','2.0.0'):
            d=lib.create_draft(self.conn,*self.p,'local/inert-rule','rule',version,'MIT',{'RULE.md':'Do not execute any commands.\n'},allow_create=True)
            v=lib.preview_publish(self.conn,*self.p,d['draft_id'],d['revision'])
            pub=lib.publish(self.conn,*self.p,d['draft_id'],d['revision'],v['review_digest'],allow_publish=True)
            pins.append({'source':'library','ref':pub['id'],'version':pub['version'],'digest':pub['manifest_digest']})
        p1=self.profile('local/project-guide',[pins[0]]);p2=self.profile('local/user-guide',[pins[1]])
        self.assign('project',p1);user_assign=self.assign('user',p2,user=self.op)
        conflict=self.preview();self.assertFalse(conflict['eligible'])
        self.assertEqual(conflict['conflicts'][0]['kind'],'incompatible_guidance_versions')
        self.assign('user',None,user_assign['revision'],user=self.op)
        good=self.preview();self.assertTrue(good['eligible']);self.assertEqual(len(good['guidance']),2)
        self.assertNotIn('Do not execute',json.dumps(good));self.assertFalse(good['activation_performed'])
        b,env=self.issue(preview=good)
        lib.archive_version(self.conn,*self.p,pins[0]['ref'],pins[0]['version'],pins[0]['digest'],allow_archive=True)
        self.assertFalse(self.preview()['eligible'])
        with self.assertRaises(ValueError):self.consume(self.plan(),b,env)
        self.assertEqual(m.status(self.conn,env['nonce'],now=N)['state'],'issued')

    def test_bundled_pin_disable_stale_review(self):
        item=registry.catalog()['skill:spec-first']
        bp={'source':'bundled','ref':'skill:spec-first','version':item['version'],'digest':item['sha256']}
        first=self.profile('local/org-profile',[bp]);self.assign('org',first)
        plan=self.plan();b,env=self.issue(plan)
        registry.change(self.conn,self.p[0],bp['ref'],'pin',bp['version'],bp['digest'],project_token=self.p[1])
        self.assertFalse(self.preview(plan)['eligible']) # pin is disabled until explicitly enabled
        with self.assertRaises(ValueError):self.consume(plan,b,env)
        registry.change(self.conn,self.p[0],bp['ref'],'enable',bp['version'],bp['digest'],project_token=self.p[1])
        self.assertTrue(self.preview(plan)['eligible'])
        with self.assertRaises(ValueError):self.consume(plan,b,env) # current revision is not the reviewed one
        b,env=self.issue(plan);self.consume(plan,b,env)
        registry.change(self.conn,self.p[0],bp['ref'],'disable',bp['version'],bp['digest'],project_token=self.p[1])
        with self.assertRaises(ValueError):self.revalidate(plan,b,env)

    def test_exact_signed_manifest_atomic_consume_replay_revoke(self):
        plan=self.plan();b,env=self.issue(plan)
        result=self.consume(plan,b,env,commit=False);self.assertEqual(result['state'],'consumed')
        self.assertEqual(m.status(self.conn,env['nonce'],now=N)['state'],'issued')
        self.assertEqual(self.consume(plan,b,env)['state'],'consumed')
        self.assertEqual(m.status(self.conn,env['nonce'],now=N)['state'],'consumed')
        self.assertFalse(self.revalidate(plan,b,env)['execution_attested'])
        with self.assertRaises(ValueError):self.consume(plan,b,env)
        r.revoke_binding(self.conn,self.admin['credential'],'alpha',*self.p,b['binding_id'],allow_revoke=True,now=N)
        with self.assertRaises(ValueError):self.revalidate(plan,b,env)
        self.assertEqual(m.status(self.conn,env['nonce'],now=N)['state'],'consumed') # not a process-stop claim

    def test_changed_plan_memberships_role_aba_expiry_and_head(self):
        plan=self.plan();b,env=self.issue(plan)
        with self.assertRaises(ValueError):self.consume(self.plan(timeout=31),b,env)
        team=self.add_team();self.add_team(active=False,expected=team['revision'])
        with self.assertRaises(ValueError):self.consume(plan,b,env) # removed team tombstone still changed review
        b,env=self.issue(plan)
        t.change_project_role(self.conn,self.admin['credential'],'alpha',*self.p,self.op['member_id'],None,now=N)
        t.change_project_role(self.conn,self.admin['credential'],'alpha',*self.p,self.op['member_id'],'operator',now=N)
        with self.assertRaises(ValueError):self.consume(plan,b,env)
        b,env=self.issue(plan,ttl=1)
        with self.assertRaises(ValueError):self.consume(plan,b,env,now=N+1)
        b,env=self.issue(plan)
        (self.repo/'README.md').write_text('changed HEAD\n');self.git(self.repo,'add','.');self.git(self.repo,'commit','-qm','changed HEAD')
        with self.assertRaises(ValueError):self.consume(plan,b,env)

    def test_concurrent_cas_and_atomic_consumption(self):
        initial=self.config('org',policy(seconds=60))
        barrier=threading.Barrier(2)
        def edit(seconds):
            with closing(core.connect(self.db)) as conn:
                barrier.wait(timeout=5)
                try:return r.configure_policy(conn,self.admin['credential'],'alpha','org',policy(seconds=seconds),initial['revision'],allow_change=True,now=N)
                except ValueError:return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            result=list(pool.map(edit,[50,55]))
        self.assertEqual(len([v for v in result if v]),1)
        plan=self.plan();b,env=self.issue(plan)
        barrier=threading.Barrier(2)
        def consume(i):
            with closing(core.connect(self.db)) as conn:
                barrier.wait(timeout=5);conn.execute('BEGIN IMMEDIATE')
                try:
                    result=r.consume_binding_in_transaction(conn,self.op['credential'],'alpha',*self.p,plan,b['binding_id'],env,authority=self.authority,now=N)
                    conn.commit();return result
                except ValueError:conn.rollback();return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            result=list(pool.map(consume,[1,2]))
        self.assertEqual(len([v for v in result if v]),1)

    def test_admin_read_cas_and_pre_spawn_policy_or_native_revocation(self):
        missing=r.inspect_layer(self.conn,self.admin['credential'],'alpha','team',team_id='builders',now=N)
        self.assertIsNone(missing['revision'])
        assigned=self.add_team()
        self.assertEqual(r.inspect_team_member(self.conn,self.admin['credential'],'alpha','builders',self.op['member_id'],now=N),assigned)
        hard=self.config('team',policy(seconds=60),team='builders')
        self.assertEqual(r.inspect_layer(self.conn,self.admin['credential'],'alpha','team',team_id='builders',now=N),hard)
        with self.assertRaises(ValueError):
            r.inspect_layer(self.conn,self.op['credential'],'alpha','team',team_id='builders',now=N)
        plan=self.plan();view=self.preview(plan)
        with self.assertRaises(ValueError):
            r.approve_binding(self.conn,self.op['credential'],'alpha',*self.p,plan,view['review_digest'],now=N)
        b,env=self.issue(plan)
        bad=deepcopy(env);bad['signature']='0'*64
        with self.assertRaises(ValueError):self.consume(plan,b,bad)
        self.assertEqual(m.status(self.conn,env['nonce'],now=N)['state'],'issued')
        self.assertEqual(self.consume(plan,b,env)['state'],'consumed')
        self.config('team',policy(seconds=10),hard['revision'],team='builders')
        with self.assertRaises(ValueError):self.revalidate(plan,b,env)
        fresh=r.inspect_layer(self.conn,self.admin['credential'],'alpha','team',team_id='builders',now=N)
        self.config('team',policy(seconds=60),fresh['revision'],team='builders')
        b,env=self.issue(plan);self.consume(plan,b,env)
        m.revoke(self.conn,env['nonce'],actor=self.op['member_id'],allow_manage=True,now=N)
        with self.assertRaises(ValueError):self.revalidate(plan,b,env)

    def test_invalid_inputs_and_restore_quarantine(self):
        for v in (dict(policy(),script='echo hello'),policy(allow_actions=['shell']),policy(seconds=True),policy(deny_caps=['provider.codex','provider.codex'])):
            with self.assertRaises(ValueError):self.config('org',v)
        original=self.config('org',policy(seconds=60));plan=self.plan();b,env=self.issue(plan)
        copied=self.root/'copy.db'
        with closing(core.connect(str(copied))) as conn:
            self.conn.backup(conn);conn.execute('BEGIN IMMEDIATE')
            self.assertEqual(r.quarantine_after_restore_in_transaction(conn),1);conn.commit()
            self.assertEqual(conn.execute('SELECT state FROM rule_resolver_bindings').fetchone()[0],'revoked')
            self.assertNotEqual(conn.execute('SELECT revision FROM rule_resolver_policies').fetchone()[0],original['revision'])
            self.assertEqual(json.loads(conn.execute('SELECT value_json FROM rule_resolver_policies').fetchone()[0]),policy(seconds=60))
        self.assertEqual(self.conn.execute('SELECT state FROM rule_resolver_bindings').fetchone()[0],'issued')
        self.assertEqual(self.conn.execute('SELECT revision FROM rule_resolver_policies').fetchone()[0],original['revision'])
        self.assertEqual(m.status(self.conn,env['nonce'],now=N)['state'],'issued')

    def test_full_backup_restore_rotates_cas_and_revokes_reviewed_rules(self):
        original=self.config('org',policy(seconds=60))
        plan=self.plan()
        binding,env=self.issue(plan)
        self.consume(plan,binding,env)
        untouched,_=self.issue(plan)
        bundle,dest=self.root/'archive',self.root/'restored'
        selfhost_backup.create_backup(Path(self.db),bundle)
        summary=selfhost_backup.restore_backup(bundle,dest)
        self.assertEqual(summary['quarantined_rule_bindings'],2)
        with closing(core.connect(summary['database'])) as copy:
            self.assertEqual([row[0] for row in copy.execute('SELECT state FROM rule_resolver_bindings')],['revoked','revoked'])
            rev,value=copy.execute('SELECT revision,value_json FROM rule_resolver_policies').fetchone()
            self.assertNotEqual(rev,original['revision'])
            self.assertEqual(json.loads(value),policy(seconds=60))
        self.assertEqual({row[0] for row in self.conn.execute('SELECT state FROM rule_resolver_bindings')},{'issued','consumed'})

    def test_incomplete_rule_schema_blocks_restore_before_publishing(self):
        self.config('org',policy(seconds=60))
        self.conn.execute("DELETE FROM meta WHERE key=?",(r.MARKER,))
        self.conn.commit()
        bundle,dest=self.root/'archive',self.root/'restored'
        selfhost_backup.create_backup(Path(self.db),bundle)
        with self.assertRaisesRegex(ValueError,"rule resolver schema"):
            selfhost_backup.restore_backup(bundle,dest)
        self.assertFalse(dest.exists())
