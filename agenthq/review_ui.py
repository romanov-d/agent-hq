"""Escaped local review presentation; exported packets exclude code and raw report payloads."""
import html
from datetime import datetime, timezone
import json
from .review_git import diff
from . import review_packet

E=html.escape

def stamp(ts):
    return datetime.fromtimestamp(ts,timezone.utc).strftime("%Y-%m-%d %H:%M UTC") if ts is not None else "not recorded"
# Static brand geometry and Phosphor Bold v2.0.8 paths from the shipped dashboard.
# See docs/brand/PHOSPHOR-LICENSE.txt.
BRAND = '<svg aria-hidden="true" viewBox="0 0 32 32" width="24" height="24" fill="currentColor"><path d="M2 2H18L24 8V14H18V11L15 8H8V16H2ZM30 30H14L8 24V18H14V21L17 24H24V16H30Z"/></svg>'
ICONS = {
    "clock": "M128,20A108,108,0,1,0,236,128,108.12,108.12,0,0,0,128,20Zm0,192a84,84,0,1,1,84-84A84.09,84.09,0,0,1,128,212Zm68-84a12,12,0,0,1-12,12H128a12,12,0,0,1-12-12V72a12,12,0,0,1,24,0v44h44A12,12,0,0,1,196,128Z",
    "shield": "M208,36H48A20,20,0,0,0,28,56V114.8c0,92.36,78.1,123,93.76,128.18a19.6,19.6,0,0,0,12.48,0C149.9,237.78,228,207.16,228,114.8V56A20,20,0,0,0,208,36Zm-4,78.8c0,73.56-60.53,99.53-76,105-15.47-5.42-76-31.39-76-104.95V60H204ZM79.51,144.49a12,12,0,1,1,17-17L112,143l47.51-47.51a12,12,0,0,1,17,17l-56,56a12,12,0,0,1-17,0Z",
    "warning": "M240.26,186.1,152.81,34.23h0a28.74,28.74,0,0,0-49.62,0L15.74,186.1a27.45,27.45,0,0,0,0,27.71A28.31,28.31,0,0,0,40.55,228h174.9a28.31,28.31,0,0,0,24.79-14.19A27.45,27.45,0,0,0,240.26,186.1Zm-20.8,15.7a4.46,4.46,0,0,1-4,2.2H40.55a4.46,4.46,0,0,1-4-2.2,3.56,3.56,0,0,1,0-3.73L124,46.2a4.77,4.77,0,0,1,8,0l87.44,151.87A3.56,3.56,0,0,1,219.46,201.8ZM116,136V104a12,12,0,0,1,24,0v32a12,12,0,0,1-24,0Zm28,40a16,16,0,1,1-16-16A16,16,0,0,1,144,176Z",
}


def icon(name):
    return '<svg class="glyph" aria-hidden="true" viewBox="0 0 256 256" width="16" height="16" fill="currentColor"><path d="'+ICONS[name]+'"/></svg>'


