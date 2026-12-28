/* ---------- workspace ---------- */
let workspaceProjectQuery = '';
let workspaceShowLost = false;
let workspaceReturnFocus = null;

function wsSearch(value, field, assign){
  assign(value);
  clearTimeout(window._workspaceSearchTimer);
  window._workspaceSearchTimer = setTimeout(()=>{
    const old = document.getElementById(field);
    const start = old?.selectionStart, end = old?.selectionEnd;
    render();
    const input = document.getElementById(field);
    if(input && old === document.activeElement){input.focus();}
    else if(input && document.activeElement === document.body){input.focus();}
    if(input && typeof start === 'number') input.setSelectionRange(start,end);
  },160);
}
function wsOption(value, label, current){
  return `<option value="${esc(value)}"${String(current??'')===String(value)?' selected':''}>${esc(label)}</option>`;
}
function wsMetrics(items){
  return `<div class="ws-metrics" aria-label="Recorded summary">${items.map(([name,value,detail,ic])=>`<div class="ws-metric"><div class="ws-metric-label">${icon(ic,15)}<span>${esc(name)}</span></div><div class="ws-metric-value">${value}</div>${detail?`<div class="ws-metric-detail">${esc(detail)}</div>`:''}</div>`).join('')}</div>`;
}
function wsEmpty(title,detail,ic='folder'){
  return `<div class="ws-empty">${icon(ic,28)}<strong>${esc(title)}</strong>${detail?`<span>${esc(detail)}</span>`:''}</div>`;
}
function wsStatus(st,label){return `<span class="ws-state ws-state-${esc(st)}"><i></i>${esc(label)}</span>`;}

/* ---------- projects ---------- */
function Projects(){
  const pref=pickerPrefs();
  const all=S.projects.filter(p=>showArchived||p.status!=='archive');
  const count=k=>all.filter(p=>k==='all'||p.section===k).length;
  const q=workspaceProjectQuery.trim().toLowerCase();
  const visible=all.filter(p=>(pref.mode==="all"||(pref.mode==="favorites"?pref.favorites:pref.recent).includes(p.scope_token))&&(psec==='all'||p.section===psec)&&(!q||[p.name,p.summary,p.client,p.path].some(v=>String(v||'').toLowerCase().includes(q))));
  if(pref.mode==='recent')visible.sort((a,b)=>pref.recent.indexOf(a.scope_token)-pref.recent.indexOf(b.scope_token));
  const groups=[['active','Active'],['paused','Paused'],['done','Completed'],['archive','Archived']];
  const card=p=>{
    const tasks=S.tasks.filter(t=>t.project_id===p.id&&isOpen(t));
    const op=tasks.length,par=p.parent_id?proj(p.parent_id):null;
    const counts=['todo','doing','review','blocked'].map(state=>tasks.filter(t=>t.status===state).length);
    const summary=counts.map((n,i)=>n+' '+['to do','in progress','in review','blocked'][i]).join(', ');
    return `<article class="card pc ws-project-row" data-proj="${p.id}" role="button" tabindex="0" aria-label="Open project ${esc(p.name)}">
      <div class="ws-project-heading">${window.HQProjectIdentity?HQProjectIdentity.markup(p,18,'ws-project-symbol',true):'<span class="ws-project-symbol">'+icon('folder',18)+'</span>'}<div class="ws-project-name"><div class="nm">${esc(p.name)}</div><div class="ws-project-sub">${esc(SECT[p.section]||p.section||'Other')}${p.kind==='client'?` · ${esc(p.client||'Client work')}`:' · Own product'}${par?` · Part of ${esc(par.name)}`:''}</div>
      </div></div>
      <div class="project-load">
        <div class="load-track" role="img" aria-label="${summary}" title="${summary}">${counts.map((n,i)=>n?`<i class="load-${i}" style="flex:${n}"></i>`:'').join('')}</div>
        <div class="load-numbers"><strong>${op} open ${op===1?'task':'tasks'}</strong><span>${counts[3]?counts[3]+' blocked':counts[2]?counts[2]+' in review':counts[1]?counts[1]+' in progress':''}</span></div>
      </div>
      <div class="ws-project-foot">${wsStatus(p.status,groups.find(g=>g[0]===p.status)?.[1]||p.status)}<span>Updated ${esc(ago(p.updated_at)||'—')}</span></div>
      <span class="ws-project-arrow">${icon('arrow-right',16)}</span></article>`;
  };
  const active=S.projects.filter(p=>p.status==='active').length,paused=S.projects.filter(p=>p.status==='paused').length,done=S.projects.filter(p=>p.status==='done').length;
  const openCount=S.tasks.filter(t=>isOpen(t)&&all.some(p=>p.id===t.project_id)).length;
  return `<section class="workspace ws-projects">
    <div class="top ws-project-top"><h1>Projects</h1><div class="ws-project-actions"><label class="ws-toggle"><input type="checkbox" ${showArchived?'checked':''} onchange="pickerFilter('archived',this.checked)"><span>Show archived</span></label>${pickerForm()}</div></div>
    ${S.projects.length ? wsMetrics([['Active',active,'','folder'],['Open tasks',openCount,'','list-checks'],['Paused',paused,'','clock'],['Completed',done,'','check']]) : ''}
    <div class="ws-project-controls">${pickerButtons()}
    <div class="ws-project-toolbar"><div class="ws-search"><label class="ws-sr" for="workspace-project-search">Search projects</label><input id="workspace-project-search" type="search" value="${esc(workspaceProjectQuery)}" placeholder="Search projects…" oninput="wsSearch(this.value,this.id,v=>{workspaceProjectQuery=v;pickerSave({query:v})})"></div><div class="ws-result-count">${visible.length} ${visible.length===1?'project':'projects'}</div></div></div>
    <div class="project-directory"><div class="tabs2 ws-tabs ws-section-tabs" role="group" aria-label="Project sections">${[['all','All projects'],...Object.entries(SECT)].filter(([k])=>k==='all'||count(k)||psec===k).map(([k,n])=>`<button type="button" class="${psec===k?'on':''}" aria-pressed="${psec===k}" onclick="pickerFilter('section','${k}')">${n}<span>${count(k)}</span></button>`).join('')}</div>
    <div class="project-results">${(pref.mode==='recent'?[['recent','Recently opened']]:groups).map(([st,n])=>{const g=st==='recent'?visible:visible.filter(p=>p.status===st);return g.length?`<div class="grp"><h2>${n}</h2><span class="ws-group-count">${g.length}</span></div><div class="grid pgrid">${g.map(card).join('')}</div>`:'';}).join('')}
    ${visible.length?'':all.length?wsEmpty('No projects match',''):wsEmpty('No projects yet','')}</div></div>
    </section>`;
}

