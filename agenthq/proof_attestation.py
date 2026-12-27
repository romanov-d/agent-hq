"""Read-only exact-source proof metadata and portable Ed25519 attestations.

The local checker, human acceptance and signed observation are distinct. No
repository code runs, no workspace or proof writes, no external service calls.
An explicit local OpenSSL Ed25519 capability is required for signatures; no
shared-secret fallback and no compliance/release claim.
"""
import contextlib
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import time

from agenthq import (mission, planner, private_access, project_picker, proof,
                     review_packet, review_queue, runtime_manifest, workspace_snapshot as snapshot)

SCHEMA='agenthq.proof-attestation/v1'
SUBJECT='agenthq.proof-subject/v1'
SOURCE='agenthq.source-digest/v1'
_MAX_TTL=30*86400
_SHA=re.compile(r'[a-f0-9]{64}\Z')
_OID=re.compile(r'(?:[a-f0-9]{40}|[a-f0-9]{64})\Z')
_SIG=re.compile(r'[a-f0-9]{128}\Z')
_ED25519_DER=bytes.fromhex('302a300506032b6570032100')
_SUBJECT_FIELDS=set('schema project_id store_digest registration_digest mission_id task_id attempt_id base_sha source_sha tree_oid object_format source_digest file_count byte_count proof_digest packet_digest verdict tests_status declared_checks observed_checks proof_current human_acceptance human_acceptance_required dependencies_digest source_rechecked compliance_certificate evidence_digest'.split())
_EXPECTED_FIELDS={'project_id','registration_digest','source_sha','source_digest','proof_digest','evidence_digest'}


class AttestationError(ValueError):
    """Fixed safe denial; never expose paths, credentials, command or raw output."""


def _need(ok,msg):
    if not ok:raise AttestationError(msg)


def _canonical(value):
    try:return json.dumps(value,ensure_ascii=True,sort_keys=True,separators=(',',':'),allow_nan=False).encode('ascii')
    except (ValueError,TypeError,UnicodeError,RecursionError):raise AttestationError('Invalid attestation document') from None


def _hash(raw):return hashlib.sha256(raw).hexdigest()


def _digest(value):return _hash(_canonical(value))


def _hex(x):
    _need(type(x) is str and _SHA.fullmatch(x),'Exact SHA-256 digest required');return x


def _oid(x):
    _need(type(x) is str and _OID.fullmatch(x),'Exact Git object required');return x


def _int(x,lo=1,hi=2**63-1):
    _need(type(x) is int and lo<=x<=hi,'Invalid bounded attestation value');return x


@contextlib.contextmanager
def _read(conn):
    own=not conn.in_transaction
    if own:conn.execute('BEGIN')
    try:yield
    finally:
        if own:conn.rollback()


def _identity(path):
    r=path.stat();return (r.st_dev,r.st_ino)


def _source(repo,sha,budget):
    """Re-use bounded raw object validation; no checkout/archive/filter/export."""
    fmt=snapshot._git(repo,budget,'rev-parse','--show-object-format').decode('ascii').strip()
    _need(fmt in ('sha1','sha256'),'Unsupported Git object format')
    tree,records=snapshot._records(repo,_oid(sha),fmt,budget)
    files,data,total=snapshot._contents(repo,records,fmt,budget)
    del data
    manifest=dict(schema=SOURCE,object_format=fmt,source_sha=sha,tree_oid=tree,files=files)
    return dict(source_sha=sha,tree_oid=tree,object_format=fmt,source_digest=_digest(manifest),
                file_count=len(files),byte_count=total),files


def source_digest(repo,source_sha):
    """Independent committed source digest; does not assert clean checkout or tests."""
    try:
        root=proof._directory(os.fspath(repo));budget=proof._Budget(deadline=time.monotonic()+120)
        _need(snapshot._git(root,budget,'rev-parse','--show-toplevel')==os.fsencode(root)+b'\n','Exact Git root required')
        return _source(root,source_sha,budget)[0]
    except AttestationError:raise
    except (ValueError,OSError,RuntimeError,UnicodeError):raise AttestationError('Exact bounded source unavailable') from None


