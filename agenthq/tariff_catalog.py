"""Versioned reviewed token-list tariffs. No provider requests or billing authority.

A quote is an API-equivalent token-only estimate of an exact request, never a
charge, subscription price, or full invoice. Unknown model/tier/region/cache
split/effective interval remains unknown. Historical catalog versions are pinned.
"""
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Context, Decimal, localcontext
import hashlib
import re
from urllib.parse import urlsplit

from agenthq import mission
from agenthq.review_reports import canonical, load

MARKER='tariff-catalog/1'
SCHEMA='agenthq.tariffs/v1'
MAX_ENTRIES=128
MAX_TOKENS=10**12
HEX=re.compile(r'[a-f0-9]{64}\Z')
ID=re.compile(r'[a-z0-9][a-z0-9._:-]{0,95}\Z')
CATEGORIES=('ordinary_input','cache_read','cache_write_5m','cache_write_1h','cache_write_30m','cache_write_12h','output_total')
OPENAI_FIELDS=('ordinary_input','cache_read','cache_write_30m','cache_write_12h','output_total')
ANTHROPIC_FIELDS=('ordinary_input','cache_read','cache_write_5m','cache_write_1h','output_total')


def need(ok,msg):
    if not ok:raise ValueError(msg)


def _int(x,lo=0,hi=2**63-1):
    need(type(x) is int and lo<=x<=hi,'Invalid tariff numeric value');return x


def _id(x):
    need(type(x) is str and ID.fullmatch(x),'Invalid tariff identity');return x


def _hex(x):
    need(type(x) is str and HEX.fullmatch(x),'Exact tariff catalog digest required');return x


def _url(x):
    need(type(x) is str and len(x)<=320,'Invalid tariff source URL')
    parsed=urlsplit(x)
    need(parsed.scheme=='https' and parsed.hostname in ('developers.openai.com','platform.claude.com','docs.github.com')
        and parsed.netloc==parsed.hostname and bool(parsed.path) and not parsed.query and not parsed.fragment,
        'Explicit primary tariff source URL required')
    return x


def _stamp(x):return _int(x,0,4102444800)


def _entry(e):
    keys={'issuer','model','service_tier','region','modality','currency','effective_from','effective_to','context_min','context_max',
          'rates_micros_per_million','source_url','rate_basis'}
    need(type(e) is dict and set(e)==keys,'Invalid tariff row shape')
    for k in ('issuer','model','service_tier','region'):_id(e[k])
    need(e['issuer'] in ('openai','anthropic') and e['modality']=='text' and e['currency']=='USD',
         'Only verified first-party USD text-rate scope supported')
    _stamp(e['effective_from'])
    if e['effective_to'] is not None:need(_stamp(e['effective_to'])>e['effective_from'],'Invalid tariff effective interval')
    _int(e['context_min'],0,MAX_TOKENS);_int(e['context_max'],e['context_min'],MAX_TOKENS)
    r=e['rates_micros_per_million'];fields=OPENAI_FIELDS if e['issuer']=='openai' else ANTHROPIC_FIELDS
    need(type(r) is dict and set(r)==set(fields),'Incomplete or incompatible rate categories')
    for value in r.values():_int(value,0,10**12)
    _url(e['source_url']);need((urlsplit(e['source_url']).hostname=='developers.openai.com' if e['issuer']=='openai' else urlsplit(e['source_url']).hostname=='platform.claude.com'),'Tariff source issuer mismatch');need(e['rate_basis'] in ('published','published_formula','announced_formula'),'Invalid rate provenance')
    return e


def validate(catalog):
    need(type(catalog) is dict and set(catalog)=={'schema','version','verified_at','entries'} and catalog['schema']==SCHEMA,
         'Invalid tariff catalog')
    _id(catalog['version']);_stamp(catalog['verified_at'])
    rows=catalog['entries'];need(type(rows) is list and 1<=len(rows)<=MAX_ENTRIES,'Invalid tariff catalog size')
    groups=defaultdict(list)
    for raw in rows:
        e=_entry(raw);groups[(e['issuer'],e['model'],e['service_tier'],e['region'],e['modality'])].append(e)
    for entries in groups.values():
        for i,x in enumerate(entries):
            for y in entries[i+1:]:
                xe=x['effective_to'] if x['effective_to'] is not None else 4102444801
                ye=y['effective_to'] if y['effective_to'] is not None else 4102444801
                overlap_time=max(x['effective_from'],y['effective_from'])<min(xe,ye)
                overlap_context=max(x['context_min'],y['context_min'])<=min(x['context_max'],y['context_max'])
                need(not(overlap_time and overlap_context),'Ambiguous overlapping tariff rows')
    need(len(canonical(catalog))<=256*1024,'Tariff catalog exceeds size limit')
    return catalog


