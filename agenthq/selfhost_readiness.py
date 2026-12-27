"""Explicit, redacted local deployment readiness. No provisioning or credentials."""
from contextlib import closing
import os,platform,shutil,sqlite3,sys,time
from . import core,providers,selfhost_backup

MODES=('solo','private','team')

def report(db,*,mode='solo',bundle=None,timeout=10):
    if mode not in MODES or type(timeout) is not int or not 1<=timeout<=120:
        raise ValueError('Choose solo/private/team and timeout 1–120 seconds')
    result={'schema':'agenthq.selfhost-readiness/1','mode':mode,'host':platform.system(),
            'checks':{},'scope':'local-read-only','public_listener_authorized':False,'external_access_verified':False,
            'runtime_verified':False,'automatic_install':False,
            'network_boundary_verified':False}
    checks=result['checks'];host=platform.system();checks['supported_host']='pass' if host in ('Darwin','Linux') else 'blocked'
    checks['python']='pass' if sys.version_info>=(3,8) else 'blocked'
    checks['git']='present' if shutil.which('git') else 'missing'
    checks['docker_cli']='present-not-runtime-verified' if shutil.which('docker') else 'missing'
    checks['xcode_cli']='present-not-sdk-verified' if host=='Darwin' and shutil.which('xcodebuild') else 'not-observed'
    checks['database']='unavailable';checks['private_storage']='unknown';checks['schema']='unknown';checks['restore_state']='unknown'
    # The shared provider catalog only inspects PATH. Never run a provider,
    # check tokens, or confuse a binary/adapter with authenticated access.
    result['agent_availability']=[{k:row[k] for k in
                                    ('provider','present','execution','authorization','model_access')}
                                  for row in providers.availability()]
    try:
        p=selfhost_backup._source_path(db);st=p.stat();parent=p.parent.stat()
        uid=getattr(os,'getuid',lambda:None)()
        protected=uid is not None and st.st_uid==uid and parent.st_uid==uid and not (st.st_mode&0o077 or parent.st_mode&0o077)
        for suffix in ('-wal','-shm','-journal'):
            try:
                x=os.stat(str(p)+suffix,follow_symlinks=False);protected=protected and x.st_uid==uid and not x.st_mode&0o077
            except FileNotFoundError:pass
        checks['private_storage']='pass' if protected else 'needs-owner-only-permissions'
        with closing(sqlite3.connect(p.as_uri()+'?mode=ro',uri=True,timeout=min(timeout,5))) as conn:
            conn.execute('PRAGMA query_only=ON')
            schema=selfhost_backup._check(conn,time.monotonic()+timeout);checks['schema']='current' if schema==core.SCHEMA_VERSION else 'migration-required'
            restore=conn.execute('SELECT value FROM meta WHERE key=?',(selfhost_backup.RESTORE_STATE,)).fetchone()
            checks['restore_state']='review-required' if restore else 'not-marked-restored'
            checks['database']='pass'
    except (OSError,ValueError,sqlite3.Error):pass
    checks['backup']='not-checked'
    if bundle is not None:
        try:selfhost_backup.inspect_backup(bundle,timeout=timeout);checks['backup']='integrity-pass-location-not-verified'
        except (OSError,ValueError,sqlite3.Error):checks['backup']='invalid-or-unavailable'
    checks['network_boundary']='trusted-loopback-only' if mode=='solo' else 'private-tls-auth-unverified' if mode=='private' else 'team-ingress-and-auth-unverified'
    result['local_ready']=all(checks[x]=='pass' for x in ('supported_host','python','database','private_storage')) and checks['schema']=='current' and checks['git']=='present' and checks['restore_state']=='not-marked-restored'
    result['mode_prerequisites_ready']=mode=='solo' and result['local_ready'] and checks['backup']!='invalid-or-unavailable'
    # This is a prerequisite diagnostic, not a successful deployment test.
    # Keep locally correct prerequisites separate from further acceptance.
    expected={'supported_host':'pass','python':'pass','git':'present','private_storage':'pass',
              'database':'pass','schema':'current','restore_state':'not-marked-restored'}
    result['blocking_prerequisites']=[{'check':key,'observed':checks[key],'required':value}
                                      for key,value in expected.items() if checks[key]!=value]
    if checks['backup']=='invalid-or-unavailable':
        result['blocking_prerequisites'].append({'check':'backup','observed':checks['backup'],
                                                'required':'integrity-pass-location-not-verified'})
    if mode!='solo':
        result['blocking_prerequisites'].append({'check':'network_boundary','observed':checks['network_boundary'],
                                                'required':'verified-intended-deployment-boundary'})
    result['remaining_runtime_checks']=['local-service-smoke','authorized-agent-execution','external-backup-restore']
    if mode!='solo': result['remaining_runtime_checks'].append('private-tls-client-authentication')
    if mode=='team': result['remaining_runtime_checks'].append('team-authenticated-ingress-and-role-revocation')
    result['mode_runtime_ready']=False
    result['external_backup_verified']=False
    result['agent_execution_verified']=False
    return result
