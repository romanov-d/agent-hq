"""Reviewed deterministic user journeys on exact committed local static bundles.

This is not a browser agent, an OS/network sandbox or release authorization.
The caller supplies the approved manifest and registration-bound QA context.
"""
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import owned_lifecycle, qa_browser
from .review_git import SHA, require
from .review_reports import canonical, digest, keys, load, read, sha256, version
from .qa_receipts import write_json

SCHEMA="agenthq.journey/1"
RESULT="agenthq.journey.result/1"
NATIVE="agenthq.journey.native/1"
REPORT="agenthq.journey.native-report/1"
SOURCE="committed_static_journey_bundle"
SCOPE="local committed static browser journey; no deployed service or physical device"
IDS=re.compile(r"[a-z0-9][a-z0-9-]{0,63}\Z")
TEST_ID=re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\Z")
ROLES=("button","textbox","radio","checkbox","switch","status","heading","link","tab","combobox")
ACTIONS=("click","fill","press","expect")
ASSERTIONS=("text","value","visible","checked","focused")
KEYS=("Tab","Shift+Tab","Enter","Space","Escape")
REASONS=("runner_unavailable","runner_incomplete","cleanup_unconfirmed","not_started_after_cleanup","invalid_native_evidence")
FAILURES=("assertion_mismatch","target_unavailable","interaction_blocked","runner_incomplete")
ARTIFACTS=("report_sha256","screenshot_sha256","document_sha256","document_blob","browser_version")
INCIDENTS=("requests","blocked","failed_requests","http_errors","console_errors","page_errors","dialogs","downloads","popups")


def _text(v,max_len,*,nonempty=False):
    require(isinstance(v,str) and len(v)<=max_len and (not nonempty or bool(v.strip())) and all(c.isprintable() for c in v),"bounded printable fixture text required")
    return v


def _ident(value):
    require(isinstance(value,str) and IDS.fullmatch(value),"stable lowercase journey ID required")
    return value


def _target(target):
    require(isinstance(target,dict),"one exact journey target required")
    if set(target)=={"test_id"}:
        require(isinstance(target["test_id"],str) and TEST_ID.fullmatch(target["test_id"]),"invalid test ID")
    else:
        keys(target,("role","name"));require(target["role"] in ROLES,"unsupported journey role")
        _text(target["name"],100,nonempty=True)


def _profile(case):
    keys(case,("browser","width","height","theme"))
    require(case["browser"] in ("chromium","webkit") and case["theme"] in ("light","dark") and type(case["width"]) is int and 320<=case["width"]<=1920 and type(case["height"]) is int and 320<=case["height"]<=1800,"invalid journey viewport")
    return "%s-%dx%d-%s"%(case["browser"],case["width"],case["height"],case["theme"])


def _validate(spec):
    keys(spec,("schema","scenario_id","entry","files","matrix","steps"))
    require(spec["schema"]==SCHEMA,"unknown journey manifest")
    _ident(spec["scenario_id"])
    qa_browser.validate(dict(schema="agenthq.qa.browser/1",entry=spec["entry"],files=spec["files"],matrix=spec["matrix"]))
    require(1<=len(spec["matrix"])<=2,"one or two reviewed browser profiles required")
    ids=[_profile(case) for case in spec["matrix"]];require(len(ids)==len(set(ids)),"duplicate journey profile")
    steps=spec["steps"]
    require(isinstance(steps,list) and 1<=len(steps)<=8,"one to eight reviewed steps required")
    seen=set();actions=set()
    for step in steps:
        require(isinstance(step,dict) and step.get("action") in ACTIONS,"unsupported journey action")
        action=step["action"];additional={"click":(),"fill":("value",),"press":("key",),"expect":("assertion","value")}[action]
        keys(step,("id","action","target",*additional))
        sid=_ident(step["id"]);require(sid not in seen,"duplicate journey step ID");seen.add(sid);actions.add(action)
        _target(step["target"])
        if action=="fill":
            _text(step["value"],80);require(step["target"].get("role","textbox")=="textbox","fill is restricted to fixture text fields")
        elif action=="press":require(step["key"] in KEYS,"unsupported keyboard action")
        elif action=="expect":
            assertion=step["assertion"];require(assertion in ASSERTIONS,"unsupported expectation")
            if assertion in ("text","value"):_text(step["value"],160)
            else:require(type(step["value"]) is bool,"boolean expectation required")
    require("expect" in actions and actions.intersection(("click","fill","press")),"journey needs an interaction and assertion")
    require(len(canonical(spec))<=32*1024,"journey manifest exceeds size limit")
    return spec


