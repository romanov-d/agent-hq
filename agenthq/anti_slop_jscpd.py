"""Optional, reviewed jscpd 5.4.4 exact-token clone adapter.

No discovery, download, source execution, arbitrary command, implicit config,
automatic edits, raw upstream report retention, or release authorization.
This independent report schema is not the built-in Python AST observation ledger.
"""
import argparse
from contextlib import closing
from dataclasses import dataclass
import hashlib
import hmac
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys
import tempfile
import time

from . import agent_cli, anti_slop, artifact_workbench as source, proof, qa_receipts, review_reports, workspace_context

POLICY_SCHEMA = "agenthq.jscpd-policy/1"
REPORT_SCHEMA = "agenthq.jscpd-report/1"
RULE = "jscpd-exact-token-v1"
VERSION = "5.4.4"
UPSTREAM_COMMIT = "e4d519b77fd3eac54a0167cf908c0afa317b85d7"
FORMATS = {".py":"python", ".js":"javascript", ".ts":"typescript"}
MIN_LINES, MIN_TOKENS = 5, 50
MAX_LINES = 5000
MAX_REPORT_BYTES = 1024 * 1024
MAX_EXECUTABLE_BYTES = 256 * 1024 * 1024
XATTR = "/usr/bin/xattr"
MAX_ROWS = 256
# Owner-reviewed native artifact only; no scripts/interpreters or symlinks.
MACHO = {b"\xfe\xed\xfa\xce", b"\xce\xfa\xed\xfe", b"\xfe\xed\xfa\xcf",
         b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca",
         b"\xca\xfe\xba\xbf", b"\xbf\xba\xfe\xca"}
SANDBOX = "/usr/bin/sandbox-exec"
SHELL = "/bin/sh"
TRUE = "/usr/bin/true"
# No user-supplied shell source; structured positional arguments only.
LIMIT_LAUNCHER = 'umask 077; ulimit -f 2048 || exit 125; ulimit -t 10 || exit 125; exec "$@"'

class AdapterError(ValueError):
    """Fixed refusal, never arbitrary tool diagnostics or source content."""

class ToolUnavailable(AdapterError):
    pass

def need(ok, message):
    if not ok: raise AdapterError(message)

def sha(value):
    return type(value) is str and review_reports.SHA256.fullmatch(value) is not None

def integer(value, low=0, high=2**31-1):
    return type(value) is int and low <= value <= high

def path_value(value):
    try:
        source._safe_path(value)
        need(workspace_context.text(value,512)==value and
             not any(p.startswith(".") for p in value.split("/")) and
             Path(value).suffix in FORMATS,"Select ordinary explicit Python, JavaScript or TypeScript files")
        return value
    except (ValueError,TypeError,UnicodeError):
        raise AdapterError("Invalid selected clone source path") from None

def policy(raw, expected):
    need(type(raw) is bytes and 0<len(raw)<=anti_slop.MAX_POLICY_BYTES and sha(expected) and
         hmac.compare_digest(review_reports.digest(raw),expected),"Reviewed policy digest mismatch")
    try:
        obj=review_reports.load(raw)
        need(type(obj) is dict and set(obj)=={"schema","project_id","registration","commit","paths","tool","allowlist"},
             "Invalid reviewed clone policy")
        need(obj["schema"]==POLICY_SCHEMA and integer(obj["project_id"],1,2**63-1),"Invalid project policy")
        reg=obj["registration"]
        need(type(reg) is dict and set(reg)=={"project_id","registration_digest","checkout_digest"} and
             type(reg["project_id"]) is int and reg["project_id"]==obj["project_id"] and
             sha(reg["registration_digest"]) and sha(reg["checkout_digest"]),"Invalid registration binding")
        need(type(obj["commit"]) is str and review_reports.SHA.fullmatch(obj["commit"]),"Exact commit required")
        paths=obj["paths"]
        need(type(paths) is list and 1<=len(paths)<=anti_slop.MAX_SOURCES,"Select a bounded nonempty source list")
        for p in paths: path_value(p)
        need(len(paths)==len(set(paths)),"Duplicate selected sources")
        tool=obj["tool"]
        need(type(tool) is dict and set(tool)=={"path","sha256","version","upstream_commit"} and
             type(tool["path"]) is str and 0<len(tool["path"])<=1024 and all(c.isprintable() for c in tool["path"]) and
             Path(tool["path"]).is_absolute() and str(Path(tool["path"]))==tool["path"] and
             sha(tool["sha256"]) and tool["version"]==VERSION and tool["upstream_commit"]==UPSTREAM_COMMIT,
             "Explicit reviewed jscpd native artifact identity required")
        exceptions=obj["allowlist"]
        need(type(exceptions) is list and len(exceptions)<=anti_slop.MAX_ALLOWLIST,"Invalid allowlist")
        seen=set()
        for row in exceptions:
            need(type(row) is dict and set(row)=={"rule","evidence_sha256","reason"} and row["rule"]==RULE and
                 sha(row["evidence_sha256"]) and type(row["reason"]) is str and row["reason"] in anti_slop.REASONS and
                 row["evidence_sha256"] not in seen,"Invalid or duplicate allowlist evidence")
            seen.add(row["evidence_sha256"])
        return obj
    except (ValueError,TypeError,KeyError,UnicodeError,RecursionError) as e:
        if isinstance(e,AdapterError): raise
        raise AdapterError("Malformed reviewed clone policy") from None

