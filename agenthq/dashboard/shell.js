"use strict";
/* ---------- state ---------- */
const PINNED_NAV=[['Overview','house'],['Projects','folder'],['Tasks','list-checks'],['Agents','robot']];
const NAV_GROUPS=[
  ['Workspace','squares-four',[['Missions','target'],['Portfolio','squares-four'],['Workstream','notebook'],['Journal','notebook'],['Clients','users']]],
  ['Verification','shield-check',[['Review & Docs','check'],['Crash Lab','bug'],['Security Gate','shield-check'],['Visual Proof','check'],['Proof exchange','shield-check'],['Evaluation Lab','target']]],
  ['Engineering','git-branch',[['Runtime','gauge'],['Extensions','squares-four'],['Artifacts','notebook'],['Routing & releases','target'],['Integration receipts','notebook'],['Workflow builder','squares-four']]],
];
const SETTINGS=['Appearance','Access','Capabilities','Skills','Rules library','MCP'];
const VIEWS=[...PINNED_NAV,...NAV_GROUPS.flatMap(([, ,items])=>items)].map(([name])=>name).concat(SETTINGS);
const NAV_PREFS='agent-hq.nav-groups.v1';
function storedGroups(){
  try{const raw=JSON.parse(localStorage.getItem(NAV_PREFS)||'[]');
    return new Set(Array.isArray(raw)?NAV_GROUPS.map(([g])=>g).filter(g=>raw.includes(g)):[]);
  }catch(_){return new Set()}
}
const expandedGroups=storedGroups();
let navLastView;
const groupForView=name=>SETTINGS.includes(name)?'Settings':NAV_GROUPS.find(([, ,items])=>items.some(([v])=>v===name))?.[0];
function saveGroups(){try{localStorage.setItem(NAV_PREFS,JSON.stringify([...expandedGroups]))}catch(_){}}
const viewHash=name=>name.toLowerCase().replace(/ +/g,'-');
function fromHash(){
  let value;
  try{value=decodeURIComponent(location.hash.slice(1)).toLowerCase().replace(/ +/g,'-')}catch(e){return undefined}
  return VIEWS.find(v=>viewHash(v)===value);
}
const savedView=localStorage.getItem('agent-hq.view');
let S=null,view=fromHash()||(VIEWS.includes(savedView)?savedView:null);
let mobileMenuOpen=false,menuTrigger=null;
const mobileLayout=matchMedia('(max-width:800px)');
let taskMode=localStorage.getItem('agent-hq.taskMode')||'Board';
let F={project:'',assignee:'',q:''}, psec='all', open=null, showArchived=false;
const SECT={site:'Sites',app:'Web apps',mobile:'Mobile',bot:'Bots',game:'Games',lib:'Libraries',infra:'Infra',content:'Content',other:'Other'};
const STAGE={lead:'Lead',talk:'Talking',proposal:'Proposal',won:'Won',invoiced:'Invoiced',paid:'Paid',lost:'Lost'};
const TST={todo:'To do',doing:'In progress',review:'Review',blocked:'Blocked',done:'Done',drop:'Dropped'};
const BOARD=['todo','doing','review','blocked','done'];

/* ---------- helpers ---------- */
const $=s=>document.querySelector(s);
const esc=v=>(v==null?'':String(v)).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const proj=id=>S.projects.find(p=>p.id===id);
const day=s=>s?s.slice(0,10):'';
const ago=ts=>{if(!ts)return'';const d=(Date.now()-new Date(ts.replace(' ','T')))/864e5;
  return d<1/24?'just now':d<1?Math.round(d*24)+'h ago':d<30?Math.round(d)+'d ago':day(ts)};
const shift=n=>{const d=new Date();d.setDate(d.getDate()+n);return d.toISOString().slice(0,10)};
const money=(v,c)=>(c&&c!=='USD'?'':'$')+Math.round(v||0).toLocaleString('en-US')+(c&&c!=='USD'?' '+c:'');
const isOpen=t=>['todo','doing','review','blocked'].includes(t.status);
const sameParent=(child,parent)=>child.parent_id===parent.id&&child.project_id===parent.project_id;
const knownParent=t=>t.parent_id?S.tasks.find(x=>sameParent(t,x)):undefined;
const kids=t=>S.tasks.filter(x=>sameParent(x,t));
const pill=(cls,txt)=>'<span class="pill '+cls+'">'+esc(txt)+'</span>';
const av=a=>a?'<span class="av'+(a==='codex'?' codex':'')+'" title="'+esc(a)+'">'+esc(a[0].toUpperCase())+'</span>':'';
const dueTag=t=>{if(!t.due||!isOpen(t))return'';const c=t.due<S.today?'over':t.due<=shift(2)?'soon':'faint';
  return '<span class="small num '+c+'">'+esc(t.due.slice(5))+'</span>'};
function toast(m){const d=document.createElement('div');d.className='toast';d.setAttribute('role','status');d.textContent=m;document.body.append(d);setTimeout(()=>d.remove(),2200)}