def validate(spec):
    try:return _validate(spec)
    except (TypeError,KeyError,AttributeError,IndexError,RecursionError):raise ValueError("Invalid journey manifest structure") from None


def scenario_digest(spec):
    return digest(canonical(validate(spec)))


def _signature(step):
    value={"id":step["id"],"action":step["action"]}
    if step["action"]=="expect":value["assertion"]=step["assertion"]
    return value


def _steps(rows,expected=None):
    require(isinstance(rows,list) and 1<=len(rows)<=8,"invalid recorded journey steps")
    stopped=False;signature=[];seen=set();actions=set();failure=None
    for row in rows:
        require(isinstance(row,dict) and row.get("action") in ACTIONS,"invalid recorded action")
        action=row["action"];sig=_signature(row);sid=_ident(row["id"])
        require(sid not in seen,"duplicate recorded step");seen.add(sid);actions.add(action)
        assertion=action=="expect"
        if assertion:require(sig["assertion"] in ASSERTIONS,"invalid recorded assertion")
        keys(row,(*sig.keys(),"status"),("matched","failure_class"))
        state=row["status"];require(state in ("pass","fail","incomplete","not_run"),"invalid recorded step state")
        if stopped:require(state=="not_run","journey continued after an uncompleted step")
        if state=="pass":
            require(set(row)==set(sig)|{"status"}|({"matched"} if assertion else set()),"unexpected passing step fields")
            if assertion:require(row["matched"] is True,"passing assertion did not match")
        elif state=="fail":
            require(not stopped and row.get("failure_class") in ("assertion_mismatch","target_unavailable","interaction_blocked"),"unmeasured failure")
            require((not assertion and "matched" not in row) or (assertion and row.get("matched") is False),"failed assertion lacks measured mismatch")
            require(row["failure_class"]!="assertion_mismatch" or assertion,"action is not an assertion")
            failure="fail";stopped=True
        elif state=="incomplete":
            require(not stopped and row.get("failure_class")=="runner_incomplete" and "matched" not in row,"invalid incomplete step")
            failure="incomplete";stopped=True
        else:
            require(set(row)==set(sig)|{"status"},"unstarted step cannot carry evidence")
            if not stopped:failure="not_run";stopped=True
        signature.append(sig)
    require("expect" in actions and actions.intersection(("click","fill","press")),"recorded journey lacks interaction/assertion")
    if expected is not None:require(signature==expected,"recorded step order changed")
    return signature,failure


def _case(case,entry,files,expected_profile=None,expected_steps=None):
    keys(case,("case_id","browser","width","height","theme","status","runtime_exit","steps"),(*ARTIFACTS,"reason"))
    profile={k:case[k] for k in ("browser","width","height","theme")};cid=_profile(profile)
    require(case["case_id"]==cid and (expected_profile is None or profile==expected_profile),"recorded browser profile changed")
    signature,first_failure=_steps(case["steps"],expected_steps)
    state=case["status"];rc=case["runtime_exit"]
    require(state in ("pass","fail","incomplete") and (rc is None or type(rc) is int and -255<=rc<=255),"invalid journey case outcome")
    artifacts=set(case).intersection(ARTIFACTS)
    if state in ("pass","fail"):
        require(rc==(0 if state=="pass" else 1) and artifacts==set(ARTIFACTS) and "reason" not in case,"missing observed browser evidence")
        require(first_failure==(None if state=="pass" else "fail"),"step outcome and case verdict disagree")
    else:
        require(case.get("reason") in REASONS,"incomplete browser reason required")
        require(not artifacts or artifacts==set(ARTIFACTS),"partial artifact identity")
    if artifacts:
        for field in ("report_sha256","screenshot_sha256","document_sha256"):sha256(case[field])
        require(isinstance(case["document_blob"],str) and SHA.fullmatch(case["document_blob"]),"invalid document blob")
        version(case["browser_version"])
        expected=next(row for row in files if row["path"]==entry)
        require(case["document_sha256"]==expected["sha256"] and case["document_blob"]==expected["blob"],"journey document differs from committed source")
    return profile,signature


