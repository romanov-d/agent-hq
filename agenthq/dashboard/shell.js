"use strict";
/* ---------- state ---------- */
const NAV_GROUPS=[
  ['Workspace',[['Overview','house'],['Missions','target'],['Projects','folder'],['Tasks','list-checks'],['Agents','robot'],['Journal','notebook']]],
  ['Tools',[['Crash Lab','bug'],['Security Gate','shield-check'],['Visual Proof','check'],['Capabilities','squares-four'],['Skills','books'],['Access','shield-check']]],
  ['Business',[['Clients','users']]]
];
const VIEWS=NAV_GROUPS.flatMap(([,items])=>items.map(([name])=>name));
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
    if(deep&&!deepDone){deepDone=true;const[t,i]=deep.split(':');if(['task','deal','project'].includes(t)&&+i){const token=new URLSearchParams(location.search).get('project');if(t==='project'&&token&&proj(+i)?.scope_token!==token){toast('Project link no longer matches a registered repository.')}else {open={type:t,id:+i,...(t==='project'?{scopeToken:proj(+i)?.scope_token}:{})};$('#drawer').style.transition='none'}}}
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
  nav.innerHTML=NAV_GROUPS.map(([group,items],i)=>'<section class="nav-group" aria-labelledby="group-'+i+'">'
    +'<div class="nav-label" id="group-'+i+'">'+esc(group)+'</div>'
    +items.map(([title,ic])=>'<button type="button" class="nav-row" data-view="'+esc(title)+'" aria-label="'+esc(title)+'">'
      +navIcon(ic)+'<span class="nav-name">'+esc(title)+'</span><span class="cnt" aria-hidden="true" hidden></span></button>').join('')+'</section>').join('');
  if(typeof brandMark==='function')document.querySelectorAll('.brand-mark').forEach(el=>{el.innerHTML=brandMark(28)});
  $('#menu').innerHTML=navIcon('list',23);$('#nav-close').innerHTML=navIcon('x',22);
  const savedTheme=localStorage.getItem('agent-hq.theme');
  if(savedTheme==='light'||savedTheme==='dark')document.documentElement.dataset.theme=savedTheme;
  updateThemeButton();updateMobileAccessibility();
}
function setHash(replace=false){
  if(!view||fromHash()===view)return;
  const url=location.pathname+location.search+'#'+viewHash(view);
  history[replace?'replaceState':'pushState'](null,'',url);
}
function updateNav(){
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
  setHash(true);localStorage.setItem('agent-hq.view',view);updateNav();
  const pages={Missions,Overview,Projects,Tasks,Clients,Agents,Journal,
    'Crash Lab':typeof CrashLab==='function'?CrashLab:null,
    'Security Gate':typeof SecurityGate==='function'?SecurityGate:null,
    'Visual Proof':typeof VisualProof==='function'?VisualProof:null,
    Capabilities:typeof Capabilities==='function'?Capabilities:null,
    Skills:typeof Skills==='function'?Skills:null,
    Access:typeof Access==='function'?Access:null};
  try{
    const page=pages[view];$('#app').innerHTML=page?page():'<div class="top"><h1>'+esc(view)+'</h1></div><p class="muted">This view is unavailable.</p>';
    if(view==='Tasks'&&taskMode==='Board')wireBoard('.tc','.col','status',(id,v)=>act({action:'board_edit',id,revision:S.tasks.find(t=>t.id===id)?.revision,status:v}));
    if(view==='Clients')wireBoard('.deal','.col','stage',(id,v)=>act({action:'deal_set',id,stage:v}));
    if(open)renderDrawer();
  }catch(e){console.error('Agent HQ view failed',e);$('#app').innerHTML='<div class="shell-error"><h1>'+esc(view)+' unavailable</h1><p>The local server responded, but this view could not render.</p><button class="btn primary" type="button" id="retry-state">Try again</button></div>'}
}
function navigate(next,{focus=false,push=true}={}){
  if(!VIEWS.includes(next))return;
  if(open)closeDrawer();
  view=next;setHash(!push);closeMenu(false);render();
  window.scrollTo({top:0,behavior:'auto'});if(focus)$('#app').focus({preventScroll:true});
}
function syncRoute(){const next=fromHash();if(next&&next!==view)navigate(next,{focus:false,push:false})}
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
function openMenu(){if(!mobileLayout.matches||mobileMenuOpen)return;if(open)closeDrawer();menuTrigger=$('#menu');mobileMenuOpen=true;updateMobileAccessibility();($('#nav [aria-current="page"]')||$('#nav-close')).focus()}
function closeMenu(restore=true){if(!mobileMenuOpen)return;mobileMenuOpen=false;updateMobileAccessibility();if(restore&&menuTrigger&&menuTrigger.isConnected)menuTrigger.focus();menuTrigger=null}
function syncLayout(){if(!mobileLayout.matches&&mobileMenuOpen){mobileMenuOpen=false;menuTrigger=null}updateMobileAccessibility()}
if(mobileLayout.addEventListener)mobileLayout.addEventListener('change',syncLayout);else mobileLayout.addListener(syncLayout);
$('#menu').onclick=openMenu;$('#nav-close').onclick=()=>closeMenu();$('#nav-shade').onclick=()=>closeMenu();
function updateThemeButton(){const current=document.documentElement.dataset.theme||(matchMedia('(prefers-color-scheme: light)').matches?'light':'dark');
  $('.theme-icon').innerHTML=navIcon(current==='light'?'moon':'sun',18);$('.theme-label').textContent=current==='light'?'Dark mode':'Light mode';
  $('#theme').title='Switch to '+(current==='light'?'dark':'light')+' mode'}
$('#theme').onclick=()=>{const r=document.documentElement;const cur=r.dataset.theme||(matchMedia('(prefers-color-scheme: light)').matches?'light':'dark');
  r.dataset.theme=cur==='light'?'dark':'light';localStorage.setItem('agent-hq.theme',r.dataset.theme);updateThemeButton()};
const themeQuery=matchMedia('(prefers-color-scheme: light)');if(themeQuery.addEventListener)themeQuery.addEventListener('change',updateThemeButton);else themeQuery.addListener(updateThemeButton);
document.addEventListener('click',e=>{
  if(e.target.closest('.skip-link')){e.preventDefault();$('#app').focus();$('#app').scrollIntoView();return}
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
  if(open||e.ctrlKey||e.altKey||e.metaKey||e.target.matches('input,textarea,select,[contenteditable=true]'))return;
  const k={'1':'Overview','2':'Projects','3':'Tasks','4':'Clients','5':'Agents','6':'Journal','7':'Missions'}[e.key];
  if(k){navigate(k,{focus:true});return}
  if(e.key==='n'&&view==='Tasks'){e.preventDefault();const i=$('#qa');if(i)i.focus()}
});
