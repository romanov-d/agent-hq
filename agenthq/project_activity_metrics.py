"""Read-only project activity and observed worker-time, never execution authority.

One exact registration and SQLite snapshot. Mission runtime observations, local
queue reservations and remote enrollment/contact are distinct facts. No prompts,
provider sessions, process IDs, credentials, billing or speculative saved hours.
"""
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import date, datetime, time as day_time, timezone
import hashlib
import math
import re
import time

from . import durable_jobs, mission, project_picker, remote_worker, run_monitor, runtime_manifest, workspace_context

SCHEMA = 1
MAX_DETAILS = 200
MAX_UTC = 4102444800  # exclusive support horizon for civil-time presentation
REMOTE_CONTACT_FRESH_SECONDS = remote_worker.MAX_LEASE  # display policy, not a heartbeat SLA
_LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_. -]{0,95}\Z")
_TZ = re.compile(r"[A-Za-z0-9_+-]+(?:/[A-Za-z0-9_+-]+)*\Z")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\Z")
_ACTIVE = frozenset(("active", "stopping"))
_ATTEMPT_STATES = ("active", "stopping", "stale", "unobserved", "invalid-observation", "ended",
                   "expired-recent", "expired-stale", "expired-unobserved", "orphan-recent", "orphan-stale",
                   "fence-lost-recent", "fence-lost-stale", "lease-unknown-recent", "lease-unknown-stale",
                   "lease-unknown-unobserved", "terminal-unobserved")
_WORKER_STATES = ("idle", "waiting", "unobserved", "stale", "offline")
_JOB_STATES = ("queued", "leased", "dispatched", "uncertain", "completed", "failed", "blocked", "interrupted", "cancelled")


class ActivityMetricsError(ValueError):
    """Fixed safe reason; do not expose raw records or paths."""


def _need(test, reason):
    if not test:
        raise ActivityMetricsError(reason)


def _timestamp(value):
    return type(value) in (int, float) and math.isfinite(value) and 0 <= value <= MAX_UTC


def _zone(name):
    _need(type(name) is str and 0 < len(name) <= 96 and _TZ.fullmatch(name) is not None, 'invalid_timezone')
    if name == 'UTC':
        return timezone.utc
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except (ImportError, KeyError, ValueError, OSError):
        raise ActivityMetricsError('timezone_unavailable_on_host') from None


def local_date_window(start_date, end_date_exclusive, timezone_name='UTC'):
    """Convert explicit civil-day bounds to UTC seconds (including 23/25h DST days).

    No browser/local process timezone guessing. Require an available IANA zone;
    Python 3.8 without zoneinfo can safely provide UTC only. Nonexistent local
    midnight is denied rather than silently shifted to another day.
    """
    zone = _zone(timezone_name)
    _need(all(type(v) is str and _DATE.fullmatch(v) for v in (start_date, end_date_exclusive)), 'invalid_local_date')
    try:
        days = [date.fromisoformat(v) for v in (start_date, end_date_exclusive)]
        stamps = []
        for day in days:
            wall = datetime.combine(day, day_time(0), tzinfo=zone)
            stamp = wall.timestamp()
            _need(_timestamp(stamp) and datetime.fromtimestamp(stamp, zone).replace(tzinfo=None) == wall.replace(tzinfo=None),
                  'nonexistent_or_unsupported_local_midnight')
            stamps.append(stamp)
    except ActivityMetricsError:
        raise
    except (ValueError, OverflowError, OSError):
        raise ActivityMetricsError('invalid_local_date') from None
    _need(stamps[0] < stamps[1], 'invalid_period')
    return {'start_utc': stamps[0], 'end_utc': stamps[1], 'timezone_name': timezone_name}


def _window(now, start, end, zone_name):
    zone = _zone(zone_name)
    end = now if end is None else end
    _need(_timestamp(end), 'invalid_period_end')
    start = max(0, end - 7 * 86400) if start is None else start
    _need(_timestamp(start) and start < end and start < now, 'invalid_period')
    effective = min(end, now)
    fmt = lambda value: datetime.fromtimestamp(value, zone).isoformat()
    return {'start_utc': start, 'end_utc': end, 'effective_end_utc': effective, 'duration_seconds': effective-start,
            'timezone_name': zone_name, 'start_local': fmt(start), 'end_local': fmt(end), 'effective_end_local': fmt(effective),
            'semantics': 'half-open UTC; end clipped at actual observation time', 'future_end_clipped': effective != end}


