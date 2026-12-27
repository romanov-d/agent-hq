/* Explicit project-scoped local collaboration. Provider network reads are CLI-only. */
let collabChoice={token:"",tab:"reviews",attempt:0,scope:""};
let collabRequest=0, collabScopeGeneration=-1;
const collabDrafts=new Map();
let collabDocResult=null;
function collabDraftKey(form){return [collabChoice.scope,collabChoice.tab,collabChoice.attempt,form.id||form.dataset.importId||"",form.dataset.decisionRole||""].join("/")}
function restoreCollabDraft(form){
  const key=collabDraftKey(form), values=collabDrafts.get(key)||{};
  for(const field of form.elements)if(field.name&&field.type!=="checkbox"&&Object.hasOwn(values,field.name))field.value=values[field.name];
  const remember=()=>{const v={};for(const field of form.elements)if(field.name&&field.type!=="checkbox"&&field.type!=="submit")v[field.name]=field.value;collabDrafts.set(key,v);if(collabDrafts.size>40)collabDrafts.delete(collabDrafts.keys().next().value)};
  form.addEventListener("input",remember);form.addEventListener("change",remember);
  return key;
}
const collabGateLabel=state=>({accepted:"Accepted locally",changes:"Changes requested",unknown:"Awaiting decision"})[state]||"Unknown";
const collabStatusLabel=state=>({verified:"Verified",failed:"Failed",review:"In review",pass:"Passed",fail:"Failed",incomplete:"Incomplete"})[state]||state||"Unknown";
function collabBadge(state,label=collabStatusLabel(state)){
  const tone=state==="pass"||state==="verified"||state==="accepted"?"good":state==="fail"||state==="failed"?"bad":state==="changes"||state==="incomplete"?"warn":"neutral";
  return '<span class="review-badge '+tone+'">'+sysI(tone==="good"?"check":tone==="bad"||tone==="warn"?"warning":"clock",13)+esc(label)+'</span>';
}
function collabRevision(sha){
  const value=typeof sha==="string"?sha:"";
  return '<code class="collab-digest" title="'+esc(value)+'">'+esc(value||"No checkpoint")+'</code>';
}
function collabEmpty(title,detail){return '<div class="review-empty">'+sysI('list-checks',21)+'<div><strong>'+esc(title)+'</strong>'+(detail?'<p>'+esc(detail)+'</p>':'')+'</div></div>'}
function Collaboration() {
  const selected=pickerPrefs(), projects=S.projects||[];
  const generation=typeof pickerSelection==='number'?pickerSelection:0;
  if(collabScopeGeneration!==generation){collabScopeGeneration=generation;collabRequest++;collabChoice.token='';collabChoice.attempt=0;collabChoice.scope='';collabDocResult=null;}
  const valid=projects.find(p=>p.scope_token===(selected.activeToken||collabChoice.token));
  const locked=!!selected.activeToken||!!selected.lost;
  const scope=valid?.scope_token&&!selected.lost?valid.scope_token:"";
  if(scope!==collabChoice.scope){collabChoice.attempt=0;collabChoice.scope=scope;}
  const tabs=[["reviews","Review queue","list-checks"],["providers","Provider records","git-branch"],["docs","AutoWiki & drift","books"]];
  queueMicrotask(collabRefresh);
  return '<section class="sys-page collab-workbench">'+sysHead('Project / Review','Review & Docs','')+
    '<div class="collab-sheet"><div class="collab-toolbar"><label class="collab-select"><span class="review-caption">Repository scope</span><select id="collab-project" aria-label="Project" data-hq-picker data-hq-search '+(locked?'disabled':'')+'><option value="">Select a project</option>'+
    projects.map(p=>'<option value="'+esc(p.scope_token)+'" '+(scope===p.scope_token?'selected':'')+'>'+esc(p.name)+'</option>').join('')+'</select></label>'+(locked?'<span class="review-caption">'+sysI('folder',15)+' Active project</span>':'')+'</div>'+
    '<div class="collab-tabs" role="group" aria-label="Collaboration views">'+tabs.map(([id,label,glyph])=>'<button type="button" class="'+(collabChoice.tab===id?'on':'')+'" data-collab-tab="'+id+'" aria-pressed="'+(collabChoice.tab===id)+'">'+sysI(glyph,16)+label+'</button>').join('')+'</div><div id="collab-content" aria-live="polite"><p class="review-muted">Loading selected scope…</p></div></div></section>';
}
const collabSend=async (action,info)=>{
  const token=document.getElementById("collab-project")?.value;
  const project=(S.projects||[]).find(p=>p.scope_token===token);
  if(!project)throw Error("Select the project first");
  const res=await fetch("/api/action",{method:"POST",headers:{"Content-Type":"application/json","X-AgentHQ":"1"},
    body:JSON.stringify({action,project_id:project.id,project_token:token,...info})});
  const data=await res.json();if(!res.ok||data.error)throw Error(data.error||"Request rejected");
  return data;
};
async function collabRefresh(focusAttempt=0) {
  const box=document.getElementById("collab-content"), select=document.getElementById("collab-project"), seq=++collabRequest;
  if(!box||!select)return;
  select.onchange=()=>{collabChoice.token=select.value;collabChoice.scope=select.value;collabChoice.attempt=0;render();if(window.HQPicker?.focus)window.HQPicker.focus("collab-project");else document.getElementById("collab-project")?.focus()};
  document.querySelectorAll("[data-collab-tab]").forEach(b=>b.onclick=()=>{collabChoice.tab=b.dataset.collabTab;render();document.querySelector('[data-collab-tab="'+collabChoice.tab+'"]')?.focus()});
  if(pickerPrefs().lost){collabChoice.token="";collabChoice.attempt=0;box.innerHTML=collabEmpty("Repository changed","Select a current repository from Projects or Tasks.");return}
  if(!select.value){box.innerHTML=collabEmpty("Select a repository","Choose a project to inspect its local records.");return}
  try {
    let data;
    if(collabChoice.tab==="reviews"&&collabChoice.attempt){await collabInspect(collabChoice.attempt);return}
    if(collabChoice.tab==="reviews")data=await collabSend("collab_queue",{});
    if(collabChoice.tab==="providers")data=await collabSend("collab_providers",{});
    if(seq!==collabRequest||!box.isConnected)return;
    if(collabChoice.tab==="reviews"){
      const items=data.items||[];
      box.innerHTML='<div class="review-heading"><div><h2>Review queue</h2><p>Current checkpoints · no merge.</p></div><span class="review-caption">'+items.length+' checkpoint'+(items.length===1?'':'s')+'</span></div>'+
        (items.length?'<div class="review-list">'+items.map(r=>'<article class="review-queue-row"><button class="review-open" type="button" data-collab-attempt="'+Number(r.attempt)+'"><div class="review-row-icon">'+sysI('git-branch',19)+'</div><div><strong>'+esc(r.title)+'</strong><span>Attempt #'+esc(r.attempt)+' · '+esc(r.owner||'Owner not recorded')+'</span>'+collabRevision(r.head)+'</div><div class="review-states">'+collabBadge(r.status==="verified"?"recorded":r.status,r.status==="verified"?"Recorded verified":collabStatusLabel(r.status))+collabBadge(r.acceptance,collabGateLabel(r.acceptance))+'</div>'+sysI('arrow-right',16)+'</button><a class="review-tertiary" href="/review/'+Number(r.attempt)+'" target="_blank" rel="noopener" aria-label="Open exact review packet for attempt '+Number(r.attempt)+'">Packet '+sysI('arrow-right',14)+'</a></article>').join("")+'</div>':collabEmpty("No current review checkpoints","A checkpoint appears here after an attempt reaches review, failure or verification."));
      box.querySelectorAll("[data-collab-attempt]").forEach(btn=>btn.onclick=()=>{collabChoice.attempt=Number(btn.dataset.collabAttempt);collabInspect(collabChoice.attempt,true)});
      if(Number.isSafeInteger(focusAttempt)&&focusAttempt>0)box.querySelector('[data-collab-attempt="'+focusAttempt+'"]')?.focus({preventScroll:true});
    } else if(collabChoice.tab==="providers")collabProvider(box,data);
    else collabDocs(box);
  }catch(e){if(box.isConnected&&seq===collabRequest)box.innerHTML='<div class="review-alert" role="alert">'+esc(e.message)+'</div>'}
}
function collabConfirm(form,label,handler) {
  const draftKey=restoreCollabDraft(form);
  form.onsubmit=async e=>{
    e.preventDefault();const button=form.querySelector('button[type="submit"]'), output=form.querySelector("[data-collab-feedback]");
    if(!form.elements.approved.checked){output.textContent="Confirm the reviewed local operation first.";return}
    button.disabled=true;output.textContent="Working…";
    try {await handler(new FormData(form));collabDrafts.delete(draftKey);}
    catch(err){output.textContent=err.message;}
    finally{button.disabled=false;}
  };
}
function collabApproval(label){return '<label class="review-confirm"><input type="checkbox" name="approved"><span>'+esc(label)+'</span></label>'}
function collabSubmit(label){return '<div class="review-form-actions"><button class="btn primary" type="submit">'+esc(label)+'</button><div role="status" data-collab-feedback></div></div>'}
function collabDecisionLine(title,item,placeholder){
  return '<div class="review-decision-line"><div><strong>'+esc(title)+'</strong><p>'+esc(item?item.actor:placeholder)+'</p></div><span class="review-badge '+(item?.decision==="changes"?"warn":"neutral")+'">'+esc(item?(item.decision==="changes"?"Changes requested":"Acceptance recorded"):"Not recorded")+'</span>'+(item?'<p class="review-comment">'+esc(item.comment)+'</p>':'')+'</div>';
}
async function collabInspect(attempt,focus=false) {
  const box=document.getElementById("collab-content"), seq=++collabRequest;
  try {
    const row=await collabSend("collab_review",{attempt});
    if(seq!==collabRequest||!box.isConnected)return;
    const recommendation=row.decisions.find(x=>x.role==="reviewer"), human=row.decisions.find(x=>x.role==="human");
    const role=recommendation?"human":"reviewer";
    box.innerHTML='<div class="review-inspector"><div class="review-inspector-title"><button class="review-tertiary" type="button" id="collab-back"><span aria-hidden="true">←</span> Back to queue</button><span class="review-caption">Attempt #'+Number(attempt)+'</span></div>'+
      '<div class="review-heading"><div><h2>'+esc(row.title)+'</h2><p>'+esc(row.owner||'Owner not recorded')+' · Task #'+esc(row.task)+'</p></div>'+collabBadge(row.acceptance,collabGateLabel(row.acceptance))+'</div>'+
      '<div class="review-revision"><div><span class="review-caption">Exact checkpoint</span>'+collabRevision(row.head)+'</div><a class="btn" href="/review/'+Number(attempt)+'" target="_blank" rel="noopener">Exact review packet '+sysI('arrow-right',15)+'</a></div>'+
      '<div class="review-evidence"><div class="review-heading"><h3>Automated evidence</h3>'+collabBadge(row.packet_verdict)+'</div>'+(row.reasons.length?'<ul>'+row.reasons.map(x=>'<li>'+esc(x)+'</li>').join('')+'</ul>':'<p class="review-muted">No gate blocker recorded.</p>')+'</div>'+
      '<section class="review-decisions"><div class="review-heading"><h3>Independent decisions</h3></div>'+collabDecisionLine("Reviewer recommendation",recommendation,"No recommendation recorded")+collabDecisionLine("Human gate",human,"Awaiting separate approval")+'<p class="review-muted">'+esc(row.identity)+'. No merge.</p></section>'+
      (!human?'<form class="collab-form review-operation" id="collab-decision" data-decision-role="'+role+'"><h3>'+esc(role==="human"?"Record human decision":"Record separate reviewer recommendation")+'</h3><div class="review-form-grid"><label>Actor label<input name="actor" required maxlength="128" placeholder="Operator or reviewer label"></label><label>Decision<select name="decision" data-hq-picker><option value="changes">Request changes</option><option value="accept">'+(role==="human"?"Accept locally":"Recommend acceptance")+'</option></select></label><label class="review-span">Reason<textarea name="comment" required maxlength="2048"></textarea></label></div>'+collabApproval("I reviewed this exact packet and confirm the local decision")+collabSubmit("Record decision")+'</form>':
      human.decision==="changes"?'<form class="collab-form review-operation" id="collab-repair"><h3>Repair requested</h3>'+collabApproval("Queue a retry from the preserved checkpoint")+collabSubmit("Queue repair")+'</form>':row.acceptance==="accepted"?'<p class="review-notice">'+collabBadge("accepted","Accepted locally")+' No merge performed.</p>':'<p class="review-notice">Accepted; current proof missing. No merge performed.</p>')+'</div>';
    document.getElementById("collab-back").onclick=()=>{collabChoice.attempt=0;collabRefresh(attempt)};
    if(focus)document.getElementById("collab-back")?.focus({preventScroll:true});
    const form=document.getElementById("collab-decision");
    if(form)collabConfirm(form,"decision",async data=>{
      await collabSend("collab_decide",{attempt,role,actor:String(data.get("actor")),decision:String(data.get("decision")),
         comment:String(data.get("comment")),packet_sha:row.packet_sha256,state_digest:row.state_digest,approved:true});collabDrafts.delete(collabDraftKey(form));await collabInspect(attempt);
    });
    const repair=document.getElementById("collab-repair");
    if(repair)collabConfirm(repair,"repair",async()=>{await collabSend("collab_repair",{attempt,state_digest:row.state_digest,approved:true});collabChoice.attempt=0;await collabRefresh()});
  }catch(e){if(box.isConnected&&seq===collabRequest){
    box.innerHTML='<button class="review-tertiary" type="button" id="collab-back">← Back to queue</button><div class="review-alert" role="alert">'+esc(e.message)+'</div>';
    document.getElementById("collab-back").onclick=()=>{collabChoice.attempt=0;collabRefresh(attempt)};
  }}
}
function collabProvider(box,data){
  const records=data.proposals||[], ci=data.ci||[];
  box.innerHTML='<div class="review-heading"><div><h2>Provider records</h2><p>Local staging · provider reads via CLI.</p></div></div>'+
    '<div class="review-subsection"><div class="review-heading"><h3>Staged records</h3><span class="review-caption">'+records.length+' record'+(records.length===1?'':'s')+'</span></div>'+
    (records.length?'<div class="review-list">'+records.map(p=>'<article class="review-provider-row"><div class="review-heading"><div><strong>'+esc(p.item.title)+'</strong><p>'+esc(p.origin)+' · '+esc(p.kind)+'</p></div><span class="review-badge neutral">'+esc(p.status)+'</span></div><details class="review-disclosure"><summary>Reviewed source data</summary><pre>'+esc(JSON.stringify(p.item,null,2))+'</pre></details>'+
    (p.kind==="issue"&&p.status==="staged"?'<form class="collab-form review-inline-form" data-import-id="'+p.id+'" data-import-sha="'+esc(p.sha256)+'">'+collabApproval("Create a local issue-reference task")+collabSubmit("Import issue")+'</form>':'')+'</article>').join("")+'</div>':collabEmpty("No staged records",""))+'</div>'+
    '<div class="review-subsection"><div class="review-heading"><div><h3>CI observations</h3><p>Imported observations, not independent proof.</p></div><span class="review-caption">'+ci.length+' event'+(ci.length===1?'':'s')+'</span></div>'+
    (ci.length?'<div class="review-list">'+ci.map(x=>'<article class="review-ci-row"><strong>'+esc(x.provider)+'</strong>'+collabRevision(x.head)+'<span class="review-badge neutral">Reported '+esc(x.status)+'</span></article>').join("")+'</div>':collabEmpty("No CI observations",""))+'</div>'+
    '<div class="review-subsection"><div class="review-heading"><h3>Local operations</h3><span class="review-caption">No remote write</span></div><div class="review-operations">'+
    '<details class="review-operation-disclosure"><summary>'+sysI('plus',16)+'<div><strong>Stage an offline fixture</strong></div></summary><form class="collab-form" id="collab-fixture"><div class="review-form-grid"><label>Provider<select name="provider" data-hq-picker><option>github</option><option>gitlab</option><option>linear</option></select></label><label>Repository (blank for Linear)<input name="repo"></label><label>Issue identifier<input name="number" required></label><label>Record kind<select name="kind" data-hq-picker><option value="issue">Issue</option><option value="pull">Pull / merge request</option></select></label><label class="review-span">Synthetic JSON<textarea name="raw" required maxlength="262144"></textarea></label></div>'+collabApproval("Stage this fixture locally; no external request")+collabSubmit("Stage fixture")+'</form></details>'+
    '<details class="review-operation-disclosure"><summary>'+sysI('git-branch',16)+'<div><strong>Prepare local PR draft</strong></div></summary><form class="collab-form" id="collab-draft"><div class="review-form-grid"><label>Provider<select name="provider" data-hq-picker><option>github</option><option>gitlab</option></select></label><label>Exact repository<input name="repo" required></label><label>Base branch<input name="base" required></label><label>Candidate branch<input name="head" required></label><label class="review-span">Exact candidate SHA<input name="revision" required maxlength="64"></label><label class="review-span">Title<input name="title" required maxlength="300"></label><label class="review-span">Body<textarea name="body" maxlength="10000"></textarea></label></div>'+collabApproval("Save a local proposal, not a provider PR")+collabSubmit("Save draft")+'</form></details>'+
    '<details class="review-operation-disclosure"><summary>'+sysI('list-checks',16)+'<div><strong>Record a CI event</strong></div></summary><form class="collab-form" id="collab-ci"><div class="review-form-grid"><label>Provider<select name="provider" data-hq-picker><option>github</option><option>gitlab</option></select></label><label>Event ID<input name="event_id" required></label><label class="review-span">Commit SHA<input name="head" required maxlength="64"></label><label>Status<select name="status" data-hq-picker><option>queued</option><option>running</option><option>passed</option><option>failed</option><option>cancelled</option></select></label></div>'+collabApproval("Save imported metadata only, not verified evidence")+collabSubmit("Record CI event")+'</form></details></div></div>';
  function fields(d,names){return Object.fromEntries(names.map(k=>[k,String(d.get(k))]));}
  collabConfirm(document.getElementById("collab-draft"),"draft",async d=>{
    await collabSend("collab_draft",{...fields(d,["provider","repo","base","head","revision","title","body"]),approved:true});collabRefresh();
  });
  collabConfirm(document.getElementById("collab-ci"),"CI",async d=>{
    await collabSend("collab_ci",{...fields(d,["provider","event_id","head","status"]),approved:true});collabRefresh();
  });
  box.querySelectorAll("[data-import-id]").forEach(f=>collabConfirm(f,"import",async()=>{
    await collabSend("collab_issue_apply",{proposal:Number(f.dataset.importId),sha:f.dataset.importSha,approved:true});collabRefresh();
  }));
  collabConfirm(document.getElementById("collab-fixture"),"stage",async d=>{
    const provider=String(d.get("provider"));
    await collabSend("collab_fixture",{provider,repo:String(d.get("repo")),number:provider==="linear"?String(d.get("number")):Number(d.get("number")),
      kind:String(d.get("kind")),raw:JSON.parse(String(d.get("raw"))),approved:true});collabRefresh();
  });
}
function collabDocRender(box,result,base,head){
  const p=box.querySelector("#collab-doc-results");if(!p||!box.isConnected)return;
  const symbols=Object.values(result.index.symbols), drift=result.drift.drift;
  const tone=drift.length?'warn':'neutral';
  p.innerHTML='<div class="review-subsection"><div class="review-heading"><h3>Documentation drift</h3><span class="review-badge '+tone+'">'+esc(result.drift.status)+'</span></div><div class="review-muted">Reviewed base '+collabRevision(base)+'Candidate '+collabRevision(head)+'</div><details class="review-disclosure"><summary>Coverage details</summary><p class="review-muted">'+esc(result.drift.limits)+'</p></details>'+
    (drift.length?'<div class="review-list">'+drift.map(r=>'<article class="review-symbol-row"><strong>'+esc(r.target)+'</strong><span>'+esc(r.reason)+'</span></article>').join("")+'</div>':collabEmpty(result.drift.status==='unindexed'?'No explicit references to compare':'No drift detected','Within the supported indexed scope.'))+'</div>'+
    '<div class="review-subsection"><div class="review-heading"><h3>AutoWiki</h3><span class="review-caption">'+symbols.length+' indexed symbols</span></div><div class="review-list">'+symbols.slice(0,150).map(r=>'<article class="review-symbol-row"><strong>'+esc(r.name)+'</strong><code>'+esc(r.path)+':'+esc(r.line)+'</code></article>').join("")+'</div></div>';
}
function collabDocs(box){
  box.innerHTML='<div class="review-heading"><div><h2>AutoWiki & drift</h2><p>Committed Python and Markdown references · read-only.</p></div></div>'+
    '<form class="collab-form review-operation" id="collab-docs"><div class="review-form-grid"><label>Base full commit SHA<input name="base" required maxlength="64"></label><label>Candidate full commit SHA<input name="head" required maxlength="64"></label></div>'+collabApproval("Inspect only these Git objects in this repository")+collabSubmit("Check docs drift")+'</form><div id="collab-doc-results"></div>';
  const form=document.getElementById("collab-docs");
  collabConfirm(form,"docs",async d=>{
    const base=String(d.get("base")),head=String(d.get("head")),scope=collabChoice.scope;
    const result=await collabSend("collab_docs",{base,head});
    if(!box.isConnected||scope!==collabChoice.scope)return;
    collabDocResult={scope,base,head,result};collabDocRender(box,result,base,head);
  });
  if(collabDocResult?.scope===collabChoice.scope){
    if(!collabDrafts.has(collabDraftKey(form))){form.elements.base.value=collabDocResult.base;form.elements.head.value=collabDocResult.head;}
    collabDocRender(box,collabDocResult.result,collabDocResult.base,collabDocResult.head);
  }
}
