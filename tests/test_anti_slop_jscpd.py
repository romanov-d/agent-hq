"""Adapter contract tests: actual Git selection, synthetic upstream-schema JSON only.

No test downloads, installs, invokes or substitutes jscpd. The process boundary
is never claimed verified by a parser test.
"""
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock
from collections import Counter

from agenthq import anti_slop, anti_slop_jscpd as cpd, artifact_workbench, qa_receipts, review_reports, proof
from test_artifact_workbench import RepoFixture

ROOT=Path(__file__).resolve().parents[1]
BODY="""    labels = {"active": "Active", "quiet": "Quiet"}
    normalized = status.strip().lower()
    if normalized not in labels:
        raise ValueError("Invalid fixture")
    label = labels[normalized]
    return {"label": label, "active": normalized == "active"}
"""
PY_B="def shared(status):\n"+BODY+"\ndef card(status):\n    return shared(status)\n\ndef log(status):\n    return shared(status)\n"
PY_X="def card(status):\n"+BODY+"\n\ndef log(status):\n"+BODY
JS="""function summary(status) {
  const values = {active: "Active", quiet: "Quiet"};
  const normalized = status.trim().toLowerCase();
  if (!(normalized in values)) {
    throw new Error("Invalid fixture");
  }
  const label = values[normalized];
  return {label: label, active: normalized === "active"};
}
"""
TS=JS.replace("summary(status)","summary(status: string)")

def side(row,start,end,folder=None):
    name=str(folder/row.alias) if folder is not None else row.alias
    return {"name":name,"start":start,"end":end,
            "startLoc":{"line":start,"column":1,"position":0},
            "endLoc":{"line":end,"column":1,"position":len(row.data)-1}}

def pair(a,b,start=2,end=7,start_b=2,end_b=7,folder=None):
    return {"format":a.format,"lines":end-start+1,"tokens":cpd.MIN_TOKENS,"kind":"exact","isNew":False,
            "fragment":"PRIVATE_FIXTURE_SNIPPET_DO_NOT_RETAIN",
            "firstFile":side(a,start,end,folder),"secondFile":side(b,start_b,end_b,folder)}