@contextmanager
def _snapshot(conn):
    own = not conn.in_transaction
    if own:
        conn.execute('BEGIN')
    try:
        yield
    finally:
        if own:
            conn.rollback()


def _label(value):
    # Owner is presentation only, not a stable worker/person ID. Do not copy
    # arbitrary free text, an email, URL, session handle or credential-sized blob.
    if type(value) is str and _LABEL.fullmatch(value) and not re.search(r'[A-Za-z0-9]{24,}', value) and not workspace_context._SECRET.search(value):
        return value
    return None


def _opaque(store, scope, attempt_id):
    return hashlib.sha256(('agenthq/attempt-observation/1\0%s\0%s\0%d' % (store, scope, attempt_id)).encode('ascii')).hexdigest()


def _runtime(row, now):
    """Same freshness threshold as run_monitor, stricter timestamp validity.

    Confirmed end exists only from owned process exit, never attempt/lease end.
    Open lower bound ends at last actual ping (not now or lease deadline).
    """
    if not row['has_runtime']:
        return {'health': 'unobserved', 'source': 'no owned runtime observation', 'start': None, 'ping': None, 'end': None,
                'cancel_requested': False}
    start, ping, end = row['runtime_start'], row['runtime_ping'], row['runtime_end']
    code = row['runtime_exit_code']
    claimed = row['claimed_at']
    valid = (_timestamp(claimed) and _timestamp(start) and _timestamp(ping) and claimed <= start <= ping <= now
             and ((end is None and code is None) or (_timestamp(end) and ping <= end <= now and type(code) is int)))
    if not valid:
        return {'health': 'invalid', 'source': 'invalid runtime timestamps or exit metadata (excluded)', 'start': None, 'ping': None, 'end': None,
                'cancel_requested': False}
    cancel = row['cancel_at']
    return {'health': 'ended' if end is not None else 'recent' if now-ping <= run_monitor.STALE_AFTER else 'stale',
            'source': 'mission_runtime: owned child observation', 'start': start, 'ping': ping, 'end': end,
            'cancel_requested': _timestamp(cancel) and start <= cancel <= now}


def _lease(row, now, current):
    expires = row['lease_expires_at']
    running = current and row['attempt_status'] == 'running' and row['task_status'] == 'running'
    known = row['has_lease'] and _timestamp(row['claimed_at']) and row['claimed_at'] <= now and _timestamp(expires)
    valid = running and known and expires > now
    return {'valid': bool(valid), 'running_claim': running, 'known': bool(known), 'expires_at': expires if _timestamp(expires) else None}


def _state(runtime, lease, row, current, job_fence):
    health = runtime['health']
    if health == 'ended':
        return 'ended'
    if health == 'invalid':
        return 'invalid-observation'
    if lease['valid']:
        if job_fence is False and health in ('recent','stale'):
            return 'fence-lost-' + health
        if health == 'recent':
            return 'stopping' if runtime['cancel_requested'] else 'active'
        return 'stale' if health == 'stale' else 'unobserved'
    if lease['running_claim']:
        return ('expired-' if lease['known'] else 'lease-unknown-') + health
    if health in ('recent','stale'):
        return 'orphan-' + health
    return 'terminal-unobserved'


def _clip(start, end, window):
    left, right = max(start,window['start_utc']), min(end,window['effective_end_utc'])
    if left < right:
        return (left,right)
    # Genuine zero-length observation in the window, not a fabricated zero.
    if start == end and window['start_utc'] <= start < window['effective_end_utc']:
        return (start,end)
    return None


def _intervals(values, window):
    """Sweep identical clipped runtime intervals once; end before adjacent start."""
    if not values:
        return {'agent_seconds': None, 'wall_seconds': None, 'peak_concurrency': None, 'mean_concurrency': None, 'attempts': 0}
    events = sorted((t,delta) for a,b in values if a < b for t,delta in ((a,1),(b,-1)))
    concurrent = peak = 0
    elapsed = 0.0
    prior = None
    for at,delta in events:
        if concurrent > 0 and prior is not None:
            elapsed += at-prior
        concurrent += delta
        peak = max(peak,concurrent)
        prior = at
    agent = math.fsum(b-a for a,b in values)
    return {'agent_seconds': round(agent,3), 'wall_seconds': round(elapsed,3), 'peak_concurrency': peak,
            'mean_concurrency': round(agent/window['duration_seconds'],6), 'attempts': len(values)}


