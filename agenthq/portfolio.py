"""Bounded owner-local portfolio projection. Collections are not teams or ACLs.

Caller supplies the exact current registrations it is authorized to inspect.
All facts are read once per selected registration in one SQLite snapshot.
No writes, source reads, execution, provider calls, or discovery of other projects.
"""
from collections import Counter
from contextlib import contextmanager
import hashlib
import math
import os
import re
import time

from . import core, mission, project_activity_metrics as activity, project_history, project_picker, runtime_manifest, tariff_catalog, usage_normalization as usage
from .review_reports import canonical

SCHEMA = 1
MAX_PROJECTS = 20
MAX_COLLECTIONS = 20
MAX_MEMBERSHIPS = 200
MAX_ROWS = 12000  # total input records across selected scope; never a truncated green total
MAX_UTC = 4102444800
_ID = re.compile(r'[a-z0-9][a-z0-9_-]{0,47}\Z')
_TOKEN = re.compile(r'[a-f0-9]{32}\Z')
_DIGEST = re.compile(r'[a-f0-9]{64}\Z')
UNASSIGNED = 'unassigned'


class PortfolioError(ValueError):
    """Fixed local errors. No repository path, token or raw record in reason."""


def _need(test, reason):
    if not test:
        raise PortfolioError(reason)


def _int(value, minimum=0, maximum=2**63-1):
    return type(value) is int and minimum <= value <= maximum


def _ref(ref):
    _need(type(ref) is dict and set(ref) == {'project_id','scope_token'}, 'exact_project_registration_required')
    pid,token=ref['project_id'],ref['scope_token']
    _need(_int(pid,1) and type(token) is str and _TOKEN.fullmatch(token), 'exact_project_registration_required')
    return pid,token


def _selection(projects, collections, collection_ids, project_ids):
    _need(type(projects) is list and len(projects)<=MAX_PROJECTS, 'portfolio_project_limit')
    refs={}
    for value in projects:
        pid,token=_ref(value)
        _need(pid not in refs or refs[pid]==token, 'conflicting_project_registrations')
        refs[pid]=token
    _need(type(collections) is list and len(collections)<=MAX_COLLECTIONS, 'portfolio_collection_limit')
    groups={};memberships=0
    for group in collections:
        _need(type(group) is dict and set(group)=={'id','name','projects'}, 'invalid_collection')
        gid,name,members=group['id'],group['name'],group['projects']
        _need(type(gid) is str and _ID.fullmatch(gid) and gid not in (UNASSIGNED,'all') and gid not in groups and project_history._preview(gid,48) is not None,
              'invalid_or_duplicate_collection_id')
        # Same bounded local display policy as project history. No URL/path/credential-like text.
        _need(type(name) is str and len(name)<=80 and project_history._preview(name,80) is not None, 'invalid_collection_name')
        _need(type(members) is list and len(members)<=MAX_PROJECTS, 'portfolio_collection_member_limit')
        memberships+=len(members)
        _need(memberships<=MAX_MEMBERSHIPS, 'portfolio_membership_limit')
        ids=set()
        for member in members:
            pid,token=_ref(member)
            _need(refs.get(pid)==token, 'collection_member_outside_registration_set')
            ids.add(pid)
        groups[gid]=(name.strip(),ids)
    assigned=set().union(*(ids for _,ids in groups.values()))
    groups[UNASSIGNED]=('Unassigned',set(refs)-assigned)
    if collection_ids is None:
        selected=set(refs);chosen=None
    else:
        _need(type(collection_ids) is list and len(collection_ids)<=MAX_COLLECTIONS+1 and all(type(g) is str and g in groups for g in collection_ids), 'unknown_collection_filter')
        chosen=sorted(set(collection_ids));selected=set().union(*(groups[g][1] for g in chosen))
    if project_ids is not None:
        _need(type(project_ids) is list and len(project_ids)<=MAX_PROJECTS and all(_int(pid,1) and pid in refs for pid in project_ids), 'unknown_project_filter')
        selected.intersection_update(project_ids)
    return refs,groups,sorted(selected),chosen


@contextmanager
def _snapshot(conn):
    own=not conn.in_transaction
    if own: conn.execute('BEGIN')
    try:yield
    finally:
        if own:conn.rollback()


