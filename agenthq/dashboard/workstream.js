/* Scoped local workstream. No background source scanning, shell, proxy or preview fetch. */
(() => {
  const tabs=[['context','Context'],['handoffs','Handoffs'],['memory','Memory'],['desk','Run desk']];
  let preferred=null, activeTab='context', preferredGeneration=-1;
  const selectedPacketByScope=new Map(), filters=new Map();
  const option=(id,label,token='')=>`<option value="${esc(id)}" data-scope-token="${esc(token)}" data-project-token="${esc(token)}">${esc(label)}</option>`;
  const btn=(label,kind='')=>`<button type="submit" class="btn ${kind}">${esc(label)}</button>`;
  const empty=(title,body)=>`<div class="hqws-empty"><strong>${esc(title)}</strong>${body?`<span>${esc(body)}</span>`:''}</div>`;
  const date=t=>Number.isFinite(t)?new Date(t*1000).toLocaleString(): 'Not recorded';
  const id=v=>Number.isSafeInteger(v)&&v>0?v:0;
  class HQWorkstream extends HTMLElement {
    connectedCallback(){
      this.seq=0;this.review=null;this.search=null;this.project=null;this.data=null;
      const pref=typeof pickerPrefs==='function'?pickerPrefs():{}, projects=(S.projects||[]).filter(p=>p.status!=='archive'||p.scope_token===pref.activeToken);
      const generation=typeof pickerSelection==='number'?pickerSelection:0;
      if(preferredGeneration!==generation){preferredGeneration=generation;preferred=null;}
      const current=projects.find(p=>p.scope_token===pref.activeToken&&p.slug===pref.active);
      const remembered=preferred&&projects.find(p=>p.id===preferred.id&&p.scope_token===preferred.token);
      this.project=pref.lost?null:current||(!pref.active?remembered:null)||null;
      this.innerHTML=`<section class="workspace hqws"><div class="top"><div><h1>Workstream</h1></div></div>
        <div class="hqws-select"><label for="hqws-project">Project scope</label><select id="hqws-project" data-hq-picker data-hq-projects data-hq-label="Project scope" ${pref.lost||pref.activeToken?'disabled':''}>${option('','Choose a project')}${projects.map(p=>option(p.id,p.name,p.scope_token)).join('')}</select>
        ${pref.lost?'<span>Registration changed. Choose a project.</span>':''}</div>
        <div class="tabs2 hqws-tabs" aria-label="Workstream sections">${tabs.map(([v,n])=>`<button type="button" class="${activeTab===v?'on':''}" data-hqws-tab="${v}" aria-pressed="${activeTab===v}">${esc(n)}</button>`).join('')}</div>
        <div class="hqws-panel" data-hqws-main aria-live="polite"></div><p data-hqws-error role="alert" class="hqws-error"></p></section>`;
      this.querySelector('#hqws-project').value=this.project?String(this.project.id):'';
      this.querySelector('#hqws-project').onchange=e=>{
        const el=e.target.selectedOptions[0];
        const found=projects.find(p=>p.id===+el.value&&p.scope_token===el.dataset.scopeToken);
        this.project=found||null;preferred=found?{id:found.id,token:found.scope_token}:null;
        this.review=null;this.search=null;this.reload();
      };
      this.addEventListener('click',this.clicked);
      this.addEventListener('submit',this.submitted);
      this.reload();
    }
    get panel(){return this.querySelector('[data-hqws-main]')}
    async api(action,fields={}){
      if(!this.project)throw Error('Choose a project first.');
      const current=this.project;
      const response=await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json','X-AgentHQ':'1'},
        body:JSON.stringify({action:'workspace_'+action,project_id:current.id,project_token:current.scope_token,...fields})});
      const data=await response.json();
      if(this.project!==current||!this.isConnected)throw Error('Project selection changed.');
      if(!response.ok||data.error){if(response.status===409){this.project=null;preferred=null;this.querySelector('#hqws-project').value='';this.panel.innerHTML=empty('Project registration changed','Select the current registration.');}
        throw Error(data.error||'Workspace unavailable.')}
      return data;
    }
    error(message=''){if(this.isConnected)this.querySelector('[data-hqws-error]').textContent=message;}
    async reload(keep=false){
      const seq=++this.seq;this.error();
      if(!this.project){this.panel.innerHTML=empty('No project selected','');return;}
      this.panel.innerHTML='<p class="muted">Reading recorded project state…</p>';
      try{
        const key={context:'context_list',handoffs:'handoffs',memory:'memory_graph',desk:'run_desk'}[activeTab];
        const data=await this.api(key);
        if(seq!==this.seq||!this.isConnected)return;
        this.data=data;
        if(activeTab==='context'){
          const selected=selectedPacketByScope.get(this.project.scope_token);
          if(selected&&!this.review&&(data.packets||[]).some(p=>p.id===selected)){
            this.review=(await this.api('context_review',{packet_id:selected})).packet;
          }
          if(seq===this.seq&&this.isConnected)this.renderContext();
        }
        else if(activeTab==='handoffs')this.renderMessages();
        else if(activeTab==='memory'){this.packetOptions=(await this.api('context_list')).packets.filter(p=>p.approved_at);if(seq===this.seq&&this.isConnected)this.renderMemory();}
        else this.renderDesk();
      }catch(err){if(seq===this.seq&&this.isConnected){this.panel.innerHTML=empty('Workspace state unavailable','Reselect the project or retry.');this.error(err.message);}}
    }
    async clicked(e){
      const tab=e.target.closest('[data-hqws-tab]');
      if(tab){activeTab=tab.dataset.hqwsTab;this.querySelectorAll('[data-hqws-tab]').forEach(x=>{x.classList.toggle('on',x===tab);x.setAttribute('aria-pressed',String(x===tab))});this.review=null;this.search=null;this.reload();return;}
      const filter=e.target.closest('[data-hqws-filter]');
      if(filter&&this.project&&this.data){
        filters.set(this.project.scope_token+':'+activeTab,filter.dataset.hqwsFilter);
        if(activeTab==='context')this.renderContext();
        else if(activeTab==='handoffs')this.renderMessages();
        this.querySelector('[data-hqws-filter="'+filter.dataset.hqwsFilter+'"]')?.focus({preventScroll:true});
        return;
      }
      const action=e.target.closest('[data-hqws-action]');if(!action||!this.project)return;
      action.disabled=true;this.error();
      try{
        const n=id(+action.dataset.packet);
        switch(action.dataset.hqwsAction){
          case 'review':
            this.review=(await this.api('context_review',{packet_id:n})).packet;
            selectedPacketByScope.set(this.project.scope_token,n);this.renderContext();this.focusReview();break;
          case 'review-close':
            selectedPacketByScope.delete(this.project.scope_token);this.review=null;this.renderContext();
            this.querySelector('[data-hqws-action="review"][data-packet="'+n+'"]')?.focus({preventScroll:true});break;
          case 'approve':
            if(!this.review||this.review.id!==n)throw Error('Review the exact packet first.');
            await this.api('context_approve',{packet_id:n,digest:this.review.packet_digest});
            selectedPacketByScope.delete(this.project.scope_token);this.review=null;
            toast('Context packet approved');await this.reload();break;
          case 'preview-remove':await this.api('preview_remove');await this.reload();break;
          case 'refresh': await this.reload();break;
        }
      }catch(err){this.error(err.message);}
      finally{action.disabled=false;}
    }
    async submitted(e){
      const form=e.target.closest('form[data-hqws-form]');if(!form)return;
      e.preventDefault();this.error();
      const f=Object.fromEntries(new FormData(form)), submit=form.querySelector('button[type="submit"]');submit.disabled=true;
      try{
        switch(form.dataset.hqwsForm){
          case 'context': {
            const files=f.files.split('\n').filter(line=>line.trim()).map(line=>{
              const i=line.indexOf(':');if(i<1)throw Error('Each line must be role:relative/path.');
              return {role:line.slice(0,i).trim(),path:line.slice(i+1).trim()};
            });
            const prepared=await this.api('context_prepare',{commit:f.commit.trim(),budget:+f.budget,files});
            this.review=(await this.api('context_review',{packet_id:prepared.packet.id})).packet;
            selectedPacketByScope.set(this.project.scope_token,this.review.id);
            await this.reload();this.focusReview();break;}
          case 'bind':
            await this.api('context_bind',{packet_id:+f.packet,task_id:+f.task});
            toast('Packet pinned to task');await this.reload();break;
          case 'node': {
            const a={kind:f.kind,title:f.title,body:f.body};
            if(f.kind==='artifact'){a.commit=f.commit.trim();a.file=f.path.trim();}
            await this.api('memory_add',a);this.search=null;toast('Knowledge recorded');await this.reload();break;}
          case 'link':
            await this.api('memory_link',{from_id:+f.from,to_id:+f.to,relation:f.relation});toast('Recorded relation saved');await this.reload();break;
          case 'search':
            this.search=await this.api('memory_search',{query:f.query,...(f.packet?{packet_id:+f.packet}:{})});
            this.querySelector('[data-hqws-search-results]').innerHTML=this.searchHtml();break;
          case 'preview':
            await this.api('preview_register',{url:f.url,label:f.label,approved:f.approved==='on'});
            toast('Local preview registered; availability is unverified');await this.reload();break;
        }
      }catch(err){this.error(err.message);}
      finally{submit.disabled=false;}
    }
    currentFilter(){return this.project?filters.get(this.project.scope_token+':'+activeTab)||'all':'all'}
    filterBar(groups){
      return '<div class="hqws-filters" role="group" aria-label="Filter visible records">'+groups.map(([key,label,rows])=>'<button type="button" class="hqws-filter" data-hqws-filter="'+key+'" aria-pressed="'+(this.currentFilter()===key)+'">'+esc(label)+' <span>'+rows.length+'</span></button>').join('')+'</div>';
    }
    focusReview(){
      const review=this.querySelector('.hqws-review');
      if(!review)return;
      review.tabIndex=-1;review.focus({preventScroll:true});
      if(matchMedia('(max-width:920px)').matches)review.scrollIntoView({block:'start'});
    }
    renderContext(){
      const packets=this.data.packets||[], tasks=this.data.tasks||[], binds=this.data.bindings||[];
      const reviewed=this.review;
      const next=reviewed?`<section class="hqws-sheet hqws-review"><div class="hqws-heading"><h2>Review exact packet #${id(reviewed.id)}</h2><button class="btn sm" data-hqws-action="review-close" data-packet="${id(reviewed.id)}">Close review</button></div><p>Review all content before approving. Possible credentials were excluded.</p><code class="hqws-sha">${esc(reviewed.packet_digest)}</code>
        ${reviewed.review_content.map(f=>`<details class="hqws-detail"><summary>${esc(f.path)} · ${esc(f.role)} · ${f.bytes} bytes</summary><pre>${esc(f.text)}</pre></details>`).join('')}
        ${reviewed.approved_at?'<p>Exact packet already approved.</p>':`<button class="btn primary" data-hqws-action="approve" data-packet="${id(reviewed.id)}">Approve this exact digest</button>`}</section>`:'';
      const approved=packets.filter(p=>p.approved_at), available=tasks.filter(t=>t.status==='queued'&&t.attempt_count===0&&!binds.some(b=>b.task_id===t.id));
      const groups=[['all','All',packets],['pending','Awaiting review',packets.filter(p=>!p.approved_at)],['approved','Approved',approved]];
      const visible=groups.find(g=>g[0]===this.currentFilter())?.[2]||packets;
      this.panel.classList.toggle('has-review',Boolean(reviewed));
      this.panel.innerHTML=`<section class="hqws-sheet hqws-list"><div class="hqws-heading"><h2>Context packets</h2><span class="small muted">${packets.length} recorded</span></div><p>Committed files only · frozen before first attempt.</p>
        <details ${packets.length||reviewed?'':'open'} class="hqws-detail"><summary>Prepare a context packet</summary><form class="hqws-form" data-hqws-form="context">
        <label>Full Git commit SHA<input name="commit" maxlength="64" required placeholder="Exact 40 or 64 character commit"></label>
        <label>Context byte budget<input name="budget" type="number" min="1024" max="65536" value="32768" required></label>
        <label>Explicit files, one role:path per line<textarea name="files" required rows="4" placeholder="instructions:AGENTS.md&#10;spec:docs/spec.md&#10;allowed:src/example.py"></textarea></label>
        ${btn('Prepare and inspect','primary')}</form></details>
        ${this.filterBar(groups)}${visible.length?visible.map(p=>`<div class="hqws-row ${reviewed?.id===p.id?'selected':''}"><div><strong>Packet #${id(p.id)} · ${p.approved_at?'Approved':'Awaiting review'}</strong><small>${p.files.length} explicit files · budget ${p.budget} bytes · ${esc(p.commit_sha.slice(0,12))}</small><small>${binds.filter(b=>b.packet_id===p.id).map(b=>'Task #'+id(b.task_id)).join(', ')||'Not bound'}</small></div><button class="btn sm" data-hqws-action="review" data-packet="${id(p.id)}">Review files</button></div>`).join(''):packets.length?empty('No matching packets','Change the current filter.'):empty('No packets yet','')}
        ${approved.length&&available.length?`<details class="hqws-detail"><summary>Bind an approved packet to a queued task</summary><form class="hqws-form" data-hqws-form="bind"><label>Packet<select data-hq-picker name="packet" required>${approved.map(p=>option(p.id,'Packet #'+p.id+' · '+p.commit_sha.slice(0,12))).join('')}</select></label><label>Mission task<select data-hq-picker name="task" required>${available.map(t=>option(t.id,'#'+t.id+' '+t.title)).join('')}</select></label>${btn('Pin context','primary')}</form></details>`:''}</section>${next}`;
    }
    renderMessages(){
      const rows=this.data.messages||[];
      const groups=[['all','All',rows],['pending','Awaiting receipt',rows.filter(m=>!m.acknowledged_at)],['ack','Acknowledged',rows.filter(m=>m.acknowledged_at)]];
      const visible=groups.find(g=>g[0]===this.currentFilter())?.[2]||rows;
      this.panel.classList.remove('has-review');
      this.panel.innerHTML=`<section class="hqws-sheet"><h2>Worker handoffs</h2><p>Acknowledged = receipt, not verification.</p>
      <p>${this.data.pending||0} awaiting receipt · ${this.data.total||0} recorded${this.data.limited?' · Showing first 200, pending first':''}</p>
      ${this.filterBar(groups)}${visible.length?visible.map(m=>`<details class="hqws-detail"><summary><strong>${esc(m.title)}</strong><small>${esc(m.kind)} · Task #${id(m.sender_task)} → #${id(m.recipient_task)} · ${m.acknowledged_at?'Acknowledged':'Awaiting receipt'}</small></summary><p class="hqws-copy">${esc(m.note)}</p><small>Sender attempt #${id(m.sender_attempt)} · ${esc(date(m.created_at))}${m.artifact_id?' · Artifact #'+id(m.artifact_id):''}</small></details>`).join(''):rows.length?empty('No matching handoffs','Change the current filter.'):empty('No handoffs recorded','')}
      <details class="hqws-detail"><summary>Worker operations</summary><code>workspace_handoff_send<br>workspace_handoff_read<br>workspace_handoff_ack</code><p>Current private lease token required; never displayed.</p></details></section>`;
    }
    searchHtml(){
      const r=this.search;if(!r)return '';
      return `<div class="hqws-search-result"><p>${esc(r.coverage)}${r.limited?' · Results limited.':''}</p>
      <strong>${r.nodes.length} knowledge matches · ${r.file_matches.length} file hits · ${r.files_reviewed} selected files inspected</strong>
      ${r.nodes.map(n=>`<p>#${id(n.id)} · ${esc(n.title)} (${esc(n.kind)})</p>`).join('')}
      ${r.file_matches.map(f=>`<p><code>${esc(f.path)}:${f.line}</code> · ${esc(f.commit.slice(0,12))}</p>`).join('')}</div>`;
    }
    renderMemory(){
      this.panel.classList.remove('has-review');
      const nodes=this.data.nodes||[], edges=this.data.edges||[], byId=new Map(nodes.map(n=>[n.id,n]));
      this.panel.innerHTML=`<section class="hqws-sheet"><h2>Recorded knowledge</h2><p></p>
      <details class="hqws-detail" ${nodes.length?'':'open'}><summary>New knowledge record</summary>
      <form class="hqws-form" data-hqws-form="node"><label>Kind<select data-hq-picker name="kind"><option value="decision">Decision</option><option value="wiki">Wiki</option><option value="artifact">Artifact reference</option></select></label>
      <label>Title<input name="title" maxlength="256" required></label><label>Note<textarea name="body" rows="3" maxlength="8192"></textarea></label>
      <div data-artifact-fields hidden><label>Exact commit SHA<input name="commit" maxlength="64"></label><label>Explicit tracked file<input name="path" maxlength="512"></label></div>${btn('Save knowledge','primary')}</form></details>
      <form class="hqws-form" data-hqws-form="search"><label>Search recorded knowledge<input name="query" type="search" maxlength="200" required></label>
      <label>Include approved context files<select data-hq-picker name="packet">${option('','Only recorded notes')}${(this.packetOptions||[]).map(p=>option(p.id,'Packet #'+p.id+' · '+p.commit_sha.slice(0,12))).join('')}</select></label>${btn('Search')}</form>
      <div data-hqws-search-results>${this.searchHtml()}</div>
      <h3>Knowledge records · ${this.data.total_nodes}</h3>${this.data.limited?'<p>Recent records only.</p>':''}
      ${nodes.length?nodes.map(n=>`<details class="hqws-detail"><summary><strong>#${id(n.id)} · ${esc(n.title)}</strong><small>${esc(n.kind)} · Recorded</small></summary><p class="hqws-copy">${esc(n.body)}</p>${n.file?'<code class="hqws-sha">'+esc(n.file.path)+' · '+esc(n.commit_sha)+'</code>':''}</details>`).join(''):empty('No recorded knowledge','')}
      <h3>Explicit relations</h3>${edges.length?edges.map(edge=>`<div class="hqws-edge"><span>#${id(edge.from_id)} ${esc(byId.get(edge.from_id)?.title||'')}</span><b>${esc(edge.relation.replaceAll('_',' '))}</b><span>#${id(edge.to_id)} ${esc(byId.get(edge.to_id)?.title||'')}</span></div>`).join(''):empty('No recorded connections','')}
      ${nodes.length>1?`<details class="hqws-detail"><summary>Record a relationship</summary><form class="hqws-form" data-hqws-form="link"><label>From<select data-hq-picker name="from">${nodes.map(n=>option(n.id,'#'+n.id+' '+n.title)).join('')}</select></label><label>Relation<select data-hq-picker name="relation">${['supports','supersedes','documents','depends_on','references'].map(v=>option(v,v.replaceAll('_',' '))).join('')}</select></label><label>To<select data-hq-picker name="to">${nodes.map(n=>option(n.id,'#'+n.id+' '+n.title)).join('')}</select></label>${btn('Record relation')}</form></details>`:''}</section>`;
      const kind=this.querySelector('select[name="kind"]'), fields=this.querySelector('[data-artifact-fields]');
      kind.onchange=()=>{fields.hidden=kind.value!=='artifact';fields.querySelectorAll('input').forEach(el=>{el.required=!fields.hidden;});};
    }
    renderDesk(){
      this.panel.classList.remove('has-review');
      const p=this.data.preview, events=this.data.events||[], proofs=this.data.proof||[];
      this.panel.innerHTML=`<section class="hqws-sheet"><h2>Local run desk</h2><p>Metadata only · no shell or transcript.</p>
      <div class="hqws-preview"><h3>Reviewed loopback preview</h3>${p?`<strong>${esc(p.label)}</strong><code class="hqws-sha">${esc(p.url)}</code><span>Registered · availability not checked</span><div class="hqws-actions"><a class="btn primary" href="${esc(p.url)}" target="_blank" rel="noopener noreferrer">Open preview</a><button type="button" class="btn" data-hqws-action="preview-remove">Remove</button></div>`:empty('No preview registered','Start a trusted local project separately, then register its reviewed loopback URL.')}
      <details class="hqws-detail"><summary>${p?'Replace':'Register'} preview link</summary><form class="hqws-form" data-hqws-form="preview"><label>Preview name<input name="label" maxlength="100" required></label><label>Exact local URL<input name="url" required placeholder="http://127.0.0.1:8080/" maxlength="512"></label><label class="hqws-checkbox"><input type="checkbox" name="approved" required> I reviewed and trust this local URL.</label>${btn('Register link','primary')}</form></details></div>
      <div class="hqws-actions"><h3>Recorded run events · Latest 100</h3><button class="btn sm" data-hqws-action="refresh">Refresh</button></div>
      ${events.length?events.map(e=>`<div class="hqws-row"><div><strong>${esc(e.kind.replaceAll('_',' '))}</strong><small>Task #${id(e.task_id)||'—'} · Attempt #${id(e.attempt_id)||'—'} · ${esc(date(e.created_at))}</small></div><span>${esc(e.status||('passed' in e?e.passed?'Passed':'Failed':'Recorded'))}</span></div>`).join(''):empty('No run events','')}
      <h3>Recorded proof checks · Latest 50</h3>
      ${proofs.length?proofs.map(r=>`<details class="hqws-detail"><summary>Attempt #${id(r.attempt_id)} · ${r.passed?'Passed':'Failed'} <small>${esc(r.sha.slice(0,12))} · ${esc(date(r.created_at))}</small></summary><div class="hqws-proof-links"><a class="btn sm" href="/review/${id(r.attempt_id)}#evidence" target="_blank" rel="noopener">Inspect proof</a><a class="btn sm" href="/review/${id(r.attempt_id)}#diff" target="_blank" rel="noopener">Open diff</a></div><small>Historical attempt evidence, not current verdict.</small>${r.checks.map((c,i)=>`<p>Check ${i+1} · ${c.timed_out?'Timed out':'Exit '+esc(c.exit_code??'unknown')}${c.output_truncated?' · Output limited':''}</p>`).join('')}</details>`).join(''):empty('No proof results','Run record ≠ proof.')}</section>`;
    }
  }
  customElements.define('hq-workstream',HQWorkstream);
})();
function Workstream(){return '<hq-workstream></hq-workstream>'}
