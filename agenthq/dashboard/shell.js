"use strict";
/* ---------- state ---------- */
const PINNED_NAV=[['Overview','house'],['Projects','folder'],['Tasks','list-checks'],['Agents','robot']];
const NAV_GROUPS=[
  ['Workspace','squares-four',[['Missions','target'],['Portfolio','squares-four'],['Workstream','notebook'],['Journal','notebook'],['Clients','users']]],
  ['Verification','shield-check',[['Review & Docs','check'],['Crash Lab','bug'],['Security Gate','shield-check'],['Visual Proof','check'],['Proof exchange','shield-check'],['Evaluation Lab','target']]],
  ['Engineering','git-branch',[['Runtime','gauge'],['Extensions','squares-four'],['Artifacts','notebook'],['Routing & releases','target'],['Integration receipts','notebook'],['Workflow builder','squares-four']]],
  ['Settings','gear',[['Capabilities','squares-four'],['Skills','books'],['Rules library','books'],['MCP','squares-four'],['Access','shield-check'],['Appearance','sun']]]
];
const VIEWS=[...PINNED_NAV,...NAV_GROUPS.flatMap(([, ,items])=>items)].map(([name])=>name);
const NAV_PREFS='agent-hq.nav-groups.v1';
function storedGroups(){
  try{const raw=JSON.parse(localStorage.getItem(NAV_PREFS)||'[]');
    return new Set(Array.isArray(raw)?NAV_GROUPS.map(([g])=>g).filter(g=>raw.includes(g)):[]);
  }catch(_){return new Set()}
}
const expandedGroups=storedGroups();
let navLastView;
const groupForView=name=>NAV_GROUPS.find(([, ,items])=>items.some(([v])=>v===name))?.[0];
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
async function load(){
  const sequence=++loadSequence;loading=true;
  try{const r=await fetch('/api/state');if(!r.ok)throw Error('state unavailable');const state=await r.json();if(sequence!==loadSequence)return;S=state;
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
function initializeShell(){
  const nav=$('#nav');
  const row=([title,ic],showIcon)=>'<button type="button" class="nav-row" data-view="'+esc(title)+'" aria-label="'+esc(title)+'">'
    +(showIcon?navIcon(ic):'')+'<span class="nav-name">'+esc(title)+'</span><span class="cnt" aria-hidden="true" hidden></span></button>';
  nav.innerHTML='<div class="nav-pinned">'+PINNED_NAV.map(item=>row(item,true)).join('')+'</div>'
    +NAV_GROUPS.map(([group,ic,items],i)=>'<section class="nav-group" data-nav-group="'+esc(group)+'">'
      +'<button type="button" class="nav-toggle" id="group-'+i+'" aria-expanded="false" aria-controls="group-items-'+i+'">'
      +navIcon(ic)+'<span class="nav-name">'+esc(group)+'</span><span class="nav-caret" aria-hidden="true">'+navIcon('caret-down',13)+'</span></button>'
      +'<div class="nav-items" role="group" id="group-items-'+i+'" aria-labelledby="group-'+i+'" hidden>'+items.map(item=>row(item,false)).join('')+'</div></section>').join('');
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
  const project=prefs&&S.projects.find(p=>p.scope_token===prefs.activeToken&&prefs.activeToken);
  const title=!S?'Loading projects…':prefs?.lost?'Choose project':project?project.name:'All projects';
  const branch=project&&prefs.branch;
  const projectScoped=typeof pickerScopeView==='function'&&pickerScopeView(view);
  const boardRoute=view==='Projects'||view==='Tasks', scopeLabel=boardRoute?'Task board':projectScoped?'Project scope':'Workspace scope';
  const sub=!S?scopeLabel:prefs?.lost?'Previous selection unavailable':branch?scopeLabel+' · '+branch:scopeLabel;
  for(const id of ['shell-project','mobile-project']){
    const b=document.getElementById(id),select=document.getElementById(id+'-select');
    b.disabled=!S;select.disabled=!S;
    b.innerHTML=(window.HQProjectIdentity?HQProjectIdentity.markup(project,17,'scope-glyph'):'<span class="scope-glyph">'+navIcon('folder',17)+'</span>')+'<span class="scope-copy"><strong>'+esc(title)+'</strong><small>'+esc(sub)+'</small></span>'+navIcon('caret-down',13);
    b.title=(view==='Projects'?'Choose a project and open Tasks':projectScoped?'Choose project scope for '+view:boardRoute?'Choose a task board project':'Choose active project; aggregate view unchanged')+(branch?' (branch at selection: '+branch+')':'');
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
  if((revealActive||navLastView!==view)&&active&&!expandedGroups.has(active)){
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
  if(expandedGroups.has(group))expandedGroups.delete(group);else expandedGroups.add(group);
  saveGroups();updateNavGroups();
}
function updateNav(){
  updateNavGroups();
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
  if(mobileMenuOpen){if(e.key==='Escape'){e.preventDefault();closeMenu();return}
    if(e.key==='Tab'){const items=[...$('#sidebar').querySelectorAll('button:not([disabled]),a[href],input:not([disabled])')].filter(el=>el.offsetWidth||el.offsetHeight);
      if(items.length&&((e.shiftKey&&document.activeElement===items[0])||(!e.shiftKey&&document.activeElement===items[items.length-1]))){e.preventDefault();items[e.shiftKey?items.length-1:0].focus()}}
    return;
  }
  if(e.key==='Escape'&&open){closeDrawer();return}
  if(open||e.defaultPrevented||e.target.closest('[role=dialog],dialog[open]')||e.ctrlKey||e.altKey||e.metaKey||e.target.matches('input,textarea,select,[contenteditable=true]'))return;
  const k={'1':'Overview','2':'Projects','3':'Tasks','4':'Clients','5':'Agents','6':'Journal','7':'Missions'}[e.key];
  if(k){navigate(k,{focus:true});return}
  if(e.key==='n'&&view==='Tasks'){e.preventDefault();const i=$('#qa');if(i)i.focus()}
});

/* Workspace search uses the current dashboard snapshot, never a remote index. */
function installWorkspaceSearch(){
  const trigger=document.createElement('button');
  trigger.type='button';
  trigger.className='jump-trigger';
  trigger.innerHTML='<svg width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><circle cx="8" cy="8" r="6"/><path d="M13 13l5 5"/></svg>Search<kbd></kbd>';
  trigger.querySelector('kbd').textContent=/Mac/.test(navigator.platform)?'⌘ K':'Ctrl K';
  trigger.setAttribute('aria-keyshortcuts','Control+k Meta+k');
  $('#nav').before(trigger);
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
