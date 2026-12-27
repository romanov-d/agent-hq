"""Owner-reviewed, bounded static observations on exact committed Python objects.

No source execution, AI authorship inference, automatic repair, or release gate.
The report is supplementary evidence for an explicitly selected source policy.
"""
import argparse
import ast
from contextlib import closing
import hmac
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys

from . import agent_cli, artifact_workbench as source, proof, qa_receipts, review_reports, workspace_context

POLICY_SCHEMA = "agenthq.slop-policy/1"
REPORT_SCHEMA = "agenthq.slop-report/1"
DUPLICATE = "python-exact-duplicate-v1"
MARKER = "declared-fixture-marker-v1"
RULES = frozenset((DUPLICATE, MARKER))
REASONS = frozenset(("intentional_compatibility", "intentional_parallel_implementation", "intentional_fixture"))
MAX_POLICY_BYTES = 64 * 1024
MAX_SOURCES = 12
MAX_SOURCE_BYTES = 48 * 1024
MAX_TOTAL_BYTES = 384 * 1024
MAX_AST_NODES = 5000
MAX_AST_DEPTH = 96
MAX_FUNCTIONS = 128
MIN_STATEMENTS = 3
MIN_BODY_NODES = 20
MAX_MARKERS = 64
MAX_FINDINGS = 64
MAX_ANCHORS = 128
MAX_ALLOWLIST = 32
AST_VERSION = "%d.%d" % sys.version_info[:2]


class SlopError(ValueError):
    """Fixed refusal; never disclose arbitrary source, text or paths."""


def need(value, message):
    if not value:
        raise SlopError(message)


def digest(value):
    return review_reports.digest(review_reports.canonical(value))


def path_value(value):
    try:
        # Validate before sorting, reading or exposing any repository path.
        source._safe_path(value)
        need(workspace_context.text(value, 512) == value, "Invalid selected Python path")
        need(value.endswith(".py"), "Select only tracked Python paths")
        return value
    except (ValueError, TypeError, UnicodeError):
        raise SlopError("Invalid selected Python path") from None


def policy(raw, expected):
    need(type(raw) is bytes and 0 < len(raw) <= MAX_POLICY_BYTES, "Invalid reviewed policy size")
    need(type(expected) is str and review_reports.SHA256.fullmatch(expected) and
         hmac.compare_digest(review_reports.digest(raw), expected), "Reviewed policy digest mismatch")
    try:
        data = review_reports.load(raw)
        need(type(data) is dict and set(data) == {"schema", "project_id", "registration", "commit", "paths",
                                                   "rules", "marker_paths", "allowlist"}, "Invalid audit policy fields")
        need(data["schema"] == POLICY_SCHEMA and type(data["project_id"]) is int and
             0 < data["project_id"] < 2**63, "Invalid project policy")
        reg = data["registration"]
        need(type(reg) is dict and set(reg) == {"project_id","registration_digest","checkout_digest"} and
             type(reg["project_id"]) is int and reg["project_id"] == data["project_id"], "Invalid registration binding")
        for key in ("registration_digest", "checkout_digest"):
            need(type(reg[key]) is str and review_reports.SHA256.fullmatch(reg[key]), "Invalid registration digest")
        need(type(data["commit"]) is str and review_reports.SHA.fullmatch(data["commit"]), "Exact commit required")
        paths = data["paths"]
        need(type(paths) is list and 1 <= len(paths) <= MAX_SOURCES, "Select a bounded nonempty path list")
        for item in paths:
            path_value(item)
        need(len(set(paths)) == len(paths), "Duplicate selected paths")
        rules = data["rules"]
        need(type(rules) is list and 1 <= len(rules) <= len(RULES) and
             all(type(r) is str and r in RULES for r in rules) and len(set(rules)) == len(rules),
             "Unknown or duplicate rule")
        markers = data["marker_paths"]
        need(type(markers) is list and len(markers) <= MAX_SOURCES and all(type(p) is str and p in paths for p in markers)
             and len(set(markers)) == len(markers) and (MARKER in rules) == bool(markers),
             "Marker requires explicit selected policy paths")
        exceptions = data["allowlist"]
        need(type(exceptions) is list and len(exceptions) <= MAX_ALLOWLIST, "Invalid allowlist")
        seen = set()
        for item in exceptions:
            need(type(item) is dict and set(item) == {"rule","evidence_sha256","reason"}, "Invalid allowlist entry")
            rule,sha,reason = item["rule"],item["evidence_sha256"],item["reason"]
            need(type(rule) is str and rule in rules and type(sha) is str and review_reports.SHA256.fullmatch(sha) and
                 type(reason) is str and reason in REASONS, "Invalid allowlist entry")
            need((rule,sha) not in seen, "Duplicate allowlist evidence")
            seen.add((rule,sha))
        return data
    except (ValueError, TypeError, UnicodeError, RecursionError) as exc:
        if isinstance(exc, SlopError):
            raise
        raise SlopError("Malformed reviewed audit policy") from None


