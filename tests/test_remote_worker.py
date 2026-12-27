"""Synthetic remote enrollment, real queue/snapshot/approval, isolated TLS child clients.

The tiny HTTP handler below is a TEST FIXTURE ONLY. It is not shipped as a
remote endpoint, daemon or executor. No provider, external host or user DB.
"""
import contextlib
import copy
import hashlib
import hmac
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from agenthq import core, durable_jobs as q, mission, private_server, project_picker, remote_worker as rw
from agenthq import runtime_manifest as guard, workspace_snapshot as snapshots


OBS = dict(runtime_id='synthetic-linux-runtime',toolchain_id='4'*64,capabilities=['snapshot.read','proof.run'])
PROMPT = 'fictional-private-prompt-never-deliver'
CLIENT = '''import http.client,json,ssl,sys
cert,port=sys.argv[1:]; context=ssl.create_default_context(cafile=cert)
conn=http.client.HTTPSConnection('127.0.0.1',int(port),context=context,timeout=12)
request=json.load(sys.stdin)
conn.request('POST','/worker-fixture',body=json.dumps(request),headers={'Content-Type':'application/json'})
resp=conn.getresponse(); result=json.loads(resp.read());conn.close()
print(json.dumps({'status':resp.status,'result':result}))
'''


class RemoteWorkerTests(unittest.TestCase):
    def setUp(self):
        td=tempfile.TemporaryDirectory(prefix='hq-remote-fixture-');self.addCleanup(td.cleanup)
        self.root=Path(td.name).resolve();self.repo=self.root/'repo';self.repo.mkdir()
        self.home=self.root/'git-home';self.home.mkdir()
        self.env={'PATH':os.defpath,'HOME':str(self.home),'GIT_CONFIG_NOSYSTEM':'1','GIT_CONFIG_GLOBAL':os.devnull,
                  'GIT_TERMINAL_PROMPT':'0','GIT_ALLOW_PROTOCOL':''}
        self.git('init','-q'); self.git('config','user.name','Synthetic fixture'); self.git('config','user.email','fixture@localhost')
        self.git('config','commit.gpgsign','false')
        (self.repo/'sample.py').write_text('def calc(): return 42\n')
        self.git('add','--','sample.py');self.git('commit','-qm','Initial fixture');self.sha=self.git('rev-parse','HEAD')
        self.db=self.root/'workspace.db';self.db.touch(mode=0o600)
        self.conn=core.connect(str(self.db));self.addCleanup(self.conn.close)
        row=project_picker.import_root(self.conn,str(self.repo));self.pid=row['id'];self.scope=row['scope_token']
        self.mid=mission.create_mission(self.conn,self.pid,'Synthetic mission')['id']
        mission.pin_base(self.conn,self.mid,self.sha)
        self.tid=mission.add_task(self.conn,self.mid,'Synthetic task',body=PROMPT)['id']
        rw.migrate(self.conn)
        spec=q.build_spec(self.conn,self.pid,self.scope,self.mid,self.tid)
        self.spec_digest=q.spec_digest(spec)
        self.job=q.submit(self.conn,spec,self.spec_digest,'fixture-submit',scope_token=self.scope,allow_submit=True)
        self.archive=self.root/'snapshot.zip'
        self.snapshot=snapshots.create_snapshot(self.conn,self.pid,self.scope,self.sha,self.archive)
        self.authority=guard.LocalAuthority(b'Z'*32)  # fictional key, never a provider secret

    def git(self,*argv):
        return subprocess.check_output(['git','-C',str(self.repo),*argv],env=self.env,stderr=subprocess.DEVNULL,text=True,timeout=15).strip()

    def issue(self,wid='worker-1',**kw):
        return rw.issue_enrollment(self.conn,self.pid,self.scope,wid,**dict(OBS,allow_enroll=True,**kw))

    def enroll(self,wid='worker-1',**kw):
        invitation=self.issue(wid,**kw)
        return rw.enroll(self.conn,wid,invitation['enrollment_token'],**OBS)

    def plan(self,worker,**kw):
        args=dict(project_id=self.pid,scope_token=self.scope,commit_sha=self.sha,spec_digest=self.spec_digest,
            snapshot_manifest_digest=self.snapshot['manifest_digest'],worker_id=worker['worker_id'],worker_key_id=worker['worker_key_id'],
            runtime_id=worker['runtime_id'],toolchain_id=worker['toolchain_id'],
            actions=[dict(kind='git-status',cwd='.',path=None,argv=['git','status','--short'])],capabilities=['snapshot.read'],
            limits=dict(timeout_seconds=30,max_output_bytes=65536,max_actions=1))
        return guard.build_plan(self.conn,**dict(args,**kw))

    def approval(self,plan,**kw):
        return guard.approve(self.conn,plan,guard.plan_digest(plan),authority=self.authority,actor='local-owner',allow_approve=True,**kw)

    def offer(self,worker,plan=None,approval=None,**kw):
        plan=plan or self.plan(worker);approval=approval or self.approval(plan)
        result=rw.offer(self.conn,self.pid,self.scope,self.job['id'],worker['worker_id'],
                        **dict(dict(snapshot_archive=self.archive,expected_snapshot_digest=self.snapshot['manifest_digest'],
                             approval_envelope=approval,current_plan=plan,authority=self.authority,allow_offer=True),**kw))
        return result,approval

    def get_job(self):return q.get_job(self.conn,self.pid,self.scope,self.job['id'])
    def pull(self,w,**kw):return rw.pull(self.conn,w['worker_id'],w['credential'],**kw)
    def heartbeat(self,w,envelope,**kw):return rw.heartbeat_job(self.conn,w['worker_id'],w['credential'],envelope,**kw)

    def test_exact_verified_snapshot_and_signed_delivery_no_effect_authority(self):
        invite=self.issue();worker=rw.enroll(self.conn,invite['worker_id'],invite['enrollment_token'],**OBS)
        with self.assertRaises(ValueError):rw.enroll(self.conn,invite['worker_id'],invite['enrollment_token'],**OBS)
        offer,approval=self.offer(worker);delivery=self.pull(worker)
        self.assertEqual(delivery['spec_digest'],self.spec_digest)
        self.assertEqual(delivery['snapshot_digest'],self.snapshot['manifest_digest'])
        self.assertEqual(delivery['tree_oid'],self.snapshot['tree_oid']);self.assertEqual(delivery['commit_sha'],self.sha)
        self.assertEqual(delivery['plan_digest'],approval['plan_digest']);self.assertEqual(delivery['offer_id'],offer['offer_id'])
        self.assertEqual(delivery['generation'],1);self.assertEqual(delivery['sequence'],1)
        body={k:v for k,v in delivery.items() if k!='signature'}
        key=hmac.new(worker['credential'].encode(),b'agenthq/remote-delivery/key/1',hashlib.sha256).digest()
        signature=hmac.new(key,b'agenthq/remote-delivery/envelope/1\0'+rw.canonical(body),hashlib.sha256).hexdigest()
        self.assertEqual(delivery['signature'],signature)
        self.assertFalse(rw.verify_delivery(delivery,worker['credential'],worker,now=time.time())['execution_authorized'])
        self.assertEqual(delivery,rw.load(rw.canonical(delivery)))
        self.assertIsNone(self.pull(worker))  # never resend lost offer
        job=self.get_job();self.assertEqual('leased',job['state'])
        self.assertIsNone(job['attempt_id']);self.assertIsNone(job['effect_at'])
        self.assertEqual([],mission.snapshot(self.conn,self.mid)['attempts'])
        self.assertEqual('issued',guard.status(self.conn,approval['nonce'])['state'])
        # Even knowing a valid delivery cannot supply the actual q lease token.
        with self.assertRaises(ValueError):q.begin_effect(self.conn,job['id'],self.pid,self.scope,self.spec_digest,
                    worker['worker_id'],job['generation'],delivery['signature'],allow_execute=True)
        serialized=rw.canonical(delivery).decode()
        for forbidden in (PROMPT,str(self.repo),str(self.archive),self.scope,worker['credential'],invite['enrollment_token'],
                          'lease_token','argv','actions','path','actor','sample.py'):
            self.assertNotIn(forbidden,serialized)
        # Auth/delivery tables retain only hashes, and no private source/plan text.
        for table in ('remote_workers','remote_worker_offers'):
            stored=json.dumps([list(r) for r in self.conn.execute('SELECT * FROM '+table)])
            for forbidden in (PROMPT,str(self.repo),str(self.archive),worker['credential'],invite['enrollment_token'],self.scope):
                self.assertNotIn(forbidden,stored)

    def test_bad_enrollment_scope_identity_capabilities_and_one_time_expiry(self):
        with self.assertRaises(ValueError):rw.issue_enrollment(self.conn,self.pid,self.scope,'worker-1',**OBS)
        with self.assertRaises(ValueError):rw.issue_enrollment(self.conn,self.pid,'0'*32,'worker-1',**OBS,allow_enroll=True)
        invite=self.issue()
        with self.assertRaises(ValueError):self.issue()
        for bad in ({'runtime_id':'spoofed-runtime'},{'toolchain_id':'f'*64},{'capabilities':['provider.codex']}):
            with self.assertRaises(ValueError):rw.enroll(self.conn,invite['worker_id'],invite['enrollment_token'],**dict(OBS,**bad))
        with self.assertRaises(ValueError):rw.enroll(self.conn,invite['worker_id'],'x'*43,**OBS)
        worker=rw.enroll(self.conn,invite['worker_id'],invite['enrollment_token'],**OBS)
        self.assertEqual('active',rw.heartbeat_worker(self.conn,worker['worker_id'],worker['credential'])['state'])
        expired=self.issue('expired-worker',enrollment_ttl=1);time.sleep(1.05)
        with self.assertRaises(ValueError):rw.enroll(self.conn,expired['worker_id'],expired['enrollment_token'],**OBS)

    def test_credential_expiration_real_clock_and_forged_worker(self):
        w=self.enroll(credential_ttl=1)
        with self.assertRaises(ValueError):rw.pull(self.conn,'unknown-worker',w['credential'])
        with self.assertRaises(ValueError):rw.pull(self.conn,w['worker_id'],'x'*43)
        self.assertIsNone(self.pull(w))
        time.sleep(1.05)
        with self.assertRaises(ValueError):self.pull(w)
        self.assertEqual('queued',self.get_job()['state'])

    def test_forged_snapshot_and_approval_never_create_offer(self):
        w=self.enroll();plan=self.plan(w);approved=self.approval(plan)
        bad=copy.deepcopy(approved);bad['signature']='0'*64
        with self.assertRaises(ValueError):self.offer(w,plan,bad)
        with self.assertRaises(ValueError):self.offer(w,plan,approved,expected_snapshot_digest='1'*64)
        badplan=self.plan(w,toolchain_id='8'*64)
        with self.assertRaises(ValueError):self.offer(w,badplan,self.approval(badplan))
        self.assertEqual(0,self.conn.execute('SELECT COUNT(*) FROM remote_worker_offers').fetchone()[0])
        self.assertEqual('queued',self.get_job()['state'])
        self.assertEqual('issued',guard.status(self.conn,approved['nonce'])['state'])
        self.offer(w,plan,approved)

    def test_heartbeat_rotates_replay_and_even_valid_worker_mac_forgery_denied(self):
        w=self.enroll();self.offer(w);first=self.pull(w,lease_seconds=5)
        second=self.heartbeat(w,first,lease_seconds=10)
        self.assertGreater(second['expires_at'],first['expires_at'])
        self.assertEqual(2,second['sequence']);self.assertEqual(first['generation'],second['generation'])
        before=self.get_job()['lease_expires_at']
        with self.assertRaises(ValueError):self.heartbeat(w,first)
        # Worker possesses symmetric key; a locally valid HMAC still cannot create
        # a server-issued delivery. Keep seq valid but lie about spec digest.
        forged=copy.deepcopy(second);forged['spec_digest']='e'*64
        forged['signature']=rw._signature({k:v for k,v in forged.items() if k!='signature'},w['credential'])
        self.assertFalse(rw.verify_delivery(forged,w['credential'],w,now=time.time())['execution_authorized'])
        with self.assertRaises(ValueError):self.heartbeat(w,forged)
        self.assertEqual(before,self.get_job()['lease_expires_at'])
        with self.assertRaises(ValueError):rw.verify_delivery(dict(second,execution_authorized=True),w['credential'],w,now=time.time())
        with self.assertRaises(ValueError):rw.load(b'{"a":1,"a":2}')
        with self.assertRaises(ValueError):rw.load(b'{"a":1e9999}')
        third=self.heartbeat(w,second);self.assertEqual(3,third['sequence'])

    def test_other_worker_cannot_pull_or_renew_assigned_job(self):
        one=self.enroll();two=self.enroll('worker-2');self.offer(one)
        self.assertIsNone(self.pull(two));first=self.pull(one)
        with self.assertRaises(ValueError):self.heartbeat(two,first)
        with self.assertRaises(ValueError):rw.pull(self.conn,one['worker_id'],two['credential'])
        self.assertEqual(one['worker_id'],self.get_job()['worker_id'])

    def test_expired_delivery_and_recovery_cannot_replay_offer(self):
        w=self.enroll();o,_=self.offer(w);first=self.pull(w,lease_seconds=2)
        time.sleep(2.1)
        with self.assertRaises(ValueError):self.heartbeat(w,first)
        self.assertEqual(1,q.recover(self.conn,self.pid,self.scope))
        self.assertEqual('queued',self.get_job()['state']);self.assertIsNone(self.pull(w))
        rw.withdraw(self.conn,self.pid,self.scope,o['offer_id'],allow_withdraw=True)
        self.offer(w);second=self.pull(w)
        self.assertGreater(second['generation'],first['generation'])
        with self.assertRaises(ValueError):self.heartbeat(w,first)

    def test_revoke_mid_lease_cancels_only_own_reservation_and_revokes_guard(self):
        w=self.enroll();o,approval=self.offer(w);delivery=self.pull(w)
        result=rw.revoke(self.conn,self.pid,self.scope,w['worker_id'],actor='local-owner',allow_revoke=True)
        self.assertEqual('revoked',result['state']);self.assertFalse(result['process_stopped'])
        self.assertEqual('cancelled',self.get_job()['state']);self.assertIsNone(self.get_job()['lease_expires_at'])
        self.assertEqual('key_revoked',guard.status(self.conn,approval['nonce'])['state'])
        with self.assertRaises(ValueError):self.heartbeat(w,delivery)
        with self.assertRaises(ValueError):self.pull(w)
        with self.assertRaises(ValueError):self.issue()
        self.assertEqual([],mission.snapshot(self.conn,self.mid)['attempts'])
        self.assertEqual('closed',self.conn.execute('SELECT state FROM remote_worker_offers WHERE offer_id=?',(o['offer_id'],)).fetchone()[0])

    def test_independent_authority_revocation_blocks_pull_and_heartbeat(self):
        w=self.enroll();o,approval=self.offer(w);first=self.pull(w)
        guard.revoke(self.conn,approval['nonce'],actor='local-owner',allow_manage=True)
        before=self.get_job()['lease_expires_at']
        with self.assertRaises(ValueError):self.heartbeat(w,first)
        self.assertEqual(before,self.get_job()['lease_expires_at'])
        self.assertEqual('leased',self.get_job()['state'])  # no false stop claim
        rw.withdraw(self.conn,self.pid,self.scope,o['offer_id'],allow_withdraw=True)
        self.assertEqual('cancelled',self.get_job()['state'])

    def test_stale_offer_after_local_claim_never_steals_reservation(self):
        w=self.enroll();o,_=self.offer(w)
        local=q.claim(self.conn,self.pid,self.scope,'local-worker',job_id=self.job['id'],allow_claim=True,lease_seconds=30)
        self.assertEqual('local-worker',local['worker_id'])
        with self.assertRaises(ValueError):self.pull(w)
        rw.withdraw(self.conn,self.pid,self.scope,o['offer_id'],allow_withdraw=True)
        self.assertEqual('leased',self.get_job()['state'])
        self.assertEqual('local-worker',self.get_job()['worker_id'])
        self.assertEqual(local['generation'],self.get_job()['generation'])

    def test_revoked_authority_before_pull_and_cross_scope_management(self):
        w=self.enroll();o,approval=self.offer(w)
        guard.revoke_key(self.conn,'authority',self.authority.key_id,actor='local-owner',allow_manage=True)
        with self.assertRaises(ValueError):self.pull(w)
        self.assertEqual('queued',self.get_job()['state'])
        with self.assertRaises(ValueError):rw.withdraw(self.conn,self.pid,'0'*32,o['offer_id'],allow_withdraw=True)
        with self.assertRaises(ValueError):rw.revoke(self.conn,self.pid,'0'*32,w['worker_id'],actor='local-owner',allow_revoke=True)
        self.assertEqual('active',rw.heartbeat_worker(self.conn,w['worker_id'],w['credential'])['state'])

    def test_signed_approval_consumed_elsewhere_blocks_metadata_pull(self):
        w=self.enroll();plan=self.plan(w);approved=self.approval(plan);self.offer(w,plan,approved)
        guard.verify_and_consume(self.conn,approved,plan,authority=self.authority)
        with self.assertRaises(ValueError):self.pull(w)
        self.assertEqual('queued',self.get_job()['state'])
        self.assertEqual([],mission.snapshot(self.conn,self.mid)['attempts'])

    def test_scope_rebind_and_fresh_store_restore_invalidate_workers(self):
        w=self.enroll();self.offer(w);delivery=self.pull(w)
        copied=self.root/'copied.db'
        with contextlib.closing(sqlite3.connect(str(copied))) as out:self.conn.backup(out)
        with contextlib.closing(core.connect(str(copied))) as restored:
            with self.assertRaises(ValueError):rw.pull(restored,w['worker_id'],w['credential'])
            with mission._write(restored):self.assertEqual(1,rw.quarantine_after_restore_in_transaction(restored))
            self.assertEqual('revoked',restored.execute('SELECT state FROM remote_workers').fetchone()[0])
        with self.conn:self.conn.execute('UPDATE projects SET path=? WHERE id=?',(str(self.root/'rebound'),self.pid))
        with self.assertRaises(ValueError):self.heartbeat(w,delivery)
        with self.assertRaises(ValueError):self.pull(w)

    def test_selfhost_backup_restore_quarantines_pending_active_and_delivered_workers(self):
        from agenthq import selfhost_backup as backup
        w=self.enroll();pending=self.issue('pending-worker');offered,approval=self.offer(w)
        delivery=self.pull(w,lease_seconds=45)
        bundle=self.root/'backup';destination=self.root/'restored'
        original=backup.create_backup(self.db,bundle)
        result=backup.restore_backup(bundle,destination)
        self.assertEqual(2,result['quarantined_remote_workers'])
        self.assertEqual(1,result['quarantined_durable_jobs'])
        self.assertEqual(1,result['quarantined_runtime_approvals'])
        with contextlib.closing(core.connect(str(destination/backup.DATABASE))) as restored:
            rows=restored.execute('SELECT state,enrollment_digest,credential_digest FROM remote_workers ORDER BY worker_id').fetchall()
            self.assertEqual([('revoked',None,None),('revoked',None,None)],[tuple(r) for r in rows])
            record=restored.execute('SELECT state,delivery_digest,durable_lease_digest FROM remote_worker_offers WHERE offer_id=?',
                                    (offered['offer_id'],)).fetchone()
            self.assertEqual(('closed',None,None),tuple(record))
            job=q.get_job(restored,self.pid,self.scope,self.job['id'])
            self.assertEqual(job['state'],'cancelled');self.assertIsNone(job['lease_expires_at'])
            self.assertGreater(job['generation'],delivery['generation'])
            self.assertEqual('revoked',guard.status(restored,approval['nonce'])['state'])
            with self.assertRaises(ValueError):rw.enroll(restored,pending['worker_id'],pending['enrollment_token'],**OBS)
            with self.assertRaises(ValueError):rw.heartbeat_job(restored,w['worker_id'],w['credential'],delivery)
            self.assertIsNone(mission.claim_next(restored,self.mid,'legacy-runner'))
            self.assertEqual([],mission.snapshot(restored,self.mid)['attempts'])
        # Backup copy fencing must not authorize or cancel any original worker.
        self.assertEqual('leased',self.get_job()['state'])
        self.assertEqual('issued',guard.status(self.conn,approval['nonce'])['state'])
        self.assertEqual(2,self.heartbeat(w,delivery)['sequence'])
        enrolled=rw.enroll(self.conn,pending['worker_id'],pending['enrollment_token'],**OBS)
        self.assertEqual('active',enrolled['state'])
        self.assertEqual(original,backup.inspect_backup(bundle))

    def test_restore_refuses_malformed_worker_authority_marker_without_partial_destination(self):
        from agenthq import selfhost_backup as backup
        w=self.enroll();self.offer(w);self.pull(w)
        with self.conn:self.conn.execute("UPDATE meta SET value='unrecognized' WHERE key='remote-workers/1'")
        bundle=self.root/'malformed-backup';destination=self.root/'rejected-restore'
        original=backup.create_backup(self.db,bundle)
        with self.assertRaisesRegex(ValueError,'authority schema missing or unsupported'):
            backup.restore_backup(bundle,destination)
        self.assertFalse(destination.exists())
        self.assertEqual(original,backup.inspect_backup(bundle))
        self.assertEqual(('active',True),tuple(self.conn.execute(
            'SELECT state,credential_digest IS NOT NULL FROM remote_workers').fetchone()))
        self.assertEqual(('delivered',True),tuple(self.conn.execute(
            'SELECT state,delivery_digest IS NOT NULL FROM remote_worker_offers').fetchone()))

    def test_pull_concurrency_same_worker_only_one_reserved_generation(self):
        w=self.enroll();self.offer(w);barrier=threading.Barrier(6)
        def pull(_):
            with contextlib.closing(core.connect(str(self.db))) as conn:
                barrier.wait(timeout=10)
                return rw.pull(conn,w['worker_id'],w['credential'])
        with ThreadPoolExecutor(max_workers=6) as pool:results=list(pool.map(pull,range(6)))
        deliveries=[x for x in results if x is not None]
        self.assertEqual(1,len(deliveries));self.assertEqual(1,self.get_job()['generation'])
        first=deliveries[0];barrier=threading.Barrier(6)
        def renew(_):
            with contextlib.closing(core.connect(str(self.db))) as conn:
                barrier.wait(timeout=10)
                try:return rw.heartbeat_job(conn,w['worker_id'],w['credential'],first)
                except ValueError:return None
        with ThreadPoolExecutor(max_workers=6) as pool:out=list(pool.map(renew,range(6)))
        self.assertEqual([2],[x['sequence'] for x in out if x is not None])

    def start_fixture_tls(self):
        # Separate subprocess clients connect through a verified actual TLS
        # listener. Fixture only; no auth data on argv or unredacted server logs.
        openssl=shutil.which('openssl');self.assertIsNotNone(openssl)
        cert=self.root/'fixture-cert.pem'; key=self.root/'fixture-key.pem';config=self.root/'fixture-tls.cnf'
        config.write_text('''[req]
prompt=no
distinguished_name=dn
x509_extensions=v3
[dn]
CN=Worker fixture
[v3]
subjectAltName=IP:127.0.0.1
basicConstraints=critical,CA:TRUE
keyUsage=critical,digitalSignature,keyEncipherment,keyCertSign
extendedKeyUsage=serverAuth
''')
        subprocess.run([openssl,'req','-x509','-newkey','rsa:2048','-nodes','-days','1','-config',str(config),
                        '-keyout',str(key),'-out',str(cert)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True,timeout=30)
        key.chmod(0o600);db=str(self.db)
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*a):pass
            def do_POST(self):
                try:
                    assert self.path=='/worker-fixture' and self.headers['Host']=='127.0.0.1:%d'%self.server.server_port
                    length=int(self.headers['Content-Length']);assert 0<length<=rw.MAX_MESSAGE
                    data=rw.load(self.rfile.read(length));op=data.pop('op')
                    with contextlib.closing(core.connect(db)) as conn:
                        if op=='enroll':out=rw.enroll(conn,**data)
                        elif op=='pull':out=rw.pull(conn,**data)
                        elif op=='heartbeat':out=rw.heartbeat_job(conn,**data)
                        else:raise ValueError('unsupported fixture op')
                    status=200
                except (ValueError,TypeError,KeyError,AssertionError):out={'error':'denied'};status=403
                raw=json.dumps(out,separators=(',',':')).encode();self.send_response(status)
                self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)))
                self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write(raw)
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler);server.daemon_threads=True
        server.socket=private_server.tls_context(cert,key).wrap_socket(server.socket,server_side=True)
        thread=threading.Thread(target=server.serve_forever,kwargs={'poll_interval':.02},daemon=True);thread.start()
        def stop():server.shutdown();server.server_close();thread.join(timeout=3)
        self.addCleanup(stop)
        return str(cert),str(server.server_port)

    def test_actual_tls_separate_worker_processes_and_revoke(self):
        cert,port=self.start_fixture_tls();invitation=self.issue()
        def call(data):
            run=subprocess.run([sys.executable,'-c',CLIENT,cert,port],input=json.dumps(data),capture_output=True,text=True,timeout=20)
            self.assertEqual(0,run.returncode,'fixture TLS subprocess failed')
            return json.loads(run.stdout)
        request=dict(op='enroll',worker_id=invitation['worker_id'],enrollment_token=invitation['enrollment_token'],**OBS)
        with ThreadPoolExecutor(max_workers=4) as pool:responses=list(pool.map(call,[request]*4))
        self.assertEqual([200,403,403,403],sorted(x['status'] for x in responses))
        w=next(r['result'] for r in responses if r['status']==200);self.offer(w)
        req=dict(op='pull',worker_id=w['worker_id'],credential=w['credential'])
        with ThreadPoolExecutor(max_workers=4) as pool:responses=list(pool.map(call,[req]*4))
        envelopes=[r['result'] for r in responses if r['status']==200 and r['result'] is not None]
        self.assertEqual(1,len(envelopes));first=envelopes[0]
        self.assertFalse(rw.verify_delivery(first,w['credential'],w,now=time.time())['execution_authorized'])
        req=dict(op='heartbeat',worker_id=w['worker_id'],credential=w['credential'],envelope=first)
        with ThreadPoolExecutor(max_workers=4) as pool:responses=list(pool.map(call,[req]*4))
        self.assertEqual([200,403,403,403],sorted(x['status'] for x in responses))
        second=next(r['result'] for r in responses if r['status']==200)
        rw.revoke(self.conn,self.pid,self.scope,w['worker_id'],actor='local-owner',allow_revoke=True)
        req['envelope']=second;self.assertEqual(403,call(req)['status'])
        self.assertEqual('cancelled',self.get_job()['state'])
        self.assertEqual([],mission.snapshot(self.conn,self.mid)['attempts'])


if __name__=='__main__':unittest.main()
