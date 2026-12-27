"""Populate a newly created, marked synthetic sandbox for workstream UI tests."""
import json
import os
from pathlib import Path
import subprocess
from agenthq import core, mission, sandbox_store, workspace_records as ws

db=core.connect()
sandbox_store.marked(db)
root=Path(os.environ["AGENTHQ_DB"]).parent
def git(path,*args):
    return subprocess.check_output(["git","-C",str(path),*args],text=True,stderr=subprocess.DEVNULL).strip()
def project(name):
    p=root/name;p.mkdir()
    git(p,"init","-q")
    git(p,"config","user.name","Synthetic fixture")
    git(p,"config","user.email","fixture@localhost")
    (p/"AGENTS.md").write_text("Fixture guidance. Review before running.\n")
    (p/"spec.md").write_text("Aster test needle. Only selected files may be read.\n")
    (p/"not-selected.md").write_text("UNSELECTED_FIXTURE_NEEDLE\n")
    git(p,"add",".");git(p,"commit","-qm","fixture")
    return core.register(db,str(p)),git(p,"rev-parse","HEAD")
a,sha=project("Aster")
b,_=project("Birch")
pid,token=a["id"],a["scope_token"]
m=mission.create_mission(db,pid,"Synthetic release")["id"]
mission.pin_base(db,m,sha)
checks=[{"argv":["python3","-m","unittest"],"timeout":15}]
t1=mission.add_task(db,m,"Write the parser",checks=checks)["id"]
t2=mission.add_task(db,m,"Inspect the parser")["id"]
t3=mission.add_task(db,m,"Next scoped task")["id"]
one=mission.claim_next(db,m,"fixture worker one")
two=mission.claim_next(db,m,"fixture worker two")
mission.checkpoint(db,t1,one["lease_token"],sha,a["path"],session_id="fixture-private-record")
art=ws.create_node(db,pid,token,"artifact","Parser spec anchor","",sha,"spec.md")
msg=ws.send(db,pid,token,t1,t2,one["lease_token"],"handoff","Review parser behavior",
            "Worker report, reference only: see committed spec.",art["id"])
ws.acknowledge(db,pid,token,t2,two["lease_token"],msg["id"])
mission.finish_attempt(db,t1,one["lease_token"],"review")
mission.record_verification(db,t1,one["attempt_id"],sha,False,[dict(argv=checks[0]["argv"],exit_code=1)])
ws.create_node(db,b["id"],b["scope_token"],"wiki","Birch-only record","No relation to Aster")
print(json.dumps({"project_id":pid,"project_token":token,"commit":sha,"task":t3,"artifact":art["id"]}))
