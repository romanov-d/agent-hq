"""Bounded exact current-project recall of *historical* incident references.

No new evidence, context injection, rule activation, database migration or
runner invocation. Rechecking selected receipt references reads only the
existing receipt ledger and exact Git object metadata; it is not a replay.
"""
from . import agent_cli, immune
from .agent_history_contract import IMMUNE_RECALL_FILTERS, IMMUNE_RECALL_LIMIT, IMMUNE_RECALL_STATES

SCHEMA = 'agenthq.immune.recall/1'
FIELDS = {'scenario':'scenario_id', 'case':'case_id', 'step':'step_id', 'fingerprint':'fingerprint'}
REFERENCE_FIELDS = ('attempt', 'receipt_id', 'receipt_sha256', 'manifest_sha256', 'base', 'head', 'report_sha256')


def _filters(filters):
    immune.need(type(filters) is dict and filters and set(filters) <= set(IMMUNE_RECALL_FILTERS),
                'Select at least one exact incident scenario, case, step or fingerprint')
    return {key:(immune.hexdigest(filters[key]) if key == 'fingerprint' else immune.ident(filters[key]))
            for key in IMMUNE_RECALL_FILTERS if key in filters}


def _selected_refs(conn, scope, fingerprint, events):
    """Revalidate only the latest observed failure and latest reviewed pair.

    This is a bounded historical lookup, not re-verification of every run or
    a new browser/test execution. Never disclose raw report or source bytes.
    """
    latest = next(e['data']['failure'] for e in reversed(events) if e['kind'] == 'observation')
    review = next((e['data'] for e in reversed(events) if e['kind'] == 'review'), None)
    selected = {'latest_failure': latest}
    if review is not None:
        failed, passed = review['failure'], review['passing']
        immune.need(immune._semantic(failed) == immune._semantic(passed) and failed['head'] != passed['head'],
                    'Incident historical review unavailable')
        selected.update(reviewed_failure=failed, repaired_replay=passed)
    checked = {}
    result = {}
    for key, obs in selected.items():
        identity = (obs['attempt'], obs['receipt_id'], obs['receipt_sha256'], obs['case_id'], obs['step_id'])
        outcome = 'pass' if key == 'repaired_replay' else 'fail'
        if identity not in checked:
            checked[identity] = immune.observe(conn, scope, immune._reference(obs), obs['case_id'], obs['step_id'], outcome)
        actual = checked[identity]
        immune.need(actual == obs and actual['outcome'] == outcome, 'Incident historical receipt unavailable')
        if outcome == 'fail':
            immune.need(immune.fingerprint(scope, actual) == fingerprint, 'Incident historical fingerprint unavailable')
        result[key] = {field:actual[field] for field in REFERENCE_FIELDS}
    return result


