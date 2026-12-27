"""Synthetic, local-only secret tests. No real credentials or keychain accesses."""
import contextlib
import hashlib
import io
import json
import os
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from agenthq import core, secret_registry as r, selfhost_backup


# Test values only, never persisted by the production module or fixture backend.
SYNTHETIC = b'fixture-secret-not-a-real-credential-2026'
WORKER = 'a' * 64
OTHER_WORKER = 'b' * 64
SLOT = 'OPENAI_API_KEY'


class MemoryFixture:
    """Test-only backend intentionally not shipped with the registry."""
    synthetic_fixture = True
    def __init__(self):
        self.identity = 'c' * 64
        self.values = {}
        self.reads = 0
        self.failure = None

    def binding_id(self):
        return self.identity

    def _read_for_child(self, reference):
        self.reads += 1
        if self.failure:
            raise self.failure
        return self.values[reference]


class SecretRegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='agenthq-secrets-tests-')
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name).resolve()
        self.db = self.directory / 'workspace.sqlite3'
        self.conn = core.connect(str(self.db))
        self.addCleanup(self.conn.close)
        self.project = self.conn.execute("INSERT INTO projects(slug,name) VALUES ('one','One')").lastrowid
        self.other = self.conn.execute("INSERT INTO projects(slug,name) VALUES ('two','Two')").lastrowid
        self.conn.commit()
        self.scope = self.conn.execute('SELECT scope_token FROM projects WHERE id=?', (self.project,)).fetchone()[0]
        self.other_scope = self.conn.execute('SELECT scope_token FROM projects WHERE id=?', (self.other,)).fetchone()[0]
        self.backend = MemoryFixture()
        self.receipt = self.directory / 'child-receipt.json'
        self.clock = mock.patch.object(r.time, 'time', return_value=1000)
        self.mock_time = self.clock.start()
        self.addCleanup(self.clock.stop)
        # The child independently validates the digest, no raw secret in args.
        expected = hashlib.sha256(SYNTHETIC).hexdigest()
        # Explicitly emit synthetic bytes to stdout+stderr: neither will reach HQ.
        script = """import hashlib,json,os,sys
value=os.environ.get('OPENAI_API_KEY','')
match=hashlib.sha256(value.encode()).hexdigest()==sys.argv[1]
allowed=sorted(k for k in os.environ if k not in ('LC_CTYPE','__CF_USER_TEXT_ENCODING'))
with open(sys.argv[2],'w') as f: json.dump({'match':match,'keys':allowed},f)
print(value); print(value,file=sys.stderr)
sys.exit(0 if match and allowed==['OPENAI_API_KEY','PATH'] else 2)"""
        self.argv = [str(Path(sys.executable).resolve()), '-I','-S','-B','-c', script, expected, str(self.receipt)]
        self.action = r.action_digest(self.argv, str(self.directory), 10)
        self.ref = self.register()

    def register(self, **kw):
        options = dict(project_id=self.project, scope_token=self.scope, slot=SLOT, backend=self.backend, allow_owner=True)
        options.update(kw)
        ref = r.register_reference(self.conn, **options)
        self.backend.values[ref] = SYNTHETIC
        return ref

    def grant_options(self, **kw):
        options = dict(reference_id=self.ref, project_id=self.project, scope_token=self.scope,
                       worker_id=WORKER, action=self.action, backend=self.backend, ttl=20)
        options.update(kw)
        return options

    def grant(self, **kw):
        options = self.grant_options(**kw)
        digest = r.review_grant(self.conn, **options)
        return r.approve_grant(self.conn, reviewed_digest=digest, allow_owner=True, **options)

    def launch(self, grant, conn=None, **kw):
        options = dict(grant_id=grant, project_id=self.project, scope_token=self.scope,
                       worker_id=WORKER, argv=self.argv, cwd=str(self.directory), backend=self.backend, timeout=10, allow_synthetic=True)
        options.update(kw)
        return r.launch_approved(conn or self.conn, **options)

    def state(self, grant):
        return self.conn.execute('SELECT state FROM secret_grants WHERE grant_id=?', (grant,)).fetchone()[0]

    def test_owner_review_exact_scope_one_shot(self):
        with self.assertRaisesRegex(r.SecretError, 'explicit_owner'):
            self.register(allow_owner=False)
        options = self.grant_options()
        digest = r.review_grant(self.conn, **options)
        with self.assertRaisesRegex(r.SecretError, 'explicit_owner'):
            r.approve_grant(self.conn, reviewed_digest=digest, allow_owner=False, **options)
        with self.assertRaisesRegex(r.SecretError, 'secret_review_changed'):
            r.approve_grant(self.conn, reviewed_digest=digest, allow_owner=True, **self.grant_options(worker_id=OTHER_WORKER))
        with self.assertRaisesRegex(r.SecretError, 'secret_review_changed'):
            r.approve_grant(self.conn, reviewed_digest=digest, allow_owner=True, **self.grant_options(ttl=30))
        grant = self.grant()
        with mock.patch.dict(os.environ, {'OPENAI_API_KEY': 'ambient-wrong', 'GITHUB_TOKEN':'ambient-wrong', 'CUSTOM_KEY':'ambient-wrong'}):
            with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertEqual(self.launch(grant), {'state':'exited','exit_code':0})
            self.assertEqual(out.getvalue() + err.getvalue(), '')
        self.assertEqual(json.loads(self.receipt.read_text()), {'match':True,'keys':['OPENAI_API_KEY','PATH']})
        self.assertEqual(self.state(grant), 'consumed')
        with self.assertRaisesRegex(r.SecretError, 'secret_grant_not_authorized'):
            self.launch(grant)
        self.assertEqual(self.backend.reads, 1)

    def test_group_denial_keeps_grant_consumed_and_reports_uncertain(self):
        # The fixture is a new reviewed finite, no-descendant child. Simulate
        # OS group-signal denial; never signal a host group in this test.
        grant=self.grant()
        with mock.patch.object(os,'killpg',side_effect=PermissionError()) as stop, \
             mock.patch.object(os,'kill',side_effect=AssertionError('no direct PID fallback')):
            with self.assertRaisesRegex(r.SecretError,'^secret_process_group_cleanup_unconfirmed$'):
                self.launch(grant)
            self.assertEqual(stop.call_count,1)
        self.assertEqual(self.state(grant),'consumed')
        self.assertEqual(self.backend.reads,1)
        self.assertEqual(json.loads(self.receipt.read_text()),{'match':True,'keys':['OPENAI_API_KEY','PATH']})
        with self.assertRaisesRegex(r.SecretError,'secret_grant_not_authorized'):
            self.launch(grant)
        self.assertEqual(self.backend.reads,1)

    def test_real_finite_fixture_with_simulated_owned_group_absence(self):
        # Actual grant, child invocation, receipt and direct-child observation;
        # the one group absence response alone is simulated to avoid a
        # platform-specific stop permission requirement. Not native proof.
        grant=self.grant()
        with mock.patch.object(os,'killpg',side_effect=ProcessLookupError()) as stop, \
             mock.patch.object(os,'kill',side_effect=AssertionError('no direct PID fallback')):
            self.assertEqual(self.launch(grant),{'state':'exited','exit_code':0})
            self.assertEqual(stop.call_count,1)
        self.assertEqual(self.state(grant),'consumed')
        self.assertEqual(self.backend.reads,1)
        self.assertEqual(json.loads(self.receipt.read_text()),{'match':True,'keys':['OPENAI_API_KEY','PATH']})

    def test_mismatch_worker_project_action_backend_never_reads(self):
        grant = self.grant()
        for options in [dict(worker_id=OTHER_WORKER), dict(project_id=self.other,scope_token=self.other_scope),
                        dict(argv=self.argv+['extra']), dict(cwd='/'), dict(timeout=9)]:
            with self.subTest(options=tuple(options)):
                with self.assertRaises(r.SecretError): self.launch(grant, **options)
        self.backend.identity = 'd'*64
        with self.assertRaisesRegex(r.SecretError,'secret_reference_not_authorized'):
            self.launch(grant)
        self.assertEqual(self.backend.reads, 0)
        self.assertEqual(self.state(grant), 'issued')

    def test_stale_rebind_and_database_copy(self):
        grant = self.grant()
        copy = self.directory/'copy.sqlite3'
        with contextlib.closing(sqlite3.connect(str(copy))) as dst:
            self.conn.backup(dst)
        with contextlib.closing(core.connect(str(copy))) as other_conn:
            with self.assertRaisesRegex(r.SecretError, 'secret_reference_not_authorized'):
                self.launch(grant, conn=other_conn)
            self.assertEqual(r.metadata(other_conn, project_id=self.project,scope_token=self.scope)[0]['state'], 'revoked-or-stale')
        self.conn.execute('UPDATE projects SET path=? WHERE id=?', (str(self.directory),self.project))
        self.conn.commit()
        with self.assertRaisesRegex(r.SecretError,'project_scope_changed'):
            self.launch(grant)
        new_scope = self.conn.execute('SELECT scope_token FROM projects WHERE id=?', (self.project,)).fetchone()[0]
        with self.assertRaisesRegex(r.SecretError,'secret_reference_not_authorized'):
            self.launch(grant,scope_token=new_scope)
        self.assertEqual(self.backend.reads,0)

    def test_expiry_clock_rollback_and_emergency_revoke(self):
        grant = self.grant()
        self.mock_time.return_value = 1020
        with self.assertRaisesRegex(r.SecretError,'secret_grant_expired'):
            self.launch(grant)
        self.mock_time.return_value = 1001
        with self.assertRaisesRegex(r.SecretError,'secret_clock_rollback'):
            self.launch(grant)
        self.assertTrue(r.revoke_grant(self.conn,grant,allow_owner=True))
        self.assertEqual(self.state(grant),'revoked')
        self.assertEqual(self.backend.reads,0)

    def test_revoke_reference_all_grants_and_no_upstream_deletion(self):
        first, second = self.grant(), self.grant()
        with self.assertRaisesRegex(r.SecretError,'explicit_owner'):
            r.revoke_reference(self.conn,self.ref)
        self.assertTrue(r.revoke_reference(self.conn,self.ref,allow_owner=True))
        self.assertFalse(r.revoke_reference(self.conn,self.ref,allow_owner=True))
        self.assertEqual([self.state(first),self.state(second)],['revoked','revoked'])
        self.assertIn(self.ref,self.backend.values)
        with self.assertRaisesRegex(r.SecretError,'secret_grant_not_authorized'):
            self.launch(first)
        self.assertEqual(self.backend.reads,0)

    def test_failed_backend_read_is_consumed_and_sanitized(self):
        grant = self.grant()
        self.backend.failure = RuntimeError(SYNTHETIC.decode())
        with self.assertRaisesRegex(r.SecretError,'^secret_backend_read_failed$') as error:
            self.launch(grant)
        self.assertNotIn(SYNTHETIC.decode(), str(error.exception))
        self.assertTrue(error.exception.__suppress_context__)
        self.assertEqual(self.state(grant),'consumed')
        self.backend.failure = None
        with self.assertRaisesRegex(r.SecretError,'secret_grant_not_authorized'):
            self.launch(grant)
        self.assertEqual(self.backend.reads,1)
        self.assertFalse(self.receipt.exists())

    def test_missing_empty_non_utf8_oversize_and_nul_values(self):
        for bad in (None, b'', b'\xff', b'\0x', b'x'*(r.MAX_SECRET_BYTES+1), 'text'):
            grant = self.grant()
            self.backend.values[self.ref] = bad
            with self.assertRaisesRegex(r.SecretError,'secret_backend_read_failed'):
                self.launch(grant)
            self.assertEqual(self.state(grant),'consumed')
        self.assertFalse(self.receipt.exists())

    def test_expiry_or_backend_change_during_read_no_child(self):
        original = self.backend._read_for_child
        def expire(ref):
            value = original(ref)
            self.mock_time.return_value = 1020
            return value
        grant = self.grant()
        with mock.patch.object(self.backend,'_read_for_child',side_effect=expire):
            with self.assertRaisesRegex(r.SecretError,'secret_grant_expired'):
                self.launch(grant)
        self.assertFalse(self.receipt.exists())
        self.assertEqual(self.state(grant),'consumed')
        self.mock_time.return_value = 1030
        grant = self.grant()
        def swap(ref):
            value = original(ref)
            self.backend.identity = 'f'*64
            return value
        with mock.patch.object(self.backend,'_read_for_child',side_effect=swap):
            with self.assertRaisesRegex(r.SecretError,'secret_reference_not_authorized'):
                self.launch(grant)
        self.assertFalse(self.receipt.exists())
        self.assertEqual(self.state(grant),'consumed')

    def test_process_spawn_error_never_leaks(self):
        grant = self.grant()
        with mock.patch.object(r.subprocess,'Popen',side_effect=OSError(SYNTHETIC.decode())):
            with self.assertRaisesRegex(r.SecretError,'^secret_process_start_failed$'):
                self.launch(grant)
        self.assertEqual(self.state(grant),'consumed')

    def test_concurrent_single_grant_one_launch(self):
        grant = self.grant()
        barrier = threading.Barrier(2)
        results=[]
        def run():
            with contextlib.closing(core.connect(str(self.db))) as conn:
                barrier.wait(timeout=3)
                try:
                    results.append(self.launch(grant,conn=conn)['state'])
                except r.SecretError as err:
                    results.append(str(err))
        workers=[threading.Thread(target=run) for _ in range(2)]
        for w in workers: w.start()
        for w in workers: w.join(15)
        self.assertEqual(sorted(results),['exited','secret_grant_not_authorized'])
        self.assertEqual(self.backend.reads,1)

    def test_metadata_and_sqlite_archive_no_secret_restore_fenced(self):
        grant = self.grant()
        self.launch(grant)
        pending = self.grant()
        metadata = r.metadata(self.conn,project_id=self.project,scope_token=self.scope)
        self.assertEqual(metadata,[{'slot':SLOT,'state':'registered','value':'••••••••'}])
        self.assertEqual(r.metadata(self.conn,project_id=self.other,scope_token=self.other_scope),[])
        raw = json.dumps(metadata,ensure_ascii=False).encode()
        for excluded in (SYNTHETIC,self.ref.encode(),grant.encode(),WORKER.encode(),self.action.encode(),self.backend.identity.encode()):
            self.assertNotIn(excluded,raw)
        for path in self.directory.glob('workspace.sqlite3*'):
            self.assertNotIn(SYNTHETIC,path.read_bytes())
        self.assertNotIn(SYNTHETIC.decode(),'\n'.join(self.conn.iterdump()))
        bundle = self.directory/'archive'
        dest = self.directory/'restored'
        selfhost_backup.create_backup(self.db,bundle)
        for path in bundle.iterdir(): self.assertNotIn(SYNTHETIC,path.read_bytes())
        selfhost_backup.restore_backup(bundle,dest,revoke=r.quarantine_after_restore_in_transaction)
        with contextlib.closing(core.connect(str(dest/selfhost_backup.DATABASE))) as restored:
            self.assertEqual(restored.execute("SELECT COUNT(*) FROM secret_references WHERE state='revoked'").fetchone()[0],1)
            self.assertEqual(restored.execute("SELECT COUNT(*) FROM secret_grants WHERE state='revoked'").fetchone()[0],2)
            with self.assertRaisesRegex(r.SecretError,'secret_grant_not_authorized'): self.launch(pending,conn=restored)
            self.assertEqual(r.metadata(restored,project_id=self.project,scope_token=self.scope)[0]['state'],'revoked-or-stale')
        self.assertEqual(self.state(pending),'issued')
        self.assertEqual(self.backend.reads,1)
        self.assertNotIn(SYNTHETIC,(dest/selfhost_backup.DATABASE).read_bytes())

    def test_restore_transaction_rollback_and_partial_schema(self):
        grant=self.grant()
        with self.assertRaisesRegex(r.SecretError,'restore_transaction_required'):
            r.quarantine_after_restore_in_transaction(self.conn)
        self.conn.execute('BEGIN IMMEDIATE')
        self.assertEqual(r.quarantine_after_restore_in_transaction(self.conn),2)
        self.assertTrue(self.conn.in_transaction)
        self.conn.rollback()
        self.assertEqual(self.state(grant),'issued')
        self.conn.execute("DELETE FROM meta WHERE key=?", (r.MARKER,))
        self.conn.commit()
        with self.assertRaisesRegex(r.SecretError,'secret_registry_schema_invalid'): r.migrate(self.conn)
        self.conn.execute('BEGIN IMMEDIATE')
        with self.assertRaisesRegex(r.SecretError,'secret_registry_schema_invalid'): r.quarantine_after_restore_in_transaction(self.conn)
        self.conn.rollback()

    def test_ambient_or_invalid_paths_and_unapproved_slot_denied(self):
        for slot in ('PATH','LD_PRELOAD','HOME','MUBERT_KEY',SYNTHETIC.decode()):
            with self.assertRaisesRegex(r.SecretError,'secret_slot_not_allowed'): self.register(slot=slot)
        for argv,cwd in ((['python3','-c','pass'],str(self.directory)), (self.argv,'.')):
            with self.assertRaisesRegex(r.SecretError,'absolute_process_paths_required'): r.action_digest(argv,cwd)
        grant=self.grant()
        wrong=self.directory/'not-keychain'
        with self.assertRaises(r.SecretError): r.DisposableMacKeychain(wrong)
        self.assertEqual(self.backend.reads,0)
        self.assertEqual(self.state(grant),'issued')

    def test_revoke_between_consume_and_read_wins(self):
        grant=self.grant()
        original=r._write
        calls=0
        @contextlib.contextmanager
        def fence(conn):
            nonlocal calls
            calls+=1
            step=calls
            with original(conn): yield
            if step==2:
                # Consume committed, then explicit owner revocation before read.
                with contextlib.closing(core.connect(str(self.db))) as other:
                    r.revoke_grant(other,grant,allow_owner=True)
        with mock.patch.object(r,'_write',side_effect=fence):
            with self.assertRaisesRegex(r.SecretError,'secret_grant_not_authorized'):
                self.launch(grant)
        self.assertEqual(self.state(grant),'revoked')
        self.assertEqual(self.backend.reads,0)

    def test_timeout_direct_child_killed_no_replay(self):
        argv=[str(Path(sys.executable).resolve()),'-I','-S','-B','-c','import time; time.sleep(20)']
        action=r.action_digest(argv,str(self.directory),1)
        grant=self.grant(action=action)
        self.assertEqual(self.launch(grant,argv=argv,timeout=1),{'state':'timeout','exit_code':None})
        self.assertEqual(self.state(grant),'consumed')
        with self.assertRaisesRegex(r.SecretError,'secret_grant_not_authorized'):
            self.launch(grant,argv=argv,timeout=1)
        self.assertEqual(self.backend.reads,1)

    def test_production_and_unverified_backend_blocked_before_read(self):
        grant=self.grant()
        with self.assertRaisesRegex(r.SecretError,'production_secret_delivery_blocked'):
            self.launch(grant,allow_synthetic=False)
        self.backend.synthetic_fixture=False
        with self.assertRaisesRegex(r.SecretError,'synthetic_backend_required'):
            self.launch(grant)
        self.assertEqual(self.backend.reads,0)
        self.assertEqual(self.state(grant),'issued')
        self.backend.synthetic_fixture=True
        self.backend.values[self.ref]=b'fictional-but-not-admitted-dummy-value'
        with self.assertRaisesRegex(r.SecretError,'only_known_synthetic_value_allowed'):
            self.launch(grant)
        self.assertEqual(self.state(grant),'consumed')
        self.assertFalse(self.receipt.exists())

    def test_mutable_executable_and_script_path_denied_content_fingerprint_changes(self):
        script=self.directory/'mutable-fixture'
        script.write_bytes(b'#!/bin/sh\nexit 0\n');script.chmod(0o700)
        before=script.stat();original=r._executable_identity(script)
        script.write_bytes(b'#!/bin/sh\nexit 1\n')
        os.utime(script,ns=(before.st_atime_ns,before.st_mtime_ns))
        after=r._executable_identity(script)
        self.assertEqual(original[4],after[4])
        self.assertEqual(original[5],after[5])
        self.assertNotEqual(original[-1],after[-1])
        exe=str(Path(sys.executable).resolve())
        for argv in ([str(script)],[exe,str(script)],[exe,'-c','pass'],[exe,'-I','-S','-B',str(script)]):
            with self.subTest(argv=argv),self.assertRaisesRegex(r.SecretError,'unsupported_synthetic_action'):
                r.action_digest(argv,str(self.directory),10)
        self.assertEqual(self.backend.reads,0)

    def _descendant_recipe(self,marker,child_delay,parent_delay):
        # Short-lived, owned synthetic grandchild. Writes only boolean dummy
        # presence, not credential data. It would survive old child.wait/kill.
        child="import os,sys,time,pathlib; time.sleep(float(sys.argv[2])); pathlib.Path(sys.argv[1]).write_text(str(bool(os.environ.get('OPENAI_API_KEY'))))"
        parent="import subprocess,sys,time; subprocess.Popen([sys.executable,'-I','-S','-B','-c',sys.argv[1],sys.argv[2],sys.argv[3]]); time.sleep(float(sys.argv[4]))"
        return [str(Path(sys.executable).resolve()),'-I','-S','-B','-c',parent,child,str(marker),str(child_delay),str(parent_delay)]

    def test_owned_group_cleanup_on_success_and_timeout(self):
        for parent_delay,child_delay,timeout,expected,wait in ((0,0.6,3,'exited',0.85),(20,1.8,1,'timeout',1.25)):
            with self.subTest(state=expected):
                marker=self.directory/('descendant-'+expected)
                argv=self._descendant_recipe(marker,child_delay,parent_delay)
                action=r.action_digest(argv,str(self.directory),timeout)
                grant=self.grant(action=action)
                result=self.launch(grant,argv=argv,timeout=timeout)
                self.assertEqual(result['state'],expected)
                time.sleep(wait)
                self.assertFalse(marker.exists(),'owned synthetic descendant escaped parent cleanup')
                self.assertEqual(self.state(grant),'consumed')

    def test_uncertain_group_cleanup_never_returns_success(self):
        grant=self.grant();original=r.runner._stop_group
        def uncertain(proc):
            original(proc)  # Test leaves no actual child behind.
            raise r.runner.RunnerError('Synthetic uncertain cleanup')
        with mock.patch.object(r.runner,'_stop_group',side_effect=uncertain):
            with self.assertRaisesRegex(r.SecretError,'^secret_process_group_cleanup_unconfirmed$'):
                self.launch(grant)
        self.assertEqual(self.state(grant),'consumed')

    def test_expiry_during_executable_recheck_does_not_spawn(self):
        grant=self.grant();original=r._executable_identity;calls=0
        def expire(program):
            nonlocal calls
            observed=original(program);calls+=1
            if calls==2:self.mock_time.return_value=1020
            return observed
        with mock.patch.object(r,'_executable_identity',side_effect=expire):
            with self.assertRaisesRegex(r.SecretError,'secret_grant_expired'):
                self.launch(grant)
        self.assertFalse(self.receipt.exists())
        self.assertEqual(self.state(grant),'consumed')

    @unittest.skipUnless(sys.platform == 'darwin','native macOS path checks only')
    def test_native_fixture_path_identity_without_opening_any_keychain(self):
        # Dummy bytes, not a Keychain and never opened through native APIs.
        with tempfile.TemporaryDirectory(prefix='agenthq-secret-fixture-') as tmp:
            path=Path(tmp)/'agenthq-test.keychain-db'
            path.write_bytes(b'not-a-keychain')
            path.chmod(0o600)
            backend=r.DisposableMacKeychain(path)
            same=backend.binding_id()
            grant=self.grant()
            with mock.patch.object(backend,'_read_for_child') as native_read:
                with self.assertRaisesRegex(r.SecretError,'synthetic_backend_required'):
                    self.launch(grant,backend=backend)
                native_read.assert_not_called()
            self.assertEqual(len(same),64)
            self.assertNotIn(str(path),same)
            moved=Path(tmp)/'old-file'
            path.rename(moved)
            path.write_bytes(b'not-a-keychain')
            path.chmod(0o600)
            with self.assertRaisesRegex(r.SecretError,'secret_backend_changed'):
                backend.binding_id()
            path.unlink()
            path.symlink_to(moved)
            with self.assertRaisesRegex(r.SecretError,'isolated_keychain_required'):
                r.DisposableMacKeychain(path)

    @unittest.skipUnless(sys.platform == 'darwin','native macOS symbols only')
    def test_native_symbols_load_without_opening_any_keychain(self):
        # No actual backend creation/open/unlock, no GUI or system settings.
        security,cf=r.DisposableMacKeychain._libraries()
        self.assertTrue(security.SecKeychainFindGenericPassword)
        self.assertTrue(cf.CFRelease)



