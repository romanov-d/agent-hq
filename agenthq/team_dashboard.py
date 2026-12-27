"""Opt-in scoped team UI. Static assets; private data only via the team API.

Reuses the private dashboard's visual system, not its routes or credentials.
No external resources, provider operations, owner state, or persisted browser data.
"""
from .private_dashboard import CSS as PRIVATE_CSS

HTML = '''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Agent HQ · Team</title><link rel="stylesheet" href="/api/team/ui.css"><script defer src="/api/team/ui.js"></script>
</head><body><main>
<header><div class="team-brand"><svg viewBox="0 0 32 32" aria-hidden="true"><path fill="currentColor" d="M2 2H18L24 8V14H18V11L15 8H8V16H2ZM30 30H14L8 24V18H14V21L17 24H24V16H30Z"/></svg><span class="brand">Agent HQ <small>Teams</small></span></div><span class="local-label"><i></i>Local only</span></header>
<section id="sign-in" class="panel"><h1>Team workspace</h1><p>Sign in with your organization credential or invitation.</p>
<div class="mode-switch" role="group" aria-label="Access mode"><button type="button" id="mode-login" aria-pressed="true">Sign in</button><button type="button" id="mode-invite" aria-pressed="false">Use invitation</button></div>
<form id="login" method="post"><label for="organization">Organization ID</label><input id="organization" required maxlength="64" autocapitalize="none" autocomplete="off" spellcheck="false" pattern="[a-z0-9][a-z0-9_-]{0,63}">
<label for="credential" id="credential-label">Access credential</label><input id="credential" type="password" required maxlength="128" autocomplete="off" autocapitalize="none" spellcheck="false">
<button id="submit-login" type="submit">Sign in</button></form><button id="retry-logout" hidden type="button">Retry sign out</button></section>
<section id="workspace" hidden><div class="top"><div><h1 id="org-title" tabindex="-1"></h1><p id="membership"></p></div><div class="actions"><button id="refresh" type="button">Refresh</button><button id="logout" type="button">Sign out</button></div></div>
<div class="team-layout"><section class="panel inventory"><div class="section-head"><h2>Projects</h2><small id="selection-count"></small></div><div id="projects" class="team-list" aria-live="polite"></div></section>
<section class="panel report-panel"><div class="section-head"><div><h2>Overview</h2><small>Current project counts · observed activity</small></div><div class="range" role="group" aria-label="Activity period"><button type="button" data-days="7" aria-pressed="true">7d</button><button type="button" data-days="30" aria-pressed="false">30d</button><button type="button" data-days="90" aria-pressed="false">90d</button></div></div>
<div class="report-actions"><button type="button" id="report" class="primary" disabled>View report</button></div><div id="report-content" aria-live="polite"><p class="empty">Select projects to view their report.</p></div></section></div></section>
<p id="status" role="status" aria-live="polite"></p></main></body></html>'''