def _verdict(sides):
    states=[x["status"] for side in sides for x in side["cases"]]
    if "incomplete" in states:return "incomplete"
    return "fail" if any(x["status"]=="fail" for x in sides[1]["cases"]) else "pass"


def _validate_recorded_result(c,result):
    """Recheck bounded receipt metadata and exact committed source, not execution.

    Without the approved inner manifest, this cannot rederive its semantic
    digest; the caller checks the separately pinned reviewed manifest/policy.
    """
    keys(result,("schema","source","scope","status","scenario_id","scenario_sha256","entry","case_count","baseline","candidate"))
    require(result["schema"]==RESULT and result["source"]==SOURCE and result["scope"]==SCOPE,"unsupported journey result")
    _ident(result["scenario_id"]);sha256(result["scenario_sha256"])
    n=result["case_count"];require(type(n) is int and 1<=n<=2,"invalid journey case count")
    first_paths=None;profiles=None;steps=None
    sides=[result["baseline"],result["candidate"]]
    for side,label,commit in zip(sides,("baseline","candidate"),(c["base"],c["head"])):
        keys(side,("side","commit","files","cases"));require(side["side"]==label and side["commit"]==commit,"journey revision mismatch")
        require(isinstance(side["files"],list) and all(isinstance(x,dict) and isinstance(x.get("path"),str) for x in side["files"]),"invalid journey source files")
        paths=[x["path"] for x in side["files"]]
        cases=side["cases"];require(isinstance(cases,list) and len(cases)==n,"missing journey cases")
        here_profiles=[];here_steps=None
        # First validate profile/step metadata, then reuse the existing pinned
        # bundle grammar and exact object provenance before any attestation.
        for case in cases:
            profile={k:case[k] for k in ("browser","width","height","theme")};_profile(profile)
            here_profiles.append(profile)
        qa_browser.validate(dict(schema="agenthq.qa.browser/1",entry=result["entry"],files=paths,matrix=here_profiles))
        require(first_paths is None or first_paths==paths,"journey source file list changed")
        require(profiles is None or profiles==here_profiles,"journey profiles changed between revisions")
        _,pinned=qa_browser.bundle(c["repo"],commit,paths);require(side["files"]==pinned,"journey file provenance differs from exact Git blobs")
        for idx,case in enumerate(cases):
            _,sig=_case(case,result["entry"],pinned,here_profiles[idx],steps or here_steps)
            if here_steps is None:here_steps=sig
        if profiles is None:profiles=here_profiles;first_paths=paths;steps=here_steps
    require(result["status"]==_verdict(sides),"journey aggregate outcome inconsistent")
    return result


def validate_recorded_result(c,result):
    """Strict typed receipt and source validation for a trusted local context."""
    try:return _validate_recorded_result(c,result)
    except (TypeError,KeyError,AttributeError,IndexError,StopIteration,RecursionError):raise ValueError("Invalid recorded journey structure") from None


def validate_result(c,spec,result):
    validate(spec);validate_recorded_result(c,result)
    require(result["scenario_id"]==spec["scenario_id"] and result["scenario_sha256"]==scenario_digest(spec) and result["entry"]==spec["entry"] and result["case_count"]==len(spec["matrix"]),"journey semantic identity changed")
    expected_steps=[_signature(x) for x in spec["steps"]]
    for side in (result["baseline"],result["candidate"]):
        require([x["path"] for x in side["files"]]==spec["files"],"journey files changed")
        for case,profile in zip(side["cases"],spec["matrix"]):_case(case,spec["entry"],side["files"],profile,expected_steps)
    return result


