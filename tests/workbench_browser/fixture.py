"""Create a synthetic fixture only in a new, explicitly selected test database."""
import os
from pathlib import Path

db_path = os.environ.get("AGENTHQ_DB")
if not db_path or Path(db_path).exists():
    raise RuntimeError("The test requires AGENTHQ_DB pointing to a new file")

from agenthq import core,mission as m
db=core.connect()
p=db.execute("INSERT INTO projects(slug,name) VALUES('sample','Signal Garden')").lastrowid
db.commit()
t=core.add_task(db,'Review the release labels',p,status='review',assignee='Garden team')
core.set_task(db,t,tags='release, ui')
core.add_task(db,'Brush the release notes',p,due='2025-01-02')
with db:
    db.execute("INSERT INTO sessions(project_id,session_id,cwd,started_at,ended_at,provider,workstream) VALUES(?,'synthetic-id','/tmp/synthetic','2026-01-01 10:00:00','2026-01-01 10:15:00','codex','Garden journal')",(p,))
    db.execute("INSERT INTO sessions(project_id,started_at,provider,workstream) VALUES(?,'2026-02-01 09:00:00','dummy-agent','Fixtures')",(p,))
mid=m.create_mission(db,p,'Spring checkpoint')["id"]
check=[{'argv':['python3','-m','unittest'],'timeout':20}]
for label,state in [('Parser','verified'),('Gate','failed'),('Release','review'),('Clock','running')]:
    tid=m.add_task(db,mid,label,checks=check)["id"];r=m.claim_next(db,mid,'agent-'+label.lower())
    if state=='running':
        with db: db.execute("UPDATE mission_attempts SET lease_expires_at=1 WHERE id=?",(r['attempt_id'],))
    else:
        sha='a'*40
        m.checkpoint(db,tid,r['lease_token'],sha,'/tmp/synthetic-project');m.finish_attempt(db,tid,r['lease_token'],'review')
        if state!='review':
            m.record_verification(db,tid,r['attempt_id'],sha,state=='verified',[dict(argv=check[0]['argv'],exit_code=0 if state=='verified' else 1)])