const deep=new URLSearchParams(location.search).get('open');   // ?open=task:12 | deal:3 | project:5
let deepDone=false,loading=false,loadSequence=0;
function connection(state,text){const badge=$('#server-state');if(!badge)return;badge.dataset.state=state;badge.lastElementChild.textContent=text}
async function load({background=false}={}){
  const sequence=++loadSequence;loading=true;
  try{const r=await fetch('/api/state');if(!r.ok)throw Error('state unavailable');const state=await r.json();if(sequence!==loadSequence)return;
    const page=background&&document.querySelector('hq-project-workspace');
    if(page&&page.route?.valid&&S?.project_picker_scope===state.project_picker_scope&&state.projects.some(p=>p.id===page.route.id&&p.scope_token===page.route.token)){
      if(page.boardOpen()&&JSON.stringify(S.tasks.filter(t=>t.project_id===page.route.id))!==JSON.stringify(state.tasks.filter(t=>t.project_id===page.route.id))){
        const refresh=page.querySelector('.pw-refresh');
        if(refresh){refresh.lastElementChild.textContent='Show updates';refresh.classList.add('primary')}
      }
      S=state;updateNav();connection('online','Local server reachable');page.poll();return;
    }
    if(S)window.invalidateProjectSnapshots?.();
    S=state;
    if(!view)view='Overview';
    if(deep&&!deepDone){deepDone=true;const currentDeep=new URLSearchParams(location.search).get('open')||'';const[t,i]=currentDeep.split(':');if(t==='project'){if(typeof ProjectWorkspace==='function'){if(!fromHash()||fromHash()==='Projects')view='Projects';setHash(true)}else if(+i){const token=new URLSearchParams(location.search).get('project');if(token&&proj(+i)?.scope_token!==token)toast('Project link no longer matches a registered repository.');else{open={type:t,id:+i,scopeToken:proj(+i)?.scope_token};$('#drawer').style.transition='none'}}}else if(['task','deal'].includes(t)&&+i){open={type:t,id:+i};$('#drawer').style.transition='none'}}
    connection('online','Local server reachable');
  }catch(e){if(sequence!==loadSequence)return;connection('offline','Local state unavailable');if(S&&view==='Overview')render();if(!S)$('#app').innerHTML='<div class="shell-error"><h1>Workspace unavailable</h1><p>Cannot load state from the Agent HQ server. Is <code>agent-hq ui</code> running?</p><button class="btn primary" type="button" id="retry-state">Try again</button></div>';return}
  finally{if(sequence===loadSequence)loading=false}
  render();
}
async function act(payload,msg){
  try{const r=await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json','X-AgentHQ':'1'},body:JSON.stringify(payload)});
  const j=await r.json();
  if(!r.ok||j.error){toast(j.error||'Error');if(r.status===409)await load();return null}
  if(msg)toast(msg);
  await load();return j;
  }catch(e){toast('Cannot reach local server');return null}
}

