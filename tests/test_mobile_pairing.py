"""Private owner policy and synthetic device/action state; no PWA or network."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import copy
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest import mock

from agenthq import core,durable_jobs as q,mission,mobile_pairing as mobile,private_access as auth

DENIAL=(ValueError,auth.AccessError)


class Clock:
    def __init__(self):self.now=time.time()
    def __call__(self):return self.now
    def advance(self,seconds):self.now+=seconds


class MobilePairing(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve();self.root.chmod(0o700);self.db=self.root/'hq.sqlite'
        old=os.umask(0o077)
        try:
            with closing(core.connect(str(self.db))) as c:
                self.one=core.register(c,str(self.root/'one'),name='private-project-A')
                self.two=core.register(c,str(self.root/'two'),name='foreign-project-B')
                self.pid,self.scope=self.one['id'],self.one['scope_token']
                self.mid=mission.create_mission(c,self.pid,'private-title')['id'];mission.pin_base(c,self.mid,'a'*40)
                self.counter=0
                self.j=self.job(c)
                mid=mission.create_mission(c,self.two['id'],'foreign secret')['id'];mission.pin_base(c,mid,'b'*40)
                t=mission.add_task(c,mid,'private-foreign-task')['id'];sp=q.build_spec(c,self.two['id'],self.two['scope_token'],mid,t)
                self.foreign=q.submit(c,sp,q.spec_digest(sp),'foreign',scope_token=self.two['scope_token'],allow_submit=True)
        finally:os.umask(old)
        self.db.chmod(0o600)
        self.clock=Clock()
        self.access=auth.Access.provision(self.root/'owner.sqlite',self.db,[self.pid],self.root/'owner-credential',clock=self.clock)
        self.owner_credential=json.loads((self.root/'owner-credential').read_text())['credential']
        self.owner,self.csrf,_=self.access.login(self.owner_credential)
        self.key=b'synthetic-mobile-signing-key-not-a-real-credential-000000'

    def job(self,c=None):
        if c is None:
            with closing(core.connect(str(self.db))) as conn:return self.job(conn)
        self.counter+=1
        t=mission.add_task(c,self.mid,'private-task',body='private-prompt-fixture')['id']
        sp=q.build_spec(c,self.pid,self.scope,self.mid,t)
        return q.submit(c,sp,q.spec_digest(sp),'job-%d'%self.counter,scope_token=self.scope,allow_submit=True)

    def code(self,**kw):return mobile.create_pairing(self.access,self.owner,self.csrf,self.pid,allow_pair=True,**kw)
    def pair(self,**kw):return mobile.redeem_pairing(self.access,self.code(**kw)['qr_payload'])
    def login(self,device,**kw):return mobile.login_device(self.access,self.pid,device['device_id'],device['device_credential'],**kw)
    def device(self):return self.login(self.pair())
    def status(self,dev):return mobile.read_status(self.access,self.pid,dev['device_id'],dev['mobile_session'])
    def grant(self,dev,j=None,**kw):
        j=j or self.j
        return mobile.grant_cancel(self.access,self.owner,self.csrf,self.pid,dev['device_id'],j['id'],
              j['reviewed_digest'],j['generation'],j['state'],self.key,allow_grant=True,**kw)
    def consume(self,dev,envelope):return mobile.consume_cancel(self.access,self.pid,dev['device_id'],dev['mobile_session'],envelope,self.key)
    def get(self,j=None):
        with closing(core.connect(str(self.db))) as c:return q.get_job(c,self.pid,self.scope,(j or self.j)['id'])
    def revoke(self,dev):return mobile.revoke_device(self.access,self.owner,self.csrf,self.pid,dev['device_id'],allow_revoke=True)

    def test_owner_auth_csrf_and_single_use_pairing(self):
        with self.assertRaises(DENIAL):mobile.create_pairing(self.access,self.owner,self.csrf,self.pid)
        with self.assertRaises(DENIAL):mobile.create_pairing(self.access,'x'*43,self.csrf,self.pid,allow_pair=True)
        with self.assertRaises(DENIAL):mobile.create_pairing(self.access,self.owner,'x'*43,self.pid,allow_pair=True)
        with self.assertRaises(DENIAL):mobile.create_pairing(self.access,self.owner,self.csrf,self.two['id'],allow_pair=True)
        old=self.code();new=self.code()
        with self.assertRaises(DENIAL):mobile.redeem_pairing(self.access,old['qr_payload'])
        raw=new['qr_payload'];self.assertEqual(set(raw),{'schema','kind','code'})
        self.assertNotIn(self.owner,json.dumps(new));self.assertNotIn(self.owner_credential,json.dumps(new));self.assertNotIn(self.csrf,json.dumps(new))
        dev=mobile.redeem_pairing(self.access,raw)
        with self.assertRaises(DENIAL):mobile.redeem_pairing(self.access,raw)
        session=self.login(dev)
        with self.assertRaises(DENIAL):self.login(dev)
        self.assertNotEqual(dev['device_credential'],session['device_credential'])
        with self.assertRaises(DENIAL):mobile.read_status(self.access,self.pid,dev['device_id'],self.owner)

    def test_concurrent_pairing_exactly_one_device(self):
        qr=self.code()['qr_payload'];barrier=threading.Barrier(6)
        def pair(_):
            barrier.wait(timeout=10)
            try:return mobile.redeem_pairing(self.access,qr)
            except DENIAL:return None
        with ThreadPoolExecutor(max_workers=6) as pool:dev,=[x for x in pool.map(pair,range(6)) if x]
        self.assertEqual(self.login(dev)['project_id'],self.pid)

    def test_expiry_rotation_and_private_read_projection(self):
        old=self.code(pair_ttl=2);self.clock.advance(3)
        with self.assertRaises(DENIAL):mobile.redeem_pairing(self.access,old['qr_payload'])
        dev=self.pair(device_ttl=60);s=self.login(dev,session_ttl=2)
        visible=self.status(s);self.assertEqual(visible['project_id'],self.pid)
        self.assertEqual([x['id'] for x in visible['jobs']],[self.j['id']])
        text=json.dumps(visible)
        for secret in ('private-project','private-title','private-task','private-prompt','foreign secret',self.scope,
                       dev['device_credential'],s['device_credential'],s['mobile_session'],self.owner,self.csrf,str(self.root)):
            self.assertNotIn(secret,text)
        self.clock.advance(3)
        with self.assertRaises(DENIAL):self.status(s)
        later=self.login(s,session_ttl=10)
        self.assertGreater(later['session_generation'],s['session_generation'])
        self.assertEqual(self.status(later)['project_id'],self.pid)
        with self.assertRaises(DENIAL):self.status(s)
        self.clock.advance(70)
        with self.assertRaises(DENIAL):self.login(later)

    def test_cross_project_cross_policy_and_rebind(self):
        dev=self.device()
        with self.assertRaises(DENIAL):mobile.read_status(self.access,self.two['id'],dev['device_id'],dev['mobile_session'])
        alternate=auth.Access.provision(self.root/'alternate-auth.sqlite',self.db,[self.pid],self.root/'alternate-credential',clock=self.clock)
        with self.assertRaises(DENIAL):mobile.read_status(alternate,self.pid,dev['device_id'],dev['mobile_session'])
        qr=self.code()['qr_payload']
        with self.assertRaises(DENIAL):mobile.redeem_pairing(alternate,qr)
        with closing(core.connect(str(self.db))) as c,c:
            c.execute('UPDATE projects SET path=? WHERE id=?',(str(self.root/'rebound'),self.pid))
        with self.assertRaises(DENIAL):self.status(dev)
        with self.assertRaises(DENIAL):mobile.redeem_pairing(self.access,qr)

    def test_actual_native_cancel_atomic_and_offline_replay(self):
        dev=self.device();env=self.grant(dev)
        self.assertEqual(self.get()['state'],'queued')
        result=self.consume(dev,env);self.assertEqual(result['state'],'cancelled');self.assertFalse(result['replayed'])
        replay=self.consume(dev,env);self.assertTrue(replay['replayed'])
        self.assertEqual({k:v for k,v in result.items() if k!='replayed'},{k:v for k,v in replay.items() if k!='replayed'})
        with closing(core.connect(str(self.db))) as c:
            events=q.events(c,self.pid,self.scope,self.j['id'])
            self.assertEqual(sum(e['kind']=='cancelled_before_effect' for e in events),1)
            self.assertEqual(c.execute("SELECT count(*) FROM mobile_events WHERE kind='cancel_consumed'").fetchone()[0],1)
            text=' '.join(str(tuple(row)) for t in ('mobile_pair_codes','mobile_devices','mobile_sessions','mobile_action_grants','mobile_events') for row in c.execute('SELECT * FROM '+t))
            for private in (self.owner,self.csrf,dev['mobile_session'],dev['device_credential'],env['body']['nonce'],self.key.decode()):self.assertNotIn(private,text)
        self.clock.advance(121)
        with self.assertRaises(DENIAL):self.consume(dev,env)
        self.assertEqual(self.get()['state'],'cancelled')

    def test_concurrent_same_intent_only_one_native_mutation(self):
        dev=self.device();env=self.grant(dev);barrier=threading.Barrier(6)
        def consume(_):barrier.wait(timeout=10);return self.consume(dev,env)
        with ThreadPoolExecutor(max_workers=6) as pool:results=list(pool.map(consume,range(6)))
        self.assertEqual(sum(not r['replayed'] for r in results),1)
        self.assertTrue(all(r['state']=='cancelled' for r in results))
        with closing(core.connect(str(self.db))) as c:
            self.assertEqual(sum(e['kind']=='cancelled_before_effect' for e in q.events(c,self.pid,self.scope,self.j['id'])),1)

    def test_bad_signature_unknown_grant_stale_job_and_other_device(self):
        dev=self.device();env=self.grant(dev)
        bad=copy.deepcopy(env);bad['body']['job_id']=self.foreign['id']
        with self.assertRaises(DENIAL):self.consume(dev,bad)
        bad['signature']=mobile._signature(bad['body'],self.key)
        with self.assertRaises(DENIAL):self.consume(dev,bad)
        bad=copy.deepcopy(env);bad['body']['action']='requeue';bad['signature']=mobile._signature(bad['body'],self.key)
        with self.assertRaises(DENIAL):self.consume(dev,bad)
        other=self.device()
        with self.assertRaises(DENIAL):self.consume(other,env)
        with closing(core.connect(str(self.db))) as c:
            claimed=q.claim(c,self.pid,self.scope,'worker',job_id=self.j['id'],allow_claim=True)
        with self.assertRaises(DENIAL):self.consume(dev,env)
        self.assertEqual(self.get()['state'],'leased')
        env2=self.grant(dev,claimed);self.assertEqual(self.consume(dev,env2)['state'],'cancelled')

    def test_no_owner_permission_and_session_revoke_denies_signed_action(self):
        dev=self.device()
        with self.assertRaises(DENIAL):mobile.grant_cancel(self.access,self.owner,self.csrf,self.pid,dev['device_id'],self.j['id'],
             self.j['reviewed_digest'],self.j['generation'],self.j['state'],self.key)
        with self.assertRaises(DENIAL):mobile.grant_cancel(self.access,self.owner,'x'*43,self.pid,dev['device_id'],self.j['id'],
             self.j['reviewed_digest'],self.j['generation'],self.j['state'],self.key,allow_grant=True)
        env=self.grant(dev);qr=self.code()['qr_payload'];self.access.revoke()
        with self.assertRaises(DENIAL):self.consume(dev,env)
        with self.assertRaises(DENIAL):mobile.redeem_pairing(self.access,qr)
        # Device read credential independent of browser login; explicit device revoke separate.
        self.assertEqual(self.status(dev)['project_id'],self.pid)
        self.assertEqual(self.get()['state'],'queued')

    def test_atomic_callback_failure_rolls_back_native_and_grant(self):
        dev=self.device();env=self.grant(dev);real=q.request_cancel_in_transaction
        def fail(*args,**kw):
            real(*args,**kw);raise RuntimeError('fixture rollback after native cancel')
        with mock.patch.object(q,'request_cancel_in_transaction',side_effect=fail):
            with self.assertRaises(RuntimeError):self.consume(dev,env)
        self.assertEqual(self.get()['state'],'queued')
        self.assertEqual(self.consume(dev,env)['state'],'cancelled')

    def test_running_cancel_is_mailbox_not_stop(self):
        dev=self.device()
        with closing(core.connect(str(self.db))) as c:
            cl=q.claim(c,self.pid,self.scope,'worker',job_id=self.j['id'],allow_claim=True)
            args=(cl['id'],self.pid,self.scope,cl['reviewed_digest'],cl['worker_id'],cl['generation'],cl['lease_token'])
            def bind(conn,a):q.dispatch_and_bind_in_transaction(conn,*args,a['attempt_id'],allow_execute=True)
            a=mission.claim_next(c,self.mid,'worker',task_id=self.j['task_id'],expected_previous_attempt=None,claim_hook=bind)
        j=self.get();env=self.grant(dev,j);result=self.consume(dev,env)
        self.assertEqual(result['state'],'dispatched');self.assertIsNotNone(result['cancel_requested_at'])
        with closing(core.connect(str(self.db))) as c:
            self.assertEqual(mission.get_task(c,self.j['task_id'])['status'],'running')
            self.assertTrue(q.heartbeat(c,*args)['cancel_requested'])

    def test_revoke_first_and_grant_expiry(self):
        dev=self.device();env=self.grant(dev,ttl=2);self.clock.advance(3)
        with self.assertRaises(DENIAL):self.consume(dev,env)
        env=self.grant(dev);self.revoke(dev)
        with self.assertRaises(DENIAL):self.consume(dev,env)
        with self.assertRaises(DENIAL):self.status(dev)
        with self.assertRaises(DENIAL):self.login(dev)
        self.assertEqual(self.get()['state'],'queued')

    def test_consume_revoke_race_linearized(self):
        dev=self.device();env=self.grant(dev);entered=threading.Event();release=threading.Event();revoking=threading.Event()
        real=q.request_cancel_in_transaction
        def wait(*args,**kwargs):
            entered.set();self.assertTrue(release.wait(5));return real(*args,**kwargs)
        def revoke():revoking.set();return self.revoke(dev)
        with mock.patch.object(q,'request_cancel_in_transaction',side_effect=wait),ThreadPoolExecutor(max_workers=2) as pool:
            a=pool.submit(self.consume,dev,env);self.assertTrue(entered.wait(5))
            b=pool.submit(revoke);self.assertTrue(revoking.wait(5));time.sleep(.05);self.assertFalse(b.done())
            release.set();self.assertEqual(a.result(timeout=5)['state'],'cancelled');self.assertTrue(b.result(timeout=5)['revoked'])
        with self.assertRaises(DENIAL):self.consume(dev,env)
        self.assertEqual(self.get()['state'],'cancelled')

    def test_device_rotation_revokes_signed_grant_and_restore_fences(self):
        dev=self.device();env=self.grant(dev);new=self.login(dev)
        with self.assertRaises(DENIAL):self.consume(new,env)
        self.assertEqual(self.get()['state'],'queued')
        env2=self.grant(new)
        with closing(core.connect(str(self.db))) as c,mission._write(c):
            self.assertEqual(mobile.quarantine_after_restore_in_transaction(c),1)
        with self.assertRaises(DENIAL):self.consume(new,env2)
        with self.assertRaises(DENIAL):self.status(new)
        self.assertEqual(self.get()['state'],'queued')

    def test_revoke_all_cancels_pending_qr_and_all_project_devices(self):
        first=self.device();second=self.device();qr=self.code()['qr_payload'];env=self.grant(first)
        self.assertEqual(mobile.revoke_all(self.access,self.owner,self.csrf,self.pid,allow_revoke=True),2)
        for dev in (first,second):
            with self.assertRaises(DENIAL):self.status(dev)
        with self.assertRaises(DENIAL):mobile.redeem_pairing(self.access,qr)
        with self.assertRaises(DENIAL):self.consume(first,env)
        self.assertEqual(self.get()['state'],'queued')

    def test_clock_rollback_fences_mobile_session(self):
        dev=self.device();self.clock.advance(10);self.status(dev)
        self.clock.advance(-20)
        with self.assertRaises(DENIAL):self.status(dev)


if __name__=='__main__':unittest.main()