/* ---------- tasks ---------- */
function filtered(project=F.project){
  const q=F.q.trim().toLowerCase();
  return S.tasks.filter(t=>(!project||t.project_id===+project)&&(!F.assignee||(t.assignee||'none')===F.assignee)
    &&(!q||[t.title,t.body,t.tags].some(v=>String(v||'').toLowerCase().includes(q))));
}
function toggleCompact(button){
  const compact=button.getAttribute('aria-pressed')!=='true';
  button.setAttribute('aria-pressed',String(compact));
  button.closest('.ws-tasks').classList.toggle('compact',compact);
  localStorage.setItem('agent-hq.compact',String(compact));
}
function Tasks(scope=null){
  const compact=localStorage.getItem('agent-hq.compact')==='true';
  pickerPrefs();
  const project=scope?String(scope.id):F.project;
  const people=[...new Set(S.tasks.filter(t=>!scope||t.project_id===scope.id).map(t=>t.assignee).filter(Boolean))].sort();
  const visible=filtered(project),openCount=visible.filter(isOpen).length;
  const available=S.projects.filter(p=>p.status!=='archive'||p.id===+F.project);
  const bar=`<div class="filters ws-task-filters"><div class="seg" role="group" aria-label="Task view">${['Board','List'].map(m=>`<button type="button" class="${taskMode===m?'on':''}" aria-pressed="${taskMode===m}" onclick="taskMode='${m}';localStorage.setItem('agent-hq.taskMode',taskMode);render()">${icon(m==='Board'?'squares-four':'list',17)} ${m}</button>`).join('')}</div>
    ${scope?'':`<div class="ws-filter"><label for="workspace-task-project">Project</label><select id="workspace-task-project" data-hq-picker data-hq-projects onchange="pickerSelectBoard(this.value,false)">${wsOption('','All projects',F.project)}${available.map(p=>wsOption(p.id,p.name,F.project)).join('')}</select></div>`}
    <div class="ws-filter"><label for="workspace-task-assignee">Assignee</label><select id="workspace-task-assignee" data-hq-picker data-hq-search onchange="F.assignee=this.value;render()">${wsOption('','Anyone',F.assignee)}${wsOption('none','Unassigned',F.assignee)}${people.map(a=>wsOption(a,a,F.assignee)).join('')}</select></div>
    <div class="ws-search"><label class="ws-sr" for="workspace-task-search">Search tasks</label><input id="workspace-task-search" type="search" placeholder="Search tasks…" value="${esc(F.q)}" oninput="wsSearch(this.value,this.id,v=>F.q=v)"></div>
    ${scope?(F.assignee||F.q?`<button type="button" class="btn ws-clear" onclick="F.assignee='';F.q='';render()">Clear filters</button>`:''):(F.project||F.assignee||F.q)?'<button type="button" class="btn ws-clear" onclick="F.assignee=\'\';F.q=\'\';pickerSelectBoard(\'\',false)">Clear filters</button>':''}</div>`;
  const quick=`<form class="quick ws-quick-task" onsubmit="event.preventDefault();quickAdd(this)"><label class="ws-sr" for="qa">Task title</label><div class="ws-quick-input">${icon('plus',19)}<input id="qa" name="t" placeholder="Add a task…" autocomplete="off" required></div><button class="btn primary" type="submit">${icon('plus',17)}<span>Add task</span></button></form>`;
  const done=visible.filter(t=>t.status==='done').length,total=done+openCount;
  const completion=total?Math.round(done/total*100):0;
  const progress=total?`<div class="ws-completion"><span><strong>${done} of ${total} done</strong> · ${openCount} open</span>
    <progress aria-label="Task completion including subtasks" value="${done}" max="${total}"></progress><b>${completion}%</b></div>`:'';
  const density=`<button type="button" class="density" aria-pressed="${compact}" onclick="toggleCompact(this)" title="Change row and card spacing">Compact</button>`;
  return `<section class="workspace ws-tasks ${compact?'compact':''}">
    <div class="top">${scope?'':'<h1>Tasks</h1>'}${progress}${quick}</div>
    ${scope?'':pickerContext()}<div class="task-toolbar">${bar}${density}</div>
    ${taskMode==='Board'?board(visible):listView(visible)}
    <div class="ws-shortcuts">Keyboard: <kbd>n</kbd> add task <span>·</span> <kbd>Esc</kbd> close details</div></section>`;
}
function quickAdd(f){const v=f.t.value.trim(), pref=pickerPrefs();if(!v)return;const page=f.closest('hq-project-workspace'),route=page?.route;
  const p=proj(route?route.id:+F.project);
  if(route&&(!route.valid||p?.scope_token!==route.token)){toast('Project selection expired');return}
  if(!route&&pref.lost){toast('Choose a project or Inbox first.');return}
  act({action:'task_add',title:v,project_id:p?p.id:null,project_token:p?p.scope_token:null,assignee:F.assignee&&F.assignee!=='none'?F.assignee:''},'Task added');}
