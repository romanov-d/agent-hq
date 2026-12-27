"""Owner-local signed comparisons and inert rule recommendations.

Same frozen static assertions for two exact published rule versions. This does
not interpret instructions, run agents, prove behavioral quality, activate a
rule, dispatch a job or purchase anything.
"""
from contextlib import closing
import hashlib
import hmac
import json
from pathlib import Path
import re
import sqlite3
import sys
import tempfile

from . import audit_ledger, integration_events, proof_attestation as attest, rule_library as lib
from . import runtime_manifest, team_access as teams, team_review_stamp, team_cli_secrets
from .review_reports import canonical, digest, load

SCHEMA = 'agenthq.rule-rollout/1'
ENGINE = 'static-text-contract/1'
MAX_RECORDS = 256
MARKER = 'rule-rollout/1'
HEX = re.compile(r'[0-9a-f]{64}\Z')
DDL = (
    """CREATE TABLE rule_rollout_records(
       seq INTEGER PRIMARY KEY AUTOINCREMENT, review_digest TEXT NOT NULL UNIQUE,
       org_id TEXT NOT NULL, project_id INTEGER NOT NULL, registration TEXT NOT NULL, store TEXT NOT NULL,
       decision TEXT NOT NULL CHECK(decision IN ('compare','recommend','rollback')),
       receipt TEXT NOT NULL, receipt_digest TEXT NOT NULL UNIQUE)""",
    """CREATE INDEX rule_rollout_scope ON rule_rollout_records(org_id,project_id,registration,store,seq)""",
    """CREATE TRIGGER rule_rollout_frozen_update BEFORE UPDATE ON rule_rollout_records
       BEGIN SELECT RAISE(ABORT,'immutable rollout evidence'); END""",
    """CREATE TRIGGER rule_rollout_frozen_delete BEFORE DELETE ON rule_rollout_records
       BEGIN SELECT RAISE(ABORT,'immutable rollout evidence'); END""",
    """CREATE TRIGGER rule_rollout_frozen_replace BEFORE INSERT ON rule_rollout_records WHEN EXISTS(
       SELECT 1 FROM rule_rollout_records WHERE seq=NEW.seq OR review_digest=NEW.review_digest OR receipt_digest=NEW.receipt_digest)
       BEGIN SELECT RAISE(ABORT,'immutable rollout evidence'); END""",
)
OBJECTS = {'rule_rollout_records','rule_rollout_scope','rule_rollout_frozen_update','rule_rollout_frozen_delete','rule_rollout_frozen_replace'}


def need(condition, message):
    if not condition:
        raise ValueError(message)


def hash_obj(obj):
    return digest(canonical(obj))


def _hex(s):
    need(type(s) is str and HEX.fullmatch(s), 'exact SHA-256 required')
    return s


def _schema(conn, create=False):
    version = conn.execute('SELECT value FROM meta WHERE key=?',(MARKER,)).fetchone()
    objects = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE name LIKE 'rule_rollout_%'")}
    need((not version and not objects) or (version and version[0]=='1' and objects==OBJECTS),
         'incomplete rollout storage')
    if not version and create:
        for ddl in DDL:
            conn.execute(ddl)
        conn.execute('INSERT INTO meta VALUES(?,?)',(MARKER,'1'))
    return bool(version) or create


def _scope(p, store):
    return (p['org_id'],p['project_id'],p['registration_digest'],store)


def _corpus(value, kind):
    # Salt remains private and is never stored. Assertions have no code or regex,
    # only bounded literal checks. No strings from the corpus enter the receipt.
    need(type(value) is dict and set(value)=={'schema','salt','cases'} and value['schema']==1 and type(value['schema']) is int,
         'invalid static corpus')
    _hex(value['salt'])
    cases=value['cases']
    need(type(cases) is list and 1<=len(cases)<=64 and len(canonical(value))<=128*1024, 'bounded corpus required')
    seen=set()
    for case in cases:
        need(type(case) is dict and case.get('kind') in ('contains','absent','exists','max_bytes'), 'unsupported static assertion')
        k=case['kind'];keys={'kind','path'}|({'literal'} if k in ('contains','absent') else {'limit'} if k=='max_bytes' else set())
        need(set(case)==keys,'invalid static assertion shape')
        lib._path(case['path'],kind)
        if k in ('contains','absent'):
            text=case['literal']
            need(type(text) is str and 0<len(text.encode('utf-8'))<=512,'invalid static literal')
        if k=='max_bytes':
            need(type(case['limit']) is int and 1<=case['limit']<=lib.MAX_FILE_BYTES,'invalid static byte limit')
        case_hash=hash_obj(case);need(case_hash not in seen,'duplicate assertion')
        seen.add(case_hash)
    return value