CSS="""/* Same graphite / cobalt palette as the local dashboard. Single self-contained page. */
:root{color-scheme:dark;--bg:#1b1c20;--panel:#23252a;--panel-2:#2b2d33;--line:#353840;--ink:#f3f4f6;--ink-2:#bec1c8;--ink-3:#a1a5b0;--accent:#9aafff;--accent-soft:#253252;--accent-solid:#3956bc;--green:#77d6a8;--green-soft:#193b2e;--amber:#e8c17a;--amber-soft:#3c3020;--red:#f49e9c;--red-soft:#482d31}
@media(prefers-color-scheme:light){:root{color-scheme:light;--bg:#f8f8f6;--panel:#fff;--panel-2:#efefed;--line:#dededb;--ink:#222326;--ink-2:#50525a;--ink-3:#666a74;--accent:#3956bc;--accent-soft:#e8ecfa;--green:#146d43;--green-soft:#e3f1e9;--amber:#865608;--amber-soft:#f6edda;--red:#a83c39;--red-soft:#f7e5e3}}
*{box-sizing:border-box}html{scroll-padding-top:18px}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.48 system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;-webkit-font-smoothing:antialiased}
main{width:min(1120px,100%);margin:auto;padding:20px 30px 64px}a{color:inherit;text-decoration:none}a:focus-visible,summary:focus-visible{outline:2px solid var(--accent);outline-offset:3px}
.topline{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:4px 0 22px}.wordmark{display:flex;gap:8px;align-items:center;font-size:16px;font-weight:720;letter-spacing:-.3px}.wordmark svg{color:var(--accent)}
.scope{font-size:12px;color:var(--ink-3);min-width:0;overflow-wrap:anywhere;text-align:right}.eyebrow{font-size:12px;color:var(--ink-3);font-weight:620;letter-spacing:.025em}
.hero{background:var(--panel);border-radius:12px;padding:20px 22px;display:grid;grid-template-columns:1fr minmax(0,1.35fr);gap:18px;align-items:center}.hero h1{font-size:clamp(25px,3vw,34px);line-height:1.15;font-weight:700;letter-spacing:-1px;margin:6px 0 12px}.hero p{margin:7px 0;color:var(--ink-3)}.sha-stack{display:grid;gap:12px;min-width:0;padding:16px;background:var(--panel-2);border-radius:8px}.sha-line{display:grid;gap:4px;min-width:0}.sha-key{display:flex;align-items:center;gap:8px;color:var(--ink-3);font-size:12px}.short{font:600 12px/1.5 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;color:var(--ink)}.sha{color:var(--ink-2);font-size:12px;overflow-wrap:anywhere}
.badge{display:inline-flex;align-items:center;gap:7px;font-size:12px;font-weight:730;letter-spacing:.025em;border-radius:6px;padding:5px 9px;background:var(--amber-soft);color:var(--amber)}.badge.pass{background:var(--green-soft);color:var(--green)}.badge.fail{background:var(--red-soft);color:var(--red)}.glyph{flex-shrink:0;vertical-align:middle}
nav{display:flex;gap:8px;flex-wrap:wrap;margin:14px 0 24px}nav a{min-height:44px;display:inline-flex;align-items:center;justify-content:center;gap:7px;padding:0 16px;font-weight:620;background:var(--panel-2);border-radius:7px}nav a:hover{color:var(--accent)}nav a:first-child{color:var(--accent);background:var(--accent-soft)}nav a[download]{margin-left:auto;background:var(--accent-solid);color:white}nav a[download]:hover{color:white;filter:brightness(.93)}
h2{font-size:17px;font-weight:690;letter-spacing:-.25px;margin:0}section{margin:24px 0}.sectionhead{display:flex;align-items:center;justify-content:space-between;gap:12px;margin:0 0 10px}.sectionhead h2{display:flex;align-items:center;gap:8px}.sectionhead .glyph{color:var(--ink-3)}.sectionhead small{margin:0;text-align:right}
article,details{min-width:0;overflow-wrap:anywhere;background:var(--panel);border-radius:8px;padding:12px 14px;margin:0}
.notice{color:var(--ink-2);padding:11px 14px;background:var(--panel-2);margin-bottom:10px;border-radius:8px}.notice b{color:var(--ink)}
.evidence-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(240px,100%),1fr));gap:8px}.evidence-row{display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:7px}.evidence-row>b{font-weight:650}.state{display:inline-flex;align-items:center;gap:5px;color:var(--ink-3);font-weight:620;font-size:12px}.state.pass{color:var(--green)}.state.fail{color:var(--red)}.state.unknown{color:var(--amber)}
small{display:block;color:var(--ink-3);font-size:12px;line-height:1.5;overflow-wrap:anywhere}.tool-row{margin-top:5px}
.readiness-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px}.readiness-grid details summary,.files details summary{min-height:38px;display:flex;align-items:center;justify-content:space-between;gap:12px;cursor:pointer;font-weight:620;list-style:none;padding:0}.optional{color:var(--ink-3);font-size:12px;font-weight:500;white-space:nowrap}summary::-webkit-details-marker{display:none}summary::before{content:"";width:6px;height:6px;flex:none;border-right:2px solid var(--ink-3);border-bottom:2px solid var(--ink-3);transform:rotate(-45deg);margin-right:5px}details[open] summary::before{transform:rotate(45deg)}summary>span:first-child{flex:1;min-width:0;overflow-wrap:anywhere}details[open] summary{margin-bottom:8px}.details-body{color:var(--ink-2);padding:2px 0 8px}
.files{display:grid;gap:7px}.counts{display:inline-flex;gap:10px;font:600 12px/1.4 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;white-space:nowrap;color:var(--ink-3)}.plus{color:var(--green)}.minus{color:var(--red)}
code,pre{font:12px/1.55 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;overflow-wrap:anywhere}pre{max-height:420px;overflow:auto;background:var(--panel-2);color:var(--ink);padding:12px;border-radius:6px;tab-size:2;margin:10px 0 4px;white-space:pre;scrollbar-width:thin}footer{margin-top:26px}footer details summary{cursor:pointer;font-weight:600;min-height:32px}
@media(max-width:720px){.readiness-grid details summary,.files details summary{min-height:44px}.readiness-grid details,.files details{padding-block:8px}main{padding:16px 16px 48px}.topline{padding-bottom:14px;align-items:flex-start}.hero{grid-template-columns:1fr;padding:16px;gap:12px}.sha-stack{padding:12px}.hero h1{margin-top:3px}.readiness-grid{grid-template-columns:repeat(2,minmax(0,1fr))}.sectionhead{align-items:flex-start}.sectionhead small{max-width:48%}nav{margin:12px 0 20px}nav a{padding:0 13px}nav a[download]{margin-left:0}section{margin:20px 0}}
@media(max-width:390px){.readiness-grid{grid-template-columns:1fr}.sectionhead{display:block}.sectionhead small{max-width:none;text-align:left;margin-top:3px}.topline .scope{max-width:50%}nav a[download]{flex:1}}
"""