def _table(conn, table):
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone())


def _row_budget(conn, refs, selected, *, team_safe=False):
    """Preflight bounded inputs for the existing scoped reports; no raw legacy text.

    C also inspects old numeric-ID mission rows to establish binding coverage. We
    budget those rows (without returning their count). A database with excessive
    history fails with a narrower-project-set message, never a partial total.
    Not a wall-clock/SQLite query-plan bound; no full global project enumeration.
    """
    remaining=MAX_ROWS
    for pid in selected:
        token=refs[pid]
        # Fixed query shapes only. SQL count over at most remaining+1 matching rows.
        queries=[('SELECT 1 FROM missions m WHERE m.project_id=?',(pid,)),
                 ('SELECT 1 FROM mission_tasks t JOIN missions m ON m.id=t.mission_id WHERE m.project_id=?',(pid,)),
                 ('SELECT 1 FROM mission_attempts a JOIN mission_tasks t ON t.id=a.task_id JOIN missions m ON m.id=t.mission_id WHERE m.project_id=?',(pid,))]
        if not team_safe and _table(conn,'usage_receipts'):
            queries.append(('SELECT 1 FROM usage_receipts WHERE project_id=? AND project_token=?',(pid,token)))
        tables=('usage_v2_records','durable_jobs','remote_workers','remote_worker_offers')
        if not team_safe:tables+=('usage_v2_billing_lines','usage_v2_billing_accounts')
        for table in tables:
            if _table(conn,table):
                queries.append(('SELECT 1 FROM '+table+' WHERE project_id=?',(pid,)))
        for sql,args in queries:
            count=conn.execute('SELECT count(*) FROM ('+sql+' LIMIT ?)',(*args,remaining+1)).fetchone()[0]
            _need(count<=remaining,'portfolio_history_limit_select_fewer_projects')
            remaining-=count


def _mission_summary(conn,pid,token):
    # Reuse A's scoped predicate and mission's canonical status/proof calculation.
    # Never call the legacy broad list or full history summary (raw legacy board
    # association has no creation-time scope). No proof bodies/labels returned.
    scope=mission._attestation_scope_digest(pid,token)
    clause,args=project_history._bound(conn,pid,scope)
    rows=mission._mission_rows(conn,' WHERE m.project_id=? AND '+clause,(pid,*args))
    states=Counter(r['status'] for r in rows)
    return {'missions':len(rows),'mission_tasks':sum(r['task_count'] for r in rows),
            'current_verified_tasks':sum(r['verified_count'] for r in rows),
            'missions_by_status':{key:states[key] for key in project_history.MISSION_STATES}}


def _project_info(conn,pid,token,store):
    row=conn.execute('SELECT name,status,section,kind FROM projects WHERE id=?',(pid,)).fetchone()
    return {'project_id':pid,'registration_key':hashlib.sha256(canonical(['agenthq/portfolio/1',store,pid,mission._attestation_scope_digest(pid,token)])).hexdigest(),
            'name':project_history._preview(row['name'],80) or 'Project #%d'%pid,
            'status':project_history._enum(row['status'],core.PROJECT_STATUSES),
            'section':project_history._enum(row['section'],core.SECTIONS),
            'kind':project_history._enum(row['kind'],('own','client'))}


def _live(report):
    live=report['live'];jobs=live['durable_jobs'];remote=live['remote_workers']
    return {
        'active_managed_attempts':live['active_managed_attempts'],'valid_claims':live['valid_claims'],
        'current_attempts':live['current_attempts'],'current_and_possible_orphan_rows':live['current_and_possible_orphan_rows'],
        'attempt_state_counts':live['attempt_state_counts'],
        'durable_queue':{'available':bool(jobs['state_counts']),'state_counts':jobs['state_counts'],
                         'valid_reservations':jobs.get('valid_reservations'),'total':jobs['total'] if jobs['state_counts'] else None},
        'remote_registry':{'available':bool(remote['state_counts']),'state_counts':remote['state_counts'],
                           'total':remote['total'] if remote['state_counts'] else None,'active_processes':None},
        'unique_human_or_agent_count':None}


