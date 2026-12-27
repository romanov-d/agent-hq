"""Synthetic offline receipts against actual mission/provider/billing SQLite ledgers."""
import copy
import hashlib
import tempfile
import time
import unittest
from pathlib import Path

from agenthq import core, mission, providers, tariff_catalog as t, usage_ledger, usage_normalization as u


def h(label):return hashlib.sha256(label.encode()).hexdigest()


def raw(**fields):
    values=dict.fromkeys(u._RAW_FIELDS);values.update(fields);return values


def token_sample():
    return raw(input_tokens=12000,output_tokens=2000,cache_read_tokens=4000,
        cache_write_total_tokens=7000,cache_write_30m_tokens=3000,cache_write_12h_tokens=4000,reasoning_output_tokens=400)


class UsageNormalizationTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.db=core.connect(str(Path(tmp.name)/'sample.sqlite'));self.addCleanup(self.db.close)
        self.pid,self.token=self.project('sample')
        self.other,self.other_token=self.project('other')
        self.mid,self.a=self.attempt(self.pid)
        self.now=int(time.time())

    def project(self,slug):
        pid=self.db.execute('INSERT INTO projects(slug,name) VALUES (?,?)',(slug,slug)).lastrowid;self.db.commit()
        return pid,self.db.execute('SELECT scope_token FROM projects WHERE id=?',(pid,)).fetchone()[0]

    def attempt(self,pid):
        mid=mission.create_mission(self.db,pid,'Fixture')['id'];mission.add_task(self.db,mid,'Task')
        return mid,mission.claim_next(self.db,mid,'fixture')

    def record(self,**changes):
        r=dict(issuer='openai',provider='codex',account_sha256=h('acct'),event_sha256=h('event'),request_sha256=h('request'),
          attempt_id=self.a['attempt_id'],scope='request',requested_model='user-alias',resolved_model='gpt-6.3-astra',service_tier='standard',region='global',
          billing_mode='api',usage_at=self.now-10,observed_at=self.now,modality='text',semantics='openai-inclusive-v1',usage=token_sample())
        r.update(changes);return r

    def bundle(self,*rows,source='normalized_provider_export',pid=None,token=None):
        return dict(schema=2,source=source,project_id=pid or self.pid,project_token=token or self.token,records=list(rows or (self.record(),)))

    def attach(self,*rows,source='normalized_provider_export',pid=None,token=None):
        b=self.bundle(*rows,source=source,pid=pid,token=token);return u.attach(self.db,b,u.digest(b),allow_import=True)

    def report(self,**kwargs):return u.report(self.db,self.pid,self.token,**kwargs)

    def test_normalization_and_unknown_zero(self):
        result=u.normalize_tokens('openai-inclusive-v1',token_sample());self.assertEqual(result['ordinary_input'],1000)
        self.assertEqual(result['input_total'],12000);self.assertEqual(result['reasoning_output'],400)
        r=u.normalize_tokens('anthropic-exclusive-v1',raw(input_tokens=1000,cache_read_tokens=500,cache_write_total_tokens=200,cache_write_5m_tokens=100,output_tokens=0))
        self.assertEqual((r['ordinary_input'],r['input_total'],r['cache_write_1h'],r['output_total']),(1000,1700,100,0));self.assertIsNone(r['reasoning_output'])
        r=u.normalize_tokens('openai-inclusive-v1',raw(input_tokens=10,output_tokens=0,cache_read_tokens=0,cache_write_total_tokens=0));self.assertEqual(r['ordinary_input'],10)
        for bad in (raw(input_tokens=-1),raw(input_tokens=True),raw(input_tokens=2,cache_read_tokens=3),raw(output_tokens=0,reasoning_output_tokens=1),raw(input_tokens=4,cache_write_1h_tokens=1),raw(input_tokens=4,cache_write_total_tokens=1,cache_write_30m_tokens=2)):
            with self.assertRaises(ValueError):u.normalize_tokens('openai-inclusive-v1',bad)
        r=u.normalize_tokens('openai-inclusive-v1',raw(input_tokens=10,output_tokens=0,cache_read_tokens=0,cache_write_total_tokens=2));self.assertIsNone(r['cache_write_12h']);self.assertEqual(r['cache_write_unspecified'],2)

    def test_exact_request_dedup_and_atomic_conflict(self):
        b=self.bundle();d=u.digest(b)
        with self.assertRaises(ValueError):u.attach(self.db,b,d)
        with self.assertRaises(ValueError):u.attach(self.db,b,h('wrong'),allow_import=True)
        self.assertEqual(self.attach()['added'],1)
        self.assertEqual(self.attach(self.record(event_sha256=h('new-export'),observed_at=self.now+1))['skipped'],1)
        self.assertEqual(self.attach(self.record(request_sha256=h('request2'),event_sha256=h('event2')))['added'],1)
        self.assertEqual(self.report()['normalized_provider_export']['requests']['fields']['input_total']['reported_subset_sum'],24000)
        with self.assertRaises(ValueError):self.attach(self.record(request_sha256=h('request3'),event_sha256=h('fresh')),self.record(request_sha256=h('different'),event_sha256=h('event2')))
        self.assertEqual(len(u.list_receipts(self.db,self.pid,self.token)),2)
        with self.assertRaises(ValueError):self.attach(self.record(usage=raw(input_tokens=80)))
        _,other_a=self.attempt(self.other)
        with self.assertRaises(ValueError):self.attach(self.record(attempt_id=other_a['attempt_id']))
        with self.assertRaises(ValueError):self.attach(self.record(attempt_id=other_a['attempt_id']),pid=self.other,token=self.other_token)
        self.assertEqual(u.report(self.db,self.other,self.other_token)['normalized_provider_export']['requests']['receipts'],0)

    def test_distinct_lanes_native_legacy_fixture_and_time(self):
        providers.record_run(self.db,self.a,None,dict(session_id='fixture',outcome='completed',events=2,observed_terminal=True,
            native_usage=dict(input_tokens=10,output_tokens=5,cached_input_tokens=3,reasoning_output_tokens=1)))
        legacy=dict(schema=1,source='normalized_provider_export',project_id=self.pid,project_token=self.token,records=[dict(receipt_sha256=h('legacy'),provider='openai',attempt_id=self.a['attempt_id'],reported_at=self.now-10,input_tokens=10,output_tokens=5,cached_input_tokens=3,cost_usd_micros=None)])
        usage_ledger.attach(self.db,legacy,usage_ledger.digest(legacy));self.attach();self.attach(source='synthetic_fixture')
        self.attach(self.record(scope='attempt_aggregate',request_sha256=None,event_sha256=h('aggregate')))
        result=self.report();self.assertEqual(result['native_reported']['fields']['input_total']['reported_subset_sum'],10)
        self.assertEqual(result['legacy_operator_import']['fields']['input_total']['reported_subset_sum'],10)
        self.assertEqual(result['normalized_provider_export']['requests']['fields']['input_total']['reported_subset_sum'],12000)
        self.assertEqual(result['normalized_provider_export']['attempt_aggregates']['receipts'],1)
        self.assertEqual(result['synthetic_fixture']['requests']['receipts'],1);self.assertEqual(result['coverage']['overlap_attempts'],1)
        self.assertIsNone(result['total_tokens']);self.assertIsNone(result['total_cost_usd_micros']);self.assertFalse(result['authenticated_billing'])
        self.assertEqual(self.report(start_at=self.now-20,end_at=self.now-10)['normalized_provider_export']['requests']['receipts'],0)
        self.assertEqual(self.report(start_at=self.now-10,end_at=self.now-9)['normalized_provider_export']['requests']['receipts'],1)

    def test_mixed_account_lineage_withheld(self):
        self.attach(self.record(),self.record(event_sha256=h('another-event'),request_sha256=h('another-req'),account_sha256=h('another-account')))
        r=self.report()['normalized_provider_export']['requests'];self.assertEqual(r['excluded_overlapping_domain_receipts'],2)
        self.assertIsNone(r['fields']['input_total']['reported_subset_sum'])

    def test_rebound_scope_hides_old_and_rejects_reimport(self):
        self.attach();self.db.execute('UPDATE projects SET scope_token=? WHERE id=?',('a'*32,self.pid));self.db.commit()
        with self.assertRaises(Exception):self.report()
        r=u.report(self.db,self.pid,'a'*32);self.assertEqual(r['coverage']['scoped_attempts'],0)
        b=self.bundle(token='a'*32)
        with self.assertRaises(ValueError):u.attach(self.db,b,u.digest(b),allow_import=True)

    def line(self,**changes):
        r=dict(issuer='openai',account_sha256=h('acct'),line_sha256=h('line'),kind='api_net',unit='currency_micros',currency='USD',amount_micros=100000,
            period_start=self.now-20,period_end=self.now-5,allocation='exact_request',attempt_id=self.a['attempt_id'],request_sha256=h('request'))
        r.update(changes);return r

    def billing(self,*lines,source='provider_billing_export'):
        b=self.bundle(*lines,source=source);return u.attach_billing(self.db,b,u.billing_digest(b),allow_import=True)

    def link(self):return u.authorize_billing_account(self.db,self.pid,self.token,'openai',h('acct'),allow_link=True)

    def test_billing_scope_units_grant_exact_lineage_and_revoke(self):
        self.attach()
        with self.assertRaises(ValueError):self.billing(self.line())
        grant=self.link();self.assertFalse(grant['remote_api_connected'])
        with self.assertRaises(ValueError):self.billing(self.line(request_sha256=h('never-observed')))
        adjustment=self.line(kind='api_adjustment',line_sha256=h('refund'),amount_micros=-10000)
        subscription=self.line(kind='subscription_fee',line_sha256=h('subscription'),allocation='account_level',attempt_id=None,request_sha256=None,amount_micros=20000000)
        credits=self.line(kind='credit_used',line_sha256=h('credits'),unit='credit_unit_micros',currency=None,allocation='account_level',attempt_id=None,request_sha256=None,amount_micros=600000)
        self.assertEqual(self.billing(self.line(),adjustment,subscription,credits)['added'],4)
        self.assertEqual(self.billing(self.line())['skipped'],1)
        r=self.report()['billing'];self.assertFalse(r['authenticated_billing']);self.assertEqual(len(r['provider_reported']),4)
        amounts={x['kind']:x['reported_subset_sum'] for x in r['provider_reported']};self.assertEqual(amounts['api_adjustment'],-10000)
        self.assertEqual(amounts['subscription_fee'],20000000);self.assertEqual(amounts['credit_used'],600000)
        self.assertEqual(self.report(start_at=self.now-10,end_at=self.now+1)['billing']['excluded_window_partial_lines'],4)
        self.billing(self.line(line_sha256=h('duplicate-overlap'),amount_micros=999));r=self.report()['billing']['provider_reported']
        net=next(x for x in r if x['kind']=='api_net');self.assertEqual(net['excluded_overlapping_lines'],2);self.assertIsNone(net['reported_subset_sum'])
        u.revoke_billing_account(self.db,self.pid,self.token,'openai',h('acct'),grant['generation'],allow_revoke=True)
        self.assertEqual(self.report()['billing']['provider_reported'],[])
        with self.assertRaises(ValueError):self.billing(self.line())

    def test_partial_line_still_blocks_overlapping_exact_subset(self):
        self.attach();self.link()
        self.billing(self.line(),self.line(line_sha256=h('narrower'),period_start=self.now-15,amount_micros=90000))
        result=self.report(start_at=self.now-15,end_at=self.now+1)['billing']
        self.assertEqual(result['excluded_window_partial_lines'],1)
        self.assertEqual(len(result['provider_reported']),1)
        net=result['provider_reported'][0]
        self.assertEqual(net['lines'],1);self.assertEqual(net['excluded_overlapping_lines'],1)
        self.assertIsNone(net['reported_subset_sum'])  # partial is not an independent subset
        outside=self.report(start_at=self.now-5,end_at=self.now+1)['billing']
        self.assertEqual(outside['provider_reported'],[])  # half-open boundary

    def test_partial_billing_overlap_does_not_exclude_adjacent_known_zero(self):
        self.link()
        shared=dict(kind='subscription_fee',allocation='account_level',attempt_id=None,request_sha256=None)
        self.billing(self.line(**shared),
                     self.line(**shared,line_sha256=h('inner'),period_start=self.now-15,amount_micros=999),
                     self.line(**shared,line_sha256=h('adjacent'),period_start=self.now-5,period_end=self.now-2,amount_micros=0))
        result=self.report(start_at=self.now-15,end_at=self.now+1)['billing']
        group=result['provider_reported'][0]
        self.assertEqual(result['excluded_window_partial_lines'],1)
        self.assertEqual(group['lines'],2)
        self.assertEqual(group['excluded_overlapping_lines'],1)
        self.assertEqual(group['reported_subset_sum'],0)
        self.assertEqual(group['receipts_with_value'],1)

    def test_missing_exact_request_lineage_cannot_stay_attributed(self):
        self.attach();self.link();self.billing(self.line())
        with self.db:
            self.db.execute('DELETE FROM usage_v2_aliases')
            self.db.execute('DELETE FROM usage_v2_records')
        with self.assertRaisesRegex(ValueError,'unobserved request/period'):
            self.report()

    def test_priced_fixture_and_stored_integrity(self):
        c=t.official_snapshot_2026_12_25();d=t.digest(c);t.attach(self.db,c,d,allow_review=True)
        when=c['verified_at']+1
        self.attach(self.record(usage_at=when,observed_at=when),source='synthetic_fixture')
        r=self.report(start_at=when,end_at=when+2,catalog_digest=d)
        self.assertEqual(r['api_equivalent']['synthetic_fixture']['known_subset_usd_micros'],'199600')
        self.assertIsNone(r['api_equivalent']['provider_export']['known_subset_usd_micros'])
        self.db.execute('DELETE FROM usage_v2_aliases');self.db.commit()
        with self.assertRaises(ValueError):self.report(start_at=when,end_at=when+2,catalog_digest=d)


if __name__=='__main__':unittest.main()