def _checkpoint(conn,pid,token,aid,budget):
    project_picker.require_scope(conn,pid,token)
    a=mission.get_attempt(conn,aid);t=mission.get_task(conn,a['task_id']);m=mission.get_mission(conn,a['mission_id'])
    _need(t['project_id']==pid and m['project_id']==pid and t['mission_id']==m['id'] and t['current_attempt_id']==aid,
          'Attempt unavailable or no longer current')
    _need(mission._attestation_binding_current(conn,m['id'],pid,token),
          'Mission proof registration unavailable or changed')
    repo,identity=snapshot._repo_row(conn,pid,token)
    _need(a['status'] in ('review','verified','failed') and t['status']==a['status'],'Exact terminal review checkpoint required')
    sha,base=_oid(a['checkpoint_sha']),_oid(m['base_sha']);tree=proof._directory(a['worktree'])
    name='m%d-t%d-a%d'%(m['id'],t['id'],aid);branch=b'refs/heads/agent-hq/'+name.encode('ascii')
    _need(tree.name==name and tree!=repo and repo not in tree.parents and tree not in repo.parents
          and (tree/'.git').is_file() and not (tree/'.git').is_symlink(),'Exact isolated attempt worktree required')
    git=lambda cwd,*args:snapshot._git(cwd,budget,*args)
    _need(git(repo,'rev-parse','--show-toplevel')==os.fsencode(repo)+b'\n','Repository root changed')
    groups=git(repo,'worktree','list','--porcelain','-z').split(b'\0\0')
    matches=[r.split(b'\0') for r in groups if r.split(b'\0',1)[0]==b'worktree '+os.fsencode(tree)]
    _need(len(matches)==1 and b'HEAD '+sha.encode('ascii') in matches[0] and b'branch '+branch in matches[0],
          'Registered checkpoint changed')
    _need(git(tree,'symbolic-ref','HEAD')==branch+b'\n','Checkpoint branch changed')
    def common(p):return (p/os.fsdecode(git(p,'rev-parse','--git-common-dir').rstrip(b'\n'))).resolve(strict=True)
    _need(common(repo)==common(tree),'Checkpoint belongs to another repository')
    _need(git(repo,'cat-file','-t',base)==b'commit\n','Pinned base unavailable')
    git(repo,'merge-base','--is-ancestor',base,sha)
    source,files=_source(repo,sha,budget)
    tree_identity=_identity(tree)
    # Raw bytes/index compare, not Git status, which may execute configured filters.
    snapshot._clean(tree,tree_identity,source['object_format'],budget,expected_files=files,expected_head=sha)
    _need(_identity(repo)==identity and _identity(tree)==tree_identity and git(tree,'symbolic-ref','HEAD')==branch+b'\n',
          'Registered source changed while observed')
    return repo,identity,t,a,m,source,(tree,tree_identity,files,branch)


def _proof_record(conn,aid):
    row=conn.execute('SELECT id,sha,passed,created_at,results_json FROM mission_evidence WHERE attempt_id=?',(aid,)).fetchone()
    return dict(row) if row else None


def _dependency_digest(conn,t,aid,pid,allowed,budget):
    _need(len(t['depends_on'])<=16,'Too many prerequisites for bounded attestation')
    # Reject foreign project before reading its proof/worktree. Authorization is
    # derived from the trusted owner policy, not from a submitted manifest.
    ids=[]
    for tid in t['depends_on']:
        row=conn.execute('SELECT m.project_id,m.id FROM mission_tasks t JOIN missions m ON m.id=t.mission_id WHERE t.id=?',(tid,)).fetchone()
        _need(row and row[0] in allowed,'Prerequisite project not authorized for inspection')
        token=private_access._project_scope(conn,row[0])
        _need(token is not None and mission._attestation_binding_current(conn,row[1],row[0],token),
              'Prerequisite proof registration unavailable or changed')
        ids.append((tid,row[0]))
    planner.validate_receipts(conn,t,aid)
    data=[]
    for tid,parent_pid in ids:
        parent=mission.get_task(conn,tid)
        _need(parent['proof_current'],'Prerequisite proof not current')
        token=private_access._project_scope(conn,parent_pid)
        _need(token is not None,'Prerequisite registration unavailable')
        parent_aid=parent['current_attempt_id']
        _,_,_,a,_,s,_=_checkpoint(conn,parent_pid,token,parent_aid,budget)
        p=_proof_record(conn,parent_aid)
        _need(p and p['sha']==a['checkpoint_sha'] and p['passed']==1,'Prerequisite proof changed')
        data.append(dict(task_id=tid,project_id=parent_pid,scope_digest=_digest([parent_pid,token]),
                         attempt_id=parent_aid,source_digest=s['source_digest'],proof_digest=_digest(p),
                         acceptance=review_queue.acceptance(conn,parent_aid)))
    # No foreign names, source files, raw proof rows or identifiers exported.
    return _digest(dict(direct=data,receipts=planner.dependency_receipts(conn,aid)))