def _usage(report, *, team_safe=False):
    # Existing public source buckets contain only numeric/enum fields. The
    # team projection neither reads nor returns legacy/account billing data.
    coverage=report['coverage']
    result={'native_reported':report['native_reported'],
            'normalized_provider_export':report['normalized_provider_export'],'synthetic_fixture':report['synthetic_fixture'],
            'coverage':{k:coverage[k] for k in ('scoped_attempts','attempts_with_any_nonfixture_observation','attempts_without_nonfixture_observation','overlap_attempts')},
            'total_tokens':None,'total_cost_usd_micros':None,'authenticated_billing':False}
    if not team_safe:
        bill=report['billing']
        result.update(legacy_operator_import=report['legacy_operator_import'],
            api_equivalent=report['api_equivalent'],
            billing={'provider_reported_groups':len(bill['provider_reported']),'synthetic_fixture_groups':len(bill['synthetic_fixture']),
                     'authenticated_billing':False,'actual_cost':None,'account_level_not_aggregated':True})
    return result


def _known_sum(values):
    values=[v for v in values if v is not None]
    return sum(values) if values else None


def _counters(rows, keys=None):
    result=Counter({key:0 for key in (keys or ())})
    for row in rows: result.update(row)
    return dict(result)


def _bucket(buckets):
    # Merge only the SAME source/aggregation/time-basis lane across distinct
    # registrations; C owns normalization, ambiguity and field accounting.
    if not buckets:
        return {'receipts':0,'attempts':0,'time_basis':None,'fields':{},'projects_with_receipts':0,
                'ambiguous_aggregate_attempts':0,'excluded_overlapping_aggregate_receipts':0}
    basis=buckets[0]['time_basis'];fields={}
    _need(all(b['time_basis']==basis and b['fields'].keys()==buckets[0]['fields'].keys() for b in buckets),'usage_source_contract_changed')
    for key in buckets[0]['fields']:
        vals=[b['fields'][key] for b in buckets]
        fields[key]={'reported_subset_sum':_known_sum(v['reported_subset_sum'] for v in vals),
                     'receipts_with_value':sum(v['receipts_with_value'] for v in vals),
                     'receipts_missing_value':sum(v['receipts_missing_value'] for v in vals),
                     'projects_with_value':sum(v['reported_subset_sum'] is not None for v in vals)}
    out={k:sum(b[k] for b in buckets) for k in ('receipts','attempts','ambiguous_aggregate_attempts','excluded_overlapping_aggregate_receipts')}
    if 'excluded_overlapping_domain_receipts' in buckets[0]:
        out['excluded_overlapping_domain_receipts']=sum(b['excluded_overlapping_domain_receipts'] for b in buckets)
    return dict(out,time_basis=basis,fields=fields,projects_with_receipts=sum(b['receipts']>0 for b in buckets))


def _quote(quotes):
    return {'known_subset_usd_micros':tariff_catalog.sum_exact_micros(q['known_subset_usd_micros'] for q in quotes),
            'priced_requests':sum(q['priced_requests'] for q in quotes),'unpriced_requests':sum(q['unpriced_requests'] for q in quotes),
            'projects_with_priced_requests':sum(q['priced_requests']>0 for q in quotes),'actual_billing':False}


def _time_summary(rows):
    values=[r['time'] for r in rows]
    complete=[t['completed_agent_seconds'] for t in values if t['completed_agent_seconds'] is not None]
    lower=[t['open_observed_lower_bound']['agent_seconds'] for t in values if t['open_observed_lower_bound']['agent_seconds'] is not None]
    # Agent seconds are additive observed subsets. Project wall durations and
    # peaks are NOT additive across overlapping projects. B's report does not
    # expose interval vectors; leave union/peak/mean null rather than fake them.
    return {'completed_agent_seconds_reported_subset':round(math.fsum(complete),3) if complete else None,
            'completed_projects_with_observation':len(complete),'completed_intervals_in_window':sum(t['completed_intervals_in_window'] for t in values),
            'completed_wall_seconds':None,'completed_peak_concurrency':None,'completed_mean_concurrency':None,
            'open_agent_seconds_lower_bound_subset':round(math.fsum(lower),3) if lower else None,
            'open_projects_with_observation':len(lower),'open_intervals_in_window':sum(t['open_observed_lower_bound']['attempts'] for t in values),
            'claims_in_window':sum(t['claims_in_window'] for t in values),'retry_claims_in_window':sum(t['retry_claims_in_window'] for t in values),
            'observed_runtime_starts_in_window':sum(t['observed_runtime_starts_in_window'] for t in values),
            'observed_retry_runtime_starts_in_window':sum(t['observed_retry_runtime_starts_in_window'] for t in values),
            'completed_coverage':_counters(t['completed_coverage'] for t in values),
            'cross_project_interval_union':'not_available_from_project_reports'}


