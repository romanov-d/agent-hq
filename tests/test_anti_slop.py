"""Bounded Anti-Slop on genuine disposable Git objects; never import the fixture."""
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import unittest
from unittest import mock

from agenthq import anti_slop as slop, artifact_workbench, qa_receipts, review_reports
from test_artifact_workbench import RepoFixture

ROOT = Path(__file__).resolve().parents[1]
BODY = """    values = [item.strip() for item in items if item]
    total = sum(len(item) for item in values)
    return {"count": len(values), "total": total}
"""


def function(name, body=BODY, doc=""):
    return "def "+name+"(items):\n"+('    """'+doc+'"""\n' if doc else "")+body


class AntiSlopTests(RepoFixture):
    def manifest(self, sha, paths, *, rules=None, markers=None, exceptions=None):
        value={"schema":slop.POLICY_SCHEMA,"project_id":self.pid,
               "registration":qa_receipts.registration(self.conn,self.pid,self.scope),"commit":sha,"paths":paths,
               "rules":rules if rules is not None else [slop.DUPLICATE],"marker_paths":markers or [],
               "allowlist":exceptions or []}
        return value

    def audit(self, sha, paths, **kw):
        raw=review_reports.canonical(self.manifest(sha,paths,**kw))
        result=slop.audit(self.conn,self.pid,self.scope,raw,review_reports.digest(raw))
        body=dict(result);claimed=body.pop("report_sha256")
        self.assertEqual(claimed,review_reports.digest(review_reports.canonical(body)))
        self.assertFalse(result["source_execution"]);self.assertFalse(result["ai_authorship_inferred"])
        self.assertFalse(result["automatic_edits"]);self.assertFalse(result["release_authorized"]);self.assertTrue(result["supplemental"])
        return result

    def test_exact_duplicate_group_and_deterministic_source_anchors(self):
        self.write("src/one.py",function("first",doc="One doc")+"\nraise AssertionError('not executed')\n")
        self.write("src/two.py","# Different comments\n"+function("second",doc="Other doc"))
        self.write("src/three.py",function("third"))
        head=self.commit();paths=["src/one.py","src/two.py","src/three.py"]
        status_before=self.git("status","--porcelain")
        changes_before=self.conn.total_changes
        r=self.audit(head,paths);self.assertEqual(r,self.audit(head,paths))
        self.assertEqual(r["status"],"fail");self.assertTrue(r["coverage"]["complete"])
        self.assertEqual(r["unsuppressed_count"],1);self.assertEqual(len(r["findings"]),1)
        item=r["findings"][0];self.assertEqual(item["rule"],slop.DUPLICATE)
        self.assertEqual(len(item["anchors"]),3)
        self.assertEqual({a["path"] for a in item["anchors"]},set(paths))
        for a in item["anchors"]:
            self.assertEqual(a["blob_oid"],self.git("rev-parse",head+":"+a["path"]).decode().strip())
            self.assertGreaterEqual(a["end_line"],a["line"]+3)
        self.assertNotIn("not executed",json.dumps(r));self.assertNotIn("item.strip",json.dumps(r))
        self.assertEqual(self.git("status","--porcelain"),status_before)
        self.assertEqual(self.conn.total_changes,changes_before)
        # Worktree drift is not read. The committed report is unchanged.
        self.write("src/two.py","uncommitted source changed")
        self.write("src/untracked.py",function("unknown"))
        self.assertEqual(r,self.audit(head,paths))

    def test_distinct_literals_identifiers_defaults_trivial_nested_async_not_duplicates(self):
        self.write("app.py",function("first")+"\n"+function("other",BODY.replace('"count"','"size"'))+"\n"+
                   function("third",BODY.replace("total","amount"))+"\n"+
                   function("fourth").replace("(items):","(items=[]):")+"\n"+
                   "def small(items):\n    return len(items)\n\ndef other_small(items):\n    return len(items)\n"+
                   "\nclass Nested:\n"+''.join("    "+line+'\n' for line in function("inner").splitlines())+"\n"+
                   function("async_inner").replace("def ","async def ",1))
        r=self.audit(self.commit(),["app.py"])
        self.assertEqual(r["status"],"pass")
        self.assertEqual(r["coverage"]["eligible_functions"],4)
        self.assertEqual(r["coverage"]["ignored_trivial_functions"],2)
        self.assertEqual(r["coverage"]["ignored_nested_or_async_functions"],2)
        self.assertEqual(r["findings"],[])

    def test_reviewed_allowlist_is_exact_commit_and_anchors(self):
        self.write("app.py",function("first")+"\n"+function("second"))
        head=self.commit();r=self.audit(head,["app.py"]);finding=r["findings"][0]
        exception={"rule":finding["rule"],"evidence_sha256":finding["evidence_sha256"],"reason":"intentional_compatibility"}
        accepted=self.audit(head,["app.py"],exceptions=[exception])
        self.assertEqual(accepted["status"],"pass");self.assertEqual(accepted["suppressed_count"],1)
        self.assertTrue(accepted["findings"][0]["suppressed"])
        self.write("README.md","A separate committed change.");new=self.commit()
        current=self.audit(new,["app.py"],exceptions=[exception])
        self.assertEqual(current["status"],"fail");self.assertEqual(current["coverage"]["unused_allowlist_entries"],1)
        self.assertEqual(current["findings"][0]["finding_id"],finding["finding_id"])
        self.assertNotEqual(current["findings"][0]["evidence_sha256"],finding["evidence_sha256"])
        historical=self.audit(head,["app.py"],exceptions=[exception])
        self.assertTrue(historical["stale"]);self.assertEqual(historical["head_commit"],new)
        self.assertEqual(historical["commit"],head)

    def test_marker_only_selected_explicit_module_level_literal(self):
        self.write("src/production.py","HQ_FIXTURE_ONLY = True\n# HQ_FIXTURE_ONLY = True\n")
        self.write("src/clean.py","HQ_FIXTURE_ONLY = False\nmessage = 'HQ_FIXTURE_ONLY = True'\n"
                                  "if True:\n    HQ_FIXTURE_ONLY = True\n"
                                  "def nested():\n    HQ_FIXTURE_ONLY = True\n")
        self.write("tests/fixture.py","HQ_FIXTURE_ONLY = True\n")
        head=self.commit();paths=["src/production.py","src/clean.py","tests/fixture.py"]
        r=self.audit(head,paths,rules=[slop.MARKER],markers=["src/production.py","src/clean.py"])
        self.assertEqual(r["status"],"fail");self.assertEqual(r["unsuppressed_count"],1)
        self.assertEqual(r["coverage"]["marker_occurrences"],1)
        self.assertEqual(r["findings"][0]["anchors"][0]["path"],"src/production.py")
        self.assertEqual(r["findings"][0]["anchors"][0]["line"],1)
        self.assertEqual(self.audit(head,paths)["status"],"pass")
        self.assertEqual(self.audit(head,paths,rules=[slop.MARKER],markers=["src/clean.py"])["status"],"pass")

    def test_incomplete_if_selected_path_invalid_oversized_untracked_or_credential_like(self):
        self.write("good.py",function("first"))
        self.write("bad.py","def syntax")
        self.write("large.py",b"x"*(slop.MAX_SOURCE_BYTES+1))
        secret="sk-"+"a"*45
        self.write("excluded.py","message = '"+secret+"'")
        self.write("some_binary.py",b"\x00\xff")
        (self.repo/"link.py").symlink_to(self.root/"unavailable.py")
        head=self.commit();self.write("untracked.py",function("second"))
        selected=["good.py","bad.py","large.py","excluded.py","some_binary.py","link.py","untracked.py"]
        r=self.audit(head,selected)
        self.assertEqual(r["status"],"incomplete");self.assertFalse(r["coverage"]["complete"])
        self.assertEqual(r["coverage"]["inspected_sources"],1)
        self.assertEqual({g["path"] for g in r["coverage"]["gaps"]},set(selected)-{"good.py"})
        self.assertNotIn(secret,json.dumps(r));self.assertNotIn("def syntax",json.dumps(r))

    def test_real_candidate_budget_and_partial_known_findings(self):
        paths=[]
        for i in range(3):
            p="src/batch%d.py"%i
            paths.append(p);self.write(p,"\n".join(function("worker_%d"%j) for j in range(45)))
        head=self.commit();r=self.audit(head,paths)
        self.assertEqual(r["status"],"fail");self.assertFalse(r["coverage"]["complete"])
        self.assertEqual(r["coverage"]["eligible_functions"],slop.MAX_FUNCTIONS)
        self.assertEqual(r["unsuppressed_count"],1);self.assertEqual(len(r["findings"][0]["anchors"]),slop.MAX_FUNCTIONS)
        self.assertEqual(r["coverage"]["gaps"],[{"path":"src/batch2.py","reason":"function_or_marker_budget"}])
        self.write("markers.py","HQ_FIXTURE_ONLY = True\n"*(slop.MAX_MARKERS+1))
        h2=self.commit();r=self.audit(h2,["markers.py"],rules=[slop.MARKER],markers=["markers.py"])
        self.assertEqual(r["status"],"fail");self.assertFalse(r["coverage"]["complete"])
        self.assertEqual(r["coverage"]["marker_occurrences"],slop.MAX_MARKERS)

    def test_ast_limits_and_omitted_group_are_not_clean(self):
        self.write("many.py","\n".join("v%d = %d"%(i,i) for i in range(1500)))
        self.write("app.py",function("first")+"\n"+function("second")+"\nHQ_FIXTURE_ONLY = True\n")
        head=self.commit()
        r=self.audit(head,["many.py"]);self.assertEqual(r["status"],"incomplete")
        with mock.patch.object(slop,"MAX_FINDINGS",1):
            partial=self.audit(head,["app.py"],rules=[slop.DUPLICATE,slop.MARKER],markers=["app.py"])
        self.assertEqual(partial["status"],"fail");self.assertEqual(partial["unsuppressed_count"],2)
        self.assertEqual(partial["coverage"]["omitted_groups"],1);self.assertFalse(partial["coverage"]["complete"])

    def test_wrong_policy_scope_digest_and_bounds_refused(self):
        self.write("app.py",function("first"));head=self.commit()
        good=self.manifest(head,["app.py"]);raw=review_reports.canonical(good);digest=review_reports.digest(raw)
        for obj in ({**good,"paths":["../app.py"]},{**good,"paths":[".env.py"]},
                    {**good,"paths":["app.py","app.py"]},{**good,"paths":[]},{**good,"paths":["a%d.py"%n for n in range(13)]},
                    {**good,"rules":["heuristic-ai-author"]},{**good,"marker_paths":["app.py"],"rules":[slop.DUPLICATE]},
                    {**good,"rules":[slop.MARKER]},{**good,"unexpected":True},
                    {**good,"allowlist":[{"rule":slop.DUPLICATE,"evidence_sha256":"a"*64,"reason":"plain private note"}]}):
            data=review_reports.canonical(obj)
            with self.assertRaises(ValueError):slop.audit(self.conn,self.pid,self.scope,data,review_reports.digest(data))
        with self.assertRaises(ValueError):slop.audit(self.conn,self.pid,self.scope,raw,"0"*64)
        with self.assertRaises(ValueError):slop.audit(self.conn,self.other,self.other_scope,raw,digest)
        with self.assertRaises(ValueError):slop.audit(self.conn,self.pid,self.other_scope,raw,digest)
        with self.conn:self.conn.execute("UPDATE projects SET scope_token=? WHERE id=?",("b"*32,self.pid))
        with self.assertRaises(ValueError):slop.audit(self.conn,self.pid,"b"*32,raw,digest)

    def test_exact_x_to_f_refactor_uses_one_shared_helper(self):
        path="tooling/status_export.py"
        self.write(path,function("current_status")+"\n"+function("report_status"))
        x=self.commit();bad=self.audit(x,[path])
        self.assertEqual(bad["status"],"fail");self.assertEqual(len(bad["findings"][0]["anchors"]),2)
        self.write(path,function("common_status")+"\ndef current_status(items):\n    return common_status(items)\n"
                        "\ndef report_status(items):\n    return common_status(items)\n")
        f=self.commit();fixed=self.audit(f,[path]);old=self.audit(x,[path])
        self.assertEqual(fixed["status"],"pass");self.assertEqual(fixed["findings"],[])
        self.assertEqual(fixed["coverage"]["eligible_functions"],1)
        self.assertTrue(old["stale"]);self.assertEqual(old["findings"],bad["findings"])

    def test_scope_revoked_during_blob_read_is_refused(self):
        import sqlite3
        self.write("app.py",function("first")+"\n"+function("second"));head=self.commit()
        raw=review_reports.canonical(self.manifest(head,["app.py"]))
        original=artifact_workbench._blob
        def rebind(*args,**kwargs):
            result=original(*args,**kwargs)
            with sqlite3.connect(str(self.db)) as other:
                other.execute("UPDATE projects SET scope_token=? WHERE id=?",("c"*32,self.pid))
            return result
        with mock.patch.object(artifact_workbench,"_blob",side_effect=rebind):
            with self.assertRaises(ValueError):
                slop.audit(self.conn,self.pid,self.scope,raw,review_reports.digest(raw))

    def test_real_cli_report_output_and_refused_wrong_project(self):
        self.write("app.py",function("first")+"\n"+function("second"));head=self.commit()
        p=self.root/"approved-policy.json"
        raw=review_reports.canonical(self.manifest(head,["app.py"]));p.write_bytes(raw)
        output=self.root/"private-report"
        cmd=[sys.executable,"-m","agenthq.anti_slop","--workspace-db",str(self.db),"--policy",str(p),
             "--sha256",review_reports.digest(raw),"--output",str(output)]
        env={"PATH":os.defpath,"HOME":str(self.root),"PYTHONPATH":str(ROOT),"PYTHONDONTWRITEBYTECODE":"1",
             "AGENTHQ_DB":str(self.root/"never-created.sqlite")}
        run=subprocess.run(cmd,cwd=self.repo,env=env,capture_output=True,timeout=25)
        self.assertEqual(run.returncode,1,run.stderr.decode())
        report=json.loads(run.stdout);self.assertEqual(report,json.loads((output/"report.json").read_bytes()))
        self.assertEqual(stat.S_IMODE(output.stat().st_mode),0o700);self.assertFalse((self.root/"never-created.sqlite").exists())
        self.assertEqual(self.git("status","--porcelain"),b"")
        bad=subprocess.run(cmd[:-2],cwd=self.root,env=env,capture_output=True,timeout=10)
        self.assertEqual(bad.returncode,2);self.assertEqual(bad.stdout,b"");self.assertNotIn(str(self.root),bad.stderr.decode())
        blocked=subprocess.run(cmd[:-1]+[str(self.repo/"disallowed")],cwd=self.repo,env=env,capture_output=True,timeout=25)
        self.assertEqual(blocked.returncode,2);self.assertFalse((self.repo/"disallowed").exists())


if __name__=="__main__":
    unittest.main()
