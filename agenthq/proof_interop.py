"""Unsigned in-toto JSON projections of existing, exact local proof evidence.

No new evidence ledger, signature, DSSE transport, SLSA level, release or
execution permission. Specification-derived original code (no vendoring):
https://github.com/in-toto/attestation/tree/e3812a5945cb419e3829a416ea7fbed3e725bae2/spec
Statement/v1, Test Result v0.1 and Simple Verification Result v0.2 (Apache-2.0).
"""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
import sys
from urllib.parse import urlsplit

from . import agent_cli, core, journey_gate, mission, proof_attestation as attest, qa_receipts, review_packet
from .review_reports import canonical, digest, load

STATEMENT='https://in-toto.io/Statement/v1'
TEST_RESULT='https://in-toto.io/attestation/test-result/v0.1'
SVR='https://in-toto.io/attestation/svr/v0.2'
SCHEMA='agenthq.proof-interoperability/v1'
VERIFIER='urn:agenthq:local-proof-interoperability:v1'
_SHA=re.compile(r'[a-f0-9]{64}\Z')
_GIT=re.compile(r'(?:[a-f0-9]{40}|[a-f0-9]{64})\Z')
_TIME=re.compile(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})\Z')
MAX_STATEMENT_BYTES=64*1024


class InteropError(ValueError):
    """Fixed safe diagnostics for local projection and strict JSON profile."""


def need(ok,msg='Invalid Agent HQ in-toto JSON profile'):
    if not ok:raise InteropError(msg)


def _keys(obj,required,optional=()):
    need(type(obj) is dict and set(required)<=set(obj)<=set(required)|set(optional))


def _text(value,limit=256):
    need(type(value) is str and 0<len(value)<=limit and all(c.isprintable() for c in value))
    return value


def _uri(value):
    _text(value,1024)
    try:
        u=urlsplit(value)
        need((u.scheme=='https' and bool(u.hostname) and u.username is None and u.password is None) or
             (u.scheme=='urn' and bool(u.path) and not u.netloc))
    except (ValueError,TypeError):raise InteropError('Invalid resource URI') from None
    # Validation only. This module does not resolve or fetch resource URIs.
    return value


def _sha(value):
    need(type(value) is str and _SHA.fullmatch(value),'Exact SHA-256 digest required');return value


def _git(value):
    need(type(value) is str and _GIT.fullmatch(value),'Exact Git object required');return value


def _timestamp(value):
    need(type(value) is str and _TIME.fullmatch(value),'Invalid verification timestamp')
    try:need(datetime.fromisoformat(value.replace('Z','+00:00')).tzinfo is not None)
    except ValueError:raise InteropError('Invalid verification timestamp') from None
    return value


def _descriptor(obj,*,subject=False):
    _keys(obj,(),('name','digest','uri','downloadLocation','mediaType'))
    need('digest' in obj if subject else ('digest' in obj or 'uri' in obj))
    if 'digest' in obj:
        d=obj['digest'];need(type(d) is dict and 1<=len(d)<=4)
        for k,v in d.items():
            if k=='sha256':_sha(v)
            elif k in ('gitCommit','gitTree','gitBlob','gitTag'):_git(v)
            else:raise InteropError('Unsupported digest algorithm in local profile')
    for key in ('uri','downloadLocation'):
        if key in obj:_uri(obj[key])
    for key in ('name','mediaType'):
        if key in obj:_text(obj[key])
    return obj


def _descriptors(values,*,subject=False,minimum=0):
    need(type(values) is list and minimum<=len(values)<=32)
    for d in values:_descriptor(d,subject=subject)
    names=[d['name'] for d in values if 'name' in d]
    need(len(names)==len(set(names)))
    return values


def _labels(values,maximum=32):
    need(type(values) is list and len(values)<=maximum)
    for item in values:_text(item)
    need(len(values)==len(set(values)))
    return values