@dataclass(frozen=True)
class Snapshot:
    alias: str
    path: str
    blob_oid: str
    format: str
    lines: int
    data: bytes

def committed_sources(root, commit, paths, budget):
    """Read only exact regular committed objects; do not stage original names."""
    rows=[]; gaps=[]; total=0
    for pos,p in enumerate(sorted(paths)):
        try:
            path_value(p)
            record=source._record(root,commit,p,budget)
            raw=source._blob(root,record,budget,min(anti_slop.MAX_SOURCE_BYTES,anti_slop.MAX_TOTAL_BYTES-total))
            total+=len(raw)
            value=source._text(raw,anti_slop.MAX_SOURCE_BYTES)
            need(not value.startswith("version https://git-lfs.github.com/spec/v1"),
                 "Git LFS content unavailable")
            # Upstream embedded ignore regions remove otherwise eligible tokens.
            # Do not silently honor them or modify the committed source.
            need("jscpd:ignore" not in value.lower(),"Declared ignored source region")
            need("\r" not in value.replace("\r\n",""),"Unsupported line endings")
            lines=len(raw.splitlines())
            need(0<len(raw) and lines<=MAX_LINES,"Source outside reviewed scan bounds")
            suffix=Path(p).suffix
            rows.append(Snapshot(f"source-{pos:02d}{suffix}",p,record[3],FORMATS[suffix],lines,raw))
        except (source.ArtifactError,proof.ProofError,AdapterError):
            gaps.append({"path":p,"reason":"unavailable_unsafe_or_scan_bounds"})
    return rows,gaps

def private_write(path,data,mode=0o600):
    flags=os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,"O_NOFOLLOW",0)
    fd=os.open(path,flags,mode)
    with os.fdopen(fd,"wb") as file:file.write(data)

def stage_sources(folder,rows):
    for row in rows: private_write(folder/row.alias,row.data,0o400)

def _path_alias(name,folder,by_alias):
    # Accept only known strings; never resolve/read a path from tool output.
    if type(name) is not str or len(name)>1024: return None
    if name in by_alias:return name
    if name.startswith("./") and name[2:] in by_alias:return name[2:]
    for alias in by_alias:
        if name==str(folder/alias):return alias
    return None

def _anchor(side,folder,covered):
    need(type(side) is dict and set(side)=={"name","start","end","startLoc","endLoc"},
         "Unexpected clone side fields")
    alias=_path_alias(side["name"],folder,covered)
    need(alias is not None,"Clone is outside inspected sources")
    row=covered[alias]
    start,end=side["start"],side["end"]
    need(integer(start,1,row.lines) and integer(end,start,row.lines) and end-start+1>=MIN_LINES,
         "Clone range outside committed source")
    for key,line in (("startLoc",start),("endLoc",end)):
        loc=side[key]
        need(type(loc) is dict and set(loc)=={"line","column","position"} and
             type(loc["line"]) is int and loc["line"]==line and integer(loc["column"],0,len(row.data)+1) and
             integer(loc["position"],0,len(row.data)),"Clone location outside committed source")
    need(side["startLoc"]["position"]<=side["endLoc"]["position"],"Reversed clone byte range")
    return {"path":row.path,"blob_oid":row.blob_oid,"line":start,"end_line":end},row