function taskMoveAttributes(t){
  const scope=t.project_id==null?'':proj(t.project_id)?.scope_token||'';
  return `data-move-id="${t.id}" data-move-revision="${t.revision}" data-move-project="${t.project_id??''}" data-move-token="${esc(scope)}" data-move-status="${esc(t.status)}"`;
}
function taskMoveSnapshot(el){
  const d=el.dataset,id=Number(d.moveId),revision=Number(d.moveRevision),pid=d.moveProject?Number(d.moveProject):null;
  if(!Number.isSafeInteger(id)||id<=0||!d.moveRevision||!Number.isSafeInteger(revision)||revision<0||!Object.prototype.hasOwnProperty.call(TST,d.moveStatus)
     ||(pid!==null&&(!Number.isSafeInteger(pid)||pid<=0||!/^[a-f0-9]{32}$/.test(d.moveToken||''))))return null;
  return {id,revision,project_id:pid,project_token:pid===null?null:d.moveToken,originalStatus:d.moveStatus};
}
const pendingBoardMoves=new Set();
async function saveBoardStatus(intent,status){
  if(!intent||!Object.prototype.hasOwnProperty.call(TST,status)){toast('Task selection changed. Refresh the board.');return null}
  if(status===intent.originalStatus||pendingBoardMoves.has(intent.id))return null;
  pendingBoardMoves.add(intent.id);
  const {originalStatus,...scope}=intent;
  try{
    const r=await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json','X-AgentHQ':'1'},body:JSON.stringify({action:'board_move',...scope,status})});
    let j;try{j=await r.json()}catch(_){j=null}
    if(!r.ok||j?.ok!==true||j.task?.id!==intent.id||j.task?.status!==status){
      const detail=typeof j?.error==='string'&&j.error.length<300?j.error:'';
      toast(r.status===403?'Task move not permitted. Reopen the local workspace.':r.status===409?detail||'Task or project changed. Refresh and retry.':detail||'Move not confirmed. Refresh and try again.');
      render();await load();return null;
    }
    await load();return j;
  }catch(_){toast('Cannot reach local server; the move was not confirmed. Refresh to check.');render();return null}
  finally{pendingBoardMoves.delete(intent.id)}
}
function moveStatusFromControl(select){return saveBoardStatus(taskMoveSnapshot(select),select.value)}
let taskDrag=null;
function wireTaskBoard(){
  taskDrag=null;
  document.querySelectorAll('.board .tc').forEach(card=>{
    card.addEventListener('dragstart',e=>{
      const intent=taskMoveSnapshot(card);
      if(!intent||pendingBoardMoves.has(intent.id)||!e.dataTransfer){e.preventDefault();return}
      taskDrag={intent,source:card};card.classList.add('dragging');
      try{e.dataTransfer.effectAllowed='move';e.dataTransfer.setData('text/plain',String(intent.id))}catch(_){}
    });
    card.addEventListener('dragend',()=>{if(taskDrag?.source===card)taskDrag=null;card.classList.remove('dragging');document.querySelectorAll('.board .col.drop').forEach(c=>c.classList.remove('drop'))});
  });
  document.querySelectorAll('.board .col').forEach(col=>{
    col.addEventListener('dragover',e=>{if(!taskDrag)return;e.preventDefault();if(e.dataTransfer)e.dataTransfer.dropEffect='move';col.classList.add('drop')});
    col.addEventListener('dragleave',e=>{if(!col.contains(e.relatedTarget))col.classList.remove('drop')});
    col.addEventListener('drop',e=>{
      e.preventDefault();col.classList.remove('drop');
      const drag=taskDrag;taskDrag=null;
      if(!drag||!drag.source.isConnected){toast('Task drag no longer current. Refresh and retry.');return}
      drag.source.classList.remove('dragging');void saveBoardStatus(drag.intent,col.dataset.key)
    });
  });
}
function card(t){
  const p=proj(t.project_id),k=kids(t),kd=k.filter(x=>x.status==='done').length;
  return `<article class="tc" draggable="true" ${taskMoveAttributes(t)} data-id="${t.id}" data-task="${t.id}" role="button" tabindex="0" aria-label="Open task ${esc(t.title)}">
    ${knownParent(t)?`<div class="ws-task-project">Parent #${Number(t.parent_id)}</div>`:''}
    <div class="task-heading"><div class="tt">${esc(t.title)}</div><span class="prio p${t.priority}">P${t.priority}</span></div>
    ${t.tags?`<div class="ws-task-project">${esc(t.tags)}</div>`: ''}
    ${p?`<div class="ws-task-project">${icon('folder',14)}<span>${esc(p.name)}</span></div>`:''}
    ${t.status==='blocked'&&t.blocked_by?`<div class="ws-blocker">${icon('warning',15)}<span>${esc(t.blocked_by)}</span></div>`:''}
    <div class="meta ws-task-meta"><span class="ws-task-id">#${t.id}</span>${k.length?`<span class="ws-inline-icon">${icon('list-checks',14)}${kd}/${k.length}</span>`:''}${t.due&&isOpen(t)?`<span class="ws-inline-icon">${icon('clock',14)}${dueTag(t)}</span>`:''}<span class="ws-assignee">${av(t.assignee)}${t.assignee?`<span>${esc(t.assignee)}</span>`:'Unassigned'}</span></div></article>`;
}
function board(matching=filtered()){
  // The summary counts each subtask in its own status, regardless of its parent.
  const l=matching;
  return `<div class="board ws-board" role="region" aria-label="Task board; grouped by status" tabindex="0">${BOARD.map(st=>{let g=l.filter(t=>t.status===st);
    if(st==='done')g=g.sort((a,b)=>(b.done_at||'').localeCompare(a.done_at||''));
    else g.sort((a,b)=>a.priority-b.priority||(a.due||'9').localeCompare(b.due||'9'));
    return `<section class="col ws-col" data-filled="${g.length>0}" data-key="${st}"><h3>${wsStatus(st,TST[st])}<span class="ws-col-count">${g.length}</span>${st==='done'?'<small>Last 60 days</small>':''}</h3>
      <div class="ws-col-items">${g.map(card).join('')}${g.length?'':'<div class="ws-col-empty">No tasks here</div>'}</div></section>`;
  }).join('')}</div>`;
}
function listView(l=filtered()){
  const sel=t=>`<select data-hq-picker ${taskMoveAttributes(t)} aria-label="Status for ${esc(t.title)}" onchange="moveStatusFromControl(this)">${Object.entries(TST).map(([k,n])=>wsOption(k,n,t.status)).join('')}</select>`;
  const line=(t,sub)=>{const p=proj(t.project_id),k=kids(t);return `<tr class="tr" data-status="${esc(t.status)}" data-task="${t.id}"><td class="${sub?'sub':''}"><a class="ws-task-link" href="#" onclick="openTask(${t.id});event.preventDefault();event.stopPropagation()">${esc(t.title)}</a>${sub?` <span class="ws-parent-ref small faint" aria-label="Subtask of #${Number(t.parent_id)}">Parent #${Number(t.parent_id)}</span>`:''}${k.length?` <span class="small faint num">${k.filter(x=>x.status==='done').length}/${k.length}</span>`:''}</td><td>${sel(t)}</td>
    <td class="hm"><span class="prio p${t.priority}">P${t.priority}</span></td><td class="hm">${p?esc(p.name):'<span class="faint">Inbox</span>'}</td>
    <td class="hm"><span class="ws-list-assignee">${t.assignee?av(t.assignee)+' '+esc(t.assignee):'Unassigned'}</span></td><td class="num">${t.due?dueTag(t)||esc(t.due):'—'}</td></tr>`;};
  const out=[];
  ['doing','review','blocked','todo','done'].forEach(st=>{
    const g=l.filter(t=>t.status===st);if(!g.length)return;
    out.push(`<tr class="ws-table-group"><td colspan="6">${wsStatus(st,TST[st])} <span class="ws-group-count">${g.length}</span></td></tr>`);
    const byId=new Map(g.map(t=>[t.id,t])),children=new Map(),shown=new Set();
    for(const t of g){
      if(!sameParent(t,byId.get(t.parent_id)||{}))continue;
      if(!children.has(t.parent_id))children.set(t.parent_id,[]);
      children.get(t.parent_id).push(t);
    }
    function append(first){
      const stack=[first];
      while(stack.length){
        const t=stack.pop();if(shown.has(t.id))continue;
        shown.add(t.id);out.push(line(t,Boolean(knownParent(t))));
        const descendants=children.get(t.id)||[];
        for(let i=descendants.length-1;i>=0;i--)stack.push(descendants[i]);
      }
    }
    g.filter(t=>!byId.has(t.parent_id)).forEach(append);
    g.forEach(append);
  });
  return `<div class="card ws-table-wrap" role="region" aria-label="Task list" tabindex="0"><table><thead><tr><th scope="col">Task</th><th scope="col">Status</th><th scope="col" class="hm">Priority</th><th scope="col" class="hm">Project</th><th scope="col" class="hm">Assignee</th><th scope="col">Due</th></tr></thead><tbody>${out.join('')||'<tr><td colspan="6" class="empty">No tasks match.</td></tr>'}</tbody></table></div>`;
}
function wireBoard(cardSel,colSel,field,save){
  document.querySelectorAll(cardSel).forEach(c=>{
    c.addEventListener('dragstart',e=>{e.dataTransfer.effectAllowed='move';e.dataTransfer.setData('text/plain',c.dataset.id);c.classList.add('dragging');});
    c.addEventListener('dragend',()=>{c.classList.remove('dragging');document.querySelectorAll(colSel+'.drop').forEach(col=>col.classList.remove('drop'));});});
  document.querySelectorAll(colSel).forEach(col=>{
    col.addEventListener('dragover',e=>{e.preventDefault();e.dataTransfer.dropEffect='move';col.classList.add('drop');});
    col.addEventListener('dragleave',e=>{if(!col.contains(e.relatedTarget))col.classList.remove('drop');});
    col.addEventListener('drop',e=>{e.preventDefault();col.classList.remove('drop');const id=+e.dataTransfer.getData('text/plain');if(id)save(id,col.dataset.key);});});
}

/* ---------- drawer ---------- */
function openTask(id){open={type:'task',id};renderDrawer();}
function openProjectQuickDetails(id,token){const p=proj(id);if(!p||p.scope_token!==token){toast('Project no longer available');return}open={type:'project',id,scopeToken:token};renderDrawer()}
function openProject(id){const p=proj(id);if(!p)return;pickerTrack(p);navigateProjectWorkspace(id,p.scope_token,'summary')}
function closeDrawer(){
  open=null;
  clearTimeout(window._workspaceDrawerFocusTimer);
  const d=$('#drawer');d.classList.remove('open');$('#shade').classList.remove('open');
  const app=$('#app');if(app)app.inert=false;
  const target=workspaceReturnFocus?.isConnected&&workspaceReturnFocus!==document.body?workspaceReturnFocus:$('#nav .on');
  target?.focus({preventScroll:true});
  d.inert=true;d.setAttribute('aria-hidden','true');workspaceReturnFocus=null;
}
function renderDrawer(){
  if(!open)return;
  const route=typeof projectWorkspaceLocation==='function'?projectWorkspaceLocation():null;
  if(route){
    const matchingRegistration=route.valid&&proj(route.id)?.scope_token===route.token;
    const matchingRecord=open.type==='project'?open.id===route.id&&open.scopeToken===route.token:open.type==='task'?S.tasks.some(t=>t.id===open.id&&t.project_id===route.id):false;
    // A transfer, deletion or rebind can occur while a scoped inspector is
    // open. Never render the updated record beneath its old project URL.
    if(!matchingRegistration||!matchingRecord){closeDrawer();$('#drawer').replaceChildren();toast('Details no longer belong to this project');return;}
  }
  const d=$('#drawer'),initial=!d.classList.contains('open');
  const prior=d.contains(document.activeElement)?document.activeElement?.id:'';
  if(initial)workspaceReturnFocus=document.activeElement;
  d.classList.add('open');$('#shade').classList.add('open');
  d.inert=false;d.tabIndex=-1;d.setAttribute('role','dialog');d.setAttribute('aria-modal','true');d.setAttribute('aria-hidden','false');d.setAttribute('aria-label',`${open.type} details`);
  d.innerHTML=open.type==='task'?taskDrawer():open.type==='deal'?dealDrawer():projectDrawer();
  const app=$('#app');if(app)app.inert=true;
  d.querySelectorAll('[data-task],[data-proj]').forEach(el=>{if(!el.hasAttribute('tabindex')){el.tabIndex=0;el.setAttribute('role','button');}});
  clearTimeout(window._workspaceDrawerFocusTimer);
  const focusDrawer=()=>{
    // Pickers render in a body portal, outside this drawer. A deferred
    // slide-in focus retry must never steal focus from the nested picker.
    if(!d.classList.contains('open')||d.contains(document.activeElement)||window.HQPicker?.isOpen?.())return;
    (document.getElementById(prior)||$('#workspace-drawer-close')||d).focus({preventScroll:true});
  };
  focusDrawer();
  requestAnimationFrame(focusDrawer);
  // Chromium may defer visibility/focus until the slide-in completes.
  window._workspaceDrawerFocusTimer=setTimeout(focusDrawer,210);
}
function fieldSel(name,opts,cur,onch){return `<select id="ws-field-${name}" data-hq-picker ${name==='project_id'?'data-hq-projects':''} onchange="${onch}">${opts.map(([v,t])=>wsOption(v,t,cur)).join('')}</select>`;}
function wsField(name,label,control){return `<div class="ws-drawer-field"><label for="ws-field-${name}">${esc(label)}</label>${control}</div>`;}
function wsDrawerHeading(type,meta){
  return `<div class="ws-drawer-head"><div><div class="ws-drawer-type">${icon(type==='Task'?'list-checks':type==='Project'?'folder':'users',18)}<span>${type}</span></div>${meta?`<div class="ws-drawer-meta">${meta}</div>`:''}</div><button class="btn ws-close" id="workspace-drawer-close" aria-label="Close details" title="Close (Escape)" onclick="closeDrawer()">${icon('x',19)}</button></div>`;
}
function wsDrawerSection(title,body,aside=''){return `<section class="ws-drawer-section"><div class="ch"><h2>${esc(title)}</h2>${aside}</div>${body}</section>`;}
// Transfer with the source and option snapshot actually rendered in this drawer.
function taskProjectField(t){
  const options=S.projects.filter(p=>p.status!=='archive'||p.id===t.project_id);
  const source=proj(t.project_id)?.scope_token||'';
  return `<select id="ws-field-project_id" data-hq-picker data-hq-projects data-source-project-token="${esc(source)}" onchange="moveBoardTask(this,${t.id},${t.revision})">${wsOption('','Inbox',t.project_id)}${options.map(p=>`<option value="${p.id}" data-project-token="${esc(p.scope_token)}"${p.id===t.project_id?' selected':''}>${esc(p.name)}</option>`).join('')}</select>`;
}
function moveBoardTask(select,id,revision){
  const target=select.selectedOptions[0];
  return act({action:'board_edit',id,revision,project_id:target.value?Number(target.value):null,
    source_project_token:select.dataset.sourceProjectToken||null,
    target_project_token:target.dataset.projectToken||null});
}
function taskDrawer(){
  const t=S.tasks.find(x=>x.id===open.id);if(!t)return wsDrawerHeading('Task','')+wsEmpty('Task not found','It may have been removed.','warning');
  const set=f=>`act({action:'board_edit',id:${t.id},revision:${t.revision},${f}:this.value})`;
  const k=kids(t),par=knownParent(t),log=S.entries.filter(e=>e.task_id===t.id&&e.project_id===t.project_id);
  return wsDrawerHeading('Task',`#${t.id}${par?` · subtask of <a href="#" onclick="openTask(${par.id});return false">#${par.id}</a>`:''}`)+
    `<label class="ws-sr" for="ws-field-title">Task title</label><input id="ws-field-title" class="dt" value="${esc(t.title)}" onchange="${set('title')}">
    <div class="fields ws-drawer-fields task-properties">${wsField('status','Status',fieldSel('status',Object.entries(TST),t.status,'moveStatusFromControl(this)').replace('<select ','<select '+taskMoveAttributes(t)+' '))}${wsField('priority','Priority',fieldSel('priority',[[0,'P0 urgent'],[1,'P1 this week'],[2,'P2 normal'],[3,'P3 someday']],t.priority,set('priority')))}
    ${wsField('assignee','Assignee',`<input id="ws-field-assignee" value="${esc(t.assignee)}" placeholder="Unassigned" onchange="${set('assignee')}">`)}
    ${wsField('due','Due date',`<input id="ws-field-due" type="date" value="${esc(t.due||'')}" onchange="${set('due')}">`)}
    ${wsField('project_id','Project',taskProjectField(t))}
    ${wsField('tags','Tags',`<input id="ws-field-tags" maxlength="200" value="${esc(t.tags||'')}" placeholder="release, ui" onchange="${set('tags')}">`)}
    ${t.status==='blocked'?wsField('blocked_by','Waiting for',`<input id="ws-field-blocked_by" value="${esc(t.blocked_by)}" onchange="${set('blocked_by')}">`):''}</div>`+
    wsDrawerSection('Context and acceptance criteria',`<label class="ws-sr" for="ws-field-body">Context and acceptance criteria</label><textarea id="ws-field-body" onchange="${set('body')}">${esc(t.body)}</textarea>`)+
    wsDrawerSection('Subtasks',`<div class="list">${k.map(taskRow).join('')||'<div class="ws-mini-empty">No subtasks yet.</div>'}</div><form class="quick ws-drawer-quick" onsubmit="event.preventDefault();if(this.t.value.trim())act({action:'task_add',title:this.t.value,parent_id:${t.id},project_id:${t.project_id||'null'}},'Subtask added')"><label class="ws-sr" for="ws-subtask">New subtask</label><input id="ws-subtask" name="t" placeholder="Add subtask" required><button type="submit" class="btn">${icon('plus',16)} Add</button></form>`,`<span class="ws-top-note">${k.filter(x=>x.status==='done').length}/${k.length} complete</span>`)+
    (log.length?wsDrawerSection('Activity',log.map(entryHtml).join('')):'')+`<div class="ws-drawer-footer">Created ${esc(t.created_at)} by ${esc(t.created_by)}${t.done_at?' · closed '+esc(t.done_at):''}</div>`;
}
function projectDrawer(){
  const p=proj(open.id);if(!p||open.scopeToken!==p.scope_token)return wsDrawerHeading('Project','')+wsEmpty('Project not found','It may have been removed or replaced. Select it again.','warning');
  const set=f=>`act({action:'project_set',id:${p.id},project_token:'${p.scope_token}',${f}:this.value})`;
  const ts=S.tasks.filter(t=>t.project_id===p.id),ent=S.entries.filter(e=>e.project_id===p.id).slice(0,12);
  const starred=pickerPrefs().favorites.includes(p.scope_token);
  return wsDrawerHeading('Project',p.path?`<details class="picker-path"><summary>Repository path</summary><code>${esc(p.path)}</code></details>`:'')+
    `<div class="picker-actions"><button type="button" id="picker-star" class="btn" aria-pressed="${starred}" onclick="pickerStar(${p.id})">${starred?'Remove favorite':'Add favorite'}</button><a class="btn" href="?open=project:${p.id}&amp;project=${p.scope_token}#projects" aria-label="Permalink to this project">Project link</a></div>`+
    `<label class="ws-sr" for="ws-field-name">Project name</label><input id="ws-field-name" class="dt" value="${esc(p.name)}" onchange="${set('name')}">
    <div class="fields ws-drawer-fields">${wsField('status','Status',fieldSel('status',[['active','Active'],['paused','Paused'],['done','Done'],['archive','Archived']],p.status,set('status')))}
    ${wsField('section','Section',fieldSel('section',Object.entries(SECT),p.section,set('section')))}${wsField('kind','Kind',fieldSel('kind',[['own','Own product'],['client','Client work']],p.kind,set('kind')))}${wsField('priority','Priority',fieldSel('priority',[[0,'P0 urgent'],[1,'P1 high'],[2,'P2 normal'],[3,'P3 low']],p.priority,set('priority')))}
    ${p.kind==='client'?wsField('client','Client',`<input id="ws-field-client" value="${esc(p.client)}" onchange="${set('client')}">`):''}</div>`+
    wsDrawerSection('Summary',`<label class="ws-sr" for="ws-field-summary">Summary</label><textarea id="ws-field-summary" class="ws-summary-edit" onchange="${set('summary')}">${esc(p.summary)}</textarea>`)+
    wsDrawerSection('Where we left off',`<div class="ws-note">${esc(p.note)||'<span class="faint">Nothing recorded yet.</span>'}</div>`)+
    wsDrawerSection('Open tasks',`<div class="list">${ts.filter(isOpen).filter(t=>!knownParent(t)).map(taskRow).join('')||'<div class="ws-mini-empty">No open tasks.</div>'}</div>`,`<button class="btn sm" onclick="pickerSelectBoard(${p.id},true)">Open board ${icon('arrow-right',16)}</button>`)+
    wsDrawerSection('Journal',ent.map(entryHtml).join('')||'<div class="ws-mini-empty">No journal entries.</div>')+
    ((S.mission_control?.missions||[]).some(m=>m.project_id===p.id)?'<div class="ws-drawer-footer">Mission history is protected. Choose Archived above to hide this project without losing checkpoints or evidence.</div>':`<div class="ws-danger"><button class="btn" onclick="if(confirm('Remove this project from Agent HQ? Tasks stay, the folder will not be auto-added again.'))act({action:'project_forget',id:${p.id},project_token:'${p.scope_token}'},'Removed').then(result=>{if(result)closeDrawer()})">Remove from Agent HQ</button></div>`);
}

/* ---------- clients ---------- */
function wsCurrency(value){return String(value||'Unspecified').trim().toUpperCase()||'UNSPECIFIED';}
function wsMoney(value,currency){const n=Number(value);return esc((Number.isFinite(n)?n:0).toLocaleString('en-US',{maximumFractionDigits:8})+' '+wsCurrency(currency));}
function wsCurrencyGroups(records){const sums=new Map();for(const r of records){const c=wsCurrency(r.currency),amount=Number(r.amount);if(Number.isFinite(amount))sums.set(c,(sums.get(c)||0)+amount);}return [...sums.entries()].sort(([a],[b])=>a.localeCompare(b));}
function wsCurrencyTotals(records){return wsCurrencyGroups(records).map(([c,n])=>`<span>${wsMoney(n,c)}</span>`).join('')||'<span>—</span>';}
function wsDealPayments(d){return S.payments.filter(p=>p.deal_id===d.id);}
function dealProjectLabel(d){return d.project_id==null?'Unlinked':proj(d.project_id)?.name||'Project unavailable'}
function dealProjectOption(p,selected=false){return `<option value="${p.id}" data-project-token="${esc(p.scope_token)}"${selected?' selected':''}>${esc(p.name)}</option>`}
function dealProjectField(d){
 const source=proj(d.project_id)?.scope_token||'';
 return `<select id="ws-field-project_id" data-hq-picker data-hq-projects data-source-id="${d.project_id??''}" data-source-token="${esc(source)}" onchange="linkDealProject(this,${d.id})">${wsOption('','Unlinked',d.project_id)}${S.projects.filter(p=>p.status!=='archive'||p.id===d.project_id).map(p=>dealProjectOption(p,p.id===d.project_id)).join('')}</select>`
}
async function linkDealProject(select,id){
 const source=select.dataset.sourceId?Number(select.dataset.sourceId):null,target=select.selectedOptions[0];
 const result=await act({action:'deal_link',id,source_project_id:source,source_project_token:select.dataset.sourceToken||null,
     project_id:target.value?Number(target.value):null,project_token:target.dataset.projectToken||null},'Deal association updated');
 if(!result&&select.isConnected){select.value=source===null?'':String(source);if(window.HQPicker)HQPicker.refresh()}
}
function openAddDeal(){
 if(document.getElementById('ws-add-deal-dialog'))return;
 const dialog=document.createElement('dialog');dialog.id='ws-add-deal-dialog';dialog.className='ws-add-deal-dialog';dialog.setAttribute('aria-labelledby','ws-add-deal-title');
 dialog.innerHTML=`<div class="ws-deal-modal-head"><h2 id="ws-add-deal-title">Add deal</h2><button class="btn ws-deal-modal-close" type="button" aria-label="Close add deal">${icon('x',18)}</button></div>
 <form class="ws-deal-modal-form"><label for="ws-client">Client<input id="ws-client" name="c" autocomplete="off" maxlength="200" placeholder="Client name" required></label>
 <label for="ws-deal-project">Project<select id="ws-deal-project" name="project" required><option value="" selected disabled>Choose project or unlinked lead</option><option value="__unlinked__">Unlinked lead</option>${S.projects.filter(p=>p.status!=='archive').map(p=>dealProjectOption(p)).join('')}</select></label>
 <div class="ws-deal-modal-row"><label for="ws-deal-amount">Amount<input id="ws-deal-amount" name="a" placeholder="0.00" type="number" min="0" max="1000000000000000" step="any"></label><label for="ws-deal-currency">Currency<input id="ws-deal-currency" name="currency" value="USD" maxlength="5" pattern="[A-Za-z]{3,5}" required></label></div>
 <label for="ws-deal-next">Next step<input id="ws-deal-next" name="n" placeholder="Follow up…" maxlength="500"></label>
 <label for="ws-deal-date">Date<input id="ws-deal-date" name="d" type="date"></label>
 <p class="ws-deal-modal-message" role="alert" hidden></p>
 <div class="ws-deal-modal-actions"><button type="button" class="btn" data-deal-cancel>Cancel</button><button class="btn primary" type="submit">${icon('plus',17)} Add deal</button></div></form>`;
 let busy=false,uncertain=false;const cancel=()=>{if(!busy)dialog.close()};
 dialog.querySelector('.ws-deal-modal-close').onclick=cancel;dialog.querySelector('[data-deal-cancel]').onclick=cancel;
 dialog.addEventListener('cancel',e=>{if(busy)e.preventDefault()});
 dialog.addEventListener('close',()=>{dialog.remove();document.getElementById('ws-add-deal')?.focus({preventScroll:true})});
 dialog.querySelector('form').onsubmit=async e=>{
  e.preventDefault();if(busy||uncertain)return;const f=e.currentTarget,feedback=f.querySelector('[role=alert]'),selected=f.elements.project.selectedOptions[0];
  if(!f.reportValidity()||!selected?.value)return;
  const client=f.elements.c.value.trim();if(!client){feedback.textContent='Enter a client name.';feedback.hidden=false;return}
  busy=true;const btn=f.querySelector('[type=submit]');btn.disabled=true;dialog.setAttribute('aria-busy','true');feedback.hidden=true;
  const linked=selected.value!=='__unlinked__';
  try{const r=await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json','X-AgentHQ':'1'},body:JSON.stringify({
     action:'deal_add',client,amount:Number(f.elements.a.value)||0,currency:f.elements.currency.value.trim().toUpperCase(),
     next_action:f.elements.n.value,next_at:f.elements.d.value,stage:'lead',
     project_id:linked?Number(selected.value):null,project_token:linked?selected.dataset.projectToken:null})});
   let data;try{data=await r.json()}catch(_){data=null}
   if(!r.ok||data?.ok!==true||!Number.isInteger(data.id)){uncertain=r.status>=500||r.ok;feedback.textContent=typeof data?.error==='string'?data.error:'Deal was not confirmed. Refresh before trying again.';feedback.hidden=false;return}
   dialog.close();await load();toast('Deal added');document.getElementById('ws-add-deal')?.focus({preventScroll:true});
  }catch(_){uncertain=true;feedback.textContent='Local connection unavailable. Creation was not confirmed; refresh before retrying.';feedback.hidden=false}
  finally{busy=false;btn.disabled=uncertain;dialog.removeAttribute('aria-busy')}
 };
 document.body.append(dialog);dialog.showModal();dialog.querySelector('#ws-client').focus();
}