def list_evidence(conn,project_id,scope_token,*,limit=20):
    """Safe DB candidates only. A recorded proof is NOT a source recheck."""
    _int(limit,1,100);_int(project_id)
    with _read(conn):
        project_picker.require_scope(conn,project_id,scope_token)
        if not mission._attestation_binding_schema(conn):
            return dict(project_id=project_id,items=[])
        rows=conn.execute("""SELECT m.id AS mission_id,t.id AS task_id,a.id AS attempt_id,a.checkpoint_sha AS source_sha,
          a.status AS attempt_status,t.status AS task_status,
          EXISTS(SELECT 1 FROM mission_evidence e WHERE e.attempt_id=a.id) AS proof_recorded,
          """+mission._proof_current('t')+""" AS proof_current FROM mission_attempts a
          JOIN mission_tasks t ON t.id=a.task_id JOIN missions m ON m.id=t.mission_id
          JOIN mission_attestation_bindings b ON b.mission_id=m.id AND b.project_id=m.project_id
          WHERE m.project_id=? AND b.scope_digest=? AND a.checkpoint_sha!='' AND a.id=(SELECT max(x.id) FROM mission_attempts x WHERE x.task_id=t.id)
          ORDER BY a.id DESC LIMIT ?""",(project_id,mission._attestation_scope_digest(project_id,scope_token),limit)).fetchall()
    out=[]
    for r in rows:
        item=dict(r);item['source_sha']=_oid(item['source_sha']);item['proof_recorded']=bool(item['proof_recorded'])
        item['proof_current']=bool(item['proof_current']);item['source_rechecked']=False;out.append(item)
    return dict(project_id=project_id,items=out)


def inspect_evidence(conn,project_id,scope_token,attempt_id,*,allowed_project_ids=None):
    """Exact safe projection from one current review checkpoint, no mutation."""
    _int(project_id);_int(attempt_id)
    allowed={project_id} if allowed_project_ids is None else set(allowed_project_ids)
    _need(project_id in allowed and all(type(x) is int and x>0 for x in allowed),'Project inspection grant required')
    try:
        with _read(conn):
            project_picker.require_scope(conn,project_id,scope_token)
            # Check ownership before any Git path or full packet access.
            owner=conn.execute('''SELECT m.project_id FROM mission_attempts a JOIN mission_tasks t ON t.id=a.task_id
                                  JOIN missions m ON m.id=t.mission_id WHERE a.id=?''',(attempt_id,)).fetchone()
            _need(owner and owner[0]==project_id,'Attempt unavailable in selected project')
            budget=proof._Budget(deadline=time.monotonic()+120)
            repo,identity,t,a,m,source,layout=_checkpoint(conn,project_id,scope_token,attempt_id,budget)
            deps=_dependency_digest(conn,t,attempt_id,project_id,allowed,budget)
            packet=review_packet.packet(conn,attempt_id)
            budget.check()
            rec=_proof_record(conn,attempt_id)
            acceptance=review_queue.acceptance(conn,attempt_id)
            required=False
            if planner.owns_mission(conn,m['id']):required=bool(planner._acceptance(conn,t['id'],attempt_id)[0])
            # Bind every raw evidence row and exact packet policy/attachment digest,
            # without copying paths, argv, runner output, findings, or actor text.
            review=review_queue._scope(conn,project_id,scope_token,attempt_id)
            rs=review_queue._state(conn,review)
            decisions=_digest(review_queue._records(conn,review,rs))
            pd=_digest(dict(proof=rec,checks=t['checks'],packet_digest=packet['packet_sha256'],
                            review_state_digest=rs,review_decisions_digest=decisions,
                            human_acceptance=acceptance,dependencies_digest=deps))
            tree,tree_identity,files,branch=layout
            snapshot._clean(tree,tree_identity,source['object_format'],budget,expected_files=files,expected_head=source['source_sha'])
            _need(snapshot._git(tree,budget,'symbolic-ref','HEAD')==branch+b'\n','Checkpoint changed during review inspection')
            store=runtime_manifest._store_identity(conn)
            registration=_digest(['agenthq/proof-registration/1',store,project_id,scope_token,str(repo),*identity])
            _need(_identity(repo)==identity,'Registered repository changed during inspection')
            body=dict(schema=SUBJECT,project_id=project_id,store_digest=store,registration_digest=registration,
                mission_id=m['id'],task_id=t['id'],attempt_id=attempt_id,base_sha=m['base_sha'],**source,
                proof_digest=pd,packet_digest=_hex(packet['packet_sha256']),verdict=packet['verdict'],
                tests_status=packet['tests']['status'],declared_checks=packet['tests']['declared'],
                observed_checks=len(packet['tests']['runs']),proof_current=bool(t['proof_current']),
                human_acceptance=acceptance,human_acceptance_required=required,dependencies_digest=deps,
                source_rechecked=True,compliance_certificate=False)
            body['evidence_digest']=_digest(body)
            return _validate_subject(body)
    except AttestationError:raise
    except (ValueError,OSError,RuntimeError,UnicodeError):raise AttestationError('Exact review/source/proof unavailable or changed') from None