def recall(conn, pid, token, filters, *, state='reviewed', limit=IMMUNE_RECALL_LIMIT):
    """Caller holds an existing read snapshot; scan at most 128 scoped chains.

    Every specified filter must match exactly. No approximate merge, global
    search, free-text matching, usage update, new evidence or implicit access.
    """
    immune.need(conn.in_transaction, 'Incident recall requires an exact scoped snapshot')
    filters = _filters(filters)
    immune.need(type(state) is str and state in IMMUNE_RECALL_STATES, 'Choose one recorded incident state')
    immune.need(type(limit) is int and 1 <= limit <= IMMUNE_RECALL_LIMIT, 'Choose a recall limit from 1 to 5')
    scope = immune.scope(conn, pid, token)
    items = []
    if immune.ready(conn):
        args = [pid, token, immune.hashed(scope)]
        where = 'project_id=? AND scope_token=? AND immune_scope_digest=? AND immune_fingerprint IS NOT NULL'
        if 'fingerprint' in filters:
            where += ' AND immune_fingerprint=?'
            args.append(filters['fingerprint'])
        # Bounded by the actual writer's incident/event quotas. Keep only a
        # summary per candidate; never buffer all event bodies in one result.
        rows = conn.execute('''SELECT immune_fingerprint AS fp FROM workspace_nodes WHERE ''' + where +
                    ' GROUP BY immune_fingerprint ORDER BY immune_fingerprint LIMIT ?',
                    (*args, immune.MAX_INCIDENTS+1)).fetchall()
        immune.need(len(rows) <= immune.MAX_INCIDENTS, 'Incident recall scope exceeds retained bound')
        for row in rows:
            events = immune._chain(conn,pid,token,scope,row['fp'])
            if not events:
                raise immune.ImmuneError('Incident record unavailable')
            summary = immune._summary(events)
            if summary['state'] != state:
                continue
            if any(summary[FIELDS[key]] != val for key,val in filters.items()):
                continue
            latest = next(e['data']['failure'] for e in reversed(events) if e['kind'] == 'observation')
            # Exact matches all have equal filter relevance. Among them surface
            # recurrence first, then the most recently recorded event. Stable
            # fingerprint tie-break avoids a nondeterministic DB-order result.
            priority = (-int(summary['has_observations_since_review']),
                        -summary['recurrence_revisions_since_review'], -events[-1]['node_id'], row['fp'])
            items.append((priority, summary, latest['scenario_sha256'], latest['assertion']))
    items.sort(key=lambda i:i[0])
    hits = []
    for _, summary, scenario_sha, assertion in items[:limit]:
        events = immune._chain(conn,pid,token,scope,summary['fingerprint'])
        try:
            refs = _selected_refs(conn,scope,summary['fingerprint'],events)
            evidence = 'selected_historical_receipts_revalidated'
        except (ValueError, KeyError, TypeError, OSError, RuntimeError):
            # This row remains a recorded historical incident; an unavailable
            # source or receipt cannot become an available actionable reference.
            refs = None
            evidence = 'selected_historical_receipts_unavailable'
        available = state == 'reviewed' and refs is not None
        if not available:
            status = 'audit_only' if state != 'reviewed' else 'historical_reference_unavailable'
        elif summary['recurrence_revisions_since_review']:
            status = 'historical_reviewed_recurrence'
        elif summary['has_observations_since_review']:
            status = 'historical_reviewed_post_review_observation'
        else:
            status = 'historical_reviewed_reference'
        # Explicit field allowlist, not event bodies or raw scope tokens.
        keys = ('fingerprint','state','revision','head_event_digest','scenario_id','case_id','step_id',
                'observation_count','distinct_failed_revisions','recurrence_revisions_since_review',
                'repaired_sha','has_observations_since_review')
        hit = {key:summary[key] for key in keys}
        hit.update(scenario_sha256=scenario_sha, assertion=assertion, failure_class='assertion_mismatch',
                   matched_filters=list(filters), reference_status=status, reference_available=available,
                   historical_evidence=evidence, selected_receipt_references=refs,
                   evidence_rechecked=refs is not None, current_gate_status='not_assessed', replay_required=True,
                   execution_authorized=False, rule_activation_performed=False)
        hits.append(hit)
    immune.need(immune.scope(conn,pid,token) == scope, 'Incident recall checkout changed')
    return {'schema':SCHEMA,'scope':scope,'read_only':True,'recorded_state':state,'filters':filters,
            'ranking':'exact_all_filters_then_post_review_observation_then_distinct_recurrence_then_recent_event_then_fingerprint',
            'limit':limit,'total_exact_matches':len(items),'more':len(items)>limit,'hits':hits,
            'boundary':'Historical reference data only. Selected stored receipts may be revalidated, not replayed. Recurrence remains visible; current gate and rule activation are separate.'}


def read_recall(db, cwd, filters, *, state='reviewed', limit=IMMUNE_RECALL_LIMIT, expect_registration=None):
    def observe(conn, where):
        root = agent_cli._selected_root(where,conn)
        p = agent_cli._project(conn,root)
        registration = agent_cli._registration_digest(conn,p)
        if expect_registration is not None:
            immune.need(immune.hexdigest(expect_registration) == registration,
                        'Project registration changed; inspect current scope')
        result = recall(conn,p['id'],p['scope_token'],filters,state=state,limit=limit)
        immune.need(result['scope']['registration_digest'] == registration, 'Project registration changed')
        return dict(result,project={'id':p['id'],'registration_digest':registration})
    return agent_cli._read_scoped(db,cwd,observe)
