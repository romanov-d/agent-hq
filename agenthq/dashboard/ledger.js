/* Local metadata ledger: all search and archive filters run before pagination. */
const ledger={query:'',archived:false,page:0,rows:[],sequence:0,project:'',provider:''};
async function ledgerAPI(data) {
  const r=await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json','X-AgentHQ':'1'},body:JSON.stringify(data)});
  if(!r.ok){const j=await r.json();throw Error(j.error||'Session request failed')}
  return r.json();
}
function sessionWorkbench(){
  const providers=[...new Set((S.sessions||[]).map(s=>s.provider).filter(Boolean))].sort();
  if(ledger.provider&&!providers.includes(ledger.provider))providers.push(ledger.provider);
  const projects=(S.projects||[]).map(p=>[p.id,p.name]);
  queueMicrotask(refreshLedger);
  return `<section class="sys-page sys-agents">${sysHead('Workspace / Activity','Agents','Search recorded sessions across projects and providers. An open record is not a running worker.',sysNav('Inspect missions','Missions'))}
  <section class="sys-sheet"><div class="sys-sheet-head"><div><h2>Session ledger</h2><p>Grouped by workstream. Import and export include metadata only, never prompts, credentials or local paths.</p></div></div>
  <div class="ledger-controls">
  <label>Search<input type="search" id="ledger-query" maxlength="100" placeholder="Workstream, project, date, provider…" value="${esc(ledger.query)}"></label>
  <label>Project<select id="ledger-project">${[['','All projects'],...projects].map(([v,n])=>wsOption(v,n,ledger.project)).join('')}</select></label>
  <label>Provider<select id="ledger-provider">${[['','All providers'],...providers.map(s=>[s,s])].map(([v,n])=>wsOption(v,n,ledger.provider)).join('')}</select></label>
  <label>Collection<select id="ledger-archive">${[['0','Current'],['1','Archived']].map(([v,n])=>wsOption(v,n,ledger.archived?'1':'0')).join('')}</select></label>
  </div><div class="ledger-actions"><button class="btn" type="button" id="ledger-export" disabled>Export this page</button>
  <label class="btn">Import metadata<input class="ws-sr" id="ledger-file" type="file" accept=".json,application/json"></label></div>
  <div id="ledger-results" role="region" aria-label="Session results"><p>Reading session records…</p></div></section></section>`;
}
async function refreshLedger() {
  const root=document.getElementById('ledger-results');if(!root)return;
  const sequence=++ledger.sequence;
  const exp=document.getElementById('ledger-export');exp.disabled=true;
  try {
    const data=await ledgerAPI({action:'session_list',query:ledger.query,page:ledger.page,archived:ledger.archived,project:ledger.project,provider:ledger.provider});
    if(sequence!==ledger.sequence||!root.isConnected)return;
    ledger.rows=data.sessions;ledger.page=data.page;exp.disabled=!ledger.rows.length;
    const provider=document.getElementById('ledger-provider');
    provider.innerHTML=[['','All providers'],...data.providers.map(v=>[v,v])].map(([v,n])=>wsOption(v,n,ledger.provider)).join('');
    const groups=new Map();
    for(const s of ledger.rows){const key=s.workstream||'';if(!groups.has(key))groups.set(key,[]);groups.get(key).push(s)}
    const row=s=>`<div class="ledger-row"><span><strong>${esc(s.project||'Unassigned project')}</strong><small>${esc(s.provider)} · ${s.imported?'Imported history':s.ended_at?'Closed record':'Open record'}</small></span><span>${esc(s.started_at||'No start recorded')}<small>${esc(sysDuration(s))}</small></span><label>Workstream<input data-ledger-group="${mid(s.id)}" maxlength="64" value="${esc(s.workstream)}" placeholder="Set a workstream"></label><button class="btn sm" data-ledger-archive="${mid(s.id)}">${s.archived?'Restore':'Archive'}</button></div>`;
    root.innerHTML=`<div class="ledger-summary" role="status">${data.total} matching record${data.total===1?'':'s'}</div>`+
      ([...groups].map(([k,v])=>`<section class="ledger-group"><h3>${esc(k||'No workstream')}</h3>${v.map(row).join('')}</section>`).join('')||sysEmpty('No matching sessions',ledger.archived?'Archived history appears here.':'Try another filter or import a metadata file.','robot'))+
      (data.total>data.limit?`<div class="ledger-actions"><button class="btn" data-ledger-page="-1" ${!data.page?'disabled':''}>Previous</button><span>Page ${data.page+1} of ${Math.ceil(data.total/data.limit)}</span><button class="btn" data-ledger-page="1" ${(data.page+1)*data.limit>=data.total?'disabled':''}>Next</button></div>`:'');
  }catch(err){if(sequence===ledger.sequence&&root.isConnected){ledger.rows=[];root.innerHTML='<p role="alert">'+esc(err.message)+'</p><button class="btn" id="ledger-retry">Try again</button>'}}
}
let ledgerQueryTimer;
document.addEventListener('input',e=>{
  if(e.target.id!=='ledger-query')return;
  ledger.query=e.target.value;ledger.page=0;ledger.sequence++;
  document.getElementById('ledger-export').disabled=true;
  clearTimeout(ledgerQueryTimer);ledgerQueryTimer=setTimeout(refreshLedger,120);
});
document.addEventListener('change',async e=>{
  const el=e.target;
  try{
    if(['ledger-project','ledger-provider','ledger-archive'].includes(el.id)){
      if(el.id==='ledger-project')ledger.project=el.value;
      if(el.id==='ledger-provider')ledger.provider=el.value;
      if(el.id==='ledger-archive')ledger.archived=el.value==='1';ledger.page=0;
    }else if(el.hasAttribute('data-ledger-group')){
      await ledgerAPI({action:'session_edit',id:+el.dataset.ledgerGroup,workstream:el.value});
    }else if(el.id==='ledger-file'){
      const f=el.files?.[0];if(!f)return;
      if(f.size>800000)throw Error('Choose a metadata file under 800 KB');
      const bundle=JSON.parse(await f.text());
      const result=await ledgerAPI({action:'session_import',bundle});el.value='';
      toast('Imported '+result.added+'; '+result.skipped+' already present.');await load();return;
    }else return;
    await refreshLedger();
  }catch(err){toast(err.message);if(el.id==='ledger-file')el.value='';else await refreshLedger()}
});
document.addEventListener('click',async e=>{
  const btn=e.target.closest('button');if(!btn)return;
  try{
    if(btn.id==='ledger-retry'){await refreshLedger();return}
    if(btn.hasAttribute('data-ledger-page')){ledger.page+=Number(btn.dataset.ledgerPage);await refreshLedger();return}
    if(btn.hasAttribute('data-ledger-archive')){await ledgerAPI({action:'session_edit',id:+btn.dataset.ledgerArchive,archived:!ledger.archived});await refreshLedger();return}
    if(btn.id!=='ledger-export'||!ledger.rows.length)return;
    const {bundle}=await ledgerAPI({action:'session_export',ids:ledger.rows.map(s=>s.id)});
    const url=URL.createObjectURL(new Blob([JSON.stringify(bundle,null,2)],{type:'application/json'}));
    const a=document.createElement('a');a.href=url;a.download='agent-hq-sessions.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),2000);
  }catch(err){toast(err.message)}
});