def _registered_missions(conn, pid, token):
    # P3 already binds every newly created mission to immutable registration.
    # Do not backfill or count old numeric-id rows after path rebind.
    if not mission._attestation_binding_schema(conn):
        return [], [], {}
    scope = mission._attestation_scope_digest(pid,token)
    mids = [r[0] for r in conn.execute('''SELECT m.id FROM missions m JOIN mission_attestation_bindings b
                ON b.mission_id=m.id AND b.project_id=m.project_id WHERE m.project_id=? AND b.scope_digest=?''',(pid,scope))]
    rows = conn.execute('''SELECT a.id AS attempt_id,a.task_id,t.mission_id,a.owner,a.status AS attempt_status,
                t.status AS task_status,a.created_at AS claimed_at,a.lease_expires_at,
                (a.lease_digest IS NOT NULL AND length(a.lease_digest)=64 AND a.lease_digest NOT GLOB '*[^a-f0-9]*') AS has_lease,
                (r.attempt_id IS NOT NULL) AS has_runtime,r.started_at AS runtime_start,r.last_ping_at AS runtime_ping,
                r.ended_at AS runtime_end,r.exit_code AS runtime_exit_code,r.cancel_requested_at AS cancel_at
                FROM mission_attempts a JOIN mission_tasks t ON t.id=a.task_id JOIN missions m ON m.id=t.mission_id
                JOIN mission_attestation_bindings b ON b.mission_id=m.id AND b.project_id=m.project_id
                LEFT JOIN mission_runtime r ON r.attempt_id=a.id
                WHERE m.project_id=? AND b.scope_digest=? ORDER BY a.task_id,a.id''',(pid,scope)).fetchall()
    tasks={r['id']:r['mission_id'] for r in conn.execute('''SELECT t.id,t.mission_id FROM mission_tasks t
        JOIN missions m ON m.id=t.mission_id JOIN mission_attestation_bindings b ON b.mission_id=m.id AND b.project_id=m.project_id
        WHERE m.project_id=? AND b.scope_digest=?''',(pid,scope))}
    return mids, rows, tasks


def _present(conn, marker, tables):
    row = conn.execute('SELECT value FROM meta WHERE key=?',(marker,)).fetchone()
    found = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")} & set(tables)
    _need((row is None and not found) or (row is not None and row[0]=='1' and found==set(tables)), 'activity_source_schema_incomplete')
    return row is not None


def _jobs(conn, pid, token, bound_missions, bound_attempts, bound_tasks, latest, now):
    ready = _present(conn,durable_jobs.MARKER,('durable_jobs','durable_job_events','durable_job_clock'))
    if not ready:
        return {'source': 'durable queue unavailable', 'state_counts':{},'total':0,'rows':[], 'details_truncated':False,
                'lease_time': 'not_observed'}, {}, {}, now
    scope = durable_jobs._scope(conn,pid,token)
    clock = conn.execute('SELECT high_water FROM durable_job_clock WHERE id=1').fetchone()
    # A back-dated display clock must never resurrect a durable reservation.
    queue_now = max(now,clock[0]) if clock and _timestamp(clock[0]) else now
    clock_valid = not clock or _timestamp(clock[0]) and clock[0] <= now+1
    bound = set(bound_missions)
    rows = [(durable_jobs._public(r), bool(r['has_lease'])) for r in conn.execute('SELECT '+','.join(durable_jobs._FIELDS)+
                ", (lease_digest IS NOT NULL AND length(lease_digest)=64 AND lease_digest NOT GLOB '*[^a-f0-9]*') AS has_lease"+
                ' FROM durable_jobs WHERE project_id=? AND scope_digest=? ORDER BY id DESC',(pid,scope)) if r['mission_id'] in bound]
    if rows and clock is None:
        clock_valid=False
    counts = Counter(r['state'] for r,_ in rows)
    indexed = {}; links={}; detail=[]
    for r,has_lease in rows:
        _need(r['state'] in _JOB_STATES, 'invalid_durable_job_state')
        _need(bound_tasks.get(r['task_id'])==r['mission_id'], 'durable_job_scope_link_invalid')
        beat, deadline = r['last_heartbeat_at'], r['lease_expires_at']
        valid = bool(clock_valid and has_lease and r['state'] in ('leased','dispatched') and _timestamp(beat) and beat<=queue_now and _timestamp(deadline) and deadline>queue_now)
        indexed[r['id']] = (r,valid)
        aid=r['attempt_id']; exact_link=aid is not None and bound_attempts.get(aid)==(r['mission_id'],r['task_id'])
        if aid is not None:
            _need(exact_link, 'durable_job_scope_link_invalid')
            links[aid] = (r,valid and exact_link and r['state']=='dispatched')
        elif r['state'] in ('dispatched','uncertain') and r['task_id'] in latest:
            # A pre-effect/uncertain fence without the exact attempt cannot
            # be treated as authorizing a currently observed process.
            links[latest[r['task_id']]] = (r,False)
        if len(detail)<MAX_DETAILS:
            detail.append({'job_id':r['id'],'mission_id':r['mission_id'],'task_id':r['task_id'],'attempt_id':aid if exact_link else None,
                           'attempt_link_current':exact_link,
                           'generation':r['generation'],'worker_label':_label(r['worker_id']),'state':r['state'],
                           'reservation_valid':valid,'last_heartbeat_at':beat if _timestamp(beat) and beat<=queue_now else None,
                           'lease_expires_at':deadline if _timestamp(deadline) else None,
                           'effect_recorded':r['effect_at'] is not None,'source':'durable queue reservation, not process liveness'})
    return {'source':'scoped durable_jobs; bound missions only','state_counts':{k:counts[k] for k in _JOB_STATES},
            'total':len(rows),'valid_reservations':sum(v for _,v in indexed.values()),'rows':detail,'details_truncated':len(rows)>len(detail),
            'lease_time':'clock-current' if clock_valid else 'clock-uncertain'},indexed,links,queue_now


