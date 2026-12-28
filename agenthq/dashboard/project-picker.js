/* Explicit project selection. Preferences are per browser AND per local store. */
let pickerScope='', pickerState=null;
function pickerPersist(){
  try{localStorage.setItem('agent-hq.picker.'+pickerScope,JSON.stringify(pickerState))}catch(_){}
}
function pickerPrefs(){
  const scope=S?.project_picker_scope||'ephemeral';
  if(scope!==pickerScope||!pickerState){
    const wasSelected=!!pickerState?.activeToken;
    if(pickerState)pickerSelection++; // an exact store replacement invalidates local remembered scope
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
  return '<div class="tabs2 ws-tabs picker-library-tabs" role="group" aria-label="Project library">'+[['all','All'],['favorites','Favorites'],['recent','Recent']].map(([key,title])=>
    '<button type="button" aria-pressed="'+(pref.mode===key)+'" class="'+(pref.mode===key?'on':'')+'" onclick="pickerFilter(\'mode\',\''+key+'\')">'+title+'</button>').join('')+'</div>';
}
// A native dialog can outlive a periodic render. Keep one explicit request
// bound to the current local store, not to an ephemeral form/button node.
let pickerImportRun=null,pickerImportNotice='',pickerImportDraft='',pickerImportStore='';
function pickerImportSync(){
  const scope=S?.project_picker_scope||'ephemeral';
  if(scope!==pickerImportStore){pickerImportStore=scope;pickerImportRun=null;pickerImportNotice='';pickerImportDraft='';}
}
function pickerImportUpdate(){
  const form=document.querySelector('.picker-import');if(!form)return;
  const busy=!!pickerImportRun, feedback=form.querySelector('[data-picker-import-status]');
  form.querySelectorAll('[data-native-picker],[data-picker-import-submit]').forEach(btn=>{btn.disabled=busy;});
  const input=form.querySelector('#picker-root');if(input)input.disabled=busy;
  if(feedback){feedback.textContent=pickerImportNotice;feedback.hidden=!pickerImportNotice;}
}
function pickerImportIsCurrent(run){return pickerImportRun===run&&run.store===(S?.project_picker_scope||'ephemeral');}
function pickerLibraryVisible(){return view==='Projects'&&!(typeof projectWorkspaceLocation==='function'&&projectWorkspaceLocation());}
function pickerImportCanApply(run){return pickerImportIsCurrent(run)&&!run.cancelled&&pickerLibraryVisible();}
// Navigation away from the library irreversibly abandons this chooser's UI
// intent, even if the user later returns before the native dialog resolves.
function pickerCancelImportOnNavigation(){if(pickerImportRun&&!pickerLibraryVisible()){pickerImportRun.cancelled=true;pickerImportNotice='';}}
function pickerImportStatus(run,message){if(!pickerImportCanApply(run))return;pickerImportNotice=message;pickerImportUpdate();}
function pickerImportStart(message){
  pickerImportSync();if(pickerImportRun)return null;
  const run={store:pickerImportStore};pickerImportRun=run;pickerImportStatus(run,message);return run;
}
function pickerImportFinish(run){
  if(pickerImportRun!==run)return;pickerImportRun=null;if(run.cancelled||!pickerLibraryVisible())pickerImportNotice='';pickerImportUpdate();
  if(pickerLibraryVisible()&&!open&&document.activeElement===document.body&&pickerImportNotice){
    document.querySelector('[data-native-picker],#picker-root')?.focus({preventScroll:true});
  }
}
async function pickerImportPath(run,requested){
  if(!pickerImportCanApply(run))return;
  pickerImportStatus(run,'Checking repository…');
  const r=await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json','X-AgentHQ':'1'},
    body:JSON.stringify({action:'project_import',path:requested})});
  const result=await r.json();if(!r.ok||!result.ok)throw Error(result.error||'Import failed.');
  if(!pickerImportIsCurrent(run))return;
  pickerImportDraft='';pickerImportNotice='';await load();
  if(!pickerImportIsCurrent(run))return;
  if(proj(result.id)?.scope_token!==result.scope_token)throw Error('Project changed. Select again.');
  if(pickerImportCanApply(run)){
    // Use the full project workspace when present; never make a second
    // selection/folder scan. Earlier installations retain the details drawer.
    if(typeof navigateProjectWorkspace==='function')navigateProjectWorkspace(result.id,result.scope_token,'summary');else openProject(result.id);
  }
  toast(result.existing?'Already tracked':'Project imported');
}
async function pickerImport(form){
  pickerImportSync();if(S?.project_native_picker===true||pickerImportRun)return;
  const requested=form.elements.root.value;if(!requested.trim()){pickerImportNotice='Enter a local Git root.';pickerImportUpdate();return;}
  const run=pickerImportStart('Checking repository…');if(!run)return;
  try{await pickerImportPath(run,requested);}catch(e){pickerImportStatus(run,e.message||'Cannot reach local server.');}
  finally{pickerImportFinish(run);}
}
async function pickerChooseFolder(button){
  pickerImportSync();if(S?.project_native_picker!==true||button.disabled||pickerImportRun)return;
  const run=pickerImportStart('Choose a folder in the macOS window…');if(!run)return;
  try{
    const r=await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json','X-AgentHQ':'1'},body:JSON.stringify({action:'project_choose_folder'})});
    const value=await r.json();if(!pickerImportCanApply(run))return;
    if(!r.ok)throw Error('Folder chooser unavailable. Try again.');
    if(value.status==='cancelled'){pickerImportStatus(run,'No folder selected.');return;}
    if(value.status==='busy'){pickerImportStatus(run,'A folder chooser is already open.');return;}
    if(value.status!=='selected'||typeof value.path!=='string')throw Error('Folder chooser unavailable. Try again.');
    await pickerImportPath(run,value.path);
  }catch(e){pickerImportStatus(run,e.message||'Folder chooser unavailable. Try again.');}
  finally{pickerImportFinish(run);}
}

