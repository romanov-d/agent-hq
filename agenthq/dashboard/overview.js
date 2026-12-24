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
const ovEmpty=(title,copy)=>'<div class="ov-empty"><strong>'+esc(title)+'</strong><span>'+esc(copy)+'</span></div>';
const ovPriority=t=>Number.isInteger(t.priority)&&t.priority>=0&&t.priority<=3?t.priority:3;
function overviewTask(t){
  const p=proj(t.project_id), due=t.due, late=due&&due<S.today, state=Object.prototype.hasOwnProperty.call(TST,t.status)?t.status:'todo';
  return '<button class="ov-task" data-overview-task="'+mid(t.id)+'"><span class="ov-task-icon p'+ovPriority(t)+'">'+icon(ovPriority(t)===0?'warning':'list-checks',19)+'</span>'
    +'<span class="ov-task-info"><strong>'+esc(t.title)+'</strong><span class="ov-task-meta"><span class="ov-priority p'+ovPriority(t)+'">P'+ovPriority(t)+'</span>'
    +(p?'<span>'+esc(p.name)+'</span>':'<span>Inbox</span>')+(due?'<span class="'+(late?'over':'')+'">'+icon('clock',13)+(late?'Overdue · ':'')+esc(ovDateLabel(due))+'</span>':'')+'</span>'
    +(t.blocked_by?'<span class="ov-blocker">'+esc(t.blocked_by)+'</span>':'')+'</span>'+pill('s-'+state,TST[state])+icon('arrow-right',16)+'</button>';
}
function overviewMission(m,tasks){
  const own=tasks.filter(t=>t.mission_id===m.id), verified=own.filter(t=>t.status==='verified').length, total=own.length;
  const statuses=own.map(effectiveStatus), state=total&&verified===total?'verified':['running','review','failed','expired','interrupted','blocked','queued'].find(x=>statuses.includes(x))||'queued';
  const pct=total?Math.floor(verified*100/total):0;
  return '<button class="ov-mission" data-overview-mission="'+mid(m.id)+'"><span class="ov-mission-name">'+icon('target',18)+'<strong>'+esc(m.title)+'</strong></span>'
    +mtStatus(state)+'<span class="ov-mini-progress"><i style="width:'+pct+'%"></i></span><span class="small muted num">'+verified+'/'+total+'</span>'+icon('arrow-right',15)+'</button>';
}
function overviewProject(p,openTasks,missionData){
  const projectTasks=openTasks.filter(t=>t.project_id===p.id), mids=new Set(missionData.missions.filter(m=>m.project_id===p.id).map(m=>m.id));
  const mtasks=missionData.tasks.filter(t=>mids.has(t.mission_id)), verified=mtasks.filter(t=>t.status==='verified').length;
  return '<button class="ov-project" data-overview-project="'+mid(p.id)+'"><span class="ov-project-icon">'+icon('folder',21)+'</span><span class="ov-project-info"><strong>'+esc(p.name)+'</strong><span>'+esc(SECT[p.section]||'Project')+' · '+projectTasks.length+' open task'+(projectTasks.length===1?'':'s')+'</span></span>'
    +(mtasks.length?'<span class="ov-project-progress">'+icon('shield-check',16)+'<span class="num">'+verified+'/'+mtasks.length+'</span></span>':'')+icon('arrow-right',16)+'</button>';
}
function Overview(){
  const data=S.mission_control||{}, missions=data.missions||[], mtasks=data.tasks||[], attempts=data.attempts||[];
  const verified=mtasks.filter(t=>t.status==='verified').length, total=mtasks.length, pct=total?Math.floor(verified*100/total):0;
  const claimMap=new Map(mtasks.filter(t=>t.status==='running').map(t=>[t.id,t]));
  const validClaims=attempts.filter(a=>a.status==='running'&&!a.lease_expired&&claimMap.get(a.task_id)?.current_attempt_id===a.id).length;
  const pendingProof=mtasks.filter(t=>t.status==='review').length, recovery=mtasks.filter(retryable).length;
  const openTasks=S.tasks.filter(isOpen), needs=openTasks.filter(t=>['blocked','review'].includes(t.status));
  const overdue=openTasks.filter(t=>t.due&&t.due<S.today), priorityTasks=openTasks.filter(t=>ovPriority(t)<=1);
  const taskOrder=t=>[t.status==='blocked'||t.status==='review'?0:t.due&&t.due<S.today?1:2,ovPriority(t),t.due||'9999-12-31',t.id];
  const next=openTasks.slice().sort((a,b)=>{const A=taskOrder(a),B=taskOrder(b);for(let i=0;i<A.length;i++){if(A[i]<B[i])return -1;if(A[i]>B[i])return 1}return 0}).slice(0,6);
  const active=S.projects.filter(p=>p.status==='active');
  const week=ovDate(S.today,-6), done=S.tasks.filter(t=>t.status==='done'&&day(t.done_at)>=week&&day(t.done_at)<=S.today);
  const finished=done.filter(t=>!t.parent_id).length, finishedSubs=done.length-finished;
  const days=Array.from({length:30},(_,i)=>ovDate(S.today,i-29));
  const sessions=S.sessions.filter(s=>s.provider==='codex'), perDay=days.map(d=>sessions.filter(s=>day(s.started_at)===d).length);
  const mx=Math.max(1,...perDay), starts=perDay.reduce((a,b)=>a+b,0), openRecords=sessions.filter(s=>!s.ended_at).length;
  const notes=S.entries.filter(e=>e.kind==='result').sort((a,b)=>String(b.ts||'').localeCompare(String(a.ts||''))||b.id-a.id).slice(0,4);
  const focusStats=[['Open tasks',openTasks.length,'list-checks',''],['Priority 0–1',priorityTasks.length,'target',''],['Blocked / review',needs.length,'warning','attention'],['Overdue',overdue.length,'clock','attention']];
  const metrics='<div class="ov-focus-stats">'+focusStats.map(([label,n,glyph,tone])=>'<div class="ov-focus-stat '+tone+'">'+icon(glyph,19)+'<div><b>'+n+'</b><span>'+label+'</span></div></div>').join('')+'</div>';
  const hero='<div class="ov-hero"><div class="ov-hero-main"><div class="ov-hero-cap">'+icon('shield-check',20)+'<h2>Mission verification</h2>'+ovLink('Missions','Mission control')+'</div>'
    +(total?'<div class="ov-verified"><b>'+verified+'</b><span> / '+total+' tasks verified</span><strong>'+pct+'%</strong></div><div class="ov-track" role="progressbar" aria-label="Verified mission tasks" aria-valuenow="'+pct+'" aria-valuemin="0" aria-valuemax="100"><i style="width:'+pct+'%"></i></div>':'<div class="ov-verified-empty">No mission tasks yet</div>')
    +'<div class="ov-hero-foot"><span>'+missions.length+' mission'+(missions.length===1?'':'s')+'</span><span>'+validClaims+' valid lease'+(validClaims===1?'':'s')+'</span><span>'+pendingProof+' awaiting proof</span><span class="'+(recovery?'ov-warn':'')+'">'+recovery+(recovery===1?' needs':' need')+' attention</span></div></div>'
    +'<div class="ov-work-summary"><h2>Task register</h2>'+metrics+'<div class="ov-done">'+icon('check',17)+'<span><strong>'+finished+'</strong> top-level tasks completed in the last 7 calendar days'+(finishedSubs?' · '+finishedSubs+' subtasks':'')+'</span></div></div></div>';
  const missionList=missions.length?'<section class="ov-section ov-mission-section">'+ovHeading('target','Missions','<span class="small muted">'+missions.length+' recorded</span>')+'<div class="ov-mission-list">'+missions.slice().sort(byIdDesc).slice(0,4).map(m=>overviewMission(m,mtasks)).join('')+'</div></section>':'';
  const queue='<section class="ov-section ov-queue">'+ovHeading('list-checks','Work queue',ovLink('Tasks','All tasks'))
    +(next.length?'<p class="ov-section-note">Blocked and review tasks first, then overdue and priority.</p><div class="ov-task-list">'+next.map(overviewTask).join('')+'</div>':ovEmpty('Nothing queued','Open, blocked and review tasks will appear here.'))+'</section>';
  const portfolio='<section class="ov-section ov-projects">'+ovHeading('folder','Active projects',ovLink('Projects','All projects'))
    +'<p class="ov-section-note">'+active.length+' active '+(active.length===1?'project':'projects')+' · task counts from the workspace.</p>'
    +(active.length?'<div class="ov-project-list">'+active.slice(0,6).map(p=>overviewProject(p,openTasks,{missions,tasks:mtasks})).join('')+'</div>':ovEmpty('No active projects','Registered active projects will appear here.'))+'</section>';
  const history='<section class="ov-section ov-session">'+ovHeading('robot','Codex session history',ovLink('Agents','Agent sessions'))
    +'<div class="ov-session-summary"><div><b>'+starts+'</b><span>starts in the last 30 days</span></div><div><b>'+openRecords+'</b><span>open session records</span></div></div>'
    +'<div class="ov-chart"><div class="ov-axis"><span>'+mx+'</span><span>0</span></div><div class="ov-bars" role="img" aria-label="Daily Codex session starts: '+esc(days.map((d,i)=>d+': '+perDay[i]).join(', '))+'">'+days.map((d,i)=>'<i style="height:'+(perDay[i]/mx*100).toFixed(1)+'%" title="'+esc(d)+': '+perDay[i]+' starts"></i>').join('')+'</div></div><div class="ov-dates"><span>'+esc(ovDateLabel(days[0]))+'</span><span>'+esc(ovDateLabel(days[29]))+'</span></div>'
    +'<p class="ov-section-note">Latest 200 session records across providers. An open record does not establish a running process.</p></section>';
  const journal='<section class="ov-section ov-journal">'+ovHeading('notebook','Recent result notes',ovLink('Journal','Open journal'))
    +(notes.length?notes.map(e=>{const p=proj(e.project_id);return '<article class="ov-note"><div class="ov-note-meta">'+esc(p?p.name:e.actor||'Journal')+'<span>'+esc(ago(e.ts))+'</span></div><p>'+esc(e.text.length>220?e.text.slice(0,220)+'…':e.text)+'</p></article>'}).join(''):'<div class="ov-empty"><strong>No result notes</strong><span>Notes recorded in your journal will appear here.</span></div>')
    +'<p class="ov-section-note">Journal entries are recorded notes, not independent proof.</p></section>';
  return '<section class="overview"><div class="top"><div><h1>Overview</h1><p class="page-description">'+esc(new Date(S.today+'T12:00:00Z').toLocaleDateString(undefined,{weekday:'long',month:'long',day:'numeric',year:'numeric',timeZone:'UTC'}))+'</p></div></div>'
    +hero+missionList+'<div class="ov-grid">'+queue+portfolio+history+journal+'</div></section>';
}
document.addEventListener('click',e=>{
  const task=e.target.closest('[data-overview-task]');if(task){openTask(Number(task.dataset.overviewTask));return}
  const project=e.target.closest('[data-overview-project]');if(project){openProject(Number(project.dataset.overviewProject));return}
  const mission=e.target.closest('[data-overview-mission]');if(mission){missionChoice=Number(mission.dataset.overviewMission);missionTaskChoice=0;showEvents=false;document.querySelector('[data-view="Missions"]')?.click()}
});
function taskRow(t){const p=proj(t.project_id);
  return '<div class="row" data-task="'+t.id+'">'+pill('s-'+t.status,TST[t.status])+'<span class="t">'+esc(t.title)+'</span>'
    +(t.blocked_by?'<span class="small over">'+esc(t.blocked_by.slice(0,40))+'</span>':'')
    +dueTag(t)+(p?'<span class="small faint">'+esc(p.name)+'</span>':'')+av(t.assignee)+'</div>'}
function entryHtml(e){const p=proj(e.project_id);
  return '<div class="entry"><div class="h">'+pill('k-'+e.kind,e.kind)+'<span>'+esc(e.actor)+'</span>'
    +(p?'<span data-proj="'+p.id+'" style="cursor:pointer;color:var(--ink-3)">'+esc(p.name)+'</span>':'')
    +'<span style="margin-left:auto">'+ago(e.ts)+'</span></div><div class="x">'+esc(e.text.length>420?e.text.slice(0,420)+'…':e.text)+'</div></div>'}
