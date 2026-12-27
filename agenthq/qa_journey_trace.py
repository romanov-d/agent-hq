"""Explicit private Playwright trace receipt, independent of mandatory QA gate.

The native journey still produces its original typed report. Raw ZIP bytes
stay in a new owner-only output directory and are never persisted to SQLite,
served by HQ, exported by review packets, or opened automatically.
"""
from io import BytesIO
import os
from pathlib import Path, PurePosixPath
import stat
import zipfile

from . import journey_gate, qa_journey, qa_receipts
from .review_git import require
from .review_reports import canonical,digest,keys,load,read,sha256,version

SCHEMA="agenthq.journey.private-trace/1"
NATIVE="agenthq.journey.native-trace/1"
MAX_ZIP=16*1024*1024
MAX_EXPANDED=64*1024*1024
MAX_ENTRIES=1024
REASONS={"not_started","trace_unsupported","trace_start_failed","trace_stop_failed","temporary_budget",
         "trace_unavailable","artifact_budget_or_invalid","trace_cleanup_failed","journey_unobserved"}


def _directory(path):
    p=Path(path);s=p.lstat()
    require(p.is_absolute() and p.resolve(strict=True)==p and stat.S_ISDIR(s.st_mode) and s.st_uid==os.getuid()
            and not s.st_mode&0o077,"Choose an existing owner-only private directory (mode 0700)")
    return p


def _file(path,limit):
    _directory(path.parent);s=path.lstat()
    require(stat.S_ISREG(s.st_mode) and s.st_uid==os.getuid() and s.st_nlink==1 and not s.st_mode&0o077
            and 0<s.st_size<=limit,"Private regular bounded trace artifact required")
    result=read(path,limit)
    t=path.lstat();require((s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns)==(t.st_dev,t.st_ino,t.st_size,t.st_mtime_ns),"Trace artifact changed")
    return result


def _write(path,value):
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,"wb") as f:f.write(canonical(value)+b"\n")


def output_directory(c,output):
    p=Path(output).expanduser().absolute();_directory(p.parent)
    repo=Path(c["repo"]).resolve(strict=True)
    require(p!=repo and repo not in p.parents,"Choose private output outside the selected source checkout")
    for parent in p.parents:
        require(not (parent/".git").exists() and not (parent/".git").is_symlink(),"Choose private output outside Git repositories")
    return qa_receipts.new_output(p)


def zip_evidence(path):
    # Central-directory metadata only; never extract an archive or execute its
    # contents. Check retained byte cap, member bounds and basic native shape.
    raw=_file(path,MAX_ZIP)
    require(raw.startswith(b"PK\x03\x04"),"Native trace ZIP required")
    try:
        with zipfile.ZipFile(BytesIO(raw)) as z:
            entries=z.infolist();names=set();total=0;observed=False
            require(1<=len(entries)<=MAX_ENTRIES,"Trace ZIP member limit")
            for i in entries:
                p=PurePosixPath(i.filename)
                require(i.filename and len(i.filename)<=512 and not p.is_absolute() and ".." not in p.parts
                        and "\\" not in i.filename and i.filename not in names and not i.flag_bits&1,
                        "Unexpected trace ZIP member")
                require(not stat.S_ISLNK(i.external_attr>>16),"Unexpected trace ZIP member")
                names.add(i.filename);total+=i.file_size
                require(total<=MAX_EXPANDED,"Trace expanded byte limit")
                if p.suffix==".trace" and i.file_size>0:observed=True
            require(observed,"Native trace events unavailable")
    except (zipfile.BadZipFile,RuntimeError,ValueError,TypeError) as exc:
        raise ValueError("Invalid bounded native trace ZIP") from None
    return {"bytes":len(raw),"sha256":digest(raw)}


