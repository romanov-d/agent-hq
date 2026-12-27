"""Scoped local static-audit observations, never a proof or release authority.

Unlike attempt-bound QA receipts, these observations need no fabricated mission.
Only the trusted local owner operation can run and record a reviewed policy.
There is no report-import or execution endpoint.
"""
import hmac
import re
import time
from . import anti_slop as slop, artifact_workbench as source, qa_receipts, review_reports

MARKER = "anti-slop-observations/1"
SCHEMA = "agenthq.slop-observation/1"
TABLE = "anti_slop_observations"
MAX_RECORD_BYTES = 256 * 1024
MAX_PER_REGISTRATION = 256
REPORT_LIMIT = 6
READ_LIMIT = 24
DISPLAY_FINDINGS = 8
DISPLAY_ANCHORS = 24
COLUMNS = {"id","project_id","registration_digest","checkout_digest","commit_sha","policy_sha256",
           "report_sha256","record_sha256","recorded_at","record_json"}
GAP_REASONS = {"unavailable_unsafe_or_byte_budget","syntax_or_ast_budget","function_or_marker_budget"}


def need(ok,message="Invalid local static observation"):
    slop.need(ok,message)


def number(value,lo=0,hi=2**53-1):
    need(type(value) is int and lo<=value<=hi)
    return value


def sha(value,*,commit=False):
    pattern=review_reports.SHA if commit else review_reports.SHA256
    need(type(value) is str and pattern.fullmatch(value))
    return value


def fields(obj,keys):
    need(type(obj) is dict and set(obj)==set(keys))


def same(a,b):
    return type(a) is str and type(b) is str and hmac.compare_digest(a,b)


def registration(value):
    fields(value,("project_id","registration_digest","checkout_digest"))
    number(value["project_id"],1,2**63-1)
    sha(value["registration_digest"]);sha(value["checkout_digest"])
    return value


def paths(rows,*,gaps=False):
    need(type(rows) is list and len(rows)<=slop.MAX_SOURCES)
    items={}
    for row in rows:
        fields(row,("path","reason" if gaps else "blob_oid"))
        path=slop.path_value(row["path"])
        need(path not in items)
        if gaps:
            need(type(row["reason"]) is str and row["reason"] in GAP_REASONS)
            items[path]=row["reason"]
        else:
            items[path]=sha(row["blob_oid"],commit=True)
    return items