function Clients(){
  const st=['lead','talk','proposal','won','invoiced','paid',...(workspaceShowLost?['lost']:[])];
  const dealsOpen=S.deals.filter(d=>!['paid','lost'].includes(d.stage));
  const received=S.payments.filter(p=>day(p.paid_at)>=shift(-30));
  const late=dealsOpen.filter(d=>!d.next_action||d.next_at&&d.next_at<S.today);
  const dc=d=>{
    const pays=wsDealPayments(d);
    return `<article class="tc deal" draggable="true" data-id="${d.id}" data-deal="${d.id}" role="button" tabindex="0" aria-label="Open deal ${esc(d.client)}"><div class="ws-deal-title">${esc(d.client)}</div><div class="amt">${wsMoney(d.amount,d.currency)}</div>
      ${d.title?`<div class="ws-deal-description">${esc(d.title)}</div>`:''}<div class="ws-deal-project">${icon('folder',14)}<span>${esc(dealProjectLabel(d))}</span></div><div class="ws-deal-next">${d.next_action?`${icon('arrow-right',15)}<span>${esc(d.next_action)}${d.next_at?`<span class="ws-deal-date ${d.next_at<S.today?'over':''}">${esc(d.next_at)}</span>`:''}</span>`:!['paid','lost'].includes(d.stage)?`${icon('warning',15)}<span class="over">No next step</span>`:'<span>No next step</span>'}</div>
      ${pays.length?`<div class="ws-deal-paid"><span>Recorded</span><div>${wsCurrencyTotals(pays)}</div></div>`:''}</article>`;
  };
  return `<section class="workspace ws-clients"><div class="top"><div><h1>Clients</h1><p class="muted">Manage relationships, next steps and payment history.</p></div><div class="ws-client-actions"><label class="ws-toggle"><input type="checkbox" ${workspaceShowLost?'checked':''} onchange="workspaceShowLost=this.checked;render()"><span>Show lost deals</span></label><button id="ws-add-deal" class="btn primary" type="button" onclick="openAddDeal()">${icon('plus',17)} Add deal</button></div></div>
    ${wsMetrics([['Open deals',dealsOpen.length,'Not paid or lost','users'],['Pipeline',`<div class="ws-money-group">${wsCurrencyTotals(dealsOpen)}</div>`,'Gross deal amounts · by currency','target'],['Received · 30 days',`<div class="ws-money-group">${wsCurrencyTotals(received)}</div>`,'Recorded payments · by currency','check'],['Follow-up needed',late.length,'Overdue or missing next step','clock']])}

    <div class="ws-board-heading"><h2>Deal pipeline</h2><span>Drag to move · open a deal to edit</span></div>
    <div class="board ws-board ws-deal-board" role="region" tabindex="0" aria-label="Client pipeline; grouped by stage">${st.map(s=>{const g=S.deals.filter(d=>d.stage===s);return `<section class="col ws-col" data-key="${s}"><h3>${wsStatus(s,STAGE[s])}<span class="ws-col-count">${g.length}</span></h3>${g.length?`<div class="ws-stage-total">${wsCurrencyTotals(g)}</div>`:''}<div class="ws-col-items">${g.map(dc).join('')||'<div class="ws-col-empty">No deals</div>'}</div></section>`;}).join('')}</div>
    <div class="ws-board-heading ws-payment-heading"><h2>Payments</h2><span>Most recent ${Math.min(S.payments.length,30)}</span></div>
    <div class="card ws-table-wrap" role="region" tabindex="0" aria-label="Payment history">${S.payments.length?`<table><thead><tr><th scope="col">Date</th><th scope="col">Client</th><th scope="col" class="hm">Note</th><th scope="col" class="right">Amount</th></tr></thead><tbody>${S.payments.slice(0,30).map(p=>`<tr><td class="num">${esc(p.paid_at)}</td><td>${esc(p.client||'')}</td><td class="muted hm">${esc(p.note)}</td><td class="right num">${wsMoney(p.amount,p.currency)}</td></tr>`).join('')}</tbody></table>`:wsEmpty('No payments yet','Recorded payments will appear here.','check')}</div></section>`;
}
function dealDrawer(){
  const d=S.deals.find(x=>x.id===open.id);if(!d)return wsDrawerHeading('Deal','')+wsEmpty('Deal not found','It may have been removed.','warning');
  const set=f=>`act({action:'deal_set',id:${d.id},${f}:this.value})`;
  const pays=wsDealPayments(d),mixed=pays.some(p=>wsCurrency(p.currency)!==wsCurrency(d.currency));
  const samePaid=pays.filter(p=>wsCurrency(p.currency)===wsCurrency(d.currency)).reduce((n,p)=>n+(Number(p.amount)||0),0),left=Math.max(0,Number(d.amount)-samePaid);
  return wsDrawerHeading('Deal',`#${d.id}`)+`<label class="ws-sr" for="ws-field-client">Client name</label><input id="ws-field-client" class="dt" value="${esc(d.client)}" onchange="${set('client')}">
    <div class="fields ws-drawer-fields">${wsField('title','Description',`<input id="ws-field-title" value="${esc(d.title)}" placeholder="What is sold" onchange="${set('title')}">`)}
    ${wsField('stage','Stage',fieldSel('stage',Object.entries(STAGE),d.stage,set('stage')))}${wsField('amount','Amount',`<input id="ws-field-amount" type="number" min="0" step="any" value="${esc(d.amount)}" onchange="${set('amount')}">`)}
    ${wsField('currency','Currency',`<input id="ws-field-currency" value="${esc(d.currency)}" maxlength="5" ${pays.length?'readonly aria-describedby="ws-currency-lock"':`onchange="${set('currency')}"`}>${pays.length?'<span class="small muted" id="ws-currency-lock">Locked after a recorded payment.</span>':''}`)}
    ${wsField('next_action','Next step',`<input id="ws-field-next_action" value="${esc(d.next_action)}" placeholder="Call, proposal, follow up…" onchange="${set('next_action')}">`)}
    ${wsField('next_at','Next step date',`<input id="ws-field-next_at" type="date" value="${esc(d.next_at||'')}" onchange="${set('next_at')}">`)}
    ${wsField('project_id','Project',dealProjectField(d))}</div>
    <div class="ws-deal-balance"><div><span>Recorded payments</span><strong class="ws-money-group">${wsCurrencyTotals(pays)}</strong></div>${mixed?'<div class="ws-deal-mixed"><span class="over">Different currencies in payment history. Reconcile this deal before recording another payment.</span></div>':`<div><span>Remaining in ${esc(wsCurrency(d.currency))}</span><strong>${wsMoney(left,d.currency)}</strong></div>`}</div>`+
    wsDrawerSection('Payments',`${pays.length?`<div class="ws-table-wrap"><table><thead><tr><th>Date</th><th>Note</th><th class="right">Amount</th></tr></thead><tbody>${pays.map(p=>`<tr><td class="num">${esc(p.paid_at)}</td><td class="muted">${esc(p.note)}</td><td class="right num">${wsMoney(p.amount,p.currency)}</td></tr>`).join('')}</tbody></table></div>`:'<div class="ws-mini-empty">No payments yet.</div>'}
      <form class="quick ws-drawer-quick" onsubmit="event.preventDefault();if(+this.a.value>0)act({action:'pay',id:${d.id},amount:+this.a.value,note:this.n.value},'Payment recorded')"><label class="ws-sr" for="ws-pay-amount">Amount received</label><input id="ws-pay-amount" name="a" type="number" min="0" step="any" placeholder="Amount (${esc(wsCurrency(d.currency))})" required ${mixed?'disabled':''}><label class="ws-sr" for="ws-pay-note">Payment note</label><input id="ws-pay-note" name="n" placeholder="Note" ${mixed?'disabled':''}><button class="btn primary" type="submit" ${mixed?'disabled':''}>Record</button></form>`)+
    `<div class="ws-danger"><button class="btn" onclick="act({action:'deal_set',id:${d.id},stage:'lost'},'Marked lost')">Mark lost</button><button class="btn" onclick="if(confirm('Delete this deal and its payments?'))act({action:'deal_delete',id:${d.id}},'Deleted').then(result=>{if(result)closeDrawer()})">Delete</button></div><div class="ws-drawer-footer">Created ${esc(d.created_at)} · updated ${esc(d.updated_at)}</div>`;
}