def _validate_subject(s):
    _need(type(s) is dict and set(s)==_SUBJECT_FIELDS and s['schema']==SUBJECT,'Invalid proof subject')
    for k in ('project_id','mission_id','task_id','attempt_id'):_int(s[k])
    for k in ('base_sha','source_sha','tree_oid'):_oid(s[k])
    for k in ('store_digest','registration_digest','source_digest','proof_digest','packet_digest','dependencies_digest','evidence_digest'):_hex(s[k])
    _need(s['object_format'] in ('sha1','sha256') and all(len(s[k])==(40 if s['object_format']=='sha1' else 64) for k in ('base_sha','source_sha','tree_oid')),'Invalid Git object format')
    _int(s['file_count'],0,snapshot.MAX_FILES);_int(s['byte_count'],0,snapshot.MAX_TREE_BYTES)
    _int(s['declared_checks'],0,16);_int(s['observed_checks'],0,s['declared_checks'])
    _need(s['verdict'] in ('pass','fail','incomplete') and s['tests_status'] in ('pass','fail','unknown') and
          s['human_acceptance'] in ('unknown','accepted','changes') and type(s['human_acceptance_required']) is bool and
          type(s['proof_current']) is bool and s['source_rechecked'] is True and s['compliance_certificate'] is False,
          'Invalid proof status')
    _need(s['evidence_digest']==_digest({k:v for k,v in s.items() if k!='evidence_digest'}),'Proof subject digest mismatch')
    return s


def expected_subject(subject):
    """Independent expected identity for a subsequent attestation verification."""
    s=_validate_subject(subject)
    return {k:s[k] for k in _EXPECTED_FIELDS}


def _passing(s):
    return (s['verdict']=='pass' and s['tests_status']=='pass' and s['proof_current'] and
            s['declared_checks']>0 and s['observed_checks']==s['declared_checks'])


def _openssl_path(value=None):
    if value is None:
        value=shutil.which('openssl',path=os.pathsep.join(('/opt/homebrew/bin','/usr/local/bin',os.defpath)))
    _need(value is not None,'Local OpenSSL Ed25519 capability required')
    p=Path(value)
    _need(p.is_absolute(),'Explicit absolute OpenSSL path required')
    p=p.resolve(strict=True)
    _need(p.is_file() and os.access(str(p),os.X_OK),'Local OpenSSL unavailable')
    return str(p)


def _openssl(exe,home,args,*,fd=None,limit=8192):
    env={'PATH':os.defpath,'HOME':str(home),'TMPDIR':str(home),'LC_ALL':'C','OPENSSL_CONF':os.devnull}
    try:
        if fd is not None:os.lseek(fd,0,os.SEEK_SET)
        r=subprocess.run([exe,*args],cwd=str(home),env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL,timeout=10,pass_fds=() if fd is None else (fd,))
        _need(r.returncode==0 and len(r.stdout)<=limit,'Local Ed25519 operation failed or unsupported')
        return r.stdout
    except (OSError,subprocess.TimeoutExpired):raise AttestationError('Local Ed25519 operation unavailable') from None