def digest(catalog):return hashlib.sha256(b'agenthq/tariff-catalog/1\0'+canonical(validate(catalog))).hexdigest()


def _ready(conn):
    marker=conn.execute('SELECT value FROM meta WHERE key=?',(MARKER,)).fetchone()
    exists=bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tariff_catalogs'").fetchone())
    need((marker is None and not exists) or (marker and marker[0]=='1' and exists),'Invalid tariff catalog store')
    return exists


def attach(conn,catalog,reviewed_digest,*,allow_review=False):
    need(allow_review is True,'Explicit tariff catalog review required');d=digest(catalog)
    need(d==_hex(reviewed_digest),'Tariff review changed')
    with mission._write(conn):
        if not _ready(conn):
            conn.execute('CREATE TABLE tariff_catalogs(digest TEXT PRIMARY KEY,version TEXT UNIQUE NOT NULL,body TEXT NOT NULL)')
            conn.execute('INSERT INTO meta(key,value) VALUES (?,?)',(MARKER,'1'))
        old=conn.execute('SELECT digest,body FROM tariff_catalogs WHERE version=?',(catalog['version'],)).fetchone()
        if old:
            need(old['digest']==d and digest(load(old['body'].encode()))==d,'Immutable tariff version differs')
        else:conn.execute('INSERT INTO tariff_catalogs VALUES(?,?,?)',(d,catalog['version'],canonical(catalog).decode()))
        return {'digest':d,'version':catalog['version'],'entries':len(catalog['entries']),'replayed':bool(old),
                'actual_billing':False}


def get(conn,catalog_digest):
    _hex(catalog_digest);need(_ready(conn),'No reviewed tariff catalog')
    row=conn.execute('SELECT version,body FROM tariff_catalogs WHERE digest=?',(catalog_digest,)).fetchone()
    need(row is not None,'Unknown reviewed tariff catalog')
    c=validate(load(row['body'].encode()));need(c['version']==row['version'] and digest(c)==catalog_digest,'Stored tariff catalog changed')
    return c


def list_catalogs(conn):
    if not _ready(conn):return []
    result=[]
    for row in conn.execute('SELECT digest FROM tariff_catalogs ORDER BY version'):
        c=get(conn,row[0]);result.append({'digest':row[0],'version':c['version'],'verified_at':c['verified_at'],'entries':len(c['entries'])})
    return result


def _utc(year,month,day,hour=0):return int(datetime(year,month,day,hour,tzinfo=timezone.utc).timestamp())


