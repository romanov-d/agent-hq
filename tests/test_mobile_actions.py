"""Local signed task grants with real policy, workspace, review engine, Git and SQLite."""
import copy
import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from unittest.mock import patch
import test_collab
import test_mobile_pairing as pairing
import test_mobile_http as ht

from agenthq import core, mission, mobile_actions as act, mobile_pairing as m, private_access as auth, review_queue
from agenthq.mobile_http_assets import DEVICE, OWNER


class Retry(unittest.TestCase):
    setUp=pairing.MobilePairing.setUp
    job=pairing.MobilePairing.job
    code=pairing.MobilePairing.code
    pair=pairing.MobilePairing.pair
    login=pairing.MobilePairing.login
    device=pairing.MobilePairing.device

    def task(self):
        with closing(core.connect(str(self.db))) as c:
            t=mission.add_task(c,self.mid,'private','private task body')
            claim=mission.claim_next(c,self.mid,'fixture',task_id=t['id'])
            return mission.finish_attempt(c,t['id'],claim['lease_token'],'interrupted')['id']

    def issue(self,dev,t):
        args=(self.access,self.owner,self.csrf,self.pid,dev['device_id'],'requeue',t)
        return act.grant(*args,act.inspect(*args),self.key,confirm=True)

    def consume(self,dev,env,pid=None):
        return act.consume(self.access,pid or self.pid,dev['device_id'],dev['mobile_session'],env,self.key,confirm=True)

    def test_scoped_immutable_requeue_concurrent_exact_once(self):
        dev=self.device();t=self.task();env=self.issue(dev,t)
        with ThreadPoolExecutor(max_workers=4) as pool:
            receipts=list(pool.map(lambda _:self.consume(dev,env),range(4)))
        self.assertEqual(sum(not r['replayed'] for r in receipts),1)
        with closing(core.connect(str(self.db))) as c:
            self.assertEqual(mission.get_task(c,t)['status'],'queued')
            self.assertEqual(c.execute("SELECT count(*) FROM mission_events WHERE task_id=? AND kind='requeued'",(t,)).fetchone()[0],1)

    def test_stale_scope_expiry_owner_and_revoke_fail_closed(self):
        t=self.task();d=self.device();e=self.issue(d,t)
        with self.assertRaises(pairing.DENIAL):self.consume(self.device(),e)
        with self.assertRaises(pairing.DENIAL):self.consume(d,e,self.two['id'])
        with self.assertRaises(pairing.DENIAL):act.grant(self.access,self.owner,'bad',self.pid,d['device_id'],'requeue',t,e['body']['target'],self.key,confirm=True)
        altered=copy.deepcopy(e);altered['body']['target']['action']='approve'
        with self.assertRaises(pairing.DENIAL):self.consume(d,altered)
        with closing(core.connect(str(self.db))) as c,c:c.execute("UPDATE mission_tasks SET max_attempts=max_attempts+1 WHERE id=?",(t,))
        with self.assertRaises(pairing.DENIAL):self.consume(d,e)
        e=self.issue(d,t);self.clock.advance(70)
        with self.assertRaises(pairing.DENIAL):self.consume(d,e)
        e=self.issue(d,t);m.revoke_device(self.access,self.owner,self.csrf,self.pid,d['device_id'],allow_revoke=True)
        with self.assertRaises(pairing.DENIAL):self.consume(d,e)
        d=self.device();e=self.issue(d,t);self.access.logout(self.owner,self.csrf)
        with self.assertRaises(pairing.DENIAL):self.consume(d,e)
        with closing(core.connect(str(self.db))) as c:self.assertEqual(mission.get_task(c,t)['status'],'interrupted')

    def test_action_and_receipt_rollback_together(self):
        t=self.task();d=self.device();e=self.issue(d,t)
        with patch.object(m,'_event',side_effect=RuntimeError('fixture')):
            with self.assertRaises(RuntimeError):self.consume(d,e)
        with closing(core.connect(str(self.db))) as c:self.assertEqual(mission.get_task(c,t)['status'],'interrupted')
        self.assertFalse(self.consume(d,e)['replayed'])