def _case(out,side,index,case,receipt):
    result={"side":side,"commit":receipt["result"][side]["commit"],"case_id":case["case_id"],"browser":case["browser"],
            "status":"incomplete","reason":"journey_unobserved","journey_status":case["status"]}
    if case["status"] not in ("pass","fail"):return result
    dest=out/side/("case-%02d"%index)
    try:
        _directory(dest);native=load(_file(dest/"native-trace.json",32*1024))
        keys(native,("schema","case_id","scenario_sha256","manifest_sha256","report_sha256","status","browser"),("artifact","reason"))
        require(native["schema"]==NATIVE and native["case_id"]==case["case_id"] and native["scenario_sha256"]==receipt["result"]["scenario_sha256"]
                and native["report_sha256"]==case["report_sha256"],"Trace case identity differs")
        # The exact observed native report is already in the QA receipt. Also
        # rehash its retained bytes; a separately copied trace is not enough.
        report_bytes=_file(dest/"report.json",2*1024*1024);report=load(report_bytes)
        require(digest(report_bytes)==case["report_sha256"] and native["manifest_sha256"]==report["manifest_sha256"]
                and native["browser"]==report["browser"],"Trace native report differs")
        if native["status"]=="incomplete":
            require(set(native)=={"schema","case_id","scenario_sha256","manifest_sha256","report_sha256","status","browser","reason"} and native["reason"] in REASONS,"Unknown trace outcome")
            return dict(result,reason=native["reason"])
        require(native["status"]=="recorded" and "reason" not in native,"Unknown trace outcome")
        keys(native["browser"],("name","version","playwright_version"));browser=native["browser"]
        require(browser["name"]==case["browser"] and browser["version"]==case["browser_version"],"Trace browser differs")
        version(browser["version"]);version(browser["playwright_version"])
        keys(native["artifact"],("file","bytes","sha256"))
        actual=zip_evidence(dest/"trace.zip")
        require(native["artifact"]==dict(file="trace.zip",**actual),"Trace ZIP digest differs")
        return {k:v for k,v in dict(result,status="recorded",browser_version=browser["version"],playwright_version=browser["playwright_version"],
                     report_sha256=case["report_sha256"],artifact=actual,relative_file=side+"/case-%02d/trace.zip"%index).items() if k!="reason"}
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RecursionError):
        return dict(result,reason="trace_missing_or_invalid")


def projection(out,receipt,receipt_id):
    _directory(out);rows=[]
    for side in ("baseline","candidate"):
        for i,case in enumerate(receipt["result"][side]["cases"],1):rows.append(_case(out,side,i,case,receipt))
    body={"schema":SCHEMA,"attempt":receipt["attempt"],"base":receipt["base"],"head":receipt["head"],
          "registration":receipt["registration"],"approved_manifest_sha256":receipt["manifest_sha256"],
          "journey_receipt_id":receipt_id,"journey_receipt_sha256":receipt["receipt_sha256"],
          "scenario_sha256":receipt["result"]["scenario_sha256"],"journey_status":receipt["result"]["status"],
          "status":"recorded" if all(row["status"]=="recorded" for row in rows) else "incomplete","cases":rows,
          "private_artifacts_only":True,"supplemental":True,"release_authorized":False}
    return dict(body,trace_receipt_sha256=digest(canonical(body)))


def collect(conn,aid,path,expected,output,*,allow_execute=False,allow_private_trace=False):
    require(allow_execute is True and allow_private_trace is True,"Explicit reviewed local execution and private trace consent required")
    c=qa_receipts.context(conn,aid);require(c["latest"]==aid,"Superseded attempt")
    c,inner,_=journey_gate.approved(conn,c,path,expected)
    out=output_directory(c,output)
    result=qa_journey.run(c,inner,out,private_trace=True);qa_journey.validate_result(c,inner,result)
    receipt,receipt_id=qa_receipts.record(conn,c,"journey",expected,result,return_id=True)
    _write(out/"receipt.json",receipt)
    trace=projection(out,receipt,receipt_id);_write(out/"trace-receipt.json",trace)
    return {"journey_receipt":receipt,"trace_receipt":trace}


def inspect(conn,output,expected):
    out=_directory(Path(output).expanduser().absolute());sha256(expected)
    stored=load(_file(out/"trace-receipt.json",256*1024));require(isinstance(stored,dict),"Private trace receipt unavailable")
    require(stored.get("trace_receipt_sha256")==expected,"Reviewed trace receipt digest differs")
    receipt=qa_receipts.lookup(conn,stored.get("attempt"),stored.get("journey_receipt_id"))
    journey_gate.validate_receipt(conn,receipt,require_current=False)
    require(projection(out,receipt,stored["journey_receipt_id"])==stored,"Trace receipt or retained artifact changed")
    return stored
