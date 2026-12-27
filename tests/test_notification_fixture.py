"""Actual numeric-loopback fixture acceptance and persisted retry across restart."""
from contextlib import closing
import hashlib
import hmac
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import unittest

from agenthq import notification_fixture as f, notification_outbox as n
import test_notification_outbox as original


class DropSuccess(f.FixtureServer):
    def reply(self,sock,status,delivery_id=None):
        # A committed fixture receipt but disconnected sender. No second effect.
        if status!=204:super().reply(sock,status,delivery_id)


class Fixture(unittest.TestCase):
    setUp=original.Notifications.setUp
    git=original.Notifications.git
    register=original.Notifications.register
    toggle=original.Notifications.toggle
    cancel_event=original.Notifications.cancel_event
    job=original.Notifications.job
    claim=original.Notifications.claim
    args=original.Notifications.args
    send=original.Notifications.send

    def store(self):
        return f.ReceiptStore(self.root/'receipts.sqlite',self.pid,self.key,create=True)

    def start(self,store,*,port=0,cls=f.FixtureServer):
        server=cls(store,self.key,port,allow_synthetic=True)
        worker=threading.Thread(target=server.serve_forever,kwargs={'poll_interval':.02},daemon=True);worker.start()
        def stop():
            server.shutdown();server.server_close();worker.join(3)
        # Tests may restart explicitly; cleanup only the active process.
        return server,stop

    def sample(self):
        return dict(schema=1,event_type='job_cancelled',source='job',source_event_id=1,project_id=self.pid,
                    mission_id=1,task_id=2,job_id=3,attempt_id=None,event_state='cancelled',recorded_at=100.,delivery_id='a'*64)

    def test_native_outbox_ack_lost_then_restart_receiver_idempotent_receipt(self):
        store=self.store();server,stop=self.start(store,cls=DropSuccess)
        try:
            sub=self.register(receiver_idempotent=True,endpoint=server.endpoint)
            self.cancel_event();self.assertEqual(n.sync(self.conn,self.pid,self.scope),1)
            d=self.claim(sub);result=self.send(sub,d)
            self.assertEqual(result['state'],'uncertain');self.assertEqual(store.count(),1)
            port=server.port
        finally:stop()
        reopened=f.ReceiptStore(store.path,self.pid,self.key)
        server,stop=self.start(reopened,port=port);self.addCleanup(stop)
        n.reconcile(self.conn,self.pid,self.scope,sub['id'],sub['reviewed_digest'],sub['generation'],
                    result['id'],result['generation'],'retry_idempotent','c'*64,allow_reconcile=True)
        time.sleep(1.05)
        delivered=self.send(sub,self.claim(sub))
        self.assertEqual((delivered['state'],delivered['http_status'],delivered['tries']),('delivered',204,2))
        self.assertEqual(reopened.count(),1);self.assertIsNone(self.claim(sub))
        with closing(sqlite3.connect(str(store.path))) as db:
            row=db.execute('SELECT * FROM fixture_receipts').fetchone()
            self.assertEqual(len(row),6)
            self.assertNotIn(self.key.decode(),str(row));self.assertNotIn('private-prompt',str(row))

    def test_exact_schema_signature_scope_and_replay_denials(self):
        store=self.store();server,stop=self.start(store);self.addCleanup(stop)
        data=self.sample();key=data['delivery_id']
        send=lambda value,id=key,signer=self.key:n._send_http(server.endpoint,id,value,signer,1)
        self.assertEqual(send(data),('acknowledged',204));self.assertEqual(store.count(),1)
        self.assertEqual(send(data),('acknowledged',204));self.assertEqual(store.count(),1)
        changed=dict(data,recorded_at=101.)
        changed_id=dict(data,delivery_id='b'*64)
        cases=[(changed,key,self.key),(changed_id,'b'*64,self.key),
               (dict(data,project_id=self.pid+1),key,self.key),
               (dict(data,private_trace='fixture-only'),key,self.key),
               (dict(data,event_type='arbitrary'),key,self.key),
               (dict(data,attempt_id=True),key,self.key),
               (data,'f'*64,self.key),(data,key,b'wrong synthetic key')]
        for body,id,signer in cases:
            self.assertEqual(send(body,id,signer),('uncertain',400))
        self.assertEqual(store.count(),1)
        with self.assertRaises(ValueError):f.ReceiptStore(store.path,self.pid+1,self.key)
        with self.assertRaises(ValueError):f.ReceiptStore(store.path,self.pid,b'z'*32)
        with self.assertRaises(ValueError):f.FixtureServer(store,self.key)
        with self.assertRaises((ValueError,sqlite3.Error)):f.ReceiptStore(self.db,self.pid,self.key)
        self.assertEqual(store.count(),1)

    def test_process_cli_opt_in_and_reopen_durable_store(self):
        keyfile=self.root/'key';keyfile.touch(mode=0o600);keyfile.write_bytes(self.key)
        receipt=self.root/'cli.sqlite'
        cmd=[sys.executable,'-B','-m','agenthq.notification_fixture','--receipt-db',str(receipt),
             '--key-file',str(keyfile),'--project-id',str(self.pid),'--create-receipts']
        denied=subprocess.run(cmd,capture_output=True,text=True,timeout=5)
        self.assertNotEqual(denied.returncode,0);self.assertFalse(receipt.exists())
        import select
        child=subprocess.Popen(cmd+['--allow-synthetic-receiver'],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        try:
            self.assertTrue(select.select([child.stdout],[],[],5)[0],'fixture listener did not announce readiness')
            endpoint=child.stdout.readline().strip();self.assertTrue(endpoint.startswith('http://127.0.0.1:'))
            self.assertEqual(n._send_http(endpoint,'a'*64,self.sample(),self.key,1),('acknowledged',204))
        finally:
            child.terminate();_,err=child.communicate(timeout=5)
        self.assertNotIn(self.key.decode(),err)
        reopened=f.ReceiptStore(receipt,self.pid,self.key)
        self.assertEqual(reopened.count(),1)
        self.assertEqual(receipt.stat().st_mode&0o777,0o600)

    def test_transport_boundary_and_canonical_payload(self):
        store=self.store();server,stop=self.start(store);self.addCleanup(stop)
        body=n._json(self.sample()).encode('ascii')
        key=self.sample()['delivery_id']
        def raw(payload,extra=b'',path=n.PATH,host=None):
            headers=('POST '+path+' HTTP/1.1\r\nHost: '+(host or '127.0.0.1:'+str(server.port))+
              '\r\nConnection: close\r\nContent-Type: application/json\r\nContent-Length: '+str(len(payload))+
              '\r\nIdempotency-Key: '+key+'\r\nX-AgentHQ-Signature: sha256='+
              hmac.new(self.key,payload,hashlib.sha256).hexdigest()+'\r\n').encode('ascii')
            with socket.create_connection(('127.0.0.1',server.port),timeout=2) as s:
                s.sendall(headers+extra+b'\r\n'+payload);return s.recv(512)
        for answer in (raw(body,path='/other'),raw(body,host='not-the-local-host.invalid'),
                       raw(body,extra=b'X-Forwarded-For: fixture\r\n'),
                       raw(body,extra=b'Content-Length: 0\r\n'),
                       raw(b' '+body),raw(b'{"schema":1,'+body[1:])):
            self.assertIn(b'HTTP/1.1 400',answer);self.assertNotIn(b'X-AgentHQ-Delivery-ID',answer)
        self.assertEqual(store.count(),0)
        self.assertIn(b'HTTP/1.1 204',raw(body));self.assertEqual(store.count(),1)