def _scores(bundle, corpus):
    files=bundle['files']; results=[]
    for c in corpus['cases']:
        k=c['kind']; s=files.get(c['path'])
        result=s is not None and (k=='exists' or k=='contains' and c['literal'] in s or
                    k=='absent' and c['literal'] not in s or k=='max_bytes' and len(s.encode('utf-8'))<=c.get('limit',0))
        results.append(bool(result))
    return {'passed':sum(results),'total':len(results)}


def _version(conn,pid,token,rule_id,version):
    sh=lib._scope(conn,pid,token)
    _,bundle,archived=lib._version_row(conn,pid,sh,rule_id,version)
    need(not archived,'rule version archived')
    refs=lib._profile_refs(conn,pid,sh,bundle,strict=True)
    m=bundle['manifest']
    ref={'id':m['id'],'version':m['version'],'kind':m['kind'],'manifest_digest':m['manifest_digest'],
         'dependencies_digest':hash_obj(refs)}
    return ref,bundle


def _comparison(conn,pid,token,rule_id,old,new,corpus):
    baseline,a=_version(conn,pid,token,rule_id,old)
    candidate,b=_version(conn,pid,token,rule_id,new)
    need(old!=new and baseline['kind']==candidate['kind'],'compare two distinct versions of the same rule kind')
    c=_corpus(corpus,baseline['kind'])
    return {'baseline':baseline,'candidate':candidate,
            'corpus_commitment':hash_obj([ENGINE,c]),'baseline_scores':_scores(a,c),'candidate_scores':_scores(b,c)}


def _audit_scope(org,pid,token):
    return {'org_id':org,'project_id':pid,'scope_token':token}


def _audit_event(receipt):
    b=receipt['body']
    return {'event_id':receipt['receipt_digest'],'actor_id':b['reviewer_id'],'actor_role':b['reviewer_role'],
            'action':'receipt.attach','target_kind':'receipt','target_id':b['review_digest'],'outcome':'committed'}


def _stored(conn,row,scope):
    try:
        r=load(row['receipt'].encode('ascii')); b=r['body']; plan=b['plan']
        fields={'schema','review_digest','plan','reviewer_id','reviewer_role','reviewer_access_epoch','key_id'}
        need(set(r)=={'body','signature','receipt_digest'} and set(b)==fields and b['schema']==SCHEMA and
             canonical(r).decode('ascii')==row['receipt'] and r['receipt_digest']==row['receipt_digest']==hash_obj([b,r['signature']]) and
             b['review_digest']==row['review_digest']==hash_obj(plan) and
             re.fullmatch(r'[a-f0-9]{128}',r['signature']) and _hex(b['key_id']) and
             plan['operation']==row['decision'] and tuple(plan[k] for k in ('org_id','project_id','registration','store'))==
             tuple(row[k] for k in ('org_id','project_id','registration','store')) and
             b['reviewer_id']!=plan['operator_id'],'rollout receipt differs')
        normalized=audit_ledger._scope(scope); stream=audit_ledger._stream_id(normalized)
        event=conn.execute('SELECT * FROM audit_ledger_events WHERE stream_id=? AND event_id=?',
                           (stream,r['receipt_digest'])).fetchone()
        need(event is not None,'rollout audit event missing')
        rec=audit_ledger._row_record(event,normalized)
        need(rec['event']==_audit_event(r),'rollout audit event differs')
        audit_ledger._check_record(rec,normalized,rec['seq'],audit_ledger._hash_at(conn,normalized,rec['seq']-1))
        return r
    except (AttributeError, KeyError, TypeError, UnicodeError):
        raise ValueError('invalid rollout storage') from None


