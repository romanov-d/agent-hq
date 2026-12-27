"""Conservative exact-Git test proposals and an explicit, non-executing approval step."""
import re
from pathlib import Path
from . import core, mission
from .review_git import commit, git, require, trees, readiness
from .review_reports import canonical, digest, load, read, sha256


def approved(path, expected):
    raw=read(path, 256*1024)
    require(digest(raw)==sha256(expected), "reviewed manifest digest mismatch")
    return load(raw),raw


def generate(repo, sha):
    entries=trees(repo,sha)
    ordinary={p for p,x in entries.items() if x[0] in ("100644","100755")}
    py=sorted(p for p in ordinary if p.startswith("tests/") and Path(p).name.startswith("test_") and p.endswith(".py"))
    safe=r"[A-Za-z0-9_][A-Za-z0-9_.-]*(?:/[A-Za-z0-9_][A-Za-z0-9_.-]*)*"
    def conventional(p):
        x=Path(p)
        return bool(re.fullmatch(safe,p) and len(p)<=128 and x.suffix in (".js",".cjs",".mjs")
                    and (x.stem=="test" or x.stem.startswith("test-") or x.stem.endswith((".test","-test","_test")) or "test" in x.parts[:-1]))
    node=sorted(p for p in ordinary if conventional(p))
    proposals=[dict(kind="patch",argv=["git","diff","--check"],timeout=30,signals=[])]
    limits=[]
    if py:
        proposals.append(dict(kind="python",argv=["python3","-m","unittest","discover","-s","tests"],
                              timeout=60,signals=[{"path":p,"blob":entries[p][2]} for p in py[:8]]))
        limits.append("Python naming signals only. Review unittest compatibility; pytest/plugin suites are not inferred.")
    else: limits.append("Python test command unknown: no conventional tracked tests/ test_*.py signal.")
    if node:
        # Keep the whole checked plan inside proof._MAX_CHECKS and exact argv bounds.
        if len(node)>120:
            limits.append("Node test set exceeds proposal budget; specify an approved subset manually.")
        else:
            for i in range(0,len(node),12):
                group=node[i:i+12]
                proposals.append(dict(kind="node",argv=["node","--test",*group],timeout=60,
                                      signals=[{"path":p,"blob":entries[p][2]} for p in group]))
            limits.append("Node filename signals only. Review use of the native test runner; no package scripts executed.")
    else: limits.append("Node test command unknown: no conventional tracked Node test files.")
    if not any(p["kind"] in ("python","node") for p in proposals):
        limits.append("No test runner proposed; patch whitespace is not functional verification.")
    return {"schema":"agenthq.qa.plan/1","sha":sha,"approval":"required","execution":"not_run",
            "proposals":proposals,"limitations":limits}


def apply(conn, mid, file, expected, title):
    plan,_=approved(file,expected)
    require(isinstance(plan,dict) and plan.get("schema")=="agenthq.qa.plan/1", "unknown test-plan schema")
    m=mission.get_mission(conn,mid)
    p=core.resolve_project(conn,m["project_id"])
    require(p and p["path"], "mission has no registered project")
    sha=plan.get("sha")
    commit(p["path"],sha)
    require(canonical(plan)==canonical(generate(p["path"],sha)), "plan is changed, stale, or not generated from this Git tree")
    require(m["base_sha"] in ("",sha),"mission base does not match reviewed plan")
    checks=[{"argv":r["argv"],"timeout":r["timeout"]} for r in plan["proposals"]]
    require(len(checks)>1, "no functional test proposal; declare manual checks instead")
    # Approval is only to record the proposed checks; verify still requires its separate explicit consent.
    require(mission.pin_base(conn,mid,sha)==sha,"mission base changed")
    task=mission.add_task(conn,mid,title,checks=checks,
        body="Operator reviewed generated task check plan SHA-256 "+expected+" at Git "+sha+". Execution requires separate consent.")
    return {"task":task["id"],"mission":mid,"base":sha,"plan_sha256":expected,"checks":checks,"execution":"not_run"}


def compare(repo, base, head):
    before, after=readiness(repo,base),readiness(repo,head)
    git(repo,"merge-base","--is-ancestor",base,head)
    rows=[]
    for old,new in zip(before["categories"],after["categories"]):
        require(old["category"]==new["category"],"readiness rules changed")
        change=("signal_added" if old["state"]=="unknown" and new["state"]=="observed" else
                "signal_removed" if old["state"]=="observed" and new["state"]=="unknown" else "unchanged")
        rows.append(dict(category=new["category"],before=old,after=new,change=change))
    return {"schema":"agenthq.qa.readiness/1","base":base,"head":head,
            "rules_version":before["inspector_version"],"categories":rows,
            "new_signals":[r["category"] for r in rows if r["change"]=="signal_added"],
            "lost_signals":[r["category"] for r in rows if r["change"]=="signal_removed"],
            "fix_queue":[dict(category=r["category"],action=r["after"]["next_step"]) for r in rows if r["after"]["state"]=="unknown" or r["after"]["execution"]=="unknown"],
            "execution":"not_run","meaning":"Tracked signals, not measured effectiveness or passing checks."}
