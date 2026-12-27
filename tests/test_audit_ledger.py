"""Synthetic SQLite audit ledger tests; no user DB, credentials or external service."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
import os
import sqlite3
import tempfile
import threading
import unittest

from agenthq import audit_ledger as a, core


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path=os.path.join(self.temp.name,'audit-fixture.db')
        self.db=core.connect(self.path)
        self.addCleanup(self.db.close)
        self.scope=self.project('sample')
        self.other=self.project('other')
        self.org={'org_id':'local','project_id':None,'scope_token':None}

    def project(self, name):
        pid=self.db.execute('INSERT INTO projects(slug,name) VALUES(?,?)',(name,name)).lastrowid
        self.db.commit()
        token=self.db.execute('SELECT scope_token FROM projects WHERE id=?',(pid,)).fetchone()[0]
        return {'org_id':'local','project_id':pid,'scope_token':token}

    @staticmethod
    def event(n=1, **change):
        return dict({'event_id':hashlib.sha256(str(n).encode()).hexdigest(),'actor_id':'local-owner',
                     'actor_role':'owner','action':'job.enqueue','target_kind':'job','target_id':n,
                     'outcome':'committed'}, **change)

    def append(self,n=1,scope=None,occurred_at=None,**change):
        return a.append(self.db,scope or self.scope,self.event(n,**change),occurred_at=occurred_at)

    def pages(self,anchor,scope=None,limit=2):
        result=[]
        cursor=0
        while True:
            page=a.export_page(self.db,scope or self.scope,after_seq=cursor,limit=limit,anchor=anchor)
            result.append(page)
            if page['complete']:
                return result
            cursor=page['next_after_seq']

    def drop_triggers(self):
        for row in self.db.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND name LIKE 'audit_ledger_%'").fetchall():
            self.db.execute('DROP TRIGGER '+row[0])
        self.db.commit()

    def test_append_scoped_event_replay_exact_role_timestamp(self):
        empty=a.anchor(self.db,self.scope)
        self.assertEqual(empty['head_seq'],0)
        self.assertEqual(a.verify_export([],empty)['events'],0)
        first=self.append(1,occurred_at=100)
        self.assertEqual(first['seq'],1)
        self.assertFalse(first['replayed'])
        self.assertTrue(self.append(1)['replayed'])  # implicit timestamp retry uses recorded time
        self.assertTrue(self.append(1,occurred_at=100)['replayed'])
        for changes in ({'actor_role':'admin'},{'actor_id':'another'},{'target_id':2},
                        {'outcome':'denied'},{'action':'job.claim'}):
            with self.assertRaisesRegex(a.AuditDenied,'already bound'):
                self.append(1,**changes)
        with self.assertRaisesRegex(a.AuditDenied,'already bound'):
            self.append(1,occurred_at=101)
        second=self.append(2,occurred_at=102)
        self.assertEqual(second['seq'],2)
        result=a.verify(self.db,self.scope)
        self.assertTrue(result['valid'])
        self.assertFalse(result['tamper_proof'])
        self.assertIsNone(result['externally_anchored_through'])
        self.assertEqual(result['anchor']['head_hash'],second['event_hash'])
        page=a.export_page(self.db,self.scope)
        self.assertEqual(page['events'][0]['occurred_at'],100)
        self.assertEqual(page['events'][0]['event']['actor_id'],'local-owner')
        self.assertNotIn(self.scope['scope_token'],a._canonical(page))
        self.assertEqual(page['events'][1]['previous_hash'],first['event_hash'])

    def test_strict_schema_no_body_secrets_or_arbitrary_actions(self):
        for changes in ({'body':'synthetic do not store'},{'actor_id':'test@example.invalid'},
                        {'actor_role':'root'},{'action':'run /tmp/script'}, {'target_id':'/tmp/path'},
                        {'target_kind':'anything'},{'outcome':'unverified_text'}, {'target_id':True},
                        {'event_id':'raw-not-an-opaque-digest'}, {'action':'mission.create'},
                        {'actor_id':self.scope['scope_token']}, {'event_id':self.scope['scope_token']}):
            with self.assertRaises(a.AuditDenied):
                self.append(1,**changes)
        for invalid in (True,-1,4102444801,float('inf')):
            with self.assertRaises(a.AuditDenied):
                self.append(1,occurred_at=invalid)
        self.assertEqual(a.anchor(self.db,self.scope)['head_seq'],0)
        with self.assertRaisesRegex(a.AuditDenied,'exact project stream'):
            self.append(1,scope=self.org)
        with self.assertRaisesRegex(a.AuditDenied,'outside exact'):
            self.append(1,action='project.update',target_kind='project',target_id=self.other['project_id'])
        with self.assertRaisesRegex(a.AuditDenied,'outside exact'):
            self.append(1,scope=self.org,action='organization.update',target_kind='organization',target_id='wrong')
        self.append(1,scope=self.org,action='organization.update',target_kind='organization',target_id='local')
        self.assertEqual(a.anchor(self.db,self.org)['head_seq'],1)
        self.assertEqual(a.anchor(self.db,self.scope)['head_seq'],0)

    def test_scope_and_org_binding_and_export_isolation(self):
        self.append(1,occurred_at=100)
        self.append(2,scope=self.other,occurred_at=101,actor_id='other-owner')
        with self.assertRaisesRegex(a.AuditDenied,'already bound'):
            self.append(1,scope=self.other,occurred_at=100)
        spoof=dict(self.scope,org_id='wrong-org')
        with self.assertRaisesRegex(a.AuditDenied,'another audit namespace'):
            self.append(3,scope=spoof)
        with self.assertRaisesRegex(a.AuditDenied,'another audit namespace'):
            a.export_page(self.db,spoof)
        stale=dict(self.scope,scope_token=self.other['scope_token'])
        with self.assertRaises((ValueError,RuntimeError)):
            self.append(4,scope=stale)
        with self.assertRaises((ValueError,RuntimeError)):
            a.anchor(self.db,stale)
        self.assertEqual([r['event']['actor_id'] for r in a.export_page(self.db,self.scope)['events']],['local-owner'])
        self.assertEqual([r['event']['actor_id'] for r in a.export_page(self.db,self.other)['events']],['other-owner'])
        with self.assertRaisesRegex(a.AuditDenied,'anchor scope'):
            a.export_page(self.db,self.other,anchor=a.anchor(self.db,self.scope))
        with self.assertRaisesRegex(a.AuditDenied,'anchor scope'):
            a.verify(self.db,self.other,trusted_anchor=a.anchor(self.db,self.scope))

    def test_project_rebind_and_reused_id_keep_independent_history(self):
        self.append(1,occurred_at=100)
        old=a.anchor(self.db,self.scope)
        pid=self.scope['project_id']
        self.db.execute('DELETE FROM projects WHERE id=?',(pid,))
        self.db.execute("INSERT INTO projects(id,slug,name) VALUES(?,'replacement','Replacement')",(pid,))
        token=self.db.execute('SELECT scope_token FROM projects WHERE id=?',(pid,)).fetchone()[0]
        self.db.commit()
        replacement=dict(self.scope,scope_token=token)
        self.assertNotEqual(token,self.scope['scope_token'])
        self.assertEqual(a.anchor(self.db,replacement)['head_seq'],0)
        self.assertEqual(a.anchor(self.db,self.scope),old)
        with self.assertRaises((ValueError,RuntimeError)):
            self.append(2,scope=self.scope)
        self.append(2,scope=replacement)
        self.assertNotEqual(a.anchor(self.db,replacement)['stream_id'],old['stream_id'])
        self.assertTrue(a.verify(self.db,self.scope,trusted_anchor=old)['valid'])
        self.assertEqual(a.verify_export(self.pages(old),old)['events'],1)

    def test_caller_transaction_rollback_atomic_with_actual_mutation(self):
        a.initialize(self.db)
        self.db.execute('BEGIN IMMEDIATE')
        seq=a.append_in_transaction(self.db,self.scope,self.event(),occurred_at=100)['seq']
        self.assertEqual(seq,1)
        self.db.execute('UPDATE projects SET name=? WHERE id=?',('not committed',self.scope['project_id']))
        with self.assertRaisesRegex(a.AuditDenied,'caller-owned'):
            self.append(2)
        self.db.rollback()
        self.assertEqual(a.anchor(self.db,self.scope)['head_seq'],0)
        self.assertEqual(self.db.execute('SELECT name FROM projects WHERE id=?',(self.scope['project_id'],)).fetchone()[0],'sample')
        self.db.execute('BEGIN IMMEDIATE')
        a.append_in_transaction(self.db,self.scope,self.event(),occurred_at=100)
        self.db.execute('UPDATE projects SET name=? WHERE id=?',('committed',self.scope['project_id']))
        self.db.commit()
        self.assertEqual(a.anchor(self.db,self.scope)['head_seq'],1)
        self.assertEqual(self.db.execute('SELECT name FROM projects WHERE id=?',(self.scope['project_id'],)).fetchone()[0],'committed')
        with self.assertRaisesRegex(a.AuditDenied,'write transaction'):
            a.append_in_transaction(self.db,self.scope,self.event(2))

    def test_database_append_only_guards_update_delete_replace_and_head_rewind(self):
        self.append()
        statements=("UPDATE audit_ledger_events SET occurred_at=2", "DELETE FROM audit_ledger_events",
                    "INSERT OR REPLACE INTO audit_ledger_events SELECT * FROM audit_ledger_events",
                    "INSERT OR REPLACE INTO audit_ledger_streams SELECT * FROM audit_ledger_streams",
                    "INSERT OR REPLACE INTO audit_ledger_project_bindings SELECT * FROM audit_ledger_project_bindings",
                    "DELETE FROM audit_ledger_streams", "DELETE FROM audit_ledger_project_bindings",
                    "UPDATE audit_ledger_streams SET head_seq=0",
                    "UPDATE audit_ledger_streams SET scope_json='{}'",
                    "UPDATE audit_ledger_project_bindings SET org_id='wrong'")
        for statement in statements:
            with self.subTest(statement=statement):
                with self.assertRaises(sqlite3.IntegrityError):
                    self.db.execute(statement)
                self.db.rollback()
        with self.assertRaises(sqlite3.OperationalError):
            self.db.execute('SELECT rowid FROM audit_ledger_events')
        self.assertEqual(a.anchor(self.db,self.scope)['head_seq'],1)

    def test_stable_pagination_prefix_and_external_anchor(self):
        for n in range(1,6):
            self.append(n,occurred_at=100+n)
        old=a.anchor(self.db,self.scope)
        first=a.export_page(self.db,self.scope,limit=2,anchor=old)
        self.append(6,occurred_at=106)
        self.append(7,occurred_at=107)
        pages=[first]
        while not pages[-1]['complete']:
            pages.append(a.export_page(self.db,self.scope,after_seq=pages[-1]['next_after_seq'],limit=2,anchor=old))
        self.assertEqual([p['next_after_seq'] for p in pages],[2,4,5])
        self.assertEqual(a.verify_export(pages,old)['events'],5)
        result=a.verify(self.db,self.scope,trusted_anchor=old)
        self.assertEqual(result['externally_anchored_through'],5)
        self.assertEqual(result['unanchored_suffix'],2)
        for invalid in (0,501,True):
            with self.assertRaises(a.AuditDenied):
                a.export_page(self.db,self.scope,limit=invalid)
        with self.assertRaises(a.AuditDenied):
            a.export_page(self.db,self.scope,after_seq=6,anchor=old)
        with self.assertRaises(a.AuditDenied):
            a.verify_export(pages[:-1],old)
        with self.assertRaises(a.AuditDenied):
            a.verify_export([pages[1],pages[0],pages[2]],old)
        with self.assertRaises(a.AuditDenied):
            a.verify_export(pages+[pages[-1]],old)
        altered=deepcopy(pages)
        altered[1]['events'][0]['event']['actor_role']='admin'
        with self.assertRaisesRegex(a.AuditDenied,'hash mismatch'):
            a.verify_export(altered,old)
        altered=deepcopy(pages)
        altered[0]['events'][0]['event']['payload']='secret'
        with self.assertRaises(a.AuditDenied):
            a.verify_export(altered,old)

    def test_tampering_early_event_and_missing_sequence_detected(self):
        for n in range(1,4):
            self.append(n,occurred_at=100+n)
        trusted=a.anchor(self.db,self.scope)
        self.drop_triggers()
        self.db.execute('UPDATE audit_ledger_events SET occurred_at=200 WHERE seq=1')
        self.db.commit()
        with self.assertRaisesRegex(a.AuditDenied,'hash mismatch'):
            a.verify(self.db,self.scope,trusted_anchor=trusted)
        self.db.execute('DELETE FROM audit_ledger_events WHERE seq=2')
        self.db.commit()
        with self.assertRaises(a.AuditDenied):
            a.verify(self.db,self.scope)

    def test_rewritten_valid_unanchored_history_rejected_by_external_anchor(self):
        for n in range(1,4):
            self.append(n,occurred_at=100+n)
        trusted=a.anchor(self.db,self.scope)
        self.drop_triggers()
        # Simulate the documented limitation: a DB owner can rewrite and rehash
        # an entire stream. This is intentionally a disposable fixture.
        previous=a._genesis(trusted['stream_id'])
        for n in range(1,4):
            event=self.event(n,actor_id='rewritten-owner')
            digest=a._record_hash(trusted['stream_id'],n,previous,100+n,event)
            self.db.execute('UPDATE audit_ledger_events SET event_json=?,previous_hash=?,event_hash=? WHERE seq=?',
                            (a._canonical(event),previous,digest,n))
            previous=digest
        self.db.execute('UPDATE audit_ledger_streams SET head_hash=?',(previous,))
        self.db.commit()
        a.initialize(self.db)  # attacker may also restore the guards
        self.assertTrue(a.verify(self.db,self.scope)['valid'])
        with self.assertRaisesRegex(a.AuditDenied,'does not match trusted anchor'):
            a.verify(self.db,self.scope,trusted_anchor=trusted)

    def test_rollback_to_earlier_valid_prefix_rejected_by_external_anchor(self):
        for n in range(1,3):
            self.append(n,occurred_at=100+n)
        trusted=a.anchor(self.db,self.scope)
        self.drop_triggers()
        first=self.db.execute('SELECT event_hash FROM audit_ledger_events WHERE seq=1').fetchone()[0]
        self.db.execute('DELETE FROM audit_ledger_events WHERE seq=2')
        self.db.execute('UPDATE audit_ledger_streams SET head_seq=1,head_hash=?',(first,))
        self.db.commit()
        self.assertTrue(a.verify(self.db,self.scope)['valid'])
        with self.assertRaisesRegex(a.AuditDenied,'truncated'):
            a.verify(self.db,self.scope,trusted_anchor=trusted)
        with self.assertRaises(a.AuditDenied):
            a.export_page(self.db,self.scope,anchor=trusted)

    def test_entire_stream_removed_and_partial_schema_fail_closed(self):
        self.append(1)
        trusted=a.anchor(self.db,self.scope)
        self.drop_triggers()
        self.db.execute('DELETE FROM audit_ledger_events')
        self.db.execute('DELETE FROM audit_ledger_streams')
        self.db.commit()
        self.assertEqual(a.anchor(self.db,self.scope)['head_seq'],0)
        with self.assertRaisesRegex(a.AuditDenied,'truncated'):
            a.verify(self.db,self.scope,trusted_anchor=trusted)
        self.db.execute('DROP TABLE audit_ledger_events')
        self.db.commit()
        with self.assertRaisesRegex(a.AuditDenied,'incomplete'):
            self.append(2)
        with self.assertRaisesRegex(a.AuditDenied,'incomplete'):
            a.verify(self.db,self.scope)

    def test_retention_selects_only_contiguous_prefix_and_keeps_history(self):
        for n,stamp in enumerate((100,101,300,99,400),1):
            self.append(n,occurred_at=stamp)
        plan=a.retention_plan(self.db,self.scope,before=200)
        self.assertFalse(plan['pruned'])
        self.assertEqual(plan['eligible_prefix_events'],2)
        self.assertEqual(plan['current_head']['head_seq'],5)
        archive=plan['archive_anchor']
        self.assertEqual(a.verify_export(self.pages(archive),archive)['events'],2)
        self.assertEqual(a.anchor(self.db,self.scope)['head_seq'],5)
        self.assertEqual(a.retention_plan(self.db,self.scope,before=100)['eligible_prefix_events'],0)

    def test_real_concurrent_connections_chain_and_replay(self):
        a.initialize(self.db)
        count=8
        barrier=threading.Barrier(count)
        def writer(i):
            conn=core.connect(self.path)
            try:
                barrier.wait(timeout=10)
                return a.append(conn,self.scope,self.event(i),occurred_at=100+i)
            finally:
                conn.close()
        with ThreadPoolExecutor(max_workers=count) as pool:
            futures=[pool.submit(writer,i+1) for i in range(count)]
            records=[f.result(timeout=15) for f in futures]
        self.assertCountEqual([row['seq'] for row in records],list(range(1,count+1)))
        self.assertTrue(a.verify(self.db,self.scope)['valid'])
        barrier=threading.Barrier(2)
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures=[pool.submit(writer,count+1) for _ in range(2)]
            replay=[f.result(timeout=15) for f in futures]
        self.assertEqual(replay[0]['seq'],replay[1]['seq'])
        self.assertCountEqual([r['replayed'] for r in replay],[True,False])
        anchor=a.anchor(self.db,self.scope)
        self.assertEqual(anchor['head_seq'],count+1)
        self.assertEqual(a.verify_export(self.pages(anchor),anchor)['events'],count+1)


if __name__=='__main__':
    unittest.main()