def _head(conn,p,token,store,rule_id):
    if not _schema(conn):return None
    scope=_audit_scope(p['org_id'],p['project_id'],token)
    rows=conn.execute("SELECT * FROM rule_rollout_records WHERE org_id=? AND project_id=? AND registration=? AND store=? AND decision!='compare' ORDER BY seq DESC",_scope(p,store))
    for row in rows:
        rec=_stored(conn,row,scope)
        if rec['body']['plan']['comparison']['candidate']['id']==rule_id:
            return rec
    return None


def _plan(conn,p,token,store,operation,comparison,head,access_epoch):
    need(operation in ('compare','recommend','rollback'),'unsupported local operation')
    current=head['body']['plan']['comparison'] if head else None
    if operation!='compare':
        if current is not None:
            need(current['candidate']==comparison['baseline'],'current recommendation or rule dependency changed')
        if operation=='rollback':
            need(current is not None and current['baseline']==comparison['candidate'],'rollback target must be exact previous reference')
            # Use exactly the original frozen input; no cherry-picking easier tests.
            need(current['corpus_commitment']==comparison['corpus_commitment'],'rollback corpus changed')
        else:
            need(lib._version(comparison['candidate']['version'])>lib._version(comparison['baseline']['version']),
                 'recommend a higher immutable version, or explicitly rollback')
    return {'schema':SCHEMA,'engine':ENGINE,'org_id':p['org_id'],'project_id':p['project_id'],
            'registration':p['registration_digest'],'store':store,'operator_id':p['actor_id'],'operator_role':p['role'],'operator_access_epoch':access_epoch,
            'operation':operation,'comparison':comparison,'expected_head':head['receipt_digest'] if head else None,
            'activation_performed':False,'execution_authorized':False,'provider_calls':0,'auto_charge':False,
            'runtime_quality_verified':False}


def preview(conn,credential,org,pid,token,operation,rule_id,old,new,corpus):
    with teams._snapshot(conn):
        p=teams.authorize_in_transaction(conn,credential,org,'review.submit',project_id=pid,scope_token=token)
        store=runtime_manifest._store_identity(conn)
        comparison=_comparison(conn,pid,token,rule_id,old,new,corpus)
        plan=_plan(conn,p,token,store,operation,comparison,_head(conn,p,token,store,rule_id),team_review_stamp.stamp(conn,p,credential))
        return {'plan':plan,'review_digest':hash_obj(plan)}


def _message(body):
    return b'AgentHQ/inert-rule-rollout/1\0'+canonical(body)


def _sign(body,key):
    exe=attest._openssl_path()
    with tempfile.TemporaryDirectory(prefix='hq-rollout-sign-') as home,attest._key_fd(key,True) as fd:
        der=attest._public_der(exe,home,fd,True)
        need(hashlib.sha256(der).hexdigest()==body['key_id'],'reviewer key differs from trusted pin')
        msg=Path(home)/'message';msg.write_bytes(_message(body))
        sig=attest._openssl(exe,home,['pkeyutl','-sign','-rawin','-inkey','/dev/fd/%d'%fd,'-passin','pass:','-in',str(msg)],fd=fd,limit=64)
        need(len(sig)==64,'Ed25519 signature required')
        return sig.hex()


