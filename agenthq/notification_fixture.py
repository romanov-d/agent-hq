"""Strict local synthetic webhook receiver for checking the existing outbox.

Records fixture acceptance only, not a notification sent to a real recipient.
No external listener, forwarding, arbitrary payload, execution, or production DB.
"""
import argparse
from contextlib import closing
import hashlib
import hmac
import json
import math
import re
import socket
import socketserver
import sqlite3
import sys
import time

from . import notification_outbox as outbox, private_access as private

MARKER='agenthq-synthetic-webhook/1'
MAX_HEADER=8192
MAX_BODY=2048
FIELDS={'schema','event_type','source','source_event_id','project_id','mission_id','task_id','job_id',
        'attempt_id','event_state','recorded_at','delivery_id'}
HEADERS={b'host',b'connection',b'content-type',b'content-length',b'idempotency-key',b'x-agenthq-signature'}


def _need(ok):
    if not ok:raise ValueError('Invalid synthetic webhook request or receipt store')


def validate(body,delivery_id,project):
    """Exact sender projection only. Canonical encoding also rejects duplicates."""
    data=json.loads(body.decode('ascii'))
    _need(type(data) is dict and set(data)==FIELDS and type(data['schema']) is int and data['schema']==1)
    _need(outbox._json(data).encode('ascii')==body)
    _need(type(data['delivery_id']) is str and data['delivery_id']==delivery_id and outbox._SHA.fullmatch(delivery_id))
    for field in ('source_event_id','project_id','mission_id','task_id','job_id'):
        outbox._int(data[field])
    _need(data['project_id']==project)
    if data['attempt_id'] is not None:outbox._int(data['attempt_id'])
    kind,source,state=data['event_type'],data['source'],data['event_state']
    _need(type(kind) is str and type(source) is str and type(state) is str)
    if source=='job':
        terminal=('completed','failed','blocked','interrupted','cancelled')
        expected={'job_uncertain':('uncertain',),'job_finished':terminal,
                  'job_cancelled':('cancelled',),'job_reconciled':terminal}
        _need(kind in expected and state in expected[kind])
        if kind=='job_finished':_need(data['attempt_id'] is not None)
    else:
        _need(source=='proof' and data['attempt_id'] is not None and (kind,state) in
              (('proof_passed','verified'),('proof_failed','failed')))
    at=data['recorded_at'];_need(type(at) in (int,float) and math.isfinite(at) and at>=0)
    return data


