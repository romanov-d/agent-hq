/* ---------- overview / workspace cockpit ---------- */
const ovDate=(value,offset=0)=>{
  const d=new Date(value+'T12:00:00Z');d.setUTCDate(d.getUTCDate()+offset);
  return Number.isFinite(d.getTime())?d.toISOString().slice(0,10):'';
};
const ovDateLabel=value=>{
  const d=new Date(value+'T12:00:00Z');
  return Number.isFinite(d.getTime())?d.toLocaleDateString(undefined,{month:'short',day:'numeric',timeZone:'UTC'}):value;
};
const ovHeading=(glyph,title,extra='')=>'<div class="ov-section-head"><h2>'+icon(glyph,20)+esc(title)+'</h2>'+extra+'</div>';
const ovLink=(view,title)=>'<button class="ov-link" data-view="'+view+'">'+esc(title)+icon('arrow-right',16)+'</button>';
const ovEmpty=(title,copy)=>'<div class="ov-empty"><strong>'+esc(title)+'</strong>'+(copy?'<span>'+esc(copy)+'</span>':'')+'</div>';
const ovPriority=t=>Number.isInteger(t.priority)&&t.priority>=0&&t.priority<=3?t.priority:3;
function currentWork(tasks){
  const active=tasks.filter(t=>t.status==='doing');
  const decisions=tasks.filter(t=>t.status==='review'||t.status==='blocked');
  if(!active.length&&!decisions.length)return '';
  const row=(items,label,tone)=>{
    const task=items.slice().sort((a,b)=>ovPriority(a)-ovPriority(b)||a.id-b.id)[0];
    if(!task)return '';
    const owner=task.assignee||'Unassigned';
    const detail=task.blocked_by||[proj(task.project_id)?.name,owner].filter(Boolean).join(' · ');
    return '<button class="ov-now-item '+tone+'" data-overview-task="'+mid(task.id)+'">'
      +'<span class="ov-now-label">'+esc(label)+(items.length>1?' · '+items.length:'')+'</span>'
      +'<strong>'+esc(task.title)+'</strong><span class="ov-now-detail">'+esc(detail)+'</span>'
      +icon('arrow-right',18)+'</button>';
  };
  return '<section class="ov-now" aria-label="Current work"><h2>Up next</h2>'+row(decisions,'Needs a decision','decision')+
    row(active,'In progress','active')+'</section>';
}
function overviewTask(t){
  const p=proj(t.project_id), due=t.due, late=due&&due<S.today, state=Object.prototype.hasOwnProperty.call(TST,t.status)?t.status:'todo';
  return '<button class="ov-task" data-overview-task="'+mid(t.id)+'"><span class="ov-task-icon p'+ovPriority(t)+'">'+icon(ovPriority(t)===0?'warning':'list-checks',19)+'</span>'
    +'<span class="ov-task-info"><strong>'+esc(t.title)+'</strong><span class="ov-task-meta"><span class="ov-priority p'+ovPriority(t)+'">P'+ovPriority(t)+'</span>'
    +(p?'<span>'+esc(p.name)+'</span>':'<span>Inbox</span>')+(due?'<span class="'+(late?'over':'')+'">'+icon('clock',13)+(late?'Overdue · ':'')+esc(ovDateLabel(due))+'</span>':'')+'</span>'
    +(t.blocked_by?'<span class="ov-blocker">'+esc(t.blocked_by)+'</span>':'')+'</span>'+pill('s-'+state,TST[state])+icon('arrow-right',16)+'</button>';
}
function overviewMission(m,tasks){
  const own=tasks.filter(t=>t.mission_id===m.id), verified=own.filter(t=>t.proof_current===true).length, total=own.length;
  const statuses=own.map(effectiveStatus), state=total&&verified===total?'verified':['running','review','unproven','failed','expired','interrupted','blocked','queued'].find(x=>statuses.includes(x))||'queued';
  const pct=total?Math.floor(verified*100/total):0;
  return '<button class="ov-mission" data-overview-mission="'+mid(m.id)+'"><span class="ov-mission-name">'+icon('target',18)+'<strong>'+esc(m.title)+'</strong></span>'
    +mtStatus(state)+'<span class="ov-mini-progress"><i style="width:'+pct+'%"></i></span><span class="small muted num">'+verified+'/'+total+'</span>'+icon('arrow-right',15)+'</button>';
}
function overviewProject(p,openTasks,missionData){
  const projectTasks=openTasks.filter(t=>t.project_id===p.id), mids=new Set(missionData.missions.filter(m=>m.project_id===p.id).map(m=>m.id));
  const mtasks=missionData.tasks.filter(t=>mids.has(t.mission_id)), verified=mtasks.filter(t=>t.proof_current===true).length;
  return '<button class="ov-project" data-overview-project="'+mid(p.id)+'"><span class="ov-project-icon">'+icon('folder',21)+'</span><span class="ov-project-info"><strong>'+esc(p.name)+'</strong><span>'+esc(SECT[p.section]||'Project')+' · '+projectTasks.length+' open task'+(projectTasks.length===1?'':'s')+'</span></span>'
    +(mtasks.length?'<span class="ov-project-progress">'+icon('shield-check',16)+'<span class="num">'+verified+'/'+mtasks.length+'</span></span>':'')+icon('arrow-right',16)+'</button>';
}
function attentionInbox(data){
  const heading=ovHeading('warning','Attention inbox');
  const offline=document.getElementById('server-state')?.dataset.state==='offline';
  if(offline||!Array.isArray(data.tasks)||!Array.isArray(data.attempts)||!Array.isArray(data.evidence)){
    return '<section class="ov-section wb-attention" aria-label="Attention inbox">'+heading+ovEmpty('Attention state unavailable','Current status unconfirmed.')+'</section>';
  }
  const last=new Map((data.events||[]).filter(e=>e.task_id).map(e=>[e.task_id,e.created_at]));
  const ds=data.tasks||[], attempts=new Map((data.attempts||[]).map(r=>[r.id,r]));
  const proofs=new Map((data.evidence||[]).map(r=>[r.attempt_id,r]));
  const items=[];
  for(const t of ds){
    const a=attempts.get(t.current_attempt_id), p=proofs.get(t.current_attempt_id);
    const reason=t.lease_expired?'Lease expired':t.status==='running'&&a?.runtime?.health==='stale'?'Worker heartbeat stale':
      t.status==='failed'&&p?.passed===false&&p.sha===a?.checkpoint_sha?'Proof failed':
      t.status==='review'?'Awaiting proof':t.status==='verified'&&!t.proof_current?'Proof not current':
      ({blocked:'Blocked',interrupted:'Interrupted',failed:'Worker failed'})[t.status];
    const ts=t.lease_expired?a?.lease_expires_at:reason==='Worker heartbeat stale'?a.runtime?.last_ping_at:reason==='Proof failed'?p?.created_at:last.get(t.id);
    if(reason) items.push({title:t.title, reason, time:ts?stamp(ts):'Time not recorded', target:'data-overview-mission="'+mid(t.mission_id)+'" data-attention-task="'+mid(t.id)+'"'});
  }
  for(const t of S.tasks.filter(isOpen)){
    const reason=({blocked:'Blocked',review:'Needs review'})[t.status]||(t.due&&t.due<S.today?'Overdue':'');
    if(reason)items.push({title:t.title,reason,time:reason==='Overdue'?'Due '+t.due:t.created_at?'Created '+t.created_at:'Time not recorded',target:'data-overview-task="'+mid(t.id)+'"'});
  }
  const action={'Lease expired':'Inspect lease','Worker heartbeat stale':'Inspect worker','Proof failed':'Inspect checks',
    'Awaiting proof':'Review checkpoint','Needs review':'Review task','Proof not current':'Inspect checkpoint',
    'Blocked':'Inspect blocker','Overdue':'Open task','Interrupted':'Inspect attempt','Worker failed':'Inspect worker'};
  const order=['Lease expired','Proof failed','Proof not current','Worker heartbeat stale','Worker failed','Interrupted','Blocked','Overdue','Awaiting proof','Needs review'];
  items.sort((a,b)=>order.indexOf(a.reason)-order.indexOf(b.reason));
  const row=x=>{
    const tone=['Proof failed','Worker failed','Proof not current','Blocked'].includes(x.reason)?'failed':['Awaiting proof','Needs review'].includes(x.reason)?'review':'attention';
    return '<button class="ov-task ov-attention-row '+tone+'" '+x.target+'><span class="ov-task-icon">'+icon(tone==='review'?'shield-check':'warning',16)+'</span><span class="ov-task-info"><strong>'+esc(x.title)+'</strong><span class="ov-task-meta"><span class="ov-reason">'+esc(x.reason)+'</span><span> · '+esc(x.time)+'</span></span></span><span class="small muted wb-attention-action">'+esc(action[x.reason])+'</span>'+icon('arrow-right',15)+'</button>';
  };
  return '<section class="ov-section wb-attention" aria-label="Attention inbox">'+ovHeading('warning','Attention inbox','<span class="small muted">'+items.length+' items</span>')+(items.length?'<div class="ov-task-list">'+items.slice(0,8).map(row).join('')+'</div>'+(items.length>8?'<details><summary>Show '+(items.length-8)+' more</summary>'+items.slice(8).map(row).join('')+'</details>':''):ovEmpty('Nothing needs attention','As of last refresh.'))+'</section>';
}
const ovNum=n=>Number.isSafeInteger(n)&&n>=0?n.toLocaleString():'—';
const ovTokenLabels={native:'Native',legacy_import:'Legacy imports',provider_requests:'Provider requests',provider_aggregates:'Provider aggregates'};
function ovTokenValue(value){
  if(!/^[0-9]+$/.test(value||''))return '—';
  const n=BigInt(value);
  return n.toLocaleString();
}
function ovKpis(m,offline){
  const valid=!offline&&m&&typeof m==='object', sessions=valid?m.sessions:null;
  const tile=(kind,label,glyph,value,note,view=null)=>'<article class="ov-kpi" data-kpi="'+kind+'"><div class="ov-kpi-label">'+icon(glyph,18)+'<span>'+label+'</span></div><strong class="ov-kpi-number">'+esc(value)+'</strong><span class="ov-kpi-note">'+esc(note)+'</span>'+(view?ovLink(view,'Details'):'')+'</article>';
  const sources=valid&&m.usage_status==='recorded'&&Array.isArray(m.token_sources)?m.token_sources:[];
  const primary=sources.find(x=>x.known_tokens!==null);
  const other=sources.filter(x=>x!==primary);
  const tokenLabel=primary?(ovTokenLabels[primary.source]||'Recorded')+' · known subset':valid&&m.usage_status==='recorded'?(sources.length?'Token values unknown':'No usage recorded'):'Usage unavailable';
  const others=other.length?'<div class="ov-kpi-sources">'+other.map(x=>'<span>'+esc(ovTokenLabels[x.source]||'Other')+' <b>'+esc(ovTokenValue(x.known_tokens))+'</b></span>').join('')+'</div>':'';
  const tokens='<article class="ov-kpi" data-kpi="tokens"><div class="ov-kpi-label">'+icon('gauge',18)+'<span>Recorded tokens</span></div><strong class="ov-kpi-number">'+esc(ovTokenValue(primary?.known_tokens))+'</strong><span class="ov-kpi-note">'+esc(tokenLabel)+'</span>'+others+(sources.length>1?'<span class="ov-kpi-note">Sources may overlap</span>':'')+(sources.some(x=>x.missing_fields||x.withheld)?'<span class="ov-kpi-note">Incomplete observations</span>':'')+'</article>';
  return '<div class="ov-kpis" aria-label="Workspace overview metrics">'
    +tile('projects','Active projects','folder',ovNum(valid?m.active_projects:null),'Registered projects','Projects')
    +tile('tasks','Open tasks','list-checks',ovNum(valid?m.open_tasks:null),'Task register','Tasks')
    +tokens
    +tile('sessions','Recorded agent sessions','robot',ovNum(sessions?.records),sessions?ovNum(sessions.imported)+' imported · all providers':'Records unavailable','Agents')
    +tile('managed','Active agent runs','users',ovNum(valid?m.managed_attempts:null),valid&&Number.isSafeInteger(m.valid_claims)?ovNum(m.valid_claims)+' valid leases · attempts, not unique agents':'Runtime state unavailable','Missions')
    +'</div>';
}
function Overview(){
  const data=S.mission_control||{}, missions=data.missions||[], mtasks=data.tasks||[], attempts=data.attempts||[];
  const verified=mtasks.filter(t=>t.proof_current===true).length, total=mtasks.length, pct=total?Math.floor(verified*100/total):0;
  const claimMap=new Map(mtasks.filter(t=>t.status==='running').map(t=>[t.id,t]));
  const validClaims=attempts.filter(a=>a.status==='running'&&!a.lease_expired&&claimMap.get(a.task_id)?.current_attempt_id===a.id).length;
  const pendingProof=mtasks.filter(t=>t.status==='review').length, recovery=mtasks.filter(retryable).length;
  const openTasks=S.tasks.filter(isOpen), needs=openTasks.filter(t=>['blocked','review'].includes(t.status));
  const overdue=openTasks.filter(t=>t.due&&t.due<S.today), priorityTasks=openTasks.filter(t=>ovPriority(t)<=1);
  const taskOrder=t=>[t.status==='blocked'||t.status==='review'?0:t.due&&t.due<S.today?1:t.status==='doing'?2:3,ovPriority(t),t.due||'9999-12-31',t.id];
  const next=openTasks.slice().sort((a,b)=>{const A=taskOrder(a),B=taskOrder(b);for(let i=0;i<A.length;i++){if(A[i]<B[i])return -1;if(A[i]>B[i])return 1}return 0}).slice(0,6);
  const active=S.projects.filter(p=>p.status==='active');
  const week=ovDate(S.today,-6), done=S.tasks.filter(t=>t.status==='done'&&day(t.done_at)>=week&&day(t.done_at)<=S.today);
  const finished=done.filter(t=>!t.parent_id).length, finishedSubs=done.length-finished;
  const offline=document.getElementById('server-state')?.dataset.state==='offline';
  const overview=S.overview_metrics, historyState=offline?null:overview?.sessions;
  const series=Array.isArray(historyState?.daily)?historyState.daily:[];
  const days=series.map(x=>x.date),perDay=series.map(x=>x.starts), mx=Math.max(1,...perDay),starts=perDay.reduce((a,b)=>a+b,0);
  const openRecords=historyState?.open_records;
  const notes=S.entries.filter(e=>e.kind==='result').sort((a,b)=>String(b.ts||'').localeCompare(String(a.ts||''))||b.id-a.id).slice(0,4);
  const focusStats=[['Open tasks',openTasks.length,'list-checks',''],['Priority 0–1',priorityTasks.length,'target',priorityTasks.length?'attention':''],['Blocked / review',needs.length,'warning',needs.length?'attention':''],['Overdue',overdue.length,'clock',overdue.length?'attention':'']];
  const metrics='<div class="ov-focus-stats">'+focusStats.map(([label,n,glyph,tone])=>'<div class="ov-focus-stat '+tone+'">'+icon(glyph,19)+'<div><b>'+n+'</b><span>'+label+'</span></div></div>').join('')+'</div>';
  const hero='<div class="ov-hero"><div class="ov-hero-main"><div class="ov-hero-cap">'+icon('shield-check',20)+'<h2>Mission verification</h2>'+ovLink('Missions','Mission control')+'</div>'
    +(total?'<div class="ov-verified"><b>'+verified+'</b><span> / '+total+' tasks verified</span><strong>'+pct+'%</strong></div><div class="ov-track" role="progressbar" aria-label="Verified mission tasks" aria-valuenow="'+pct+'" aria-valuemin="0" aria-valuemax="100"><i style="width:'+pct+'%"></i></div>':'<div class="ov-verified-empty">No mission tasks yet</div>')
    +'<div class="ov-hero-foot"><span>'+missions.length+' mission'+(missions.length===1?'':'s')+'</span><span>'+validClaims+' valid lease'+(validClaims===1?'':'s')+'</span><span>'+pendingProof+' awaiting proof</span><span class="'+(recovery?'ov-warn':'')+'">'+recovery+(recovery===1?' needs':' need')+' attention</span></div></div>'
    +'<div class="ov-work-summary"><h2>Task register</h2>'+metrics+'<div class="ov-done">'+icon('check',17)+'<span><strong>'+finished+'</strong> top-level tasks completed · 7 days'+(finishedSubs?' · '+finishedSubs+' subtasks':'')+'</span></div></div></div>';
  const missionList=missions.length?'<section class="ov-section ov-mission-section">'+ovHeading('target','Missions','<span class="small muted">'+missions.length+' recorded</span>')+'<div class="ov-mission-list">'+missions.slice().sort(byIdDesc).slice(0,4).map(m=>overviewMission(m,mtasks)).join('')+'</div></section>':'';
  const queue='<section class="ov-section ov-queue">'+ovHeading('list-checks','Work queue',ovLink('Tasks','All tasks'))
    +(next.length?'<div class="ov-task-list">'+next.map(overviewTask).join('')+'</div>':ovEmpty('Nothing queued',''))+'</section>';
  const portfolio='<section class="ov-section ov-projects">'+ovHeading('folder','Active projects · '+active.length,ovLink('Projects','All projects'))
    +(active.length?'<div class="ov-project-list">'+active.slice(0,6).map(p=>overviewProject(p,openTasks,{missions,tasks:mtasks})).join('')+'</div>':ovEmpty('No active projects',''))+'</section>';
  const history='<section class="ov-section ov-session">'+ovHeading('robot','Agent session history',ovLink('Agents','Agent sessions'))
    +(historyState&&series.length?'<div class="ov-history-body'+(starts?' has-chart':'')+'"><div class="ov-session-summary"><div><b>'+ovNum(starts)+'</b><span>recorded starts · 30 days</span></div><div><b>'+ovNum(openRecords)+'</b><span>open records · all time</span></div></div>'
    +(starts?'<div class="ov-chart-group"><div class="ov-chart"><div class="ov-axis"><span>'+mx+'</span><span>0</span></div><div class="ov-bars" role="img" aria-label="Daily agent session starts across recorded providers: '+esc(days.map((d,i)=>d+': '+perDay[i]).join(', '))+'">'+days.map((d,i)=>'<i style="height:'+(perDay[i]/mx*100).toFixed(1)+'%" title="'+esc(d)+': '+perDay[i]+' starts"></i>').join('')+'</div></div><div class="ov-dates"><span>'+esc(ovDateLabel(days[0]))+'</span><span>'+esc(ovDateLabel(days[days.length-1]))+'</span></div></div>':'')+'</div>'
    +'<div class="ov-provider-summary">'+(historyState.providers||[]).map(x=>'<span>'+esc(x.provider)+' <b>'+ovNum(x.records)+'</b></span>').join('')+'</div>'
    +'<p class="ov-section-note">All providers recorded locally. Open records do not confirm running agents.</p>':ovEmpty('Session history unavailable','Current state unconfirmed.'))+'</section>';
  const journal='<section class="ov-section ov-journal">'+ovHeading('notebook','Recent result notes',ovLink('Journal','Open journal'))
    +(notes.length?'<div class="ov-note-list">'+notes.map(e=>{const p=proj(e.project_id);return '<article class="ov-note"><div class="ov-note-meta">'+esc(p?p.name:e.actor||'Journal')+'<span>'+esc(ago(e.ts))+'</span></div><p>'+esc(e.text.length>220?e.text.slice(0,220)+'…':e.text)+'</p></article>'}).join('')+'</div>':'<div class="ov-empty"><strong>No result notes</strong></div>')
    +'<p class="ov-section-note">Notes, not independent proof.</p></section>';
  return '<section class="overview"><div class="top"><div><h1>Overview</h1><p class="page-description">'+esc(new Date(S.today+'T12:00:00Z').toLocaleDateString(undefined,{weekday:'long',month:'long',day:'numeric',year:'numeric',timeZone:'UTC'}))+'</p></div></div>'
    +ovKpis(overview,offline)+'<div class="ov-layout">'+attentionInbox(data)+(offline?'':currentWork(openTasks))+(!S.projects.length?'<div class="wb-onboard"><button type="button" class="btn primary" data-workbench-import>Choose a Git project</button></div>':'')+hero+missionList+queue+portfolio+history+journal+'</div></section>';
}
document.addEventListener('click',e=>{
  if(e.target.closest('[data-workbench-import]')){if(typeof openProjectImport==='function')openProjectImport();else navigate('Projects');return}
  const task=e.target.closest('[data-overview-task]');if(task){openTask(Number(task.dataset.overviewTask));return}
  const project=e.target.closest('[data-overview-project]');if(project){openProject(Number(project.dataset.overviewProject));return}
  const mission=e.target.closest('[data-overview-mission]');if(mission){missionChoice=Number(mission.dataset.overviewMission);missionTaskChoice=Number(mission.dataset.attentionTask)||0;showEvents=false;document.querySelector('[data-view="Missions"]')?.click()}
});
function taskRow(t){const p=proj(t.project_id);
  return '<div class="row" data-task="'+t.id+'">'+pill('s-'+t.status,TST[t.status])+'<span class="t">'+esc(t.title)+'</span>'
    +(t.blocked_by?'<span class="small over">'+esc(t.blocked_by.slice(0,40))+'</span>':'')
    +dueTag(t)+(p?'<span class="small faint">'+esc(p.name)+'</span>':'')+av(t.assignee)+'</div>'}
function entryHtml(e){const p=proj(e.project_id);
  return '<div class="entry"><div class="h">'+pill('k-'+e.kind,e.kind)+'<span>'+esc(e.actor)+'</span>'
    +(p?'<span data-proj="'+p.id+'" style="cursor:pointer;color:var(--ink-3)">'+esc(p.name)+'</span>':'')
    +'<span style="margin-left:auto">'+ago(e.ts)+'</span></div><div class="x">'+esc(e.text.length>420?e.text.slice(0,420)+'…':e.text)+'</div></div>'}