class Approve(unittest.TestCase):
    setUp=test_collab.Review.setUp
    git=test_collab.Review.git
    prepare=test_collab.Review.prepare
    verify=test_collab.Review.verify
    init=test_collab.Review.init
    decide=test_collab.Review.decide

    def test_verified_proof_and_independent_review_required(self):
        self.init();db=self.root/'db'
        for p in (db,self.root/'db-shm',self.root/'db-wal'):
            if p.exists():p.chmod(0o600)
        cred=self.root/'cred'
        a=auth.Access.provision(self.root/'auth',db,[self.pid],cred);o,csrf,_=a.login(json.loads(cred.read_text())['credential'])
        paired=m.redeem_pairing(a,m.create_pairing(a,o,csrf,self.pid,allow_pair=True)['qr_payload'])
        d=paired['device_id'];s=m.login_device(a,self.pid,d,paired['device_credential'])['mobile_session'];key=os.urandom(32)
        args=(a,o,csrf,self.pid,d,'approve',self.tid)
        with self.assertRaises(pairing.DENIAL):act.inspect(*args)
        self.decide('reviewer','independent')
        snapshot=act.inspect(*args);e=act.grant(*args,snapshot,key,confirm=True)
        self.assertEqual(e['body']['target']['head'],self.sha)
        result=act.consume(a,self.pid,d,s,e,key,confirm=True)
        self.assertEqual(result['state'],'accepted');self.assertFalse(result['replayed'])
        self.assertTrue(act.consume(a,self.pid,d,s,e,key,confirm=True)['replayed'])
        self.assertEqual(review_queue.acceptance(self.conn,self.aid),'accepted')

    setUpClass=classmethod(ht.MobileHTTP.setUpClass.__func__)
    start=ht.MobileHTTP.start
    request=ht.MobileHTTP.request
    owner=ht.MobileHTTP.owner
    pair=ht.MobileHTTP.pair
    redeem=ht.MobileHTTP.redeem

    def test_approve_and_requeue_from_loopback_to_native_receipts(self):
        self.init();self.decide('reviewer','independent')
        retry=mission.add_task(self.conn,self.mid,'retry fixture')
        claim=mission.claim_next(self.conn,self.mid,'fixture',task_id=retry['id'])
        mission.finish_attempt(self.conn,retry['id'],claim['lease_token'],'interrupted')
        db=self.root/'db'
        for p in (db,self.root/'db-shm',self.root/'db-wal'):
            if p.exists():p.chmod(0o600)
        self.one=self.pid;self.server=None;cred=self.root/'credential'
        self.access=auth.Access.provision(self.root/'owner-policy',db,[self.pid],cred)
        self.credential=json.loads(cred.read_text())['credential']
        self.start(allow_actions=True);owner,csrf=self.owner();device=self.redeem(self.pair(owner,csrf))
        def ask(path,data):
            status,out,_=self.request('POST',OWNER+path,cookie=owner,csrf=csrf,value=data)
            self.assertEqual(status,200);return out
        options=ask('action-options',dict(project_id=self.pid));did=options['devices'][0]
        for action,subject,state in [('approve',self.tid,'accepted'),('requeue',retry['id'],'queued')]:
            self.assertIn(dict(action=action,subject=subject),options['items'])
            args=dict(project_id=self.pid,device=did,action=action,subject=subject)
            reviewed=ask('action-review',args)
            envelope=ask('action-grant',dict(args,reviewed=reviewed,confirm=True))
            body=dict(envelope=envelope,confirm=True)
            for replay in (False,True):
                status,r,_=self.request('POST',DEVICE+'action-consume',cookie=device,value=body)
                self.assertEqual((status,r['state'],r['replayed']),(200,state,replay))
        self.assertEqual(review_queue.acceptance(self.conn,self.aid),'accepted')
        self.assertEqual(mission.get_task(self.conn,retry['id'])['status'],'queued')


    def _all_actions_browser(self,engine):
        """Ordinary owner/device clicks for each existing scoped action, actual native receipts."""
        import base64, hashlib, subprocess
        from pathlib import Path
        from agenthq import durable_jobs
        self.init();self.decide('reviewer','independent')
        retry=mission.add_task(self.conn,self.mid,'retry fixture')
        claim=mission.claim_next(self.conn,self.mid,'fixture',task_id=retry['id'])
        mission.finish_attempt(self.conn,retry['id'],claim['lease_token'],'interrupted')
        queued=mission.add_task(self.conn,self.mid,'queued cancellation fixture')
        spec=durable_jobs.build_spec(self.conn,self.pid,self.token,self.mid,queued['id'])
        job=durable_jobs.submit(self.conn,spec,durable_jobs.spec_digest(spec),'mobile-all-actions-fixture',scope_token=self.token,allow_submit=True)
        db=self.root/'db'
        for p in (db,self.root/'db-shm',self.root/'db-wal'):
            if p.exists():p.chmod(0o600)
        self.one=self.pid;self.server=None;cred=self.root/'credential'
        self.access=auth.Access.provision(self.root/'owner-policy',db,[self.pid],cred)
        self.credential=json.loads(cred.read_text())['credential']
        self.start(allow_actions=True)
        public=subprocess.check_output(['openssl','x509','-in',str(self.cert),'-pubkey','-noout'],timeout=10)
        der=subprocess.check_output(['openssl','pkey','-pubin','-outform','DER'],input=public,timeout=10)
        pin=base64.b64encode(hashlib.sha256(der).digest()).decode('ascii')
        f={'origin':self.origin,'pin':pin,'credential':self.credential,'pid':self.pid,'engine':engine,
           'targets':[{'action':'approve','subject':self.tid,'state':'accepted'},
                      {'action':'requeue','subject':retry['id'],'state':'queued'},
                      {'action':'cancel','subject':job['id'],'state':'cancelled'}],
           'output':os.environ.get('AGENTHQ_MOBILE_ACTIONS_SCREENS')}
        p=subprocess.run(['node',str(Path(__file__).with_name('mobile_all_actions_browser.cjs'))],
                         input=json.dumps(f),text=True,capture_output=True,timeout=80)
        self.assertEqual(p.returncode,0,p.stderr);self.assertNotIn(self.credential,p.stdout+p.stderr)
        self.assertIn('ALL_ACTIONS_PASS',p.stdout)
        # Reopen the ordinary native ledger independently after actual browser confirmation.
        with closing(core.connect(str(db))) as c:
            self.assertEqual(review_queue.acceptance(c,self.aid),'accepted')
            self.assertEqual(mission.get_task(c,retry['id'])['status'],'queued')
            self.assertEqual(durable_jobs.get_job(c,self.pid,self.token,job['id'])['state'],'cancelled')
            # Cancellation targets a durable job. Approval and retry target tasks.
            cancellations=c.execute("SELECT device_id FROM mobile_action_grants WHERE state='consumed' AND receipt_json IS NOT NULL").fetchall()
            self.assertEqual(len(cancellations),1)
            grants=c.execute("SELECT action,task,device FROM mobile_task_grants WHERE state='consumed' AND receipt IS NOT NULL").fetchall()
            self.assertCountEqual([tuple(row) for row in grants],[
                ('approve',self.tid,cancellations[0][0]),('requeue',retry['id'],cancellations[0][0])])
            self.assertEqual(c.execute("SELECT count(*) FROM mission_events WHERE task_id=? AND kind='requeued'",(retry['id'],)).fetchone()[0],1)
            self.assertEqual(mission.get_task(c,self.tid)['status'],'verified')
        print('ALL_ACTIONS_PASS '+engine+' 390×844 mobile; accepted/queued/cancelled native persisted, 3 consumed grants, 0 providers')

    @unittest.skipUnless(os.environ.get('AGENTHQ_TEST_MOBILE_UI'),'explicit actual local TLS action browser')
    def test_mobile_all_actions_chromium(self):self._all_actions_browser('chromium')

    @unittest.skipUnless(os.environ.get('AGENTHQ_TEST_MOBILE_UI'),'explicit actual local TLS action browser')
    def test_mobile_all_actions_webkit(self):self._all_actions_browser('webkit')