def _aggregate(rows, *, team_safe=False):
    counts=[r['counts'] for r in rows];live=[r['live'] for r in rows];us=[r['usage'] for r in rows]
    def source_group(name):
        return {lane:_bucket([u[name][lane] for u in us]) for lane in ('requests','attempt_aggregates')}
    result={'project_count':len(rows),'project_status_counts':_counters(({r['project']['status']:1} for r in rows),core.PROJECT_STATUSES),
            'counts':{**{k:sum(c[k] for c in counts) for k in ('missions','mission_tasks','current_verified_tasks')},
                      'missions_by_status':_counters((c['missions_by_status'] for c in counts),project_history.MISSION_STATES)},
            'live':{'active_managed_attempts':sum(l['active_managed_attempts'] for l in live),'valid_claims':sum(l['valid_claims'] for l in live),
                    'current_attempts':sum(l['current_attempts'] for l in live),'current_and_possible_orphan_rows':sum(l['current_and_possible_orphan_rows'] for l in live),
                    'attempt_state_counts':_counters(l['attempt_state_counts'] for l in live),
                    'durable_queue':{'projects_with_source':sum(l['durable_queue']['available'] for l in live),
                                     'total_reported_subset':_known_sum(l['durable_queue']['total'] for l in live),
                                     'valid_reservations_reported_subset':_known_sum(l['durable_queue']['valid_reservations'] for l in live),
                                     'state_counts':_counters(l['durable_queue']['state_counts'] for l in live)},
                    'remote_registry':{'projects_with_source':sum(l['remote_registry']['available'] for l in live),
                                       'total_registrations_reported_subset':_known_sum(l['remote_registry']['total'] for l in live),
                                       'state_counts':_counters(l['remote_registry']['state_counts'] for l in live),'active_processes':None},
                    'unique_human_or_agent_count':None},
            'time':_time_summary(rows),
            'usage':{'native_reported':_bucket([u['native_reported'] for u in us]),
                     'normalized_provider_export':source_group('normalized_provider_export'),'synthetic_fixture':source_group('synthetic_fixture'),
                     'coverage':_counters(u['coverage'] for u in us),
                     'attempt_denominator_scope':'all_current_selected_registration_attempts_not_period_cohort',
                     'total_tokens':None,'total_cost_usd_micros':None,'authenticated_billing':False}}
    if not team_safe:
        result['usage'].update(legacy_operator_import=_bucket([u['legacy_operator_import'] for u in us]),
            api_equivalent={lane:_quote([u['api_equivalent'][lane] for u in us]) for lane in ('provider_export','synthetic_fixture')},
            billing='project detail only; account-level amounts not additive')
    return result


