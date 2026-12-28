"use strict";
/* Exact registration-bound project page. Scoped read model only; existing
 * task/mission/proof/settings actions are linked after identity checks. */
const PROJECT_WORKSPACE_TABS=Object.freeze(['summary','tasks','journal','runs','proof','usage','analytics','materials','settings']);
function projectWorkspaceURL(id,token,tab='summary'){
  if(!Number.isSafeInteger(+id)||+id<1||typeof token!=='string'||!/^[a-f0-9]{32}$/.test(token)||!PROJECT_WORKSPACE_TABS.includes(tab))throw Error('Invalid project workspace route');
  const q=new URLSearchParams({open:'project:'+Number(id),project:token,tab});return location.pathname+'?'+q.toString()+'#projects';
}
function projectWorkspaceLocation(){
  if(location.hash.toLowerCase()!=='#projects')return null;
  const q=new URLSearchParams(location.search),open=q.get('open');if(!open||!open.startsWith('project:'))return null;
  const id=Number(open.slice(8)),token=q.get('project'),tab=q.get('tab')||'summary';
  const valid=q.getAll('open').length===1&&q.getAll('project').length===1&&q.getAll('tab').length<=1&&/^project:[1-9][0-9]*$/.test(open)&&Number.isSafeInteger(id)&&id>0&&typeof token==='string'&&/^[a-f0-9]{32}$/.test(token)&&PROJECT_WORKSPACE_TABS.includes(tab);
  return {id,token,tab,valid};
}
function ProjectWorkspace(){return '<hq-project-workspace></hq-project-workspace>'}
(() => {
 const TAB_LABELS={summary:'Summary',tasks:'Tasks',journal:'Journal',runs:'Runs',proof:'Proof',usage:'Usage',analytics:'Analytics',materials:'Materials',settings:'Settings'};
 const RUN_STREAMS={runs:'Attempts',missions:'Missions',mission_tasks:'Mission tasks',sessions:'Sessions'};
 const USAGE_STREAMS={usage_imports:'Imported receipts',usage_native:'Native observations'};
 const STREAM_LABELS={tasks:'tasks',journal:'journal entries',runs:'attempts',missions:'missions',mission_tasks:'mission tasks',sessions:'sessions',proofs:'proof records',usage_imports:'imported receipts',usage_native:'native observations'};
 const STATUSES={todo:'To do',doing:'In progress',review:'In review',blocked:'Blocked',overdue:'Overdue',done:'Done',drop:'Dropped',queued:'Queued',running:'Running',verified:'Verified',interrupted:'Interrupted',failed:'Failed',expired:'Lease expired',stale:'Heartbeat stale',active:'Active',paused:'Paused',archive:'Archived',recorded:'Recorded',unknown:'Unknown',ended:'Ended'};
 // Per-document snapshots only. Registration and store identity are part of every key.
 const snapshots=new Map();
 function retain(key,value){
   snapshots.delete(key);
   snapshots.set(key,{at:Date.now(),value});
   if(snapshots.size>32)snapshots.delete(snapshots.keys().next().value);
 }
 function recent(key,stale=false){
   const item=snapshots.get(key);
   return item&&Date.now()-item.at<(stale?300000:45000)?item.value:null;
 }
 window.invalidateProjectSnapshots=()=>snapshots.clear();
 const states=new Map(),routeScroll=new Map();let seqId=0;
 const el=(tag,cls,text)=>{const a=document.createElement(tag);if(cls)a.className=cls;if(text!==undefined&&text!==null)a.textContent=String(text);return a};
 const ico=(name,size=16)=>{const a=el('span','pw-icon');if(typeof icon==='function')a.innerHTML=icon(name,size);return a}; // fixed locally bundled Phosphor geometry only
 const button=(label,fn,name='',cls='btn')=>{let b=el('button',cls);b.type='button';if(name)b.append(ico(name));b.append(el('span','',label));b.addEventListener('click',fn);return b};
 const link=(label,href,name='',cls='btn')=>{let a=el('a',cls);a.href=href;if(name)a.append(ico(name));a.append(el('span','',label));return a};
 const integer=n=>Number.isSafeInteger(n)&&n>=0?n:null;
 const ident=n=>Number.isSafeInteger(n)&&n>0?n:null;
 const sha=v=>typeof v==='string'&&/^(?:[a-f0-9]{40}|[a-f0-9]{64})$/.test(v)?v:null;
 const num=v=>typeof v==='number'&&Number.isFinite(v)?v.toLocaleString('en-US',{maximumFractionDigits:2}):'—';
 const display=v=>v===undefined||v===null||v===''?'—':String(v);
 const timeValue=v=>{if(typeof v==='number'&&Number.isFinite(v)){const d=new Date(v*1000);return Number.isFinite(d.getTime())?d.toISOString().replace('T',' ').slice(0,19)+' UTC':'—'}return typeof v==='string'&&v? v:'—'};
 const statusLabel=s=>Object.prototype.hasOwnProperty.call(STATUSES,s)?STATUSES[s]:((typeof s==='string'&&s.length<40)?s.replaceAll('_',' '):'Unknown');
 const seconds=v=>typeof v==='number'&&Number.isFinite(v)&&v>=0?(v>=3600?`${num(v/3600)} h`:v>=60?`${num(v/60)} min`:`${num(v)} s`):'—';
 const micros=(v,currency)=>{if(v===null||v===undefined)return '—';const m=String(v).match(/^(-?)([0-9]{1,30})(?:\.([0-9]{1,30}))?$/);if(!m)return '—';const whole=m[2].padStart(7,'0'),fraction=(whole.slice(-6)+(m[3]||'')).replace(/0+$/,'');return m[1]+whole.slice(0,-6)+(fraction?'.'+fraction:'')+(currency?' '+currency:'')};
 const tone=s=>['verified','done','passed','active'].includes(s)?'good':['review','queued','expired','interrupted','stale','unknown'].includes(s)?'warn':['failed','blocked','overdue','drop','revoked'].includes(s)?'bad':'neutral';
 const isOverdue=t=>typeof S!=='undefined'&&/^\d{4}-\d{2}-\d{2}$/.test(S?.today||'')&&/^\d{4}-\d{2}-\d{2}$/.test(t?.due||'')&&['todo','doing','review','blocked'].includes(t.status)&&t.due<S.today;
 const known=n=>typeof n==='number'&&Number.isFinite(n)&&n>=0;
 const measured=n=>known(n)?num(n):'Unknown';
 const badge=(s,label)=>{const p=el('span','pw-badge pw-'+tone(s));p.append(ico(tone(s)==='good'?'check':tone(s)==='warn'||tone(s)==='bad'?'warning':'target',13),el('span','',label||statusLabel(s)));return p};
 const empty=(title,desc)=>{let b=el('div','pw-empty');b.append(ico('folder',18),el('strong','',title));if(desc)b.append(el('p','muted',desc));return b};
 const field=(caption,value)=>{let d=el('div','pw-data');d.append(el('span','pw-data-label',caption),el('strong','',display(value)));return d};
 const panel=(name,sub)=>{const a=el('section','pw-panel');const h=el('div','pw-panel-head');h.append(el('h2','',name));if(sub)h.append(el('p','muted',sub));a.append(h);return a};
 function currentProject(id,token){return typeof S!=='undefined'&&Array.isArray(S?.projects)?S.projects.find(p=>p.id===id&&p.scope_token===token):null}
 function keyOf(route){return `${route.id}:${route.token}:${route.tab}`}
 function sameRoute(a,b){return !!a?.valid&&!!b?.valid&&a.id===b.id&&a.token===b.token&&a.tab===b.tab}
 function routeState(r){const key=keyOf(r);if(!states.has(key))states.set(key,{stream:r.tab==='runs'?'runs':r.tab==='usage'?'usage_imports':r.tab==='proof'?'proofs':r.tab,streams:{}});return states.get(key)}
 function streamState(s){if(!s.streams[s.stream])s.streams[s.stream]={filters:{},cursor:null,stack:[]};return s.streams[s.stream]}
 function scopedTask(id,p){return ident(id)&&currentProject(p.id,p.token)&&Array.isArray(S?.tasks)?S.tasks.find(t=>t.id===id&&t.project_id===p.id):null}
 function scopedMission(row,p){return ident(row.mission_id)&&currentProject(p.id,p.token)&&Array.isArray(S?.mission_control?.missions)?S.mission_control.missions.find(m=>m.id===row.mission_id&&m.project_id===p.id):null}
 function usePicker(){if(window.HQPicker?.refresh)window.HQPicker.refresh()}
 class ProjectPage extends HTMLElement {
  connectedCallback(){this.route=projectWorkspaceLocation();this.serial=++seqId;this.turn=0;this.summary=null;this.data=null;this.metrics=null;this.usage=null;this.flagship=null;this.flagshipError=false;this.metricsError='';this.error='';this.loading=false;this.controller=null;this.scrollListener=()=>{if(!this.loading&&!this.restoreScroll&&this.route?.valid&&sameRoute(this.route,projectWorkspaceLocation()))routeScroll.set(keyOf(this.route),window.scrollY)};window.addEventListener('scroll',this.scrollListener,{passive:true});
    if(this.route?.valid&&currentProject(this.route.id,this.route.token)){this.state=routeState(this.route);this.restoreScroll=true;this.reload({reuse:true})}else{this.error='Project registration unavailable. Open Projects and select the current registration.';this.render()}}
  disconnectedCallback(){this.turn++;this.controller?.abort();window.removeEventListener('scroll',this.scrollListener)}
  live(turn){return this.isConnected&&this.turn===turn&&sameRoute(this.route,projectWorkspaceLocation())&&!!currentProject(this.route.id,this.route.token)}
  remember(){if(this.route?.valid)routeScroll.set(keyOf(this.route),window.scrollY)}
  async api(action,fields,turn){const r=this.route;const response=await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json','X-AgentHQ':'1'},body:JSON.stringify({action,project_id:r.id,project_token:r.token,...fields}),signal:this.controller.signal});if(!this.live(turn))throw Error('scope changed');const data=await response.json();if(!response.ok||data.error){const err=Error('Scoped records unavailable');err.cursorStale=action==='project_history_page'&&!!fields.cursor&&response.status===409&&/history|cursor|first page/i.test(String(data.error||''));err.scopeLost=!err.cursorStale&&(response.status===409||response.status===403||response.status===404);throw err}return data}
  boardOpen(){return this.route.tab==='tasks'&&typeof Tasks==='function'&&!this.state.history}
  keys(){
    const {id,token,tab}=this.route;
    const project=JSON.stringify([S.project_picker_scope,id,token]);
    const query=['summary','settings','analytics','materials'].includes(tab)?null:streamState(this.state);
    const fields=query?{stream:this.state.stream,cursor:query.cursor,limit:25,filters:query.filters}:null;
    return {project,fields,page:project+JSON.stringify(fields)};
  }
  updateNotice(label){
    const refresh=this.querySelector('.pw-refresh');
    if(refresh){if(refresh.lastElementChild.textContent!==label)refresh.lastElementChild.textContent=label;refresh.classList.toggle('primary',label!=='Refresh')}
  }
  loseScope(){
    snapshots.clear();this.turn++;this.controller?.abort();this.loading=false;this.removeAttribute('aria-busy');
    this.summary=null;this.data=null;this.metrics=null;this.usage=null;this.flagship=null;this.analytics=null;this.loadedKey=null;
    this.error='Project registration or scope changed. Return to Projects and select it again.';this.render();
  }
  async poll(){
    if(this.boardOpen()||this.loading||this.error||this.checking||!this.summary||!this.live(this.turn))return;
    const turn=this.turn,{project,fields,page}=this.keys();
    this.checking=true;
    try{
      const [summary,data]=await Promise.all([this.api('project_history_summary',{},turn),fields?this.api('project_history_page',fields,turn):null]);
      if(!this.live(turn))return;
      if(summary?.project?.id!==this.route.id||summary.project.scope_token!==this.route.token||
         (fields&&(data?.project_id!==this.route.id||data.stream!==fields.stream||!Array.isArray(data.items))))throw Error('scope changed');
      retain(project,summary);
      if(fields)retain(page,data);
      this.updateNotice(JSON.stringify([summary,data])!==JSON.stringify([this.summary,this.data])?'Show updates':'Refresh');
    }catch(e){
      if(this.live(turn)){
        if(e.scopeLost||e.message==='scope changed')this.loseScope();
        else this.updateNotice('Retry updates');
      }
    }finally{this.checking=false}
  }
  async reload({resetScroll=false,reuse=false}={}){
   if(!this.route?.valid||!currentProject(this.route.id,this.route.token)){
     this.error='Project registration unavailable. Open Projects and select the current registration.';
     this.summary=null;this.data=null;this.metrics=null;this.usage=null;this.flagship=null;this.flagshipError=false;this.render();return
   }
   if(this.boardOpen()){
     this.turn++;this.controller?.abort();this.removeAttribute('aria-busy');this.loading=false;this.error='';
     this.summary=recent(this.keys().project);
     this.render();
     const y=routeScroll.get(keyOf(this.route));
     if(this.restoreScroll&&Number.isFinite(y))requestAnimationFrame(()=>{if(this.isConnected)window.scrollTo(0,y)});
     this.restoreScroll=false;return;
   }
   const turn=++this.turn,{project,fields,page}=this.keys();
   this.controller?.abort();this.controller=new AbortController();
   // Reuse a cached same-registration page immediately, even after its soft TTL.
   // An explicit refresh must still hit the server. Keep already rendered rows
   // available on temporary failure only for the exact route/filter/cursor.
   const simple=['summary','journal','tasks'].includes(this.route.tab);
   const previous=simple&&this.loadedKey===page&&this.summary&&(!fields||this.data)&&!this.error
     ?{summary:this.summary,data:this.data}:null;
   const cachedSummary=reuse&&recent(project,simple);
   const cached=reuse&&fields&&recent(page,simple);
   const stale=!!(simple&&cachedSummary&&(!fields||cached)&&(!recent(project)||(fields&&!recent(page))));
   let preserveDOM=false;
   this.loading=true;this.error='';this.summary=cachedSummary||null;this.data=null;this.metrics=null;this.usage=null;this.flagship=null;this.flagshipError=false;this.metricsError='';
   if(resetScroll)this.restoreScroll=false;
   this.setAttribute('aria-busy','true');
   if(!this.querySelector('.pw-body')&&(!this.summary||(fields&&!cached)))this.render();
   try{
    const [summary,data]=await Promise.all([this.summary||this.api('project_history_summary',{},turn),
      fields?(cached||this.api('project_history_page',fields,turn)):null]);
    if(!this.live(turn))return;
    if(summary?.project?.id!==this.route.id||summary.project.scope_token!==this.route.token)throw Error('scope changed');
    this.summary=summary;
    if(fields){
      if(data?.project_id!==this.route.id||data.stream!==fields.stream||!Array.isArray(data.items))throw Error('scope changed');
      this.data=data;
      if(!cached)retain(page,data);
    }
    if(!cachedSummary)retain(project,summary);
    if(this.route.tab==='analytics'){
      this.analytics=null;this.analyticsError=false;
      try{
        const fields=this.state.analyticsPeriod||{preset:'7d'};
        const snapshot=await this.api('project_analytics_report',fields,turn);
        if(!this.live(turn))return;
        if(!HQProjectAnalytics.valid(snapshot,fields))throw Error('Report unavailable');
        this.analytics=snapshot;
      }catch(e){if(!this.live(turn))return;if(e.scopeLost||e.message==='scope changed')throw e;this.analyticsError=true}
    }
    if(this.route.tab==='proof'){
      try{const value=await this.api('p3_flagship',{},turn);if(!this.live(turn))return;if(value.project_id!==this.route.id||value.mode!=='local_read_only'||value.release_authorized!==false||!sha(value.registration_digest))throw Error('Verification unavailable');this.flagship=value}
      catch(e){if(!this.live(turn))return;if(e.scopeLost||e.message==='scope changed')throw e;this.flagshipError=true}
    }
    await this.loadMetrics(turn);if(!this.live(turn))return;this.loadedKey=page;
   }catch(e){
     if(!this.live(turn))return;
     if(e.scopeLost||e.message==='scope changed'){this.loseScope();return}
     if(previous&&!e.cursorStale){
       this.summary=previous.summary;this.data=previous.data;preserveDOM=true;
       this.updateNotice('Retry updates');
     }else{
       this.loadedKey=null;this.summary=null;this.data=null;this.metrics=null;this.usage=null;
       if(e.cursorStale&&this.state){
         snapshots.delete(page);const st=streamState(this.state);st.cursor=null;st.stack=[];
         this.error='Project history changed. Reload the first page to avoid gaps or duplicate records.';
       }else this.error='Could not read the current project records. Retry with Refresh.';
     }
   }finally{
     if(this.live(turn)){
       this.removeAttribute("aria-busy");this.loading=false;if(!preserveDOM)this.render();
       if(this.restoreScroll){this.restoreScroll=false;const y=routeScroll.get(keyOf(this.route));if(Number.isFinite(y))requestAnimationFrame(()=>{if(this.live(turn))window.scrollTo({top:y,behavior:'auto'})})}
       if(stale&&!this.error&&!preserveDOM)this.poll();
     }
   }
  }
  async loadMetrics(turn){
    if(!['runs','usage'].includes(this.route.tab))return;
    const f=streamState(this.state).filters||{},start=f.start?Date.parse(f.start+'T00:00:00Z')/1000:null,end=f.end?Date.parse(f.end+'T00:00:00Z')/1000+86400:null;
    try{if(this.route.tab==='runs'){const value=await this.api('project_runtime_report',{start_utc:start,end_utc:end,timezone_name:'UTC'},turn);if(this.live(turn)&&value.project_id===this.route.id&&value.schema===1)this.metrics=value;else if(this.live(turn))this.metricsError='Runtime report scope unavailable.'}
      else{const value=await this.api('project_usage_report',{start_at:start,end_at:end,catalog_digest:null},turn);if(this.live(turn)&&value.project_id===this.route.id&&value.schema===2)this.usage=value;else if(this.live(turn))this.metricsError='Usage report scope unavailable.';
        // Match the usage report's actual UTC window, not the runtime API's
        // independent default seven-day period. Keep live stock separate.
        if(this.live(turn)&&this.usage){
          try{const w=this.usage.window||{};const runtime=await this.api('project_runtime_report',{start_utc:w.start_utc,end_utc:w.end_utc,timezone_name:'UTC'},turn);if(this.live(turn)&&runtime.project_id===this.route.id&&runtime.schema===1)this.metrics=runtime;}
          catch(e){if(this.live(turn)&&e.scopeLost)throw e;/* Missing runtime is unknown, usage lanes remain usable. */}
        }}}
    catch(e){if(this.live(turn)){if(e.scopeLost)throw e;this.metricsError='Scoped aggregate report unavailable. Individual recorded rows remain available.'}}
  }
  goTab(tab){this.remember();const r=this.route;if(!r?.valid)return;const url=projectWorkspaceURL(r.id,r.token,tab);if(typeof navigateProjectWorkspace==='function')navigateProjectWorkspace(r.id,r.token,tab);else location.href=url}
  leave(){this.remember();if(typeof leaveProjectWorkspace==='function')leaveProjectWorkspace();else location.href=location.pathname+'#projects'}
  openBoard(){const r=this.route;if(!currentProject(r.id,r.token)||typeof pickerSelectBoard!=='function')return;this.remember();pickerSelectBoard(r.id,true,{expectedToken:r.token})}
  quickEdit(){const r=this.route;if(!currentProject(r.id,r.token))return;this.remember();if(typeof openProjectQuickDetails==='function')openProjectQuickDetails(r.id,r.token);else if(typeof renderDrawer==='function'){open={type:'project',id:r.id,scopeToken:r.token};renderDrawer()}}
  openTask(id){if(scopedTask(id,this.route)&&typeof openTask==='function'){this.remember();openTask(id)}}
  openMission(row){const m=scopedMission(row,this.route);if(!m||typeof pickerSelectBoard!=='function')return;this.remember();missionChoice=m.id;const task=(S.mission_control.tasks||[]).find(t=>t.id===row.task_id&&t.mission_id===m.id);missionTaskChoice=task?task.id:0;missionFilter='all';if(task&&ident(row.id)&&(S.mission_control.attempts||[]).some(a=>a.id===row.id&&a.task_id===task.id&&a.mission_id===m.id))inspectedRuns.set(task.id,row.id);pickerSelectBoard(this.route.id,false,{expectedToken:this.route.token,destination:'Missions'})}
  openJournal(){const r=this.route;if(!currentProject(r.id,r.token)||typeof pickerSelectBoard!=='function')return;this.remember();if(typeof jk!=='undefined')jk='';pickerSelectBoard(r.id,false,{expectedToken:r.token,destination:'Journal'})}
  render(){const focusedTab=this.contains(document.activeElement)&&document.activeElement?.matches('.pw-tab')?document.activeElement.id:null;this.replaceChildren();let crumb=el('div','pw-crumb');const back=link('Projects',location.pathname+'#projects','arrow-right','pw-back');back.addEventListener('click',e=>{if(!e.metaKey&&!e.ctrlKey&&!e.shiftKey&&!e.altKey){e.preventDefault();this.leave()}});crumb.append(back,el('span','pw-crumb-sep','/'),el('span','','Project workspace'));this.append(crumb);const p=this.summary?.project||(this.route?.valid?currentProject(this.route.id,this.route.token):null);
   if(!p||this.error&&/registration|scope changed/.test(this.error)){const unavailable=el('div','pw-hero');unavailable.append(el('h1','','Project unavailable'),el('p','muted',this.error||'Select the current registration from Projects.'));this.append(unavailable);return}
   const header=el('div','pw-header');const title=el('div','pw-heading');const registered=currentProject(this.route.id,this.route.token);let mark=registered&&window.HQProjectIdentity?HQProjectIdentity.node(registered,24,'pw-project-mark',true):el('span','pw-project-mark');if(!mark.children.length)mark.append(ico('folder',24));let names=el('div','pw-heading-copy');let h=el('h1','',p.name||'Project #'+p.id);h.tabIndex=-1;names.append(h);let context=el('div','pw-context');if(p.status)context.append(badge(p.status));context.append(el('span','muted',`Project #${this.route.id}`));let branch=null;try{const pref=typeof pickerPrefs==='function'?pickerPrefs():{};if(pref.activeToken===this.route.token&&typeof pref.branch==='string'&&pref.branch.length<=120&&!/(?:secret|token|password|credential|https?:\/\/)/i.test(pref.branch))branch=pref.branch}catch(_){}const branchLabel=this.summary?.project?.branch?`Recorded branch · ${this.summary.project.branch}`:branch?`Board branch at selection · ${branch}`:'Branch not recorded';let branchEl=el('span','pw-branch');branchEl.append(ico('git-branch',14),el('span','',branchLabel));context.append(branchEl);names.append(context);title.append(mark,names);header.append(title);const actions=el('div','pw-actions');if(typeof pickerPrefs==='function'&&typeof pickerStar==='function'){let starred=false;try{starred=pickerPrefs().favorites.includes(this.route.token)}catch(_){}const fav=button(starred?'Favorite':'Add favorite',()=>{if(currentProject(this.route.id,this.route.token))pickerStar(this.route.id)},starred?'check':'plus');fav.id='picker-star';fav.setAttribute('aria-pressed',String(starred));actions.append(fav)}if(this.route.tab==='tasks'&&typeof Tasks==='function'){
    actions.append(button(this.boardOpen()?'Task history':'Task board',()=>{this.state.history=!this.state.history;this.reload({reuse:true})},'list-checks'));
   }else actions.append(button('Open board',()=>this.openBoard(),'list-checks'));
   actions.append(button('Refresh',()=>this.boardOpen()?load():this.reload(),'arrows-clockwise','btn pw-refresh'));header.append(actions);this.append(header);
   const tabs=el('nav','pw-tabs');tabs.setAttribute('role','tablist');tabs.setAttribute('aria-label','Project workspace sections');PROJECT_WORKSPACE_TABS.forEach((tab,i)=>{let a=link(TAB_LABELS[tab],projectWorkspaceURL(this.route.id,this.route.token,tab),'','pw-tab');a.setAttribute('role','tab');a.id='pw-tab-'+tab;a.setAttribute('aria-controls','pw-panel');a.setAttribute('aria-selected',String(tab===this.route.tab));a.tabIndex=tab===this.route.tab?0:-1;a.addEventListener('click',e=>{if(!e.metaKey&&!e.ctrlKey&&!e.shiftKey&&!e.altKey){e.preventDefault();if(tab!==this.route.tab){this.goTab(tab);if(e.detail===0)document.getElementById('pw-tab-'+tab)?.focus({preventScroll:true})}}});a.addEventListener('keydown',e=>{if(e.key===' '){e.preventDefault();if(tab!==this.route.tab){this.goTab(tab);document.getElementById('pw-tab-'+tab)?.focus({preventScroll:true})}return}const target=e.key==='Home'?0:e.key==='End'?PROJECT_WORKSPACE_TABS.length-1:e.key==='ArrowRight'?(i+1)%PROJECT_WORKSPACE_TABS.length:e.key==='ArrowLeft'?(i+PROJECT_WORKSPACE_TABS.length-1)%PROJECT_WORKSPACE_TABS.length:-1;if(target>=0){e.preventDefault();tabs.children[target].focus({preventScroll:true});tabs.children[target].scrollIntoView({block:'nearest',inline:'nearest'})}});tabs.append(a)});this.append(tabs);if(focusedTab)this.querySelector('#'+focusedTab)?.focus({preventScroll:true});requestAnimationFrame(()=>{const active=tabs.querySelector('[aria-selected=true]');if(active&&tabs.scrollWidth>tabs.clientWidth){tabs.scrollLeft=Math.max(0,active.offsetLeft-tabs.offsetLeft-(tabs.clientWidth-active.offsetWidth)/2)}});
   const body=el('div','pw-body');body.id='pw-panel';body.setAttribute('role','tabpanel');body.setAttribute('aria-labelledby','pw-tab-'+this.route.tab);body.setAttribute('aria-live','polite');
   if(this.boardOpen()&&registered){
     body.innerHTML=Tasks(registered);
     this.append(body);if(taskMode==='Board')wireTaskBoard();usePicker();return
   }
   if(this.loading){body.setAttribute('aria-busy','true');body.append(el('div','pw-skeleton'))}
   else if(this.error){body.append(empty('Records unavailable',this.error),button(this.error.startsWith('Project history changed')?'Reload first page':'Retry',()=>this.reload(),'arrows-clockwise'))}
   else if(this.summary){if(this.route.tab==='summary')body.append(this.summaryView());else if(this.route.tab==='analytics')body.append(HQProjectAnalytics.view(this));else if(this.route.tab==='materials')body.append(HQProjectMaterials.view(this.route));else if(this.route.tab==='settings')body.append(this.settingsView());else body.append(this.historyView())}
   this.append(body);usePicker()
  }
  summaryView(){const d=this.summary,p=d.project,c=d.counts||{},wrap=el('div','pw-summary');const brief=el('div','pw-brief');if(p.summary)brief.append(el('p','',p.summary));if(p.note){let note=el('div','pw-note');note.append(el('strong','','Last recorded note'),el('p','',p.note));brief.append(note)}if(brief.children.length)wrap.append(brief);if(c&&d.coverage?.mission_history_withheld_count>0){const coverage=el('div','pw-coverage',`${num(d.coverage.mission_history_withheld_count)} legacy mission records excluded: current creation registration not established.`);wrap.append(coverage)}
   const cards=el('div','pw-metrics');for(const [label,value,description,icon] of [['Open tasks',c.open_tasks,'Board tasks','list-checks'],['Current verified',c.current_verified_tasks,typeof c.mission_tasks==='number'?`of ${c.mission_tasks} mission tasks · current proof`:'Current proof only','shield-check'],['Run attempts',c.runs,'','clock'],['Journal records',c.journal,'','notebook']]){let card=el('div','pw-metric'+(label==='Current verified'&&known(value)&&value>0?' pw-verified-metric':''));card.append(ico(icon,19),el('span','pw-metric-label',label),el('strong','pw-num',num(value)));if(description)card.append(el('small','muted',description));cards.append(card)}wrap.append(cards);
   const grids=el('div','pw-grid');
   let attention=panel('Needs attention');const states=d.tasks_by_status||{},missions=d.mission_tasks_by_status||{};
   const signals=[['Blocked',states.blocked,'blocked'],['Overdue',c.overdue_tasks,'overdue'],['In review',states.review,'review'],['Failed mission tasks',missions.failed,'failed']];
   const indicators=el('div','pw-attention-indicators');for(const [label,value,status] of signals){const item=el('div','pw-attention-indicator'+(known(value)&&value>0?' pw-'+tone(status):''));item.append(ico('warning',15),el('strong','',measured(value)),el('span','',label));indicators.append(item)}attention.append(indicators);
   const attentionRows=Array.isArray(d.attention)?d.attention.filter(item=>['blocked','review','failed'].includes(item.status)||isOverdue(item)):[];
   if(!attentionRows.length){const active=signals.some(([,value])=>known(value)&&value>0);attention.append(empty(active?'No flagged board tasks in this preview':signals.every(([,value])=>known(value))?'No items need attention':'Attention records unavailable',''))}
   else for(const item of attentionRows){const row=el('div','pw-activity-row pw-attention-row');const name=item.title||item.label||((item.task_id||item.id)?`Task #${item.task_id||item.id}`:'Recorded item');const mark=el('div','pw-attention-title');mark.append(el('strong','',name));const marks=el('div','pw-inline-facts');marks.append(badge(item.status||'unknown'));if(isOverdue(item))marks.append(badge('overdue'));mark.append(marks);row.append(mark);if(item.due)row.append(el('span',isOverdue(item)?'pw-overdue-label':'muted','Due '+item.due));if(item.reason)row.append(el('p','muted',item.reason));const taskId=item.task_id||item.id;if(scopedTask(taskId,this.route))row.append(button('Open task',()=>this.openTask(taskId),'arrow-right','btn sm pw-task-open'));attention.append(row)}
   attention.append(button('Browse scoped tasks',()=>this.goTab('tasks'),'arrow-right','btn sm'));
   const activity=panel('Recent activity');const journal=Array.isArray(d.recent_activity?.journal)?d.recent_activity.journal:[],runs=Array.isArray(d.recent_activity?.runs)?d.recent_activity.runs:[];if(!journal.length&&!runs.length)activity.append(empty('No recent activity',''));for(const j of journal.slice(0,4))activity.append(this.journalRow(j,true));for(const r of runs.slice(0,3))activity.append(this.runRow(r,true));activity.append(button('Open journal history',()=>this.goTab('journal'),'arrow-right','btn sm'));
   const deals=panel('Linked deals'),data=d.deals;
   if(!data||typeof data.count!=='number')deals.append(empty('Deal records unavailable',''));
   else if(!data.count)deals.append(empty('No linked deals','Link a lead from Clients.'));
   else{
    const money=r=>r.amount===null?'Unknown '+r.currency:Number(r.amount).toLocaleString('en-US',{maximumFractionDigits:8})+' '+r.currency;
    deals.append(el('p','muted',num(data.count)+' linked deal'+(data.count===1?'':'s')));
    if(data.payments?.length)deals.append(el('p','','Recorded payments: '+data.payments.map(money).join(' · ')));
    for(const item of data.items||[]){const row=el('div','pw-activity-row');row.append(el('strong','',item.client||'Unnamed client'),el('span','',money(item)));if(item.title)row.append(el('p','muted',item.title));if(item.payments?.length)row.append(el('p','muted','Recorded: '+item.payments.map(money).join(' · ')));deals.append(row)}
    if(data.more)deals.append(el('small','muted','Latest 30 linked deals displayed.'));
   }
   const work=panel('Work records');const details=el('div','pw-facts');for(const [label,value] of [['Board tasks',c.tasks],['Root tasks',c.root_tasks],['Subtasks',c.subtasks],['Missions',c.missions],['Proof records',c.proofs],['Sessions',c.sessions]])details.append(field(label,num(value)));work.append(details);
   const usage=panel('Usage coverage');usage.append(field('Imported receipts',num(c.usage_imports)),field('Native observations',num(c.native_usage_observations)),button('Inspect usage',()=>this.goTab('usage'),'arrow-right','btn sm'));activity.classList.add('pw-feed');attention.classList.add('pw-priorities');
   grids.append(work,deals,usage);wrap.append(attention,grids,activity);return wrap
  }
  controls(stream){const st=streamState(this.state),form=el('form','pw-filters');form.setAttribute('aria-label','Filter project history');const id='pw-filter-'+this.serial;function add(label,name,type,options){const wrap=el('div','pw-field'),lab=el('label','',label);lab.htmlFor=id+'-'+name;let inp;if(options){inp=el('select');inp.setAttribute('data-hq-picker','');inp.setAttribute('data-hq-label',label);for(const [v,t] of options){const o=el('option','',t);o.value=v;inp.append(o)}}else{inp=el('input');inp.type=type||'text';if(inp.type==='text'){inp.maxLength=100;inp.autocomplete='off'}}inp.name=name;inp.id=id+'-'+name;inp.value=st.filters[name]||'';wrap.append(lab,inp);form.append(wrap)}
   if(stream==='tasks')add('Status','status',null,[['','All statuses'],...['todo','doing','review','blocked','done','drop'].map(s=>[s,statusLabel(s)])]);
   if(stream==='journal')add('Kind','kind',null,[['','All kinds'],['note','Note'],['result','Result'],['decision','Decision'],['blocker','Blocker']]);
   if(['runs','mission_tasks','missions'].includes(stream))add('Status','status',null,[['','All statuses'],...(stream==='runs'?['running','review','verified','interrupted','failed','blocked']:['queued','running','review','verified','interrupted','failed','blocked']).map(s=>[s,statusLabel(s)])]);if(stream==='sessions')add('Status','status',null,[['','All'],['open','Open record'],['ended','Ended']]);if(stream==='proofs')add('Status','status',null,[['','All'],['passed','Passed'],['failed','Failed'],['unknown','Unknown']]);
   if(['runs','sessions','usage_imports','usage_native'].includes(stream))add('Provider (exact)','provider','text');
   if(['tasks','journal','missions','mission_tasks','runs'].includes(stream))add('Search displayed records','query','text');
   add('From','start','date');add('To','end','date');const actions=el('div','pw-filter-actions');const apply=el('button','btn primary','Apply');apply.type='submit';actions.append(apply,button('Reset',()=>{st.filters={};st.cursor=null;st.stack=[];this.reload({resetScroll:true})},'arrows-clockwise'));form.append(actions);form.addEventListener('submit',e=>{e.preventDefault();const filters={};for(const [k,v] of new FormData(form))if(v.trim())filters[k]=v.trim();if(filters.start&&filters.end&&filters.start>filters.end){form.querySelector('[name=end]').setCustomValidity('End date must be on or after start date.');form.reportValidity();return}st.filters=filters;st.cursor=null;st.stack=[];this.reload({resetScroll:true})});form.querySelector('[name=end]')?.addEventListener('input',e=>e.target.setCustomValidity(''));form.querySelector('[name=start]')?.addEventListener('input',()=>form.querySelector('[name=end]')?.setCustomValidity(''));return form
  }
  historyView(){const stream=this.state.stream,wrap=el('div','pw-history');if(this.route.tab==='runs'||this.route.tab==='usage'){const streams=this.route.tab==='runs'?RUN_STREAMS:USAGE_STREAMS;let nav=el('div','pw-subtabs');nav.setAttribute('aria-label','Record types');for(const [key,label] of Object.entries(streams)){const btn=button(label,()=>{if(this.state.stream!==key){this.state.stream=key;this.reload({resetScroll:true})}},'',`pw-subtab ${stream===key?'on':''}`);btn.setAttribute('aria-pressed',String(stream===key));nav.append(btn)}wrap.append(nav)}
   if(this.route.tab==='proof')wrap.append(this.flagshipView());if(this.route.tab==='usage')wrap.append(this.usageView());if(this.route.tab==='runs')wrap.append(this.runMetricsView());if(['runs','proof'].includes(this.route.tab)&&this.summary.coverage?.mission_history_withheld_count>0)wrap.append(el('div','pw-coverage',`${num(this.summary.coverage.mission_history_withheld_count)} legacy mission records excluded: current creation registration not established.`));
   const sheet=panel(TAB_LABELS[this.route.tab],this.route.tab==='proof'?'Exact attempt and SHA.':'');if(this.route.tab==='tasks')sheet.append(button('Open task board',()=>this.openBoard(),'list-checks'));if(this.route.tab==='journal'&&typeof navigate==='function')sheet.append(button('Open recent journal view',()=>this.openJournal(),'notebook'));
   sheet.append(this.controls(stream));const data=this.data,rows=Array.isArray(data?.items)?data.items:[];let info=el('div','pw-page-meta');info.append(el('span','muted',`${num(data?.total)} matching · ${rows.length} on this page`));if(data?.date_basis)info.append(el('span','muted',String(data.date_basis).replaceAll('_',' ')));sheet.append(info);let list=el('div','pw-record-list');if(!rows.length)list.append(empty('No matching records',''));else for(const row of rows){let a=stream==='tasks'?this.taskRow(row):stream==='journal'?this.journalRow(row):stream==='runs'?this.runRow(row):stream==='proofs'?this.proofRow(row):stream==='missions'||stream==='mission_tasks'?this.missionRow(row,stream):stream==='sessions'?this.sessionRow(row):this.usageRow(row,stream);list.append(a)}sheet.append(list);const st=streamState(this.state),nav=el('div','pw-pagination');nav.setAttribute('aria-label','History pagination');const prev=button('Previous',()=>{if(st.stack.length){st.cursor=st.stack.pop();this.reload({resetScroll:true})}},'arrow-right'),next=button('Next',()=>{if(data?.next_cursor){st.stack.push(st.cursor);st.cursor=data.next_cursor;this.reload({resetScroll:true})}},'arrow-right');prev.disabled=!st.stack.length;next.disabled=!data?.next_cursor;nav.append(prev,el('span','muted',`Page ${st.stack.length+1}`),next);sheet.append(nav);wrap.append(sheet);return wrap
  }
  record(title,meta,current){let row=el('article','pw-record');let top=el('div','pw-record-top');let copy=el('div','pw-record-copy');copy.append(el('strong','',title));if(meta)copy.append(el('span','muted pw-record-meta',meta));top.append(copy);if(current)top.append(current);row.append(top);return row}
  codeSHA(row,value){const v=sha(value);if(!v)return;let code=el('code','pw-sha',v);code.title=v;row.append(code)}
  taskRow(t){const row=this.record(t.title||`Task #${display(t.id)}`,`#${display(t.id)} · ${t.parent_id?'Subtask of #'+t.parent_id:'Root task'} · ${timeValue(t.created_at)}`,badge(t.status));const facts=el('div','pw-inline-facts');if(t.priority!==null&&t.priority!==undefined)facts.append(el('span','',`Priority ${t.priority}`));if(t.due){facts.append(el('span',isOverdue(t)?'pw-overdue-label':'','Due '+t.due));if(isOverdue(t))facts.append(badge('overdue'));}if(t.started_at)facts.append(el('span','','Started '+timeValue(t.started_at)));if(t.done_at)facts.append(el('span','','Closed '+timeValue(t.done_at)));if(t.assignee)facts.append(el('span','','Assigned '+t.assignee));row.append(facts);if(scopedTask(t.id,this.route))row.append(button('Open task',()=>this.openTask(t.id),'arrow-right','btn sm pw-task-open'));else row.append(el('small','muted','History record'));return row}
  journalRow(j,compact=false){let row=compact?el('article','pw-activity-row'):this.record(`${statusLabel(j.kind)} · #${display(j.id)}`,`${timeValue(j.ts)} · ${display(j.actor_kind)}`,badge(j.kind));if(compact){row.classList.add('pw-journal-line');row.append(el('strong','',statusLabel(j.kind)),el('span','muted',timeValue(j.ts)))}if(j.preview)row.append(el('p','pw-preview',j.preview));else if(j.preview_withheld)row.append(el('p','muted','Preview withheld'));if(j.task_id&&scopedTask(j.task_id,this.route))row.append(button('Task #'+j.task_id,()=>this.openTask(j.task_id),'arrow-right','btn sm'));return row}
  runRow(r,compact=false){let row=compact?el('article','pw-activity-row'):this.record(`Attempt #${display(r.id)}`,`Mission #${display(r.mission_id)} · Task #${display(r.task_id)} · ${timeValue(r.created_at)}`,badge(r.lease_expired===true?'expired':r.status==='verified'&&r.proof_current===false?'review':r.status,r.status==='verified'&&r.proof_current===false?'Recorded verified · proof not current':null));if(compact){row.append(el('strong','',`Attempt #${display(r.id)}`),badge(r.lease_expired===true?'expired':r.status==='verified'&&r.proof_current===false?'review':r.status,r.status==='verified'&&r.proof_current===false?'Recorded verified · proof not current':null),el('span','muted',timeValue(r.created_at)))}const rt=r.runtime||{};let facts=el('div','pw-inline-facts');if(rt.health)facts.append(el('span','','Runtime '+statusLabel(rt.health).toLowerCase()));if(r.provider&&r.provider!=='unknown')facts.append(el('span','',r.provider+(r.model?' · '+r.model:'')));if(r.role&&r.role!=='unknown')facts.append(el('span','',r.role));if(rt.started_at)facts.append(el('span','','Started '+timeValue(rt.started_at)));if(rt.last_ping_at)facts.append(el('span','','Last heartbeat '+timeValue(rt.last_ping_at)));if(rt.ended_at||r.ended_at)facts.append(el('span','','Ended '+timeValue(rt.ended_at||r.ended_at)));if(rt.health==='ended'&&Number.isInteger(rt.exit_code))facts.append(el('span','','Exit '+rt.exit_code));row.append(facts);if(sha(r.checkpoint_sha))this.codeSHA(row,r.checkpoint_sha);if(!compact){let a=el('div','pw-row-actions');if(scopedMission(r,this.route))a.append(button('Open mission',()=>this.openMission(r),'target','btn sm'));if(ident(r.id)&&sha(r.checkpoint_sha))a.append(link('Inspect proof',`/review/${r.id}#evidence`,'shield-check','btn sm'),link('Open diff',`/review/${r.id}#diff`,'git-branch','btn sm'));row.append(a)}return row}
  flagshipView(){
   const panelEl=panel('Verification');panelEl.classList.add('pw-flagship');panelEl.dataset.flagship='';const v=this.flagship;
   if(!v){panelEl.append(empty('Verification unavailable','Check the registered folder and Git access in Projects. If the checkout moved, update its registration before refreshing.'));return panelEl}
   const stamp=el('div','pw-flagship-head');stamp.append(el('span','muted','Current committed source'));const commit=el('code','pw-sha',sha(v.head)?v.head.slice(0,12):'No commit');if(sha(v.head))commit.title=v.head;stamp.append(commit);panelEl.append(stamp);
   const grid=el('div','pw-flagship-grid');
   const list=x=>Array.isArray(x)?x:[],cnt=x=>integer(x)===null?'Unknown':num(x),short=x=>sha(x)?x.slice(0,12):'Unknown';
   const verdict=(status,label)=>badge(status==='pass'?'passed':status==='fail'?'failed':status==='incomplete'?'unknown':'recorded',label||({pass:'Passed',fail:'Failed',incomplete:'Incomplete'}[status]||'Not recorded'));
   const stateMessage=module=>module?.state==='unavailable'?'Unavailable':'Not recorded';
   const card=(key,title,symbol,mark,description)=>{let item=el('article','pw-flagship-card');item.dataset.flagshipModule=key;let top=el('div','pw-flagship-card-head'),name=el('div','pw-flagship-name');name.append(ico(symbol,18),el('h3','',title));top.append(name,mark);item.append(top,el('div','muted pw-flagship-intro',description));grid.append(item);return item};
   const disclosure=(parent,title,content)=>{const d=el('details','pw-disclosure');d.append(el('summary','',title),content);parent.append(d);return d};
   const lines=()=>el('div','pw-flagship-lines');
   const ref=(box,caption,value)=>{const row=el('div','pw-flagship-line');row.append(el('span','muted',caption),el('code','pw-sha',value));box.append(row)};
   const attemptLink=(row,attempt,fragment='evidence')=>{if(ident(attempt))row.append(link('Open review',`/review/${attempt}#${fragment}`,'shield-check','btn sm'))};
   const gateText={bound_pass:'Required gate · passed',bound_fail:'Required gate · failed',bound_incomplete:'Required gate · incomplete',unbound_required:'Receipt not bound to required gate',historical:'Historical receipt',supplemental:'Supplemental receipt'};
   const journeyRow=r=>{const box=el('article','pw-flagship-evidence');let h=el('div','pw-flagship-row-head');h.append(el('strong','',display(r.scenario_id)),verdict(r.status));box.append(h,el('small','muted',`Attempt #${display(r.attempt)} · ${short(r.head)} · ${gateText[r.gate]||'Recorded receipt'}`));
    const cases=lines();for(const c of list(r.candidate)){const row=el('div','pw-flagship-line');row.append(el('span','',`${display(c.browser)} ${display(c.width)}×${display(c.height)}`),verdict(c.status));cases.append(row);for(const step of list(c.steps).filter(x=>x.status!=='pass'))cases.append(el('small','pw-flagship-step',`${display(step.id)} · ${display(step.failure_class||step.status).replaceAll('_',' ')}`))}box.append(cases);let refs=lines();ref(refs,'Receipt SHA-256',display(r.receipt_sha256));ref(refs,'Receipt ID',display(r.receipt_id));for(const c of list(r.candidate).filter(x=>sha(x.screenshot_sha256)))ref(refs,`${c.browser} screenshot`,c.screenshot_sha256);disclosure(box,'Receipt references',refs);attemptLink(box,r.attempt,'evidence');return box};
   const j=v.journey||{},jc=list(j.current),ja=list(j.archive),last=jc[0];let js=last?`${cnt(list(last.candidate).filter(x=>x.status==='pass').length)}/${cnt(last.case_count)} cases passed · latest receipt`:'No current journey receipt';
   const human=card('journey','Human Simulator','target',last?verdict(last.status):verdict(null,stateMessage(j)),js);
   if(jc.length){let d=lines();jc.forEach(r=>d.append(journeyRow(r)));disclosure(human,`Current receipts (${jc.length})`,d)}
   if(ja.length){let d=lines();ja.forEach(r=>d.append(journeyRow(r)));disclosure(human,`Archived receipts (${ja.length})`,d)}
   const excluded=(j.excluded_invalid||0)+(j.excluded_registration||0)+(j.excluded_unbound||0);if(excluded||j.history_truncated)human.append(el('small','muted','History limited · unavailable receipts excluded'));
   const proof=v.proof||{},p=proof.current;const agent=card('proof','Agent Proof','shield-check',p?verdict(p.verdict):verdict(null,stateMessage(proof)),p?`Attempt #${display(p.attempt_id)} · ${cnt(p.observed_checks)}/${cnt(p.declared_checks)} native checks`:'No current composite proof');
   if(p){let detail=lines();for(const [label,status] of [['Native tests',p.tests_status],['Required journey',p.journey_required?p.journey_status:null]]){let r=el('div','pw-flagship-line');r.append(el('span','',label),verdict(status,status?null:'Not required'));detail.append(r)}detail.append(el('small','muted',`Human review: ${display(p.human_acceptance)} · ${p.human_acceptance_required?'required':'separate'} · not a release approval`));ref(detail,'Packet SHA-256',display(p.packet_digest));disclosure(agent,'Composite evidence',detail);attemptLink(agent,p.attempt_id)}
   const oldProofs=list(proof.archive);if(oldProofs.length){let d=lines();for(const a of oldProofs){let row=el('div','pw-flagship-line');row.append(el('span','',`Attempt #${display(a.attempt_id)} · ${short(a.source_sha)}`),el('small','muted',a.proof_recorded?'Recorded · other revision':'No recorded proof'));attemptLink(row,a.attempt_id);d.append(row)}disclosure(agent,`Other checkpoints (${oldProofs.length})`,d)}
   if(list(proof.current_candidates).length>1)agent.append(el('small','muted','Latest current attempt shown; other attempts below.'));
   const immune=v.immune||{},items=list(immune.items),recurrences=items.reduce((sum,r)=>sum+(integer(r.recurrence_revisions_since_review)||0),0),iBadge=items.length?badge(recurrences?'failed':'recorded',recurrences?'Recurrences recorded':'History recorded'):verdict(null,stateMessage(immune));
   const memory=card('immune','Agent Immune','bug',iBadge,items.length?`${items.length}${immune.more?'+':''} ${items.length===1&&!immune.more?'incident':'incidents'} · ${recurrences} ${recurrences===1?'recurrence':'recurrences'}`:'No reviewed incident history');
   if(items.length){let d=lines();for(const r of items){const row=el('div','pw-flagship-evidence');let h=el('div','pw-flagship-row-head');h.append(el('strong','',display(r.scenario_id)),badge(r.state==='candidate'?'review':'recorded',display(r.state).replaceAll('_',' ')));row.append(h,el('small','muted',`${display(r.step_id)} · ${cnt(r.distinct_failed_revisions)} failed revisions · ${cnt(r.recurrence_revisions_since_review)} recurrences`));if(sha(r.repaired_sha))row.append(el('small','muted','Reviewed repair '+short(r.repaired_sha)));let refs=lines();ref(refs,'Incident fingerprint',display(r.fingerprint));ref(refs,'Last event SHA-256',display(r.head_event_digest));disclosure(row,'Owner review (CLI)',refs);d.append(row)}d.append(el('small','muted','Historical owner decisions, not a current gate. Rules are never activated automatically.'));disclosure(memory,'Incident history',d)}
   const cli=lines();cli.append(el('code','pw-sha','bin/agent-hq immune list'),el('small','muted','Inspect exact receipt and review digest before record, review or retire.'));disclosure(memory,'Review in terminal',cli);
   const slop=v.anti_slop||{},sc=list(slop.current),sa=list(slop.archive),latest=sc[0];const audit=card('anti-slop','Anti-Slop','list-checks',latest?verdict(latest.status):verdict(null,stateMessage(slop)),latest?`${cnt(latest.unsuppressed_count)} ${latest.unsuppressed_count===1?'finding':'findings'} · ${cnt(latest.coverage?.inspected_sources)}/${cnt(latest.coverage?.selected_sources)} sources`:'No recorded current audit');
   const auditRow=r=>{let box=el('article','pw-flagship-evidence'),h=el('div','pw-flagship-row-head');h.append(el('strong','',short(r.commit)),verdict(r.status));box.append(h,el('small','muted',`${cnt(r.unsuppressed_count)} ${r.unsuppressed_count===1?'finding':'findings'} · ${r.coverage?.complete===true?'Selected coverage complete':'Coverage incomplete'} · ${cnt(r.suppressed_count)} reviewed exceptions`));for(const f of list(r.findings)){let row=el('div','pw-flagship-line');row.append(el('span','',display(f.rule)),el('small','muted',`${f.suppressed?'Suppressed · ':''}${cnt(f.anchor_count)} anchors${f.anchors_limited?' · limited view':''}`));box.append(row);for(const a of list(f.anchors))box.append(el('small','pw-flagship-step',`Blob ${short(a.blob_oid)} · lines ${display(a.line)}–${display(a.end_line)}`))}let refs=lines();if(r.findings_limited)box.append(el('small','muted','Finding detail limited; counts reflect the recorded audit.'));ref(refs,'Record SHA-256',display(r.record_sha256));ref(refs,'Report SHA-256',display(r.report_sha256));ref(refs,'Policy SHA-256',display(r.policy_sha256));disclosure(box,'Report references',refs);return box};
   if(sc.length){let d=lines();sc.forEach(r=>d.append(auditRow(r)));disclosure(audit,`Current audits (${sc.length})`,d)}if(sa.length){let d=lines();sa.forEach(r=>d.append(auditRow(r)));disclosure(audit,`Archived audits (${sa.length})`,d)}
   if(slop.history_bounded||slop.excluded_records) audit.append(el('small','muted','History limited · unavailable receipts excluded'));let guide=lines();guide.append(el('code','pw-sha','python3 -m agenthq.anti_slop --workspace-db DB --policy POLICY --sha256 REVIEWED_SHA256'+(slop.recording_available?' --record-reviewed':'')),el('small','muted','Inspect approved committed source only; no AI authorship inference or release authorization.'));disclosure(audit,'Reviewed audit (CLI)',guide);
   const purposes={
    journey:'Replay browser steps and locate the first failure.',
    proof:'Compare required checks with evidence for this commit.',
    immune:'Track known failures and their regression checks.',
    'anti-slop':'Inspect code quality findings and possible false positives.'
   };
   for(const item of grid.children){
    const purpose=purposes[item.dataset.flagshipModule];
    if(purpose)item.firstElementChild.after(el('p','muted',purpose));
   }
   panelEl.append(grid);
   const related=el('div','pw-inline-facts');
   for(const [title,route] of [['Crash Lab · API compatibility','crash-lab'],['Evaluation Lab · offline examples','evaluation-lab']]){
    const destination=route==='crash-lab'?'Crash Lab':'Evaluation Lab';
    related.append(button(title,()=>pickerSelectBoard(this.route.id,false,{expectedToken:this.route.token,destination})))
   }
   panelEl.append(related);return panelEl;
  }
  proofRow(p){let row=this.record(`Proof #${display(p.id)}`,`Attempt #${display(p.attempt_id)} · Task #${display(p.task_id)} · Mission #${display(p.mission_id)} · ${timeValue(p.created_at)}`,badge(p.passed===true||p.passed===1?'passed':p.passed===false||p.passed===0?'failed':'unknown',p.passed===true||p.passed===1?'Passed':p.passed===false||p.passed===0?'Failed':'Not recorded'));this.codeSHA(row,p.sha);const currentHead=sha(this.flagship?.head),sameHead=currentHead&&sha(p.sha)===currentHead;row.append(el('span','muted',sameHead?(p.current_verified===true?'Current verified checkpoint':'Current project revision · not verified'):p.current_verified===true?(currentHead?'Verified attempt · other project revision':'Verified attempt · current source unavailable'):'Historical or not current proof'));let exact=sha(p.sha)&&ident(p.attempt_id)&&(p.exact_review_packet===true||sha(p.checkpoint_sha)===sha(p.sha));if(exact){let a=el('div','pw-row-actions');a.append(link('Inspect proof',`/review/${p.attempt_id}#evidence`,'shield-check','btn sm'),link('Open diff',`/review/${p.attempt_id}#diff`,'git-branch','btn sm'));row.append(a)}else row.append(el('small','muted','Matching review packet unavailable.'));return row}
  missionRow(m,stream){const missionId=stream==='missions'?m.id:m.mission_id;const row=this.record(m.title||`${stream==='missions'?'Mission':'Mission task'} #${display(m.id)}`,`${timeValue(m.created_at)} · Mission #${display(missionId)}`,m.status?badge(m.status):null);if(m.base_sha)this.codeSHA(row,m.base_sha);let facts=el('div','pw-inline-facts');if(Number.isInteger(m.task_count))facts.append(el('span','',`Tasks ${m.task_count}`));if(Number.isInteger(m.verified_count))facts.append(el('span','',`Current verified ${m.verified_count}`));row.append(facts);const detail={...m,mission_id:missionId,task_id:stream==='mission_tasks'?m.id:null,id:null};if(scopedMission(detail,this.route))row.append(button('Open mission',()=>this.openMission(detail),'target','btn sm'));return row}
  sessionRow(s){let row=this.record(`Session record #${display(s.id)}`,`${display(s.provider)} · ${timeValue(s.started_at)}`,badge(s.archived?'archive':'recorded',s.archived?'Archived':'Recorded'));row.append(el('span','muted',s.ended_at?'Ended '+timeValue(s.ended_at):'No end recorded'));if(s.imported)row.append(el('span','muted','Imported record'));return row}
  usageRow(r,stream){let row=this.record(`${stream==='usage_imports'?'Imported receipt':'Native observation'} #${display(r.id)}`,`${display(r.provider)}${r.model?' · '+r.model:''} · ${timeValue(r.reported_at||r.observed_at||r.created_at||r.recorded_at)}`,badge('recorded','Recorded'));let facts=el('div','pw-inline-facts');for(const [label,key] of [['Input','input_tokens'],['Output','output_tokens'],['Cached input','cached_input_tokens'],['Reasoning output','reasoning_output_tokens']])if(r[key]!==undefined&&r[key]!==null)facts.append(el('span','',`${label} ${typeof r[key]==='number'?num(r[key]):r[key]}`));if(r.cost_usd_micros!==undefined&&r.cost_usd_micros!==null)facts.append(el('span','',`Reported cost ${micros(r.cost_usd_micros,'USD')} (not authenticated billing)`));if(!facts.children.length)facts.append(el('span','muted','No reported quantities'));row.append(facts);return row}
  usageView(){
   const box=panel('Usage observations','By source · not a provider bill');const u=this.usage,c=this.summary.counts||{};
   const value=(v)=>known(v)?num(v):'Unknown';
   const amount=(v)=>v===null||v===undefined?'Unknown':micros(v,'USD');
   const quantity=(n,singular)=>value(n)+' '+singular+(n===1?'':'s');
   const kpi=(title,v,note,name)=>{const item=el('div','pw-usage-kpi');item.append(ico(name,17),el('span','pw-data-label',title),el('strong','pw-num',v),el('small','muted',note));return item};
   const runtime=this.metrics,live=runtime?.live||{},t=runtime?.time||{},kpis=el('div','pw-usage-kpis');
   kpis.append(kpi('Recorded sessions',value(c.sessions),'All registration history','robot'),
     kpi('Active managed runs',value(live.active_managed_attempts),'Current observed attempts · not unique agents','target'),
     kpi('Agent time',known(t.completed_agent_seconds)?seconds(t.completed_agent_seconds):'Unknown','Completed observed intervals · selected period','clock'),
     kpi('Project spend', 'Unknown','No authenticated project total','gauge'));
   if(u){const w=u.window||{};box.append(el('p','pw-usage-period',`${w.start_utc===0?'All history':timeValue(w.start_utc)} – ${timeValue(w.end_utc)} · end exclusive`))}
   box.append(kpis);
   if(!u){box.append(el('p','muted',this.metricsError||'Usage aggregate not available.'));return box}
   const coverage=u.coverage||{},cov=el('div','pw-facts');cov.append(field('Attempts with observations (selected period)',value(coverage.attempts_with_any_nonfixture_observation)),field('Attempts (all registration history)',value(coverage.scoped_attempts)),field('Overlapping source attempts (period)',value(coverage.overlap_attempts)),field('All-history attempts without period observations',value(coverage.attempts_without_nonfixture_observation)));
   if(runtime){cov.append(field('Valid claims (not live agents)',value(live.valid_claims)),field('Completed elapsed time (union)',known(t.completed_wall_seconds)?seconds(t.completed_wall_seconds):'Unknown'),field('Completed runtime intervals',value(t.completed_intervals_in_window)));const rw=runtime.window||{};cov.append(field('Observed runtime until',timeValue(rw.effective_end_utc)))}
   const coverageDisclosure=el('details','pw-disclosure');coverageDisclosure.append(el('summary','','Coverage & runtime details'),cov);box.append(coverageDisclosure);
   const laneCard=(label,lane,clock)=>{
    const card=el('section','pw-usage-lane');card.append(el('h3','',label),el('p','muted',`${quantity(lane.receipts,'receipt')} · ${quantity(lane.attempts,'attempt')} · ${clock}`));
    const f=lane.fields||{},primary=el('div','pw-usage-values');const input=f.input_total,output=f.output_total;
    // Compare only complete equal-cohort input/output reports, never combine
    // different sources or partial/overlapping receipts into a token total.
    const comparable=known(input?.reported_subset_sum)&&known(output?.reported_subset_sum)&&known(lane.receipts)&&lane.receipts>0&&input.receipts_with_value===lane.receipts&&output.receipts_with_value===lane.receipts&&!input.receipts_missing_value&&!output.receipts_missing_value&&!lane.excluded_overlapping_domain_receipts&&!lane.excluded_overlapping_aggregate_receipts;
    const max=comparable?Math.max(input.reported_subset_sum,output.reported_subset_sum):0;
    for(const [caption,data,style] of [['Input tokens',input,'input'],['Output tokens',output,'output']]){const cell=el('div','pw-usage-value');cell.append(el('span','pw-data-label',caption),el('strong','pw-num',value(data?.reported_subset_sum)));
      if(data&&known(data.receipts_missing_value)&&data.receipts_missing_value>0)cell.append(el('small','muted',`${value(data.receipts_with_value)} known · ${value(data.receipts_missing_value)} missing`));
      if(max>0){const track=el('div','pw-usage-bar');track.setAttribute('aria-hidden','true');const fill=el('span','pw-usage-bar-'+style);fill.style.width=(data.reported_subset_sum/max*100)+'%';track.append(fill);cell.append(track)}primary.append(cell)}
    card.append(primary);
    if(lane.excluded_overlapping_domain_receipts)card.append(el('p','pw-usage-warning',`${value(lane.excluded_overlapping_domain_receipts)} receipts withheld: ambiguous account lineage.`));if(lane.excluded_overlapping_aggregate_receipts)card.append(el('p','pw-usage-warning',`${value(lane.excluded_overlapping_aggregate_receipts)} overlapping aggregate receipts excluded.`));
    const details=el('details','pw-disclosure');const extra=el('div','pw-facts');for(const [caption,key]of [['Cached input (subset)','cache_read'],['Reasoning output (subset)','reasoning_output']]){const data=f[key],cell=field(caption,value(data?.reported_subset_sum));if(data)cell.append(el('small','muted',`${value(data.receipts_with_value)} known · ${value(data.receipts_missing_value)} missing`));extra.append(cell)}details.append(el('summary','','Token details'),extra);card.append(details);
    if(lane.legacy_reported_cost_usd_micros)card.append(field('Imported reported cost · not authenticated',amount(lane.legacy_reported_cost_usd_micros.reported_subset_sum)));return card;
   };
   const hasRows=lane=>!!lane&&(lane.receipts>0||lane.excluded_overlapping_domain_receipts>0||lane.excluded_overlapping_aggregate_receipts>0);
   const lanes=[['Native terminal observations',u.native_reported,'Recorded locally'],['Legacy operator imports',u.legacy_operator_import,'Reported time'],['Provider export · requests',u.normalized_provider_export?.requests,'Usage time'],['Provider export · attempt aggregates',u.normalized_provider_export?.attempt_aggregates,'Usage time']];
   const grid=el('div','pw-usage-lanes');const emptyLanes=[];for(const [label,lane,clock]of lanes){if(!hasRows(lane)){emptyLanes.push(label);continue}grid.append(laneCard(label,lane,clock))}
   if(grid.children.length)box.append(grid);if(emptyLanes.length){const absent=el('details','pw-disclosure');absent.append(el('summary','',`${emptyLanes.length} sources without records`),el('p','muted',emptyLanes.join(' · ')));box.append(absent)}
   const estimate=u.api_equivalent||{},quote=el('section','pw-usage-lane');quote.append(el('h3','','API-equivalent estimate'),field('Estimated provider request cost · not a bill',amount(estimate.provider_export?.known_subset_usd_micros)));
   if(estimate.provider_export?.reason_unknown==='no_reviewed_catalog')quote.append(el('p','muted','No reviewed pricing catalog.'));
   else if(estimate.provider_export)quote.append(el('p','muted',`${value(estimate.provider_export.priced_requests)} priced · ${value(estimate.provider_export.unpriced_requests)} unpriced requests`));box.append(quote);
   const billing=u.billing||{},billingRow=(label,item)=>{const cost=item.unit==='currency_micros'?micros(item.reported_subset_sum,item.currency):micros(item.reported_subset_sum,item.unit?.replace('_micros','').replaceAll('_',' '));const account=/^[a-f0-9]{64}$/.test(item.account_sha256||'')?item.account_sha256.slice(0,12):'—',group=field(`${label} · ${display(item.issuer)} · account ${account} · ${display(item.kind).replaceAll('_',' ')} · ${display(item.allocation).replaceAll('_',' ')}`,item.reported_subset_sum===null||item.reported_subset_sum===undefined?'Unknown':cost);if(item.excluded_overlapping_lines)group.append(el('small','muted',`${value(item.excluded_overlapping_lines)} ambiguous lines withheld`));return group};
   const bill=el('section','pw-usage-lane');bill.append(el('h3','','Reported billing exports'),el('p','muted','Not authenticated billing · account and request amounts remain separate.'));
   for(const item of Array.isArray(billing.provider_reported)?billing.provider_reported:[])bill.append(billingRow('Provider export',item));if(!billing.provider_reported?.length)bill.append(el('p','muted','No reported provider billing lines.'));if(billing.excluded_window_partial_lines)bill.append(el('small','muted',`${value(billing.excluded_window_partial_lines)} partial-period lines excluded`));box.append(bill);
   const fixtureLanes=[['Synthetic fixture · requests',u.synthetic_fixture?.requests],['Synthetic fixture · attempt aggregates',u.synthetic_fixture?.attempt_aggregates]].filter(([,lane])=>hasRows(lane));
   if(fixtureLanes.length||billing.synthetic_fixture?.length){const synthetic=el('details','pw-disclosure pw-synthetic-usage');synthetic.append(el('summary','','Synthetic test records · excluded from project metrics'));for(const [label,lane] of fixtureLanes)synthetic.append(laneCard(label,lane,'Fixture usage time'));for(const item of billing.synthetic_fixture||[])synthetic.append(billingRow('Synthetic fixture',item));if(estimate.synthetic_fixture?.priced_requests>0)synthetic.append(field('Synthetic API estimate',amount(estimate.synthetic_fixture.known_subset_usd_micros)));box.append(synthetic)}
   return box
  }
  runMetricsView(){const box=panel('Observed runtime','Confirmed intervals · not model or human hours');const m=this.metrics;if(!m){box.append(el('p','muted',this.metricsError||'Runtime aggregate not available.'));return box}const live=m.live||{},t=m.time||{},w=m.window||{},coverage=t.completed_coverage||{};box.append(el('p','muted',`${display(w.start_local)} – ${display(w.effective_end_local)} (${display(w.timezone_name)}) · observed ${timeValue(m.observed_at)}`));const grid=el('div','pw-facts');for(const [label,value]of [['Managed active observations',num(live.active_managed_attempts)],['Valid claims (not liveness)',num(live.valid_claims)],['Agent runtime (sum)',seconds(t.completed_agent_seconds)],['Elapsed runtime (union)',seconds(t.completed_wall_seconds)],['Peak concurrency',num(t.completed_peak_concurrency)],['Ended intervals',num(t.completed_intervals_in_window)],['Observed retry claims',num(t.retry_claims_in_window)],['Remote active processes',num(live.remote_workers?.active_processes)]])grid.append(field(label,value));box.append(grid);const detail=el('details','pw-disclosure');detail.append(el('summary','','Coverage'),el('p','muted',`${num(coverage.completed_runtime_attempts)} ended · ${num(coverage.open_runtime_attempts)} open · ${num(coverage.unobserved_runtime_attempts)} unobserved · ${num(coverage.invalid_runtime_attempts)} invalid · ${num(coverage.denominator_all_scope_attempts)} total. Open intervals excluded from completed runtime.`));box.append(detail);return box
  }
  settingsView(){const p=this.summary.project,grid=el('div','pw-grid pw-settings');let basic=panel('Project settings');let facts=el('div','pw-facts');for(const [label,value]of [['Name',p.name],['Status',statusLabel(p.status)],['Kind',({own:'Own product',client:'Client work'})[p.kind]||display(p.kind)],['Section',({site:'Sites',app:'Web apps',mobile:'Mobile',bot:'Bots',game:'Games',lib:'Libraries',infra:'Infra',content:'Content',other:'Other'})[p.section]||display(p.section)],['Priority',known(p.priority)?'P'+p.priority:'Unknown'],['Created',timeValue(p.created_at)],['Updated',timeValue(p.updated_at)]])facts.append(field(label,value));basic.append(facts);if(typeof renderDrawer==='function'||typeof openProjectQuickDetails==='function')basic.append(button('Edit project settings',()=>this.quickEdit(),'folder'));grid.append(basic);let scope=panel('Registration');scope.append(el('p','',`Project #${this.route.id} · ${p.slug||'Registered project'}`));const actions=el('div','pw-settings-actions');actions.append(link('Project permalink',projectWorkspaceURL(this.route.id,this.route.token,'summary'),'git-branch'),button('Open scoped task board',()=>this.openBoard(),'list-checks'));scope.append(actions);grid.append(scope);return grid}

 }
 customElements.define('hq-project-workspace',ProjectPage);
})();
