"""Validate and summarize existing native report formats. No executable imports."""
import hashlib
import json
import re
import stat
from pathlib import Path
from .review_git import SHA, SHA256, git, require, trees

KINDS = ("security", "visual", "crash")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False).encode("ascii")


def load(data):
    def pairs(items):
        result = dict(items)
        require(len(result) == len(items), "duplicate JSON key")
        return result
    def invalid(_):
        raise ValueError("invalid JSON number")
    try:
        return json.loads(data.decode("utf-8"), object_pairs_hook=pairs, parse_constant=invalid)
    except (UnicodeError, RecursionError):
        raise ValueError("invalid report encoding or depth") from None


def read(path, limit=2*1024*1024):
    p = Path(path)
    require(not p.is_symlink() and stat.S_ISREG(p.stat().st_mode), "ordinary file required")
    with p.open("rb") as f:
        data = f.read(limit + 1)
    require(len(data) <= limit, "artifact exceeds size limit")
    return data


def keys(obj, req, optional=()):
    require(isinstance(obj, dict) and set(req) <= set(obj) <= set(req) | set(optional),
            "unsupported or incomplete report schema")


def sha256(value):
    require(isinstance(value, str) and SHA256.fullmatch(value), "invalid SHA-256")
    return value


def positive_run(ev):
    return (isinstance(ev, dict) and type(ev.get("exit_code")) is int and ev["exit_code"] == 0
            and ev.get("timed_out") is False and ev.get("output_truncated") is False)


def version(value):
    require(isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9._+\-]{1,60}", value), "invalid tool version")
    return value


def security(r, ctx):
    keys(r, ("schema", "source_sha", "snapshot_files", "status", "known_findings", "scanners"))
    require(r["source_sha"] == ctx["head"], "security report is for another checkpoint")
    require(type(r["snapshot_files"]) is int and r["snapshot_files"] > 0, "missing snapshot")
    scanners = r["scanners"]
    require(isinstance(scanners, list) and len(scanners) == 3 and
            {s["name"] for s in scanners} == {"gitleaks","semgrep","osv-scanner"}, "missing scanners")
    states, provenance, scanner_summary, total = [], [], [], 0
    for s in scanners:
        state, count = s["status"], s["findings"]
        require(state in ("pass", "findings", "not_verified"), "unknown scanner state")
        require(count is None and state == "not_verified" or type(count) is int and count >= 0,
                "invalid finding count")
        total += count or 0
        meta = dict(name=s["name"], status=state, findings=count)
        if isinstance(s.get("version"), str) and re.fullmatch(r"[a-zA-Z0-9._+\-]{1,60}", s["version"]):
            meta["version"] = s["version"]
        if isinstance(s.get("executable_sha256"), str) and SHA256.fullmatch(s["executable_sha256"]):
            meta["executable_sha256"] = s["executable_sha256"]
        scanner_summary.append(meta)
        if state == "pass":
            require(count == 0 and positive_run(s.get("evidence")), "invalid clean scan")
            record = dict(name=s["name"], version=version(s["version"]), executable_sha256=sha256(s["executable_sha256"]))
            if s["name"] != "osv-scanner":
                record["rules_sha256"] = sha256(s["rules_sha256"])
                if s["name"] == "semgrep":
                    require(type(s["candidate_files"]) is int and 0 < s["candidate_files"] == s["scanned_files"], "partial scan")
            else:
                require(type(s["lockfile_count"]) is int and 0 < s["lockfile_count"] == s["scanned_lockfiles"] and
                        isinstance(s["offline_databases"], list) and s["offline_databases"], "missing database evidence")
                record["database_sha256"] = [sha256(db["sha256"]) for db in s["offline_databases"]]
            provenance.append(record)
        if state == "findings":
            require(type(count) is int and count > 0, "invalid findings")
        states.append(state)
    derived = "not_verified" if "not_verified" in states else "findings" if "findings" in states else "pass"
    require(derived == r["status"] and type(r["known_findings"]) is int and total == r["known_findings"],
            "inconsistent security report")
    # Native report prioritizes coverage state. A known positive finding,
    # including a partial scan, remains a red signal in the gate.
    return dict(observed="fail" if total else "unknown" if derived=="not_verified" else "pass",
                coverage="incomplete" if derived=="not_verified" else "complete",
                known_findings=total, scanners=scanner_summary, tools=provenance)