def _finding(anchors,tokens,fmt,reg,commit,tool,exceptions):
    anchors=sorted(anchors,key=lambda a:(a["path"],a["line"],a["end_line"],a["blob_oid"]))
    basis={"rule":RULE,"engine_version":VERSION,"executable_sha256":tool["sha256"],"commit":commit,
           "registration":reg,"format":fmt,"tokens":tokens,"anchors":anchors}
    evidence=anti_slop.digest(basis)
    return {"rule":RULE,"finding_id":anti_slop.digest([RULE,VERSION,fmt,tokens,anchors]),
            "evidence_sha256":evidence,"format":fmt,"tokens":tokens,"anchors":anchors,
            "confidence":"exact_token_candidate","suppressed":evidence in exceptions,
            "exception_reason":exceptions.get(evidence)}

def normalize(raw,folder,rows,reg,commit,tool,exceptions):
    """Untrusted JSON -> typed observations. Pure parser, not execution evidence.

    Never preserves a fragment, raw diagnostics, path from the engine, blame,
    detectionDate or opaque tool metadata. Malformed/partial reports cannot pass.
    """
    need(type(raw) is bytes and 0<len(raw)<=MAX_REPORT_BYTES,"Invalid tool report size")
    try:obj=review_reports.load(raw)
    except (ValueError,TypeError,RecursionError):raise AdapterError("Malformed tool report") from None
    need(type(obj) is dict and set(obj)=={"statistics","duplicates","summary"},"Unexpected tool report structure")
    stats,duplicates,summary=obj["statistics"],obj["duplicates"],obj["summary"]
    need(type(stats) is dict and type(stats.get("total")) is dict and type(stats.get("formats")) is dict and
         type(summary) is dict and type(summary.get("files")) is list and type(duplicates) is list,
         "Incomplete tool report structure")
    by_alias={r.alias:r for r in rows}
    covered={}; problems=set(); gaps=[]
    summary_files=summary["files"]
    need(len(summary_files)<=anti_slop.MAX_SOURCES and len(duplicates)<=MAX_ROWS,
         "Tool report exceeds bounded rows")
    if summary.get("totalFiles")!=len(summary_files) or type(summary.get("totalFiles")) is not int:
        problems.add("summary_truncated_or_mismatch")
    seen=set()
    for entry in summary_files:
        alias=_path_alias(entry.get("path"),folder,by_alias) if type(entry) is dict else None
        if alias is None or alias in seen:
            problems.add("unexpected_or_duplicate_source")
            covered.pop(alias,None)
            continue
        seen.add(alias)
        row=by_alias[alias]
        if (entry.get("format")!=row.format or not integer(entry.get("bytes"),len(row.data),len(row.data)) or
            not integer(entry.get("lines"),1,row.lines) or not integer(entry.get("tokens"),MIN_TOKENS,len(row.data)*2)):
            problems.add("invalid_source_metrics")
            continue
        covered[alias]=row
    for alias,row in by_alias.items():
        if alias not in covered:gaps.append({"path":row.path,"reason":"tool_source_coverage_missing"})
    counts={}; metric_totals={}
    for entry in summary_files:
        alias=_path_alias(entry.get("path"),folder,covered) if type(entry) is dict else None
        if alias in covered:
            row=covered[alias];counts[row.format]=counts.get(row.format,0)+1
            totals=metric_totals.setdefault(row.format,{"lines":0,"tokens":0})
            totals["lines"]+=entry["lines"];totals["tokens"]+=entry["tokens"]
    total=stats["total"]
    if not integer(total.get("sources"),len(covered),len(covered)) or not integer(total.get("clones"),len(duplicates),len(duplicates)):
        problems.add("aggregate_count_mismatch")
    formats=stats["formats"]
    if set(formats)!=set(counts):problems.add("format_count_mismatch")
    for metric in ("lines","tokens"):
        value=sum(m[metric] for m in metric_totals.values())
        if not integer(total.get(metric),value,value):problems.add("aggregate_metric_mismatch")
    for fmt,num in counts.items():
        val=formats.get(fmt)
        n_clones=sum(type(d) is dict and d.get("format")==fmt for d in duplicates)
        if type(val) is not dict or not integer(val.get("sources"),num,num) or not integer(val.get("clones"),n_clones,n_clones):
            problems.add("format_count_mismatch")
        else:
            for metric in ("lines","tokens"):
                value=metric_totals[fmt][metric]
                if not integer(val.get(metric),value,value):problems.add("format_metric_mismatch")
    findings={}; pair_tokens={}
    for dup in duplicates:
        try:
            need(type(dup) is dict and set(dup)=={"format","lines","tokens","fragment","firstFile","secondFile","kind","isNew"} and
                 dup["kind"]=="exact" and dup["format"] in FORMATS.values() and type(dup["isNew"]) is bool and
                 type(dup["fragment"]) is str and len(dup["fragment"])<=anti_slop.MAX_SOURCE_BYTES,
                 "Unexpected clone record")
            first,a=_anchor(dup["firstFile"],folder,covered)
            second,b=_anchor(dup["secondFile"],folder,covered)
            need(a.format==b.format==dup["format"] and first!=second and
                 integer(dup["lines"],first["end_line"]-first["line"]+1,first["end_line"]-first["line"]+1) and
                 integer(dup["tokens"],MIN_TOKENS,min(len(a.data),len(b.data))*2),"Clone metrics do not match selected source")
            # Use two whole side tuples (not a flattened name/line sort).
            pair=tuple(sorted(((first["path"],first["line"],first["end_line"]),(second["path"],second["line"],second["end_line"]))))
            if pair in pair_tokens and pair_tokens[pair]!=dup["tokens"]:
                problems.add("conflicting_duplicate_pair")
                continue
            pair_tokens[pair]=dup["tokens"]
            item=_finding([first,second],dup["tokens"],dup["format"],reg,commit,tool,exceptions)
            findings[item["evidence_sha256"]]=item
        except (AdapterError,TypeError,KeyError,ValueError):
            problems.add("invalid_clone_record")
    ordered=sorted(findings.values(),key=lambda i:i["evidence_sha256"])
    if len(ordered)>anti_slop.MAX_FINDINGS: problems.add("finding_bound_exceeded")
    return {"inspected":[{"path":r.path,"blob_oid":r.blob_oid,"format":r.format}
                         for r in sorted(covered.values(),key=lambda r:r.path)],
            "gaps":gaps,"problems":sorted(problems),"findings":ordered[:anti_slop.MAX_FINDINGS],
            "unique_pairs":len(ordered),"unsuppressed_count":sum(not i["suppressed"] for i in ordered),
            "suppressed_count":sum(i["suppressed"] for i in ordered),
            "unused_allowlist_entries":len(set(exceptions)-{i["evidence_sha256"] for i in ordered})}