def checked_report(report,*,expected_registration=None,expected_commit=None,expected_policy=None):
    """Validate all stored fields and derived counts/digests, not just status.

    This is syntax/local-integrity validation. A caller-supplied JSON that passes
    it is not authorization or evidence of an actual audit; it cannot be saved.
    """
    fields(report,("schema","policy_sha256","ast_version","detector_version","registration","commit","head_commit",
                   "stale","status","scope","supplemental","source_execution","ai_authorship_inferred","automatic_edits",
                   "release_authorized","coverage","unsuppressed_count","suppressed_count","findings","report_sha256"))
    need(report["schema"]==slop.REPORT_SCHEMA and type(report["detector_version"]) is int and report["detector_version"]==1)
    engine=report["ast_version"]
    need(type(engine) is str and re.fullmatch(r"[0-9]{1,2}\.[0-9]{1,2}",engine))
    reg=registration(report["registration"]);commit=sha(report["commit"],commit=True)
    policy_hash=sha(report["policy_sha256"])
    need(report["head_commit"]==commit and report["stale"] is False,
         "Only a report observed at the exact current checkout may be recorded")
    need(expected_registration is None or reg==expected_registration)
    need(expected_commit is None or commit==expected_commit)
    need(expected_policy is None or policy_hash==expected_policy)
    need(report["scope"]=="explicit_selected_committed_python_sources" and report["supplemental"] is True)
    need(all(report[k] is False for k in ("source_execution","ai_authorship_inferred","automatic_edits","release_authorized")))
    coverage=report["coverage"]
    fields(coverage,("complete","selected_sources","inspected_sources","sources","gaps","bytes_read","ast_nodes",
                     "eligible_functions","ignored_trivial_functions","ignored_nested_or_async_functions",
                     "marker_occurrences","finding_groups","reported_groups","omitted_groups","unused_allowlist_entries"))
    selected=number(coverage["selected_sources"],1,slop.MAX_SOURCES)
    inspected=number(coverage["inspected_sources"],0,selected)
    sources=paths(coverage["sources"]);gaps=paths(coverage["gaps"],gaps=True)
    need(len(sources)==inspected and len(gaps)==selected-inspected and not (set(sources)&set(gaps)))
    number(coverage["bytes_read"],0,slop.MAX_TOTAL_BYTES)
    number(coverage["ast_nodes"],0,slop.MAX_AST_NODES*selected)
    funcs=number(coverage["eligible_functions"],0,slop.MAX_FUNCTIONS)
    number(coverage["ignored_trivial_functions"],0,slop.MAX_AST_NODES*selected)
    number(coverage["ignored_nested_or_async_functions"],0,slop.MAX_AST_NODES*selected)
    markers=number(coverage["marker_occurrences"],0,slop.MAX_MARKERS)
    count=number(coverage["finding_groups"],0,funcs//2+markers)
    reported=number(coverage["reported_groups"],0,min(count,slop.MAX_FINDINGS))
    omitted=number(coverage["omitted_groups"],0,count)
    need(omitted==count-reported)
    number(coverage["unused_allowlist_entries"],0,slop.MAX_ALLOWLIST)
    need(coverage["complete"] is (not gaps and omitted==0))
    unsup=number(report["unsuppressed_count"],0,count);sup=number(report["suppressed_count"],0,count)
    need(unsup+sup==count)
    need(report["status"]==("fail" if unsup else "pass" if coverage["complete"] else "incomplete"))
    findings=report["findings"]
    need(type(findings) is list and len(findings)==reported)
    seen=set();anchor_seen=set();all_anchors=0;display_sup=0;sort_order=[]
    for item in findings:
        fields(item,("rule","finding_id","structure_sha256","evidence_sha256","anchors","confidence",
                     "suppressed","exception_reason"))
        rule=item["rule"];need(type(rule) is str and rule in slop.RULES)
        ident=sha(item["finding_id"]);struct=sha(item["structure_sha256"]);evidence=sha(item["evidence_sha256"])
        need(ident==slop.digest(["agenthq/slop/finding/1",rule,engine,struct]) and (rule,ident) not in seen)
        seen.add((rule,ident));sort_order.append((rule,ident))
        need(item["confidence"]=="exact_syntax_observation" and type(item["suppressed"]) is bool)
        if item["suppressed"]:
            need(type(item["exception_reason"]) is str and item["exception_reason"] in slop.REASONS)
            display_sup+=1
        else:
            need(item["exception_reason"] is None)
        anchors=item["anchors"]
        need(type(anchors) is list and (2 if rule==slop.DUPLICATE else 1)<=len(anchors)<=slop.MAX_ANCHORS)
        all_anchors+=len(anchors);need(all_anchors<=slop.MAX_ANCHORS)
        positions=[]
        for anchor in anchors:
            fields(anchor,("path","blob_oid","line","end_line"))
            path=slop.path_value(anchor["path"]);blob=sha(anchor["blob_oid"],commit=True)
            line=number(anchor["line"],1,slop.MAX_SOURCE_BYTES+1)
            end=number(anchor["end_line"],line,slop.MAX_SOURCE_BYTES+1)
            need(path in sources or path in gaps)
            need(path not in sources or sources[path]==blob)
            key=(path,line,end,blob)
            need((rule,key) not in anchor_seen);anchor_seen.add((rule,key));positions.append(key)
        need(positions==sorted(positions))
        basis={"rule":rule,"finding_id":ident,"ast_version":engine,"commit":commit,"registration":reg,"anchors":anchors}
        need(same(evidence,slop.digest(basis)))
    need(sort_order==sorted(sort_order))
    need(display_sup<=sup and reported-display_sup<=unsup)
    if not omitted:need(display_sup==sup and reported-display_sup==unsup)
    body=dict(report);claimed=sha(body.pop("report_sha256"))
    need(same(claimed,slop.digest(body)))
    need(len(review_reports.canonical(report))<=MAX_RECORD_BYTES)
    return report


def _ready(conn):
    marker=conn.execute("SELECT value FROM meta WHERE key=?",(MARKER,)).fetchone()
    table=conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(TABLE,)).fetchone()
    need(bool(marker)==bool(table),"Static observation store unavailable")
    if marker:
        need(marker[0]=="1" and {r[1] for r in conn.execute("PRAGMA table_info(anti_slop_observations)")}==COLUMNS,
             "Static observation schema unavailable")
    return bool(marker)