def validate_statement(statement):
    """Validate the bounded HQ export profile, not all in-toto predicates.

    This is syntax/shape/consistency validation only; an unsigned external
    statement is not verified evidence. No resource fetch or execution.
    """
    _keys(statement,('_type','subject','predicateType','predicate'))
    need(statement['_type']==STATEMENT)
    _descriptors(statement['subject'],subject=True,minimum=1)
    typ,p=statement['predicateType'],statement['predicate']
    if typ==TEST_RESULT:
        _keys(p,('result','configuration'),('url','passedTests','warnedTests','failedTests'))
        need(p['result'] in ('PASSED','WARNED','FAILED'))
        _descriptors(p['configuration'],minimum=1)
        if 'url' in p:_uri(p['url'])
        groups=[_labels(p.get(k,[])) for k in ('passedTests','warnedTests','failedTests')]
        all_tests=[name for group in groups for name in group]
        # Stricter than generic spec: nonempty measured cohort, no overlap,
        # and a result consistent with the named observations.
        need(all_tests and len(all_tests)==len(set(all_tests)))
        passed,warned,failed=groups
        need((p['result']=='PASSED' and passed and not warned and not failed) or
             (p['result']=='WARNED' and warned and not failed) or
             (p['result']=='FAILED' and failed))
    elif typ==SVR:
        _keys(p,('verifier','timeCreated','properties'))
        _keys(p['verifier'],('id','policies'));_uri(p['verifier']['id']);_descriptors(p['verifier']['policies'])
        _timestamp(p['timeCreated']);need(bool(_labels(p['properties'])))
    else:raise InteropError('Unsupported in-toto predicate in local profile')
    need(len(canonical(statement))<=MAX_STATEMENT_BYTES)
    return statement


def _resource(name,value,algorithm='sha256'):
    return _descriptor(dict(name=name,digest={algorithm:value}))


def _statement(sha,typ,predicate):
    # The tested object is a Git commit, not a zip/binary or our source-manifest
    # hash. The latter is a separately named evidence resource in the wrapper.
    return validate_statement({'_type':STATEMENT,'subject':[_resource('agenthq-committed-source',_git(sha),'gitCommit')],
                               'predicateType':typ,'predicate':predicate})


def _test_statement(sha,config,passed,failed):
    return _statement(sha,TEST_RESULT,dict(result='FAILED' if failed else 'PASSED',configuration=config,
                                            passedTests=passed,warnedTests=[],failedTests=failed))


def _time_now():return datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00','Z')


def _native(conn,aid,subject,packet):
    c=review_packet.context(conn,aid);plan=load(c['checks_json'].encode());tests=packet['tests']
    need(tests['declared']==len(plan)==subject['declared_checks'] and tests['plan_sha256']==digest(canonical(plan)),
         'Native plan differs from inspected evidence')
    record=attest._proof_record(conn,aid)
    rows=[]
    if record is not None:
        need(record['sha']==subject['source_sha'] and record['passed'] in (0,1),'Exact native record unavailable')
        rows=mission._proof_rows(plan,load(record['results_json'].encode()),bool(record['passed']))
    need(len(rows)==len(tests['runs'])==subject['observed_checks'],'Native evidence count differs')
    passed=[];failed=[]
    for idx,row in enumerate(rows,1):
        run=tests['runs'][idx-1]
        need(run['command_sha256']==digest(canonical(row['argv'])) and run['output_sha256']==row.get('output_sha256')
             and run['exit_code']==row['exit_code'] and run['timed_out']==row['timed_out'] and
             run['output_truncated']==row.get('output_truncated',False),'Native runner evidence differs')
        # Historical legacy records without owned, observed direct EOF are
        # still native history, not a complete new interoperable observation.
        code=row['exit_code']
        if row.get('exit_scope') not in ('direct_child_eof','finite_direct_eof') or type(code) is not int or code<0 or row['timed_out'] or row.get('output_truncated',False):
            continue
        label='native-check-%02d'%idx
        (passed if code==0 and row['passed'] else failed).append(label)
    measured=len(passed)+len(failed);complete=bool(plan) and measured==len(plan)
    status=('fail' if failed else 'pass') if complete else 'incomplete'
    data=dict(planned_checks=len(plan),observed_checks=len(rows),measured_checks=measured,passed_checks=len(passed),
              failed_checks=len(failed),unmeasured_checks=len(plan)-measured,ledger_status=tests['status'],
              projection_status=status,plan_sha256=tests['plan_sha256'],unit='declared_native_check_invocation')
    if not complete:return data,None
    need(tests['status']==status and subject['tests_status']==status,'Native verdict differs from observed checks')
    config=[_resource('agenthq-native-check-plan',tests['plan_sha256'])]
    return data,_test_statement(subject['source_sha'],config,passed,failed)