def _tool_stage(tool,root,destination):
    """Copy the exact reviewed native bytes to private space before any run."""
    p=Path(tool["path"])
    try:
        need(p.resolve(strict=True)==p and p!=root and root not in p.parents,
             "Tool must be canonical and outside selected repository")
        for parent in p.parents:
            need(not (parent/".git").exists() and not (parent/".git").is_symlink(),"Tool cannot come from a Git working tree")
        fd=os.open(p,os.O_RDONLY|getattr(os,"O_NOFOLLOW",0)|getattr(os,"O_NONBLOCK",0))
    except FileNotFoundError:raise ToolUnavailable("tool_absent") from None
    except OSError:raise ToolUnavailable("tool_unavailable") from None
    try:
        st=os.fstat(fd)
        need(stat.S_ISREG(st.st_mode) and st.st_uid in (0,os.getuid()) and st.st_nlink==1 and
             not st.st_mode&0o022 and st.st_mode&0o111 and 4<=st.st_size<=MAX_EXECUTABLE_BYTES,"Unsafe native executable")
        # Do not strip quarantine or provenance xattrs by copying a binary.
        # Only an already-cleared local artifact with no extended attributes
        # is supported. Never remove attributes or change OS trust settings.
        if sys.platform=="darwin":
            need(Path(XATTR).is_file(),"Native provenance metadata unavailable")
            ev,attrs=proof._run([XATTR,str(p)],destination.parent,_env(destination.parent),3,8192,retain=True)
            need(review_reports.positive_run(ev) and not attrs.strip(),"Native artifact provenance requires review")
        with os.fdopen(fd,"rb") as src:
            fd=-1
            flags=os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,"O_NOFOLLOW",0)
            h=hashlib.sha256(); size=0; deadline=time.monotonic()+12
            with os.fdopen(os.open(destination,flags,0o500),"wb") as dst:
                first=src.read(4);need(first in MACHO,"Only reviewed native macOS artifact supported")
                h.update(first);dst.write(first);size=4
                while True:
                    need(time.monotonic()<deadline,"Executable identity read exceeded deadline")
                    data=src.read(65536)
                    if not data:break
                    size+=len(data);need(size<=MAX_EXECUTABLE_BYTES,"Executable exceeds limit")
                    h.update(data);dst.write(data)
            after=os.fstat(src.fileno())
            need(size==st.st_size and (after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns,after.st_ctime_ns)==
                 (st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns) and
                 hmac.compare_digest(h.hexdigest(),tool["sha256"]),"Reviewed executable identity mismatch")
    finally:
        if fd!=-1:os.close(fd)