def _migrate(conn):
    if _ready(conn):return
    conn.execute("""CREATE TABLE anti_slop_observations (
        id INTEGER PRIMARY KEY,
        project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        registration_digest TEXT NOT NULL, checkout_digest TEXT NOT NULL,
        commit_sha TEXT NOT NULL, policy_sha256 TEXT NOT NULL,
        report_sha256 TEXT NOT NULL, record_sha256 TEXT NOT NULL,
        recorded_at INTEGER NOT NULL, record_json TEXT NOT NULL CHECK(length(record_json)<=262144),
        UNIQUE(project_id,registration_digest,checkout_digest,report_sha256))""")
    conn.execute("""CREATE INDEX anti_slop_observation_head ON anti_slop_observations
        (project_id,registration_digest,checkout_digest,commit_sha,id DESC)""")
    # Local application history is append-only. A deliberate forget-project
    # operation can still remove associated non-mission metadata by FK cascade.
    conn.execute("""CREATE TRIGGER anti_slop_observation_no_update BEFORE UPDATE ON anti_slop_observations
        BEGIN SELECT RAISE(ABORT,'Static observation records are immutable'); END""")
    conn.execute("INSERT INTO meta(key,value) VALUES(?,?)",(MARKER,"1"))


def _current(conn,pid,token,*,report_only=False):
    scope=qa_receipts.registration(conn,pid,token)
    budget=source._budget()
    if report_only:
        _,_,head=source.report_head(conn,pid,token,budget)
    else:
        root,_=source._scope(conn,pid,token,budget)
        head=source._head(root,budget)
    need(qa_receipts.registration(conn,pid,token)==scope,"Selected registration changed")
    return scope,head


def _row_checked(row,expected_registration):
    raw=row["record_json"]
    need(type(raw) is str and raw.isascii() and len(raw)<=MAX_RECORD_BYTES)
    value=review_reports.load(raw.encode("utf-8"))
    fields(value,("schema","kind","registration","recorded_at","report","supplemental","release_authorized","record_sha256"))
    need(value["schema"]==SCHEMA and value["kind"]=="local_static_audit" and
         value["supplemental"] is True and value["release_authorized"] is False)
    reg=registration(value["registration"]);need(reg==expected_registration)
    need(reg["project_id"]==row["project_id"] and reg["registration_digest"]==row["registration_digest"] and
         reg["checkout_digest"]==row["checkout_digest"])
    need(number(value["recorded_at"])==row["recorded_at"])
    report=checked_report(value["report"],expected_registration=reg,expected_commit=row["commit_sha"],expected_policy=row["policy_sha256"])
    need(report["report_sha256"]==row["report_sha256"])
    body=dict(value);claimed=sha(body.pop("record_sha256"))
    need(same(claimed,slop.digest(body)) and claimed==row["record_sha256"])
    number(row["id"],1,2**63-1)
    return value


def record_audit(conn,pid,token,raw_policy,expected_policy_sha256,*,allow_record=False):
    """Explicit local operation: run actual static audit once, then store it.

    No caller-supplied report, output path or green verdict is accepted. Scope
    and current HEAD are rechecked inside the atomic local write.
    """
    need(allow_record is True,"Explicit local record approval required")
    need(not conn.in_transaction,"Finish the workspace transaction first")
    spec=slop.policy(raw_policy,expected_policy_sha256)
    reg,head=_current(conn,pid,token)
    need(head is not None and head==spec["commit"] and reg==spec["registration"],
         "Record only an explicitly reviewed current-HEAD policy")
    report=slop.audit(conn,pid,token,raw_policy,expected_policy_sha256)
    checked_report(report,expected_registration=reg,expected_commit=head,expected_policy=expected_policy_sha256)
    keys=(pid,reg["registration_digest"],reg["checkout_digest"])
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        need(_current(conn,pid,token)==(reg,head),"Selected project or HEAD changed before recording")
        _migrate(conn)
        where="project_id=? AND registration_digest=? AND checkout_digest=?"
        row=conn.execute("""SELECT id,project_id,registration_digest,checkout_digest,commit_sha,policy_sha256,
            report_sha256,record_sha256,recorded_at,CASE WHEN length(CAST(record_json AS BLOB))<=262144 THEN record_json END AS record_json
            FROM anti_slop_observations WHERE """+where+" AND report_sha256=?",(*keys,report["report_sha256"])).fetchone()
        if row is not None:
            value=_row_checked(row,reg)
            need(value["report"]==report,"Stored report changed")
            return {"report":report,"observation_id":row["id"],"recorded_at":value["recorded_at"],
                    "record_sha256":value["record_sha256"],"deduplicated":True,"supplemental":True}
        count=conn.execute("SELECT count(*) FROM anti_slop_observations WHERE "+where,keys).fetchone()[0]
        need(count<MAX_PER_REGISTRATION,"Static observation history limit reached")
        body={"schema":SCHEMA,"kind":"local_static_audit","registration":reg,"recorded_at":int(time.time()),
              "report":report,"supplemental":True,"release_authorized":False}
        value=dict(body,record_sha256=slop.digest(body))
        raw=review_reports.canonical(value)
        need(len(raw)<=MAX_RECORD_BYTES,"Observation exceeds storage limit")
        ident=conn.execute("""INSERT INTO anti_slop_observations
           (project_id,registration_digest,checkout_digest,commit_sha,policy_sha256,report_sha256,record_sha256,recorded_at,record_json)
           VALUES(?,?,?,?,?,?,?,?,?)""",(*keys,head,expected_policy_sha256,report["report_sha256"],value["record_sha256"],
                                         value["recorded_at"],raw.decode("ascii"))).lastrowid
    return {"report":report,"observation_id":ident,"recorded_at":value["recorded_at"],"record_sha256":value["record_sha256"],
            "deduplicated":False,"supplemental":True}


