"""Explicit POSIX resource-cap capability probe for fixed trusted child code.

This is NOT a worker sandbox or a provider executor. The synthetic workload
never forks, touches mapped pages, opens sockets, launches commands or reads
project data. CPU seconds and virtual address-space bytes are not a CPU share
or an RSS/process-tree quota. The production budget gate remains unchanged.
"""
import argparse
import hashlib
import json
import os
import secrets
from pathlib import Path
import signal
import subprocess
import sys
import tempfile

SCHEMA = 'agenthq.local-resource-probe/v1'
MIB = 1024 * 1024
WALL_SECONDS = 8
PROBE_BYTES = 4096
_BOOTSTRAP = r'''
import errno, json, mmap, resource, signal, sys

def emit(message):
    print(json.dumps(dict(message,probe_nonce=sys.argv[4]), sort_keys=True, separators=(',',':')), flush=True)

def set_exact(which, soft, hard):
    try:
        resource.setrlimit(which, (soft,hard))
        return list(resource.getrlimit(which)) == [soft,hard]
    except (ValueError,OSError,OverflowError):
        return False

def setup_failed(reason):
    emit({'phase':'blocked','reason':reason})
    sys.exit(0)

def map_only(n):
    # PRIVATE|ANONYMOUS, no page touches or physical-memory pressure.
    with mmap.mmap(-1,n,flags=mmap.MAP_PRIVATE|mmap.MAP_ANONYMOUS,
                   prot=mmap.PROT_READ|mmap.PROT_WRITE):
        pass

probe,soft,memory=sys.argv[1],int(sys.argv[2]),int(sys.argv[3])
if not set_exact(resource.RLIMIT_CORE,0,0):
    setup_failed('core_dump_limit_unavailable')
if probe=='cpu':
    if not hasattr(signal,'SIGXCPU') or not hasattr(resource,'RLIMIT_CPU'):
        setup_failed('cpu_limit_unavailable')
    signal.signal(signal.SIGXCPU,signal.SIG_DFL)
    if not set_exact(resource.RLIMIT_CPU,soft,soft+1):
        setup_failed('cpu_limit_refused_or_readback_mismatch')
    emit({'phase':'cpu_ready','soft':soft,'hard':soft+1})
    while True:
        pass
elif probe=='memory':
    if not hasattr(resource,'RLIMIT_AS') or not hasattr(mmap,'MAP_ANONYMOUS'):
        setup_failed('address_space_limit_unavailable')
    # Control is required: the same mapping must work before limiting. This
    # excludes existing tighter sandbox/OS limits and ordinary mapping failures.
    oversized=memory+4096
    try:
        map_only(oversized)
    except (OSError,MemoryError,ValueError,OverflowError):
        setup_failed('unrestricted_mapping_control_failed')
    if not set_exact(resource.RLIMIT_AS,memory,memory):
        setup_failed('address_space_limit_refused_or_readback_mismatch')
    try:
        map_only(4096)
    except (OSError,MemoryError,ValueError,OverflowError):
        setup_failed('small_mapping_control_failed')
    try:
        map_only(oversized)
    except OSError as exc:
        if exc.errno!=errno.ENOMEM:
            setup_failed('oversized_mapping_failed_for_other_reason')
        result='oversized_mapping_enomem'
    except MemoryError:
        result='oversized_mapping_memory_error'
    else:
        result='oversized_mapping_succeeded'
    emit({'phase':'memory_done','soft':memory,'hard':memory,
          'control_mapping_succeeded':True,'small_mapping_succeeded':True,'result':result})
else:
    setup_failed('unknown_fixed_probe')
'''
_CPU_READY = {'phase','soft','hard'}
_MEMORY_DONE = {'phase','soft','hard','control_mapping_succeeded','small_mapping_succeeded','result'}
_BLOCKED = frozenset(('core_dump_limit_unavailable','cpu_limit_unavailable','cpu_limit_refused_or_readback_mismatch',
    'address_space_limit_unavailable','unrestricted_mapping_control_failed','address_space_limit_refused_or_readback_mismatch',
    'small_mapping_control_failed','oversized_mapping_failed_for_other_reason','unknown_fixed_probe'))