def _env(home):
    return {"PATH":"/usr/bin:/bin","HOME":str(home),"TMPDIR":str(home),"XDG_CONFIG_HOME":str(home),
            "XDG_CACHE_HOME":str(home),"LC_ALL":"C","NO_COLOR":"1","CI":"1","JSCPD_NO_TIPS":"1",
            "GIT_CONFIG_NOSYSTEM":"1","GIT_CONFIG_GLOBAL":"/dev/null","GIT_TERMINAL_PROMPT":"0","GIT_ALLOW_PROTOCOL":""}

def _sandbox_profile(executable,folder,output,home):
    # Strictly more restrictive child sandbox; never fall back to unsandboxed.
    # All literals generated by the adapter, not source or policy strings.
    q=lambda p:json.dumps(str(p),ensure_ascii=True)
    ancestors=" ".join("(literal "+q(p)+")" for p in Path(folder).parents)
    return ("(version 1)\n(deny default)\n(deny network*)\n"
            f"(allow file-read-metadata {ancestors})\n"
            f"(allow process-exec (literal {q(executable)}))\n"
            "(allow sysctl-read)\n"
            f"(allow file-read* (subpath {q(folder)}) (literal {q(executable)}) "
            '(subpath "/usr/lib") (subpath "/System/Library") (subpath "/private/var/db/dyld") (literal "/dev/null"))\n'
            f"(allow file-write* (subpath {q(output)}) (subpath {q(home)}))\n").encode("ascii")

def _sandbox_command(profile,executable,args):
    return [SHELL,"-c",LIMIT_LAUNCHER,"agenthq-jscpd",SANDBOX,"-f",str(profile),str(executable),*args]

def _isolation_probe(base,home,output):
    if sys.platform!="darwin" or not all(Path(p).is_file() for p in (SANDBOX,SHELL,TRUE)):
        return False
    profile=base/"probe.sb";private_write(profile,_sandbox_profile(TRUE,base,output,home))
    try:
        ev,_=proof._run(_sandbox_command(profile,TRUE,[]),base,_env(home),3,8192,
                        budget=proof._Budget())
        return review_reports.positive_run(ev)
    except (OSError,proof.ProofError):return False

def _scan_args(config,output,rows):
    return ["--config",str(config),"--kind","exact","--mode","weak","--min-lines",str(MIN_LINES),
            "--min-tokens",str(MIN_TOKENS),"--max-size","48kb","--max-lines",str(MAX_LINES),
            "--workers","1","--format",",".join(sorted({r.format for r in rows})),
            "--summary","--summary-top",str(anti_slop.MAX_SOURCES),"--reporters","json","--silent",
            "--output",str(output),"--fail-on-empty","--no-gitignore","--no-colors","--no-tips","--",
            *[r.alias for r in rows]]