def verify_signature(receipt,public_key,pinned_key_id,expected_review_digest):
    # Trusted local key identity and exact expected plan are supplied separately.
    # This is signature verification only, not historical execution attestation.
    need(type(receipt) is dict and set(receipt)=={'body','signature','receipt_digest'},'invalid signed receipt shape')
    b=receipt['body'];sig=receipt['signature']
    need(type(b) is dict and set(b)=={'schema','review_digest','plan','reviewer_id','reviewer_role','reviewer_access_epoch','key_id'} and
         type(b['plan']) is dict and type(sig) is str and b['schema']==SCHEMA and
         b['review_digest']==_hex(expected_review_digest)==hash_obj(b['plan']) and
         b['key_id']==_hex(pinned_key_id) and receipt['receipt_digest']==hash_obj([b,sig]) and
         re.fullmatch(r'[a-f0-9]{128}',sig),'invalid signed rollout receipt')
    exe=attest._openssl_path()
    with tempfile.TemporaryDirectory(prefix='hq-rollout-verify-') as home,attest._key_fd(public_key,False) as fd:
        der=attest._public_der(exe,home,fd,False)
        need(hashlib.sha256(der).hexdigest()==pinned_key_id,'verification key differs from trusted pin')
        msg=Path(home)/'message';msg.write_bytes(_message(b))
        key=Path(home)/'public.der';key.write_bytes(der)
        signature=Path(home)/'signature';signature.write_bytes(bytes.fromhex(sig))
        attest._openssl(exe,home,['pkeyutl','-verify','-rawin','-pubin','-keyform','DER','-inkey',str(key),
                                  '-sigfile',str(signature),'-in',str(msg)],limit=1024)
    return {'signature_valid':True,'runtime_quality_verified':False,'activation_performed':False}


def record(conn,credential,reviewer_credential,org,pid,token,operation,rule_id,old,new,corpus,reviewed_digest,
           private_key,public_key,pinned_key_id,*,approve=False):
    need(approve is True,'explicit reviewed local recommendation required')
    _hex(reviewed_digest);_hex(pinned_key_id)
    with teams._write(conn):
        p=teams.authorize_in_transaction(conn,credential,org,'review.submit',project_id=pid,scope_token=token)
        reviewer=teams.authorize_in_transaction(conn,reviewer_credential,org,'review.read',project_id=pid,scope_token=token)
        need(p['actor_id']!=reviewer['actor_id'],'independent reviewer required')
        store=runtime_manifest._store_identity(conn)
        comparison=_comparison(conn,pid,token,rule_id,old,new,corpus)
        scope=_audit_scope(org,pid,token)
        head=_head(conn,p,token,store,rule_id)
        operator_epoch=team_review_stamp.stamp(conn,p,credential)
        reviewer_epoch=team_review_stamp.stamp(conn,reviewer,reviewer_credential)
        _schema(conn,True)
        # Exact replay uses the original frozen plan; never re-apply a previous operation.
        row=conn.execute('SELECT * FROM rule_rollout_records WHERE review_digest=? AND org_id=? AND project_id=? AND registration=? AND store=?',
                         (reviewed_digest,*_scope(p,store))).fetchone()
        if row:
            receipt=_stored(conn,row,scope); b=receipt['body']; historic=b['plan']
            need(historic['comparison']==comparison and historic['operation']==operation and
                 historic['operator_id']==p['actor_id'] and historic['operator_role']==p['role'] and
                 historic['operator_access_epoch']==operator_epoch and
                 b['reviewer_id']==reviewer['actor_id'] and b['reviewer_role']==reviewer['role'] and
                 b['reviewer_access_epoch']==reviewer_epoch,'review replay differs')
            verify_signature(receipt,public_key,pinned_key_id,reviewed_digest)
            return {'receipt':receipt,'replayed':True,'current_recommendation_digest':head['receipt_digest'] if head else None}
        plan=_plan(conn,p,token,store,operation,comparison,head,operator_epoch)
        need(hmac.compare_digest(hash_obj(plan),reviewed_digest),'review or recommendation head changed')
        if operation!='compare':
            counts=comparison['candidate_scores']
            need(counts['passed']==counts['total'],'candidate static checks not all passing; record comparison instead')
        need(conn.execute('SELECT count(*) FROM rule_rollout_records WHERE org_id=? AND project_id=? AND registration=? AND store=?',
                          _scope(p,store)).fetchone()[0]<MAX_RECORDS,'scoped rollout receipt limit reached')
        teams.submit_review_in_transaction(conn,credential,org,pid,token,reviewed_digest)
        teams.decide_review_in_transaction(conn,reviewer_credential,org,pid,token,reviewed_digest,'accepted')
        body={'schema':SCHEMA,'review_digest':reviewed_digest,'plan':plan,'reviewer_id':reviewer['actor_id'],
              'reviewer_role':reviewer['role'],'reviewer_access_epoch':reviewer_epoch,'key_id':pinned_key_id}
        signature=_sign(body,private_key)
        receipt={'body':body,'signature':signature,'receipt_digest':hash_obj([body,signature])}
        verify_signature(receipt,public_key,pinned_key_id,reviewed_digest)
        conn.execute('INSERT INTO rule_rollout_records(review_digest,org_id,project_id,registration,store,decision,receipt,receipt_digest) VALUES(?,?,?,?,?,?,?,?)',
                     (reviewed_digest,*_scope(p,store),operation,canonical(receipt).decode('ascii'),receipt['receipt_digest']))
        audit_ledger.append_in_transaction(conn,scope,_audit_event(receipt))
        return {'receipt':receipt,'replayed':False,'current_recommendation_digest':
                receipt['receipt_digest'] if operation!='compare' else head['receipt_digest'] if head else None}


