#!/usr/bin/env python3
"""One local, credential-free Focus Status demonstration; never a model run.

This wrapper composes the existing module APIs and actual fixture receipts.
Run only from a new, reviewed Git checkout with already installed local tools.
"""
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
LABELS=("B","X","F","R")
EXPECTED={"B":"pass","X":"fail","F":"pass","R":"fail"}
NATIVE_CHECK=["node","--test","tests/status.test.mjs"]
STEP="expect-focus-after-save"


class DemoIncomplete(ValueError):
    pass


class DemoMismatch(ValueError):
    pass


def need(ok,message):
    if not ok:raise DemoMismatch(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path,value):
    raw=(json.dumps(value,ensure_ascii=True,sort_keys=True,indent=2,allow_nan=False)+"\n").encode()
    with path.open("xb") as out:out.write(raw)
    path.chmod(0o600)
    return sha(raw)


def git(repo,*args):
    result=subprocess.run(["git","-c","core.hooksPath=/dev/null","-c","commit.gpgSign=false",
                           "-c","core.fsmonitor=false","-C",str(repo),*args],capture_output=True,
                          timeout=30,check=False)
    if result.returncode or len(result.stdout)>1024*1024:
        raise DemoIncomplete("local Git operation did not complete")
    return result.stdout.decode("utf-8").strip()


def absolute_tool(value,name):
    if not value:
        value=shutil.which(name)
    if not value:
        raise DemoIncomplete(name+" required")
    p=Path(value).expanduser()
    if not p.is_absolute() or p.name!=name or not p.is_file() or not os.access(p,os.X_OK):
        raise DemoIncomplete("select a trusted installed "+name+" executable")
    return p


def local_directory(value,name):
    if not value:
        raise DemoIncomplete("explicit existing "+name+" required")
    p=Path(value).expanduser()
    if not p.is_absolute() or not p.is_dir():
        raise DemoIncomplete("explicit existing local "+name+" directory required")
    return p.resolve(strict=True)


def environment(args,root):
    # Explicit reviewed local executables and installed browser paths. No
    # dependency installation, API keys, proxy credentials or personal HOME.
    node=absolute_tool(args.node,"node")
    git_bin=absolute_tool(shutil.which("git"),"git")
    playwright=local_directory(args.playwright_module or os.environ.get("PLAYWRIGHT_MODULE"),"Playwright module")
    cache=local_directory(args.browser_cache or os.environ.get("PLAYWRIGHT_BROWSERS_PATH"),"browser cache")
    home=root/"fixture-home";home.mkdir(mode=0o700)
    temp=root/"fixture-tmp";temp.mkdir(mode=0o700)
    path=os.pathsep.join(str(p) for p in dict.fromkeys((node.parent,git_bin.parent,Path(sys.executable).parent,
                                                         Path("/usr/bin"),Path("/bin"))))
    env={"PATH":path,"HOME":str(home),"TMPDIR":str(temp),"LANG":"C","LC_ALL":"C",
         "PYTHONDONTWRITEBYTECODE":"1","PYTHONNOUSERSITE":"1",
         "GIT_CONFIG_NOSYSTEM":"1","GIT_CONFIG_GLOBAL":os.devnull,"GIT_CONFIG_SYSTEM":os.devnull,
         "GIT_TERMINAL_PROMPT":"0","GIT_NO_LAZY_FETCH":"1","GIT_NO_REPLACE_OBJECTS":"1",
         "GIT_ALLOW_PROTOCOL":"","PLAYWRIGHT_MODULE":str(playwright),"PLAYWRIGHT_BROWSERS_PATH":str(cache),
         "AGENTHQ_DB":str(root/"workspace.sqlite"),"CODEX_HOME":str(home/"unused-codex")}
    return node,env