/* ---------- shell ---------- */
function navIcon(name,size=18){return typeof icon==='function'?icon(name,size):''}
const railKey='agent-hq.sidebar-compact';
function setRail(compact){
  document.body.classList.toggle('rail',compact);
  const button=$('#rail-toggle');
  button.title=compact?'Expand sidebar':'Collapse sidebar';
  button.setAttribute('aria-label',button.title);
  button.setAttribute('aria-expanded',String(!compact));
  localStorage.setItem(railKey,compact?'1':'0');
}
function initializeShell(){
  const toggle=document.createElement('button');
  toggle.type='button';
  toggle.id='rail-toggle';
  toggle.setAttribute('aria-controls','sidebar');
  toggle.innerHTML='<svg width="18" height="18" viewBox="0 0 20 20" stroke="currentColor" stroke-width="1.5" fill="none" aria-hidden="true"><rect x="2" y="3" width="16" height="14" rx="3"/><path d="M8 3v14"/></svg>';
  toggle.onclick=()=>setRail(!document.body.classList.contains('rail'));
  $('#nav-close').before(toggle);
  setRail(localStorage.getItem(railKey)==='1');
  const nav=$('#nav');
  const row=([title,ic],showIcon)=>'<button type="button" class="nav-row" data-view="'+esc(title)+'" aria-label="'+esc(title)+'">'
    +(showIcon?sidebarIcon(ic):'')+'<span class="nav-name">'+esc(title)+'</span><span class="cnt" aria-hidden="true" hidden></span></button>';
  nav.innerHTML='<div class="nav-pinned">'+PINNED_NAV.map(item=>row(item,true)).join('')+'</div>'
    +NAV_GROUPS.map(([group,ic,items],i)=>'<section class="nav-group" data-nav-group="'+esc(group)+'">'
      +'<button type="button" class="nav-toggle" id="group-'+i+'" aria-expanded="false" aria-controls="group-items-'+i+'">'
      +sidebarIcon(ic)+'<span class="nav-name">'+esc(group)+'</span><span class="nav-caret" aria-hidden="true">'+navIcon('caret-down',13)+'</span></button>'
      +'<div class="nav-items" role="group" id="group-items-'+i+'" aria-labelledby="group-'+i+'" hidden>'+items.map(item=>row(item,false)).join('')+'</div></section>').join('');
  for(const row of nav.querySelectorAll('.nav-row,.nav-toggle')){
    row.title=row.querySelector('.nav-name').textContent;
    row.setAttribute('aria-label',row.title);
  }
  initializeSideTools();
  updateNavGroups(true);
  if(typeof brandMark==='function')document.querySelectorAll('.brand-mark').forEach(el=>{el.innerHTML=brandMark(28)});
  if(window.HQBranding)void HQBranding.applySaved();
  $('#menu').innerHTML=navIcon('list',23);$('#nav-close').innerHTML=navIcon('x',22);
  if(window.HQAppearance)HQAppearance.applySaved();else{const savedTheme=localStorage.getItem('agent-hq.theme');if(savedTheme==='light'||savedTheme==='dark')document.documentElement.dataset.theme=savedTheme;}
  updateThemeButton();updateMobileAccessibility();updateShellContext();
  for(const id of ['shell-project-select','mobile-project-select']){
    document.getElementById(id).addEventListener('change',async e=>{
      if(!S)return;
      const chosen=e.target.value;
      await pickerSelectGlobal(chosen);
      updateShellContext();
    });
  }
}
function setHash(replace=false){
  if(!view)return;
  const q=new URLSearchParams(location.search),clearScope=view!=='Projects'&&q.get('open')?.startsWith('project:');
  if(fromHash()===view&&!clearScope)return;
  if(clearScope)for(const k of ['open','project','tab'])q.delete(k);
  const url=location.pathname+(q.size?'?'+q.toString():'')+'#'+viewHash(view);
  history[replace?'replaceState':'pushState'](null,'',url);
}
function updateShellContext(){
  const prefs=S&&typeof pickerPrefs==='function'?pickerPrefs():null;
  const project=sidebarProject(prefs);
  const title=!S?'Loading projects…':prefs?.lost?'Choose project':project?project.name:'All projects';
  const branch=project&&project.scope_token===prefs.activeToken&&prefs.branch;
  const projectScoped=typeof pickerScopeView==='function'&&pickerScopeView(view);
  const boardRoute=view==='Projects'||view==='Tasks', scopeLabel=boardRoute?'Task board':projectScoped?'Project scope':'Workspace scope';
  const sub=!S?scopeLabel:prefs?.lost?'Previous selection unavailable':branch?scopeLabel+' · '+branch:scopeLabel;
  for(const id of ['shell-project','mobile-project']){
    const b=document.getElementById(id),select=document.getElementById(id+'-select');
    b.disabled=!S;select.disabled=!S;
    b.innerHTML=(window.HQProjectIdentity?HQProjectIdentity.markup(project,17,'scope-glyph'):'<span class="scope-glyph">'+navIcon('folder',17)+'</span>')+'<span class="scope-copy"><strong>'+esc(title)+'</strong><small>'+esc(sub)+'</small></span>'+navIcon('caret-down',13);
    if(id==='shell-project'){
      b.innerHTML='<span class="switch-mark">'+brandMark(19)+'</span><strong>'+esc(project?title:prefs?.lost?'Choose project':'Agent HQ')+'</strong><svg class="switch-arrows" aria-hidden="true" viewBox="0 0 16 16"><path d="m5 6 3-3 3 3M5 10l3 3 3-3"/></svg>';
    }
    b.title=(project?project.name+' · ':'')+(view==='Projects'?'Choose a project and open Tasks':projectScoped?'Choose project scope for '+view:boardRoute?'Choose a task board project':'Choose active project; aggregate view unchanged')+(branch?' (branch at selection: '+branch+')':'');
    if(!S)continue;
    const entries=[...(prefs?.lost?[['__lost__','Choose a project',true]]:[]),['','All projects',false],...S.projects.filter(p=>p.status!=='archive'||p===project).map(p=>[String(p.id),p.name,false])];
    const signature=JSON.stringify(entries);
    if(select.dataset.items!==signature){
      select.replaceChildren(...entries.map(([value,name,disabled])=>{
        const option=document.createElement('option');option.value=value;option.textContent=name;option.disabled=disabled;return option;
      }));
      select.dataset.items=signature;
    }
    select.value=prefs?.lost?'__lost__':project?String(project.id):'';
  }
  const group=groupForView(view)||'Workspace';
  $('#current-group').textContent=group;
  $('[data-current-view]').textContent=view||'Overview';
  const caption=$('#shell-context');caption.innerHTML=view==='Tasks'||projectScoped
    ?navIcon('folder',13)+'<span>'+esc(scopeLabel+' · '+title+(branch?' / '+branch:''))+'</span>'
    :'<span>'+esc('Local workspace')+'</span>';
  if(typeof HQPicker!=='undefined')HQPicker.refresh();
}
function updateNavGroups(revealActive=false){
  const active=groupForView(view);
  if((revealActive||navLastView!==view)&&active&&active!=='Settings'&&!expandedGroups.has(active)){
    expandedGroups.add(active);saveGroups();
  }
  navLastView=view;
  document.querySelectorAll('#nav [data-nav-group]').forEach(section=>{
    const group=section.dataset.navGroup,shown=expandedGroups.has(group),button=section.querySelector('.nav-toggle');
    button.setAttribute('aria-expanded',String(shown));
    section.classList.toggle('has-active',group===active);
    section.querySelector('.nav-items').hidden=!shown;
  });
}
function toggleNavGroup(button){
  const section=button.closest('[data-nav-group]'),group=section?.dataset.navGroup;
  if(!NAV_GROUPS.some(([name])=>name===group))return;
  if(document.body.classList.contains('rail')&&!mobileLayout.matches){
    setRail(false);
    expandedGroups.add(group);
    saveGroups();updateNavGroups();
    return;
  }
  if(expandedGroups.has(group))expandedGroups.delete(group);else expandedGroups.add(group);
  saveGroups();updateNavGroups();
}
function updateNav(){
  updateNavGroups();
  updateSpaces();
  const alerts=attentionTasks();
  $('#alerts').classList.toggle('has-alerts',alerts.length>0);
  $('#alerts').title=alerts.length+' tasks need attention';
  $('#settings').classList.toggle('on',SETTINGS.includes(view));
  const counts={Projects:S.projects.filter(p=>p.status==='active').length,Tasks:S.tasks.filter(isOpen).length,
    Clients:S.deals.filter(d=>!['paid','lost'].includes(d.stage)).length};
  document.querySelectorAll('#nav [data-view]').forEach(button=>{
    const active=button.dataset.view===view;button.classList.toggle('on',active);
    if(active)button.setAttribute('aria-current','page');else button.removeAttribute('aria-current');
    const n=counts[button.dataset.view],count=button.querySelector('.cnt');count.textContent=n||'';count.hidden=!n;
  });
}
function render(){
  if(!S)return;
  if(!VIEWS.includes(view))view='Overview';
  // Legacy inline workspace handlers assign `view` directly. Keep their URL in sync.
  setHash(true);lastRoute=location.href;if(typeof pickerCancelImportOnNavigation==='function')pickerCancelImportOnNavigation();localStorage.setItem('agent-hq.view',view);updateNav();updateShellContext();
  const pages={Missions,Overview,Projects,Tasks,Clients,Agents,Workstream,Journal,
    Portfolio:typeof Portfolio==='function'?Portfolio:null,
    'Review & Docs':typeof Collaboration==='function'?Collaboration:null,
    'Crash Lab':typeof CrashLab==='function'?CrashLab:null,
    'Security Gate':typeof SecurityGate==='function'?SecurityGate:null,
    'Visual Proof':typeof VisualProof==='function'?VisualProof:null,
    MCP:typeof MCP==='function'?MCP:null,
    Runtime:typeof RuntimeOperations==='function'?RuntimeOperations:null,
    Extensions:typeof EcosystemExtensions==='function'?EcosystemExtensions:null,
    Artifacts:typeof EcosystemArtifacts==='function'?EcosystemArtifacts:null,
    'Proof exchange':typeof EcosystemProofs==='function'?EcosystemProofs:null,
    'Evaluation Lab':typeof EcosystemEval==='function'?EcosystemEval:null,
    'Routing & releases':typeof EcosystemRouting==='function'?EcosystemRouting:null,
    'Integration receipts':typeof EcosystemIntegrations==='function'?EcosystemIntegrations:null,
    'Workflow builder':typeof WorkflowBuilder==='function'?WorkflowBuilder:null,
    Capabilities:typeof Capabilities==='function'?Capabilities:null,
    Skills:typeof Skills==='function'?Skills:null,'Rules library':typeof RulesLibrary==='function'?RulesLibrary:null,
    Access:typeof Access==='function'?Access:null,Appearance:typeof Appearance==='function'?Appearance:null};
  try{
    const projectRoute=view==='Projects'&&typeof projectWorkspaceLocation==='function'&&projectWorkspaceLocation();const page=projectRoute&&typeof ProjectWorkspace==='function'?ProjectWorkspace:pages[view];$('#app').innerHTML=page?page():'<div class="top"><h1>'+esc(view)+'</h1></div><p class="muted">This view is unavailable.</p>';
    if(SETTINGS.includes(view)){
      const tabs=document.createElement('nav');
      tabs.className='settings-tabs';
      tabs.setAttribute('aria-label','Settings');
      for(const name of SETTINGS){
        const tab=document.createElement('button');
        tab.type='button';tab.dataset.view=name;tab.textContent=name;
        if(name===view)tab.setAttribute('aria-current','page');
        tabs.append(tab);
      }
      tabs.append(document.getElementById('settings-actions').content.cloneNode(true));
      $('#app').prepend(tabs);
    }
    if(view==='Tasks'&&taskMode==='Board')wireTaskBoard();
    if(view==='Clients')wireBoard('.deal','.col','stage',(id,v)=>act({action:'deal_set',id,stage:v}));
    if(open)renderDrawer();
  }catch(e){console.error('Agent HQ view failed',e);$('#app').innerHTML='<div class="shell-error"><h1>'+esc(view)+' unavailable</h1><p>The local server responded, but this view could not render.</p><button class="btn primary" type="button" id="retry-state">Try again</button></div>'}
}
let lastRoute=location.href;
function navigate(next,{focus=false,push=true}={}){
  if(!VIEWS.includes(next))return;
  if(open)closeDrawer();
  const q=new URLSearchParams(location.search),projectRoute=q.get('open')?.startsWith('project:');
  if(push&&projectRoute){for(const k of ['open','project','tab'])q.delete(k);history.pushState(null,'',location.pathname+(q.size?'?'+q.toString():'')+'#'+viewHash(next))}
  view=next;setHash(!push);lastRoute=location.href;closeMenu(false);render();
  window.scrollTo({top:0,behavior:'auto'});if(focus)$('#app').focus({preventScroll:true});
}
function navigateProjectWorkspace(id,token,tab='summary'){
  if(typeof projectWorkspaceURL!=='function')return;
  const p=proj(Number(id));if(!p||p.scope_token!==token){toast('Project no longer available');return}
  if(open)closeDrawer();pickerTrack(p);view='Projects';const url=projectWorkspaceURL(id,token,tab);
  if(url!==location.pathname+location.search+location.hash)history.pushState(null,'',url);
  lastRoute=location.href;closeMenu(false);render();window.scrollTo({top:0,behavior:'auto'});
}
function leaveProjectWorkspace(){navigate('Projects',{focus:true})}
function syncRoute(){const next=fromHash();if(!next||location.href===lastRoute)return;lastRoute=location.href;if(open)closeDrawer();view=next;closeMenu(false);render()}
addEventListener('hashchange',syncRoute);addEventListener('popstate',syncRoute);
function updateMobileAccessibility(){
  const mobile=mobileLayout.matches,sidebar=$('#sidebar'),stage=$('#stage');
  const shown=mobile&&mobileMenuOpen;sidebar.dataset.open=String(shown);
  $('#menu').setAttribute('aria-expanded',String(shown));
  sidebar.inert=mobile&&!shown;stage.inert=shown;
  if(mobile&&!shown)sidebar.setAttribute('aria-hidden','true');else sidebar.removeAttribute('aria-hidden');
  if(shown){sidebar.setAttribute('role','dialog');sidebar.setAttribute('aria-modal','true')}
  else{sidebar.removeAttribute('role');sidebar.removeAttribute('aria-modal')}
  $('#nav-shade').hidden=!shown;document.body.classList.toggle('nav-open',shown);
}
function openMenu(){if(!mobileLayout.matches||mobileMenuOpen)return;if(open)closeDrawer();menuTrigger=$('#menu');mobileMenuOpen=true;updateMobileAccessibility();updateNavGroups(true);($('#nav [aria-current="page"]')||$('#nav-close')).focus()}
function closeMenu(restore=true){if(!mobileMenuOpen)return;mobileMenuOpen=false;updateMobileAccessibility();if(restore&&menuTrigger&&menuTrigger.isConnected)menuTrigger.focus();menuTrigger=null}
function syncLayout(){if(!mobileLayout.matches&&mobileMenuOpen){mobileMenuOpen=false;menuTrigger=null}updateMobileAccessibility()}
if(mobileLayout.addEventListener)mobileLayout.addEventListener('change',syncLayout);else mobileLayout.addListener(syncLayout);
$('#menu').onclick=openMenu;$('#nav-close').onclick=()=>closeMenu();$('#nav-shade').onclick=()=>closeMenu();
function updateThemeButton(){const current=document.documentElement.dataset.theme||(matchMedia('(prefers-color-scheme: light)').matches?'light':'dark');
  $('.theme-icon').innerHTML=navIcon(current==='light'?'moon':'sun',18);$('.theme-label').textContent=current==='light'?'Dark mode':'Light mode';
  $('#theme').title='Switch to '+(current==='light'?'dark':'light')+' mode'}
