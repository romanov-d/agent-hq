/* ---------- mission control / local execution ledger ---------- */
let missionChoice=0, missionTaskChoice=0, showEvents=false, requeuePending=false;
const inspectedRuns=new Map(), openedRunDetails=new Set();
const MSTATUS={queued:'Queued',running:'Running',review:'In review',verified:'Verified',
  unproven:'Proof not current',interrupted:'Interrupted',failed:'Failed',blocked:'Blocked',expired:'Lease expired',stale:'Heartbeat stale'};
const byIdDesc=(a,b)=>b.id-a.id;
const effectiveStatus=t=>t.status==='verified'&&t.proof_current===false?'unproven':t.status==='running'&&t.lease_expired===true?'expired':t.status;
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
function taskInspector(t, attempts, proofs){
  if(!t)return noRows('Add a task to inspect its attempts and proof.');
  const current=attempts.find(a=>a.id===inspectedRuns.get(t.id))||attempts.find(a=>a.id===t.current_attempt_id);
  const runTabs=attempts.length>1?'<div class="run-choices" role="group" aria-label="Inspect attempt">'+attempts.map(a=>'<button type="button" class="btn" data-inspect-attempt="'+mid(a.id)+'" aria-pressed="'+(a===current)+'">Attempt #'+mid(a.id)+'</button>').join('')+'</div>':'';
  const live=attempts.find(a=>a.id===t.current_attempt_id);
  const historical=current&&current.id!==t.current_attempt_id;
  const inspectedStatus=current&&!historical&&current.status==='verified'&&t.proof_current!==true?'unproven':current?displayAttemptStatus(current):'queued';
  const title=missionHeading('list-checks','Task inspector','<span class="num muted small">#'+mid(t.id)+'</span>')
    +'<div class="inspect-title"><h3>'+esc(t.title)+'</h3>'+mtStatus(effectiveStatus(t)==='running'&&live?displayAttemptStatus(live):effectiveStatus(t))+'</div>';
  const depends=t.depends_on||[];
  const items=(current?[current]:[]).map(a=>{
    const sha=shortSha(a.checkpoint_sha);
    return '<div class="record attempt"><div class="rowhead"><b>Attempt #'+mid(a.id)+'</b>'+(historical?'<span class="tag">Historical · '+esc(MSTATUS[displayAttemptStatus(a)]||'Unknown')+'</span>':mtStatus(inspectedStatus))+'</div>'
      +runtimeDetails(a)+'<div class="record-detail">'+esc(a.owner||'Unassigned')+(a.worktree_name?' · '+esc(a.worktree_name):'')+'</div>'
      +'<div class="record-detail">'+(sha?'<code title="'+esc(a.checkpoint_sha)+'">'+sha+'</code> · <a target="_blank" rel="noopener" title="Open checkpoint review in a new tab" href="/review/'+mid(a.id)+'">Review packet &amp; diff</a>':'No checkpoint')+(effectiveStatus(a)==='running'&&a.lease_expires_at?' · Lease until '+esc(stamp(a.lease_expires_at)):'')+'</div></div>';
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
  const recovery=retryable(t)?'<div class="chunk recovery-panel"><div class="label">'+icon('warning',16)+'Recovery</div>'+(effectiveStatus(t)==='expired'?'<div class="record">The lease has expired. The worker may still be alive; requeue fences the old attempt and does not start a new process.</div>':'')+'<div class="record">'+(inBudget(t)
    ?remaining+' attempt'+(remaining===1?'':'s')+' left. Requeue only; a worker must claim the next attempt.</div><button class="btn primary recover" data-requeue="'+mid(t.id)+'"'+(requeuePending?' disabled':'')+'>Requeue task</button>'
    :'Attempt limit reached. No more retries are available.</div>')+'</div>':'';
  const controls=current?'<div class="chunk"><div class="rowhead"><h4>'+icon('list-checks',17)+'Run handoff</h4>'
    +'<a class="btn" data-run-export="'+mid(current.id)+'" href="/api/handoff/'+mid(t.id)+'/'+mid(current.id)+'" download="agent-hq-run-'+mid(current.id)+'.json">Download JSON</a></div>'
    +'<div class="small muted">Exact checkpoint, proof and redacted events.</div>'
    +(current.status==='running'&&!current.lease_expired&&current.runtime?.handle&&!current.runtime.ended_at?'<div class="record">Stop from the registered project:</div><code>agent-hq mission cancel '+mid(t.id)+' --attempt '+mid(current.id)+'</code>':'')+'</div>':'';
  const runSection=current?'<div class="chunk"><h4>'+icon('clock',17)+'Run inspector</h4>'+runTabs+'<details data-run-details="'+mid(current.id)+'"'+(openedRunDetails.has(current.id)?' open':'')+'><summary data-run-summary="'+mid(current.id)+'">Attempt #'+mid(current.id)+' · '+(historical?'Historical · ':'')+esc(MSTATUS[inspectedStatus]||'Unknown')+'</summary>'+items+'</details></div>':'';
  return title+recovery+runSection+controls+(depends.length?'<div class="record dependency">Depends on '+depends.map(id=>'#'+mid(id)).join(', ')+'</div>':'')
    +'<div class="chunk"><div class="rowhead"><h4>'+icon('shield-check',17)+'Verification evidence</h4><span class="small muted">'+(Number(t.check_count)||0)+' configured check'+(Number(t.check_count)===1?'':'s')+'</span></div><div class="small muted">Mission verification covers declared checks. A review packet may also require other evidence.</div>'
    +(proofRows||noRows(current&&current.checkpoint_sha?'Checkpoint saved. No check result has been recorded.':'No evidence yet. A checkpoint alone is not proof.'))+'</div>'
    +(current?'':noRows('No attempt has been claimed.'));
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
    }).join('')+'</div>':noRows('No current worker claims. Queued work has not been claimed, or all attempts have ended.'))
    +'<div class="lease-note small muted">Observed '+esc(stamp(observed))+'. A valid lease is not proof that a process is alive.</div></section>';
}
function Missions(){
  const data=S.mission_control;
  const missions=data&&data.missions||[];
  const m=missions.find(x=>x.id===missionChoice)||missions.slice().sort(byIdDesc)[0];
  const options=missions.map(x=>'<option value="'+mid(x.id)+'"'+(m&&x.id===m.id?' selected':'')+'>'+esc(x.title)+'</option>').join('');
  const head='<div class="top"><div><h1>Mission control</h1><p class="page-description">Local execution ledger</p></div><div class="tools">'
    +(missions.length>1?'<select id="mission-switch" aria-label="Select mission">'+options+'</select>':'')
    +'<button class="btn" data-mission-refresh>'+icon('arrows-clockwise',16)+'Refresh</button></div></div>';
  if(!m)return '<section class="mc">'+head+'<div class="box"><h2>No missions yet</h2>'+noRows('Create a mission with the Agent HQ CLI or MCP tools. Tasks, checkpoints and verified results appear here as work is recorded.')+'</div></section>';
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
  const quads=[['Queued',count(t=>t.status==='queued'),'list-checks','neutral'],['Running',count(t=>effectiveStatus(t)==='running'),'robot','running'],['Awaiting proof',count(t=>t.status==='review'),'shield-check','review'],['Needs attention',count(retryable),'warning','attention']];
  const cards='<div class="quads">'+quads.map(([label,n,glyph,tone])=>'<div class="metric '+tone+'"><span class="metric-icon">'+icon(glyph,19)+'</span><span class="metric-body"><b>'+n+'</b><span>'+label+'</span></span></div>').join('')+'</div>';
  const hero='<div class="mhero"><div class="hero-content"><div class="hero-title"><div class="eyebrow">Mission '+String(mid(m.id)).padStart(3,'0')+'</div><h2>'+esc(m.title)+'</h2><div class="line small">'+mtStatus(overall)+(project?'<span class="hero-project">'+icon('folder',15)+esc(project.name)+'</span>':'')+'</div></div>'
    +'<div class="gauge"><div class="rowhead"><span class="gauge-label">'+icon('shield-check',17)+'Verified work</span><span class="small strong">'+verified+' of '+total+' verified</span></div><div class="progresscount">'+pct+'<span>%</span></div><div class="track" role="progressbar" aria-label="Verified tasks" aria-valuenow="'+pct+'" aria-valuemin="0" aria-valuemax="100"><i style="width:'+pct+'%"></i></div>'
    +'<span class="small muted">Passed checks on recorded commits</span></div></div>'+cards+'</div>';
  const queue=tasks.map(t=>'<button class="mrow'+(selected(t.id)?' selected':'')+'" data-mtask="'+mid(t.id)+'" aria-pressed="'+Boolean(selected(t.id))+'"><span><strong>'+esc(t.title)+'</strong><span class="small muted"><span class="num">#'+mid(t.id)+'</span> · '+Number(t.attempt_count||0)+'/'+Number(t.max_attempts||0)+' attempts</span></span>'+mtStatus(effectiveStatus(t))+'</button>').join('');
  const columns='<div class="mcols"><section class="box mqueue">'+missionHeading('list-checks','Task queue','<span class="num small muted">'+total+' task'+(total===1?'':'s')+'</span>')+'<div class="queue">'+(queue||noRows('No tasks in this mission.'))+'</div></section>'
    +'<section class="box inspector" id="mission-inspector" aria-label="Task inspector">'+taskInspector(active,attempts.filter(a=>selected(a.task_id)).sort(byIdDesc),proofs.filter(p=>selected(p.task_id)).sort(byIdDesc))+'</section>';
  const events=(showEvents?history:history.slice(0,7)).map(e=>'<li class="event"><i class="ball"></i><b>'+esc(String(e.kind||'Event').replace(/[._-]/g,' '))+(e.status?' · '+esc(MSTATUS[e.status]||''):typeof e.passed==='boolean'?(e.passed?' · passed':' · failed'):'')+(e.sha?' · '+esc(shortSha(e.sha)):'')+(Number.isInteger(e.exit_code)?' · '+(e.exit_code<0?'signal '+(-e.exit_code):'exit '+e.exit_code):'')+'</b><span class="evtask muted">'+(mid(e.task_id)?'Task #'+mid(e.task_id):'Mission')+(mid(e.attempt_id)?' · attempt #'+mid(e.attempt_id):'')+'</span><time>'+esc(stamp(e.created_at))+'</time></li>').join('');
  const timeline='<section class="box timeline">'+missionHeading('clock','Activity timeline','<span class="small muted">Newest first · '+history.length+' events'+(history.length?' · last '+esc(stamp(history[0].created_at)):'')+'</span>')
    +(events?'<ol>'+events+'</ol>':noRows('No events recorded.'))+(history.length>7?'<button class="btn" data-all-events>'+(showEvents?'Show fewer':'Show all events')+'</button>':'')+'</section>';
  return '<section class="mc">'+head+hero+workerClaims(tasks,attempts,data.observed_at,selected)+columns+timeline+'</div></section>';
}
document.addEventListener('toggle',e=>{
  if(!e.target.matches?.('[data-run-details]')||!e.target.isConnected)return;
  const id=Number(e.target.dataset.runDetails);
  if(e.target.open)openedRunDetails.add(id);else openedRunDetails.delete(id);
},true);
document.addEventListener('change',e=>{
  if(e.target.id==='mission-switch'){missionChoice=Number(e.target.value);missionTaskChoice=0;showEvents=false;render();$('#mission-switch')?.focus()}
});
document.addEventListener('click',async e=>{
  const el=e.target.closest('[data-mtask],[data-worker-task],[data-inspect-attempt],[data-requeue],[data-all-events],[data-mission-refresh]');
  if(!el)return;
  if(el.hasAttribute('data-inspect-attempt')){
    const aid=Number(el.dataset.inspectAttempt);
    const a=S.mission_control.attempts.find(r=>r.id===aid&&r.task_id===missionTaskChoice);
    if(!a)return;
    inspectedRuns.set(a.task_id,a.id);render();
    document.querySelector('[data-inspect-attempt="'+aid+'"]')?.focus({preventScroll:true});
  }else if(el.hasAttribute('data-mtask')||el.hasAttribute('data-worker-task')){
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
