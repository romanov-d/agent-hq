"""Owner-local workflow import, dry-run and disabled schedules over existing ledgers.

Visual graph nodes are declarations; planner DAGs have distinct provenance. Do
not synthesize a mission, invoke a node, enable a schedule, or queue a job here.
"""
import hmac
import time

from . import mission, planner, project_history, workflow_builder as builder, workflow_schedule as schedule

LIMIT=50


def _current(conn,pid,token):
    scope,store=builder._scope(conn,pid,token)
    row=conn.execute('SELECT status FROM projects WHERE id=?',(pid,)).fetchone()
    builder._need(row is not None and row[0]!='archive','workflow_project_unavailable')
    return scope,store


def dry_run(conn,pid,token,workflow):
    """Validate complete graph and current pins; describe topology without executing nodes."""
    with builder._read(conn):
        _current(conn,pid,token)
        result=builder.review_workflow(conn,pid,token,workflow)
        return dict(result,mode='topology-only',node_count=len(result['workflow']['nodes']),
                    nodes_executed=0,steps=[dict(node_id=id,stage=result['levels'][id]+1,
                                               kind=next(n['kind'] for n in result['workflow']['nodes'] if n['id']==id),
                                               state='not_run') for id in result['topological_order']])


def import_json(conn,pid,token,raw):
    builder._need(type(raw) is str and len(raw)<=builder.MAX_JSON,'workflow_size_limit')
    try: doc=builder._load(raw.encode('utf-8'))
    except UnicodeError: raise builder.WorkflowError('invalid_workflow_json') from None
    # Return normalized, currently reviewed shape, but never save/approve it.
    return dry_run(conn,pid,token,doc)


def _plan_scope(conn,pid,token,plan_id,digest=None):
    builder._integer(plan_id,1)
    builder._need(planner._ready(conn),'workflow_plan_unavailable')
    repos=planner.repositories(conn,plan_id)
    builder._need(len(repos)==1,'workflow_plan_unavailable')
    repo=repos[0]
    builder._need(repo['project_id']==pid and repo['scope_token']==token and
                  mission._attestation_binding_current(conn,repo['id'],pid,token),'workflow_plan_unavailable')
    record=conn.execute('SELECT digest,objective FROM work_plans WHERE id=?',(plan_id,)).fetchone()
    builder._need(record is not None and (digest is None or record['digest']==digest),'workflow_plan_unavailable')
    return record


def _schedule_projection(conn,pid,token,entry):
    row,spec=schedule._get(conn,entry,validate_plan=False)
    _plan_scope(conn,pid,token,spec['plan_id'],spec['plan_digest'])
    return row,spec


def catalog(conn,pid,token):
    """Only current single-project registered planner DAGs; omit foreign/stale plans before read."""
    with builder._read(conn):
        _current(conn,pid,token)
        candidates=[];saved=[]
        if planner._ready(conn):
            rows=conn.execute('''SELECT p.id,p.digest,p.objective,m.id AS mission_id
                FROM work_plans p JOIN work_plan_missions pm ON p.id=pm.plan_id JOIN missions m ON m.id=pm.mission_id
                WHERE m.project_id=? AND pm.scope_token=? AND (SELECT count(*) FROM work_plan_missions WHERE plan_id=p.id)=1
                ORDER BY p.id DESC LIMIT ?''',(pid,token,LIMIT+1)).fetchall()
            for row in rows[:LIMIT]:
                if mission._attestation_binding_current(conn,row['mission_id'],pid,token):
                    candidates.append(dict(id=row['id'],digest=row['digest'],label=project_history._preview(row['objective'])))
            more_plans=len(rows)>LIMIT
        else:more_plans=False
        if schedule._exists(conn) and planner._ready(conn):
            rows=conn.execute('''SELECT s.id FROM workflow_schedules s JOIN work_plan_missions pm ON s.plan_id=pm.plan_id
                JOIN missions m ON pm.mission_id=m.id WHERE m.project_id=? AND pm.scope_token=?
                AND (SELECT count(*) FROM work_plan_missions WHERE plan_id=s.plan_id)=1 ORDER BY s.id DESC LIMIT ?''',(pid,token,LIMIT+1)).fetchall()
            for row in rows[:LIMIT]:
                try:s,spec=_schedule_projection(conn,pid,token,row['id'])
                except ValueError:continue
                saved.append(dict(id=s['id'],key=spec['key'],enabled=bool(s['enabled']),spec=spec,digest=s['digest']))
            more_schedules=len(rows)>LIMIT
        else:more_schedules=False
        return dict(project_id=pid,plans=candidates,schedules=saved,limit=LIMIT,more_plans=more_plans,
                    more_schedules=more_schedules,execution='none')