def _remote(conn,pid,token,store,now,queue_now,job_index,queue_clock_current):
    ready = _present(conn,remote_worker.MARKER,('remote_workers','remote_worker_offers'))
    if not ready:
        return {'source':'remote enrollment registry unavailable','state_counts':{},'total':0,'rows':[], 'details_truncated':False,
                'active_processes':None,'external_execution_observed':False}
    scope = durable_jobs._scope(conn,pid,token)
    rows = []; counts=Counter()
    for r in conn.execute('''SELECT w.worker_id,w.store_digest,w.state,w.enrollment_expires_at,w.credential_issued_at,
               w.credential_expires_at,w.last_seen_at,
               EXISTS(SELECT 1 FROM runtime_manifest_key_revocations v WHERE v.kind='worker' AND v.key_id=w.worker_key_id) AS key_revoked,
               o.state AS offer_state,o.job_id,o.expires_at AS offer_expires_at,o.delivery_expires_at,o.delivered_generation,
               (o.worker_key_id=w.worker_key_id) AS offer_key_matches,
               (j.lease_digest IS NOT NULL AND j.lease_digest=o.durable_lease_digest) AS offer_lease_matches
               FROM remote_workers w LEFT JOIN remote_worker_offers o ON o.worker_id=w.worker_id AND o.project_id=w.project_id
               AND o.scope_digest=w.scope_digest AND o.state IN ('offered','delivered')
               LEFT JOIN durable_jobs j ON j.id=o.job_id AND j.project_id=w.project_id AND j.scope_digest=w.scope_digest
               WHERE w.project_id=? AND w.scope_digest=? ORDER BY w.worker_id''',(pid,scope)):
        issued,expiry,seen = r['credential_issued_at'],r['credential_expires_at'],r['last_seen_at']
        contact = bool(_timestamp(issued) and _timestamp(seen) and issued < seen <= now)
        offer_valid = bool(queue_clock_current and r['offer_state'] in ('offered','delivered') and r['offer_key_matches'] and
                           _timestamp(r['offer_expires_at']) and r['offer_expires_at']>queue_now and r['job_id'] in job_index)
        if offer_valid:
            job,lease_ok = job_index[r['job_id']]
            if r['offer_state']=='offered':
                offer_valid = job['state']=='queued'
            else:
                offer_valid = (lease_ok and job['state']=='leased' and job['attempt_id'] is None and job['effect_at'] is None and
                               job['generation']==r['delivered_generation'] and r['offer_lease_matches'] and
                               _timestamp(r['delivery_expires_at']) and r['delivery_expires_at']>queue_now)
        if r['store_digest']!=store or r['key_revoked'] or r['state']=='revoked':
            state,reason='offline','revoked-or-other-store-registration'
        elif r['state']=='pending':
            expired=_timestamp(r['enrollment_expires_at']) and r['enrollment_expires_at']<=queue_now
            state,reason=('offline','enrollment-expired') if expired else ('unobserved','enrollment-pending')
        elif r['state']!='active' or not (_timestamp(issued) and _timestamp(expiry) and issued<=now and queue_now<expiry):
            state,reason='offline','credential-unavailable-or-expired'
        elif not queue_clock_current:
            state,reason='stale','queue-clock-uncertain'
        elif not contact:
            state,reason='unobserved','enrolled-only-or-contact-unverified'
        elif now-seen>REMOTE_CONTACT_FRESH_SECONDS:
            state,reason='stale','last-authenticated-contact-not-recent'
        elif r['offer_state'] and not offer_valid:
            state,reason='stale','reservation-no-longer-current'
        else:
            state,reason=('waiting','metadata-reservation') if offer_valid else ('idle','recent-authenticated-contact-no-reservation')
        counts[state]+=1
        if len(rows)<MAX_DETAILS:
            # Worker identity is registry ID; it is not an authenticated human
            # identity, and must never be merged with a local owner label.
            identity = hashlib.sha256(('agenthq/registered-worker/1\0'+store+'\0'+scope+'\0'+r['worker_id']).encode('utf-8')).hexdigest()
            rows.append({'worker_key':identity,'worker_label':_label(r['worker_id']),'enrollment_state':r['state'], 'state':state,'reason':reason,
                         'last_authenticated_contact_at':seen if contact else None,'credential_expires_at':expiry if _timestamp(expiry) else None,
                         'reservation_job_id':r['job_id'] if offer_valid else None,'process_observed':False,'execution_authorized':False})
    return {'source':'remote_worker enrollment/contact; no external process attestation','state_counts':{k:counts[k] for k in _WORKER_STATES},
            'total':sum(counts.values()),'rows':rows,'details_truncated':sum(counts.values())>len(rows),'active_processes':None,
            'contact_fresh_seconds':REMOTE_CONTACT_FRESH_SECONDS,'external_execution_observed':False}