# Intentional reuse of the owner-private palette, controls, typography and
# responsive base. Team-specific grid/layout adds no separate UI dependency.
CSS = PRIVATE_CSS + '''
main{max-width:1180px;padding-top:24px}.team-brand,.local-label,.section-head,.project-line{display:flex;align-items:center;gap:10px;min-width:0}.team-brand svg{width:26px;height:26px;color:var(--accent);flex:none}.brand small{margin-left:5px}.local-label{font-size:12px;color:var(--muted)}.local-label i{width:7px;height:7px;border-radius:999px;background:var(--muted)}.local-label[data-connected=true] i{background:#74a890}.team-layout{display:grid;grid-template-columns:minmax(0,320px) minmax(0,1fr);gap:14px;align-items:start}.team-layout .panel{min-width:0;padding:20px;border-radius:12px}.section-head{justify-content:space-between;flex-wrap:wrap;margin-bottom:16px}.section-head h2{margin:0;font:650 16px/1.3 system-ui}#workspace .top{margin-bottom:20px}.top h1{overflow-wrap:anywhere}.top p{margin:5px 0 0}.team-list{display:grid;gap:6px}.project-line{display:flex;align-items:center;gap:12px;padding:12px;border-radius:8px;cursor:pointer;background:var(--panel2);color:var(--ink)}.project-line:hover{outline:1px solid var(--accent)}.project-line input{accent-color:var(--accent);min-height:18px;width:18px;height:18px;flex:none;margin:0;padding:0}.project-line>span{display:grid;gap:2px;min-width:0;flex:1}.project-line strong,.project-line small{overflow-wrap:anywhere}.project-line small{font-size:12px}.role-chip{font-size:12px;color:var(--muted);background:var(--panel);border-radius:5px;padding:4px 8px;overflow-wrap:anywhere}.mode-switch,.range{display:flex;gap:3px;padding:3px;background:var(--panel2);border-radius:8px}.mode-switch{margin:22px 0 18px}.mode-switch button{flex:1}.range button{min-height:32px;padding:4px 9px}.mode-switch button,.range button{border:0;background:transparent;color:var(--muted);font-weight:550;border-radius:6px}.mode-switch button[aria-pressed=true],.range button[aria-pressed=true]{background:var(--panel);color:var(--ink);box-shadow:0 1px 3px #0002}.primary{background:var(--accent);color:var(--bg);border:0;font-weight:650}.report-actions{display:flex;justify-content:flex-end;margin-bottom:16px}.empty{padding:10px 0;margin:0;color:var(--muted)}.report-counts{grid-template-columns:repeat(3,minmax(0,1fr));margin:0 0 14px}.report-counts .count{min-width:0;padding:14px}.report-counts .count strong{font-variant-numeric:tabular-nums;overflow-wrap:anywhere}.activity{display:grid;gap:8px;padding:14px;border-radius:8px;background:var(--panel2);margin:14px 0}.activity div{display:flex;align-items:baseline;justify-content:space-between;gap:12px}.activity small{max-width:70%}.report-rows{display:grid;gap:0;margin-top:12px}.report-row{display:flex;justify-content:space-between;align-items:center;gap:12px;border-top:1px solid var(--line);padding:10px 0;min-width:0}.report-row strong{font-size:13px;overflow-wrap:anywhere}.report-row small{text-align:right;flex:none}.report-note,.report-window{font-size:12px;margin:12px 0 0}.report-window{margin:0 0 10px}.report-panel[aria-busy=true]{cursor:progress}button:not(:disabled):hover{filter:brightness(.96)}#sign-in form input{width:100%;min-width:0}#retry-logout{margin-top:12px}#status{overflow-wrap:anywhere}
@media(max-width:760px){.team-layout{grid-template-columns:minmax(0,1fr)}.team-layout .panel{padding:16px}.report-counts{grid-template-columns:repeat(2,minmax(0,1fr))}.range button{min-height:44px;font-size:14px}.project-line{min-height:48px}.top .actions{justify-content:flex-start}.local-label{font-size:11px}.report-actions .primary{width:100%}.report-row small{flex:initial}.activity div{align-items:flex-start}}@media(max-width:350px){.local-label{display:none}.section-head{align-items:flex-start}.range{width:100%}.range button{flex:1}.report-counts .count{padding:10px}.report-counts .count strong{font-size:20px}}
'''