def report(conn, *, projects, collections=None, collection_ids=None, project_ids=None, start_utc=None,end_utc=None,timezone_name='UTC',catalog_digest=None,team_safe=False):
    """Trusted local read-model caller; refs are selectors, never credentials.

    Collection/project filters are intersection of project filter with UNION of
    chosen collections. Duplicate exact refs are harmless; stale/foreign refs
    fail closed. Empty filter is a genuine empty selection. No auto-discovery.
    team_safe is an internal read-model projection, never authorization; the
    team workspace must first check all exact grants and own the read snapshot.
    It prevents billing/legacy usage reads and hides those lanes completely.
    """
    _need(type(team_safe) is bool and (not team_safe or catalog_digest is None),'invalid_trusted_portfolio_projection')
    refs,groups,selected,chosen=_selection(projects,[] if collections is None else collections,collection_ids,project_ids)
    _need(catalog_digest is None or type(catalog_digest) is str and _DIGEST.fullmatch(catalog_digest),'invalid_catalog_digest')
    observed=time.time();now=int(observed)
    requested_end=now if end_utc is None else end_utc
    start=max(0,requested_end-7*86400) if start_utc is None and _int(requested_end) else start_utc
    _need(_int(start,0,MAX_UTC) and _int(requested_end,1,MAX_UTC) and start<min(now,requested_end),'invalid_portfolio_window')
    end=min(now,requested_end)
    window=activity._window(observed,start,requested_end,timezone_name)
    # Integer UTC-second alignment: C receives exactly the same bounds as B.
    window['effective_end_utc']=end
    window['effective_end_local']=activity._window(observed,start,end,timezone_name)['effective_end_local']
    window['duration_seconds']=end-start;window['future_end_clipped']=end!=requested_end
    window['semantics']='half-open UTC integer seconds; clip end to last whole observation second'
    with _snapshot(conn):
        # Validate even filtered-out and collection-supplied refs before any
        # project report. Selection cannot conceal a stale/foreign registration.
        paths=set()
        for pid,token in refs.items():
            row=project_picker.require_scope(conn,pid,token)
            # Registered repository paths are already canonicalized on normal
            # import. Refuse ambiguous duplicate stored roots; never merge
            # evidence or inspect a repo to decide which registration wins.
            if row['path']:
                _need(type(row['path']) is str and len(row['path'])<=4096,'invalid_registered_path')
                key=os.path.normpath(row['path'])
                _need(key not in paths,'duplicate_repository_registration')
                paths.add(key)
        store=runtime_manifest._store_identity(conn)
        if catalog_digest is not None:tariff_catalog.get(conn,catalog_digest)
        _row_budget(conn,refs,selected,team_safe=team_safe)
        rows=[]
        for pid in selected:
            token=refs[pid]
            a=activity.report(conn,pid,token,start_utc=start,end_utc=end,timezone_name=timezone_name,now=observed)
            u=usage.report(conn,pid,token,start_at=start,end_at=end,catalog_digest=catalog_digest,include_billing=not team_safe,include_legacy=not team_safe)
            counts=_mission_summary(conn,pid,token)
            _need(counts['missions']==a['coverage']['bound_missions'] and a['coverage']['scope_attempts']==u['coverage']['scoped_attempts'], 'project_read_models_disagree')
            member_of=[gid for gid,(_,ids) in groups.items() if pid in ids]
            rows.append({'project':_project_info(conn,pid,token,store),'collection_ids':member_of,'counts':counts,
                         'live':_live(a),'time':a['time'],'usage':_usage(u,team_safe=team_safe),
                         'coverage':{'mission_scope':a['coverage']['mission_scope'],'time_complete_for_all_attempts':a['coverage']['time_complete_for_all_attempts']}})
        byid={r['project']['project_id']:r for r in rows}
        grouped=[]
        for gid,(name,ids) in groups.items():
            included=sorted(ids&set(selected));subset=[byid[pid] for pid in included]
            # Group summaries intentionally overlap, portfolio grand total uses
            # unique selected rows once, never a sum of displayed groups.
            grouped.append({'id':gid,'name':name,'unassigned':gid==UNASSIGNED,'project_count':len(ids),
                            'selected_project_ids':included,'summary':_aggregate(subset,team_safe=team_safe)})
        return {'schema':SCHEMA,'observed_at':observed,'window':window,'catalog_digest':catalog_digest,
                'scope':'owner_local_collection_projection','projects':rows,'collections':grouped,
                'selected_project_ids':selected,'selected_collection_ids':chosen,'total':_aggregate(rows,team_safe=team_safe),
                'coverage':{'collections_overlap':True,'grand_total':'unique_selected_registrations_once',
                            'legacy_board_journal_sessions':'not_creation_bound; retained in local project history, excluded from portfolio totals',
                            'old_or_unbound_mission_history':'excluded, no historical-registration counts disclosed',
                            'usage_sources_combined':False,'team_membership_verified':False,'collaboration_verified':False,
                            'authorization_service':False,'actual_remote_execution_observed':False,'authenticated_billing':False}}