def _read_private_report(p):
    fd=os.open(p,os.O_RDONLY|getattr(os,"O_NOFOLLOW",0)|getattr(os,"O_NONBLOCK",0))
    with os.fdopen(fd,"rb") as file:
        st=os.fstat(file.fileno())
        need(stat.S_ISREG(st.st_mode) and st.st_uid==os.getuid() and st.st_nlink==1 and
             0<st.st_size<=MAX_REPORT_BYTES,"Invalid private tool report")
        data=file.read(MAX_REPORT_BYTES+1)
        need(len(data)==st.st_size,"Incomplete private tool report")
    return data

def _execute(executable,base,inputs,output,home,rows):
    """Only invoked after explicit reviewed binary identity and sandbox probe."""
    profile=base/"scan.sb";private_write(profile,_sandbox_profile(executable,base,output,home))
    config=base/"jscpd.json";private_write(config,b"{}\n",0o400)
    env=_env(home);budget=proof._Budget()
    with proof._manual_signals(budget):
        ev,version=proof._run(_sandbox_command(profile,executable,["--version"]),inputs,env,3,8192,retain=True,budget=budget)
        need(review_reports.positive_run(ev) and version.strip()==f"jscpd {VERSION}".encode(),"Unexpected tool version")
        ev,diagnostics=proof._run(_sandbox_command(profile,executable,_scan_args(config,output,rows)),inputs,env,
                                  10,65536,retain=True,budget=budget)
        need(review_reports.positive_run(ev),"Tool did not complete successfully")
    report_file=output/"jscpd-report.json"
    # Exact upstream success line may be printed even with silent reporter.
    # Do not trust or return arbitrary diagnostics.
    allowed={b"",("JSON report saved to "+str(report_file)).encode()}
    warning=any(line.strip() not in allowed for line in diagnostics.splitlines())
    return _read_private_report(report_file),warning

def audit(conn,pid,token,raw,expected,*,run_reviewed=False):
    spec=policy(raw,expected)
    need(type(pid) is int and pid==spec["project_id"] and not conn.in_transaction,"Selected project mismatch")
    reg=qa_receipts.registration(conn,pid,token);need(reg==spec["registration"],"Selected registration changed")
    budget=source._budget();root,identity=source._scope(conn,pid,token,budget)
    commit=source._commit(root,spec["commit"],budget)
    tool=spec["tool"]; exceptions={e["evidence_sha256"]:e["reason"] for e in spec["allowlist"]}
    state="not_approved";inspected=[];gaps=[];problems=[];findings=[];pairs=unsuppressed=suppressed=0
    unused=len(exceptions); execution_observed=False
    if run_reviewed is True:
        if sys.platform!="darwin":
            state="isolation_unavailable"
        else:
            with tempfile.TemporaryDirectory(prefix="agenthq-exact-clones-",dir="/private/tmp") as name:
                base=Path(name).resolve(strict=True)
                need(root not in base.parents and base!=root,"Private scan folder must be outside repository")
                inputs=base/"inputs";output=base/"output";home=base/"home"
                for directory in (inputs,output,home):directory.mkdir(mode=0o700)
                exe=base/"jscpd"
                try:_tool_stage(tool,root,exe)
                except ToolUnavailable as e:state=str(e)
                except (AdapterError,OSError,proof.ProofError):state="identity_or_artifact_refused"
                else:
                    if not _isolation_probe(base,home,output):state="isolation_unavailable"
                    else:
                        rows,gaps=committed_sources(root,commit,spec["paths"],source._budget())
                        if not rows:state="source_unavailable"
                        else:
                            stage_sources(inputs,rows)
                            try:upstream,diagnostics=_execute(exe,base,inputs,output,home,rows)
                            except (AdapterError,OSError,proof.ProofError):
                                state="runtime_failed"
                            else:
                                execution_observed=True
                                try:
                                    parsed=normalize(upstream,inputs,rows,reg,commit,tool,exceptions)
                                except (AdapterError,ValueError,TypeError):
                                    state="malformed_report"
                                else:
                                    state="completed"
                                    inspected=parsed["inspected"];gaps+=parsed["gaps"];problems=parsed["problems"]
                                    if diagnostics:problems=sorted(set(problems)|{"tool_diagnostics"})
                                    findings=parsed["findings"];pairs=parsed["unique_pairs"]
                                    unsuppressed=parsed["unsuppressed_count"];suppressed=parsed["suppressed_count"]
                                    unused=parsed["unused_allowlist_entries"]
    # Revalidate scope even after a potentially slow subprocess; history is explicit.
    revision=source._revision(conn,pid,token,root,identity,commit,source._budget())
    need(qa_receipts.registration(conn,pid,token)==reg,"Selected registration changed")
    complete=(state=="completed" and not gaps and not problems and len(inspected)==len(spec["paths"]) and
              len(findings)==pairs and revision["head_commit"] is not None)
    if state!="completed":
        existing={g["path"] for g in gaps}
        gaps+=[{"path":p,"reason":"tool_not_verified"} for p in sorted(spec["paths"]) if p not in existing]
    status="fail" if unsuppressed else "pass" if complete else "incomplete" if state in ("completed","source_unavailable","runtime_failed","malformed_report") else "unavailable"
    result={"schema":REPORT_SCHEMA,"policy_sha256":expected,"registration":reg,**revision,
            "tool":{"name":"jscpd","version":VERSION,"upstream_commit":UPSTREAM_COMMIT,
                    "executable_sha256":tool["sha256"],"state":state,"execution_observed":execution_observed},
            "status":status,"scope":"explicit_selected_committed_exact_token_sources","supplemental":True,
            "source_execution":False,"ai_authorship_inferred":False,"automatic_edits":False,"release_authorized":False,
            "coverage":{"complete":complete,"selected_sources":len(spec["paths"]),"inspected_sources":len(inspected),
                        "sources":inspected,"gaps":sorted(gaps,key=lambda g:g["path"]),"problems":problems,
                        "unique_pairs":pairs,"reported_groups":len(findings),
                        "omitted_groups":pairs-len(findings),"unused_allowlist_entries":unused},
            "unsuppressed_count":unsuppressed,"suppressed_count":suppressed,"findings":findings}
    return dict(result,report_sha256=anti_slop.digest(result))