class Wire(unittest.TestCase):
    setUpClass=classmethod(ht.MobileHTTP.setUpClass.__func__)
    setUp=ht.MobileHTTP.setUp
    start=ht.MobileHTTP.start
    request=ht.MobileHTTP.request
    owner=ht.MobileHTTP.owner
    pair=ht.MobileHTTP.pair
    redeem=ht.MobileHTTP.redeem

    @unittest.skipUnless(os.environ.get('AGENTHQ_TEST_MOBILE_UI'),'explicit Playwright TLS action test')
    def test_real_browser_owner_review_device_confirm(self):
        ht.MobileHTTP.run_browser(self,actions=True)

    def test_opt_out_has_no_action_routes(self):
        self.start()
        self.assertEqual(self.request('GET',DEVICE+'review-ui')[0],404)
        self.assertEqual(self.request('POST',DEVICE+'action-consume',value={})[0],404)
        self.assertFalse(self.request('GET',DEVICE+'action-mode')[1]['enabled'])

    def test_tls_paired_exact_action_roundtrip(self):
        self.start(allow_actions=True);owner,csrf=self.owner();dev=self.redeem(self.pair(owner,csrf))
        ask=lambda path,value:self.request('POST',OWNER+path,cookie=owner,csrf=csrf,value=value)
        opts=ask('action-options',{'project_id':self.one})[1]
        req=dict(project_id=self.one,device=opts['devices'][0],subject=self.job,action='cancel')
        v=ask('action-review',req)[1];code,env,_=ask('action-grant',dict(req,reviewed=v,confirm=True))
        self.assertEqual(code,200)
        send=lambda cookie,confirm:self.request('POST',DEVICE+'action-consume',cookie=cookie,value=dict(envelope=env,confirm=confirm))
        self.assertEqual(send(owner,True)[0],401);self.assertEqual(send(dev,False)[0],403)
        code,r,headers=send(dev,True)
        self.assertEqual((code,r['state'],r['replayed']),(200,'cancelled',False))
        self.assertEqual(headers['Cache-Control'],'no-store');self.assertTrue(send(dev,True)[1]['replayed'])