let pickerSelection=0;
// Changing the global project is not a request to navigate away. Projects
// retains the deliberate open-board shortcut; aggregate routes stay aggregate.
const PROJECT_SCOPE_VIEWS=new Set(['Missions','Agents','Journal','Workstream','Review & Docs','Runtime','MCP','Skills','Rules library','Crash Lab','Security Gate','Visual Proof','Extensions','Artifacts','Proof exchange','Routing & releases','Integration receipts','Workflow builder']);
function pickerScopeView(name){return PROJECT_SCOPE_VIEWS.has(name)}
async function pickerSelectGlobal(id){
  pickerPrefs();
  const p=id===''?null:proj(Number(id));
  if(id!==''&&(!p||!p.scope_token)){updateShellContext();return false}
  if(view==='Workflow builder'){
    const editor=document.querySelector('hq-workflow-builder');
    if(editor?.saving){toast('Wait for the current draft save.');updateShellContext();return false}
    if(editor?.draftDirty&&!window.confirm('Discard unsaved workflow changes and switch project scope?')){
      updateShellContext();return false;
    }
  }
  if(open)closeDrawer();closeMenu(false);
  await pickerSelectBoard(id,view==='Projects');
  return true;
}
async function pickerSelectBoard(id,go,{expectedToken,destination}={}){
  pickerPrefs();
  const p=proj(+id);
  // A workspace shortcut carries its exact registration. Do not silently
  // select a replacement project or All Projects if that registration expired.
  if(expectedToken!==undefined&&(!p||p.scope_token!==expectedToken)){toast('Project no longer available');return false}
  const turn=++pickerSelection;
  F.project=p?String(p.id):'';
  pickerSave({active:p?p.slug:'',activeToken:p?p.scope_token:'',branch:'',lost:false});
  // Only an explicit choice supersedes page filters. A background refresh or
  // changed registration must never widen a remembered scope.
  document.dispatchEvent(new Event('hq-project-selected'));
  if(go||destination){if(open)closeDrawer();navigate(destination||'Tasks')}else render();
  if(!p)return;
  try{
    const r=await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json','X-AgentHQ':'1'},body:JSON.stringify({action:'project_context',id:p.id,project_token:p.scope_token})});
    if(r.status===409){await load();return}if(!r.ok)return;const data=await r.json();
    if(data.id===p.id&&data.scope_token===p.scope_token&&turn===pickerSelection&&F.project===String(p.id)&&pickerPrefs().activeToken===p.scope_token){
      pickerSave({branch:typeof data.branch==='string'?data.branch:''});
      const hint=document.querySelector('[data-picker-branch]');if(hint)hint.textContent=pickerBranchHint();
      if(typeof updateShellContext==='function')updateShellContext();
    }
  }catch(_){}
}
function pickerBranchHint(){return pickerPrefs().branch?'Branch at selection: '+pickerPrefs().branch:'Branch not recorded';}
function pickerContext(){
  const prefs=pickerPrefs(),p=S.projects.find(x=>x.scope_token===prefs.activeToken&&prefs.activeToken);
  if(prefs.lost)return '<div class="picker-context picker-context-lost" role="status"><span class="picker-context-icon">'+icon('warning',19)+'</span><div class="picker-context-copy"><strong>Project selection expired</strong><span>Previous project is no longer available. Choose a repository again or explicitly select Inbox.</span></div><button class="btn sm" onclick="pickerSelectBoard(\'\',true)">Use Inbox</button></div>';
  if(!p)return '';
  return '<div class="picker-context" aria-label="Selected task board repository">'+(window.HQProjectIdentity?HQProjectIdentity.markup(p,20,'picker-context-icon'):'<span class="picker-context-icon">'+icon('folder',20)+'</span>')+'<div class="picker-context-copy"><span>Task board scope</span><strong>'+esc(p.name)+'</strong></div><span class="picker-context-branch">'+icon('git-branch',15)+'<span data-picker-branch aria-live="polite">'+esc(pickerBranchHint())+'</span></span></div>';
}
function openProjectImport(){
  navigate('Projects');const native=document.querySelector('[data-native-picker]');
  if(native){native.focus();pickerChooseFolder(native);}else document.querySelector('#picker-root')?.focus();
}
function pickerForm(){
  pickerImportSync();const native=S?.project_native_picker===true,busy=!!pickerImportRun,disabled=busy?' disabled':'';
  const feedback='<span class="picker-import-status" role="status" aria-live="polite" data-picker-import-status'+(pickerImportNotice?'':' hidden')+'>'+esc(pickerImportNotice)+'</span>';
  return native?'<div class="picker-import picker-import-native"><button type="button" class="btn primary" data-native-picker onclick="pickerChooseFolder(this)"'+disabled+'>'+icon('plus',17)+'<span>Import repository</span></button>'+feedback+'</div>':
    '<form class="picker-import picker-import-manual" data-manual-picker onsubmit="event.preventDefault();pickerImport(this)"><label class="ws-sr" for="picker-root">Absolute local Git root</label><input id="picker-root" name="root" type="text" autocomplete="off" placeholder="Local Git root path" value="'+esc(pickerImportDraft)+'" oninput="pickerImportDraft=this.value"'+disabled+' required><button type="submit" class="btn primary" data-picker-import-submit'+disabled+'>'+icon('plus',17)+'<span>Import repository</span></button>'+feedback+'</form>';
}