$('#theme').onclick=()=>{if(window.HQAppearance){HQAppearance.toggle();if(view==='Appearance')render();return}const r=document.documentElement;const cur=r.dataset.theme||(matchMedia('(prefers-color-scheme: light)').matches?'light':'dark');
  r.dataset.theme=cur==='light'?'dark':'light';localStorage.setItem('agent-hq.theme',r.dataset.theme);updateThemeButton()};
const themeChange=()=>{if(window.HQAppearance)HQAppearance.systemChanged();else updateThemeButton()};const themeQuery=matchMedia('(prefers-color-scheme: light)');if(themeQuery.addEventListener)themeQuery.addEventListener('change',themeChange);else themeQuery.addListener(themeChange);
document.addEventListener('click',e=>{
  if(e.target.closest('.skip-link')){e.preventDefault();$('#app').focus();$('#app').scrollIntoView();return}
  const navToggle=e.target.closest('#nav .nav-toggle');if(navToggle){toggleNavGroup(navToggle);return}
  const v=e.target.closest('[data-view]');if(v){navigate(v.dataset.view,{focus:mobileMenuOpen||e.detail===0});return}
  if(e.target.closest('#retry-state')){load();return}
  const t=e.target.closest('[data-task]');if(t&&!e.target.closest('select,button,input')){openTask(+t.dataset.task);return}
  const p=e.target.closest('[data-proj]');if(p&&!e.target.closest('select,button,input')){openProject(+p.dataset.proj);return}
  const dl=e.target.closest('[data-deal]');if(dl&&!e.target.closest('select,button,input')){open={type:'deal',id:+dl.dataset.deal};renderDrawer();return}
});
$('#shade').onclick=()=>closeDrawer();
document.addEventListener('keydown',e=>{
  if(document.querySelector('dialog[open]'))return;
  if(mobileMenuOpen){if(e.key==='Escape'){e.preventDefault();closeMenu();return}
    if(e.key==='Tab'){const items=[...$('#sidebar').querySelectorAll('button:not([disabled]),a[href],input:not([disabled])')].filter(el=>el.offsetWidth||el.offsetHeight);
      if(items.length&&((e.shiftKey&&document.activeElement===items[0])||(!e.shiftKey&&document.activeElement===items[items.length-1]))){e.preventDefault();items[e.shiftKey?items.length-1:0].focus()}}
    return;
  }
  if(e.key==='Escape'&&open){closeDrawer();return}
  if(open||e.defaultPrevented||e.target.closest('[role=dialog],dialog[open]')||e.ctrlKey||e.altKey||e.metaKey||e.target.matches('input,textarea,select,[contenteditable=true]'))return;
  const k={'1':'Overview','2':'Projects','3':'Tasks','4':'Clients','5':'Agents','6':'Journal','7':'Missions'}[e.key];
  if(k){navigate(k,{focus:true});return}
  if(e.key==='n'&&(view==='Tasks'||document.querySelector('hq-project-workspace .ws-tasks'))){e.preventDefault();const i=$('#qa');if(i)i.focus()}
});