def markdown(p):
    # No project-authored strings are interpreted as markdown.
    lines=["# Agent HQ review", "", "Mission %d / task %d / attempt %d"%(p["mission"],p["task"],p["attempt"]),
           "","Gate: **"+p["verdict"]+"**", "","Base: `"+p["base"]+"`","Head: `"+p["head"]+"`",
           "Packet SHA-256: `"+p["packet_sha256"]+"`","", "Declared test plan: `"+p["tests"]["plan_sha256"]+"`",
           "Tests: "+p["tests"]["status"]+" ("+str(len(p["tests"]["runs"]))+" recorded)", "",
           "## Review notes", *["- "+r for r in p["reasons"]],"","## Artifacts",
           *["- "+k+": "+a["observed"]+" / "+a["origin"]+" / `"+a["report_sha256"]+"`" for k,a in sorted(p["artifacts"].items())],
           "", "## Readiness signals", *["- "+c["category"]+": "+c["state"] for c in p["readiness"]["categories"]],
           "", "Changed files: "+str(len(p["change"]["files"])), "", "Full redacted machine record (JSON):", ""]
    # The machine record has paths but not raw diffs. Indented code cannot terminate early.
    return "\n".join(lines)+"\n"+"\n".join("    "+s for s in json.dumps(p,ensure_ascii=True,indent=2).splitlines())+"\n"


def label_state(state):
    glyph = {"pass": "shield", "fail": "warning", "unknown": "clock"}.get(state, "clock")
    return '<span class="state '+E(state)+'">'+icon(glyph)+E(state.title())+'</span>'


def sha_line(label, value):
    return '<div class="sha-line"><span class="sha-key">'+E(label)+' <b class="short">'+E(value[:12])+'</b></span><code class="sha">'+E(value)+'</code></div>'


def journey_details(r):
    """Display typed measured step metadata, never selectors or inputs."""
    s=["<p>"+E(r["scenario_id"])+" · "+str(r["case_count"])+" local browser cases per revision</p>"]
    for side in ("baseline","candidate"):
        s.append("<small>"+E(side.title())+" · "+E(r[side]["commit"][:12])+"</small>")
        for case in r[side]["cases"]:
            s.append("<details><summary><span>"+E(case["browser"])+" "+str(case["width"])+"×"+str(case["height"])+"</span>"+label_state(case["status"])+"</summary>")
            for step in case["steps"]:
                s.append("<small>"+E(step["id"])+" · "+E(step["action"])+(" / "+E(step["assertion"]) if "assertion" in step else "")+" · "+E(step["status"])+(" · "+E(step["failure_class"].replace("_"," ")) if step.get("failure_class") else "")+"</small>")
            if "screenshot_sha256" in case:s.append("<small>Screenshot SHA-256 <code>"+E(case["screenshot_sha256"])+"</code></small>")
            s.append("</details>")
    return "".join(s)


