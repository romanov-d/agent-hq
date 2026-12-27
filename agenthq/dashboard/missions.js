/* ---------- mission control / local execution ledger ---------- */
let missionChoice=0, missionTaskChoice=0, showEvents=false, requeuePending=false, missionFilter="all", missionListScroll=0;
let lastRenderedMission=0,lastRenderedTask=0;
const inspectedRuns=new Map(), openedRunDetails=new Set();
const MSTATUS={queued:'Queued',running:'Running',review:'In review',verified:'Verified',
  unproven:'Proof not current',interrupted:'Interrupted',failed:'Failed',blocked:'Blocked',expired:'Lease expired',stale:'Heartbeat stale'};
const byIdDesc=(a,b)=>b.id-a.id;
const effectiveStatus=t=>t.status==='verified'&&t.proof_current===false?'unproven':t.status==='running'&&t.lease_expired===true?'expired':t.status;
const attentionTask=(t,attempt)=>t.status==="review"||effectiveStatus(t)==="unproven"||displayAttemptStatus(attempt||t)==="stale"||retryable(t);
const retryable=t=>['interrupted','failed','blocked','expired'].includes(effectiveStatus(t));
const inBudget=t=>Number.isInteger(t.max_attempts)&&Number.isInteger(t.attempt_count)&&t.attempt_count<t.max_attempts;
const mtStatus=st=>{
  const known=Object.prototype.hasOwnProperty.call(MSTATUS,st);
  const glyph=st==='verified'?'check':st==='expired'||st==='queued'?'clock':['failed','blocked','interrupted','stale','unproven'].includes(st)?'warning':null;
  return '<span class="line tag st-'+(known?st:'queued')+'">'+(glyph?icon(glyph,14):'<i class="ball"></i>')+esc(known?MSTATUS[st]:'Unknown')+'</span>';
};
const stamp=s=>{
  const date=new Date(Number(s)*1000);
  return s&&Number.isFinite(date.getTime())?date.toLocaleString(undefined,{month:'short',day:'numeric',hour:'2-digit',minute:'2-digit',second:'2-digit'}):'—';
};
const shortSha=x=>typeof x==='string'&&/^[0-9a-f]{40,64}$/i.test(x)?x.slice(0,12):'';
const mid=x=>Number.isSafeInteger(x)&&x>0?x:0;
const noRows=txt=>'<div class="zero">'+esc(txt)+'</div>';
const missionHeading=(glyph,title,meta='')=>'<div class="sectionhead"><h2>'+icon(glyph,19)+esc(title)+'</h2>'+meta+'</div>';
const runtimeLabel=r=>({recent:'Child recently observed',stale:'Worker heartbeat stale',ended:'Child exit observed',unobserved:'No process observation'}[r?.health]||'No process observation');
function runtimeDetails(a){
  const r=a.runtime||{}, cancel=r.cancel_requested_at?' · stop requested '+stamp(r.cancel_requested_at):'';
  return '<div class="record-detail">'+esc(runtimeLabel(r))+(r.last_ping_at?' · last ping '+esc(stamp(r.last_ping_at)):'')+esc(cancel)+'</div>'
    +(r.handle?'<div class="record-detail">Run <code>'+esc(r.handle)+'</code>'+(Number.isInteger(r.exit_code)?' · '+(r.exit_code<0?'Signal '+(-r.exit_code):'Exit '+r.exit_code):'')+'</div>':'');
}
const displayAttemptStatus=a=>effectiveStatus(a)==='running'&&a.runtime?.health==='stale'?'stale':effectiveStatus(a);
const providerNames={codex:'Codex',opencode:'OpenCode','claude-code':'Claude Code',copilot:'GitHub Copilot CLI',acp:'ACP'};
function providerProfileLabel(p){
  if(!p)return '';
  return [providerNames[p.provider]||'Unknown runtime',p.model?'Requested model: '+p.model:'Runtime default model',p.effort?'Requested effort: '+p.effort:'Runtime default effort',p.role||'implementer'].map(esc).join(' · ');
}
function providerObservation(r){
  if(!r)return '';
  const labels={completed:'Provider turn completed',exit_only:'Process exit only · terminal event missing',
    interrupted:'Interrupted',process_failed:'Process failed',provider_error:'Provider reported error',
    provider_auth_reported:'Provider reported authentication failure',provider_auth_suspected:'Possible authentication failure',
    provider_limit_reported:'Provider reported usage/rate limit',provider_limit_suspected:'Possible usage/rate limit',
    provider_model_suspected:'Possible unavailable model'};
  return '<div class="record-detail">'+esc(labels[r.outcome]||'Provider result unknown')+' · '+esc(r.events)+' normalized events · '+(r.session_observed?'Native session observed':'Native session not observed')+'</div>';
}
function taskInspector(t, attempts, proofs){
  if(!t)return noRows('Add a task to inspect its attempts and proof.');
  const current=attempts.find(a=>a.id===inspectedRuns.get(t.id))||attempts.find(a=>a.id===t.current_attempt_id);
  const runTabs=attempts.length>1?'<div class="run-choices" role="group" aria-label="Inspect attempt">'+attempts.map(a=>'<button type="button" class="btn" data-inspect-attempt="'+mid(a.id)+'" aria-pressed="'+(a===current)+'">Attempt #'+mid(a.id)+'</button>').join('')+'</div>':'';
  const live=attempts.find(a=>a.id===t.current_attempt_id);
  const historical=current&&current.id!==t.current_attempt_id;
  const inspectedStatus=current&&!historical&&current.status==='verified'&&t.proof_current!==true?'unproven':current?displayAttemptStatus(current):'queued';
  const title=missionHeading('list-checks','Task inspector','<span class="num muted small">#'+mid(t.id)+'</span>')
    +'<div class="inspect-title"><h3>'+esc(t.title)+'</h3>'+mtStatus(effectiveStatus(t)==='running'&&live?displayAttemptStatus(live):effectiveStatus(t))+'</div>'+(t.provider_profile?'<p class="record-detail provider-profile-label">'+providerProfileLabel(t.provider_profile)+(t.provider_profile.provider==='codex'?'':' · Native launch not validated')+'</p>':'');
  const depends=t.depends_on||[];
  const items=(current?[current]:[]).map(a=>{
    const sha=shortSha(a.checkpoint_sha);
    return '<div class="record attempt"><div class="rowhead"><b>Attempt #'+mid(a.id)+'</b>'+(historical?'<span class="tag">Historical · '+esc(MSTATUS[displayAttemptStatus(a)]||'Unknown')+'</span>':mtStatus(inspectedStatus))+'</div>'
      +runtimeDetails(a)+providerObservation(a.provider_run)+'<div class="record-detail">'+esc(a.owner||'Unassigned')+(a.worktree_name?' · '+esc(a.worktree_name):'')+'</div>'
      +'<div class="record-detail">'+(sha?'<code title="'+esc(a.checkpoint_sha)+'">'+sha+'</code> <a class="review-inline" target="_blank" rel="noopener" title="Open checkpoint review in a new tab" href="/review/'+mid(a.id)+'">Review packet &amp; diff</a>':'No checkpoint')+(effectiveStatus(a)==='running'&&a.lease_expires_at?' · Lease until '+esc(stamp(a.lease_expires_at)):'')+'</div></div>';
  }).join('');
  const proofRows=proofs.filter(p=>current&&p.attempt_id===current.id).map(e=>{
    const sha=shortSha(e.sha), checks=e.results||[];
    const passed=e.passed===true, stale=historical||e.sha!==current?.checkpoint_sha;
    const validPass=passed&&t.proof_current===true&&!stale;
    const kind=stale||passed&&!validPass?'proof-historical':validPass?'proof-pass':'proof-fail';
    const label=stale?'Historical '+(passed?'pass':'failure')+' · not current proof':validPass?'Checks passed':passed?'Recorded pass · not current proof':'Checks failed';
    return '<div class="proof '+kind+'"><div class="rowhead"><b>'+icon(stale||passed&&!validPass?'clock':validPass?'check':'warning',16)+label+'</b><code title="'+esc(sha?e.sha:'')+'">'+esc(sha||'No SHA')+'</code></div>'
      +'<div class="small muted">'+(stale?'Historical checkpoint · ':'')+'Attempt #'+mid(e.attempt_id)+' · '+esc(stamp(e.created_at))+'</div>'
      +checks.map((r,i)=>'<div class="record result-check"><span>'+esc(r.label||'Check')+' '+(i+1)+'</span><span class="num">'+(r.timed_out?'Timed out':r.output_truncated?'Output limit reached':Number.isInteger(r.exit_code)?'Exit '+r.exit_code:'No exit code')+(Number.isFinite(r.duration_ms)?' · '+r.duration_ms+' ms':'')+'</span></div>').join('')+'</div>';
  }).join('');
  const remaining=Math.max(0,(t.max_attempts||0)-(t.attempt_count||0));
  const recovery=retryable(t)?'<div class="chunk recovery-panel"><div class="label">'+icon('warning',16)+'Recovery</div>'+(effectiveStatus(t)==='expired'?'<div class="record">Expired lease. Worker may still be alive; requeue fences the old attempt.</div>':'')+'<div class="record">'+(inBudget(t)
    ?remaining+' attempt'+(remaining===1?'':'s')+' left. Requeue; new claim required.</div><button class="btn primary recover" data-requeue="'+mid(t.id)+'"'+(requeuePending?' disabled':'')+'>Requeue task</button>'
    :'Retry limit reached.</div>')+'</div>':'';
  const controls=current?'<div class="chunk"><div class="rowhead"><h4>'+icon('list-checks',17)+'Run handoff</h4>'
    +'<a class="btn" data-run-export="'+mid(current.id)+'" href="/api/handoff/'+mid(t.id)+'/'+mid(current.id)+'" download="agent-hq-run-'+mid(current.id)+'.json">Download JSON</a></div>'
    +''
    +(current.status==='running'&&!current.lease_expired&&current.runtime?.handle&&!current.runtime.ended_at?'<div class="record">Stop via project CLI:</div><code>agent-hq mission cancel '+mid(t.id)+' --attempt '+mid(current.id)+'</code>':'')+'</div>':'';
  const runSection=current?'<div class="chunk"><h4>'+icon('clock',17)+'Run inspector</h4>'+runTabs+'<details data-run-details="'+mid(current.id)+'"'+(openedRunDetails.has(current.id)?' open':'')+'><summary data-run-summary="'+mid(current.id)+'">Attempt #'+mid(current.id)+' · '+(historical?'Historical · ':'')+esc(MSTATUS[inspectedStatus]||'Unknown')+'</summary>'+items+'</details></div>':'';
  const reviewActions=current?.checkpoint_sha?'<div class="checkpoint-bar"><div class="checkpoint-label"><span class="small muted">'+(historical?'Historical checkpoint':'Selected checkpoint')+'</span><code title="'+esc(current.checkpoint_sha)+'">'+esc(shortSha(current.checkpoint_sha))+'</code></div>'
    +'<div class="checkpoint-actions"><a class="review-action" target="_blank" rel="noopener" href="/review/'+mid(current.id)+'#evidence">'+icon('shield-check',15)+'Inspect proof</a><a class="review-action" target="_blank" rel="noopener" href="/review/'+mid(current.id)+'#diff">'+icon('git-branch',15)+'Open diff</a></div></div>':'';
  return title+recovery+reviewActions+(depends.length?'<div class="record dependency">Depends on '+depends.map(id=>'#'+mid(id)).join(', ')+'</div>':'')
    +'<div class="chunk"><div class="rowhead"><h4>'+icon('shield-check',17)+'Verification evidence</h4><span class="small muted">'+(Number(t.check_count)||0)+' configured check'+(Number(t.check_count)===1?'':'s')+'</span></div><div class="small muted">Declared checks only; review may need more evidence.</div>'
    +(proofRows||noRows(current&&current.checkpoint_sha?'Checkpoint saved; no checks recorded.':'No proof yet.'))+'</div>'
    +runSection+controls+(current?'':noRows('No attempt has been claimed.'));
}
const elapsedSince=(observed,started)=>{
  if(!Number.isFinite(observed)||!Number.isFinite(started)||observed<started)return '';
  const n=Math.floor(observed-started);
  return n<60?n+'s':n<3600?Math.floor(n/60)+'m '+n%60+'s':Math.floor(n/3600)+'h '+Math.floor(n%3600/60)+'m';
};
function workerClaims(tasks, attempts, observed, selected){
  const current=new Map(tasks.filter(t=>t.status==='running').map(t=>[t.id,t]));
  // A worker name isn't an identity or a concurrency limit. Show each actual
  // current claim exactly once; expired claims remain visible until fenced.
  const claims=attempts.filter(a=>a.status==='running'&&current.get(a.task_id)?.current_attempt_id===a.id).sort(byIdDesc);
  const expired=claims.filter(a=>effectiveStatus(a)==='expired').length;
  return '<section class="box workers'+(claims.length?'':' no-claims')+'" aria-label="Worker claims">'+missionHeading('robot','Worker claims','<span class="small muted">'+(claims.length-expired)+' valid lease'+(claims.length-expired===1?'':'s')+' · '+expired+' expired</span>')
    +(claims.length?'<div class="workergrid">'+claims.map(a=>{
      const task=current.get(a.task_id), age=elapsedSince(observed,a.created_at);
      const lease=a.lease_expires_at?esc(stamp(a.lease_expires_at)):'Unknown';
      return '<button class="worker" data-worker-task="'+mid(task.id)+'" aria-pressed="'+Boolean(selected(task.id))+'"><div class="rowhead"><span class="who">'+icon('robot',17)+esc(a.owner||'Unassigned owner')+'</span>'+mtStatus(displayAttemptStatus(a))+'</div>'
      +'<span class="worker-task">'+esc(task.title)+'</span><span class="small muted num">Task #'+mid(task.id)+' · Attempt '+Number(task.attempt_count||0)+' · #'+mid(a.id)+'</span>'
      +'<span class="small muted">'+esc(runtimeLabel(a.runtime))+'</span>'+'<span class="lease-line small muted">'+icon('clock',14)+'<span>Lease '+(effectiveStatus(a)==='expired'?'expired at ':'until ')+lease+(age?' · '+esc(age)+' since claim':'')+'</span></span></button>';
    }).join('')+'</div>':noRows('No current claims.'))
    +'<div class="lease-note small muted">Observed '+esc(stamp(observed))+'. Lease ≠ live process.</div></section>';
}
/* Reviewed objective graph: only recorded plan nodes and check evidence. */
let planChoice=0;
function planPanel(plans,currentMission){
  if(!Array.isArray(plans)||!plans.length)return '';
  const p=plans.find(x=>x.id===planChoice)||plans.find(x=>x.missions.some(m=>m.id===currentMission))||plans[0];
  planChoice=p.id;
  const byKey=new Map(p.nodes.map(n=>[n.key,n]));
  // The persisted graph is acyclic; compute topological levels for meaningful reading.
  const level=new Map();
  for(let i=0;i<p.nodes.length;i++)for(const n of p.nodes){
    if(!level.has(n.key)&&(n.depends_on||[]).every(k=>level.has(k)))
      level.set(n.key,n.depends_on.length?1+Math.max(...n.depends_on.map(k=>level.get(k))):0);
  }
  const total=p.nodes.length,verified=p.nodes.filter(n=>n.proof_current===true).length;
  const rows=p.nodes.slice().sort((a,b)=>(level.get(a.key)||0)-(level.get(b.key)||0)||a.key.localeCompare(b.key));
  return '<section class="box plan-panel">'+missionHeading('target','Reviewed plan','<span class="small muted">'+verified+' / '+total+' checks verified</span>')
    +'<div class="rowhead"><h3>'+esc(p.objective)+'</h3>'+(plans.length>1?'<select data-hq-picker id="plan-switch" aria-label="Select reviewed plan">'+plans.map(x=>'<option value="'+mid(x.id)+'"'+(x.id===p.id?' selected':'')+'>'+esc(x.objective)+'</option>').join('')+'</select>':'')+'</div>'
    +'<p class="small muted">Immutable graph · '+p.missions.length+' repositories. Passing tests is not human approval or release.</p>'
    +'<div class="plan-repos">'+p.missions.map(r=>'<span class="record">'+icon('folder',15)+' '+esc(r.repository_key)+' <code title="'+esc(r.base_sha)+'">'+esc(shortSha(r.base_sha))+'</code></span>').join('')+'</div>'
    +(p.milestones.length?'<div class="plan-milestones">'+p.milestones.map(m=>'<div class="record"><b>'+esc(m.title)+'</b><span>'+m.verified+' / '+m.total+' verified'+(m.acceptance_required?' · '+m.accepted+' / '+m.acceptance_required+' accepted':'')+'</span></div>').join('')+'</div>':'')
    +'<ol class="plan-graph" aria-label="Dependency graph">'+rows.map(n=>{
      const waiting=n.status==='queued'&&!n.ready;
      return '<li><button class="worker plan-node" data-plan-node="'+mid(n.task_id)+'" aria-label="Inspect '+esc(n.title)+' in '+esc(n.repository_key)+'" aria-pressed="'+(missionTaskChoice===n.task_id)+'"><span class="small muted">Stage '+((level.get(n.key)||0)+1)+' · '+esc(n.repository_key)+'</span>'
        +'<span class="rowhead"><b>'+esc(n.title)+'</b>'+mtStatus(effectiveStatus(n))+'</span>'
        +(n.depends_on.length?'<span class="small muted">'+(waiting?'Waiting on ':'Prerequisites ')+n.depends_on.map(k=>esc(byKey.get(k)?.title||k)).join(' · ')+'</span>':'<span class="small muted">No prerequisites</span>')
        +(n.dependency_receipts?.length?'<span class="small muted">'+n.dependency_receipts.length+' exact external receipt'+(n.dependency_receipts.length===1?'':'s')+' · no merge</span>':'')
        +(n.require_acceptance?'<span class="small muted">Human acceptance: '+esc(n.human_acceptance)+'</span>':'')
        +(n.checkpoint_sha?'<code>'+esc(shortSha(n.checkpoint_sha))+'</code>':'')+'</button></li>';
    }).join('')+'</ol><div class="small muted">Read-only graph · launch via CLI.</div></section>';
}
let missionScopeKey='',missionScopeToken='',missionDraft=null,missionSaving=false;
function missionProjects(){return (S.projects||[]).filter(p=>p.status!=='archive'&&p.scope_token)}
function missionScopeContext(){
  const prefs=typeof pickerPrefs==='function'?pickerPrefs():{}, selected=prefs.lost?'__lost__':prefs.activeToken||'';
  const key=(S.project_picker_scope||'')+'|'+selected;
  if(key!==missionScopeKey){
    missionScopeKey=key;missionScopeToken=selected;missionDraft=null;
  }
  const projects=missionProjects(), global=!!selected;
  // The shell's exact selection is authoritative. A local mission filter
  // exists only when the shell is browsing all projects.
  if(global&&missionScopeToken!==selected){missionScopeToken=selected;missionDraft=null;}
  if(missionScopeToken&&missionScopeToken!=='__lost__'&&!projects.some(p=>p.scope_token===missionScopeToken)){
    missionScopeToken='__lost__';missionDraft=null;
  }
  return {projects,project:projects.find(p=>p.scope_token===missionScopeToken),global,lost:missionScopeToken==='__lost__'};
}
const missionOptions=(projects,selected,placeholder)=>'<option value="">'+esc(placeholder)+'</option>'+projects.map(p=>'<option value="'+esc(p.scope_token)+'"'+(p.scope_token===selected?' selected':'')+'>'+esc(p.name)+'</option>').join('');
function missionCreateForm(scope){
  if(missionDraft?.kind!=='mission')return '';
  return '<form class="box mission-edit-form" data-mission-create-form aria-label="New mission">'
    +'<h2>New mission</h2><label>Project<select id="mission-create-project" data-hq-picker required>'+missionOptions(scope.project?[scope.project]:scope.projects,missionDraft.token,'Choose project')+'</select></label>'
    +'<label>Mission title<input name="title" maxlength="256" required value="'+esc(missionDraft.title)+'" placeholder="What do you want to accomplish?"></label>'
    +'<div class="mission-form-actions"><button type="submit" class="btn primary"'+(missionSaving?' disabled':'')+'>Create mission</button><button class="btn" type="button" data-mission-cancel'+(missionSaving?' disabled':'')+'>Cancel</button><span class="small muted">Records only. No agent starts.</span></div></form>';
}
function missionTaskForm(m,project){
  if(missionDraft?.kind!=='task'||missionDraft.mission!==m.id||missionDraft.token!==project?.scope_token||!m.editable)return '';
  return '<form class="mission-edit-form mission-task-form" data-mission-task-form aria-label="New mission task"><h3>Add task</h3>'
    +'<label>Task title<input name="title" maxlength="256" required value="'+esc(missionDraft.title)+'" placeholder="What should be done?"></label>'
    +'<label>Acceptance criteria<textarea name="body" maxlength="32768" rows="3" placeholder="Expected outcome">'+esc(missionDraft.body)+'</textarea></label>'
    +'<label class="mission-check"><input name="git_whitespace_check" type="checkbox"'+(missionDraft.check?' checked':'')+'> Add Git whitespace check</label>'
    +'<div class="mission-form-actions"><button class="btn primary" type="submit"'+(missionSaving?' disabled':'')+'>Add to queue</button><button class="btn" type="button" data-mission-cancel'+(missionSaving?' disabled':'')+'>Cancel</button></div><span class="small muted">Review checks and launch explicitly through CLI or MCP.</span></form>';
}
function Missions(){
  const data=S.mission_control||{}, scope=missionScopeContext();
  const missions=(data.missions||[]).filter(m=>!scope.lost&&(!scope.project||m.project_id===scope.project.id));
  const m=missions.find(x=>x.id===missionChoice)||missions.slice().sort(byIdDesc)[0];
  const options=missions.map(x=>'<option value="'+mid(x.id)+'"'+(m&&x.id===m.id?' selected':'')+'>'+esc(x.title)+'</option>').join('');
  const create=missionCreateForm(scope);
  const head='<div class="top"><div><h1>Mission control</h1><p class="page-description">Plan work, queue tasks and inspect real attempts.</p></div><div class="tools">'
    +(scope.global?'<span class="mission-scope-label">'+icon('folder',16)+esc(scope.project?.name||'Project selection expired')+'</span>':'<select data-hq-picker id="mission-project-scope" aria-label="Mission project">'+missionOptions(scope.projects,missionScopeToken,'All projects')+'</select>')
    +(missions.length>1?'<select data-hq-picker id="mission-switch" aria-label="Select mission">'+options+'</select>':'')
    +'<button class="btn primary" data-mission-create'+(!scope.projects.length||scope.lost||missionSaving?' disabled':'')+'>'+icon('plus',16)+'New mission</button>'
    +'<button class="btn" data-mission-refresh>'+icon('arrows-clockwise',16)+'Refresh</button></div></div>';
  if(!m)return '<section class="mc">'+head+create+'<div class="box"><h2>'+esc(scope.lost?'Project registration changed':'No missions yet')+'</h2>'+noRows(scope.lost?'Choose a current project.':scope.projects.length?'Create a mission to begin queuing work.':'Import a Git project first.')+(!scope.projects.length?'<button class="btn primary" data-view="Projects">Open projects</button>':'')+'</div></section>';
  missionChoice=m.id;
  const tasks=data.tasks.filter(t=>t.mission_id===m.id).sort((a,b)=>a.id-b.id);
  const active=tasks.find(t=>t.id===missionTaskChoice)||tasks.find(retryable)||tasks.find(t=>t.status==='review')||tasks[0];
  missionTaskChoice=active?active.id:0;
  const selected=id=>active&&active.id===id;
  const history=data.events.filter(e=>e.mission_id===m.id).sort(byIdDesc);
  const attempts=data.attempts.filter(a=>a.mission_id===m.id);
  const proofs=data.evidence.filter(p=>p.mission_id===m.id);
  const count=fn=>tasks.filter(fn).length;
  const verified=count(t=>t.proof_current===true), total=tasks.length, pct=total?Math.floor(verified*100/total):0;
  const project=proj(m.project_id);
  const overall=total&&verified===total?'verified':
    ['running','review','unproven','failed','expired','interrupted','blocked','queued'].find(st=>tasks.some(t=>effectiveStatus(t)===st))||'queued';
  const runningAttempts=new Map(attempts.filter(a=>a.status==='running').map(a=>[a.task_id,a]));
  const statusOf=t=>t.status==='running'&&runningAttempts.has(t.id)?displayAttemptStatus(runningAttempts.get(t.id)):effectiveStatus(t);
  const attention=t=>attentionTask(t,runningAttempts.get(t.id));
  const groups=[['attention','Needs review',tasks.filter(attention)],['running','In progress',tasks.filter(t=>!attention(t)&&statusOf(t)==='running')],
    ['queued','Queued',tasks.filter(t=>statusOf(t)==='queued')],['verified','Verified evidence',tasks.filter(t=>t.proof_current===true)]];
  const groupedIds=new Set(groups.flatMap(g=>g[2].map(t=>t.id)));
  const other=tasks.filter(t=>!groupedIds.has(t.id));
  if(other.length)groups.push(['other','Other recorded tasks',other]);
  // An external deep link or inbox selection must reveal its exact row even
  // if the previous local filter excluded it. Refresh keeps a user's filter.
  if((lastRenderedMission&&lastRenderedMission!==m.id)||
     (lastRenderedTask!==missionTaskChoice&&missionFilter!=='all'&&!groups.find(g=>g[0]===missionFilter)?.[2].some(t=>selected(t.id))))missionFilter='all';
  lastRenderedMission=m.id;lastRenderedTask=missionTaskChoice;

  const cards='<div class="mission-metrics">'+groups.slice(0,4).map(([key,label,rows])=>'<span class="mission-stat '+key+'"><span>'+esc(label)+'</span><b>'+rows.length+'</b></span>').join('')+'</div>';
  const hero='<div class="mhero"><div class="hero-content"><div class="hero-title"><div class="line small">'+(project?'<span class="hero-project">'+icon('folder',15)+esc(project.name)+'</span>':'')+'<span class="muted">Mission #'+mid(m.id)+'</span></div><h2>'+esc(m.title)+'</h2>'+mtStatus(overall)+'</div>'
    +'<div class="gauge"><div class="rowhead"><span class="gauge-label">'+icon('shield-check',16)+'Verified evidence</span><span class="small strong">'+verified+' of '+total+' verified · '+pct+'%</span></div><div class="track" role="progressbar" aria-label="Verified tasks" aria-valuenow="'+pct+'" aria-valuemin="0" aria-valuemax="100"><i style="width:'+pct+'%"></i></div>'
    +'</div></div>'+cards+'</div>';
  const reason=t=>({review:'Awaiting checks',failed:'Check/worker failed',blocked:'Review blocker',interrupted:'Can requeue',expired:'Retry fences owner',stale:'Lease may be valid',unproven:'Current proof missing',queued:'Pending claim',verified:'Checkpoint passed',running:'Current claim'}[statusOf(t)]||'Recorded task');
  function row(t){
    const a=attempts.find(a=>a.id===t.current_attempt_id);
    const meta=[a?.owner?'Worker '+a.owner:null,a?.checkpoint_sha?shortSha(a.checkpoint_sha):null].filter(Boolean).map(esc).join(' · ');
    return '<button class="mrow'+(selected(t.id)?' selected':'')+'" data-mtask="'+mid(t.id)+'" aria-pressed="'+Boolean(selected(t.id))+'"><span class="mrow-main"><strong>'+esc(t.title)+'</strong><span class="small muted">'+esc(reason(t))+'</span><span class="small muted">#'+mid(t.id)+' · '+Number(t.attempt_count||0)+'/'+Number(t.max_attempts||0)+' attempts'+(meta?' · '+meta:'')+'</span></span>'+mtStatus(statusOf(t))+'</button>';
  }
  const filters='<div class="mission-filters" role="group" aria-label="Filter mission tasks">'+[['all','All',tasks],...groups].map(([key,label,rows])=>'<button type="button" class="mission-filter" data-mission-filter="'+key+'" aria-pressed="'+(missionFilter===key)+'">'+esc(key==='attention'?'Review':key==='running'?'Running':key==='verified'?'Verified':label)+' <span>'+rows.length+'</span></button>').join('')+'</div>';
  const shown=groups.filter(g=>missionFilter==='all'||g[0]===missionFilter);
  const queue=shown.filter(g=>g[2].length).map(([key,label,rows])=>'<section class="task-group"><div class="task-group-label"><span>'+esc(label)+'</span><small>'+rows.length+'</small></div>'+rows.map(row).join('')+'</section>').join('');
  const columns='<div class="mcols"><section class="box mqueue">'+missionHeading('list-checks','Task queue','<div class="mission-form-actions"><span class="num small muted">'+total+' task'+(total===1?'':'s')+'</span>'+(m.editable&&project?.scope_token?'<button class="btn" data-mission-add-task'+(missionSaving?' disabled':'')+'>'+icon('plus',15)+'Add task</button>':'')+'</div>')+missionTaskForm(m,project)+filters+'<div class="queue">'+(queue||noRows(total?'No tasks match this filter.':m.editable?'Add the first task. It will be queued, not launched.':'This recorded or reviewed mission cannot be edited.'))+'</div></section>'
    +'<section class="box inspector" id="mission-inspector" aria-label="Task inspector"><button class="mission-back" data-mission-back type="button">'+icon('arrow-right',15)+'Back to tasks</button>'+taskInspector(active,attempts.filter(a=>selected(a.task_id)).sort(byIdDesc),proofs.filter(p=>selected(p.task_id)).sort(byIdDesc))+'</section>';
  const events=(showEvents?history:history.slice(0,7)).map(e=>'<li class="event"><i class="ball"></i><b>'+esc(String(e.kind||'Event').replace(/[._-]/g,' '))+(e.status?' · '+esc(MSTATUS[e.status]||''):typeof e.passed==='boolean'?(e.passed?' · passed':' · failed'):'')+(e.sha?' · '+esc(shortSha(e.sha)):'')+(Number.isInteger(e.exit_code)?' · '+(e.exit_code<0?'signal '+(-e.exit_code):'exit '+e.exit_code):'')+'</b><span class="evtask muted">'+(mid(e.task_id)?'Task #'+mid(e.task_id):'Mission')+(mid(e.attempt_id)?' · attempt #'+mid(e.attempt_id):'')+'</span><time>'+esc(stamp(e.created_at))+'</time></li>').join('');
  const timeline='<section class="box timeline">'+missionHeading('clock','Activity timeline','<span class="small muted">Newest first · '+history.length+' events'+(history.length?' · last '+esc(stamp(history[0].created_at)):'')+'</span>')
    +(events?'<ol>'+events+'</ol>':noRows('No events recorded.'))+(history.length>7?'<button class="btn" data-all-events>'+(showEvents?'Show fewer':'Show all events')+'</button>':'')+'</section>';
  const ledger='<div class="mission-ledger">'+planPanel((data.plans||[]).filter(p=>p.missions.some(r=>r.id===m.id)),m.id)+workerClaims(tasks,attempts,data.observed_at,selected)+timeline+'</div>';
  return '<section class="mc">'+head+create+hero+columns+ledger+'</div></section>';
}
document.addEventListener('toggle',e=>{
  if(!e.target.matches?.('[data-run-details]')||!e.target.isConnected)return;
  const id=Number(e.target.dataset.runDetails);
  if(e.target.open)openedRunDetails.add(id);else openedRunDetails.delete(id);
},true);
document.addEventListener('input',e=>{
  if(!missionDraft||!e.target.closest('[data-mission-create-form],[data-mission-task-form]'))return;
  if(e.target.name==='title'||e.target.name==='body')missionDraft[e.target.name]=e.target.value;
  if(e.target.name==='git_whitespace_check')missionDraft.check=e.target.checked;
});
document.addEventListener('submit',async e=>{
  const form=e.target.closest('[data-mission-create-form],[data-mission-task-form]');
  if(!form)return;e.preventDefault();
  if(missionSaving||!missionDraft)return;
  const draft={...missionDraft}, state=missionScopeContext();
  const p=state.projects.find(x=>x.scope_token===draft.token);
  if(!p||state.lost||(state.project&&state.project.scope_token!==p.scope_token)){toast('Choose the current project first.');return}
  const title=draft.title.trim();if(!title){toast('Enter a title.');return}
  const payload={action:draft.kind==='mission'?'mission_create':'mission_task_add',project_id:p.id,project_token:p.scope_token,title};
  if(draft.kind==='task'){
    const m=S.mission_control?.missions.find(x=>x.id===draft.mission);
    if(!m?.editable||m.project_id!==p.id){toast('Mission selection changed.');return}
    Object.assign(payload,{mission_id:m.id,body:draft.body,git_whitespace_check:draft.check});
  }
  missionSaving=true;render();
  try{
    const result=await act(payload,draft.kind==='mission'?'Mission created':'Task queued');
    if(!result)return;
    missionDraft=null;
    if(view==='Missions'){
      missionScopeToken=p.scope_token;
      missionChoice=draft.kind==='mission'?result.id:draft.mission;
      missionTaskChoice=draft.kind==='task'?result.id:0;missionFilter='all';showEvents=false;
    }
  }finally{missionSaving=false;if(view==='Missions')render()}
});
document.addEventListener('click',e=>{
  const btn=e.target.closest('[data-mission-create],[data-mission-add-task],[data-mission-cancel]');
  if(!btn||btn.disabled||missionSaving)return;
  const scope=missionScopeContext();
  if(btn.hasAttribute('data-mission-cancel'))missionDraft=null;
  else if(btn.hasAttribute('data-mission-create'))missionDraft={kind:'mission',token:scope.project?.scope_token||'',title:''};
  else{
    const m=S.mission_control?.missions.find(x=>x.id===missionChoice),p=m&&scope.projects.find(x=>x.id===m.project_id);
    if(!m?.editable||!p)return;
    missionDraft={kind:'task',mission:m.id,token:p.scope_token,title:'',body:'',check:false};
  }
  render();document.querySelector('[data-mission-create-form] input,[data-mission-task-form] input')?.focus();
});
document.addEventListener('change',e=>{
  if(e.target.id==='mission-project-scope'){if(missionScopeContext().global)return;missionScopeToken=e.target.value;missionChoice=0;missionTaskChoice=0;missionDraft=null;missionFilter='all';render();return}
  if(e.target.id==='mission-create-project'&&missionDraft?.kind==='mission'){missionDraft.token=e.target.value;return}
  if(e.target.id==='plan-switch'){planChoice=Number(e.target.value);render();if(typeof HQPicker!=='undefined')HQPicker.focus('plan-switch');else $('#plan-switch')?.focus();return}
  if(e.target.id==='mission-switch'){missionChoice=Number(e.target.value);missionDraft=null;missionTaskChoice=0;missionFilter='all';showEvents=false;render();if(typeof HQPicker!=='undefined')HQPicker.focus('mission-switch');else $('#mission-switch')?.focus()}
});
document.addEventListener('click',async e=>{
  const el=e.target.closest('[data-mission-filter],[data-mission-back],[data-plan-node],[data-mtask],[data-worker-task],[data-inspect-attempt],[data-requeue],[data-all-events],[data-mission-refresh]');
  if(!el)return;
  if(el.hasAttribute('data-mission-filter')){
    missionFilter=el.dataset.missionFilter;
    render();
    const q=document.querySelector('.mqueue');if(q){q.tabIndex=-1;q.focus({preventScroll:true})}
  }else if(el.hasAttribute('data-mission-back')){
    const q=document.querySelector('.mqueue');if(q){q.tabIndex=-1;q.focus({preventScroll:true});window.scrollTo({top:missionListScroll,behavior:'auto'})}
  }else if(el.hasAttribute('data-plan-node')){
    missionListScroll=window.scrollY;

    const tid=Number(el.dataset.planNode),task=S.mission_control.tasks.find(t=>t.id===tid);
    if(!task)return;
    missionChoice=task.mission_id;missionTaskChoice=tid;missionFilter='all';render();
    const inspector=$('#mission-inspector');
    if(inspector){inspector.setAttribute('tabindex','-1');inspector.focus();inspector.scrollIntoView({block:'start'})}
  }else if(el.hasAttribute('data-inspect-attempt')){
    const aid=Number(el.dataset.inspectAttempt);
    const a=S.mission_control.attempts.find(r=>r.id===aid&&r.task_id===missionTaskChoice);
    if(!a)return;
    inspectedRuns.set(a.task_id,a.id);render();
    document.querySelector('[data-inspect-attempt="'+aid+'"]')?.focus({preventScroll:true});
  }else if(el.hasAttribute('data-mtask')||el.hasAttribute('data-worker-task')){
    missionListScroll=window.scrollY;
    const fromWorker=el.hasAttribute('data-worker-task');
    missionTaskChoice=Number(el.dataset.mtask||el.dataset.workerTask);
    if(fromWorker)inspectedRuns.delete(missionTaskChoice);
    render();
    const inspector=$('#mission-inspector');
    if(matchMedia('(max-width:1100px)').matches&&inspector){inspector.setAttribute('tabindex','-1');inspector.focus();inspector.scrollIntoView({block:'start'})}
    else document.querySelector('['+(fromWorker?'data-worker-task':'data-mtask')+'="'+missionTaskChoice+'"]')?.focus({preventScroll:true});
  }else if(el.hasAttribute('data-requeue')){
    if(requeuePending)return;
    const id=Number(el.dataset.requeue), t=S.mission_control.tasks.find(t=>t.id===id);
    if(!t||!retryable(t)||!inBudget(t)||!confirm('Return this task to the queue? This does not start a worker.'))return;
    requeuePending=true;el.disabled=true;
    try{await act({action:'mission_requeue',task_id:id,attempt_id:t.current_attempt_id},'Task queued. No worker was started.')}
    catch(_){toast('Requeue not confirmed. Refresh before trying again.')}
    finally{requeuePending=false;if(view==='Missions')render()}
  }else if(el.hasAttribute('data-all-events')){showEvents=!showEvents;render();$('[data-all-events]')?.focus({preventScroll:true})}
  else await load();
});