def main(argv=None):
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--workspace-db",required=True);cli.add_argument("--policy",required=True)
    cli.add_argument("--sha256",required=True);cli.add_argument("--run-reviewed",action="store_true",
        help="opt in to the exact reviewed installed binary and selected committed sources")
    cli.add_argument("--output",help="new private report directory outside repositories")
    args=cli.parse_args(argv)
    try:
        db=Path(args.workspace_db);info=db.lstat()
        need(db.is_absolute() and db.resolve(strict=True)==db and stat.S_ISREG(info.st_mode) and
             info.st_uid==os.getuid() and info.st_nlink==1,"Select an existing owner-controlled workspace")
        raw=review_reports.read(args.policy,anti_slop.MAX_POLICY_BYTES);spec=policy(raw,args.sha256)
        with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True,timeout=.5)) as conn:
            conn.row_factory=sqlite3.Row;conn.execute("PRAGMA query_only=ON");conn.execute("PRAGMA trusted_schema=OFF")
            root=agent_cli._selected_root(Path.cwd(),conn);p=agent_cli._project(conn,root)
            need(spec["project_id"]==p["id"],"Open the exact selected project")
            report=audit(conn,p["id"],p["scope_token"],raw,args.sha256,run_reviewed=args.run_reviewed)
            after=db.lstat();need((after.st_dev,after.st_ino)==(info.st_dev,info.st_ino),"Workspace changed")
        if args.output is not None:anti_slop.result_store(args.output,root,report)
        print(json.dumps(report,ensure_ascii=True,sort_keys=True,indent=2))
        return {"pass":0,"fail":1,"incomplete":2,"unavailable":2}[report["status"]]
    except (AdapterError,source.ArtifactError,ValueError,TypeError,RuntimeError,sqlite3.Error,OSError,proof.ProofError):
        print("Exact-token clone audit unavailable or reviewed scope refused.",file=sys.stderr)
        return 2

if __name__=="__main__":
    raise SystemExit(main())