document.addEventListener('keydown',e=>{
  if(!pickerLibraryVisible()||open||mobileMenuOpen||e.ctrlKey||e.altKey||e.metaKey||e.target.matches('input,textarea,select,[contenteditable=true]'))return;
  if(e.key==='/'){e.preventDefault();document.getElementById('workspace-project-search')?.focus();return}
  const cards=[...document.querySelectorAll('.ws-projects [data-proj]')],ix=cards.indexOf(e.target);
  if(ix>=0&&['ArrowDown','ArrowRight','ArrowUp','ArrowLeft','Home','End'].includes(e.key)){
    e.preventDefault();const n=e.key==='Home'?0:e.key==='End'?cards.length-1:ix+(['ArrowDown','ArrowRight'].includes(e.key)?1:-1);
    cards[Math.max(0,Math.min(n,cards.length-1))]?.focus();
  }
});

/* Accessible progressive picker. The real select (including option scope tokens,
 * validation, form submission and change handlers) stays the source of truth.
 * Opt in with data-hq-picker; data-hq-trigger can name an external real button. */
window.HQPicker = (() => {
  const selector='select[data-hq-picker],#workspace-task-project,#workspace-task-assignee,#ws-field-project_id,#mission-switch';
  const registered=new WeakMap();
  const opts=s=>Array.from(s.options);
  let popup=null,serial=0,refreshQueued=false;
  const isMobile=()=>window.matchMedia('(max-width:640px)').matches;
  const byId=id=>document.getElementById(id);
  const el=(name,cls,text)=>{const a=document.createElement(name);if(cls)a.className=cls;if(text!==undefined)a.textContent=text;return a;};
  const svg=(name,size=16)=>{const a=el('span','hq-picker-glyph');a.setAttribute('aria-hidden','true');a.innerHTML=icon(name,size);return a;};
  function labelText(node){
    if(!node)return '';
    // An implicit <label> can contain both the native select/options and our
    // generated control. Neither is part of the actual field caption.
    const copy=node.cloneNode(true);
    copy.querySelectorAll('select,input,textarea,button,svg,[aria-hidden="true"]').forEach(n=>n.remove());
    return (copy.textContent||'').replace(/\s+/g,' ').trim();
  }
  function nativeLabel(s){
    const explicit=s.dataset.hqLabel||s.getAttribute('aria-label');
    if(explicit)return explicit;
    const ids=(s.getAttribute('aria-labelledby')||'').split(/\s+/).filter(Boolean);
    const labelled=ids.map(id=>labelText(byId(id))).filter(Boolean).join(' ');
    return labelled||labelText(s.labels?.[0])||'Choose an option';
  }
  const disabled=o=>o.disabled||o.parentElement?.tagName==='OPTGROUP'&&o.parentElement.disabled;
  const hidden=o=>o.hidden||o.parentElement?.tagName==='OPTGROUP'&&o.parentElement.hidden;
  const optionIdentity=o=>JSON.stringify([o.value,o.textContent,o.dataset.projectToken||'',!!disabled(o),!!hidden(o),o.parentElement?.label||'']);
  const optionSignature=s=>JSON.stringify([s.selectedIndex,...opts(s).map(optionIdentity)]);
  const projectPicker=s=>s.hasAttribute('data-hq-projects')||s.id==='workspace-task-project'||s.id==='ws-field-project_id';
  function projectForOption(s,o){
    if(!o||!projectPicker(s)||!o.value||!S?.projects)return null;
    const p=S.projects.find(x=>String(x.id)===o.value);
    return p&&(!o.dataset.projectToken||o.dataset.projectToken===p.scope_token)?p:null;
  }
  function projectInfo(s,o){
    const p=projectForOption(s,o);
    if(!p)return '';
    const bits=[];
    // A slug disambiguates duplicate/renamed projects; do not repeat every
    // ordinary name as a nearly identical second line.
    const normal=String(p.name||'').trim().toLowerCase().replace(/[^a-z0-9]+/g,'-').replace(/^-+|-+$/g,'');
    const duplicate=S.projects.some(x=>x.id!==p.id&&x.name===p.name);
    if(p.slug&&(duplicate||(normal&&p.slug!==normal)))bits.push(p.slug);
    if(p.status==='archive')bits.push('Archived');
    const pref=pickerPrefs();
    if(pref.activeToken===p.scope_token&&pref.branch)bits.push(pref.branch);
    return bits.join(' · ');
  }
  function sync(s,entry){
    const t=entry.trigger;
    if(t.disabled!==s.disabled)t.disabled=s.disabled;
    if(!entry.external){
      const o=s.options[s.selectedIndex],value=o?o.textContent.trim():'Choose…';
      if(entry.value.textContent!==value)entry.value.textContent=value;
      if(entry.glyph&&window.HQProjectIdentity)HQProjectIdentity.apply(entry.glyph,projectForOption(s,o),16);
      const label=nativeLabel(s)+': '+value;
      if(t.getAttribute('aria-label')!==label)t.setAttribute('aria-label',label);
    }
  }
  function attach(s){
    if(!(s instanceof HTMLSelectElement)||s.multiple||s.size>1)return null;
    const existing=registered.get(s);
    if(existing?.trigger.isConnected){sync(s,existing);return existing;}
    const external=s.dataset.hqTrigger&&byId(s.dataset.hqTrigger);
    if(s.dataset.hqTrigger&&!external)return null;
    const t=external||el('button','hq-picker-trigger');
    let value=null,glyph=null;
    if(!external){
      t.type='button';
      if(projectPicker(s)){glyph=svg('folder');t.append(glyph)}
      value=el('span','hq-picker-value');t.append(value,svg('caret-down',14));
      s.after(t);
      s.classList.add('hq-picker-native');
      s.tabIndex=-1;
      s.setAttribute('aria-hidden','true');
    }
    t.setAttribute('aria-haspopup','dialog');
    t.setAttribute('aria-expanded','false');
    t.classList.add('hq-picker-opener');
    const entry={trigger:t,value,glyph,external:!!external};
    registered.set(s,entry);
    t.addEventListener('click',e=>{e.preventDefault();e.stopPropagation();open(s);});
    t.addEventListener('keydown',e=>{
      if(e.key==='ArrowDown'||e.key==='ArrowUp'){
        e.preventDefault();e.stopPropagation();open(s);
      }
    });
    s.addEventListener('change',()=>{t.removeAttribute('aria-invalid');sync(s,entry);});
    s.addEventListener('invalid',e=>{
      if(!s.required)return;
      e.preventDefault();t.setAttribute('aria-invalid','true');t.focus({preventScroll:true});
      if(popup?.source!==s)open(s);
    });
    sync(s,entry);
    return entry;
  }
  function refresh(){
    if(popup){
      if(!popup.source.isConnected||popup.source.disabled)close(false);
      else if(popup.signature!==optionSignature(popup.source)||opts(popup.source).some((o,i)=>popup.optionNodes[i]!==o)){
        draw(popup.search?.value||'');
      }
    }
    document.querySelectorAll(selector).forEach(attach);
  }
  function scheduleRefresh(){
    if(refreshQueued)return;
    refreshQueued=true;
    queueMicrotask(()=>{refreshQueued=false;refresh();});
  }
  function position(){
    const a=popup;
    if(!a)return;
    if(!a.trigger.isConnected||!a.source.isConnected){close(false);return;}
    a.panel.classList.toggle('hq-picker-sheet',isMobile());
    a.shade.classList.toggle('hq-picker-mobile',isMobile());
    if(isMobile()){
      a.panel.style.cssText='';
      return;
    }
    const rect=a.trigger.getBoundingClientRect(),vw=document.documentElement.clientWidth,vh=window.innerHeight;
    const w=Math.min(vw-24,Math.max(projectPicker(a.source)?326:260,Math.min(390,rect.width)));
    const left=Math.max(12,Math.min(rect.left,vw-w-12));
    const below=vh-rect.bottom-12,above=rect.top-12;
    const up=below<230&&above>below;
    a.panel.style.width=w+'px';
    a.panel.style.left=left+'px';
    a.panel.style.maxHeight=Math.max(140,Math.min(440,up?above:below))+'px';
    a.panel.style.top=up?'auto':Math.max(10,rect.bottom+6)+'px';
    a.panel.style.bottom=up?Math.max(10,vh-rect.top+6)+'px':'auto';
  }
  function close(restore=true){
    if(!popup)return;
    const old=popup;popup=null;
    old.panel.remove();old.shade.remove();
    old.trigger.setAttribute('aria-expanded','false');
    old.trigger.removeAttribute('aria-controls');
    if(restore&&old.trigger.isConnected)old.trigger.focus({preventScroll:true});
  }
  function mark(index,scroll=true){
    const a=popup;if(!a)return;
    a.active=index;
    for(const row of a.rows){
      const active=Number(row.dataset.index)===index;
      row.classList.toggle('is-active',active);
      if(active){
        a.list.setAttribute('aria-activedescendant',row.id);
        if(a.search)a.search.setAttribute('aria-activedescendant',row.id);
        if(scroll)row.scrollIntoView({block:'nearest'});
      }
    }
    if(index<0){a.list.removeAttribute('aria-activedescendant');a.search?.removeAttribute('aria-activedescendant');}
  }
  function draw(query=''){
    const a=popup;if(!a)return;
    a.list.replaceChildren();a.rows=[];a.available=[];
    a.optionNodes=opts(a.source);a.optionKeys=a.optionNodes.map(optionIdentity);a.signature=optionSignature(a.source);
    const q=query.trim().toLocaleLowerCase();
    let lastGroup=null;
    a.optionNodes.forEach((o,index)=>{
      if(hidden(o))return;
      const caption=o.textContent.trim()||'Choose…',extra=projectInfo(a.source,o);
      const group=o.parentElement?.tagName==='OPTGROUP'?o.parentElement.label:'';
      if(q&&!(caption+' '+group+' '+extra).toLocaleLowerCase().includes(q))return;
      if(group&&group!==lastGroup){
        const heading=el('div','hq-picker-group',group);heading.setAttribute('role','presentation');a.list.append(heading);lastGroup=group;
      }
      const row=el('div','hq-picker-option');row.id=a.list.id+'-option-'+index;row.dataset.index=String(index);
      row.setAttribute('role','option');row.setAttribute('aria-selected',String(index===a.source.selectedIndex));
      row.setAttribute('aria-disabled',String(!!disabled(o)));
      if(projectPicker(a.source)){
        const project=projectForOption(a.source,o);
        if(project)row.insertAdjacentHTML('beforeend',spaceMark(project));
        else row.append(svg('squares-four',18));
      }
      const body=el('span','hq-picker-option-copy');body.append(el('span','hq-picker-option-label',caption));
      if(extra)body.append(el('span','hq-picker-option-meta',extra));
      row.append(body);
      if(index===a.source.selectedIndex)row.append(svg('check',16));
      a.list.append(row);a.rows.push(row);
      if(!disabled(o))a.available.push(index);
      row.addEventListener('pointermove',()=>{if(popup?.active!==index&&!disabled(o))mark(index,false)});
      row.addEventListener('click',e=>{e.stopPropagation();if(!disabled(o))choose(index);});
    });
    if(!a.rows.length){const empty=el('div','hq-picker-empty','No matching options');empty.setAttribute('role','status');a.list.append(empty);}
    const initial=a.available.includes(a.source.selectedIndex)?a.source.selectedIndex:a.available[0]??-1;
    mark(initial,false);
  }
  function choose(index){
    const a=popup;if(!a)return;
    const select=a.source,o=select.options[index];
    if(!select.isConnected||!o||disabled(o)||hidden(o)||select.disabled){close();return;}
    if(a.optionNodes[index]!==o||a.optionKeys[index]!==optionIdentity(o)){draw(a.search?.value||'');return;}
    const changed=select.selectedIndex!==index,id=select.id,external=select.dataset.hqTrigger;
    close(false);
    if(changed||external){
      select.selectedIndex=index;
      select.dispatchEvent(new Event('input',{bubbles:true}));
      select.dispatchEvent(new Event('change',{bubbles:true}));
    }
    // A real native handler can replace the whole page. Restore focus to the
    // recreated equivalent rather than a detached button.
    queueMicrotask(()=>{
      refresh();
      const mounted=id&&byId(id);
      const t=external&&byId(external)||(mounted&&registered.get(mounted)?.trigger)||a.trigger;
      if(t?.isConnected)t.focus({preventScroll:true});
    });
  }
  function open(source){
    const s=typeof source==='string'?byId(source):source;
    if(!(s instanceof HTMLSelectElement)||s.disabled)return;
    const e=attach(s);
    if(!e)return;
    if(popup?.source===s){close();return;}
    if(popup)close(false);
    const id='hq-picker-popup-'+(++serial);
    const shade=el('div','hq-picker-shade');shade.setAttribute('aria-hidden','true');
    const panel=el('section','hq-picker-popup');panel.id=id;
    if(projectPicker(s))panel.classList.add('project-menu');
    panel.setAttribute('role','dialog');
    panel.setAttribute('aria-modal','true');panel.setAttribute('aria-labelledby',id+'-title');
    const header=el('div','hq-picker-head'),title=el('h3','hq-picker-title',projectPicker(s)?'Select project':nativeLabel(s));title.id=id+'-title';
    const cancel=el('button','hq-picker-close');cancel.type='button';cancel.setAttribute('aria-label','Close picker');cancel.append(svg('x',17));
    header.append(title,cancel);panel.append(header);
    const needSearch=s.hasAttribute('data-hq-search')||projectPicker(s)||s.options.length>=7;
    const list=el('div','hq-picker-list');list.id=id+'-list';list.setAttribute('role','listbox');list.setAttribute('aria-label',nativeLabel(s)+' options');list.tabIndex=0;
    let search=null;
    if(needSearch){
      const wrap=el('div','hq-picker-search');
      search=el('input');search.type='search';search.placeholder=projectPicker(s)?'Search projects…':'Search options…';search.setAttribute('aria-label','Search '+nativeLabel(s).toLowerCase());
      search.setAttribute('role','combobox');search.setAttribute('aria-autocomplete','list');search.setAttribute('aria-expanded','true');search.setAttribute('aria-controls',list.id);
      search.autocomplete='off';wrap.append(search);panel.append(wrap);
      search.addEventListener('input',()=>draw(search.value));
    }
    panel.append(list);
    if(['shell-project-select','mobile-project-select'].includes(s.id)){
      const add=el('button','btn hq-picker-new-project');add.type='button';add.append(svg('plus',17),el('span','','New project'));
      add.addEventListener('click',()=>{close(false);openProjectImport()});panel.append(add);
    }
    shade.addEventListener('click',()=>close());
    cancel.addEventListener('click',()=>close());
    document.body.append(shade,panel);
    popup={source:s,trigger:e.trigger,shade,panel,search,list,active:-1,available:[],rows:[]};
    e.trigger.setAttribute('aria-expanded','true');e.trigger.setAttribute('aria-controls',id);
    position();draw();
    (search||list).focus({preventScroll:true});
  }
  function keydown(e){
    const a=popup;if(!a)return;
    if(e.key==='Escape'){e.preventDefault();e.stopImmediatePropagation();close();return;}
    if(!a.panel.contains(e.target))return;
    if(e.key==='Tab'){
      const controls=[a.panel.querySelector('.hq-picker-close'),...(a.search?[a.search]:[]),a.list,...a.panel.querySelectorAll('.hq-picker-new-project')],i=controls.indexOf(document.activeElement);
      e.preventDefault();e.stopImmediatePropagation();
      controls[(i+(e.shiftKey?controls.length-1:1)+controls.length)%controls.length].focus({preventScroll:true});return;
    }
    if(e.target.closest('.hq-picker-new-project'))return;
    const keys=['ArrowDown','ArrowUp','Home','End'];
    if(keys.includes(e.key)&&(e.target===a.list||e.key.startsWith('Arrow'))){
      e.preventDefault();e.stopImmediatePropagation();
      const n=a.available.length,i=a.available.indexOf(a.active);
      if(n){
        const j=e.key==='Home'?0:e.key==='End'?n-1:e.key==='ArrowDown'?Math.min(n-1,i+1):Math.max(0,i===-1?0:i-1);
        mark(a.available[j]);
      }return;
    }
    if(e.key==='Enter'&&(e.target===a.list||e.target===a.search)){
      e.preventDefault();e.stopImmediatePropagation();if(a.active>=0)choose(a.active);return;
    }
    if(!a.search&&e.target===a.list&&e.key.length===1&&!e.ctrlKey&&!e.metaKey&&!e.altKey){
      if(e.key===' '){e.preventDefault();e.stopImmediatePropagation();if(a.active>=0)choose(a.active);return;}
      const next=a.available.find(i=>a.source.options[i].textContent.trim().toLocaleLowerCase().startsWith(e.key.toLocaleLowerCase()));
      if(next!==undefined){e.preventDefault();e.stopImmediatePropagation();mark(next);}
    }
  }
  document.addEventListener('keydown',keydown,true);
  document.addEventListener('click',e=>{
    const label=e.target.closest('label');
    const s=label?.control,entry=s&&registered.get(s);
    if(entry&&!entry.external){e.preventDefault();entry.trigger.focus();}
  });
  window.addEventListener('resize',position);
  window.addEventListener('scroll',e=>{if(popup&&!popup.panel.contains(e.target))position();},true);
  const observer=new MutationObserver(scheduleRefresh);
  observer.observe(document.body,{childList:true,subtree:true,attributes:true,attributeFilter:['disabled','selected','hidden','value','label','data-hq-label','data-hq-trigger','data-project-token']});
  queueMicrotask(refresh);
  function focus(source){
    const s=typeof source==='string'?byId(source):source;
    if(!(s instanceof HTMLSelectElement))return;
    const t=attach(s)?.trigger||s;t.focus({preventScroll:true});
  }
  return {open,close,refresh,focus,isOpen:()=>Boolean(popup)};
})();
