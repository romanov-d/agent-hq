"""Escaped local review presentation; exported packets exclude code and raw report payloads."""
import html
from datetime import datetime, timezone
import json
from .review_git import diff
from . import review_packet

E=html.escape

def stamp(ts):
    return datetime.fromtimestamp(ts,timezone.utc).strftime("%Y-%m-%d %H:%M UTC") if ts is not None else "not recorded"
CSS="""*{box-sizing:border-box}body{margin:0;background:#f4f4ef;color:#202322;font:16px/1.5 system-ui,sans-serif}main{max-width:980px;margin:auto;padding:38px 20px 70px}
header{border-bottom:2px solid currentColor;padding-bottom:18px}h1{font-size:clamp(2rem,7vw,4.4rem);line-height:1;margin:12px 0}
h2{font-size:1.35rem;margin:28px 0 8px}article,details{overflow-wrap:anywhere;background:#fff;padding:12px 16px;margin:6px 0;border-radius:8px}summary{cursor:pointer;overflow-wrap:anywhere}
code,pre{font:13px/1.5 ui-monospace,monospace;overflow-wrap:anywhere}pre{overflow:auto;max-height:420px;padding:12px;background:#1f2421;color:#ebeee9;border-radius:4px}
small{display:block;color:#565e58}.badge{display:inline-block;font-weight:700;border-radius:4px;padding:4px 10px;background:#eddfae}.pass{background:#afdfc3}.fail{background:#ffc2ac}
a{color:inherit}@media(prefers-color-scheme:dark){body{background:#151817;color:#e5ebe5}article,details{background:#252a27}small{color:#bdc7be}.badge{color:#18211a}}"""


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


def page(p, changes=None, notes=()):
    s=["<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width, initial-scale=1'><title>Review packet · Agent HQ</title><style>",
       CSS,"</style><main><header><small>AGENT HQ / LOCAL REVIEW</small><h1>Review packet</h1>",
       "<span class='badge "+E(p["verdict"])+"'>"+E(p["verdict"].upper())+"</span> &nbsp; Mission %d · Task %d · Attempt %d"%(p["mission"],p["task"],p["attempt"]),
       "<small>Base <code>"+E(p["base"])+"</code><br>Head <code>"+E(p["head"])+"</code></small></header>"]
    if changes is not None:
        s.append("<nav aria-label='Review sections'><a href='#evidence'>Proof</a> · <a href='#diff'>Diff</a> · <a download='review.json' href='/review/%d/packet.json'>Export JSON</a></nav>"%p["attempt"])
    if p["historical"]: s.append("<article>Historical attempt. This checkpoint cannot verify the latest attempt.</article>")
    s+=["<h2 id=evidence>Evidence gate</h2>","<article>"+("<br>".join(map(E,p["reasons"])) or "All declared checks passed on this exact checkpoint.")+"</article>",
        "<article>Tests · "+E(p["tests"]["status"])+"<small>"+str(len(p["tests"]["runs"]))+" recorded / "+str(p["tests"]["declared"])+" declared · local mission ledger · "+stamp(p["tests"]["recorded_at"])+" · "+E(", ".join(p["tests"]["runner_versions"]) or "version not recorded")+"</small></article>"]
    for k in p["required"] or []:
        a=p["artifacts"].get(k)
        extra=""
        if k=="security" and a and "known_findings" in a:
            extra="<small>Known findings: %d · Coverage: %s</small>"%(a["known_findings"],E(a["coverage"]))
            for tool in a["scanners"]:
                extra+="<small>"+E(tool["name"])+" · "+E(tool["status"])+" · "+(str(tool["findings"])+" findings" if tool["findings"] is not None else "count unknown")+" · "+E(tool.get("version","version unknown"))+"</small>"
        s.append("<article>"+E(k)+" · "+(E(a["observed"])+"<small>"+E(a["origin"])+" · "+stamp(a["recorded_at"])+" · validator v1 · "+E(a["report_sha256"])+"</small>" if a else "unknown <small>No evidence · source, time and tool version unknown. Run or import the declared check.</small>")+extra+"</article>")
    s.append("<h2>Repository readiness</h2><small>Git tree · commit time "+stamp(p["readiness"]["commit_time"])+" · inspector v1. Tracked files are signals, not proof that a command passed.</small>")
    for r in p["readiness"]["categories"]:
        names=", ".join(a["path"] for a in r["anchors"])
        s.append("<details><summary>"+E(r["category"])+" · "+E(r["state"])+"</summary><small>"+E(names or "No tracked signal")+"</small>"+E(r["next_step"])+"</details>")
    s.append("<h2 id=diff>Changed files</h2><small>Exact base and checkpoint. No working tree changes.</small>")
    for file in (changes or p["change"])["files"]:
        counts="binary" if file["additions"] is None else "+%d / −%d"%(file["additions"],file["deletions"])
        s.append("<details><summary>"+E(file["path"])+" · "+counts+"</summary><small>Before "+E(file["before"] or "absent")+"<br>After "+E(file["after"] or "absent")+"</small>")
        if "hunks" in file: s.append("<pre>"+E(file["hunks"])+"</pre>"+("Excerpt truncated" if file["truncated"] else ""))
        else: s.append("<small>"+E(file.get("omitted","Raw source excluded from export."))+"</small>")
        for note in notes:
            if note["file"]==file["path"] and note["blob"]==file["after"]:
                s.append("<article>Line %d · %s</article>"%(note["line"],E(note["note"])))
        s.append("</details>")
    if not p["change"]["files"]: s.append("<article>No file changes between these commits.</article>")
    s.append("<details><summary>Redacted machine record</summary><pre>"+E(json.dumps(p,ensure_ascii=True,indent=2))+"</pre></details>")
    s.append("</main></html>")
    return "".join(s)


def dashboard(conn,aid):
    c=review_packet.context(conn,aid)
    p=review_packet.packet(conn,aid)
    return page(p,diff(c["repo"],c["base"],c["head"],True),review_packet.notes(conn,aid,c["head"])).encode("utf-8")
