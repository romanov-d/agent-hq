"""One-shot local JSON stdio protocol for an independent read-only proof client.

No network service, automatic grants, source/check execution or repository writes.
Owner session on stdin, signing/trust keys only in trusted process configuration.
"""
import argparse
import json
from pathlib import Path
import sys
import sqlite3

from agenthq import private_access, proof_attestation as attest, review_reports

MAX_REQUEST=128*1024


def _need(ok):
    if not ok:raise attest.AttestationError('Invalid proof plugin request')


def _request(r,fields):
    _need(type(r) is dict and set(r)==set(fields)|{'schema','operation'} and type(r['schema']) is int and r['schema']==1)


def _trust(path):
    _need(path is not None and Path(path).is_absolute())
    trusted,_=private_access.private_file(path)
    return review_reports.load(review_reports.read(trusted,limit=MAX_REQUEST))


def handle(request,*,access=None,private_key=None,public_key=None,trust_policy=None,repo_root=None,
           allow_sign=False,openssl_bin=None,ttl_seconds=86400):
    _need(type(request) is dict and isinstance(request.get('operation'),str))
    operation=request['operation']
    if operation=='verify-portable':
        _request(request,('attestation','expected'));_need(public_key is not None and trust_policy is not None)
        return attest.verify_portable(request['attestation'],public_key,trust_policy,request['expected'],openssl_bin=openssl_bin)
    if operation=='source':
        _request(request,('source_sha',));_need(repo_root is not None and Path(repo_root).is_absolute())
        return attest.source_digest(repo_root,request['source_sha'])
    fields={'list':('project_id','owner_session','limit'),'inspect':('project_id','owner_session','attempt_id'),
            'issue':('project_id','owner_session','attempt_id','reviewed_evidence_digest'),
            'verify-live':('project_id','owner_session','attempt_id','attestation')}
    _need(operation in fields and isinstance(access,private_access.Access))
    _request(request,fields[operation]);pid=request['project_id']
    # The Access policy verifies current owner session and registration, holding
    # its auth lock through our bounded read-only workspace snapshot.
    with access.authorized(request['owner_session'],project_id=pid) as (principal,conn):
        token=private_access._project_scope(conn,pid);_need(token is not None)
        if operation=='list':return attest.list_evidence(conn,pid,token,limit=request['limit'])
        aid=request['attempt_id'];allowed=principal.project_ids
        if operation=='inspect':return attest.inspect_evidence(conn,pid,token,aid,allowed_project_ids=allowed)
        if operation=='issue':
            _need(allow_sign is True and private_key is not None)
            return attest.issue(conn,pid,token,aid,request['reviewed_evidence_digest'],private_key,
                allowed_project_ids=allowed,allow_sign=True,ttl_seconds=ttl_seconds,openssl_bin=openssl_bin)
        _need(public_key is not None and trust_policy is not None)
        return attest.verify_live(conn,pid,token,aid,request['attestation'],public_key,trust_policy,
                allowed_project_ids=allowed,openssl_bin=openssl_bin)


def main(argv=None):
    p=argparse.ArgumentParser(description='Local scoped Agent HQ proof JSON protocol (one request on stdin)')
    p.add_argument('--auth-db');p.add_argument('--private-key');p.add_argument('--public-key');p.add_argument('--trust-policy')
    p.add_argument('--repo-root');p.add_argument('--openssl-bin');p.add_argument('--allow-sign',action='store_true')
    p.add_argument('--ttl-seconds',type=int,default=86400)
    args=p.parse_args(argv)
    try:
        raw=sys.stdin.buffer.read(MAX_REQUEST+1);_need(0<len(raw)<=MAX_REQUEST)
        request=review_reports.load(raw)
        access=private_access.Access(args.auth_db) if args.auth_db else None
        policy=_trust(args.trust_policy) if args.trust_policy else None
        result=handle(request,access=access,private_key=args.private_key,public_key=args.public_key,
            trust_policy=policy,repo_root=args.repo_root,allow_sign=args.allow_sign,openssl_bin=args.openssl_bin,
            ttl_seconds=args.ttl_seconds)
        print(json.dumps({'ok':True,'result':result},ensure_ascii=True,separators=(',',':'),allow_nan=False))
        return 0
    except (ValueError,TypeError,KeyError,OSError,RuntimeError,UnicodeError,OverflowError,sqlite3.Error,private_access.AccessError):
        # Never print stdin, tokens, filesystem paths, proof contents, exceptions,
        # external program output, or which foreign project exists.
        print('{"ok":false,"error":"Proof request denied"}')
        return 1


if __name__=='__main__':raise SystemExit(main())