@contextlib.contextmanager
def _key_fd(value,private):
    if private:p,expected=private_access.private_file(value)
    else:
        p=Path(value);_need(p.is_absolute() and not p.is_symlink(),'Explicit regular public key required')
        expected=p.lstat();_need(stat.S_ISREG(expected.st_mode),'Regular public key required')
    fd=os.open(str(p),os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    try:
        s=os.fstat(fd)
        _need(stat.S_ISREG(s.st_mode) and (s.st_dev,s.st_ino)==(expected.st_dev,expected.st_ino) and 0<s.st_size<=8192,
              'Key file replaced or invalid')
        if private:_need(s.st_uid==os.getuid() and s.st_nlink==1 and s.st_mode&0o077==0,'Private key permissions changed')
        else:_need(s.st_uid in (0,os.getuid()) and s.st_mode&0o022==0,'Public verification key is writable by another user')
        yield fd
    finally:os.close(fd)


def _public_der(exe,home,fd,private):
    args=['pkey']+([] if private else ['-pubin'])+['-in','/dev/fd/%d'%fd,'-passin','pass:','-pubout','-outform','DER']
    der=_openssl(exe,home,args,fd=fd,limit=128)
    _need(len(der)==44 and der.startswith(_ED25519_DER),'Only Ed25519 SPKI keys supported')
    return der


def public_key_id(public_key,*,openssl_bin=None):
    """Pinned key identity, not a key taken from an untrusted envelope."""
    try:
        exe=_openssl_path(openssl_bin)
        with tempfile.TemporaryDirectory(prefix='hq-attest-key-') as home,_key_fd(public_key,False) as fd:
            return _hash(_public_der(exe,home,fd,False))
    except AttestationError:raise
    except (ValueError,OSError,RuntimeError):raise AttestationError('Public verification key unavailable') from None


def _clock(now):return _int(int(time.time()) if now is None else now,0,2**63-_MAX_TTL-1)


def _message(body):return b'AgentHQ/quality-attestation/1\0'+_canonical(body)


def issue(conn,project_id,scope_token,attempt_id,reviewed_evidence_digest,private_key,*,allowed_project_ids=None,
          allow_sign=False,ttl_seconds=86400,openssl_bin=None,now=None):
    """Explicit reviewed local signer; never writes DB, repository, or persistent key copies."""
    _need(allow_sign is True,'Explicit local signing approval required')
    ttl=_int(ttl_seconds,1,_MAX_TTL);expected=_hex(reviewed_evidence_digest)
    s=inspect_evidence(conn,project_id,scope_token,attempt_id,allowed_project_ids=allowed_project_ids)
    _need(hmac.compare_digest(s['evidence_digest'],expected),'Reviewed proof subject changed')
    _need(_passing(s),'Current passing declared proof and review packet required')
    try:
        exe=_openssl_path(openssl_bin)
        with tempfile.TemporaryDirectory(prefix='hq-attestation-') as home,_key_fd(private_key,True) as fd:
            der=_public_der(exe,home,fd,True);issued=_clock(now)
            body=dict(schema=SCHEMA,algorithm='ed25519',key_id=_hash(der),issued_at=issued,expires_at=issued+ttl,subject=s)
            msg=Path(home)/'message';msg.write_bytes(_message(body))
            sig=_openssl(exe,home,['pkeyutl','-sign','-rawin','-inkey','/dev/fd/%d'%fd,'-passin','pass:','-in',str(msg)],fd=fd,limit=64)
            _need(len(sig)==64,'Invalid Ed25519 signature')
        # Re-observe after signing; a signature is a snapshot observation, not a
        # continuous guarantee. Live verification always rechecks again.
        observed=inspect_evidence(conn,project_id,scope_token,attempt_id,allowed_project_ids=allowed_project_ids)
        _need(observed['evidence_digest']==expected,'Proof changed during signing')
        env=dict(body=body,signature=sig.hex());env['attestation_digest']=_digest(env)
        return env
    except AttestationError:raise
    except (ValueError,OSError,RuntimeError):raise AttestationError('Local signer unavailable or failed') from None


def _trust(policy):
    _need(type(policy) is dict and set(policy)=={'schema','key_id','key_revoked','revoked_attestation_digests'} and
          type(policy['schema']) is int and policy['schema']==1 and type(policy['key_revoked']) is bool,'Explicit verification trust policy required')
    _hex(policy['key_id']);r=policy['revoked_attestation_digests']
    _need(type(r) is list and len(r)<=10000 and all(type(x) is str and _SHA.fullmatch(x) for x in r) and len(r)==len(set(r)),
          'Invalid revocation policy')
    return policy


def _envelope(env):
    _need(type(env) is dict and set(env)=={'body','signature','attestation_digest'},'Invalid signed attestation')
    b=env['body'];sig=env['signature']
    _need(type(b) is dict and set(b)=={'schema','algorithm','key_id','issued_at','expires_at','subject'} and
          b['schema']==SCHEMA and b['algorithm']=='ed25519' and type(sig) is str and _SIG.fullmatch(sig),'Unsupported signed attestation')
    _hex(b['key_id']);issued=_int(b['issued_at'],0,2**63-_MAX_TTL-1);_int(b['expires_at'],issued+1,issued+_MAX_TTL)
    s=_validate_subject(b['subject']);_need(_passing(s),'Signed subject is not passing declared proof')
    _need(_hex(env['attestation_digest'])==_digest(dict(body=b,signature=sig)),'Attestation digest mismatch')
    return b,s


def verify_portable(envelope,public_key,trust_policy,expected,*,openssl_bin=None,now=None):
    """Independent signature/expected digest check. No DB and no current-state claim."""
    b,s=_envelope(envelope);policy=_trust(trust_policy)
    _need(type(expected) is dict and set(expected)==_EXPECTED_FIELDS,'Independent expected proof identity required')
    _int(expected['project_id']);_oid(expected['source_sha'])
    for k in _EXPECTED_FIELDS-{'project_id','source_sha'}:_hex(expected[k])
    _need(expected==expected_subject(s),'Expected source, registration or proof differs')
    _need(b['issued_at']<=_clock(now)<b['expires_at'],'Attestation expired or not yet valid')
    _need(not policy['key_revoked'] and policy['key_id']==b['key_id'] and envelope['attestation_digest'] not in policy['revoked_attestation_digests'],
          'Attestation or signing key revoked/untrusted')
    try:
        exe=_openssl_path(openssl_bin)
        with tempfile.TemporaryDirectory(prefix='hq-attest-verifier-') as home,_key_fd(public_key,False) as fd:
            der=_public_der(exe,home,fd,False)
            _need(_hash(der)==policy['key_id'],'Pinned public key mismatch')
            message=Path(home)/'message';message.write_bytes(_message(b))
            signature=Path(home)/'signature';signature.write_bytes(bytes.fromhex(envelope['signature']))
            pub=Path(home)/'public.der';pub.write_bytes(der)
            _openssl(exe,home,['pkeyutl','-verify','-rawin','-pubin','-keyform','DER','-inkey',str(pub),'-sigfile',str(signature),'-in',str(message)],limit=1024)
    except AttestationError:raise
    except (OSError,ValueError,RuntimeError):raise AttestationError('Portable signature verification failed') from None
    return dict(signature_valid=True,scope='portable_expected_digests',current=None,key_id=b['key_id'],
                trust_policy_digest=_digest(policy),attestation_digest=envelope['attestation_digest'],
                expected=expected_subject(s),verdict=s['verdict'],human_acceptance=s['human_acceptance'],compliance_certificate=False)


def verify_live(conn,project_id,scope_token,attempt_id,envelope,public_key,trust_policy,*,allowed_project_ids=None,openssl_bin=None,now=None):
    """Verify against a newly observed authorized exact checkpoint and proof."""
    actual=inspect_evidence(conn,project_id,scope_token,attempt_id,allowed_project_ids=allowed_project_ids)
    result=verify_portable(envelope,public_key,trust_policy,expected_subject(actual),openssl_bin=openssl_bin,now=now)
    _need(envelope['body']['subject']['attempt_id']==attempt_id,'Attempt differs from signed receipt')
    return dict(result,scope='live_local_observation',current=True)