def tree_nodes(tree):
    """Bound nesting and total nodes with an iterative walk before ast.dump."""
    nodes = []
    stack = [(tree, 0)]
    while stack:
        node, depth = stack.pop()
        need(depth <= MAX_AST_DEPTH and len(nodes) < MAX_AST_NODES, "Python AST exceeds audit limit")
        nodes.append(node)
        stack.extend((child, depth + 1) for child in ast.iter_child_nodes(node))
    return nodes


def body_of(node):
    body = list(node.body)
    if body and isinstance(body[0],ast.Expr) and isinstance(body[0].value,ast.Constant) and type(body[0].value.value) is str:
        body = body[1:]
    return body


def structure(node, body):
    # No renaming or fuzzy similarity. Parameter names, defaults, literals,
    # operators and body identifiers remain intact; returned digest hides source.
    value = ast.dump(ast.Module(body=body,type_ignores=[]),annotate_fields=True,include_attributes=False)
    args = ast.dump(node.args,annotate_fields=True,include_attributes=False)
    return digest([DUPLICATE,AST_VERSION,args,value])


def marker(node):
    # Only the exact declared module-level simple assignment. A comment,
    # textual occurrence, attribute, nested branch or annotation is not a match.
    return (isinstance(node, ast.Assign) and len(node.targets) == 1 and
            isinstance(node.targets[0],ast.Name) and node.targets[0].id == "HQ_FIXTURE_ONLY" and
            isinstance(node.value,ast.Constant) and node.value.value is True)


def anchor(record,node):
    return {"path":record[0],"blob_oid":record[3],"line":node.lineno,"end_line":getattr(node,"end_lineno",None) or node.lineno}


def finding(rule, fingerprint, anchors, registration, commit, exceptions, used):
    anchors = sorted(anchors,key=lambda a:(a["path"],a["line"],a["end_line"],a["blob_oid"]))
    identity = digest(["agenthq/slop/finding/1",rule,AST_VERSION,fingerprint])
    basis = {"rule":rule,"finding_id":identity,"ast_version":AST_VERSION,"commit":commit,
             "registration":registration,"anchors":anchors}
    evidence = digest(basis)
    exception = exceptions.get((rule,evidence))
    if exception is not None:
        used.add((rule,evidence))
    return {"rule":rule,"finding_id":identity,"structure_sha256":fingerprint,"evidence_sha256":evidence,
            "anchors":anchors,"confidence":"exact_syntax_observation",
            "suppressed":exception is not None,"exception_reason":exception}


