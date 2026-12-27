"""Official dated tariff snapshots; exact decimal disjoint request quotes."""
import copy
from decimal import Decimal,localcontext
import unittest
from agenthq import core, tariff_catalog as t, usage_normalization as u
from test_usage_normalization import h, raw, token_sample


class TariffTests(unittest.TestCase):
    def setUp(self):self.catalog=t.official_snapshot_2026_12_25()

    def receipt(self,**kwargs):
        r=dict(scope='request',request_sha256=h('req'),issuer='openai',resolved_model='gpt-6.3-astra',requested_model='model-alias',service_tier='standard',region='global',modality='text',
               usage_at=self.catalog['verified_at']+1,semantics='openai-inclusive-v1',tokens=u.normalize_tokens('openai-inclusive-v1',token_sample()))
        r.update(kwargs);return r

    def quote(self,**kwargs):return t.estimate(self.catalog,self.receipt(**kwargs))

    def simple(self,n,out=0):return u.normalize_tokens('openai-inclusive-v1',raw(input_tokens=n,output_tokens=out,cache_read_tokens=0,cache_write_total_tokens=0))

    def test_exact_disjoint_cache_and_reasoning(self):
        q=self.quote();self.assertEqual(Decimal(q['api_equivalent_usd_micros']),Decimal('199600'));self.assertFalse(q['actual_billing'])
        self.assertTrue(q['token_only']);self.assertEqual(q['currency'],'USD');self.assertEqual(q['catalog_digest'],t.digest(self.catalog))
        # Reasoning already in output, not a second output charge.
        r=self.receipt();r['tokens']['reasoning_output']=0;self.assertEqual(t.estimate(self.catalog,r)['api_equivalent_usd_micros'],q['api_equivalent_usd_micros'])

    def test_exact_tariff_math_ignores_caller_decimal_precision(self):
        expected=self.quote()['api_equivalent_usd_micros']
        with localcontext() as context:
            context.prec=3
            self.assertEqual(self.quote()['api_equivalent_usd_micros'],expected)
            usage=self.receipt()
            self.assertEqual(u._estimates([usage,usage],self.catalog)['known_subset_usd_micros'],'399200')
            # Large legal microUSD subtotals may exceed default 28 digit precision.
            huge='999999999999999999.999999'
            self.assertEqual(t.sum_exact_micros([huge]*50000),'49999999999999999999999.950000')
            self.assertIsNone(t.sum_exact_micros([None]));self.assertEqual(t.sum_exact_micros(['0']),'0')

    def test_context_boundary_and_ultrafast_effective_transition(self):
        self.assertEqual(Decimal(self.quote(tokens=self.simple(272000))['api_equivalent_usd_micros']),272000*8)
        self.assertEqual(Decimal(self.quote(tokens=self.simple(272001))['api_equivalent_usd_micros']),272001*16)
        self.assertIsNone(self.quote(tokens=self.simple(922001))['api_equivalent_usd_micros'])
        at=t._utc(2027,3,1,8)
        for when,mult in ((at-1,3),(at,6)):
            q=self.quote(resolved_model='gpt-6.2-astra',service_tier='ultrafast',usage_at=when,tokens=self.simple(1000));self.assertEqual(Decimal(q['api_equivalent_usd_micros']),1000*8*mult)
        self.assertIsNone(self.quote(service_tier='ultrafast')['api_equivalent_usd_micros'])

    def test_unknown_not_alias_or_zero(self):
        for patch in (dict(resolved_model=None),dict(resolved_model='gpt-6.3'),dict(service_tier='mystery'),dict(region='eu'),dict(modality='mixed'),dict(usage_at=self.catalog['verified_at']-1),dict(scope='attempt_aggregate'),dict(semantics='normalized-disjoint-v1'),dict(tokens=u.normalize_tokens('openai-inclusive-v1',raw(input_tokens=12,output_tokens=2,cache_read_tokens=0,cache_write_total_tokens=6)))):
            self.assertIsNone(self.quote(**patch)['api_equivalent_usd_micros'])
        q=self.quote(tokens=self.simple(0));self.assertEqual(Decimal(q['api_equivalent_usd_micros']),0)

    def test_anthropic_exclusive_and_exact_rate(self):
        tokens=u.normalize_tokens('anthropic-exclusive-v1',raw(input_tokens=1000,output_tokens=100,cache_read_tokens=500,cache_write_5m_tokens=100,cache_write_1h_tokens=200))
        q=self.quote(issuer='anthropic',resolved_model='claude-opus-5-6',semantics='anthropic-exclusive-v1',tokens=tokens)
        self.assertEqual(Decimal(q['api_equivalent_usd_micros']),8200)

    def test_review_immutable_catalog_and_ambiguous_rejected(self):
        db=core.connect(':memory:');self.addCleanup(db.close);d=t.digest(self.catalog)
        with self.assertRaises(ValueError):t.attach(db,self.catalog,d)
        self.assertFalse(t.attach(db,self.catalog,d,allow_review=True)['replayed']);self.assertTrue(t.attach(db,self.catalog,d,allow_review=True)['replayed'])
        self.assertEqual(t.get(db,d),self.catalog);self.assertEqual(t.list_catalogs(db)[0]['digest'],d)
        modified=copy.deepcopy(self.catalog);modified['entries'][0]['rates_micros_per_million']['ordinary_input']+=1
        with self.assertRaises(ValueError):t.attach(db,modified,t.digest(modified),allow_review=True)
        modified['version']='new-v2';self.assertFalse(t.attach(db,modified,t.digest(modified),allow_review=True)['replayed'])
        invalid=copy.deepcopy(self.catalog);invalid['entries'].append(copy.deepcopy(invalid['entries'][0]))
        with self.assertRaises(ValueError):t.digest(invalid)
        db.execute("UPDATE tariff_catalogs SET body='{}' WHERE digest=?",(d,));db.commit()
        with self.assertRaises(ValueError):t.get(db,d)


if __name__=='__main__':unittest.main()