def _verify_cli(argv):
    p=team_cli_secrets.QuietParser(description='Verify a signed local rollout receipt independently of the DB.')
    p.add_argument('--receipt',required=True);p.add_argument('--public-key',required=True)
    p.add_argument('--key-id',required=True);p.add_argument('--review-digest',required=True)
    a=p.parse_args(argv)
    try:
        value=load(integration_events._read_fixture(a.receipt))
        receipt=value['receipt'] if type(value) is dict and 'receipt' in value else value
        print(json.dumps(verify_signature(receipt,a.public_key,a.key_id,a.review_digest),sort_keys=True));return 0
    except (OSError,ValueError,TypeError,KeyError):
        print('Local signature verification denied.',file=sys.stderr);return 2


def main(argv=None):
    argv=list(sys.argv[1:] if argv is None else argv)
    if argv[:1]==['verify-receipt']:
        return _verify_cli(argv[1:])
    p=team_cli_secrets.QuietParser(description=__doc__)
    p.add_argument('--db',required=True);p.add_argument('--org',required=True)
    p.add_argument('--project-id',required=True,type=int);team_cli_secrets.add_input_option(p)
    p.add_argument('--operation',choices=('compare','recommend','rollback'),required=True)
    p.add_argument('--rule-id',required=True);p.add_argument('--baseline',required=True);p.add_argument('--candidate',required=True)
    p.add_argument('--corpus',required=True,help='absolute local corpus JSON')
    sub=p.add_subparsers(dest='cmd',required=True);sub.add_parser('preview')
    r=sub.add_parser('record');r.add_argument('--review-digest',required=True);r.add_argument('--private-key',required=True)
    r.add_argument('--public-key',required=True);r.add_argument('--key-id',required=True);r.add_argument('--approve',action='store_true')
    a=p.parse_args(argv)
    try:
        db=Path(a.db);need(db.is_absolute() and db.is_file() and str(db.resolve(strict=True))==a.db,'existing exact DB required')
        corpus=load(integration_events._read_fixture(a.corpus))
        secrets=team_cli_secrets.read(pipe=a.secrets_stdin,reviewer=a.cmd=='record')
        token,actor=secrets[:2]
        with closing(sqlite3.connect(db.as_uri()+'?mode=rw',uri=True)) as conn:
            conn.row_factory=sqlite3.Row;conn.execute('PRAGMA foreign_keys=ON')
            args=(a.org,a.project_id,token,a.operation,a.rule_id,a.baseline,a.candidate,corpus)
            result=(preview(conn,actor,*args) if a.cmd=='preview' else
                    record(conn,actor,secrets[2],*args,a.review_digest,
                           a.private_key,a.public_key,a.key_id,approve=a.approve))
        print(json.dumps(result,sort_keys=True));return 0
    except (EOFError,OSError,ValueError,TypeError,sqlite3.Error):
        print('Local rule rollout denied; check exact review and scope.',file=sys.stderr);return 2


if __name__=='__main__':
    raise SystemExit(main())