class _CaseIncomplete(ValueError):
    def __init__(self,reason,*,stop=False,code=None):
        super().__init__(reason);self.reason=reason;self.stop=stop;self.code=code


def _execute(args,env,cwd):
    """Existing owned-child lifecycle, with explicit cleanup-uncertain exit.

    A driver exit 4 means browser cleanup could not be confirmed. Observe
    the still-unreaped direct child before attempting its own group stop;
    never signal an unrelated or already reaped process, and stop the matrix.
    """
    try:owned_lifecycle.child_preflight()
    except owned_lifecycle.LifecycleError:raise _CaseIncomplete("cleanup_unconfirmed",stop=True) from None
    try:p=subprocess.Popen(args,cwd=str(cwd),env=env,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
    except OSError:raise _CaseIncomplete("runner_unavailable") from None
    try:code=owned_lifecycle.wait_exit(p,55)
    except owned_lifecycle.LifecycleError:raise _CaseIncomplete("cleanup_unconfirmed",stop=True) from None
    except BaseException as exc:
        try:owned_lifecycle.stop_group(p)
        except (OSError,ValueError,subprocess.SubprocessError):raise _CaseIncomplete("cleanup_unconfirmed",stop=True) from None
        if isinstance(exc,subprocess.TimeoutExpired):raise _CaseIncomplete("runner_incomplete") from None
        raise
    if code==4:
        try:owned_lifecycle.stop_group(p)
        except (OSError,ValueError,subprocess.SubprocessError):pass
        raise _CaseIncomplete("cleanup_unconfirmed",stop=True,code=4)
    try:return owned_lifecycle.reap_exit(p,code,2)
    except (OSError,ValueError,subprocess.SubprocessError):raise _CaseIncomplete("cleanup_unconfirmed",stop=True) from None


def _empty(profile,spec,reason,code=None):
    return dict(case_id=_profile(profile),**profile,status="incomplete",runtime_exit=code,reason=reason,
                steps=[dict(_signature(x),status="not_run") for x in spec["steps"]])


def _native_evidence(dest,manifest_hash,profile,spec,files,code):
    if code not in (0,1,3):return _empty(profile,spec,"runner_incomplete",code)
    try:
        raw=read(dest/"report.json");r=load(raw)
        keys(r,("schema","source","manifest_sha256","scenario_id","scenario_sha256","case_id","browser","viewport","steps","incidents","status"),("document_sha256","screenshot","execution_error"))
        require(r["schema"]==REPORT and r["source"]==SOURCE and r["manifest_sha256"]==manifest_hash and r["scenario_id"]==spec["scenario_id"] and r["scenario_sha256"]==scenario_digest(spec) and r["case_id"]==_profile(profile),"native journey identity mismatch")
        require(r["viewport"]=={k:profile[k] for k in ("width","height","theme")},"native journey profile mismatch")
        require((code,r["status"]) in ((0,"pass"),(1,"fail"),(3,"incomplete")),"native journey exit disagrees with verdict")
        keys(r["incidents"],INCIDENTS)
        require(all(type(v) is int and 0<=v<=10000 for v in r["incidents"].values()),"invalid browser incident counts")
        if code==3:
            return _empty(profile,spec,"runner_incomplete",code)
        require(not r.get("execution_error") and all(r["incidents"][x]==0 for x in INCIDENTS if x!="requests") and 1<=r["incidents"]["requests"]<=128,"incomplete native browser evidence")
        keys(r["browser"],("name","version","playwright_version"));require(r["browser"]["name"]==profile["browser"],"native browser identity mismatch")
        v=version(r["browser"]["version"]);version(r["browser"]["playwright_version"])
        item=next(x for x in files if x["path"]==spec["entry"])
        require(r["document_sha256"]==item["sha256"],"native document is not pinned committed HTML")
        png=read(dest/"actual.png",12*1024*1024);s=r["screenshot"]
        keys(s,("file","sha256","bytes"));require(s["file"]=="actual.png" and s["sha256"]==digest(png) and type(s["bytes"]) is int and s["bytes"]==len(png),"invalid screenshot receipt")
        require(len(png)>=33 and png[:8]==b"\x89PNG\r\n\x1a\n" and png[12:16]==b"IHDR" and struct.unpack(">II",png[16:24])==(profile["width"],profile["height"]),"unexpected screenshot dimensions")
        case=dict(case_id=_profile(profile),**profile,status=r["status"],runtime_exit=code,steps=r["steps"],report_sha256=digest(raw),screenshot_sha256=s["sha256"],document_sha256=item["sha256"],document_blob=item["blob"],browser_version=v)
        _case(case,spec["entry"],files,profile,[_signature(x) for x in spec["steps"]]);return case
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RecursionError):
        return _empty(profile,spec,"invalid_native_evidence",code)