def document(rows,pairs):
    """Handcrafted v5.4.4 schema fixture, not evidence from a running binary."""
    counts=Counter(r.format for r in rows)
    metrics={f:{"lines":sum(r.lines for r in rows if r.format==f),
                "tokens":sum(max(cpd.MIN_TOKENS,len(r.data)//3) for r in rows if r.format==f)}
             for f in counts}
    return {"statistics":{"total":{"sources":len(rows),"clones":len(pairs),
                                    **{k:sum(m[k] for m in metrics.values()) for k in ("lines","tokens")}},
                          "formats":{f:{"sources":n,"clones":sum(x["format"]==f for x in pairs),**metrics[f]} for f,n in counts.items()},
                          "detectionDate":"ignored"},
            "summary":{"by":"tokens","files":[{"path":r.alias,"format":r.format,"lines":r.lines,
                       "tokens":max(cpd.MIN_TOKENS,len(r.data)//3),"bytes":len(r.data),
                       "duplicatedLines":0,"duplicatedTokens":0,"complexity":1} for r in rows],
                       "folders":[],"totalFiles":len(rows),"totalFolders":1},
            "duplicates":pairs}

class JscpdAdapterTests(RepoFixture):
    def manifest(self,head,paths,tool=None,exceptions=None):
        return {"schema":cpd.POLICY_SCHEMA,"project_id":self.pid,
                "registration":qa_receipts.registration(self.conn,self.pid,self.scope),"commit":head,
                "paths":paths,"tool":tool or {"path":str(self.root/"missing-native-jscpd"),"sha256":"a"*64,
                                               "version":cpd.VERSION,"upstream_commit":cpd.UPSTREAM_COMMIT},
                "allowlist":exceptions or []}

    def call(self,head,paths,run=False,tool=None,exceptions=None):
        spec=self.manifest(head,paths,tool,exceptions);raw=review_reports.canonical(spec)
        r=cpd.audit(self.conn,self.pid,self.scope,raw,review_reports.digest(raw),run_reviewed=run)
        copy=dict(r);d=copy.pop("report_sha256")
        self.assertEqual(d,anti_slop.digest(copy));self.assertTrue(r["supplemental"])
        self.assertFalse(r["source_execution"]);self.assertFalse(r["release_authorized"]);self.assertFalse(r["automatic_edits"])
        return r

    def snapshot(self,head,paths):
        return cpd.committed_sources(self.repo,head,paths,artifact_workbench._budget())

    def parse(self,head,rows,data,exceptions=None):
        spec=self.manifest(head,[r.path for r in rows])
        return cpd.normalize(review_reports.canonical(data),self.root,rows,spec["registration"],head,spec["tool"],exceptions or {})

    def test_explicit_opt_in_no_installed_tool_never_pass(self):
        self.write("source.py",PY_X);head=self.commit()
        before=self.conn.total_changes
        with mock.patch.object(cpd,"_tool_stage") as stage, mock.patch.object(cpd,"_execute") as execute:
            report=self.call(head,["source.py"])
            self.assertEqual(report["status"],"unavailable")
            self.assertEqual(report["tool"]["state"],"not_approved")
            self.assertFalse(stage.called);self.assertFalse(execute.called)
        self.assertFalse(report["coverage"]["complete"])
        self.assertFalse(report["tool"]["execution_observed"])
        self.assertEqual(report["coverage"]["inspected_sources"],0)
        self.assertNotIn(str(self.root),json.dumps(report))
        report=self.call(head,["source.py"],run=True)
        self.assertEqual(report["status"],"unavailable")
        self.assertIn(report["tool"]["state"],("tool_absent","isolation_unavailable"))
        self.assertEqual(self.conn.total_changes,before)
        self.assertEqual(self.git("status","--porcelain"),b"")

    def test_actual_cli_unavailable_private_report_and_no_default_db(self):
        self.write("source.py",PY_X);head=self.commit()
        raw=review_reports.canonical(self.manifest(head,["source.py"]))
        file=self.root/"policy.json";file.write_bytes(raw)
        output=self.root/"result"
        args=[sys.executable,"-m","agenthq.anti_slop_jscpd","--workspace-db",str(self.db),"--policy",str(file),
              "--sha256",review_reports.digest(raw),"--run-reviewed","--output",str(output)]
        env=dict(proof._env(str(self.root)),PYTHONPATH=str(ROOT),PYTHONDONTWRITEBYTECODE="1")
        proc=subprocess.run(args,cwd=self.repo,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=20,env=env)
        self.assertEqual(proc.returncode,2,proc.stderr.decode("utf-8","replace"))
        report=json.loads(proc.stdout);self.assertEqual(report["status"],"unavailable")
        self.assertFalse(report["tool"]["execution_observed"])
        self.assertEqual(json.loads((output/"report.json").read_bytes()),report)
        self.assertEqual(output.stat().st_mode&0o777,0o700)
        self.assertFalse((self.root/".agent-hq").exists())

    def test_policy_exact_scope_and_tool_pin(self):
        self.write("source.py",PY_B);head=self.commit()
        spec=self.manifest(head,["source.py"]);raw=review_reports.canonical(spec)
        with self.assertRaises(cpd.AdapterError):cpd.policy(raw,"f"*64)
        for version in ("5.4.3","latest"):
            wrong=self.manifest(head,["source.py"]);wrong["tool"]["version"]=version
            data=review_reports.canonical(wrong)
            with self.assertRaises(cpd.AdapterError):cpd.policy(data,review_reports.digest(data))
        for path in ("../source.py","/tmp/source.py",".hidden/source.py","source.md","secret.js"):
            wrong=self.manifest(head,[path]);data=review_reports.canonical(wrong)
            with self.assertRaises(cpd.AdapterError):cpd.policy(data,review_reports.digest(data))
        with self.assertRaises(ValueError):cpd.audit(self.conn,self.other,self.other_scope,raw,review_reports.digest(raw))

    def test_actual_exact_committed_snapshot_multilang_no_worktree_source(self):
        self.write("src/one.py",PY_X);self.write("src/two.js",JS);self.write("src/three.ts",TS)
        head=self.commit();paths=["src/one.py","src/two.js","src/three.ts"]
        rows,gaps=self.snapshot(head,paths);self.assertEqual(gaps,[])
        self.assertEqual({r.format for r in rows},{"python","javascript","typescript"})
        for r in rows:
            self.assertEqual(r.blob_oid,self.git("rev-parse",head+":"+r.path).decode().strip())
            self.assertEqual(r.data,self.git("show",head+":"+r.path))
            self.assertNotIn("/",r.alias)
        self.write("src/one.py","dirty worktree source")
        self.write("src/untracked.js",JS)
        self.assertEqual(self.snapshot(head,paths),(rows,[]))
        stage=self.root/"snapshot";stage.mkdir()
        cpd.stage_sources(stage,rows)
        self.assertEqual({p.name for p in stage.iterdir()},{r.alias for r in rows})
        for r in rows:self.assertEqual((stage/r.alias).read_bytes(),r.data)
        args=cpd._scan_args(stage/"config",stage/"out",rows)
        self.assertEqual(args[-3:],[r.alias for r in rows])
        self.assertIn("--fail-on-empty",args)
        for disallowed in ("--semantic","--changed","--blame","--similarity","--ignore-literals","--follow-symlinks","--update-baseline"):
            self.assertNotIn(disallowed,args)

    def test_actual_snapshot_rejects_lfs_symlink_ignore_credential_oversize_and_untracked(self):
        self.write("good.js",JS)
        self.write("ignored.js",JS+"\n// jscpd:ignore-start\n")
        self.write("oversize.py",b"x"*(anti_slop.MAX_SOURCE_BYTES+1))
        self.write("pointer.js","version https://git-lfs.github.com/spec/v1\noid sha256:"+("a"*64)+"\nsize 100\n")
        self.write("unsafe.js","const token = 'sk-"+("a"*45)+"';")
        (self.repo/"link.js").symlink_to(self.root/"elsewhere")
        head=self.commit();self.write("untracked.ts",TS)
        paths=["good.js","ignored.js","oversize.py","pointer.js","unsafe.js","link.js","untracked.ts"]
        rows,gaps=self.snapshot(head,paths)
        self.assertEqual([r.path for r in rows],["good.js"])
        self.assertEqual({g["path"] for g in gaps},set(paths)-{"good.js"})

    def test_report_contract_dedupes_pairs_and_redacts_raw_fragments(self):
        self.write("one.js",JS);self.write("two.js",JS);self.write("one.ts",TS);self.write("two.ts",TS)
        head=self.commit();rows,gaps=self.snapshot(head,["one.js","two.js","one.ts","two.ts"])
        self.assertEqual(gaps,[])
        by={r.path:r for r in rows}
        a,b=by["one.js"],by["two.js"];c,d=by["one.ts"],by["two.ts"]
        original=pair(a,b,folder=self.root);reverse=pair(b,a,folder=self.root)
        data=document(rows,[original,reverse,pair(c,d)])
        r=self.parse(head,rows,data);self.assertEqual(r["gaps"],[]);self.assertEqual(r["problems"],[])
        self.assertEqual(r["unique_pairs"],2);self.assertEqual(r["unsuppressed_count"],2)
        self.assertEqual({i["format"] for i in r["findings"]},{"javascript","typescript"})
        self.assertNotIn("PRIVATE_FIXTURE_SNIPPET",json.dumps(r));self.assertNotIn(str(self.root),json.dumps(r))
        self.assertEqual(r,self.parse(head,rows,document(list(reversed(rows)),list(reversed(data["duplicates"])))))
        self.assertEqual({a["blob_oid"] for item in r["findings"] for a in item["anchors"]},{r.blob_oid for r in rows})
        f=r["findings"][0];exc={f["evidence_sha256"]:"intentional_compatibility"}
        accepted=self.parse(head,rows,data,exc)
        self.assertEqual(accepted["suppressed_count"],1)
        self.write("README.md","new revision");new=self.commit()
        self.assertEqual(self.parse(new,rows,data,exc)["suppressed_count"],0)

    def test_report_missing_coverage_invalid_paths_and_unexpected_kinds_are_incomplete(self):
        self.write("one.js",JS);self.write("two.js",JS);self.write("three.ts",TS)
        head=self.commit();rows,gaps=self.snapshot(head,["one.js","two.js","three.ts"])
        a,b=[r for r in rows if r.format=="javascript"]
        data=document(rows,[pair(a,b)])
        data["summary"]["files"]=[r for r in data["summary"]["files"] if r["format"]!="typescript"]
        result=self.parse(head,rows,data)
        self.assertEqual(result["gaps"],[{"path":"three.ts","reason":"tool_source_coverage_missing"}])
        self.assertTrue(result["problems"]);self.assertEqual(result["unsuppressed_count"],1)
        for mutate in (
            lambda x:x["firstFile"].update(name="../outside.js"),
            lambda x:x.update(kind="similar"),
            lambda x:x["secondFile"].update(end=9999),
            lambda x:x["firstFile"].update(blame={"author":"PRIVATE"}),
            lambda x:x.update(tokens=True),
        ):
            dup=pair(a,b);mutate(dup);r=self.parse(head,rows,document(rows,[dup]))
            self.assertEqual(r["findings"],[]);self.assertIn("invalid_clone_record",r["problems"])

    def test_report_contract_corrupt_truncated_or_duplicate_file_metrics(self):
        self.write("one.js",JS);self.write("two.js",JS);head=self.commit()
        rows,gaps=self.snapshot(head,["one.js","two.js"]);spec=self.manifest(head,["one.js","two.js"])
        for blob in (b"",b"{broken",b'{"statistics":{},"statistics":{}}',b"{}"):
            with self.assertRaises(cpd.AdapterError):cpd.normalize(blob,self.root,rows,spec["registration"],head,spec["tool"],{})
        d=document(rows,[]);d["summary"]["files"].append(d["summary"]["files"][0])
        r=self.parse(head,rows,d);self.assertIn("unexpected_or_duplicate_source",r["problems"])
        self.assertTrue(r["gaps"])
        d=document(rows,[]);d["summary"]["files"][0]["bytes"]=0
        self.assertIn("invalid_source_metrics",self.parse(head,rows,d)["problems"])
        d=document(rows,[]);d["statistics"]["total"]["clones"]=7
        self.assertIn("aggregate_count_mismatch",self.parse(head,rows,d)["problems"])

    def test_reviewed_artifact_hash_and_native_only_no_execution(self):
        tool_path=self.root/"native"
        # Deliberately non-executable test bytes with native magic, not a tool.
        data=b"\xcf\xfa\xed\xfe"+b"test fixture bytes"
        tool_path.write_bytes(data);tool_path.chmod(0o500)
        spec={"path":str(tool_path),"sha256":review_reports.digest(data)}
        copied=self.root/"copied"
        # Unit-test the digest/native shape separately from the OS metadata
        # preflight. The synthetic bytes are never executed. Some managed Mac
        # runners attach provenance xattrs to new files automatically.
        ok={"exit_code":0,"timed_out":False,"output_truncated":False}
        with mock.patch.object(cpd.proof,"_run",return_value=(ok,b"")):
            cpd._tool_stage(spec,self.repo,copied)
            self.assertEqual(copied.read_bytes(),data)
            with self.assertRaises(cpd.AdapterError):cpd._tool_stage(dict(spec,sha256="f"*64),self.repo,self.root/"wrong")
            script=self.root/"script";script.write_bytes(b"#!/bin/sh\nexit 0\n");script.chmod(0o500)
            with self.assertRaises(cpd.AdapterError):
                cpd._tool_stage({"path":str(script),"sha256":review_reports.digest(script.read_bytes())},self.repo,self.root/"refused")
        if sys.platform=="darwin":
            with mock.patch.object(cpd.proof,"_run",return_value=(ok,b"com.apple.quarantine\n")):
                with self.assertRaises(cpd.AdapterError):cpd._tool_stage(spec,self.repo,self.root/"quarantined_copy")
                self.assertFalse((self.root/"quarantined_copy").exists())
        link=self.root/"link";link.symlink_to(tool_path)
        with self.assertRaises(cpd.AdapterError):
            cpd._tool_stage(dict(spec,path=str(link)),self.repo,self.root/"linked")

    def test_isolation_profile_restricted_and_no_unsandboxed_fallback(self):
        p=cpd._sandbox_profile(self.root/"native",self.root,self.root/"output",self.root/"home").decode()
        self.assertIn("(deny default)",p);self.assertIn("(deny network*)",p)
        self.assertIn("allow process-exec (literal",p)
        command=cpd._sandbox_command(self.root/"profile",self.root/"native",["--version"])
        self.assertEqual(command[4],cpd.SANDBOX);self.assertEqual(command[-1],"--version")
        self.assertNotIn("JSCPD_SEMANTIC_API_KEY",cpd._env(self.root))
        # Use a mocked capability refusal only; the engine is never run.
        self.write("source.py",PY_X);head=self.commit()
        with mock.patch.object(cpd,"_tool_stage"),mock.patch.object(cpd,"_isolation_probe",return_value=False),mock.patch.object(cpd,"_execute") as execute:
            r=self.call(head,["source.py"],run=True)
            self.assertFalse(execute.called)
            self.assertEqual(r["tool"]["state"],"isolation_unavailable")
            self.assertEqual(r["status"],"unavailable");self.assertFalse(r["coverage"]["complete"])

    def test_actual_b_x_f_r_python_baseline_independent_from_parser_contract(self):
        # Actual built-in AST B/X/F/R results; the optional upstream engine is
        # deliberately unavailable. Only its schema mapping is unit tested.
        commits=[]
        for code,extra in ((PY_B,"baseline"),(PY_X,"duplicated"),(PY_B,"fixed"),(PY_B,"runtime-only revisit")):
            self.write("status.py",code);self.write("README.md",extra);commits.append(self.commit())
        for sha,expected in zip(commits,("pass","fail","pass","pass")):
            reg=qa_receipts.registration(self.conn,self.pid,self.scope)
            policy={"schema":anti_slop.POLICY_SCHEMA,"project_id":self.pid,"registration":reg,"commit":sha,
                    "paths":["status.py"],"rules":[anti_slop.DUPLICATE],"marker_paths":[],"allowlist":[]}
            raw=review_reports.canonical(policy)
            r=anti_slop.audit(self.conn,self.pid,self.scope,raw,review_reports.digest(raw))
            self.assertEqual(r["status"],expected)
            self.assertEqual(self.call(sha,["status.py"])["status"],"unavailable")
        x=commits[1];rows,gaps=self.snapshot(x,["status.py"]);row=rows[0]
        self.assertEqual(gaps,[])
        data=document(rows,[pair(row,row,2,7,11,16)])
        parsed=self.parse(x,rows,data);self.assertEqual(parsed["unique_pairs"],1)
        self.assertEqual({a["blob_oid"] for a in parsed["findings"][0]["anchors"]},{row.blob_oid})

if __name__=="__main__":unittest.main()