def audit(conn,pid,token,raw,expected):
    spec = policy(raw,expected)
    need(not conn.in_transaction, "Finish the workspace transaction before inspection")
    need(type(pid) is int and pid == spec["project_id"], "Selected project mismatch")
    registration = qa_receipts.registration(conn,pid,token)
    need(registration == spec["registration"], "Selected registration changed")
    budget = source._budget()
    root,identity = source._scope(conn,pid,token,budget)
    commit = source._commit(root,spec["commit"],budget)
    exceptions = {(e["rule"],e["evidence_sha256"]):e["reason"] for e in spec["allowlist"]}
    used = set()
    groups = {}
    markers = {}
    gaps = []
    inspected = []
    bytes_read = ast_count = functions = trivial = ignored = mark_count = 0
    for p in sorted(spec["paths"]):
        try:
            budget.check()
            record = source._record(root,commit,p,budget)
            left = MAX_TOTAL_BYTES - bytes_read
            need(left > 0, "Total source byte budget exceeded")
            raw_source = source._blob(root,record,budget,min(MAX_SOURCE_BYTES,left))
            bytes_read += len(raw_source)
            text = source._text(raw_source,MAX_SOURCE_BYTES)
        except (source.ArtifactError,SlopError,proof.ProofError):
            gaps.append({"path":p,"reason":"unavailable_unsafe_or_byte_budget"})
            continue
        try:
            parsed = ast.parse(text,filename="committed-python-source",mode="exec")
            nodes = tree_nodes(parsed)
            budget.check()
        except (SlopError,SyntaxError,ValueError,RecursionError,MemoryError,proof.ProofError):
            gaps.append({"path":p,"reason":"syntax_or_ast_budget"})
            continue
        ast_count += len(nodes)
        file_complete = True
        if DUPLICATE in spec["rules"]:
            top = [node for node in parsed.body if isinstance(node,ast.FunctionDef)]
            ignored += sum(isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)) for node in nodes)-len(top)
            for node in top:
                body = body_of(node)
                n = sum(1 for stmt in body for _ in ast.walk(stmt))
                if len(body) < MIN_STATEMENTS or n < MIN_BODY_NODES:
                    trivial += 1
                    continue
                if functions >= MAX_FUNCTIONS:
                    file_complete = False
                    continue
                try:
                    value = structure(node,body)
                    groups.setdefault(value,[]).append(anchor(record,node))
                    functions += 1
                except (ValueError,RecursionError,MemoryError):
                    file_complete = False
        if MARKER in spec["rules"] and p in spec["marker_paths"]:
            for node in parsed.body:
                if marker(node):
                    if mark_count >= MAX_MARKERS:
                        file_complete = False
                        continue
                    key = digest([MARKER,p,"HQ_FIXTURE_ONLY",True])
                    markers.setdefault(key,[]).append(anchor(record,node))
                    mark_count += 1
        if file_complete:
            inspected.append({"path":p,"blob_oid":record[3]})
        else:
            gaps.append({"path":p,"reason":"function_or_marker_budget"})
    # Fail closed if a selected project, durable workspace or repository root
    # changes during the inspection. Historical committed source is acceptable
    # read-only evidence, but explicitly labelled stale relative to current HEAD.
    revision = source._revision(conn,pid,token,root,identity,commit,budget)
    need(qa_receipts.registration(conn,pid,token) == registration, "Selected registration changed")
    candidates = []
    for key,anchors in sorted(groups.items()):
        if len(anchors) >= 2:
            candidates.append(finding(DUPLICATE,key,anchors,registration,commit,exceptions,used))
    for key,anchors in sorted(markers.items()):
        candidates.append(finding(MARKER,key,anchors,registration,commit,exceptions,used))
    candidates.sort(key=lambda i:(i["rule"],i["finding_id"]))
    reported = []
    anchor_count = 0
    for item in candidates:
        if len(reported) >= MAX_FINDINGS or anchor_count + len(item["anchors"]) > MAX_ANCHORS:
            continue
        reported.append(item)
        anchor_count += len(item["anchors"])
    # Preserve known positives even when coverage was incomplete, and never
    # silently turn an omitted/unsupported scan green.
    unsuppressed = sum(not item["suppressed"] for item in candidates)
    suppressed = len(candidates) - unsuppressed
    complete = not gaps and len(reported) == len(candidates) and revision["head_commit"] is not None
    status = "fail" if unsuppressed else "pass" if complete else "incomplete"
    result = {"schema":REPORT_SCHEMA,"policy_sha256":expected,"ast_version":AST_VERSION,
              "detector_version":1,"registration":registration,**revision,"status":status,
              "scope":"explicit_selected_committed_python_sources","supplemental":True,
              "source_execution":False,"ai_authorship_inferred":False,"automatic_edits":False,
              "release_authorized":False,"coverage":{"complete":complete,"selected_sources":len(spec["paths"]),
                 "inspected_sources":len(inspected),"sources":inspected,"gaps":gaps,"bytes_read":bytes_read,
                 "ast_nodes":ast_count,"eligible_functions":functions,"ignored_trivial_functions":trivial,
                 "ignored_nested_or_async_functions":ignored,"marker_occurrences":mark_count,
                 "finding_groups":len(candidates),"reported_groups":len(reported),"omitted_groups":len(candidates)-len(reported),
                 "unused_allowlist_entries":len(exceptions)-len(used)},
              "unsuppressed_count":unsuppressed,"suppressed_count":suppressed,"findings":reported}
    return dict(result,report_sha256=digest(result))