class ReceiptStore:
    """New dedicated fixture DB; no raw JSON, secret, trace or response retained."""
    def __init__(self,path,project,key,*,create=False):
        self.project=outbox._int(project);self.fingerprint=outbox.signing_key_digest(key)
        if create is True:
            with private._fresh_private(path) as (p,_):
                conn,_,_=private._private_db(p,'rw')
                with closing(conn),conn:
                    conn.execute('CREATE TABLE config(marker TEXT PRIMARY KEY,project INTEGER NOT NULL,key_digest TEXT NOT NULL)')
                    conn.execute('INSERT INTO config VALUES(?,?,?)',(MARKER,self.project,self.fingerprint))
                    conn.execute('''CREATE TABLE fixture_receipts(delivery_id TEXT PRIMARY KEY,body_digest TEXT NOT NULL,
                          source TEXT NOT NULL,event_id INTEGER NOT NULL,event_type TEXT NOT NULL,accepted_at REAL NOT NULL,
                          UNIQUE(source,event_id)) WITHOUT ROWID''')
        self.path=private.private_file(path)[0]
        with self.connection() as c:
            self._check(c)

    def connection(self):
        c,_,_=private._private_db(self.path,'rw')
        return closing(c)

    def _check(self,c):
        tables={r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        _need(tables=={'config','fixture_receipts'})
        rows=[tuple(r) for r in c.execute('SELECT marker,project,key_digest FROM config')]
        _need(rows==[(MARKER,self.project,self.fingerprint)])

    def accept(self,body,delivery_id,data):
        digest=hashlib.sha256(body).hexdigest()
        with self.connection() as c,c:
            c.execute('BEGIN IMMEDIATE');self._check(c)
            row=c.execute('SELECT body_digest FROM fixture_receipts WHERE delivery_id=?',(delivery_id,)).fetchone()
            if row:
                _need(hmac.compare_digest(row[0],digest))
                return False
            old=c.execute('SELECT 1 FROM fixture_receipts WHERE source=? AND event_id=?',
                          (data['source'],data['source_event_id'])).fetchone()
            _need(old is None)
            c.execute('INSERT INTO fixture_receipts VALUES(?,?,?,?,?,?)',
                      (delivery_id,digest,data['source'],data['source_event_id'],data['event_type'],time.time()))
            return True

    def count(self):
        with self.connection() as c:
            self._check(c)
            return c.execute('SELECT count(*) FROM fixture_receipts').fetchone()[0]


class FixtureServer(socketserver.TCPServer):
    """Numeric IPv4 loopback only; sequential, bounded requests, no logs."""
    allow_reuse_address=True
    def __init__(self,store,key,port=0,*,allow_synthetic=False):
        _need(allow_synthetic is True and (type(port) is int and (port==0 or 1024<=port<=65535)))
        _need(isinstance(store,ReceiptStore) and hmac.compare_digest(store.fingerprint,outbox.signing_key_digest(key)))
        self.store,self.key=store,key
        super().__init__(('127.0.0.1',port),Handler)
        self.port=self.server_address[1]
        self.endpoint='http://127.0.0.1:%d%s'%(self.port,outbox.PATH)

    def reply(self,sock,status,delivery_id=None):
        response='HTTP/1.1 %d %s\r\nContent-Length: 0\r\nConnection: close\r\n'%(status,'No Content' if status==204 else 'Rejected')
        if status==204:response+='X-AgentHQ-Delivery-ID: '+delivery_id+'\r\n'
        sock.settimeout(.25);sock.sendall((response+'\r\n').encode('ascii'))


class Handler(socketserver.BaseRequestHandler):
    def handle(self):
        s=self.request;deadline=time.monotonic()+2
        def read(n):
            left=deadline-time.monotonic()
            if left<=0:raise socket.timeout()
            s.settimeout(left);chunk=s.recv(n)
            if not chunk:raise ValueError('Incomplete fixture request')
            return chunk
        try:
            buf=b''
            while b'\r\n\r\n' not in buf:
                _need(len(buf)<MAX_HEADER)
                buf+=read(min(1024,MAX_HEADER-len(buf)))
            head,body=buf.split(b'\r\n\r\n',1);lines=head.split(b'\r\n')
            _need(lines[0]==('POST '+outbox.PATH+' HTTP/1.1').encode('ascii'))
            headers={}
            for line in lines[1:]:
                name,sep,value=line.partition(b':')
                name=name.lower()
                _need(sep and name in HEADERS and name not in headers)
                headers[name]=value.strip()
            _need(set(headers)==HEADERS and headers[b'connection']==b'close' and
                  headers[b'content-type']==b'application/json' and
                  headers[b'host']==('127.0.0.1:%d'%self.server.port).encode('ascii'))
            size=headers[b'content-length'];_need(re.fullmatch(rb'[1-9][0-9]{0,3}',size) and int(size)<=MAX_BODY)
            size=int(size);_need(len(body)<=size)
            while len(body)<size:body+=read(size-len(body))
            key=headers[b'idempotency-key'].decode('ascii')
            signed=b'sha256='+hmac.new(self.server.key,body,hashlib.sha256).hexdigest().encode('ascii')
            _need(hmac.compare_digest(signed,headers[b'x-agenthq-signature']))
            data=validate(body,key,self.server.store.project)
            self.server.store.accept(body,key,data)
            self.server.reply(s,204,key)
        except (ValueError,OverflowError,RecursionError,sqlite3.Error,OSError,private.AccessError):
            try:self.server.reply(s,400)
            except OSError:pass


def main(argv=None):
    p=argparse.ArgumentParser(description='Opt-in synthetic numeric-loopback webhook fixture; not a real receiver',allow_abbrev=False)
    p.add_argument('--receipt-db',required=True);p.add_argument('--key-file',required=True)
    p.add_argument('--project-id',required=True,type=int);p.add_argument('--port',type=int,default=0)
    p.add_argument('--create-receipts',action='store_true');p.add_argument('--allow-synthetic-receiver',action='store_true',required=True)
    a=p.parse_args(argv)
    try:
        keypath,_=private.private_file(a.key_file)
        with keypath.open('rb') as f:key=f.read(129)
        outbox.signing_key_digest(key)
        store=ReceiptStore(a.receipt_db,a.project_id,key,create=a.create_receipts)
        with FixtureServer(store,key,a.port,allow_synthetic=True) as server:
            print(server.endpoint,flush=True)
            server.serve_forever()
    except KeyboardInterrupt:return 0
    except (ValueError,private.AccessError,sqlite3.Error,OSError):
        print('Synthetic local fixture could not start',file=sys.stderr);return 1
    return 0


if __name__=='__main__':raise SystemExit(main())