/* Accessible card activation and modal keyboard movement. */
const wsDrawerRoot=document.getElementById('drawer');
if(wsDrawerRoot){wsDrawerRoot.inert=true;wsDrawerRoot.setAttribute('aria-hidden','true');}
document.addEventListener('keydown',e=>{
  const d=$('#drawer');
  if(d?.classList.contains('open')){
    if(e.key==='Escape'){e.preventDefault();e.stopPropagation();closeDrawer();return;}
    if(e.key==='Tab'){
      const controls=[...d.querySelectorAll('button:not([disabled]),a[href],input:not([disabled]),select:not([disabled]),textarea:not([disabled]),[tabindex="0"]')].filter(el=>el.getClientRects().length);
      if(controls.length){const first=controls[0],last=controls.at(-1),active=document.activeElement;if(e.shiftKey&&(active===first||!d.contains(active))){e.preventDefault();last.focus();}else if(!e.shiftKey&&(active===last||!d.contains(active))){e.preventDefault();first.focus();}}
    }
    if(!e.target.matches('input,textarea,select')&&/^[1-7n]$/.test(e.key)){e.stopPropagation();return;}
  }
  if((e.key==='Enter'||e.key===' ')&&e.target.matches('[role="button"][data-task],[role="button"][data-proj],[role="button"][data-deal]')){e.preventDefault();e.stopPropagation();e.target.click();}
},true);