def record_audit(conn,pid,token,raw_policy,expected_policy_sha256,*,allow_record=False):
    from . import anti_slop_reports
    return anti_slop_reports.record_audit(conn,pid,token,raw_policy,expected_policy_sha256,allow_record=allow_record)


def project_reports(conn,pid,token,head):
    from . import anti_slop_reports
    return anti_slop_reports.project_reports(conn,pid,token,head)


def result_store(output,root,report):
    folder = Path(output)
    need(folder.is_absolute() and folder.parent.resolve(strict=True) == folder.parent and
         folder != root and root not in folder.parents,"Choose a new absolute report directory outside the selected repository")
    for parent in folder.parents:
        # Even another Git tree is not an output target for this read-only audit.
        try:
            (parent/".git").lstat()
        except FileNotFoundError:
            continue
        raise SlopError("Choose a report directory outside source repositories")
    created = qa_receipts.new_output(folder)
    qa_receipts.write_json(created/"report.json",report)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace-db",required=True)
    parser.add_argument("--policy",required=True)
    parser.add_argument("--sha256",required=True)
    parser.add_argument("--output",help="explicit new private report directory outside repositories")
    parser.add_argument("--record-reviewed",action="store_true",help="explicitly run and retain the current-HEAD local static observation")
    args = parser.parse_args(argv)
    try:
        db = Path(args.workspace_db)
        info = db.lstat()
        need(db.is_absolute() and db.resolve(strict=True) == db and stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
             and info.st_nlink == 1,"Select an existing owner-controlled workspace")
        need(not (args.record_reviewed and args.output is not None),"Use record or separate report output, not both")
        if args.record_reviewed:
            parent=db.parent.stat()
            need(parent.st_uid==os.getuid() and not parent.st_mode&0o022 and not info.st_mode&0o022,
                 "Recording requires an owner-controlled workspace")
            for suffix in ("-wal","-shm","-journal"):
                companion=Path(str(db)+suffix)
                if companion.exists() or companion.is_symlink():
                    st=companion.lstat()
                    need(stat.S_ISREG(st.st_mode) and st.st_uid==os.getuid() and st.st_nlink==1 and not st.st_mode&0o022,
                         "Unsafe workspace companion")
        raw = review_reports.read(args.policy,MAX_POLICY_BYTES)
        spec = policy(raw,args.sha256)
        mode="rw" if args.record_reviewed else "ro"
        with closing(sqlite3.connect(db.as_uri()+"?mode="+mode,uri=True,timeout=.5)) as conn:
            conn.row_factory = sqlite3.Row
            if not args.record_reviewed:conn.execute("PRAGMA query_only=ON")
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA trusted_schema=OFF")
            root = agent_cli._selected_root(Path.cwd(),conn)
            p = agent_cli._project(conn,root)
            need(spec["project_id"] == p["id"], "Open the exact selected project")
            if args.record_reviewed:
                recorded=record_audit(conn,p["id"],p["scope_token"],raw,args.sha256,allow_record=True)
                report=recorded["report"]
            else:
                report=audit(conn,p["id"],p["scope_token"],raw,args.sha256)
                recorded=None
            after = db.lstat()
            need((info.st_dev,info.st_ino)==(after.st_dev,after.st_ino),"Workspace changed")
        if args.output is not None:
            result_store(args.output,root,report)
        print(json.dumps(recorded if recorded is not None else report,ensure_ascii=True,sort_keys=True,indent=2))
        return {"pass":0,"fail":1,"incomplete":2}[report["status"]]
    except (SlopError,source.ArtifactError,ValueError,TypeError,RuntimeError,sqlite3.Error,OSError,proof.ProofError):
        # Never echo arbitrary source, paths, policy text or Git stderr.
        print("Anti-Slop audit unavailable or policy/registration refused.",file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