JS = '''
"use strict";
const $=s=>document.querySelector(s);
const make=(tag,cls,value)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(value!==undefined)e.textContent=String(value);return e};
let epoch=0,authBusy=false,blocked=false,mode="login",info=null,rows=[],maximum=0,selection=new Set(),days=7;
const status=t=>{$("#status").textContent=t};
const live=id=>id===epoch&&!document.hidden&&navigator.onLine&&!blocked;
const visible=()=>!document.hidden&&navigator.onLine;
const deny=e=>e.code===401||e.code===403;
async function call(path,opts={}){
 const r=await fetch("/api/team/"+path,{...opts,cache:"no-store",credentials:"same-origin"});
 let data;try{data=await r.json()}catch{throw Error("Local team service unavailable")}
 if(!r.ok){const e=Error("Team request unavailable");e.code=r.status;throw e}return data;
}
const post=(path,value,headers={})=>call(path,{method:"POST",headers:{...headers,...(value===undefined?{}:{"Content-Type":"application/json"})},...(value===undefined?{}:{body:JSON.stringify(value)})});
function modeSet(next){mode=next;$("#mode-login").setAttribute("aria-pressed",String(next==="login"));$("#mode-invite").setAttribute("aria-pressed",String(next==="activate"));$("#credential-label").textContent=next==="login"?"Access credential":"Invitation";$("#submit-login").textContent=next==="login"?"Sign in":"Activate invitation";$("#credential").value=""}
function blankReport(text="Select projects to view their report."){$("#report-content").replaceChildren(make("p","empty",text));$(".report-panel").removeAttribute("aria-busy")}
function clear(msg="",keepInput=false){
 epoch++;info=null;delete $(".local-label").dataset.connected;rows=[];selection.clear();maximum=0;$("#org-title").textContent="";$("#membership").textContent="";$("#selection-count").textContent="";$("#projects").replaceChildren();blankReport();$("#report").disabled=true;$("#workspace").hidden=true;$("#sign-in").hidden=false;if(!keepInput){$("#organization").value="";$("#credential").value=""}status(msg);
}
function setAuthBusy(v){authBusy=v;for(const e of $("#sign-in").querySelectorAll("input,button"))e.disabled=v}
function label(s){return ["viewer","reviewer","operator","admin"].includes(s)?s:"unknown"}
function selectionChanged(){
 epoch++;blankReport();const n=selection.size;$("#selection-count").textContent=n+" selected";$("#report").disabled=!n;
 for(const row of $("#projects").querySelectorAll("input"))row.disabled=!row.checked&&n>=maximum;
}
function inventory(data){
 if(!info||data.org_id!==info.org_id||!Array.isArray(data.projects)||!Number.isInteger(data.maximum_selection)||data.maximum_selection<1)throw Error("Team inventory unavailable");
 rows=data.projects;maximum=data.maximum_selection;selection.clear();$("#projects").replaceChildren();
 for(const p of rows){
  const item=make("label","project-line"),check=make("input");check.type="checkbox";check.setAttribute("aria-label","Select "+p.name);check.onchange=()=>{if(check.checked&&selection.size<maximum)selection.add(p.project_id);else{selection.delete(p.project_id);check.checked=false}selectionChanged()};
  const copy=make("span");copy.append(make("strong","",p.name),make("small","",p.status));item.append(check,copy,make("b","role-chip",label(p.role)));$("#projects").append(item)
 }
 if(!rows.length)$("#projects").append(make("p","empty","No current project grants."));
 $("#selection-count").textContent="0 selected";$("#report").disabled=true;blankReport();
}
async function refresh(){
 if(blocked||authBusy||!visible())return;
 const wasSignedIn=!!info;const id=++epoch;info=null;delete $(".local-label").dataset.connected;selection.clear();rows=[];maximum=0;$("#projects").replaceChildren();$("#selection-count").textContent="";blankReport("Refreshing projects…");$("#report").disabled=true;
 try{
  const s=await post("session",undefined,{"X-HQ-Team-UI":"1"});if(!live(id))return;
  const p=await call("projects");if(!live(id))return;
  info=s;inventory(p);$(".local-label").dataset.connected="true";$("#org-title").textContent=s.org_id;$("#membership").textContent="Organization role · "+label(s.org_role);$("#sign-in").hidden=true;$("#workspace").hidden=false;status("");
 }catch(e){if(live(id)){if(deny(e)&&!wasSignedIn&&$("#workspace").hidden)return;clear(deny(e)?"Session expired or revoked.":"Local team service unavailable.",!wasSignedIn)}}
}
$("#mode-login").onclick=()=>modeSet("login");$("#mode-invite").onclick=()=>modeSet("activate");
$("#login").addEventListener("submit",async e=>{
 e.preventDefault();if(authBusy||blocked||!visible())return;
 const org_id=$("#organization").value,credential=$("#credential").value,kind=mode;$("#credential").value="";setAuthBusy(true);let ok=false;const id=++epoch;status("");
 try{await post(kind,{org_id,credential});ok=true}
 catch(e){if(live(id))status(deny(e)?"Credential or invitation was not accepted.":e.code===429?"Too many requests. Try again shortly.":"Local team service unavailable.")}
 finally{setAuthBusy(false);if(ok&&visible()){ $("#organization").value="";await refresh() }}
});
function integer(v){return Number.isSafeInteger(v)&&v>=0?String(v):"—"}
function duration(v){if(typeof v!=="number"||!Number.isFinite(v)||v<0)return "—";return v<60?Math.round(v)+" s":v<3600?Math.round(v/60)+" min":(v/3600).toFixed(1)+" h"}
function renderReport(d,refs){
 const ids=refs.map(x=>x.project_id).sort((a,b)=>a-b);
 if(!info||d.org_id!==info.org_id||!Array.isArray(d.projects)||d.coverage?.browser_session_supported!==true||d.total?.project_count!==ids.length||JSON.stringify(d.selected_project_ids)!==JSON.stringify(ids)||d.projects.length!==ids.length||!d.projects.every((p,i)=>p.project.project_id===ids[i]&&refs.some(x=>x.project_id===p.project.project_id&&x.registration_digest===p.project.registration_digest)))throw Error("Team report scope changed");
 const root=$("#report-content"),t=d.total,c=t.counts,l=t.live,a=t.time;root.replaceChildren();const grid=make("div","counts report-counts");
 for(const [name,value] of [["Projects",t.project_count],["Missions",c.missions],["Mission tasks",c.mission_tasks],["Verified tasks",c.current_verified_tasks],["Managed attempts",l.active_managed_attempts],["Valid claims",l.valid_claims]]){const box=make("div","count");box.append(make("strong","",integer(value)),make("span","",name));grid.append(box)}
 const utc=v=>Number.isSafeInteger(v)&&v>=0&&v<=4102444800?new Date(v*1000).toISOString().slice(0,19).replace("T"," "):"—";root.append(grid,make("p","report-window",utc(d.window.start_utc)+" – "+utc(d.window.effective_end_utc)+" UTC"));const activity=make("div","activity");
 for(const [labelText,value] of [["Observed completed agent time",duration(a.completed_agent_seconds_reported_subset)],["Claims in selected period",integer(a.claims_in_window)],["Observed runtime starts",integer(a.observed_runtime_starts_in_window)],["Total tokens",t.usage.total_tokens===null?"Not aggregated":integer(t.usage.total_tokens)],["Billing","Not exposed"]]){const r=make("div");r.append(make("small","",labelText),make("strong","",value));activity.append(r)}
 root.append(activity);const list=make("div","report-rows");for(const p of d.projects){const r=make("div","report-row");r.append(make("strong","",p.project.name),make("small","",integer(p.counts.current_verified_tasks)+" verified / "+integer(p.counts.mission_tasks)+" tasks"));list.append(r)}root.append(list,make("p","report-note","Current counts are not period totals. Recorded attempts do not establish live workers."));
}
async function report(){
 if(!info||!selection.size||blocked||!visible())return;
 const id=++epoch,refs=rows.filter(p=>selection.has(p.project_id)).map(p=>({project_id:p.project_id,registration_digest:p.registration_digest}));
 const end_utc=Math.floor(Date.now()/1000),start_utc=end_utc-days*86400,csrf=info.csrf;
 blankReport("Loading report…");$(".report-panel").setAttribute("aria-busy","true");$("#report").disabled=true;status("");
 try{const d=await post("report",{project_refs:refs,start_utc,end_utc},{"X-HQ-CSRF":csrf});if(live(id))renderReport(d,refs)}
 catch(e){if(live(id)){if(e.code===401)clear("Session expired or revoked.");else if(e.code===403){await refresh();if(info)status("Project access changed. Select projects again.")}else blankReport("Report unavailable. Refresh and retry.")}}
 finally{if(live(id)){$(".report-panel").removeAttribute("aria-busy");$("#report").disabled=!selection.size}}
}
for(const b of $(".range").querySelectorAll("button"))b.onclick=()=>{if(!info)return;days=Number(b.dataset.days);for(const x of $(".range").querySelectorAll("button"))x.setAttribute("aria-pressed",String(x===b));selectionChanged()};
async function logout(){
 if(authBusy)return;blocked=true;setAuthBusy(true);clear("Signing out…");$("#retry-logout").hidden=true;
 try{const s=await post("session",undefined,{"X-HQ-Team-UI":"1"});await post("logout",undefined,{"X-HQ-CSRF":s.csrf});clear("Signed out.");blocked=false}
 catch(e){if(e.code===401){clear("Session ended.");blocked=false}else{clear("Sign-out not confirmed. Retry when connected.");$("#retry-logout").hidden=false}}
 finally{setAuthBusy(false);if(blocked){for(const e of $("#sign-in").querySelectorAll("form input,form button,.mode-switch button"))e.disabled=true}}
}
$("#refresh").onclick=refresh;$("#logout").onclick=logout;$("#retry-logout").onclick=logout;$("#report").onclick=report;
addEventListener("offline",()=>clear("Offline. Team details cleared."));addEventListener("online",refresh);
addEventListener("pagehide",()=>clear());addEventListener("pageshow",refresh);
document.addEventListener("visibilitychange",()=>{if(document.hidden)clear();else refresh()});
'''

ASSETS = {
    '/api/team/ui': ('text/html; charset=utf-8', HTML),
    '/api/team/ui.css': ('text/css; charset=utf-8', CSS),
    '/api/team/ui.js': ('application/javascript; charset=utf-8', JS),
}