def qa_section(p):
    bound=p["artifacts"].get("journey",{}).get("receipt_sha256")
    rows=[row for row in p.get("qa_receipts",[]) if not (bound and row["kind"]=="journey" and row["receipt_sha256"]==bound)]
    s=["<section id=qa><div class='sectionhead'><h2>Project QA</h2><small>Supplemental receipts · exact selected checkpoint</small></div>",
       "<div class='notice'>Run approved local manifests from the CLI. This read-only view never starts a test. QA receipts do not automatically satisfy the Evidence Gate.</div>"]
    if not rows:
        s.append("<article><small>No QA receipts for this attempt. Review the manifest and use <code>agent-hq qa collect %d …</code>.</small></article>"%p["attempt"])
    else:
        s.append("<div class='files'>")
        titles={"browser":"Browser matrix","api":"HTTP contract","security":"Security scan","crash":"Compatibility matrix","readiness":"Readiness before / after","journey":"User journey"}
        for row in rows:
            r=row["result"];state=r["status"]
            s.append("<details><summary><span>"+E(titles[row["kind"]])+"</span>"+label_state(state)+"</summary>")
            sources={"synthetic_fixture":"Synthetic local fixture","trusted_local_fixture":"Trusted local fixture","committed_static_browser_bundle":"Committed static bundle","committed_static_journey_bundle":"Committed static user journey","committed_git_tree":"Committed Git tree","local_native_scanners":"Local native scanners","synthetic":"Synthetic matrix","local":"Local matrix"}
            source=sources.get(r.get("source"),"Local observation")
            s.append("<small>"+E(source)+" · "+stamp(row["recorded_at"])+" · Receipt <code title='"+E(row["receipt_sha256"],quote=True)+"'>"+E(row["receipt_sha256"][:16])+"…</code></small>")
            if row["kind"]=="journey":
                s.append(journey_details(r))
            elif row["kind"]=="readiness":
                s.append("<p>"+str(len(r["new_signals"]))+" signals added · "+str(len(r["lost_signals"]))+" lost · "+str(len(r["fix_queue"]))+" checks or signals unresolved. No effectiveness score.</p>")
                for q in r["fix_queue"]:s.append("<small>"+E(q["category"])+": "+E(q["action"])+"</small>")
            elif row["kind"]=="browser":
                s.append("<p>"+str(r["case_count"])+(" viewport" if r["case_count"]==1 else " viewports")+" per revision · actual local browser captures, not a physical device or dynamic deployment.</p>")
                for side in ("baseline","candidate"):
                    s.append("<small>"+E(side.title())+" · "+E(r[side]["commit"][:12])+"</small>")
                    for case in r[side]["cases"]:
                        s.append("<small>"+E(case["browser"])+" "+str(case["width"])+"×"+str(case["height"])+" "+E(case["theme"])+" · "+E(case["status"])+"</small>")
            elif row["kind"]=="api":
                s.append("<p>"+str(r["case_count"])+(" local HTTP check." if r["case_count"]==1 else " local HTTP checks.")+" Served build SHA not attested.</p>")
            elif row["kind"]=="security":
                s.append("<p>Known findings: %d · Coverage: %s</p>"%(r["known_findings"],E(r["coverage"])))
            elif row["kind"]=="crash":
                s.append("<p>%d matrix cells · declared revisions and cases.</p>"%r["cells"])
            s.append("</details>")
        s.append("</div>")
    s.append("</section>")
    return "".join(s)