def _case_counts(cases):
    return dict(planned_cases=len(cases),measured_cases=sum(x['status'] in ('pass','fail') for x in cases),
                passed_cases=sum(x['status']=='pass' for x in cases),failed_cases=sum(x['status']=='fail' for x in cases),
                incomplete_cases=sum(x['status']=='incomplete' for x in cases),
                planned_steps=sum(len(x['steps']) for x in cases),
                measured_steps=sum(s['status'] in ('pass','fail') for x in cases for s in x['steps']),
                incomplete_steps=sum(s['status']=='incomplete' for x in cases for s in x['steps']),
                not_run_steps=sum(s['status']=='not_run' for x in cases for s in x['steps']))


def _journey(conn,aid,subject,packet):
    gate=packet.get('journey_gate');needed=bool(gate and gate['required'])
    if not needed:return dict(required=False,binding='not_required',projection_status='not_applicable'),None
    attachment=packet['artifacts'].get('journey')
    if attachment is None:
        # Never choose an arbitrary newer or optional supplemental receipt.
        return dict(required=True,binding='not_bound',projection_status='incomplete'),None
    receipt=journey_gate.validate_receipt(conn,qa_receipts.lookup(conn,aid,attachment['receipt_id']),require_current=True)
    c=qa_receipts.context(conn,aid);policy=review_packet.policy_record(conn,c)
    journey_gate._match(receipt,policy)
    need(receipt['receipt_sha256']==attachment['receipt_sha256'] and receipt['head']==subject['source_sha'] and
         receipt['base']==subject['base_sha'] and gate['status']==receipt['result']['status'],
         'Required journey receipt differs from inspected proof')
    r=receipt['result'];cases=r['candidate']['cases'];baseline=r['baseline']['cases']
    candidate_counts=_case_counts(cases);base_counts=_case_counts(baseline)
    measured=bool(cases) and candidate_counts['measured_cases']==len(cases) and base_counts['measured_cases']==len(baseline)
    complete=measured and r['status'] in ('pass','fail')
    data=dict(required=True,binding='bound_local',projection_status=r['status'] if complete else 'incomplete',
              receipt_sha256=receipt['receipt_sha256'],manifest_sha256=receipt['manifest_sha256'],
              scenario_sha256=r['scenario_sha256'],candidate=candidate_counts,baseline=base_counts,
              unit='declared_candidate_browser_case')
    if not complete:return data,None
    # Use safe ordinal case IDs, not user-supplied scenario/step labels, target
    # text, URLs, paths or instructions. The manifest/semantic digest fixes
    # the complete ordered case set. An observed failing case may short-circuit
    # subsequent steps; the wrapper retains these unknown steps explicitly.
    passed=['journey-case-%02d'%n for n,x in enumerate(cases,1) if x['status']=='pass']
    failed=['journey-case-%02d'%n for n,x in enumerate(cases,1) if x['status']=='fail']
    need(('fail' if failed else 'pass')==r['status'],'Journey verdict differs from measured cases')
    config=[_resource('agenthq-reviewed-journey-manifest',receipt['manifest_sha256']),
            _resource('agenthq-journey-semantic-manifest',r['scenario_sha256'])]
    return data,_test_statement(receipt['head'],config,passed,failed)