def generate(root,node,source_sha):
    script=ROOT/"demo"/"flagship_fixture.py"
    dest=root/"generated"
    result=subprocess.run([sys.executable,"-I","-B",str(script),"--out",str(dest),
                           "--allow-local-fixture","--node",str(node)],capture_output=True,timeout=180)
    if result.returncode:
        raise DemoIncomplete("fixture generator did not complete all native observations")
    receipt=read_json(dest/"fixture-receipt.json")
    need(receipt["schema"]=="agenthq.flagship.fixture/1" and receipt["source_sha"]==source_sha and
         receipt["source_script_sha256"]==sha(script.read_bytes()) and receipt["no_provider_calls"]==0,
         "fixture source identity does not match exact checkout")
    need(receipt["repo"]=="fixture" and receipt["journey"]=="fixture/journey.json",
         "unexpected generated fixture layout")
    repo=dest/"fixture";journey=dest/"fixture"/"journey.json"
    need(receipt["journey_sha256"]==sha(journey.read_bytes()),"fixture journey digest differs")
    revisions=receipt["revisions"]
    need([r["label"] for r in revisions]==list(LABELS),"expected four observed revisions")
    initial=git(repo,"rev-parse","HEAD")
    need(initial==revisions[-1]["sha"],"fixture generator HEAD not R")
    parent=None;scenarios=set();tests=set()
    for row in revisions:
        label=row["label"];candidate=row["sha"];expected=EXPECTED[label]
        chain=git(repo,"rev-list","--parents","-n","1",candidate).split()
        need(chain==([candidate] if parent is None else [candidate,parent]) and row["parent"]==parent,
             "fixture commits do not form the declared history")
        scenarios.add(git(repo,"rev-parse",candidate+":journey.json"))
        tests.add(git(repo,"rev-parse",candidate+":tests/status.test.mjs"))
        node_test=row["node_test"];python_test=row["python_test"]
        need(node_test["exit_code"]==(0 if expected=="pass" else 1) and node_test["status"]==expected and
             node_test["tests"]==3 and node_test["skipped"]==0 and
             python_test["exit_code"]==0 and python_test["status"]=="pass" and
             python_test["tests"]==2 and python_test["skipped"]==0,"generator native check outcome differed")
        for kind,observation in (("node",node_test),("python",python_test)):
            expected_path="native/%s-%s.txt"%(label,kind)
            need(observation["output_path"]==expected_path and
                 observation["output_sha256"]==sha((dest/expected_path).read_bytes()),
                 "native fixture output digest differs")
        parent=candidate
    need(len(scenarios)==len(tests)==1,"fixture check or journey changed across commits")
    return receipt,repo,read_json(journey),initial


def inspect_journey(folder,observed,base,candidate,expected):
    need(observed["baseline"]["commit"]==base and observed["candidate"]["commit"]==candidate,
         "browser revision evidence mismatch")
    for side,verdict in (("baseline","pass"),("candidate",expected)):
        cases=observed[side]["cases"]
        need(len(cases)==2 and [case["browser"] for case in cases]==["chromium","webkit"],
             "both exact browser profiles must be observed")
        for n,case in enumerate(cases,1):
            if case["status"]=="incomplete":
                raise DemoIncomplete("browser journey did not observe a complete case")
            need(case["status"]==verdict and case["runtime_exit"]==(0 if verdict=="pass" else 1),
                 "browser outcome differs from the declared fixture")
            step=next((x for x in case["steps"] if x["id"]==STEP),None)
            need(step is not None and step["status"]==verdict and
                 step.get("matched") is (verdict=="pass") and
                 (verdict=="pass" or step.get("failure_class")=="assertion_mismatch"),
                 "browser did not measure the actual status assertion")
            dest=folder/"journey"/side/("case-%02d"%n)
            need(sha((dest/"actual.png").read_bytes())==case["screenshot_sha256"] and
                 sha((dest/"report.json").read_bytes())==case["report_sha256"],
                 "browser screenshot or report digest differs")
    return observed["candidate"]["cases"]