class NativeAdapterContractTests(unittest.TestCase):
    """FFI-boundary tests use only fabricated native handles and dummy bytes.

    No Security.framework operation runs; no OS Keychain is created, opened,
    queried, unlocked, listed, changed or read by these tests.
    """
    def setUp(self):
        import ctypes
        from types import SimpleNamespace
        self.ctypes=ctypes
        tmp=tempfile.TemporaryDirectory(prefix='agenthq-secret-fixture-')
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/'agenthq-test.keychain-db'
        self.path.write_bytes(b'not-a-keychain');self.path.chmod(0o600)
        with mock.patch.object(r.sys,'platform','darwin'):
            self.backend=r.DisposableMacKeychain(self.path)
        self.account='f'*64
        self.value=ctypes.create_string_buffer(SYNTHETIC)
        self.events=[]
        self.get_result=0;self.suppress_result=0;self.restore_result=0
        self.open_result=0;self.open_handle=1234
        self.find_result=0;self.free_result=0
        self.data_length=len(SYNTHETIC);self.data_pointer=ctypes.addressof(self.value)
        self.free_exception=None
        self.failure_marker='excluded-fixture-error'
        self.security=SimpleNamespace(SecKeychainGetUserInteractionAllowed=self.get,
            SecKeychainSetUserInteractionAllowed=self.set,SecKeychainOpen=self.open,
            SecKeychainFindGenericPassword=self.find,SecKeychainItemFreeContent=self.free)
        self.cf=SimpleNamespace(CFRelease=self.release)
        patch=mock.patch.object(self.backend,'_libraries',return_value=(self.security,self.cf))
        self.libs=patch.start();self.addCleanup(patch.stop)

    def get(self,previous):
        self.events.append('get')
        previous._obj.value=1
        return self.get_result

    def set(self,enabled):
        self.events.append(('ui',enabled))
        return self.suppress_result if enabled==0 else self.restore_result

    def open(self,path,handle):
        self.events.append(('open',path))
        handle._obj.value=self.open_handle
        return self.open_result

    def find(self,handle,service_len,service,account_len,account,length,data,item):
        self.events.append(('find',handle.value,service_len,service,account_len,account,item))
        self.assertEqual(handle.value,self.open_handle)
        self.assertNotEqual(handle.value,0)
        length._obj.value=self.data_length
        data._obj.value=self.data_pointer
        return self.find_result

    def free(self,item,data):
        self.events.append(('free',data.value))
        if self.free_exception:raise self.free_exception
        return self.free_result

    def release(self,handle):
        self.events.append(('release',handle.value))

    def fail_closed(self):
        with self.assertRaisesRegex(r.SecretError,'^secret_backend_read_failed$') as caught:
            self.backend._read_for_child(self.account)
        self.assertNotIn(SYNTHETIC.decode(),str(caught.exception))
        self.assertNotIn(self.failure_marker,str(caught.exception))

    def test_explicit_path_service_account_handle_and_cleanup(self):
        self.assertEqual(self.backend._read_for_child(self.account),SYNTHETIC)
        self.assertEqual(self.events,['get',('ui',0),('open',os.fsencode(str(self.path))),
            ('find',1234,len(r._SERVICE),r._SERVICE,64,self.account.encode('ascii'),None),
            ('free',self.data_pointer),('release',1234),('ui',1)])

    def test_default_keychain_search_never_possible_on_open_failure_or_null_handle(self):
        for result,handle in ((0,0),(-1,0),(-1,1234)):
            with self.subTest(result=result,handle=handle):
                self.events.clear();self.open_result=result;self.open_handle=handle
                self.fail_closed()
                self.assertFalse(any(isinstance(x,tuple) and x[0]=='find' for x in self.events))
                self.assertEqual(self.events[-1],('ui',1))
                self.assertEqual(('release',1234) in self.events,handle==1234)

    def test_lookup_error_and_invalid_length_have_safe_cleanup(self):
        for result,length,pointer in ((-1,len(SYNTHETIC),self.data_pointer),
                (0,0,self.data_pointer),(0,r.MAX_SECRET_BYTES+1,self.data_pointer),
                (0,len(SYNTHETIC),0)):
            with self.subTest(result=result,length=length,pointer=bool(pointer)):
                self.events.clear();self.find_result=result;self.data_length=length
                self.data_pointer=pointer
                self.fail_closed()
                self.assertEqual(self.events[-2:],[('release',1234),('ui',1)])
                self.assertEqual(any(isinstance(x,tuple) and x[0]=='free' for x in self.events),bool(pointer))

    def test_failed_ui_suppression_never_opens_and_attempts_restore(self):
        self.suppress_result=-1;self.fail_closed()
        self.assertEqual(self.events,['get',('ui',0),('ui',1)])

    def test_failed_ui_state_read_never_open_or_set(self):
        self.get_result=-1;self.fail_closed()
        self.assertEqual(self.events,['get'])

    def test_failed_native_buffer_release_is_not_success(self):
        self.free_result=-1;self.fail_closed()
        self.assertEqual(self.events[-3:],[('free',self.data_pointer),('release',1234),('ui',1)])

    def test_native_cleanup_exception_still_releases_handle_and_restores_ui(self):
        self.free_exception=RuntimeError(self.failure_marker);self.fail_closed()
        self.assertEqual(self.events[-3:],[('free',self.data_pointer),('release',1234),('ui',1)])

    def test_failed_ui_restoration_never_returns_value(self):
        self.restore_result=-1;self.fail_closed()
        self.assertEqual(self.events[-3:],[('free',self.data_pointer),('release',1234),('ui',1)])

    def test_changed_backend_during_lookup_never_returns_value(self):
        lookup=self.find
        def replace(*args):
            val=lookup(*args)
            moved=self.path.with_name('dummy-original');self.path.rename(moved)
            self.path.write_bytes(b'not-a-keychain');self.path.chmod(0o600)
            return val
        self.security.SecKeychainFindGenericPassword=replace
        self.fail_closed()
        self.assertEqual(self.events[-3:],[('free',self.data_pointer),('release',1234),('ui',1)])

if __name__ == '__main__': unittest.main()