def project(conn,project_id,scope_token,attempt_id,*,expect_evidence=None,allowed_project_ids=None):
    """Current registered point-in-time proof projection; no signature authority.

    Existing attestation inspection performs scope and immutable attempt/source
    recheck before any packet or receipt read. Only existing bound QA evidence
    is projected. It is not a general import/export authorization mechanism.
    """
    if expect_evidence is not None:_sha(expect_evidence)
    with attest._read(conn):
        subject=attest.inspect_evidence(conn,project_id,scope_token,attempt_id,allowed_project_ids=allowed_project_ids)
        need(expect_evidence is None or subject['evidence_digest']==expect_evidence,'Reviewed proof evidence changed')
        packet=review_packet.packet(conn,attempt_id)
        need(not packet['historical'] and packet['packet_sha256']==subject['packet_digest'] and
             packet['head']==subject['source_sha'],'Exact reviewed packet unavailable')
        native,native_statement=_native(conn,attempt_id,subject,packet)
        journey,journey_statement=_journey(conn,attempt_id,subject,packet)
        statements=[x for x in (native_statement,journey_statement) if x is not None]
        at=_time_now();positive=False
        if attest._passing(subject) and native['projection_status']=='pass' and (
                not journey['required'] or journey['projection_status']=='pass'):
            # Positive properties come from the same existing exact proof and
            # review predicate, never from generic optional receipt success.
            policy=review_packet.policy_record(conn,review_packet.context(conn,attempt_id))
            need(policy is not None,'Pinned review policy unavailable')
            policies=[_resource('agenthq-native-check-plan',native['plan_sha256']),
                      _resource('agenthq-reviewed-evidence-policy',digest(canonical(policy)))]
            properties=['AGENTHQ_CURRENT_EXACT_SOURCE_RECHECKED','AGENTHQ_NATIVE_DECLARED_CHECKS_PASSED','AGENTHQ_REVIEW_PACKET_PASSED']
            if journey['required']:properties.append('AGENTHQ_REQUIRED_JOURNEY_PASSED')
            if subject['human_acceptance']=='accepted':properties.append('AGENTHQ_HUMAN_ACCEPTANCE_RECORDED')
            statements.append(_statement(subject['source_sha'],SVR,
                dict(verifier=dict(id=VERIFIER,policies=policies),timeCreated=at,properties=properties)))
            positive=True
        # Re-observe exact source/proof after building even if caller owns the
        # same SQLite snapshot; no stale worktree or changed receipt is assumed.
        ending=attest.inspect_evidence(conn,project_id,scope_token,attempt_id,allowed_project_ids=allowed_project_ids)
        need(ending['evidence_digest']==subject['evidence_digest'],'Exact proof changed during projection')
        return dict(schema=SCHEMA,unsigned=True,transport='json_statements_not_dsse',observed_at=at,
                    source_manifest=_resource('agenthq-source-digest-v1-canonical-manifest',subject['source_digest']),
                    git_source=_resource('agenthq-committed-source',subject['source_sha'],'gitCommit'),
                    evidence_sha256=_sha(subject['evidence_digest']),packet_sha256=_sha(subject['packet_digest']),
                    # No local project/attempt/DB identity or raw reviewer fields.
                    local_packet_verdict=subject['verdict'],native=native,journey=journey,
                    positive_svr_projected=positive,statements=statements,
                    evidence_trust='unsigned_projection_of_local_observation',
                    signature_verified=False,release_authorized=False,model_evaluation_performed=False)


def read(db,cwd,attempt_id,*,expect_evidence=None,expect_registration=None,include_archived=False):
    """Explicit owner-local read of exact current registered root; no auto-register."""
    def observe(conn,where):
        root=agent_cli._selected_root(where,conn);p=agent_cli._project(conn,root);reg=agent_cli._registration_digest(conn,p)
        need(p['status'] in core.PROJECT_STATUSES and (p['status']!='archive' or include_archived is True),
             'Archived project requires explicit selection')
        if expect_registration is not None:
            need(_sha(expect_registration)==reg,'Project registration changed')
        bundle=project(conn,p['id'],p['scope_token'],attempt_id,expect_evidence=expect_evidence)
        # Internal local read fence only. Strip selection identity from export.
        return dict(project=dict(id=p['id'],status=p['status'],registration_digest=reg),bundle=bundle)
    return agent_cli._read_scoped(db,cwd,observe,recheck_status=True)['bundle']


def main(argv=None):
    p=argparse.ArgumentParser(description='Export unsigned in-toto JSON statements from existing owner-local proof; no signing or execution',allow_abbrev=False)
    p.add_argument('--db',help='Existing canonical owner workspace')
    p.add_argument('--attempt',required=True,type=int,help='Exact current reviewed attempt in current registered project')
    p.add_argument('--expect-evidence',help='Optional independently inspected proof subject digest')
    p.add_argument('--expect-registration',help='Optional agent brief/history registration digest')
    p.add_argument('--include-archived',action='store_true')
    args=p.parse_args(argv)
    try:
        out=read(args.db or core.db_path(),Path.cwd(),args.attempt,expect_evidence=args.expect_evidence,
                 expect_registration=args.expect_registration,include_archived=args.include_archived)
        print(json.dumps(out,ensure_ascii=True,sort_keys=True,allow_nan=False));return 0
    except (ValueError,TypeError,KeyError,OSError,RuntimeError,sqlite3.Error):
        # Never echo files, IDs, key material, raw commands or proof contents.
        print('Proof projection unavailable for the selected exact local scope and evidence.',file=sys.stderr)
        return 2


if __name__=='__main__':raise SystemExit(main())
