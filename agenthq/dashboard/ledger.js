/* Local metadata ledger: all search and archive filters run before pagination. */
const ledger={query:'',archived:false,page:0,rows:[],sequence:0,project:'',provider:'',scopeKey:'',loadedScope:'',detail:0,projectToken:'',projectStore:''};
document.addEventListener('hq-project-selected',()=>{ledger.project='';ledger.projectToken='';ledger.projectStore=''});
async function ledgerAPI(data) {
  const r=await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json','X-AgentHQ':'1'},body:JSON.stringify(data)});
  if(!r.ok){const j=await r.json();throw Error(j.error||'Session request failed')}
  return r.json();
}
function ledgerScope(){
  const prefs=typeof pickerPrefs==='function'?pickerPrefs():{}, projects=S.projects||[];
  const global=!!(prefs.activeToken||prefs.lost);
  const p=global?projects.find(x=>x.scope_token===prefs.activeToken&&prefs.activeToken):projects.find(x=>String(x.id)===ledger.project&&ledger.project&&x.scope_token===ledger.projectToken&&ledger.projectStore===(S.project_picker_scope||''));
  const lost=!!(prefs.lost||(global||ledger.project)&&!p);
  const key=(S.project_picker_scope||'')+'|'+(lost?'lost':p?.scope_token||'all');
  if(key!==ledger.scopeKey){
    ledger.scopeKey=key;ledger.page=0;ledger.provider='';ledger.rows=[];ledger.loadedScope='';ledger.detail=0;ledger.sequence++;
  }
  return {global,p,lost,key,fields:p?{project:String(p.id),project_token:p.scope_token}:{}};
}
function ledgerReadyScope(){
  const scope=ledgerScope();
  if(scope.lost||scope.key!==ledger.loadedScope)throw Error('Refresh the selected session records.');
  return scope;
}
function sessionDetail(s){
  const state=s.imported?'Imported history':s.ended_at?'Closed record':'Open record';
  const fields=[['Provider',s.provider||'Not recorded'],['Project',s.project||'Unassigned'],['Workstream',s.workstream||'Not set'],['State',state],['Started',s.started_at||'Not recorded'],['Ended',s.ended_at||'Not recorded'],['Duration',sysDuration(s)],['Collection',s.archived?'Archived':'Current'],['Portable record ID',s.record_key||'Not recorded']];
  return '<div class="ledger-session-details" id="ledger-detail-'+mid(s.id)+'" aria-label="Session metadata" '+(ledger.detail===s.id?'':'hidden')+'><h3>Session details</h3><dl>'+fields.map(([label,value])=>'<div><dt>'+esc(label)+'</dt><dd>'+esc(value)+'</dd></div>').join('')+'</dl><p>Recorded metadata only. No conversation or live process status is available here.</p></div>';
}
function sessionWorkbench(){
  const scope=ledgerScope();
  const providers=scope.p||scope.lost?[]:[...new Set((S.sessions||[]).map(s=>s.provider).filter(Boolean))].sort();
  if(ledger.provider&&!providers.includes(ledger.provider))providers.push(ledger.provider);
  const projects=(S.projects||[]).map(p=>[p.id,p.name]);
  queueMicrotask(refreshLedger);
  return `<section class="sys-page sys-agents review-workbench">${sysHead('Workspace / Activity','Agents','',sysNav('Inspect missions','Missions'))}
  <section class="ledger-panel" aria-label="Session ledger">
    <div class="review-heading"><div><h2>Session ledger</h2><p>Metadata only · open ≠ running.</p></div>
      <div class="ledger-actions"><button class="btn" type="button" id="ledger-export" disabled>${sysI('list',15)} Export this page</button>
      <label class="btn ledger-import" ${scope.p||scope.lost?'aria-disabled="true" title="Imports are unassigned. Choose All projects to import."':''}>${sysI('plus',15)} Import metadata<input class="ws-sr" id="ledger-file" type="file" accept=".json,application/json" aria-label="Import metadata" ${scope.p||scope.lost?'disabled':''}></label></div>
    </div>
    <div class="ledger-controls">
      <label>Search<input type="search" id="ledger-query" maxlength="100" placeholder="Workstream, project, date, provider…" value="${esc(ledger.query)}"></label>
      ${scope.global?'<label>Project<span class="ledger-scope-label">'+esc(scope.p?.name||'Selection expired')+'</span></label>':`<label>Project<select id="ledger-project" data-hq-picker data-hq-label="Project" data-hq-search>${scope.lost?'<option value="__lost__" selected disabled>Selection expired</option>':''}${[['','All projects'],...projects].map(([v,n])=>wsOption(v,n,scope.lost?'__lost__':ledger.project)).join('')}</select></label>`}
      <label>Provider<select id="ledger-provider" data-hq-picker data-hq-label="Provider">${[['','All providers'],...providers.map(s=>[s,s])].map(([v,n])=>wsOption(v,n,ledger.provider)).join('')}</select></label>
      <label>Collection<select id="ledger-archive" data-hq-picker data-hq-label="Collection">${[['0','Current'],['1','Archived']].map(([v,n])=>wsOption(v,n,ledger.archived?'1':'0')).join('')}</select></label>
    </div>
    <div id="ledger-results" role="region" aria-label="Session results"><p class="review-muted" role="status">Reading session records…</p></div>
  </section></section>`;
}
async function refreshLedger() {
  const root=document.getElementById('ledger-results');if(!root)return;
  const scope=ledgerScope(),sequence=++ledger.sequence;
  const exp=document.getElementById('ledger-export');exp.disabled=true;ledger.loadedScope='';
  if(scope.lost){ledger.rows=[];ledger.detail=0;root.innerHTML=sysEmpty('Project selection expired','Choose a current project.','robot');return}
  try {
    const data=await ledgerAPI({action:'session_list',query:ledger.query,page:ledger.page,archived:ledger.archived,provider:ledger.provider,...scope.fields});
    if(sequence!==ledger.sequence||!root.isConnected||ledgerScope().key!==scope.key)return;
    ledger.loadedScope=scope.key;
    ledger.rows=data.sessions;ledger.page=data.page;exp.disabled=!ledger.rows.length;
    if(!ledger.rows.some(s=>s.id===ledger.detail))ledger.detail=0;
    const provider=document.getElementById('ledger-provider');
    provider.innerHTML=[['','All providers'],...data.providers.map(v=>[v,v])].map(([v,n])=>wsOption(v,n,ledger.provider)).join('');
    const groups=new Map();
    for(const s of ledger.rows){const key=s.workstream||'';if(!groups.has(key))groups.set(key,[]);groups.get(key).push(s)}
    const row=s=>`<article class="ledger-row">
      <button type="button" class="ledger-project-name ledger-open" data-ledger-open="${mid(s.id)}" aria-label="Open session record ${mid(s.id)}" aria-expanded="${ledger.detail===s.id}" aria-controls="ledger-detail-${mid(s.id)}"><span class="ledger-icon">${sysI('robot',18)}</span><div><strong>${esc(s.project||'Unassigned project')}</strong><small>${esc(s.provider||'Provider not recorded')}</small></div>${sysI('caret-down',14)}</button>
      <span class="ledger-record-state"><span class="review-badge neutral">${sysI(s.imported?'archive':'clock',13)}${s.imported?'Imported history':s.ended_at?'Closed record':'Open record'}</span><small>${esc(s.started_at||'No start recorded')}${sysDuration(s)!=='—'?' · '+esc(sysDuration(s)):''}</small></span>
      <label class="ledger-workstream"><span>Workstream</span><input data-ledger-group="${mid(s.id)}" maxlength="64" value="${esc(s.workstream)}" placeholder="Set a workstream" aria-label="Workstream for ${esc(s.project||'unassigned project')} record ${mid(s.id)}"></label>
      <button class="btn ledger-archive-action" data-ledger-archive="${mid(s.id)}" aria-label="${s.archived?'Restore':'Archive'} ${esc(s.project||'session')} record ${mid(s.id)}">${sysI(s.archived?'arrows-clockwise':'archive',15)}${s.archived?'Restore':'Archive'}</button>
      ${sessionDetail(s)}
    </article>`;
    root.innerHTML=`<div class="ledger-summary" role="status"><strong>${data.total}</strong> matching record${data.total===1?'':'s'} <span>${ledger.archived?'Archived collection':'Current collection'}</span></div>`+
      ([...groups].map(([k,v])=>`<section class="ledger-group"><div class="ledger-group-head"><h3>${sysI('list',15)} ${esc(k||'No workstream')}</h3><span>${v.length} on this page</span></div>${v.map(row).join('')}</section>`).join('')||sysEmpty('No matching sessions',ledger.archived?'Archived history appears here.':'Try another filter or import a metadata file.','robot'))+
      (data.total>data.limit?`<div class="ledger-actions ledger-pagination"><button class="btn" data-ledger-page="-1" ${!data.page?'disabled':''}>Previous</button><span>Page ${data.page+1} of ${Math.ceil(data.total/data.limit)}</span><button class="btn" data-ledger-page="1" ${(data.page+1)*data.limit>=data.total?'disabled':''}>Next</button></div>`:'');
  }catch(err){if(sequence===ledger.sequence&&root.isConnected){ledger.rows=[];ledger.detail=0;ledger.loadedScope='';root.innerHTML='<div class="review-alert" role="alert">'+esc(err.message)+'</div><button class="btn" id="ledger-retry">Try again</button>'}}
}
let ledgerQueryTimer;
document.addEventListener('input',e=>{
  if(e.target.id!=='ledger-query')return;
  ledger.query=e.target.value;ledger.page=0;ledger.detail=0;ledger.loadedScope='';ledger.sequence++;
  document.getElementById('ledger-export').disabled=true;
  clearTimeout(ledgerQueryTimer);ledgerQueryTimer=setTimeout(refreshLedger,120);
});
document.addEventListener('change',async e=>{
  const el=e.target;
  try{
    if(['ledger-project','ledger-provider','ledger-archive'].includes(el.id)){
      if(el.id==='ledger-project'){if(ledgerScope().global)return;const p=S.projects.find(x=>String(x.id)===el.value);ledger.project=el.value;ledger.projectToken=p?.scope_token||'';ledger.projectStore=S.project_picker_scope||''}
      if(el.id==='ledger-provider')ledger.provider=el.value;
      if(el.id==='ledger-archive')ledger.archived=el.value==='1';ledger.page=0;ledger.detail=0;
    }else if(el.hasAttribute('data-ledger-group')){
      const scope=ledgerReadyScope();if(!ledger.rows.some(s=>s.id===+el.dataset.ledgerGroup))throw Error('Refresh the session records.');
      await ledgerAPI({action:'session_edit',id:+el.dataset.ledgerGroup,workstream:el.value,...scope.fields});
    }else if(el.id==='ledger-file'){
      const f=el.files?.[0];if(!f)return;
      if(f.size>800000)throw Error('Choose a metadata file under 800 KB');
      const scope=ledgerScope();if(scope.p||scope.lost)throw Error('Choose All projects to import unassigned metadata.');
      const bundle=JSON.parse(await f.text());if(ledgerScope().key!==scope.key)throw Error('Project selection changed.');
      const result=await ledgerAPI({action:'session_import',bundle});el.value='';
      toast('Imported '+result.added+'; '+result.skipped+' already present.');await load();return;
    }else return;
    await refreshLedger();
  }catch(err){toast(err.message);if(el.id==='ledger-file')el.value='';else await refreshLedger()}
});
document.addEventListener('click',async e=>{
  const btn=e.target.closest('button');if(!btn)return;
  try{
    if(btn.hasAttribute('data-ledger-open')){
      ledgerReadyScope();const id=+btn.dataset.ledgerOpen;if(!ledger.rows.some(s=>s.id===id))return;
      ledger.detail=ledger.detail===id?0:id;
      for(const b of document.querySelectorAll('[data-ledger-open]')){
        const active=+b.dataset.ledgerOpen===ledger.detail;b.setAttribute('aria-expanded',String(active));
        const panel=document.getElementById(b.getAttribute('aria-controls'));if(panel)panel.hidden=!active;
      }return;
    }
    if(btn.id==='ledger-retry'){await refreshLedger();return}
    if(btn.hasAttribute('data-ledger-page')){ledger.page+=Number(btn.dataset.ledgerPage);ledger.detail=0;await refreshLedger();return}
    if(btn.hasAttribute('data-ledger-archive')){const scope=ledgerReadyScope();if(!ledger.rows.some(s=>s.id===+btn.dataset.ledgerArchive))throw Error('Refresh the session records.');await ledgerAPI({action:'session_edit',id:+btn.dataset.ledgerArchive,archived:!ledger.archived,...scope.fields});await refreshLedger();return}
    if(btn.id!=='ledger-export'||!ledger.rows.length)return;
    const scope=ledgerReadyScope();const {bundle}=await ledgerAPI({action:'session_export',ids:ledger.rows.map(s=>s.id),...scope.fields});
    if(ledgerScope().key!==scope.key)throw Error('Project selection changed.');
    const url=URL.createObjectURL(new Blob([JSON.stringify(bundle,null,2)],{type:'application/json'}));
    const a=document.createElement('a');a.href=url;a.download='agent-hq-sessions.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),2000);
  }catch(err){toast(err.message)}
});