def _need(ok,message):
    if not ok:
        raise ValueError(message)


def _hash(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=True).encode('ascii')).hexdigest()


def preview(*,cpu_seconds=1,address_space_mib=64):
    """Read-only fixed probe plan. Availability is not enforcement evidence."""
    _need(type(cpu_seconds) is int and cpu_seconds in (1,2),'probe CPU soft limit must be 1 or 2 seconds')
    _need(type(address_space_mib) is int and address_space_mib in (32,64,128),'probe AS limit must be 32, 64 or 128 MiB')
    platform_supported = os.name=='posix' and sys.platform.startswith(('darwin','linux'))
    doc = {'schema':SCHEMA,'cpu_soft_seconds':cpu_seconds,'cpu_hard_seconds':cpu_seconds+1,
           'address_space_bytes':address_space_mib*MIB,'wall_seconds_per_child':WALL_SECONDS,
           'max_anonymous_map_bytes':address_space_mib*MIB+PROBE_BYTES,
           'script_sha256':hashlib.sha256(_BOOTSTRAP.encode()).hexdigest(),
           'platform':sys.platform,'python_version':list(sys.version_info[:3]),
           'platform_supported':platform_supported,'mode':'fixed-synthetic-child-only'}
    return {'plan':doc,'reviewed_digest':_hash(doc),'executed':False}


def _blocked(reason):
    return {'status':'blocked','reason':reason,'enforcement_observed':False}


def _parse_output(output):
    if not isinstance(output,bytes) or len(output)>2048:
        return None
    try:
        lines=output.splitlines()
        if len(lines)!=1:
            return None
        def unique(pairs):
            d=dict(pairs)
            if len(d)!=len(pairs):
                raise ValueError('duplicate child field')
            return d
        def nonfinite(_):
            raise ValueError('non-finite child value')
        doc=json.loads(lines[0],object_pairs_hook=unique,parse_constant=nonfinite)
        return doc if isinstance(doc,dict) else None
    except (ValueError,UnicodeError,TypeError,RecursionError):
        return None


def _classify(mode, plan, result, nonce):
    doc=_parse_output(result.stdout)
    if not doc or result.stderr or doc.pop('probe_nonce',None)!=nonce:
        return _blocked('invalid_child_receipt')
    if result.returncode==0 and set(doc)=={'phase','reason'} and doc['phase']=='blocked' and isinstance(doc['reason'],str) and doc['reason'] in _BLOCKED:
        return _blocked(doc['reason'])
    if mode=='cpu':
        soft,hard=plan['cpu_soft_seconds'],plan['cpu_hard_seconds']
        if (set(doc)==_CPU_READY and doc['phase']=='cpu_ready' and type(doc['soft']) is int
                and type(doc['hard']) is int and (doc['soft'],doc['hard'])==(soft,hard)
                and hasattr(signal,'SIGXCPU') and result.returncode==-signal.SIGXCPU):
            return {'status':'observed','enforcement_observed':True,
                    'observation':'default_sigxcpu_termination_after_soft_cpu_limit',
                    'cpu_soft_seconds':soft,'cpu_hard_seconds_readback':hard}
        return _blocked('expected_cpu_limit_signal_not_observed')
    memory=plan['address_space_bytes']
    if (result.returncode!=0 or set(doc)!=_MEMORY_DONE or doc['phase']!='memory_done'
            or type(doc['soft']) is not int or type(doc['hard']) is not int
            or (doc['soft'],doc['hard'])!=(memory,memory)
            or doc['control_mapping_succeeded'] is not True or doc['small_mapping_succeeded'] is not True):
        return _blocked('exact_address_space_receipt_missing')
    if doc['result'] not in ('oversized_mapping_enomem','oversized_mapping_memory_error'):
        return _blocked('address_space_limit_not_observed')
    return {'status':'observed','enforcement_observed':True,'observation':doc['result'],
            'address_space_bytes':memory,'unrestricted_control_passed':True,
            'small_limited_control_passed':True}