def page(p, changes=None, notes=(), project_name=None, readiness_summary=None):
    state = p["verdict"]
    heading = "Historical checkpoint" if p["historical"] else "Current checkpoint"
    badge = '<span class="badge '+E(state)+'">'+icon({"pass":"shield","fail":"warning","incomplete":"clock"}[state])+E(state.upper())+'</span>'
    scope = "Mission %d / Task %d / Attempt %d"%(p["mission"],p["task"],p["attempt"])
    s=["<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width, initial-scale=1'><title>Review packet · Agent HQ</title><style>",
       CSS,"</style><main><div class='topline'><div class='wordmark'>"+BRAND+"Agent HQ</div><div class='scope'>"+E(scope)+"</div></div>",
       "<header class='hero'><div><div class='eyebrow'>"+E(project_name or "LOCAL REVIEW")+" · "+E(heading)+"</div><h1>Review packet</h1>"+badge+
       "<p>"+("Evidence applies to a previous attempt." if p["historical"] else "Declared checks and attached evidence.")+"</p></div><div class='sha-stack'>",
       sha_line("Base",p["base"]),sha_line("Head",p["head"]),"</div></header>"]
    if changes is not None:
        s.append("<nav aria-label='Review sections'><a href='#evidence'>Proof</a><a href='#diff'>Diff</a><a href='#qa'>QA</a><a download='review.json' href='/review/%d/packet.json'>Export JSON</a></nav>"%p["attempt"])
    if p["historical"]: s.append("<p class='notice'>Historical attempt. This checkpoint cannot verify the latest attempt.</p>")
    s.append("<section id=evidence><div class='sectionhead'><h2>"+icon("shield")+"Evidence gate</h2><small>"+str(len(p["required"] or []))+" required artifacts</small></div>")
    s.append("<div class='notice'>"+("<br>".join(map(E,p["reasons"])) or "All declared checks passed on this exact checkpoint.")+"</div>")
    s.append("<div class='evidence-grid'><article><div class='evidence-row'><b>Declared tests</b>"+label_state(p["tests"]["status"])+"</div><small>"+str(len(p["tests"]["runs"]))+" recorded / "+str(p["tests"]["declared"])+" declared · local mission ledger · "+stamp(p["tests"]["recorded_at"])+" · "+E(", ".join(p["tests"]["runner_versions"]) or "version not recorded")+"</small></article>")
    for k in p["required"] or []:
        a=p["artifacts"].get(k)
        extra=""
        if k=="journey":
            extra="<small>Typed browser journey is distinct from native declared tests.</small>"
            if a:
                matched=next((x for x in p.get("qa_receipts",[]) if x["kind"]=="journey" and x["receipt_sha256"]==a.get("receipt_sha256")),None)
                if matched:extra+="<details><summary>Human Simulator observations</summary>"+journey_details(matched["result"])+"</details>"
        if k=="security" and a and "known_findings" in a:
            extra="<small>Known findings: %d · Coverage: %s</small>"%(a["known_findings"],E(a["coverage"]))
            for tool in a["scanners"]:
                extra+="<small class='tool-row'>"+E(tool["name"])+" · "+E(tool["status"])+" · "+(str(tool["findings"])+" findings" if tool["findings"] is not None else "count unknown")+" · "+E(tool.get("version","version unknown"))+"</small>"
        s.append("<article><div class='evidence-row'><b>"+E(k.title())+"</b>"+label_state(a["observed"] if a else "unknown")+"</div>"+
            ("<small>"+E(a["origin"])+" · "+stamp(a["recorded_at"])+" · validator v1 · "+E(a["report_sha256"])+"</small>" if a else "<small>No evidence · source, time and tool version unknown. Run or import the declared check.</small>")+extra+"</article>")
    s.append("</div>")
    r = readiness_summary
    if r:
        counts = r["totals"]
        s.append("<article class='evidence-row'><div><b>Local evidence readiness</b><small>"+str(counts["pass"])+" passed · "+str(counts["fail"])+" failed · "+str(counts["incomplete"])+" incomplete · "+str(counts["observed"])+" observed</small><small>Human release approval required · deployment not verified</small></div>"+label_state(r["evidence_state"])+"</article>")
    s.append("</section><section><div class='sectionhead'><h2>Repository readiness</h2><small>Git tree · "+stamp(p["readiness"]["commit_time"])+" · inspector v1</small></div><p class='notice'>Tracked files are signals, not proof that a command passed.</p><div class='readiness-grid'>")
    for r in p["readiness"]["categories"]:
        names=", ".join(a["path"] for a in r["anchors"])
        s.append("<details><summary><span>"+E("CI" if r["category"]=="ci" else r["category"].title())+"</span><span class='optional'>"+E(r["state"])+"</span></summary><div class='details-body'><small>"+E(names or "No tracked signal")+"</small>"+E(r["next_step"])+"</div></details>")
    files = (changes or p["change"])["files"]
    s.append("</div></section>"+qa_section(p)+"<section id=diff><div class='sectionhead'><h2>Changed files</h2><small>"+str(len(files))+" files · exact base / head</small></div><div class='files'>")
    for file in files:
        counts="<span class='counts'>binary</span>" if file["additions"] is None else "<span class='counts'><span class='plus'>+%d</span><span class='minus'>−%d</span></span>"%(file["additions"],file["deletions"])
        s.append("<details><summary><span>"+E(file["path"])+"</span>"+counts+"</summary><small>Before "+E(file["before"] or "absent")+"<br>After "+E(file["after"] or "absent")+"</small>")
        if "hunks" in file: s.append("<pre>"+E(file["hunks"])+"</pre>"+("Excerpt truncated" if file["truncated"] else ""))
        else: s.append("<small>"+E(file.get("omitted","Raw source excluded from export."))+"</small>")
        for note in notes:
            if note["file"]==file["path"] and note["blob"]==file["after"]:
                s.append("<article>Line %d · %s</article>"%(note["line"],E(note["note"])))
        s.append("</details>")
    if not p["change"]["files"]: s.append("<article>No file changes between these commits.</article>")
    s.append("</div></section><footer><details><summary>Redacted machine record</summary><pre>"+E(json.dumps(p,ensure_ascii=True,indent=2))+"</pre></details></footer>")
    s.append("</main></html>")
    return "".join(s)

def dashboard(conn,aid):
    c=review_packet.context(conn,aid)
    from .release_readiness import report
    p, projection=report(conn,aid)
    row=conn.execute("SELECT p.name FROM projects p JOIN missions m ON m.project_id=p.id WHERE m.id=?",(c["mission"],)).fetchone()
    return page(p,diff(c["repo"],c["base"],c["head"],True),review_packet.notes(conn,aid,c["head"]),row["name"] if row else None,readiness_summary=projection).encode("utf-8")
