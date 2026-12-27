"""Synthetic, actual loopback receiver; no external network or user contacts."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from agenthq import core, durable_jobs as q, mission, notification_outbox as n, proof, runner


class Receiver:
    def __init__(self,key):
        self.key=key;self.requests=[];self.effects=set();self.lock=threading.Lock()
        self.arrived=threading.Event();self.release=threading.Event();self.mode='ack'
        self.release.set();outer=self
        class Handler(BaseHTTPRequestHandler):
            protocol_version='HTTP/1.1'
            def log_message(self,*args):pass
            def do_POST(self):
                body=self.rfile.read(int(self.headers['Content-Length']))
                key=self.headers['Idempotency-Key']
                sig=self.headers['X-AgentHQ-Signature']
                correct=(sig=='sha256='+hmac.new(outer.key,body,hashlib.sha256).hexdigest()
                         and self.path==n.PATH and json.loads(body)['delivery_id']==key)
                with outer.lock:
                    outer.requests.append((key,json.loads(body),correct))
                    if correct:outer.effects.add(key)
                outer.arrived.set();outer.release.wait(7)
                try:
                    self.send_response(302 if outer.mode=='redirect' else 200 if correct else 401)
                    if outer.mode=='redirect':self.send_header('Location','http://192.0.2.1/never-follow')
                    elif outer.mode=='oversize':self.send_header('X-Large','a'*9000)
                    elif outer.mode!='noack':self.send_header('X-AgentHQ-Delivery-ID',key)
                    self.send_header('Content-Length','0');self.end_headers()
                except OSError:pass
        self.httpd=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        self.thread=threading.Thread(target=self.httpd.serve_forever,kwargs={'poll_interval':.02},daemon=True);self.thread.start()
        self.endpoint='http://127.0.0.1:%d%s'%(self.httpd.server_port,n.PATH)
    def close(self):
        self.release.set();self.httpd.shutdown();self.httpd.server_close();self.thread.join(3)


class Notifications(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve();self.db=str(self.root/'hq.sqlite')
        self.conn=core.connect(self.db);self.addCleanup(self.conn.close)
        self.repo=self.root/'repo';self.repo.mkdir()
        self.git('init','-q');(self.repo/'sample').write_text('pass')
        (self.repo/'test_sample.py').write_text("import unittest\nfrom pathlib import Path\nclass Test(unittest.TestCase):\n def test_sample(self): self.assertEqual(Path('sample').read_text(),'pass')\n")
        self.git('add','.');self.git('-c','user.name=Fixture','-c','user.email=fixture@localhost','-c','commit.gpgSign=false','commit','-qm','fixture')
        self.sha=self.git('rev-parse','HEAD')
        p=core.register(self.conn,str(self.repo));self.pid,self.scope=p['id'],p['scope_token']
        self.mid=mission.create_mission(self.conn,self.pid,'private-title')['id'];mission.pin_base(self.conn,self.mid,self.sha)
        self.key=b'synthetic-test-key-0000000000000000000000';self.receiver=Receiver(self.key);self.addCleanup(self.receiver.close)
        self.counter=0

    def git(self,*args):return subprocess.check_output(['git','-C',str(self.repo),*args],env=runner._git_env(),text=True).strip()

    def register(self,enabled=True,**kw):
        opts=dict(receiver_idempotent=False,max_attempts=3,retry_base_seconds=1);opts.update(kw)
        endpoint=opts.pop('endpoint',self.receiver.endpoint)
        kinds=opts.pop('kinds',['job_cancelled','job_finished','proof_passed'])
        spec=n.build_spec(self.conn,self.pid,self.scope,endpoint,kinds,n.signing_key_digest(self.key),**opts)
        sub=n.register(self.conn,spec,n.spec_digest(spec),scope_token=self.scope,allow_register=True)
        return self.toggle(sub,True) if enabled else sub

    def toggle(self,s,enabled):
        return n.set_enabled(self.conn,self.pid,self.scope,s['id'],s['reviewed_digest'],s['generation'],enabled,allow_change=True)

    def job(self):
        self.counter+=1
        t=mission.add_task(self.conn,self.mid,'private-task',body='private-prompt-fixture',
              checks=[dict(argv=['python3','-m','unittest','discover','-p','test_sample.py'])])
        spec=q.build_spec(self.conn,self.pid,self.scope,self.mid,t['id']);d=q.spec_digest(spec)
        return q.submit(self.conn,spec,d,'submission-%d'%self.counter,scope_token=self.scope,allow_submit=True)

    def cancel_event(self):
        j=self.job();q.request_cancel(self.conn,j['id'],self.pid,self.scope,j['reviewed_digest'],0,allow_cancel=True)
        e=q.events(self.conn,self.pid,self.scope,j['id'])[0]
        self.assertEqual(e['kind'],'cancelled_before_effect');return j,e['id']

    def claim(self,s,**kw):return n.claim(self.conn,self.pid,self.scope,s['id'],s['reviewed_digest'],s['generation'],allow_claim=True,**kw)
    def args(self,s,d):return (self.pid,self.scope,s['id'],s['reviewed_digest'],s['generation'],d['id'],d['generation'],d['lease_token'])
    def send(self,s,d,**kw):return n.deliver_claim(self.conn,*self.args(s,d),self.key,allow_deliver=True,**kw)
    def list(self,s):return n.deliveries(self.conn,self.pid,self.scope,s['id'])

    def test_explicit_opt_in_skip_history_and_dedupe(self):
        s=self.register(enabled=False);self.assertFalse(s['enabled'])
        self.cancel_event();self.assertEqual(n.sync(self.conn,self.pid,self.scope),0)
        with self.assertRaises(ValueError):self.claim(s)
        s=self.toggle(s,True);self.assertEqual(n.sync(self.conn,self.pid,self.scope),0)
        _,event=self.cancel_event()
        with mission._write(self.conn):
            self.assertEqual(n.enqueue_in_transaction(self.conn,self.pid,self.scope,'job',event),1)
            self.assertEqual(n.enqueue_in_transaction(self.conn,self.pid,self.scope,'job',event),0)
        self.assertEqual(n.sync(self.conn,self.pid,self.scope),0)
        self.assertEqual(len(self.list(s)),1)
        self.assertEqual(self.receiver.requests,[])

    def test_atomic_enqueue_rollback(self):
        s=self.register();j=self.job()
        # Trusted source writer + outbox insertion in the SAME transaction.
        with self.assertRaises(RuntimeError):
            with mission._write(self.conn):
                self.conn.execute("UPDATE durable_jobs SET state='cancelled' WHERE id=?",(j['id'],))
                q._event(self.conn,j['id'],'cancelled_before_effect',time.time())
                eid=self.conn.execute('SELECT max(id) FROM durable_job_events').fetchone()[0]
                self.assertEqual(n.enqueue_in_transaction(self.conn,self.pid,self.scope,'job',eid),1)
                raise RuntimeError('synthetic rollback')
        self.assertEqual(q.get_job(self.conn,self.pid,self.scope,j['id'])['state'],'queued')
        self.assertEqual(self.list(s),[])
        self.assertEqual(n.sync(self.conn,self.pid,self.scope),0)

    def test_actual_loopback_hmac_and_safe_projection(self):
        s=self.register();self.cancel_event();self.assertEqual(n.sync(self.conn,self.pid,self.scope),1)
        d=self.claim(s)
        with self.assertRaises(ValueError):n.deliver_claim(self.conn,*self.args(s,d),b'x'*32,allow_deliver=True)
        self.assertEqual(self.receiver.requests,[])
        out=self.send(s,d);self.assertEqual(out['state'],'delivered');self.assertEqual(out['http_status'],200)
        key,body,valid=self.receiver.requests[0];self.assertTrue(valid);self.assertEqual(body['event_type'],'job_cancelled')
        self.assertEqual(body['delivery_id'],key)
        all_visible=json.dumps([s,out,body,n.events(self.conn,self.pid,self.scope,s['id'],d['id']),self.list(s)])
        for private in ('private-prompt-fixture','private-title','private-task',self.scope,self.key.decode(),d['lease_token'],str(self.repo)):
            self.assertNotIn(private,all_visible)
        self.assertIsNone(self.claim(s))
        with self.assertRaises(ValueError):self.send(s,d)
        self.assertEqual(len(self.receiver.requests),1)

    def test_cross_project_stale_generation_and_rebind(self):
        s=self.register();_,event=self.cancel_event();n.sync(self.conn,self.pid,self.scope);d=self.claim(s)
        other=core.register(self.conn,str(self.root/'foreign'))
        with mission._write(self.conn):
            with self.assertRaises(ValueError):n.enqueue_in_transaction(self.conn,other['id'],other['scope_token'],'job',event)
        with self.assertRaises(ValueError):n.deliveries(self.conn,other['id'],other['scope_token'],s['id'])
        with self.assertRaises(ValueError):n.claim(self.conn,self.pid,self.scope,s['id'],None,s['generation'],allow_claim=True)
        disabled=self.toggle(s,False)
        with self.assertRaises(ValueError):self.send(s,d)
        self.assertEqual(self.list(disabled)[0]['state'],'cancelled')
        reenabled=self.toggle(disabled,True)
        self.assertIsNone(self.claim(reenabled))
        with self.conn:self.conn.execute('UPDATE projects SET path=? WHERE id=?',(str(self.root/'rebound'),self.pid))
        with self.assertRaises(ValueError):n.subscriptions(self.conn,self.pid,self.scope)
        new=self.conn.execute('SELECT scope_token FROM projects WHERE id=?',(self.pid,)).fetchone()[0]
        self.assertEqual(n.subscriptions(self.conn,self.pid,new),[])

    def test_endpoint_rejects_nonfixture_destinations(self):
        bad=['https://127.0.0.1:8080'+n.PATH,'http://127.0.0.2:8080'+n.PATH,'http://localhost:8080'+n.PATH,
             'http://[::1]:8080'+n.PATH,'http://8.8.8.8:8080'+n.PATH,'http://127.0.0.1:80'+n.PATH,
             'http://127.0.0.1:65536'+n.PATH,'http://x@127.0.0.1:8080'+n.PATH,
             'http://127.0.0.1:8080/other','http://127.0.0.1:8080'+n.PATH+'?a=1',
             'http://127.0.0.1:8080'+n.PATH+'#x','http://127.0.0.1:8080/%61gent-hq-test-webhook']
        for endpoint in bad:
            with self.subTest(endpoint=endpoint):
                with self.assertRaises(ValueError):self.register(endpoint=endpoint)
        self.assertEqual(self.receiver.requests,[])

    def test_redirect_never_followed_and_ack_required(self):
        s=self.register();self.cancel_event();n.sync(self.conn,self.pid,self.scope)
        self.receiver.mode='redirect';d=self.claim(s);r=self.send(s,d)
        self.assertEqual((r['state'],r['http_status']),('uncertain',302))
        self.assertEqual(len(self.receiver.requests),1);self.assertIsNone(self.claim(s))
        self.cancel_event();n.sync(self.conn,self.pid,self.scope);self.receiver.mode='noack'
        r=self.send(s,self.claim(s));self.assertEqual((r['state'],r['http_status']),('uncertain',200))
        self.cancel_event();n.sync(self.conn,self.pid,self.scope);self.receiver.mode='oversize'
        r=self.send(s,self.claim(s));self.assertEqual(r['state'],'uncertain')
        self.assertEqual(len(self.receiver.requests),3)

    def test_actual_slow_receiver_absolute_deadline(self):
        s=self.register();self.cancel_event();n.sync(self.conn,self.pid,self.scope)
        self.receiver.release.clear()
        started=time.monotonic()
        try:r=self.send(s,self.claim(s),timeout=.2)
        finally:self.receiver.release.set()
        self.assertEqual(r['state'],'uncertain')
        self.assertLess(time.monotonic()-started,1.5)
        self.assertEqual(len(self.receiver.requests),1)
        self.assertIsNone(self.claim(s))

    def test_non_connection_retries_bounded(self):
        # Bind without listen; the chosen numeric port cannot be another service.
        with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as blocker:
            blocker.bind(('127.0.0.1',0));port=blocker.getsockname()[1]
            s=self.register(endpoint='http://127.0.0.1:%d%s'%(port,n.PATH),max_attempts=2)
            self.cancel_event();n.sync(self.conn,self.pid,self.scope)
            r=self.send(s,self.claim(s));self.assertEqual((r['state'],r['tries']),('queued',1))
            self.assertIsNone(self.claim(s));time.sleep(1.05)
            r=self.send(s,self.claim(s));self.assertEqual((r['state'],r['tries']),('exhausted',2))
            self.assertIsNone(self.claim(s))
        self.assertEqual(self.receiver.requests,[])

    def test_concurrent_claim_and_restore_quarantine(self):
        s=self.register();self.cancel_event();n.sync(self.conn,self.pid,self.scope)
        barrier=threading.Barrier(6)
        def claim(_):
            with closing(core.connect(self.db)) as c:
                barrier.wait(timeout=10);return n.claim(c,self.pid,self.scope,s['id'],s['reviewed_digest'],s['generation'],allow_claim=True)
        with ThreadPoolExecutor(max_workers=6) as pool:d,=[x for x in pool.map(claim,range(6)) if x]
        with mission._write(self.conn):self.assertEqual(n.quarantine_after_restore_in_transaction(self.conn),1)
        self.assertFalse(n.subscriptions(self.conn,self.pid,self.scope)[0]['enabled'])
        self.assertEqual(self.list(s)[0]['state'],'cancelled')
        with self.assertRaises(ValueError):self.send(s,d)
        self.assertEqual(self.receiver.requests,[])

    def test_precise_proof_event_actual_checker(self):
        s=self.register();j=self.job();cl=q.claim(self.conn,self.pid,self.scope,'fixture',job_id=j['id'],allow_claim=True)
        args=(j['id'],self.pid,self.scope,j['reviewed_digest'],cl['worker_id'],cl['generation'],cl['lease_token'])
        def bind(c,a):q.dispatch_and_bind_in_transaction(c,*args,a['attempt_id'],allow_execute=True)
        a=mission.claim_next(self.conn,self.mid,'fixture',task_id=j['task_id'],expected_previous_attempt=None,claim_hook=bind)
        name=runner._name(self.mid,j['task_id'],a['attempt_id']);tree=self.root/name
        self.git('worktree','add','-b','agent-hq/'+name,str(tree),self.sha)
        mission.checkpoint(self.conn,j['task_id'],a['lease_token'],self.sha,str(tree))
        mission.finish_attempt(self.conn,j['task_id'],a['lease_token'],'review');q.finish(self.conn,*args)
        proof.verify_task(self.conn,j['task_id'],allow_execute=True)
        self.assertEqual(n.sync(self.conn,self.pid,self.scope),2)
        results=[self.send(s,self.claim(s)),self.send(s,self.claim(s))]
        self.assertTrue(all(x['state']=='delivered' for x in results))
        self.assertEqual({x[1]['event_type'] for x in self.receiver.requests},{'proof_passed','job_finished'})
        self.assertEqual(n.sync(self.conn,self.pid,self.scope),0)

    def kill_sender(self,s):
        self.cancel_event();n.sync(self.conn,self.pid,self.scope)
        self.receiver.release.clear();self.receiver.arrived.clear()
        data=dict(db=self.db,pid=self.pid,scope=self.scope,sid=s['id'],digest=s['reviewed_digest'],sg=s['generation'],key=self.key.hex())
        script='''import json,sys
from agenthq import core,notification_outbox as n
x=json.loads(sys.argv[1]);c=core.connect(x['db'])
d=n.claim(c,x['pid'],x['scope'],x['sid'],x['digest'],x['sg'],allow_claim=True,lease_seconds=3)
n.deliver_claim(c,x['pid'],x['scope'],x['sid'],x['digest'],x['sg'],d['id'],d['generation'],d['lease_token'],bytes.fromhex(x['key']),allow_deliver=True,timeout=2)
'''
        env=dict(os.environ,PYTHONPATH=str(Path(__file__).resolve().parents[1]),PYTHONDONTWRITEBYTECODE='1')
        p=subprocess.Popen([sys.executable,'-c',script,json.dumps(data)],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
        try:
            self.assertTrue(self.receiver.arrived.wait(6),p.stderr.read().decode() if p.poll() is not None else 'fixture timeout')
            old=self.list(s)[0];self.assertEqual(old['state'],'sending')
        finally:
            if p.poll() is None:p.kill()
            p.wait(timeout=5);p.stderr.close();self.receiver.release.set()
        time.sleep(max(0,old['lease_expires_at']-time.time())+.1)
        with closing(core.connect(self.db)) as c:
            self.assertEqual(n.recover(c,self.pid,self.scope,s['id']),1)
            self.assertIsNone(n.claim(c,self.pid,self.scope,s['id'],s['reviewed_digest'],s['generation'],allow_claim=True))
        return self.list(s)[0]

    @unittest.skipUnless(os.name=='posix','actual killed sender')
    def test_crash_after_receive_non_idempotent_never_replay(self):
        s=self.register();d=self.kill_sender(s);self.assertEqual(d['state'],'uncertain')
        with self.assertRaises(ValueError):n.reconcile(self.conn,self.pid,self.scope,s['id'],s['reviewed_digest'],s['generation'],
              d['id'],d['generation'],'retry_idempotent','a'*64,allow_reconcile=True)
        r=n.reconcile(self.conn,self.pid,self.scope,s['id'],s['reviewed_digest'],s['generation'],d['id'],d['generation'],
                      'operator_confirmed','a'*64,allow_reconcile=True)
        self.assertEqual(r['state'],'operator_confirmed');self.assertEqual(len(self.receiver.requests),1)
        self.assertIsNone(self.claim(s))

    @unittest.skipUnless(os.name=='posix','actual killed sender')
    def test_idempotent_explicit_retry_same_key_one_effect(self):
        s=self.register(receiver_idempotent=True);d=self.kill_sender(s)
        with self.assertRaises(ValueError):n.reconcile(self.conn,self.pid,self.scope,s['id'],s['reviewed_digest'],s['generation'],
              d['id'],d['generation'],'retry_idempotent','b'*64)
        n.reconcile(self.conn,self.pid,self.scope,s['id'],s['reviewed_digest'],s['generation'],d['id'],d['generation'],
                    'retry_idempotent','b'*64,allow_reconcile=True)
        self.assertIsNone(self.claim(s));time.sleep(1.05)
        r=self.send(s,self.claim(s));self.assertEqual((r['state'],r['tries']),('delivered',2))
        self.assertEqual(len(self.receiver.requests),2)
        self.assertEqual(len(self.receiver.effects),1)
        self.assertEqual(self.receiver.requests[0][0],self.receiver.requests[1][0])

    def test_revocation_after_send_fence_is_uncertain_not_stop(self):
        s=self.register(receiver_idempotent=True);self.cancel_event();n.sync(self.conn,self.pid,self.scope);d=self.claim(s)
        self.receiver.arrived.clear();self.receiver.release.clear()
        def send():
            with closing(core.connect(self.db)) as c:
                try:n.deliver_claim(c,*self.args(s,d),self.key,allow_deliver=True)
                except ValueError:return 'fenced'
                return 'not-fenced'
        with ThreadPoolExecutor(max_workers=1) as pool:
            f=pool.submit(send);self.assertTrue(self.receiver.arrived.wait(5))
            disabled=self.toggle(s,False);self.receiver.release.set()
            self.assertEqual(f.result(timeout=5),'fenced')
        state=self.list(disabled)[0];self.assertEqual(state['state'],'uncertain')
        reenabled=self.toggle(disabled,True)
        with self.assertRaises(ValueError):n.reconcile(self.conn,self.pid,self.scope,reenabled['id'],reenabled['reviewed_digest'],
            reenabled['generation'],d['id'],state['generation'],'retry_idempotent','c'*64,allow_reconcile=True)
        self.assertEqual(len(self.receiver.requests),1);self.assertIsNone(self.claim(reenabled))


if __name__=='__main__':unittest.main()