def _review(conn,pid,token,spec):
    scope,store=_current(conn,pid,token)
    spec=schedule.validate(spec)
    _plan_scope(conn,pid,token,spec['plan_id'],spec['plan_digest'])
    schedule.inspect_dag(conn,spec)
    digest=schedule.spec_digest(spec)
    return digest,builder._hash(['agenthq/scoped-disabled-schedule-review/v1',pid,scope,store,digest])


def review_schedule(conn,pid,token,spec,*,at=None):
    """Read-only candidate from the existing scheduler's exact UTC slot math."""
    with builder._read(conn):
        digest,reviewed=_review(conn,pid,token,spec)
        at=int(time.time()) if at is None else at
        due,missed,next_at,_=schedule.upcoming({'cursor':None},spec,at)
        return dict(project_id=pid,manifest=spec,digest=digest,review_digest=reviewed,clock_utc_seconds=at,
                    due_preview=due,missed_preview=missed,next_at=next_at,new_schedule_disabled=True,
                    preview_mode='new_schedule',execution='none',saved=False)


def save_schedule(conn,pid,token,spec,review_digest):
    """Save exactly reviewed immutable schedule disabled; no toggle, no scheduler/queue/process."""
    builder._match(review_digest,builder._SHA,'invalid_schedule_review_digest')
    with builder._write(conn):
        digest,expected=_review(conn,pid,token,spec)
        builder._need(hmac.compare_digest(review_digest,expected),'workflow_schedule_review_changed')
        old=None if not schedule._exists(conn) else conn.execute('SELECT id,digest,enabled FROM workflow_schedules WHERE key=?',(spec['key'],)).fetchone()
        if old is not None:
            builder._need(old['digest']==digest and not old['enabled'],'workflow_schedule_key_unavailable')
        sid=schedule._register_validated_in_transaction(conn,spec,digest)
        return dict(project_id=pid,schedule_id=sid,digest=digest,enabled=False,saved=True,
                    replay=old is not None,execution='none')


def inspect_schedule(conn,pid,token,schedule_id,*,at=None):
    """Show actual recorded schedule, upcoming UTC preview and bounded history."""
    with builder._read(conn):
        _current(conn,pid,token)
        _schedule_projection(conn,pid,token,schedule_id)
        return dict(project_id=pid,preview=schedule.preview(conn,schedule_id,at=at),
                    history=schedule.history(conn,schedule_id),execution='none')


def action(conn,request):
    act=request['action']
    fields={'workflow_import_json':{'source'},'workflow_dry_run':{'workflow'},
            'workflow_schedule_catalog':set(),'workflow_schedule_review':{'manifest'},
            'workflow_schedule_save':{'manifest','review_digest'},'workflow_schedule_inspect':{'schedule_id'}}
    builder._need(act in fields and set(request)=={'action','project_id','project_token'}|fields[act],
                  'unexpected_workflow_workspace_fields')
    scope=(conn,request['project_id'],request['project_token'])
    if act=='workflow_import_json':return import_json(*scope,request['source'])
    if act=='workflow_dry_run':return dry_run(*scope,request['workflow'])
    if act=='workflow_schedule_catalog':return catalog(*scope)
    if act=='workflow_schedule_review':return review_schedule(*scope,request['manifest'])
    if act=='workflow_schedule_save':return save_schedule(*scope,request['manifest'],request['review_digest'])
    return inspect_schedule(*scope,request['schedule_id'])