/* Workspace search uses the current dashboard snapshot, never a remote index. */
function installWorkspaceSearch(){
  const trigger=document.createElement('button');
  trigger.type='button';
  trigger.className='jump-trigger';
  trigger.title='Search workspace';
  trigger.setAttribute('aria-label','Search workspace');
  trigger.innerHTML='<svg width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><circle cx="8.5" cy="8.5" r="6"/><path d="M13 13l5 5"/></svg>';
  trigger.setAttribute('aria-keyshortcuts','Control+k Meta+k');
  $('#nav-close').before(trigger);
  const box=document.createElement('dialog');
  box.className='jump';
  box.setAttribute('aria-label','Search workspace');
  box.innerHTML='<div class="jump-head"><input aria-label="Search workspace" role="combobox" aria-autocomplete="list" aria-expanded="true" aria-controls="jump-list" placeholder="Find a page, project or task…" autocomplete="off"><button type="button" aria-label="Close search">Esc</button></div><div id="jump-list" role="listbox" aria-label="Results"></div><div class="jump-help">↑ ↓ Navigate　 ↵ Open　 ·　 Local workspace</div>';
  document.body.append(box);
  const input=box.querySelector('input'),list=box.querySelector('#jump-list');
  let index=0,items=[];
  function select(i){
    if(!items.length)return;
    list.children[index]?.setAttribute('aria-selected','false');
    index=(i+items.length)%items.length;
    const row=list.children[index];
    row.setAttribute('aria-selected','true');
    input.setAttribute('aria-activedescendant',row.id);
    row.scrollIntoView({block:'nearest'});
  }
  function choose(i){
    const entry=items[i];
    if(!entry)return;
    box.close();
    entry.run();
  }
  function search(){
    const q=input.value.trim().toLowerCase();
    const favorites=pickerPrefs().favorites;
    const projects=S.projects.filter(p=>p.status!=='archive').map(p=>({
      title:p.name,kind:favorites.includes(p.scope_token)?'★ Project':'Project',
      run:()=>openProjectQuickDetails(p.id,p.scope_token)
    }));
    const pages=VIEWS.map(name=>({title:name,kind:groupForView(name)||'Page',run:()=>navigate(name,{focus:true})}));
    const tasks=S.tasks.map(t=>({title:t.title,kind:'Task #'+t.id,run:()=>openTask(t.id)}));
    const all=[...projects.filter(p=>p.kind.startsWith('★')),...pages,...projects.filter(p=>p.kind==='Project'),...tasks];
    items=all.filter(x=>(x.title+' '+x.kind).toLowerCase().includes(q))
      .sort((a,b)=>Number(b.title.toLowerCase().startsWith(q))-Number(a.title.toLowerCase().startsWith(q))).slice(0,60);
    list.replaceChildren();
    input.removeAttribute('aria-activedescendant');
    items.forEach(({title,kind},i)=>{
      const row=document.createElement('div'),label=document.createElement('span'),meta=document.createElement('small');
      row.id='jump-option-'+i;
      row.setAttribute('role','option');
      label.textContent=title;
      meta.textContent=kind;
      row.append(label,meta);
      row.onclick=()=>choose(i);
      list.append(row);
    });
    if(!items.length)list.textContent='No matches. Try a task number or another name.';
    select(0);
  }
  function show(){
    if(!S||open||document.querySelector('dialog[open],[role="dialog"]:not(#sidebar):not([hidden]):not([aria-hidden="true"])'))return;
    if(mobileMenuOpen)closeMenu();
    input.value='';
    box.showModal();
    search();
    input.focus();
  }
  input.oninput=search;
  input.onkeydown=e=>{
    if(e.isComposing)return;
    if(e.key==='Enter'){e.preventDefault();choose(index)}
    if(e.key==='ArrowDown'||e.key==='ArrowUp'){e.preventDefault();select(index+(e.key==='ArrowDown'?1:-1))}
  };
  box.querySelector('button').onclick=()=>box.close();
  box.onclick=e=>{if(e.target===box)box.close()};
  trigger.onclick=show;
  document.addEventListener('keydown',e=>{
    if((e.metaKey||e.ctrlKey)&&(e.code==='KeyK'||e.key.toLowerCase()==='k')&&!e.altKey&&!e.shiftKey&&!open){
      e.preventDefault();
      if(box.open)box.close();else show();
    }
  });
}
installWorkspaceSearch();

