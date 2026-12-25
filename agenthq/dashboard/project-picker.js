/* Explicit project selection. Preferences are per browser AND per local store. */
let pickerScope='', pickerState=null;
function pickerPersist(){
  try{localStorage.setItem('agent-hq.picker.'+pickerScope,JSON.stringify(pickerState))}catch(_){}
}
function pickerPrefs(){
  const scope=S?.project_picker_scope||'ephemeral';
  if(scope!==pickerScope||!pickerState){
    const wasSelected=!!pickerState?.activeToken;
    let raw={};
    try{raw=JSON.parse(localStorage.getItem('agent-hq.picker.'+scope)||'{}')||{}}catch(_){}
    const list=k=>Array.isArray(raw[k])?raw[k].filter(v=>typeof v==='string').slice(0,200):[];
    pickerScope=scope;
    pickerState={favorites:list('favorites'),recent:list('recent'),mode:['favorites','recent'].includes(raw.mode)?raw.mode:'all',
      query:typeof raw.query==='string'?raw.query.slice(0,240):'',section:Object.hasOwnProperty.call(SECT,raw.section)?raw.section:'all',
      active:typeof raw.active==='string'?raw.active:'',activeToken:typeof raw.activeToken==='string'?raw.activeToken:'',
      branch:typeof raw.branch==='string'?raw.branch:'',archived:raw.archived===true,lost:raw.lost===true||(!raw.activeToken&&(wasSelected||!!raw.active))};
    const previous=S.projects.find(p=>p.scope_token===pickerState.activeToken&&pickerState.activeToken);
    F.project=previous?String(previous.id):'';
    workspaceProjectQuery=pickerState.query;psec=pickerState.section;showArchived=pickerState.archived;
  }
  if(pickerState.activeToken&&!S.projects.some(p=>p.scope_token===pickerState.activeToken)){
    Object.assign(pickerState,{active:'',activeToken:'',branch:'',lost:true});
    F.project='';pickerSelection++;pickerPersist();
  }
  // Existing projects may be renamed without changing their registration nonce.
  if(pickerState.activeToken){
    pickerState.active=S.projects.find(p=>p.scope_token===pickerState.activeToken)?.slug||'';
  }else if(pickerState.active){
    pickerState.active='';pickerState.lost=true;pickerPersist();
  }
  return pickerState;
}
function pickerSave(fields){
  Object.assign(pickerPrefs(),fields);pickerPersist();
}
function pickerFilter(key,val){
  pickerSave({[key]:val});
  if(key==='section')psec=val;
  if(key==='archived')showArchived=val;
  render();
}
function pickerTrack(p){
  if(!p)return;
  pickerSave({recent:[p.scope_token,...pickerPrefs().recent.filter(s=>s!==p.scope_token)].slice(0,30)});
}
function pickerStar(id){
  const p=proj(id);if(!p)return;
  const prev=pickerPrefs().favorites;
  pickerSave({favorites:prev.includes(p.scope_token)?prev.filter(s=>s!==p.scope_token):[p.scope_token,...prev].slice(0,200)});
  render();document.getElementById('picker-star')?.focus();
}
function pickerButtons(){
  const pref=pickerPrefs();
  return '<div class="tabs2 ws-tabs" role="group" aria-label="Project library">'+[['all','All'],['favorites','Favorites'],['recent','Recent']].map(([key,title])=>
    '<button type="button" aria-pressed="'+(pref.mode===key)+'" class="'+(pref.mode===key?'on':'')+'" onclick="pickerFilter(\'mode\',\''+key+'\')">'+title+'</button>').join('')+'</div>';
}
async function pickerImport(form){
  const button=form.querySelector('button');const feedback=form.querySelector('[role=status]');
  button.disabled=true;feedback.textContent='Checking repository…';
  let result;
  try{
    const r=await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json','X-AgentHQ':'1'},
      body:JSON.stringify({action:'project_import',path:form.elements.root.value})});
    result=await r.json();if(!r.ok||!result.ok)throw Error(result.error||'Import failed.');
    // Import opens details directly. Preserve the operator's filters and search.
    await load();if(proj(result.id)?.scope_token!==result.scope_token)throw Error('Project changed. Select again.');openProject(result.id);toast(result.existing?'Already tracked':'Project imported');
  }catch(e){feedback.textContent=e.message||'Cannot reach local server.'}
  finally{button.disabled=false}
}
let pickerSelection=0;
async function pickerSelectBoard(id,go){
  pickerPrefs();
  const turn=++pickerSelection, p=proj(+id);
  F.project=p?String(p.id):'';
  pickerSave({active:p?p.slug:'',activeToken:p?p.scope_token:'',branch:'',lost:false});
  if(go){if(open)closeDrawer();navigate('Tasks')}else render();
  if(!p)return;
  try{
    const r=await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json','X-AgentHQ':'1'},body:JSON.stringify({action:'project_context',id:p.id,project_token:p.scope_token})});
    if(r.status===409){await load();return}if(!r.ok)return;const data=await r.json();
    if(data.id===p.id&&data.scope_token===p.scope_token&&turn===pickerSelection&&F.project===String(p.id)&&pickerPrefs().activeToken===p.scope_token){
      pickerSave({branch:typeof data.branch==='string'?data.branch:''});
      const hint=document.querySelector('[data-picker-branch]');if(hint)hint.textContent=pickerBranchHint();
    }
  }catch(_){}
}
function pickerBranchHint(){return pickerPrefs().branch?'Branch at selection: '+pickerPrefs().branch:'Branch not recorded';}
function pickerContext(){
  const prefs=pickerPrefs(),p=S.projects.find(x=>x.scope_token===prefs.activeToken&&prefs.activeToken);
  if(prefs.lost)return '<div class="ws-top-note" role="status">Previous project is no longer available. Choose a repository again or explicitly select Inbox. <button class="btn sm" onclick="pickerSelectBoard(\'\',true)">Use Inbox</button></div>';
  if(!p)return '';
  return '<p class="ws-top-note"><strong>Task board: '+esc(p.name)+'</strong> · <span data-picker-branch>'+esc(pickerBranchHint())+'</span></p>';
}
function openProjectImport(){
  navigate('Projects');const details=document.querySelector('.picker-import');
  if(details){details.open=true;details.querySelector('input')?.focus();}
}
function pickerForm(){return '<details class="picker-import"><summary>Import repository</summary><form onsubmit="event.preventDefault();pickerImport(this)"><label for="picker-root">Absolute local Git root</label><input id="picker-root" name="root" type="text" autocomplete="off" placeholder="/path/to/project" required><button type="submit" class="btn primary">Import this folder</button><small>Registers only the folder you enter. No scan, clone or agent launch.</small><span role="status" aria-live="polite"></span></form></details>';}
document.addEventListener('keydown',e=>{
  if(view!=='Projects'||open||mobileMenuOpen||e.ctrlKey||e.altKey||e.metaKey||e.target.matches('input,textarea,select,[contenteditable=true]'))return;
  if(e.key==='/'){e.preventDefault();document.getElementById('workspace-project-search')?.focus();return}
  const cards=[...document.querySelectorAll('.ws-projects [data-proj]')],ix=cards.indexOf(e.target);
  if(ix>=0&&['ArrowDown','ArrowRight','ArrowUp','ArrowLeft','Home','End'].includes(e.key)){
    e.preventDefault();const n=e.key==='Home'?0:e.key==='End'?cards.length-1:ix+(['ArrowDown','ArrowRight'].includes(e.key)?1:-1);
    cards[Math.max(0,Math.min(n,cards.length-1))]?.focus();
  }
});
