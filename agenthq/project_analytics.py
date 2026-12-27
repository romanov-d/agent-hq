"""One masked, period-aware project analytics dataset and export.

Compose the exact history/activity/usage sources in one read snapshot. Never
infer provider/account authority, human productivity, savings, or merge from
runtime. Table, chart and CSV consumers use the *same* typed rows; interval
cost/usage is not generally additive across source domains or periods.
"""
from contextlib import contextmanager
import csv
import hashlib
import io
import math
import re
import time

from . import project_history as history, project_activity_metrics as activity, usage_normalization as usage
from . import project_picker, mission, review_queue, tariff_catalog, runtime_manifest
from .review_reports import canonical

SCHEMA = 'agenthq.project-analytics/v1'
PRESETS = {'7d':7,'30d':30,'90d':90}
MAX_UTC = 4102444800
DAY = 86400
MAX_BUCKETS = 32
MAX_REVIEW_VALIDATIONS = 500
MAX_ROWS = 24000
CSV_COLUMNS = ('project_ref','observed_at','scope','bucket','start_utc','end_utc','metric','source','unit',
               'aggregation','value','known','note')
_DECIMAL = re.compile(r'-?\d+(?:\.\d+)?\Z')
_GROUP_KINDS = ('api_net','api_adjustment','subscription_fee','credit_used','credit_allowance','legacy_request_units')


class AnalyticsError(ValueError):
    pass


def _need(test,message='Invalid analytics request.'):
    if not test:raise AnalyticsError(message)


def _stamp(value):
    return type(value) is int and 0<=value<=MAX_UTC


def _event_stamp(value):
    return value if type(value) in (float,int) and math.isfinite(value) and 0<=value<=MAX_UTC else None


def _hash(value):
    return hashlib.sha256(canonical(value)).hexdigest()


@contextmanager
def _snapshot(conn):
    own=not conn.in_transaction
    if own:conn.execute('BEGIN')
    try:yield
    finally:
        if own:conn.rollback()


def _window(preset,start,end,now):
    _need(_stamp(now) and now>0,'Invalid trusted analytics observation time.')
    _need(type(preset) is str and preset in (*PRESETS,'custom'),'Unknown analytics period.')
    if preset=='custom':
        _need(_stamp(start) and _stamp(end) and start<end,'Expected exact half-open UTC start/end seconds.')
    else:
        _need(start is None and end is None,'Preset and custom dates are mutually exclusive.')
        end=now;start=max(0,end-PRESETS[preset]*DAY)
    effective=min(end,now)
    _need(start<effective,'Analytics window has no observed time.')
    return {'preset':preset,'start_utc':start,'requested_end_utc':end,'end_utc':effective,
            'duration_seconds':effective-start,'future_end_clipped':effective!=end,
            'timezone':'UTC','semantics':'half_open_utc_end_clipped_to_observation'}