function sidebarProject(prefs){
  if(!prefs)return null;
  const route=typeof projectWorkspaceLocation==='function'&&projectWorkspaceLocation();
  if(route)return route.valid&&S.projects.find(p=>p.id===route.id&&p.scope_token===route.token);
  return S.projects.find(p=>p.scope_token===prefs.activeToken&&prefs.activeToken);
}
function updateSpaces(){
  const prefs=pickerPrefs(),active=sidebarProject(prefs);
  const projects=S.projects.filter(p=>p.status!=='archive');
  const byToken=new Map(projects.map(p=>[p.scope_token,p]));
  const choices=[...new Set([active,...prefs.favorites.map(t=>byToken.get(t)),...prefs.recent.map(t=>byToken.get(t)),...projects.filter(p=>p.status==='active')])].filter(Boolean).slice(0,4);
  const shelf=$('#spaces');
  const signature=JSON.stringify([active?.scope_token,choices.map(p=>[p.id,p.name,p.scope_token,p.section,p.visual_identity])]);
  if(shelf.dataset.signature===signature)return;
  shelf.dataset.signature=signature;
  shelf.replaceChildren();
  const heading=document.createElement('button');
  heading.type='button';heading.className='spaces-title';heading.textContent='Spaces';
  heading.title='Browse all projects';heading.onclick=()=>navigate('Projects',{focus:true});
  shelf.append(heading);
  for(const p of choices){
    const row=document.createElement('button');
    row.type='button';row.className='space-link';row.title=p.name;
    row.innerHTML=spaceMark(p)+'<span class="nav-name">'+esc(p.name)+'</span>';
    row.setAttribute('aria-pressed',String(active===p));
    row.onclick=async()=>{
      if(!S.projects.some(item=>item.scope_token===p.scope_token&&item.id===p.id))return;
      if(view==='Workflow builder'&&!await pickerSelectGlobal(String(p.id)))return;
      pickerSave({active:p.slug,activeToken:p.scope_token,branch:'',lost:false});
      F.project=String(p.id);
      pickerSelection++;
      document.dispatchEvent(new Event('hq-project-selected'));
      navigateProjectWorkspace(p.id,p.scope_token);
    };
    shelf.append(row);
  }
  if(!choices.length)heading.textContent='Spaces · Add a project';
}
function attentionTasks(){
  return (S?.tasks||[]).filter(t=>t.status==='blocked'||t.status==='review');
}
function initializeSideTools(){
  const spaces=document.createElement('section');
  spaces.id='spaces';spaces.setAttribute('aria-label','Project spaces');
  const nav=$('#nav');
  nav.append(spaces);
  // Fade only the scrollable list. Shrink the fade as the last row comes into view.
  function updateFade(){
    const remaining=nav.scrollHeight-nav.clientHeight-Math.max(0,nav.scrollTop);
    const depth=remaining>1?Math.min(40,nav.clientHeight/3,remaining):0;
    if(depth)nav.style.setProperty('--nav-fade',depth+'px');
    else nav.style.removeProperty('--nav-fade');
  }
  nav.addEventListener('scroll',updateFade,{passive:true});
  const resize=new ResizeObserver(updateFade);
  resize.observe(nav);
  for(const section of nav.children)resize.observe(section);
  const box=document.createElement('dialog');box.className='side-pop';
  document.body.append(box);
  function show(title){
    if(open||document.querySelector('dialog[open]'))return false;
    if(mobileMenuOpen)closeMenu();
    box.setAttribute('aria-label',title);
    box.innerHTML='<header><strong>'+title+'</strong><button type="button" aria-label="Close">'+navIcon('x',18)+'</button></header>';
    box.querySelector('button').onclick=()=>box.close();
    box.onclick=e=>{if(e.target===box)box.close()};
    box.showModal();
    return true;
  }
  $('#alerts').onclick=()=>{
    if(!show('Notifications'))return;
    const tasks=attentionTasks();
    if(!tasks.length)box.insertAdjacentHTML('beforeend','<p>No blocked tasks or reviews.</p>');
    for(const t of tasks){
      const row=document.createElement('button');row.className='notice';
      row.innerHTML='<small>'+esc(TST[t.status])+' · '+esc(proj(t.project_id)?.name||'Inbox')+'</small><strong>'+esc(t.title)+'</strong>';
      row.onclick=()=>{
        box.close();
        const current=S.tasks.find(item=>item.id===t.id);
        if(!current||current.project_id!==t.project_id){toast('Task changed. Reopen notifications.');return}
        const route=projectWorkspaceLocation();
        if(route&&route.id!==current.project_id)navigate('Overview');
        openTask(current.id);
      };
      box.append(row);
    }
  };
  let records=[];
  const tile=$('#limit-tile');
  const windowName=m=>m===10080?'7d':m%60===0?m/60+'h':m+'m';
  const availableWindow=r=>r&&typeof r.used==='number'&&Number.isFinite(r.used)&&r.used>=0&&r.used<=100&&
    typeof r.reset==='number'&&r.reset>Date.now()/1000&&typeof r.observed==='number'&&Number.isFinite(r.observed);
  const remaining=r=>Math.round((100-r.used)*10)/10;
  const staleWindow=r=>Date.now()/1000-r.observed>900;
  const providerWindows=provider=>records.filter(r=>r.provider===provider&&availableWindow(r)&&(r.minutes===300||r.minutes===10080));
  function providerRing(windows,info){
    const fresh=(!info||info.connected)?windows.filter(r=>!staleWindow(r)):[];
    const tight=fresh.sort((a,b)=>remaining(a)-remaining(b))[0];
    const left=tight?remaining(tight):null;
    const color=left===null?'neutral':left>=50?'green':left>=20?'amber':'red';
    const title=tight?'Tightest window: '+windowName(tight.minutes)+' · '+left+'% remaining':'No current limit observation';
    return '<svg class="limit-ring limit-ring-'+color+'" viewBox="0 0 16 16" aria-hidden="true" focusable="false"><title>'+esc(title)+'</title>'+
      '<circle class="limit-ring-track" cx="8" cy="8" r="6" fill="none" stroke-width="2.1"/>'+
      (left===null?'':'<circle class="limit-ring-value" cx="8" cy="8" r="6" fill="none" stroke-width="2.1" pathLength="100" stroke-dasharray="'+left+' '+(100-left)+'" transform="rotate(-90 8 8)"/>')+'</svg>';
  }
  function providerRow(provider){
    const label=provider==='Claude Code'?'Claude':provider;
    const info=setup[provider==='Codex'?'codex':'claude'];
    const windows=providerWindows(provider);
    const value=minutes=>{
      const r=windows.find(item=>item.minutes===minutes);
      const stale=r&&staleWindow(r);
      const left=r?remaining(r)+'%'+(stale?'*':''):'—';
      const detail=r?(stale?'Last reported; stale. ':'')+remaining(r)+'% remaining. Reported '+new Date(r.observed*1000).toLocaleString()+'. Resets '+new Date(r.reset*1000).toLocaleString():'Usage unavailable';
      return '<span class="limit-window" title="'+esc(detail)+'">'+windowName(minutes)+' <b>'+left+'</b></span>';
    };
    const unavailable=info&&!info.connected?'<span class="limit-unavailable">'+(info.detected?'Not connected':'Not detected')+'</span>':null;
    return '<span class="limit-line">'+providerRing(windows,info)+PROVIDER_MARKS[provider]+'<span class="limit-name">'+label+'</span>'+
      (unavailable||value(300)+'<span aria-hidden="true">|</span>'+value(10080))+'</span>';
  }
  const providers={codex:'Codex',claude:'Claude Code'};
  const names={codex:'Codex',claude:'Claude'};
  const headers={'X-AgentHQ':'1'};
  const connect=document.createElement('button');
  connect.type='button';connect.id='limit-connect';connect.hidden=true;
  tile.after(connect);
  let setup={},version=0,busy=false;
  const available=()=>Object.keys(names).filter(k=>setup[k]?.detected&&!setup[k].connected);
  function permission(keys){
    return [keys.includes('codex')?'Read Codex account limits':'',keys.includes('claude')?'Update Claude status line':''].filter(Boolean).join(' · ');
  }
  async function refresh(){
    const current=++version;
    const get=path=>fetch(path,{headers}).then(r=>r.ok?r.json():null).catch(()=>null);
    const [state,data]=await Promise.all([get('/api/limits/setup'),get('/api/limits')]);
    if(current!==version)return;
    records=Array.isArray(data)?data:records;
    setup=state||setup;
    tile.innerHTML=providerRow('Codex')+providerRow('Claude Code');
    tile.setAttribute('aria-label','Remaining usage limits · '+tile.innerText.replace(/\s+/g,' '));
    tile.title='Remaining limits · * last reported, stale · Connections and reset times';
    const keys=available();
    connect.hidden=!keys.length;
    connect.innerHTML='<strong>Connect '+keys.map(k=>names[k]).join(' & ')+' limits</strong><small>'+permission(keys)+'</small>';
    if(box.open&&box.querySelector('.limit-details'))details();
  }
  async function change(keys,enable){
    if(busy||!keys.length)return;
    busy=true;connect.disabled=true;
    let message='';
    try{
      const response=await fetch('/api/limits/setup',{method:'POST',headers:{...headers,'Content-Type':'application/json'},
        body:JSON.stringify({providers:keys,connect:enable})});
      if(!response.ok)throw Error();
      message=keys.map(k=>names[k]).join(' & ')+(enable?' connected':' disconnected');
      if(enable&&keys.includes('claude'))message+='. Start a Claude session to update usage.';
    }catch{
      message='Could not update usage settings. Check local file permissions and Claude status line settings.';
    }finally{
      await refresh();
      busy=false;connect.disabled=false;
      const feedback=box.querySelector('.limit-details [role=status]');
      if(box.open&&feedback)feedback.textContent=message;
      else toast(message);
    }
  }
  connect.onclick=()=>change(available(),true);
  function details(){
    const panel=box.querySelector('.limit-details');
    const focused=panel.contains(document.activeElement)?document.activeElement.dataset.provider:null;
    panel.innerHTML='<p>Account quota across all projects. Percentages show the amount remaining. The ring marks the tightest current window. Data stays on this device.</p>';
    for(const [key,provider] of Object.entries(providers)){
      const info=setup[key],samples=(!info||info.connected)?providerWindows(provider):[];
      const section=document.createElement('section');
      section.innerHTML=providerRow(provider);
      const status=document.createElement('small');
      status.textContent=!info?'Connection status unavailable':info.connected?
        (samples.length?(samples.every(r=>Date.now()/1000-r.observed>900)?'Connected · Last known usage is stale':'Connected'):'Connected · Waiting for usage from a new session'):
        info.detected?'Detected · '+permission([key]):'Not detected on this device';
      section.append(status);
      for(const r of samples){
        const row=document.createElement('small');
        row.textContent=windowName(r.minutes)+' · '+remaining(r)+'% remaining'+(staleWindow(r)?' · stale':'')+
          ' · Resets '+new Date(r.reset*1000).toLocaleString()+' · Reported '+new Date(r.observed*1000).toLocaleString()+
          (r.source==='codex_app_server'?' · Account read':r.source==='codex_session'?' · Local session':'');
        section.append(row);
      }
      if(info&&!info.managed&&(info.detected||info.connected)){
        const button=document.createElement('button');
        button.type='button';button.className='btn';button.dataset.provider=key;
        button.textContent=(info.connected?'Disconnect ':'Connect ')+names[key];
        button.onclick=()=>change([key],!info.connected);
        section.append(button);
      }
      panel.append(section);
    }
    panel.insertAdjacentHTML('beforeend','<p role="status"></p>');
    if(focused)panel.querySelector('[data-provider="'+focused+'"]')?.focus({preventScroll:true});
  }
  tile.onclick=()=>{
    if(!show('Usage limits'))return;
    box.insertAdjacentHTML('beforeend','<div class="limit-details"></div>');
    details();
    refresh();
  };
  refresh();
  setInterval(()=>{if(!document.hidden)refresh()},60000);
  document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh()});
  document.addEventListener('agenthq:onboarding-changed',()=>refresh());
}