def visual(r, ctx, screenshot, document):
    keys(r, ("schema","source","url","manifest_sha256","browser","viewport","checks","status"),
         ("execution_error","document_sha256","screenshot"))
    require(r["source"] == "trusted_local_page", "unsupported visual source")
    sha256(r["manifest_sha256"])
    require("document_sha256" in r and document, "visual needs the committed HTML path; dynamic pages are not bound")
    item = trees(ctx["repo"],ctx["head"]).get(document)
    require(item and item[0] in ("100644","100755") and
            digest(git(ctx["repo"],"cat-file","blob",item[2])) == sha256(r["document_sha256"]),
            "document does not match checkpoint")
    require(screenshot and r.get("screenshot"), "visual requires original screenshot")
    png = read(screenshot, 12*1024*1024)
    require(png.startswith(b"\x89PNG\r\n\x1a\n") and len(png) == r["screenshot"]["bytes"] and
            digest(png) == sha256(r["screenshot"]["sha256"]), "screenshot does not match report")
    checks = r["checks"]
    keys(checks, ("layout","input_height","keyboard","accessibility","baseline","browser_errors"))
    require(r["browser"]["name"] in ("chromium","webkit"), "unknown browser")
    states = [c["status"] for c in checks.values()]
    require(all(s in ("pass","fail","not_applicable","not_requested","unsupported","error") for s in states), "unknown visual check state")
    require(checks["layout"]["status"] in ("pass","fail") and checks["browser_errors"]["status"] in ("pass","fail"), "required checks missing")
    state = "incomplete" if r.get("execution_error") or {"error","unsupported"}.intersection(states) else "fail" if "fail" in states else "pass"
    require(state == r["status"], "inconsistent visual report")
    return dict(observed="unknown" if state=="incomplete" else state, manifest_sha256=r["manifest_sha256"],
                browser=version(r["browser"]["name"]), version=version(r["browser"]["version"]),
                screenshot_sha256=digest(png), document_blob=item[2], document_sha256=r["document_sha256"])


def crash(r, ctx):
    keys(r, ("schema","source","title","manifest_sha256","producer_checks","rows"))
    require(r["source"] in ("local","synthetic"), "unknown crash source")
    sha256(r["manifest_sha256"])
    checks, rows = r["producer_checks"], r["rows"]
    require(isinstance(checks,list) and isinstance(rows,list) and checks and rows, "empty matrix")
    variants = {x["variant"]:x["sha"] for x in checks}
    require(len(variants)==len(checks) and {"base","head"}<=set(variants)<= {"base","head","compatible"}
            and variants["base"] == ctx["base"] and variants["head"] == ctx["head"], "matrix revision mismatch")
    statuses = [x["status"] == "pass" and positive_run(x["evidence"]) for x in checks]
    cells, consumers = set(), {}
    for row in rows:
        producer, cv, name = row["producer_variant"], row["consumer_variant"], row["consumer"]
        require(producer in variants and row["producer_sha"] == variants[producer] and cv in ("base","head")
                and isinstance(name,str) and name and SHA.fullmatch(row["consumer_sha"]), "invalid matrix cell")
        cell = (producer,name,cv)
        require(cell not in cells, "duplicate matrix cell")
        cells.add(cell)
        cases = row["cases"]
        require(isinstance(cases,list) and cases and len({c["id"] for c in cases})==len(cases), "empty/duplicate cases")
        signature = (row["consumer_sha"], digest(canonical(sorted([(c["id"],c["input"],c["expected"]) for c in cases],key=lambda it:it[0]))))
        require(consumers.setdefault((name,cv),signature)==signature, "inconsistent consumer/cases")
        ok = all(c["status"]=="pass" and positive_run(c["evidence"]) and canonical(c["actual"])==canonical(c["expected"]) for c in cases)
        require((row["status"]=="pass")==ok and row["status"] in ("pass","error","mismatch"), "inconsistent matrix status")
        statuses.append(ok)
    require(all((p,n,v) in cells for p in variants for n,v in consumers), "missing matrix cell")
    return dict(observed="pass" if all(statuses) else "fail", source=r["source"], manifest_sha256=r["manifest_sha256"], cells=len(cells))


def summarize(kind, raw, expected, ctx, *, screenshot=None, document=None):
    require(digest(raw) == sha256(expected), "raw artifact digest mismatch")
    r = load(raw)
    require(isinstance(r,dict) and type(r.get("schema")) is int and r["schema"]==1, "unsupported report schema")
    try:
        if kind=="security": result=security(r,ctx)
        elif kind=="visual": result=visual(r,ctx,screenshot,document)
        elif kind=="crash": result=crash(r,ctx)
        else: raise ValueError("unknown report kind")
    except (KeyError, TypeError, AttributeError, IndexError, RecursionError):
        raise ValueError("invalid native report structure") from None
    return dict(result, kind=kind, report_sha256=expected)