def _summarize(row,reg,current):
    value=_row_checked(row,reg);report=value["report"]
    result={k:report[k] for k in ("commit","status","policy_sha256","report_sha256","coverage","unsuppressed_count","suppressed_count","ast_version","detector_version")}
    result.update(id=row["id"],recorded_at=value["recorded_at"],record_sha256=value["record_sha256"],
                  source="local_static_audit",stale=not current,supplemental=True,release_authorized=False)
    shown=[];left=DISPLAY_ANCHORS
    for item in report["findings"][:DISPLAY_FINDINGS]:
        anchors=item["anchors"][:left]
        if not anchors:break
        left-=len(anchors)
        shown.append(dict(item,anchors=anchors,anchor_count=len(item["anchors"]),anchors_limited=len(anchors)<len(item["anchors"])))
    result.update(findings=shown,findings_limited=len(shown)<len(report["findings"]) or any(i["anchors_limited"] for i in shown))
    return result


def project_reports(conn,pid,token,head):
    """Bounded read-only current/archive projection; no schema initialization."""
    need(not conn.in_transaction,"Read current scope outside an existing transaction")
    reg,actual=_current(conn,pid,token,report_only=True)
    need(head==actual,"Selected HEAD changed")
    current=[];archive=[];invalid=0;more=False;foreign=0;foreign_more=False
    if _ready(conn):
        scope=(pid,reg["registration_digest"],reg["checkout_digest"])
        where="project_id=? AND registration_digest=? AND checkout_digest=?"
        foreign=conn.execute("""SELECT count(*) FROM (SELECT id FROM anti_slop_observations
            WHERE project_id=? AND (registration_digest<>? OR checkout_digest<>?) LIMIT 1001)""",scope).fetchone()[0]
        foreign_more=foreign>1000;foreign=min(foreign,1000)
        query="""SELECT id,project_id,registration_digest,checkout_digest,commit_sha,policy_sha256,report_sha256,
            record_sha256,recorded_at,CASE WHEN length(CAST(record_json AS BLOB))<=262144 THEN record_json END AS record_json
            FROM anti_slop_observations WHERE """+where
        for is_current,arr in ((True,current),(False,archive)):
            if actual is None and is_current:continue
            add=" AND commit_sha=?" if is_current else " AND commit_sha<>?" if actual is not None else ""
            args=(*scope,actual) if add else scope
            rows=conn.execute(query+add+" ORDER BY id DESC LIMIT ?",(*args,READ_LIMIT+1)).fetchall()
            more=more or len(rows)>READ_LIMIT
            for row in rows[:READ_LIMIT]:
                try:summary=_summarize(row,reg,is_current)
                except (ValueError,TypeError,KeyError,AttributeError,RecursionError,UnicodeError):
                    invalid+=1;continue
                if len(arr)<REPORT_LIMIT:arr.append(summary)
                else:more=True
    need(_current(conn,pid,token,report_only=True)==(reg,actual),"Selected project or HEAD changed")
    return {"head":actual,"registration_digest":reg["registration_digest"],"current":current,"archive":archive,
            "history_truncated":more,"excluded_registration":foreign,"excluded_registration_more":foreign_more,"excluded_invalid":invalid,
            "scope":"committed_HEAD_only","supplemental":True,"release_authorized":False}