def report(conn, project_id, scope_token, *, start_utc=None, end_utc=None, timezone_name='UTC', now=None):
    """Current stock + period flows. `now` is trusted fixture injection only.

    The browser/API must never expose `now` as historical live-state selector.
    No cross-project aggregation, migrations or filesystem content access.
    """
    observed = time.time() if now is None else now
    _need(_timestamp(observed) and observed>0, 'invalid_observation_time')
    window = _window(observed,start_utc,end_utc,timezone_name)
    with _snapshot(conn):
        project_picker.require_scope(conn,project_id,scope_token)
        store = runtime_manifest._store_identity(conn)
        scope = mission._attestation_scope_digest(project_id,scope_token)
        mids,attempts,tasks = _registered_missions(conn,project_id,scope_token)
        latest = {r['task_id']:r['attempt_id'] for r in attempts}
        jobs,index,links,queue_now = _jobs(conn,project_id,scope_token,mids,
                                          {r['attempt_id']:(r['mission_id'],r['task_id']) for r in attempts},tasks,latest,observed)
        workers = _remote(conn,project_id,scope_token,store,observed,queue_now,index,jobs['lease_time']=='clock-current')
        ordinal=defaultdict(int); states=Counter(); healths=Counter(); claimed=runtime_starts=retry_claims=retry_runtime_starts=claimed_with_end=0
        claimed_tasks=set(); retry_tasks=set(); live=[]; valid_claims=0; complete=[]; open_bounds=[]; all_completed=all_open=0
        for row in attempts:
            aid,tid = row['attempt_id'],row['task_id']
            ordinal[tid]+=1
            current = latest[tid] == aid
            runtime = _runtime(row,observed)
            healths[runtime['health']]+=1
            lease = _lease(row,observed,current)
            fence = links.get(aid)
            job_fence = None if fence is None else bool(fence[1] and fence[0]['task_id']==tid and fence[0]['mission_id']==row['mission_id'])
            state = _state(runtime,lease,row,current,job_fence)
            valid_claims+=lease['valid']
            t = row['claimed_at']
            if _timestamp(t) and window['start_utc']<=t<window['effective_end_utc']:
                claimed+=1;claimed_tasks.add(tid);claimed_with_end+=runtime['end'] is not None
                if ordinal[tid]>1:retry_claims+=1;retry_tasks.add(tid)
            start,ping,end = runtime['start'],runtime['ping'],runtime['end']
            if start is not None and window['start_utc']<=start<window['effective_end_utc']:
                runtime_starts+=1;retry_runtime_starts+=ordinal[tid]>1
            if end is not None:
                all_completed+=1;part=_clip(start,end,window)
                if part is not None:complete.append(part)
            elif start is not None:
                all_open+=1;part=_clip(start,ping,window)
                if part is not None:open_bounds.append(part)
            # Current attempt plus historical process which lacks confirmed end;
            # don't hide a possible orphan merely because a retry was claimed.
            if current or runtime['health'] in ('recent','stale','invalid'):
                states[state]+=1
                live.append({'attempt_id':aid,'attempt_key':_opaque(store,scope,aid),'task_id':tid,'mission_id':row['mission_id'],
                             'owner_label':_label(row['owner']),'attempt_ordinal':ordinal[tid],'current_attempt':current,
                             'attempt_status':row['attempt_status'],'state':state,'runtime_health':runtime['health'],
                             'lease_valid':lease['valid'],'lease_known':lease['known'],'lease_expires_at':lease['expires_at'],'durable_job_id':fence[0]['id'] if fence else None,
                             'durable_fence_current':job_fence,'started_at':start,'last_ping_at':ping,'ended_at':end,
                             'cancel_requested':runtime['cancel_requested'],'observation_source':runtime['source']})
        # Prioritize actual live/attention records, not the most recently
        # completed history. Row cap never changes the aggregate denominator.
        priority={'active':0,'stopping':0,'expired-recent':1,'orphan-recent':1,'fence-lost-recent':1,
                  'stale':2,'unobserved':2,'invalid-observation':2,'expired-stale':2,'expired-unobserved':2,'orphan-stale':2,'fence-lost-stale':2,'lease-unknown-recent':1,'lease-unknown-stale':2,'lease-unknown-unobserved':2}
        live.sort(key=lambda r:(priority.get(r['state'],3),-r['attempt_id']))
        completed=_intervals(complete,window);lower=_intervals(open_bounds,window)
        active=sum(states[k] for k in _ACTIVE)
        return {'schema':SCHEMA,'project_id':project_id,'observed_at':observed,'window':window,
                'live':{'active_managed_attempts':active,'valid_claims':valid_claims,
                        'current_attempts':len(latest),'current_and_possible_orphan_rows':len(live),
                        'attempt_state_counts':{k:states[k] for k in _ATTEMPT_STATES},'attempts':live[:MAX_DETAILS],
                        'details_truncated':len(live)>MAX_DETAILS,'runtime_fresh_seconds':run_monitor.STALE_AFTER,
                        'durable_jobs':jobs,'remote_workers':workers,'unique_human_or_agent_count':None,
                        'source':'current lease and owned runtime heartbeat; not historical stock or model subagent census'},
                'time':{'completed_agent_seconds':completed['agent_seconds'],'completed_wall_seconds':completed['wall_seconds'],
                        'completed_peak_concurrency':completed['peak_concurrency'],'completed_mean_concurrency':completed['mean_concurrency'],
                        'completed_intervals_in_window':completed['attempts'],'open_observed_lower_bound':lower,
                        'completed_coverage':{'completed_runtime_attempts':all_completed,'open_runtime_attempts':all_open,
                                              'unobserved_runtime_attempts':healths['unobserved'],'invalid_runtime_attempts':healths['invalid'],
                                              'denominator_all_scope_attempts':len(attempts),'claims_in_window_with_confirmed_runtime_end':claimed_with_end,
                                              'claims_in_window_without_confirmed_runtime_end':claimed-claimed_with_end},
                        'claims_in_window':claimed,'retry_claims_in_window':retry_claims,
                        'claim_retry_fraction':retry_claims/claimed if claimed else None,'tasks_with_claim_in_window':len(claimed_tasks),
                        'tasks_with_retry_claim_in_window':len(retry_tasks),'observed_runtime_starts_in_window':runtime_starts,
                        'observed_retry_runtime_starts_in_window':retry_runtime_starts,
                        'source':'confirmed ended owned runtimes, clipped UTC intervals; open lower bound separate to last ping'},
                'coverage':{'mission_scope':'creation-bound current registration only; legacy and old registrations excluded',
                            'bound_missions':len(mids),'scope_attempts':len(attempts),'legacy_unbound_excluded':True,
                            'external_subagents':'not observed','time_complete_for_all_attempts':bool(attempts) and all_completed==len(attempts),
                            'runtime_unit':'owned child process wall seconds, not CPU/model-thinking/human time',
                            'cost_or_tokens_calculated':False,'usage_reference':'usage_ledger and separate normalized usage sources'}}