def official_snapshot_2026_12_25():
    """Explicit candidate, not auto-registered; dated official primary-source snapshot.

    Rates are microUSD per million. Begin at verification date, never backfill
    historical charges. March 1 Pacific = 08:00 UTC, 2027, announced transition.
    No unsupported model, region or plan alias is inferred.
    """
    start,end=_utc(2026,12,25),_utc(2027,3,1,8)
    openai='https://developers.openai.com/api/docs/models/gpt-6.3-astra'
    astra62='https://developers.openai.com/api/docs/models/gpt-6.2-astra'
    claude='https://platform.claude.com/docs/en/models/opus-5-6/overview'
    rows=[]
    def add(issuer,model,tier,lo,hi,rates,source,begin=start,until=None,basis='published'):
        fields=OPENAI_FIELDS if issuer=='openai' else ANTHROPIC_FIELDS
        rows.append(dict(issuer=issuer,model=model,service_tier=tier,region='global',modality='text',currency='USD',
                         effective_from=begin,effective_to=until,context_min=lo,context_max=hi,
                         rates_micros_per_million=dict(zip(fields,rates)),source_url=source,rate_basis=basis))
    # Values from pricing table / exact model docs. 1 USD = 1,000,000 microUSD.
    short=(8000000,400000,10000000,20000000,40000000)
    long=(16000000,800000,20000000,40000000,60000000)
    for model,source in (('gpt-6.3-astra',openai),('gpt-6.2-astra',astra62)):
        for lo,hi,rates in ((0,272000,short),(272001,922000,long)):
            add('openai',model,'standard',lo,hi,rates,source)
            add('openai',model,'fast',lo,hi,tuple(2*v for v in rates),source,basis='published_formula')
            add('openai',model,'batch',lo,hi,tuple(v//2 for v in rates),source,basis='published_formula')
            if model=='gpt-6.2-astra':
                add('openai',model,'ultrafast',lo,hi,tuple(3*v for v in rates),source,until=end,basis='published_formula')
                add('openai',model,'ultrafast',lo,hi,tuple(6*v for v in rates),source,begin=end,basis='announced_formula')
    add('anthropic','claude-opus-5-6','standard',0,1000000,(4000000,200000,5000000,8000000,20000000),claude)
    return validate(dict(schema=SCHEMA,version='official-2026-12-25-v1',verified_at=start,entries=rows))


def sum_exact_micros(values):
    """Exact reviewed list-rate subtotal; preserve null and caller precision.

    Canonical estimates have at most six decimal places in microUSD. A 64
    digit context covers the declared token/rate bounds, 50k receipts per
    project and all bounded portfolio projects, without global context drift.
    """
    seen=False
    with localcontext(Context(prec=64)):
        total=Decimal(0)
        for value in values:
            if value is not None:
                seen=True
                total+=Decimal(value)
        return format(total,'f') if seen else None


def _unknown(reason):return {'api_equivalent_usd_micros':None,'reason':reason,'actual_billing':False,'token_only':True}


def estimate(catalog,receipt):
    """Quote an exact normalized text request using a reviewed catalog snapshot.

    Context is inclusive input per request, never summed over an attempt. Raw
    reasoning is a subset of output and never charged twice. Unknown is null.
    """
    validate(catalog)
    if receipt.get('scope')!='request' or not receipt.get('request_sha256'):
        return _unknown('request_level_usage_required')
    if receipt.get('modality')!='text':return _unknown('text_only_estimate_requires_observed_modality')
    if not all(receipt.get(k) is not None for k in ('issuer','resolved_model','service_tier','region','usage_at')):
        return _unknown('model_issuer_tier_region_or_usage_time_unknown')
    expected={'openai':'openai-inclusive-v1','anthropic':'anthropic-exclusive-v1'}.get(receipt['issuer'])
    if receipt.get('semantics')!=expected:return _unknown('provider_token_semantics_not_verified')
    tokens=receipt.get('tokens') or {};context=tokens.get('input_total')
    if type(context) is not int or not 0<=context<=MAX_TOKENS:return _unknown('request_context_unknown')
    at=receipt['usage_at'];_stamp(at)
    candidates=[e for e in catalog['entries'] if e['issuer']==receipt['issuer'] and e['model']==receipt['resolved_model']
                and e['service_tier']==receipt['service_tier'] and e['region']==receipt['region'] and e['modality']==receipt['modality']
                and e['effective_from']<=at and (e['effective_to'] is None or at<e['effective_to']) and e['context_min']<=context<=e['context_max']]
    if len(candidates)!=1:return _unknown('no_exact_applicable_tariff')
    e=candidates[0];rates=e['rates_micros_per_million']
    if any(type(tokens.get(k)) is not int or not 0<=tokens[k]<=MAX_TOKENS for k in rates):
        return _unknown('billable_token_bucket_unknown')
    if sum(tokens[k] for k in rates if k!='output_total')!=context or tokens.get('cache_write_unspecified') not in (0,None):
        return _unknown('input_buckets_not_exactly_disjoint')
    # Decimal microUSD, not rounded per request or binary float (sub-microUSD allowed).
    with localcontext(Context(prec=64)):
        value=sum((Decimal(tokens[k])*Decimal(rate)/Decimal(1000000) for k,rate in rates.items()),Decimal(0))
    return {'api_equivalent_usd_micros':format(value,'f'),'reason':None,'actual_billing':False,'token_only':True,
            'catalog_digest':digest(catalog),'catalog_version':catalog['version'],'tariff_source_url':e['source_url'],
            'tariff_verified_at':catalog['verified_at'],'rate_basis':e['rate_basis'],'context_min':e['context_min'],
            'context_max':e['context_max'],'currency':'USD'}
