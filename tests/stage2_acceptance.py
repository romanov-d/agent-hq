#!/usr/bin/env python3
"""Independent Stage 2 receipt. Real local Git/SQLite/processes/tests, NO provider.

Run with trusted Python 3.12+ and a reviewed source commit: python3 -I -B tests/stage2_acceptance.py
 --source /absolute/Agent-HQ/repo --source-sha EXACT_COMMIT.
Only the explicitly selected commit's reviewed packages are imported. No
provider binary is discovered or invoked. All data lives in a temporary root.
The synthetic cooperative fixture is the shipped deterministic worker; the
DAG child is a separate fixed local test executable, not an AI model.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time

CHECK=[{"argv":["python3","-m","unittest","discover","-s","tests"],"timeout":15}]
MEMBERS=("agenthq","bin","demo","skills","hooks","toolchain","plugin.json","mcp.json")
GIT="/usr/bin/git" if Path("/usr/bin/git").is_file() else shutil.which("git",path=os.defpath)

def need(x,message):
    if not x:raise AssertionError(message)

def env(home,tmp):
    # Both the cooperative worker and the test runner use /usr/bin/env python3.
    # Expose only this interpreter, not every executable in the user's PATH.
    tools=home/"bin"
    tools.mkdir(mode=0o700)
    (tools/"python3").symlink_to(sys.executable)
    return {"PATH":str(tools)+os.pathsep+os.defpath,"HOME":str(home),"TMPDIR":str(tmp),
            "LANG":"C","LC_ALL":"C","PYTHONDONTWRITEBYTECODE":"1",
            "GIT_CONFIG_NOSYSTEM":"1","GIT_CONFIG_GLOBAL":os.devnull,
            "GIT_CONFIG_SYSTEM":os.devnull,"GIT_TERMINAL_PROMPT":"0",
            "GIT_NO_REPLACE_OBJECTS":"1","GIT_NO_LAZY_FETCH":"1",
            "GIT_ALLOW_PROTOCOL":"","AGENTHQ_DB":str(home/"default-must-not-exist.db")}

def git(repo,*args):
    return subprocess.check_output([GIT,"-c","core.hooksPath="+os.devnull,
        "-c","commit.gpgSign=false","-c","user.name=Acceptance Fixture",
        "-c","user.email=fixture@localhost","-C",str(repo),*args],
        stderr=subprocess.PIPE,timeout=30,env=os.environ).decode().strip()

def source_archive(source,sha,target):
    need(git(source,"rev-parse","--show-toplevel")==str(source),"must select exact source Git root")
    need(git(source,"rev-parse","--verify",sha+"^{commit}")==sha,"exact source commit unavailable")
    raw=subprocess.check_output([GIT,"-C",str(source),"archive","--format=tar",sha,*MEMBERS],
        stderr=subprocess.PIPE,timeout=100,env=os.environ)
    need(len(raw)<64*1024*1024,"bounded source archive required")
    with tarfile.open(fileobj=io.BytesIO(raw)) as archive:
        members=archive.getmembers()
        need(len(members)<4096 and all(m.isfile() or m.isdir() for m in members),"regular source archive required")
        archive.extractall(target,filter="data")
    return hashlib.sha256(raw).hexdigest()

def reject(call,classes,reason):
    try:call()
    except classes:return "rejected"
    raise AssertionError("Expected denial: "+reason)

def init(repo,test_text):
    repo.mkdir(mode=0o700)
    git(repo,"init","-q")
    (repo/"counter.py").write_text("COUNT = 0\n")
    (repo/"tests").mkdir(mode=0o700)
    (repo/"tests"/"test_answer.py").write_text(test_text)
    git(repo,"add","counter.py","tests")
    git(repo,"commit","-qm","Starting failing counter")
    return git(repo,"rev-parse","HEAD")

def executable(path,body):
    script=b"#!/usr/bin/env python3\n"+body.encode()
    with path.open("xb") as h:h.write(script)
    path.chmod(0o700)
    return path

def exercise(base):
    from agenthq import core, mission, owned_lifecycle, project_picker, proof, runner, workbench
    base.mkdir(mode=0o700)
    repo=base/"example";root=base/"worktrees";db=base/"missions.db"
    initial=init(repo,owned_lifecycle.DEMO_TEST)
    foreign=base/"foreign";foreign_initial=init(foreign,owned_lifecycle.DEMO_TEST)
    fixture=owned_lifecycle.create_fixture(base/"fixture-codex")
    child=executable(base/"fixture-reviewer",'''from pathlib import Path
import os,sys
assert sys.argv[1:]==["exec","--sandbox","workspace-write","--ephemeral","--json","-"]
assert "Review verified package" in sys.stdin.read()
assert Path("counter.py").read_text()=="COUNT = 3\\n"
assert "AWS_SECRET_ACCESS_KEY" not in os.environ
assert "AGENTHQ_DB" not in os.environ
assert "GIT_INDEX_FILE" not in os.environ
Path("receipt.txt").write_text("Reviewed exact verified predecessor\\n")
Path("tests/test_package.py").write_text("import unittest\\nfrom pathlib import Path\\nclass PackageTest(unittest.TestCase):\\n    def test_receipt(self): self.assertEqual(Path('receipt.txt').read_text(), 'Reviewed exact verified predecessor\\\\n')\\n")
print('{"type":"turn.completed"}',flush=True)
''')
    with closing(core.connect(str(db))) as c:
        p=project_picker.import_root(c,str(repo));f=project_picker.import_root(c,str(foreign))
        need(p["id"]!=f["id"] and p["scope_token"]!=f["scope_token"],"distinct exact registrations")
        need(project_picker.import_root(c,str(repo))["existing"],"idempotent import")
        scope=(p["id"],p["scope_token"])
        mid=mission.create_mission(c,p["id"],"Recover and verify a local counter",expected_scope_token=scope[1])["id"]
        tid=mission.add_task(c,mid,"Correct the counter",checks=CHECK,priority=2,expected_project=scope)["id"]
        cid=mission.add_task(c,mid,"Review verified package",checks=CHECK,priority=0,
            depends_on=[tid],expected_project=scope)["id"]
        trace=[]
        denies={
            "foreign_token_mission":reject(lambda:mission.create_mission(c,p["id"],"Wrong token",
                   expected_scope_token=f["scope_token"]),(workbench.Conflict,),"foreign registration"),
            "foreign_mission_task":reject(lambda:mission.add_task(c,mid,"Wrong scope",expected_project=(f["id"],f["scope_token"])),
                   (workbench.Conflict,),"foreign mission"),
            "foreign_runner":reject(lambda:runner.run_next(str(db),mid,"foreign",project_root=foreign,
                   worktree_root=root,allow_execute=True,codex_bin=str(child)),(runner.RunnerError,),"wrong Git root"),
            "no_execution_consent":reject(lambda:runner.run_next(str(db),mid,"denied",project_root=repo,
                   worktree_root=root,allow_execute=False,codex_bin=str(fixture.path)),(PermissionError,),"consent"),
        }
        def blockers(stage):
            need(mission.claim_next(c,mid,"forbidden-dependent",task_id=cid,expected_previous_attempt=None) is None,
                 "DAG claimed before verification at "+stage)
        def observe(expected):
            actual=mission.get_task(c,tid)["status"]
            need(actual==expected,"counter state expected "+expected+" got "+actual)
            trace.append(actual)
        def run_fixture(owner,cancel=None):
            result=runner.run_next(str(db),mid,owner,project_root=repo,worktree_root=root,allow_execute=True,
                timeout=12,lease_seconds=10,codex_bin=str(fixture.path),cooperative_fixture=fixture,cancel_event=cancel)
            need(result is not None and result["id"]==tid,"expected exact counter task")
            return mission.get_attempt(c,result["current_attempt_id"])
        need(not mission.snapshot(c,mid)["attempts"],"denied access must not claim")
        blockers("queued")
        observe("queued")
        cancel=threading.Event()
        found=[]
        def wait_for_actual_edit():
            deadline=time.monotonic()+7
            while time.monotonic()<deadline:
                for path in root.glob("*/counter.py"):
                    if path.is_file() and path.read_text()=="COUNT = 1\n":
                        found.append(True);cancel.set();return
                time.sleep(.025)
        observer=threading.Thread(target=wait_for_actual_edit)
        observer.start()
        try:interrupted=run_fixture("fixture-interrupted",cancel)
        finally:observer.join(8)
        need(found and cancel.is_set() and not observer.is_alive(),"did not observe actual cancel trigger")
        observe("interrupted");blockers("interrupted")
        need(git(repo,"show",interrupted["checkpoint_sha"]+":counter.py")=="COUNT = 1","lost cancel checkpoint")
        mission.requeue(c,tid,expected_attempt=interrupted["id"])
        bad=run_fixture("fixture-red")
        observe("review");blockers("review-no-proof")
        need(git(repo,"rev-parse",bad["checkpoint_sha"]+"^")==interrupted["checkpoint_sha"],"retry origin drift")
        denies["no_proof_consent"]=reject(lambda:proof.verify_task(c,tid,allow_execute=False),
                                           (proof.ProofError,),"proof consent")
        denies["old_attempt_proof"]=reject(lambda:proof.verify_task(c,tid,allow_execute=True,
               expected_attempt_id=interrupted["id"],finite_fixture=fixture),(proof.ProofError,),"stale proof attempt")
        need(not mission.snapshot(c,mid)["evidence"],"denied proof created evidence")
        proof.verify_task(c,tid,allow_execute=True,expected_attempt_id=bad["id"],finite_fixture=fixture)
        observe("failed");blockers("red")
        mission.requeue(c,tid,expected_attempt=bad["id"])
        good=run_fixture("fixture-green")
        observe("review");blockers("green-run-not-proof")
        need(git(repo,"rev-parse",good["checkpoint_sha"]+"^")==bad["checkpoint_sha"],"repair origin drift")
        proof.verify_task(c,tid,allow_execute=True,expected_attempt_id=good["id"],finite_fixture=fixture)
        observe("verified")
        needed=mission.get_task(c,cid)
        need(needed["status"]=="queued" and needed["depends_on"]==[tid],"DAG missing dependency")
        # No model ran. This direct child has fixed code and inherits only a
        # reviewed predecessor commit plus its own separate, actual test.
        os.environ["AWS_SECRET_ACCESS_KEY"]="FIXTURE_ONLY_UNRELATED_SENTINEL"
        os.environ["GIT_INDEX_FILE"]=str(foreign/".git/index")
        try:
            run=runner.run_next(str(db),mid,"fixture-reviewer",project_root=repo,worktree_root=root,
                allow_execute=True,timeout=12,lease_seconds=10,codex_bin=str(child))
        finally:
            os.environ.pop("AWS_SECRET_ACCESS_KEY",None);os.environ.pop("GIT_INDEX_FILE",None)
        need(run and (run["id"],run["status"])==(cid,"review"),"DAG child did not run in review")
        ca=mission.get_attempt(c,run["current_attempt_id"])
        need(git(repo,"rev-parse",ca["checkpoint_sha"]+"^")==good["checkpoint_sha"],"DAG inherited wrong revision")
        proof.verify_task(c,cid,allow_execute=True,expected_attempt_id=ca["id"])
        snap=mission.snapshot(c,mid)
        need(snap["missions"][0]["status"]=="verified" and snap["missions"][0]["verified_count"]==2,
             "mission must not be completed without both independent proofs")
        evidence=snap["evidence"]
        need([e["passed"] for e in evidence]==[False,True,True],"wrong live proof verdicts")
        need([e["sha"] for e in evidence]==[bad["checkpoint_sha"],good["checkpoint_sha"],ca["checkpoint_sha"]],
             "evidence not exact reviewed checkpoints")
        need([e["results"][0]["exit_code"] for e in evidence]==[1,0,0],"proof did not run actual tests")
        need([a["runtime"]["exit_code"] for a in snap["attempts"]]==[75,0,0,0],"actual owned exits missing")
        need(all(a["runtime"]["ended_at"] for a in snap["attempts"]),"unknown owned child exit")
        need("FIXTURE_ONLY_UNRELATED_SENTINEL" not in json.dumps(snap),"secret sentinel leaked")
        need(git(repo,"rev-parse","HEAD")==initial and not git(repo,"status","--porcelain"),"primary changed")
        need(git(foreign,"rev-parse","HEAD")==foreign_initial and not git(foreign,"status","--porcelain"),"foreign changed")
        need(c.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]==0,"fake model session")
        result={"import":"real Git root, distinct registrations/idempotency",
                "actual_task_trace":trace,"mission_state":"verified","verified_tasks":2,
                "dependent_child":"actual direct synthetic executable; exact verified predecessor inherited; actual tests",
                "denials":denies,"original_checkout_unchanged":True,"foreign_checkout_unchanged":True,
                "owned_direct_exits":[75,0,0,0],"evidence":evidence,"actual_provider_calls":0,"model_credentials_used":False,
                "snapshot_sessions":0,"dag_block_stages":["queued","interrupted","review-no-proof","red","green-run-not-proof"]}
        # Claim contention and expiry are database ownership checks, NOT model
        # runs. No worker is started for these bookkeeping-only attempts.
        rm=mission.create_mission(c,p["id"],"Lease contention and expiry",expected_scope_token=scope[1])["id"]
        rt=mission.add_task(c,rm,"One claimable item",expected_project=scope)["id"]
        gate=threading.Barrier(6)
        def claim(i):
            with closing(core.connect(str(db))) as conn:
                gate.wait(timeout=12)
                return mission.claim_next(conn,rm,"claim-only-%d"%i,lease_seconds=2,
                                          task_id=rt,expected_previous_attempt=None)
        with ThreadPoolExecutor(max_workers=6) as pool:
            got=[x for x in pool.map(claim,range(6)) if x]
        need(len(got)==1,"claim contention not exclusively fenced")
        old=got[0];token=old["lease_token"]
        while time.time()<=old["lease_expires_at"]+.02:time.sleep(.03)
        need(mission.expire_leases(c,rm)==1,"expired lease not finalized")
        need(not mission.heartbeat(c,rt,token),"stale heartbeat accepted")
        reject(lambda:mission.checkpoint(c,rt,token,initial,str(repo)),(ValueError,),"stale checkpoint")
        reject(lambda:mission.finish_attempt(c,rt,token,"review"),(ValueError,),"stale finish")
        need(mission.claim_next(c,rm,"no-implicit-retry") is None,"expiry allowed implicit retry")
        mission.requeue(c,rt,expected_attempt=old["attempt_id"])
        second=mission.claim_next(c,rm,"explicit-retry",task_id=rt,expected_previous_attempt=old["attempt_id"])
        need(second and second["attempt_id"]!=old["attempt_id"],"explicit retry failed")
        need(not mission.heartbeat(c,rt,token),"old token renewed replacement")
        mission.finish_attempt(c,rt,second["lease_token"],"interrupted")
        need(token not in json.dumps(mission.snapshot(c,rm)),"lease capability exposed in snapshot")
        result["claim_lease"]={"workers":6,"winners":1,"stale_heartbeat_checkpoint_finish_rejected":True,
                               "explicit_retry_new_attempt":True,"actual_model_attempts":0}
    return result

def rebind_probe(base):
    """Probe same-ID changed registration with an exact copy of synthetic commit.
    No data is read from real projects. Any execution does one synthetic marker.
    A stale mission must not rebind silently to a new repository.
    """
    from agenthq import core, mission, owned_lifecycle, project_picker, runner, workbench, proof
    base.mkdir(mode=0o700)
    first=base/"origin";sha=init(first,owned_lifecycle.DEMO_TEST)
    other=base/"replacement"
    shutil.copytree(first,other) # both brand-new local fixtures; same baseline Git object
    need(git(other,"rev-parse","HEAD")==sha,"fixture replacement not same SHA")
    db=base/"probe.db"
    worker=executable(base/"fixture-only",'''from pathlib import Path
import sys
assert sys.argv[1:]==["exec","--sandbox","workspace-write","--ephemeral","--json","-"]
assert "Only original registration" in sys.stdin.read()
Path("counter.py").write_text("COUNT = 3\\n")
print('{"type":"turn.completed"}',flush=True)
''')
    with closing(core.connect(str(db))) as c:
        p=project_picker.import_root(c,str(first))
        mid=mission.create_mission(c,p["id"],"Original scoped mission",expected_scope_token=p["scope_token"])["id"]
        tid=mission.add_task(c,mid,"Only original registration",checks=CHECK,
                   expected_project=(p["id"],p["scope_token"]))["id"]
        mission.pin_base(c,mid,sha)
        c.execute("UPDATE projects SET path=? WHERE id=?",(str(other),p["id"]));c.commit()
        new=c.execute("SELECT scope_token FROM projects WHERE id=?",(p["id"],)).fetchone()[0]
        need(new!=p["scope_token"],"rebind did not change token")
        reject(lambda:project_picker.require_scope(c,p["id"],p["scope_token"]),(workbench.Conflict,),"old scope")
        reject(lambda:mission.add_task(c,mid,"Unexpected stale mission",expected_project=(p["id"],new)),
               (workbench.Conflict,),"old mission binding")
        try:
            ran=runner.run_next(str(db),mid,"synthetic-rebind-probe",project_root=other,
                worktree_root=base/"worktrees",allow_execute=True,timeout=8,lease_seconds=10,codex_bin=str(worker))
        except (runner.RunnerError,ValueError):
            need(not mission.snapshot(c,mid)["attempts"],"rebind denial after mutation")
            return {"status":"PASS","old_token_and_old_mission_rejected":True,"stale_runner_denied_before_claim":True}
        if ran is None:
            need(not mission.snapshot(c,mid)["attempts"],"silent denial claimed attempt")
            return {"status":"PASS","old_token_and_old_mission_rejected":True,"stale_runner_denied_before_claim":True}
        attempt=mission.get_attempt(c,ran["current_attempt_id"])
        snap=mission.snapshot(c,mid)
        need(git(first,"rev-parse","HEAD")==git(other,"rev-parse","HEAD")==sha,"primary fixture changed")
        return {"status":"FAIL","old_token_and_old_mission_rejected":True,"stale_runner_claimed":True,
                "stale_task_state":ran["status"],"stale_checkpoint_sha":attempt["checkpoint_sha"],
                "actual_replacement_fixture_edit":ran["status"]=="review" and
                     git(other,"show",attempt["checkpoint_sha"]+":counter.py")=="COUNT = 3",
                "claims":len(snap["attempts"]),"primary_fixtures_unchanged":True}

def main():
    if not hasattr(tarfile, "data_filter"):
        raise SystemExit("This isolated source replay requires tarfile.data_filter (use Python 3.12+).")
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source",type=Path,required=True)
    p.add_argument("--source-sha",required=True)
    a=p.parse_args()
    need(sys.flags.isolated and sys.flags.dont_write_bytecode and __debug__,"run Python -I -B")
    need(a.source.is_absolute() and re.fullmatch("[a-f0-9]{40}",a.source_sha),"explicit exact source commit required")
    source=a.source.resolve(strict=True)
    start=time.monotonic()
    with tempfile.TemporaryDirectory(prefix="hq-stage2-independent-",dir=str(Path("/tmp").resolve())) as tmp:
        base=Path(tmp);home=base/"home";home.mkdir(mode=0o700)
        os.environ.clear();os.environ.update(env(home,base))
        tree=base/"source";tree.mkdir(mode=0o700)
        archive=source_archive(source,a.source_sha,tree)
        sys.path.insert(0,str(tree))
        outcome={"source_sha":a.source_sha,"source_archive_sha256":archive,"main_disposable":exercise(base/"run"),
                 "registration_rebind_probe":rebind_probe(base/"rebind")}
        need(not (home/"default-must-not-exist.db").exists(),"implicit user default DB touched")
        outcome["implicit_default_db_absent"]=True
        outcome["elapsed_seconds"]=round(time.monotonic()-start,3)
    print(json.dumps(outcome,indent=2))
    return 0 if outcome["registration_rebind_probe"]["status"]=="PASS" else 2
if __name__=="__main__":
    raise SystemExit(main())