class _Document(BaseHTTPRequestHandler):
    def log_message(self,*a):pass
    def _serve(self,head=False):
        if self.path=="/favicon.ico" and self.path not in self.server.fixture:
            self.send_response(204);self.end_headers();return
        item=self.server.fixture.get(self.path)
        if not item:self.send_error(404);return
        value,ctype=item
        self.send_response(200);self.send_header("Content-Type",ctype);self.send_header("Content-Length",str(len(value)))
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Content-Security-Policy","default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'none'; frame-src 'none'; form-action 'none'; base-uri 'none'; object-src 'none'")
        self.end_headers()
        if not head:self.wfile.write(value)
    def do_GET(self):self._serve()
    def do_HEAD(self):self._serve(True)


def run(c,spec,out,*,private_trace=False):
    validate(spec);out=Path(out)
    require(out.is_dir() and not out.is_symlink() and not any(out.iterdir()),"choose a new empty QA output directory")
    # Resolve all committed assets before opening any browser or listener.
    pinned=[(name,sha,*qa_browser.bundle(c["repo"],sha,spec["files"])) for name,sha in (("baseline",c["base"]),("candidate",c["head"]))]
    node=shutil.which("node");sides=[];stop=False;semantic=scenario_digest(spec)
    for label,sha,data,files in pinned:
        folder=out/label;folder.mkdir(mode=0o700);cases=[]
        with ThreadingHTTPServer(("127.0.0.1",0),_Document) as server:
            server.fixture=data;thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                for i,profile in enumerate(spec["matrix"],1):
                    if stop:cases.append(_empty(profile,spec,"not_started_after_cleanup"));continue
                    if not node:cases.append(_empty(profile,spec,"runner_unavailable"));continue
                    native=dict(schema=NATIVE,url="http://127.0.0.1:%d/%s"%(server.server_port,spec["entry"]),journey=spec,case_id=_profile(profile),scenario_sha256=semantic)
                    manifest=folder/("case-%02d.json"%i);manifest_hash=write_json(manifest,native);dest=folder/("case-%02d"%i)
                    script=Path(__file__).resolve().parents[1]/"toolchain"/"journey-proof.cjs"
                    env={k:os.environ[k] for k in qa_browser.ENV if k in os.environ}
                    try:rc=_execute([node,str(script),"--manifest",str(manifest),"--output",str(dest),"--allow-execute",*(["--private-trace"] if private_trace is True else [])],env,folder)
                    except _CaseIncomplete as exc:cases.append(_empty(profile,spec,exc.reason,exc.code));stop=exc.stop;continue
                    cases.append(_native_evidence(dest,manifest_hash,profile,spec,files,rc))
            finally:server.shutdown();thread.join()
        sides.append(dict(side=label,commit=sha,files=files,cases=cases))
    result=dict(schema=RESULT,source=SOURCE,scope=SCOPE,status=_verdict(sides),entry=spec["entry"],scenario_id=spec["scenario_id"],scenario_sha256=semantic,case_count=len(spec["matrix"]),baseline=sides[0],candidate=sides[1])
    return validate_result(c,spec,result)