def _run_one(mode,plan):
    # The module owns this one fixed no-fork child. No arbitrary argv, executable
    # or project cwd; never use preexec_fn (can deadlock in a threaded parent).
    nonce=secrets.token_hex(16)
    try:
        exe=str(Path(sys.executable).resolve(strict=True))
        argv=[exe,'-I','-S','-B','-c',_BOOTSTRAP,mode,str(plan['cpu_soft_seconds']),str(plan['address_space_bytes']),nonce]
        with tempfile.TemporaryDirectory(prefix='hq-resource-probe-') as directory:
            child=subprocess.run(argv,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                env={'LANG':'C','LC_ALL':'C'},cwd=directory,timeout=plan['wall_seconds_per_child'],
                check=False,close_fds=True)
    except subprocess.TimeoutExpired:
        # subprocess.run kills/waits only on its exact owned child on timeout.
        # A watchdog is a useful safety fence, not kernel CPU/memory proof.
        return _blocked('wall_watchdog_elapsed')
    except (OSError,ValueError):
        return _blocked('fixed_child_unavailable')
    return _classify(mode,plan,child,nonce)


def probe(*,reviewed_digest,allow_probe=False,cpu_seconds=1,address_space_mib=64):
    """Explicitly approved fixed negative controls, with no DB/provider writes."""
    _need(allow_probe is True,'explicit local resource probe approval required')
    reviewed=preview(cpu_seconds=cpu_seconds,address_space_mib=address_space_mib)
    _need(reviewed['reviewed_digest']==reviewed_digest,'resource probe changed after review')
    p=reviewed['plan']
    if p['platform_supported']:
        cpu=_run_one('cpu',p)
        memory=_run_one('memory',p)
    else:
        cpu=memory=_blocked('unsupported_platform')
    return {'schema':SCHEMA,'mode':p['mode'],'reviewed_digest':reviewed_digest,
            'cpu':dict(cpu,probe_sha256=p['script_sha256'],test_input={'soft_seconds':p['cpu_soft_seconds'],'hard_seconds':p['cpu_hard_seconds']}),
            'address_space':dict(memory,probe_sha256=p['script_sha256'],test_input={'address_space_bytes':p['address_space_bytes'],'oversized_map_bytes':p['max_anonymous_map_bytes']}),
            'worker_integration_enforced':False,'physical_ram_enforced':False,
            'process_tree_enforced':False,'cpu_share_enforced':False,
            'provider_executed':False}


def main(argv=None):
    p=argparse.ArgumentParser(prog='python3 -m agenthq.local_resource_probe',allow_abbrev=False)
    p.add_argument('--cpu-seconds',type=int,default=1)
    p.add_argument('--address-space-mib',type=int,default=64)
    sub=p.add_subparsers(dest='op',required=True)
    sub.add_parser('preview',allow_abbrev=False)
    run=sub.add_parser('probe',allow_abbrev=False)
    run.add_argument('--reviewed-digest',required=True)
    run.add_argument('--allow-probe',required=True,action='store_true')
    args=p.parse_args(argv)
    kw=dict(cpu_seconds=args.cpu_seconds,address_space_mib=args.address_space_mib)
    try:
        result=preview(**kw) if args.op=='preview' else probe(**kw,reviewed_digest=args.reviewed_digest,allow_probe=args.allow_probe)
    except ValueError as exc:
        p.exit(2,str(exc)+'\n')
    print(json.dumps(result,indent=2,sort_keys=True))
    # A blocked resource cap cannot silently become a passing CLI probe.
    return 0 if args.op=='preview' or (result['cpu']['enforcement_observed'] and result['address_space']['enforcement_observed']) else 1


if __name__=='__main__':
    raise SystemExit(main())
