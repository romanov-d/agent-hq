"""Static owner-only metadata and explicitly enabled private draft UI; no user HTML."""
HTML = '''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Agent HQ · Private</title><link rel="stylesheet" href="/api/private/ui.css"><script defer src="/api/private/ui.js"></script></head><body><main><header><span class="brand">Agent HQ <small>Private</small></span><span class="muted">TLS · local only</span></header><section id="sign-in" class="panel"><h1>Private workspace</h1><p>Use your one-time owner credential. No model connection or remote execution is enabled here.</p><form id="login"><label for="credential">One-time credential</label><input id="credential" type="password" autocomplete="off" required maxlength="128" autocapitalize="none" spellcheck="false"><button type="submit">Sign in</button></form><button id="retry-logout" hidden>Retry sign out</button></section><section id="workspace" hidden><div class="top"><div><h1>Authorized projects</h1><p>Read-only operational counts. Counts and recent recorded job states; no task text, paths, prompts or secret values.</p></div><div class="actions"><button id="refresh">Refresh</button><button id="logout">Sign out</button></div></div><div id="projects" class="stack" aria-live="polite"></div></section><section id="chat" hidden><div class="top chat-top"><div><button id="chat-back" type="button" class="chat-back">Back to projects</button><h1 tabindex="-1">Private chat</h1><p id="chat-project"></p></div><div class="actions"><button id="chat-refresh" type="button">Refresh chat</button><button id="chat-logout" type="button">Sign out</button></div></div><p class="chat-offline">No model connected. Messages stay on this device.</p><div class="chat-grid"><section class="panel chat-conversations"><div class="chat-list-head"><h2>Conversations</h2><button id="chat-new" type="button">New conversation</button></div><div id="chat-list" class="stack"></div></section><section id="chat-thread" class="panel chat-thread"></section></div></section><p id="status" role="status" aria-live="polite"></p></main></body></html>'''
CSS = '''*{box-sizing:border-box}html{color-scheme:dark;--bg:#18191b;--panel:#202124;--panel2:#282a2d;--ink:#eeedef;--muted:#a1a1a6;--accent:#aab8f8;--line:#343539}@media(prefers-color-scheme:light){html{color-scheme:light;--bg:#faf9f7;--panel:#fff;--panel2:#eeede9;--ink:#292929;--muted:#62646a;--accent:#3e56a9;--line:#dcdcd7}}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.5 system-ui,sans-serif}main{max-width:950px;margin:auto;padding:22px 18px 48px}header,.top,.actions{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}header{border-bottom:1px solid var(--line);padding-bottom:18px;margin-bottom:24px}.brand{font-size:20px;font-weight:650}small,.muted,p,label{color:var(--muted)}small{font-size:12px}h1{font-size:24px;margin:0 0 6px;line-height:1.2}p{margin:0 0 16px}.panel,.project{background:var(--panel);padding:24px;border-radius:9px}#sign-in{max-width:440px;margin:40px auto}form{display:grid;gap:8px}input,button{font:inherit;color:var(--ink);background:var(--panel2);border:1px solid var(--line);border-radius:7px;min-height:36px;padding:8px 12px}form button{margin-top:8px;background:var(--accent);color:var(--bg);font-weight:650;border:0}button{cursor:pointer}button:disabled{opacity:.5;cursor:not-allowed}:focus-visible{outline:2px solid var(--accent);outline-offset:3px}.stack{display:grid;gap:12px;margin:20px 0}.project h2{margin:0;font:650 16px/1.3 system-ui}.counts{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;margin-top:12px}.count{background:var(--panel2);border-radius:6px;padding:12px;min-width:0}.count strong{font:650 23px/1.3 system-ui;display:block}.count span{font-size:12px;color:var(--muted)}.job-button{margin-top:12px}.job-panel{margin-top:12px;background:var(--panel2);padding:12px;border-radius:6px}.job-panel p{margin:6px 0}#status{margin-top:15px;min-height:1.4em}@media(max-width:600px){main{padding:16px 12px}.panel,.project{padding:16px}.counts{grid-template-columns:repeat(2,minmax(0,1fr))}button,input{min-height:44px;font-size:16px}}[hidden]{display:none!important}
#chat .chat-top{align-items:flex-end}.chat-top h1{margin-top:12px}.chat-top p{margin:0}.chat-back{min-height:34px;background:none;border:0;text-align:left;padding-left:0}.chat-offline{font-size:13px;border-radius:7px;background:var(--panel2);padding:10px 12px}.chat-grid{display:grid;grid-template-columns:minmax(0,250px) minmax(0,1fr);gap:12px;align-items:start}.chat-grid .panel{min-width:0;padding:16px}.chat-grid h2{font-size:16px;line-height:1.3;margin:0;overflow-wrap:anywhere}.chat-list-head,.chat-thread-head,.chat-turn-meta{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap}.chat-list-head button{font-size:12px}.chat-conversations .stack{margin:12px 0 0;gap:4px}.chat-row{width:100%;text-align:left;background:none;border:0;min-width:0}.chat-row strong,.chat-row small{display:block;overflow-wrap:anywhere}.chat-row[aria-pressed=true],.chat-row:hover{background:var(--panel2)}.chat-chip{background:var(--panel2);border-radius:5px;padding:4px 7px}.chat-feed{display:grid;gap:8px;margin:18px 0;max-height:480px;overflow:auto;overscroll-behavior:contain}.chat-turn{padding:12px;background:var(--panel2);border-radius:7px;min-width:0}.chat-turn-meta{margin-bottom:6px}.chat-message{white-space:pre-wrap;overflow-wrap:anywhere;margin:0 0 4px;color:var(--ink)}.chat-cancel{margin-top:8px;background:var(--panel);font-size:12px}.chat-grid input,.chat-grid select,.chat-grid textarea{width:100%;min-width:0;max-width:100%;font:inherit;color:var(--ink);background:var(--panel2);border:1px solid var(--line);border-radius:7px;padding:8px 10px}.chat-grid textarea{resize:vertical;min-height:88px}.chat-form{margin-top:16px}.chat-form button{justify-self:end;min-height:38px}.chat-grid .muted{margin:5px 0}.chat-open{margin-left:8px;margin-top:12px}#chat[aria-busy=true]{cursor:progress}@media(max-width:600px){.chat-grid{grid-template-columns:minmax(0,1fr)}.chat-row,.chat-form button,.chat-cancel,.chat-list-head button,.chat-back{min-height:44px}.chat-list-head button{font-size:14px}.chat-grid input,.chat-grid select,.chat-grid textarea{font-size:16px}.chat-form button{justify-self:stretch}.chat-feed{max-height:320px}}
'''
JS = '''
"use strict";
const $=s=>document.querySelector(s);
let epoch=0,jobEpoch=0,sessionBlocked=false,authBusy=false;
const status=t=>{$("#status").textContent=t};
async function call(path,opts={}){
 const r=await fetch("/api/private/"+path,{...opts,cache:"no-store",credentials:"same-origin"});
 let data;try{data=await r.json()}catch{throw Error("Service response unavailable")}
 if(!r.ok){const e=Error(data.error||"Request denied");e.code=r.status;throw e}
 return data;
}
function clear(msg=""){
 epoch++;jobEpoch++;
 chatClear(); $("#workspace").hidden=true;$("#projects").replaceChildren();
 $("#credential").value="";$("#sign-in").hidden=false;status(msg);
}
function live(id){return id===epoch&&!document.hidden&&navigator.onLine&&!sessionBlocked}
function sum(box){return Object.values(box||{}).reduce((a,b)=>a+(Number.isInteger(b)&&b>=0?b:0),0)}
async function jobs(project,card,button){
 const id=epoch,seq=++jobEpoch;
 for(const panel of document.querySelectorAll(".job-panel"))panel.remove();
 for(const b of document.querySelectorAll(".job-button"))b.disabled=false;
 const panel=document.createElement("div");panel.className="job-panel";panel.textContent="Loading recorded jobs…";
 card.append(panel);button.disabled=true;
 try{
   const d=await call("projects/"+project+"/jobs");
   if(!live(id)||seq!==jobEpoch||!panel.isConnected)return;
   if(d.project_id!==project)throw Error("Project response mismatch");
   panel.replaceChildren();
   for(const j of d.jobs){const row=document.createElement("p");row.textContent="Job #"+j.id+" · "+j.state+(j.cancel_requested?" · cancel requested":"");panel.append(row)}
   if(!d.jobs.length)panel.textContent="No recorded jobs.";
   else if(d.more){const info=document.createElement("small");info.textContent="Latest 25 jobs only.";panel.append(info)}
 }catch(e){
   if(live(id)&&seq===jobEpoch){if(e.code===401||e.code===403||e.code===404)clear("Session or project access changed. Refresh to continue.");else panel.textContent="Job ledger unavailable."}
 }finally{if(button.isConnected)button.disabled=false}
}
function render(rows,chatProjects=[]){
 $("#projects").replaceChildren();
 for(const p of rows){
  const a=document.createElement("article");a.className="project";
  const title=document.createElement("h2");title.textContent="Project #"+p.project_id;
  const state=document.createElement("small");state.textContent="State: "+(p.project_status||"unknown");a.append(title,state);
  const g=document.createElement("div");g.className="counts";
  for(const [label,value] of [["Tasks",sum(p.tasks)],["Missions",p.missions],["Mission tasks",sum(p.mission_tasks)],["Attempts",sum(p.attempts)],["Recorded running",p.attempts.running||0],["Recorded verified",p.mission_tasks.verified||0]]){
   const box=document.createElement("div");box.className="count";
   const n=document.createElement("strong");n.textContent=String(value);const l=document.createElement("span");l.textContent=label;box.append(n,l);g.append(box)
  }
  const button=document.createElement("button");button.className="job-button";button.textContent="Show jobs";
  button.onclick=()=>jobs(p.project_id,a,button);a.append(g,button);if(chatProjects.includes(p.project_id))a.append(control("Private chat",()=>openChat(p.project_id),"chat-open"));$("#projects").append(a)
 }
 status(rows.length?"Counts retrieved for "+rows.length+" authorized project(s). Recorded states do not prove a live worker.":"No current project grants. Review the owner policy.")
}
async function refresh(){
 if(sessionBlocked||authBusy||document.hidden||!navigator.onLine)return;
 const id=++epoch;jobEpoch++;
 try{const data=await call("projects");if(!live(id))return;
   $("#sign-in").hidden=true;$("#workspace").hidden=false;render(data.projects,data.chat_projects||[]);
 }catch(e){
   if(live(id)){
    // The initial unauthenticated metadata probe may finish while the owner
    // is typing the one-time token. Never erase that input on this sign-in screen.
    if(!$("#sign-in").hidden&&$("#workspace").hidden&&!chat&&(e.code===401||e.code===403))return;
    clear(e.code===401||e.code===403?"Session expired or revoked.":e.message)
   }
 }
}
$("#login").addEventListener("submit",async e=>{
 e.preventDefault();if(authBusy)return;
 const credential=$("#credential").value;$("#credential").value="";
 authBusy=true;sessionBlocked=false;let logged=false;const id=++epoch,btn=e.target.querySelector("button");btn.disabled=true;
 try{await call("login",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({credential})});
   logged=true;$("#retry-logout").hidden=true;
 }catch(e){if(id===epoch)clear(e.message)}
 finally{authBusy=false;btn.disabled=false;if(logged)await refresh()}
});
async function logout(){
 if(authBusy)return;
 sessionBlocked=true;authBusy=true;clear("Signing out…");$("#retry-logout").hidden=true;
 try{
   const x=await call("session",{method:"POST",headers:{"X-HQ-UI":"1"}});
   await call("logout",{method:"POST",headers:{"X-HQ-CSRF":x.csrf}});
   clear("Signed out.")
 }catch(e){
   if(e.code===401)clear("Session ended.");
   else{clear("Sign-out not confirmed. Retry when connected.");$("#retry-logout").hidden=false}
 }finally{authBusy=false}
}
$("#refresh").onclick=refresh;$("#logout").onclick=logout;$("#retry-logout").onclick=logout;
addEventListener("offline",()=>clear("Offline. Private details cleared."));
addEventListener("online",refresh);
addEventListener("pagehide",()=>clear());
addEventListener("pageshow",refresh);
document.addEventListener("visibilitychange",()=>{if(document.hidden)clear();else refresh()});
/* Private chat is an optional UI-only view on the scoped owner TLS API.
   Model execution is disabled. Neither credentials nor drafts enter browser storage. */
let chat=null;
const PROVIDERS={"codex":"Codex","claude-code":"Claude Code","opencode":"OpenCode","copilot":"Copilot","acp":"ACP","fixture":"Local test checksum"};
const providerLabel=p=>PROVIDERS[p]||"Unavailable provider";
const el=(tag,cls,text)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(text!==undefined)e.textContent=String(text);return e};
function control(label,on,cls=""){const b=el("button",cls,label);b.type="button";b.onclick=on;return b}
function chatClear(){
 chat=null;$("#chat").hidden=true;$("#chat-list").replaceChildren();$("#chat-thread").replaceChildren();$("#chat-project").textContent="";
}
function chatLive(c){return chat===c&&live(c.epoch)}
async function chatCall(c,action,args={}){
 const data=await call("chat",{method:"POST",headers:{"X-HQ-UI":"1","X-HQ-CSRF":c.csrf,"Content-Type":"application/json"},
   body:JSON.stringify({action,project_id:c.pid,...(action==="scope"?{}:{project_token:c.token}),...args})});
 if(!chatLive(c))throw Error("Inactive chat");
 if(data.project_id!==c.pid||typeof data.project_token!=="string"||!/^[a-f0-9]{32}$/.test(data.project_token)||
    (c.token&&c.token!==data.project_token)||data.live_model_execution_enabled!==false||data.network_execution_enabled!==false){
   const e=Error("Chat scope changed");e.code=404;throw e;
 }
 c.token=data.project_token;return data.result;
}
function chatFailure(c,e){
 if(!chatLive(c))return;
 if([401,403,404].includes(e.code)){clear("Session, project or chat access changed. Reopen to continue.");return}
 if(e.code===409)status("Conversation changed. Refresh and retry.");
 else if(e.code===400)status("Draft rejected. Check size, pending state and credential-like text.");
 else status("Private chat unavailable. Check the local chat configuration.");
}
async function chatWork(c,action){
 if(!chatLive(c)||c.busy)return;c.busy=true;$("#chat").setAttribute("aria-busy","true");status("");
 try{await action()}catch(e){chatFailure(c,e)}finally{c.busy=false;if(chatLive(c))$("#chat").setAttribute("aria-busy","false")}
}
function chatRenderList(c){
 const list=$("#chat-list");list.replaceChildren();
 for(const x of c.rows){
  const b=control("",()=>chatWork(c,()=>chatOpen(c,x.id)),"chat-row");b.append(el("strong","",x.title),el("small","",providerLabel(x.provider)));
  b.setAttribute("aria-pressed",String(c.current?.id===x.id));list.append(b)
 }
 if(!c.rows.length)list.append(el("p","muted","No conversations yet."));
}
async function chatList(c){
 const out=await chatCall(c,c.token?"list":"scope");c.rows=out.conversations;c.providers=out.providers;chatRenderList(c);
}
function chatNew(c){
 if(!chatLive(c)||c.busy)return;c.current=null;chatRenderList(c);
 const pane=$("#chat-thread");pane.replaceChildren(el("h2","","New conversation"));
 const form=el("form","chat-form"),title=el("input"),provider=el("select");
 title.id="chat-title";title.maxLength=120;title.placeholder="Conversation";title.autocomplete="off";title.spellcheck=false;
 const tl=el("label","","Title");tl.htmlFor=title.id;
 provider.id="chat-provider";for(const p of c.providers){const o=el("option","",providerLabel(p.provider)+" · not connected");o.value=p.provider;provider.append(o)}
 const pl=el("label","","Provider label");pl.htmlFor=provider.id;
 const submit=el("button","","Create conversation");submit.type="submit";
 form.append(tl,title,pl,provider,el("small","","Local metadata only. No account connection is performed."),submit);
 form.onsubmit=e=>{e.preventDefault();void chatWork(c,async()=>{
  submit.disabled=true;
  try{const x=await chatCall(c,"new",{title:title.value.trim()||"Conversation",provider:provider.value,allow_record:true});
   await chatList(c);await chatOpen(c,x.id);$("#chat-thread h2")?.focus();
  }finally{if(submit.isConnected)submit.disabled=false}
 })};
 pane.append(form);title.focus();
}
const TURN_LABELS={draft:"Draft · not sent",cancelled:"Cancelled",unavailable:"Adapter unavailable",running:"Local recorded run",completed:"Local test completed",failed:"Local test failed"};
function chatRenderThread(c,unsaved=""){
 const x=c.current,pane=$("#chat-thread");pane.replaceChildren();
 if(!x){pane.append(el("h2","","Select a conversation"),el("p","muted","Or create a private local draft."));return}
 const heading=el("h2","",x.title);heading.tabIndex=-1;
 const top=el("div","chat-thread-head");top.append(heading,el("small","chat-chip",providerLabel(x.provider)+" · "+(x.provider==="fixture"?"test only":"not connected")));pane.append(top);
 const feed=el("div","chat-feed");
 if(!x.turns.length)feed.append(el("p","muted","No saved messages."));
 for(const t of x.turns){
  const item=el("article","chat-turn"),meta=el("div","chat-turn-meta");
  meta.append(el("strong","","You"),el("small","",TURN_LABELS[t.state]||"Unknown state"));item.append(meta,el("p","chat-message",typeof t.message==="string"?t.message:"Message unavailable"));
  if(t.result?.kind==="local_fixture_checksum"&&t.result.model_response===false){
   item.append(el("small","","Local checksum of "+t.result.input_bytes+" bytes. Not an assistant answer."));
  }
  if(t.state==="unavailable")item.append(el("small","","No model was called."));
  if(["draft","running"].includes(t.state)){
   const cancel=control(t.state==="draft"?"Cancel draft":"Cancel local record",()=>chatWork(c,async()=>{
    cancel.disabled=true;
    try{await chatCall(c,"cancel",{conversation_id:x.id,turn_id:t.id,expected_revision:x.revision,allow_cancel:true});
      await chatList(c);await chatOpen(c,x.id,$("#chat-message")?.value||"");status("Cancelled locally.");$("#chat-message")?.focus();
    }finally{if(cancel.isConnected)cancel.disabled=false}
   }),"chat-cancel");item.append(cancel)
  }
  feed.append(item)
 }
 pane.append(feed);
 const form=el("form","chat-form"),label=el("label","","Message draft"),message=el("textarea");
 message.id="chat-message";message.rows=4;message.maxLength=8192;message.placeholder="Write a local draft";message.autocomplete="off";message.spellcheck=false;message.value=unsaved;label.htmlFor=message.id;
 const pending=x.turns.some(t=>["draft","running"].includes(t.state)),save=el("button","","Save draft");save.type="submit";save.disabled=pending;message.disabled=pending;
 form.append(label,message,el("small","",pending?"Cancel the pending draft before recording another.":"Saved locally as plaintext. Do not enter passwords or keys."),save);
 form.onsubmit=e=>{e.preventDefault();void chatWork(c,async()=>{
  save.disabled=true;
  try{await chatCall(c,"send",{conversation_id:x.id,message:message.value,expected_revision:x.revision,allow_record:true});
    await chatList(c);await chatOpen(c,x.id);status("Draft saved locally. Nothing sent.");$("#chat-thread h2")?.focus();
  }finally{if(save.isConnected)save.disabled=pending}
 })};
 pane.append(form);
}
async function chatOpen(c,id,unsaved=""){
 const x=await chatCall(c,"show",{conversation_id:id,include_messages:true});
 if(x.id!==id||x.messages_included!==true||x.live_model_execution_enabled!==false){const e=Error("Chat scope changed");e.code=404;throw e}
 c.current=x;chatRenderList(c);chatRenderThread(c,unsaved);
}
async function chatRefresh(c){
 await chatWork(c,async()=>{
  const text=$("#chat-message")?.value||"";const id=c.current?.id;await chatList(c);
  if(id)await chatOpen(c,id,text);
  status("Private chat refreshed.")
 })
}
async function chatPoll(c){
 if(!chatLive(c)||c.busy)return;
 const revision=c.current?.revision;
 try{
  const out=await chatCall(c,"list");
  if(!chatLive(c)||c.busy)return;
  if(c.current&&revision===c.current.revision&&out.conversations.find(x=>x.id===c.current.id)?.revision!==revision){
    status("Conversation changed elsewhere. Refresh to continue.");
  }
 }catch(e){chatFailure(c,e)}
}
function openChat(pid){
 if(sessionBlocked||authBusy||document.hidden||!navigator.onLine)return;
 const c={pid,epoch:++epoch,csrf:"",token:"",rows:[],providers:[],current:null,busy:false};jobEpoch++;chat=c;
 $("#workspace").hidden=true;$("#chat").hidden=false;$("#chat-project").textContent="Project #"+pid+" · Local only";
 $("#chat-list").replaceChildren();$("#chat-thread").replaceChildren(el("p","muted","Opening private chat…"));
 void chatWork(c,async()=>{
  const x=await call("session",{method:"POST",headers:{"X-HQ-UI":"1"}});
  if(!chatLive(c))return;c.csrf=x.csrf;
  await chatList(c);chatRenderThread(c);$("#chat h1").focus()
 })
}
$("#chat-back").onclick=()=>{chatClear();void refresh()};
$("#chat-refresh").onclick=()=>{if(chat)void chatRefresh(chat)};
$("#chat-new").onclick=()=>{if(chat?.token)chatNew(chat)};
$("#chat-logout").onclick=()=>void logout();

setInterval(()=>{if(chat)void chatPoll(chat);else if(!$("#workspace").hidden)refresh()},30000);refresh();
'''
ASSETS = {'/api/private/ui':('text/html; charset=utf-8',HTML),
          '/api/private/ui.css':('text/css; charset=utf-8',CSS),
          '/api/private/ui.js':('text/javascript; charset=utf-8',JS)}