def _buckets(window):
    lo,hi=window['start_utc'],window['end_utc'];span=hi-lo
    width=DAY if span<=31*DAY else 7*DAY if span<=31*7*DAY else math.ceil(span/((MAX_BUCKETS-1)*DAY))*DAY
    result=[]
    while lo<hi:
        # Align bucket boundaries to UTC epoch multiples; first and last may
        # be partial. A seven-day bin is a seven-day interval, not ISO-week ID.
        boundary=min(hi,(lo//width+1)*width)
        result.append({'bucket':len(result),'start_utc':lo,'end_utc':boundary,'partial':boundary-lo!=width})
        lo=boundary
    _need(len(result)<=MAX_BUCKETS,'Analytics bucket budget exceeded.')
    return result,width


def _value(value):
    _need(value is None or type(value) is int or type(value) is float and math.isfinite(value) or
          type(value) is str and len(value)<=100 and _DECIMAL.fullmatch(value),'Invalid metric value.')
    return value


class _Rows:
    """Fixed vocabulary/numeric values only: no arbitrary source text/IDs."""
    def __init__(self):self.rows=[]
    def add(self,where,metric,source,unit,value,aggregation,note=None):
        _need(len(self.rows)<MAX_ROWS,'Analytics output requires a narrower period.')
        _need(type(metric) is str and re.fullmatch(r'[a-z0-9_.-]{1,160}',metric) and
              type(source) is str and re.fullmatch(r'[a-z0-9_-]{1,80}',source) and
              type(unit) is str and re.fullmatch(r'[a-zA-Z0-9_-]{1,40}',unit),'Unexpected metric metadata.')
        self.rows.append({**where,'metric':metric,'source':source,'unit':unit,'aggregation':aggregation,
                         'value':_value(value),'known':value is not None,'note':note})


def _where(scope,lo=None,hi=None,bucket=None):
    return {'scope':scope,'bucket':bucket,'start_utc':lo,'end_utc':hi}


def _current_evidence(conn,pid,token,observed):
    """Use A's exact bound projections and existing current review predicate.

    This is not a reconstruction of past review or task state. Historic proof
    records are dated; only presently valid human decisions can be dated here.
    Raw proof/output, packet, comment, actor and IDs never leave this function.
    """
    _,sid=history._registration(conn,pid,token)
    proofs=[];unknown_proof_time=0
    for item in history._items(conn,pid,token,sid,'proofs',observed):
        stamp=_event_stamp(item['created_at'])
        if stamp is None:unknown_proof_time+=1
        else:proofs.append((stamp,item['passed'],item['current_verified']))
    # Current review candidates include review/failed/verified latest attempts.
    # Capped validation is explicit; never claim an unchecked review was absent.
    candidates=[];candidate_count=0
    for item in history._items(conn,pid,token,sid,'mission_tasks',observed):
        aid=item['current_attempt_id']
        if aid is not None and item['status'] in ('review','verified','failed'):
            candidate_count+=1
            candidates.append(aid)
    candidates=sorted(candidates,reverse=True)[:MAX_REVIEW_VALIDATIONS]
    decisions=[];accepted=changes=unknown_time=0
    for aid in candidates:
        decision=review_queue.acceptance(conn,aid)
        if decision not in ('accepted','changes'):continue
        # Same exact state/registration as the canonical acceptance function;
        # retrieve timestamp only, never export raw decision/comment/packet.
        try:
            c=review_queue._scope(conn,pid,token,aid)
            row=next((r for r in review_queue._records(conn,c,review_queue._state(conn,c)) if r['role']=='human'),None)
        except ValueError:row=None
        if not row or row.get('decision')!=('accept' if decision=='accepted' else 'changes'):
            # Do not infer valid acceptance from a malformed historical row.
            continue
        if decision=='accepted':accepted+=1
        else:changes+=1
        stamp=_event_stamp(row.get('recorded_at'))
        if stamp is None:unknown_time+=1
        else:decisions.append((stamp,decision))
    return {'proofs':proofs,'unknown_proof_time':unknown_proof_time,'decisions':decisions,
            'accepted':accepted,'changes':changes,'unknown_decision_time':unknown_time,'candidate_count':candidate_count,
            'checked':len(candidates),'unchecked':candidate_count-len(candidates)}


def _exact_stock(conn,pid,token,observed):
    # Team grants authorize current creation-bound evidence only, not older
    # board/journal/session rows attached to a reused numeric project ID.
    _,scope=history._registration(conn,pid,token)
    counts={}
    for stream in ('missions','mission_tasks','runs','proofs'):
        counts[stream]=0;verified=0
        for row in history._items(conn,pid,token,scope,stream,observed):
            counts[stream]+=1
            if stream=='mission_tasks':verified+=int(row['proof_current'])
            elif stream=='proofs':verified+=int(row['current_verified'])
        if stream=='mission_tasks':counts['current_verified_tasks']=verified
        elif stream=='proofs':_need(verified==counts['current_verified_tasks'],'Project proof counts disagree.')
    return {'counts':counts}


def _current_rows(out,where,stock,live,evidence,*,team_safe=False):
    counts=stock['counts'];source='project_history_current'
    if not team_safe:
        for key in ('tasks','open_tasks','closed_tasks','root_tasks','subtasks','journal','sessions'):
            out.add(where,'stock.'+key,source,'count',counts[key],'stock')
    for key in ('missions','mission_tasks','runs','proofs','current_verified_tasks'):
        out.add(where,'stock.'+key,source,'count',counts[key],'stock')
    if not team_safe:
        # Done excludes drop. Legacy task timestamps have no trustworthy UTC zone;
        # this is current board stock, not completion throughput in the period.
        for state in ('done','drop','review','blocked'):
            out.add(where,'stock.board_'+state,source,'count',stock['tasks_by_status'][state],'stock')
        out.add(where,'stock.unbound_or_rebound_missions_withheld',source,'count',stock['coverage']['mission_history_withheld_count'],'stock')
    for field in ('active_managed_attempts','valid_claims','current_attempts','current_and_possible_orphan_rows'):
        out.add(where,'stock.'+field,'project_activity_current','count',live[field],'stock')
    out.add(where,'stock.unique_human_or_agent_count','project_activity_current','count',live['unique_human_or_agent_count'],'unknown','not_observed')
    source='current_review_state'
    for name,value in (('human_accepted_current',evidence['accepted']),('human_changes_requested_current',evidence['changes']),
          ('current_review_candidates',evidence['candidate_count']),('review_validations_performed',evidence['checked']),
          ('review_validations_unchecked',evidence['unchecked']),
          ('current_review_decision_unknown',evidence['candidate_count']-evidence['accepted']-evidence['changes']),
          ('current_decision_timestamp_unknown',evidence['unknown_decision_time'])):
        out.add(where,'stock.'+name,source,'count',value,'stock')
    out.add(where,'stock.merged_changes','not_observed','count',None,'unknown','merge_not_observed')


def _period_evidence(out,where,evidence):
    lo,hi=where['start_utc'],where['end_utc']
    proofs=[p for p in evidence['proofs'] if lo<=p[0]<hi]
    passed=sum(p[1] is True for p in proofs);failed=sum(p[1] is False for p in proofs)
    current=sum(p[2] is True for p in proofs)
    for name,value in (('proof_records',len(proofs)),('proof_passed',passed),('proof_failed',failed),
                       ('proof_outcome_unknown',len(proofs)-passed-failed),('presently_current_proof_recorded',current)):
        out.add(where,'outcome.'+name,'project_history_proof','count',value,'sum',
                'current_state_not_historical' if name=='presently_current_proof_recorded' else None)
    out.add(where,'outcome.proof_pass_fraction','project_history_proof','fraction',passed/(passed+failed) if passed+failed else None,
            'ratio','recorded_proof_outcomes_not_product_quality')
    for status in ('accepted','changes'):
        n=sum(d==status and lo<=stamp<hi for stamp,d in evidence['decisions'])
        out.add(where,'outcome.presently_current_human_'+status+'_recorded','current_review_state','count',n,'sum','current_state_not_historical')
    # Explicit non-observations. Never convert automatic time to human savings,
    # or derive work completed in UTC from legacy local-naive task timestamps.
    for metric,unit,note in (
        ('outcome.board_completed_utc','count','legacy_local_timestamp_timezone_unknown'),
        ('outcome.all_historical_human_accepted','count','historic_acceptance_not_reconstructed'),
        ('outcome.merged_changes','count','merge_not_observed'),
        ('effectiveness.rework_seconds','seconds','retry_not_proven_rework'),
        ('effectiveness.worker_seconds_per_accepted','seconds','accepted_cohort_runtime_not_reconciled'),
        ('effectiveness.api_equivalent_per_accepted','USD_micros','accepted_cohort_cost_not_reconciled'),
        ('effectiveness.comparable_human_baseline','seconds','no_measured_comparable_baseline'),
        ('effectiveness.saved_hours','hours','no_measured_comparable_baseline'),
        ('effectiveness.roi','fraction','no_measured_comparable_baseline')):
        out.add(where,metric,'not_observed',unit,None,'unknown',note)


def _activity_rows(out,where,r):
    t=r['time']; source='project_activity_observed'
    definitions={
        'completed_agent_seconds':('seconds','sum'),'completed_wall_seconds':('seconds','sum'),
        'completed_peak_concurrency':('count','peak'),'completed_mean_concurrency':('count','ratio'),
        'completed_intervals_in_window':('count','distinct'), 'claims_in_window':('count','sum'),
        'retry_claims_in_window':('count','sum'),'claim_retry_fraction':('fraction','ratio'),
        'tasks_with_claim_in_window':('count','distinct'),'tasks_with_retry_claim_in_window':('count','distinct'),
        'observed_runtime_starts_in_window':('count','sum'),'observed_retry_runtime_starts_in_window':('count','sum')}
    for name,(unit,aggregation) in definitions.items():
        out.add(where,'activity.'+name,source,unit,t[name],aggregation,
                'owned_runtime_not_model_or_human_time' if unit=='seconds' else 'retry_not_proven_rework' if 'retry' in name else None)
    lower=t['open_observed_lower_bound']
    for name,unit,agg in (('agent_seconds','seconds','sum'),('wall_seconds','seconds','sum'),('peak_concurrency','count','peak'),
                         ('mean_concurrency','count','ratio'),('attempts','count','distinct')):
        out.add(where,'activity.open_lower_bound_'+name,source,unit,lower[name],agg,'lower_bound_to_observed_ping_only')
    for name,value in t['completed_coverage'].items():
        is_period=name.startswith('claims_in_window_')
        out.add(where,'coverage.activity_'+name,source,'count',value,'sum' if is_period else 'stock','all_registration_attempts_not_period_cohort' if not is_period else None)


def _usage_lanes(r):
    return {
        'native_reported':r['native_reported'],
        'legacy_operator_import':r['legacy_operator_import'],
        'provider_export_requests':r['normalized_provider_export']['requests'],
        'provider_export_aggregates':r['normalized_provider_export']['attempt_aggregates'],
        'synthetic_requests':r['synthetic_fixture']['requests'],
        'synthetic_aggregates':r['synthetic_fixture']['attempt_aggregates'],
    }


def _ambiguous_lanes(r):
    return {name for name,lane in _usage_lanes(r).items() if lane.get('excluded_overlapping_domain_receipts',0) or
            lane.get('excluded_overlapping_aggregate_receipts',0) or lane.get('ambiguous_aggregate_attempts',0)}


def _known_rows(out,where,prefix,source,unit,field,*,suppressed=False):
    note='whole_window_overlap_ambiguous' if suppressed else 'reported_subset_not_complete_total'
    out.add(where,prefix+'.known_subset',source,unit,None if suppressed else field['reported_subset_sum'],'subset_nonadditive',note)
    out.add(where,prefix+'.receipts_with_value',source,'count',field['receipts_with_value'],'cohort_nonadditive',
            'bucket_coverage_not_whole_window_resolution' if suppressed else None)
    out.add(where,prefix+'.receipts_missing_value',source,'count',field['receipts_missing_value'],'cohort_nonadditive',
            'bucket_coverage_not_whole_window_resolution' if suppressed else None)


def _usage_rows(out,where,r,suppressed_lanes,*,team_safe=False):
    for name,lane in _usage_lanes(r).items():
        if team_safe and name=='legacy_operator_import':continue
        prefix='usage.'+name;source=name;suppressed=name in suppressed_lanes
        for key in ('receipts','attempts','ambiguous_aggregate_attempts','excluded_overlapping_aggregate_receipts','excluded_overlapping_domain_receipts'):
            if key in lane:out.add(where,prefix+'.'+key,source,'count',lane[key],'cohort_nonadditive')
        for field in usage._TOKEN_FIELDS:
            _known_rows(out,where,prefix+'.'+field,source,'tokens',lane['fields'][field],suppressed=suppressed)
        if name=='legacy_operator_import':
            _known_rows(out,where,prefix+'.reported_cost',source,'USD_micros',lane['legacy_reported_cost_usd_micros'],suppressed=suppressed)
    for key,lane in (('provider_export','provider_export_requests'),('synthetic_fixture','synthetic_requests')):
        data=r['api_equivalent'][key];suppressed=lane in suppressed_lanes
        out.add(where,'api_equivalent.'+key+'.known_subset','reviewed_api_equivalent_'+key,'USD_micros',
                None if suppressed else data['known_subset_usd_micros'],'subset_nonadditive',
                'whole_window_overlap_ambiguous' if suppressed else 'token_only_estimate_not_billed')
        for field in ('priced_requests','unpriced_requests'):
            out.add(where,'api_equivalent.'+key+'.'+field,'reviewed_api_equivalent_'+key,'count',data[field],'cohort_nonadditive')
    for key,value in r['coverage'].items():
        if type(value) is int and not (team_safe and key=='unbound_or_rebound_missions_excluded'):
            out.add(where,'coverage.usage_'+key,'usage_source_coverage','count',value,'cohort_nonadditive',
                    'all_registration_attempts_not_period_cohort' if key in ('scoped_attempts','attempts_without_nonfixture_observation','unbound_or_rebound_missions_excluded') else None)
    out.add(where,'usage.total_tokens','not_observed','tokens',None,'unknown','source_overlap_never_combined')
    out.add(where,'usage.total_cost','not_observed','USD_micros',None,'unknown','source_overlap_never_combined')


def _billing_rows(out,where,r,project_ref):
    """Interval line groups for the *whole* period only; no time proration."""
    groups=[]
    for source in ('provider_reported','synthetic_fixture'):
        for g in r['billing'][source]:
            # Account/issuer labels may be sensitive, even if hashed upstream.
            # Pseudonymize their exact grouping within this project; never add
            # unrelated groups, currencies, credits, or account-level fees.
            group='bill-'+_hash([SCHEMA,project_ref,source,g['issuer'],g['account_sha256'],g['kind'],g['unit'],g['currency'],g['allocation']])[:24]
            _need(g['kind'] in _GROUP_KINDS and g['allocation'] in ('exact_request','project_scoped','account_level'), 'Invalid billing group.')
            if g['unit']=='currency_micros':
                _need(type(g['currency']) is str and re.fullmatch(r'[A-Z]{3}',g['currency']),'Invalid billing currency.')
                unit=g['currency']+'_micros'
            else:
                _need(g['unit'] in ('credit_unit_micros','request_unit_micros') and g['currency'] is None,'Invalid billing unit.')
                unit=g['unit']
            groups.append({'group_ref':group,'source':source,'kind':g['kind'],'unit':unit,
                           'currency':g['currency'],'allocation':g['allocation'],'authenticated_billing':False})
            prefix='billing.'+source+'.'+g['kind']+'.'+g['allocation']+'.'+group
            # Keep signed adjustments, literal known zero and unknown separate.
            for k in ('lines','excluded_overlapping_lines','receipts_with_value','receipts_missing_value'):
                out.add(where,prefix+'.'+k,'billing_export_'+source,'count',g[k],'period_only','not_prorated')
            out.add(where,prefix+'.known_subset','billing_export_'+source,unit,g['reported_subset_sum'],'period_only','operator_reported_not_authenticated_or_prorated')
    out.add(where,'billing.excluded_window_partial_lines','billing_export','count',r['billing']['excluded_window_partial_lines'],'period_only','partial_intervals_not_prorated')
    out.add(where,'billing.hidden_ungranted_lines','billing_export','count',None,'unknown','ungranted_lines_not_disclosed')
    return groups


def _csv(project_ref,observed_at,rows):
    # Created solely from the already-sanitized numeric typed projection of
    # this snapshot. No user text or external IDs/URLs are CSV cells. No
    # spreadsheet formula interpretation of free-form strings.
    fh=io.StringIO(newline='');writer=csv.DictWriter(fh,fieldnames=CSV_COLUMNS,lineterminator='\n');writer.writeheader()
    for row in rows:
        writer.writerow({'project_ref':project_ref,'observed_at':observed_at,**row})
    return fh.getvalue()


def report(conn,project_id,scope_token,*,preset='7d',start_utc=None,end_utc=None,catalog_digest=None,now=None,team_safe=False):
    """Shared masked current/period/bucket rows + CSV from one consistent snapshot.

    `now` is trusted fixture injection only, never a public argument. Consumer
    must treat `rows` as the single source for charts/table and `csv` as its
    exact serialization, not recompute or sum nonadditive cohorts. Owner clock
    overrides remain integer fixture values. The trusted team wrapper uses
    team_safe=True and one common fractional observation for all projects;
    that projection excludes legacy board/journal/session counts, imported
    legacy usage receipts and billing.
    It is not itself an authorization check: team_analytics.report owns that.
    """
    # Usage windows use exact integer UTC seconds. Keep the actual fractional
    # observation clock for live heartbeat/lease health so a ping in the
    # current partial second is not incorrectly classified as future/invalid.
    observed_clock=time.time() if now is None else now
    _need(_event_stamp(observed_clock) is not None and type(team_safe) is bool and (now is None or team_safe or type(now) is int),'Invalid trusted analytics observation.')
    observed=int(observed_clock)
    window=_window(preset,start_utc,end_utc,observed)
    windows,width=_buckets(window)
    with _snapshot(conn):
        project_picker.require_scope(conn,project_id,scope_token)
        store=runtime_manifest._store_identity(conn);scope=mission._attestation_scope_digest(project_id,scope_token)
        ref='project-'+_hash([SCHEMA,store,scope])[:24]
        # A current stock uses the same scoped projections as project page;
        # B/C are called with identical explicit UTC period and trusted clock.
        stock=_exact_stock(conn,project_id,scope_token,observed_clock) if team_safe else history.summary(conn,project_id,scope_token)
        evidence=_current_evidence(conn,project_id,scope_token,observed_clock)
        _need(evidence['accepted']<=stock['counts']['current_verified_tasks'],'Current acceptance and proof counts disagree.')
        lo,hi=window['start_utc'],window['end_utc']
        b=activity.report(conn,project_id,scope_token,start_utc=lo,end_utc=hi,now=observed_clock)
        c=usage.report(conn,project_id,scope_token,start_at=lo,end_at=hi,catalog_digest=catalog_digest,include_billing=not team_safe,include_legacy=not team_safe)
        ambiguous=_ambiguous_lanes(c)
        catalog=None
        if catalog_digest is not None:
            chosen=tariff_catalog.get(conn,catalog_digest)
            catalog={'catalog_ref':'catalog-'+_hash([SCHEMA,ref,catalog_digest])[:24],
                     'verified_at':chosen['verified_at'],'entries':len(chosen['entries']),'actual_billing':False}
        out=_Rows();current=_where('current');period=_where('period',lo,hi)
        _current_rows(out,current,stock,b['live'],evidence,team_safe=team_safe)
        _period_evidence(out,period,evidence);_activity_rows(out,period,b);_usage_rows(out,period,c,set(),team_safe=team_safe)
        groups=[] if team_safe else _billing_rows(out,period,c,ref)
        out.add(period,'coverage.proof_timestamp_unknown','project_history_proof','count',evidence['unknown_proof_time'],'stock','all_registration_proofs_not_period_cohort')
        for w in windows:
            l,h=w['start_utc'],w['end_utc'];where=_where('bucket',l,h,w['bucket'])
            if (l,h)==(lo,hi):bb,cc=b,c
            else:
                bb=activity.report(conn,project_id,scope_token,start_utc=l,end_utc=h,now=observed_clock)
                cc=usage.report(conn,project_id,scope_token,start_at=l,end_at=h,catalog_digest=catalog_digest,include_billing=not team_safe,include_legacy=not team_safe)
            _period_evidence(out,where,evidence);_activity_rows(out,where,bb);_usage_rows(out,where,cc,ambiguous,team_safe=team_safe)
        csv_text=_csv(ref,observed_clock,out.rows)
        return {'schema':SCHEMA,'project_ref':ref,'observed_at':observed_clock,'window':window,'buckets':windows,
                'bucket_width_seconds':width,'rows':out.rows,'csv':csv_text,'dataset_digest':_hash([SCHEMA,ref,observed_clock,window,out.rows]),
                'billing_groups':groups,'catalog':catalog,'coverage':{
                    'scope':'single_current_project_registration','legacy_board_scope':'excluded_from_team_projection' if team_safe else 'current_association_local_naive_dates',
                    'mission_scope':'exact_creation_registration_only','review_validation_limit':MAX_REVIEW_VALIDATIONS,
                    'review_candidates_unchecked':evidence['unchecked'],'historical_acceptance_reconstructed':False,
                    'model_time_or_external_subagents_observed':False,'authenticated_billing':False,'actual_provider_billing_connected':False,
                    'cross_source_totals_combined':False,'usage_bucket_suppressed_lanes':sorted(ambiguous),
                    'billing_bucket_values':'excluded_from_team_projection' if team_safe else 'not_prorated_period_only','comparative_roi_available':False,
                    **({'legacy_usage_receipts':'excluded_from_team_projection'} if team_safe else {})},
                'consumer_contract':{'chart':'rows with scope=bucket','table':'same rows','csv':'same rows serialized',
                    'stock':'current not historical','ratio_peak_distinct_cohort_subset':'never sum across bucket rows',
                    'observed_time_sum':'disjoint interval sums subject to source millisecond rounding',
                    'unknown':'null in JSON, blank cell with known=False in CSV'}}