def run(root,node,source_sha):
    # Import the exact repository's established APIs, only after environment
    # setup; no account or model runtime is invoked.
    sys.path.insert(0,str(ROOT))
    from agenthq import core, mission, proof, qa_receipts, review_packet, qa_cli, anti_slop, immune
    from agenthq.review_reports import canonical,digest
    generated,repo,inner,initial=generate(root,node,source_sha)
    results=[];incident=None;fingerprint=None
    branches=root/"worktrees";branches.mkdir(mode=0o700)
    checks=[{"argv":NATIVE_CHECK,"timeout":15}]
    with closing(core.connect(str(root/"workspace.sqlite"))) as conn:
        project=core.register(conn,str(repo),name="Focus Status – local fixture")
        pid=project["id"];token=project["scope_token"]
        mid=mission.create_mission(conn,pid,"Flagship: observe one status regression")["id"]
        base=generated["revisions"][0]["sha"];mission.pin_base(conn,mid,base)
        try:
            for revision in generated["revisions"]:
                label=revision["label"];candidate=revision["sha"];expected=EXPECTED[label]
                folder=root/("revision-"+label);folder.mkdir(mode=0o700)
                git(repo,"switch","--detach",candidate)
                tid=mission.add_task(conn,mid,"Observe Focus Status "+label,checks=checks)["id"]
                job=mission.claim_next(conn,mid,"local-fixture",task_id=tid)
                need(job is not None,"real HQ fixture attempt not claimed")
                aid=job["attempt_id"];name="m%d-t%d-a%d"%(mid,tid,aid);tree=branches/name
                git(repo,"worktree","add","-b","agent-hq/"+name,str(tree),candidate)
                mission.checkpoint(conn,tid,job["lease_token"],candidate,str(tree))
                mission.finish_attempt(conn,tid,job["lease_token"],"review")
                c=qa_receipts.context(conn,aid)
                need(c["head"]==candidate and c["base"]==base,"attempt does not match exact fixture SHA")
                outer={"schema":"agenthq.qa.journey-run/1","base":c["base"],"head":c["head"],
                       "project_id":c["qa_scope"]["project_id"],
                       "registration_digest":c["qa_scope"]["registration_digest"],"journey":inner}
                raw=canonical(outer);manifest=folder/"journey-manifest.json";manifest.write_bytes(raw)
                manifest_hash=digest(raw)
                review_packet.declare(conn,aid,["journey"],journey_manifest=manifest,journey_sha256=manifest_hash)
                journey=qa_cli.collect(conn,aid,"journey",manifest,manifest_hash,folder/"journey",
                                       allow_execute=True,bind=True)
                observed=journey["result"]
                if observed["status"]=="incomplete":
                    raise DemoIncomplete("browser journey was incomplete at "+label)
                need(observed["status"]==expected and observed["candidate"]["commit"]==candidate and
                     journey["head"]==candidate,"actual browser candidate differs at "+label)
                native=proof.verify_task(conn,tid,allow_execute=True)
                packet=review_packet.packet(conn,aid)
                need(native["status"]==("verified" if expected=="pass" else "failed") and
                     packet["tests"]["status"]==expected and packet["head"]==candidate and
                     packet["verdict"]==expected,"composite proof differs at "+label)
                need(len(packet["tests"]["runs"])==1 and packet["tests"]["runs"][0]["exit_code"]==
                     (0 if expected=="pass" else 1) and not packet["tests"]["runs"][0]["timed_out"] and
                     not packet["tests"]["runs"][0]["output_truncated"],"native proof not an observed assertion outcome")
                artifact=packet["artifacts"]["journey"]
                ref={"attempt":aid,"receipt_id":artifact["receipt_id"],"receipt_sha256":journey["receipt_sha256"]}
                need(qa_receipts.lookup(conn,aid,ref["receipt_id"])==journey,
                     "exact persisted QA receipt differs")
                need(packet["required"]==["journey"] and packet["journey_gate"]["required"] is True and
                     packet["journey_gate"]["status"]==expected and artifact["origin"]=="local_runner" and
                     artifact["checkpoint"]==candidate and artifact["observed"]==expected and
                     artifact["receipt_sha256"]==ref["receipt_sha256"] and artifact["receipt_id"]==ref["receipt_id"],
                     "composite proof is not bound to the exact observed journey")
                cases=inspect_journey(folder,observed,base,candidate,expected)
                chrome=cases[0]
                policy={"schema":"agenthq.slop-policy/1","project_id":pid,
                        "registration":qa_receipts.registration(conn,pid,token),"commit":candidate,
                        "paths":["tooling/status_export.py"],"rules":["python-exact-duplicate-v1"],
                        "marker_paths":[],"allowlist":[]}
                audit_raw=canonical(policy)
                static=anti_slop.audit(conn,pid,token,audit_raw,digest(audit_raw))
                report_body=dict(static);report_hash=report_body.pop("report_sha256")
                need(digest(canonical(report_body))==report_hash and static["commit"]==candidate and
                     static["coverage"]["complete"] and static["unsuppressed_count"]==(1 if label=="X" else 0),
                     "exact static duplicate observation differs at "+label)
                if label=="X":
                    need(len(static["findings"])==1 and len(static["findings"][0]["anchors"])==2,
                         "duplicate finding missing exact source anchors")
                    plan=immune.preview_record(conn,pid,token,ref,chrome["case_id"],STEP)
                    event=immune.record(conn,pid,token,ref,chrome["case_id"],STEP,
                                        reviewed_digest=plan["review_digest"],allow_owner=True)
                    incident=event["incident"];fingerprint=plan["fingerprint"]
                    need(event["changed"],"actual incident candidate not created")
                elif label=="F":
                    plan=immune.preview_review(conn,pid,token,fingerprint,ref,chrome["case_id"],STEP)
                    event=immune.review(conn,pid,token,fingerprint,ref,chrome["case_id"],STEP,
                                        reviewed_digest=plan["review_digest"],allow_owner=True)
                    incident=event["incident"]
                    need(event["changed"],"actual regression review not recorded")
                elif label=="R":
                    plan=immune.preview_record(conn,pid,token,ref,chrome["case_id"],STEP)
                    need(plan["fingerprint"]==fingerprint,"same measured regression fingerprint differs")
                    event=immune.record(conn,pid,token,ref,chrome["case_id"],STEP,
                                        reviewed_digest=plan["review_digest"],allow_owner=True)
                    incident=event["incident"]
                    need(event["changed"],"measured recurrence not recorded")
                packet_file_hash=write_json(folder/"review-packet.json",packet)
                static_file_hash=write_json(folder/"static-report.json",static)
                if incident is not None:
                    write_json(folder/"incident.json",incident)
                results.append({"label":label,"sha":candidate,"attempt":aid,"task":tid,
                                "native":packet["tests"],"composite_verdict":packet["verdict"],
                                "packet_sha256":packet["packet_sha256"],"packet_file_sha256":packet_file_hash,
                                "journey":ref,"browser_cases":cases,"static_findings":static["unsuppressed_count"],
                                "static_report_sha256":static["report_sha256"],"static_file_sha256":static_file_hash})
            need(incident is not None,"missing linked incident")
            # Scope-specific domain state is reported from the actual row.
            need(incident["state"]=="reviewed" and incident["observation_count"]==2 and
                 incident["distinct_failed_revisions"]==2 and incident["recurrence_revisions_since_review"]==1 and
                 incident["repaired_sha"]==generated["revisions"][2]["sha"] and
                 incident["rule_activation_performed"] is False,
                 "incident chronology not observed as expected")
        finally:
            # This is solely our disposable fixture; return to its original R.
            git(repo,"switch","--detach",initial)
        need(git(repo,"rev-parse","HEAD")==initial and not git(repo,"status","--porcelain"),
             "generated checkout was unexpectedly changed")
        need(conn.execute("SELECT COUNT(*) FROM mission_provider_runs").fetchone()[0]==0,
             "unexpected provider run observation")
    return {"schema":"agenthq.flagship.demo/1","source_sha":source_sha,"fixture_generator":generated,
            "project_id":pid,"mission_id":mid,"revisions":results,"incident":incident,"status":"expected_demo_observations",
            "model_calls":0,"tokens":"not_applicable","published":False,"release_authorized":False}


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    p.add_argument("--out",type=Path,required=True,help="new private output directory")
    p.add_argument("--allow-local-fixture",action="store_true",required=True)
    p.add_argument("--node",help="absolute path to reviewed installed node executable")
    p.add_argument("--playwright-module",help="absolute reviewed local Playwright package directory")
    p.add_argument("--browser-cache",help="absolute reviewed installed Playwright browser cache directory")
    args=p.parse_args(argv)
    try:
        if not sys.flags.isolated or not sys.flags.dont_write_bytecode or not __debug__:
            raise DemoIncomplete("use trusted Python -I -B without optimization")
        # The only output is a newly created explicit directory. Caller cannot
        # target an existing workspace/database or select other fixture code.
        out=args.out.expanduser().absolute()
        if out.exists() or out.is_symlink() or not out.parent.is_dir():
            raise DemoIncomplete("new output directory required")
        out=out.parent.resolve(strict=True)/out.name
        if ROOT==out or ROOT in out.parents:
            raise DemoIncomplete("choose output outside source checkout")
        out.mkdir(mode=0o700)
        node,env=environment(args,out)
        os.environ.clear();os.environ.update(env)
        if git(ROOT,"rev-parse","--show-toplevel")!=str(ROOT):
            raise DemoIncomplete("fresh exact Git checkout required")
        source_sha=git(ROOT,"rev-parse","HEAD^{commit}")
        if git(ROOT,"status","--porcelain","--untracked-files=all"):
            raise DemoIncomplete("fresh clean source checkout required")
        result=run(out,node,source_sha)
        write_json(out/"summary.json",result)
        print(json.dumps(result,ensure_ascii=True,sort_keys=True,indent=2))
        return 0
    except DemoMismatch as exc:
        print("Flagship expected observation differed: "+str(exc),file=sys.stderr);return 1
    except DemoIncomplete as exc:
        print("Flagship incomplete: "+str(exc),file=sys.stderr);return 3
    except (OSError,ValueError,TypeError,KeyError,StopIteration,subprocess.SubprocessError):
        print("Flagship incomplete; inspect only this local fixture's retained receipts.",file=sys.stderr)
        return 3


if __name__=="__main__":
    raise SystemExit(main())
