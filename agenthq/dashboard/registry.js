/* Project configuration only. No shell, external discovery, auth or tool execution. */
(() => {
  let preferred = null, preferredGeneration = null;
  const lastRef = {skill:"",mcp:""};
  const action = async body => {
    const r = await fetch('/api/action', {method:'POST', headers:{'Content-Type':'application/json','X-AgentHQ':'1'}, body:JSON.stringify(body)});
    const data = await r.json();
    if (!r.ok || data.error) throw Error(data.error || 'Local registry unavailable');
    return data;
  };
  const focusPicker=(select,open=false)=>{
    if(!select)return;
    const trigger=select.nextElementSibling;
    if(trigger?.classList.contains('hq-picker-trigger')){
      trigger.focus({preventScroll:true});if(open)trigger.click();return;
    }
    select.focus({preventScroll:true});
    if(open&&typeof select.showPicker==='function')try{select.showPicker()}catch(_){}
  };
  class ProjectRegistry extends HTMLElement {
    connectedCallback() {
      this.kind=this.getAttribute('kind'); this.ref=lastRef[this.kind]; this.pending=false; this.sequence=0;
      const projects=Array.isArray(S?.projects)?S.projects:[];
      const title=this.kind==='skill'?'Project skill pins':'MCP connections';
      this.innerHTML = '<section class="sys-sheet sys-registry-control"><div class="sys-registry-header"><div><h2>'+esc(title)+'</h2></div><label class="sys-filter-label sys-registry-project"><span>Project</span><select data-r-project data-hq-picker data-hq-projects><option value="">Select a project</option>'+projects.map(p=>'<option value="'+esc(p.id)+'">'+esc(p.name)+'</option>').join('')+'</select></label></div><div class="sys-registry-body"><div data-r-detail aria-live="polite"></div></div></section>';
      this.projects=projects;
      const select=this.querySelector('[data-r-project]');
      const context=typeof pickerPrefs==='function'?pickerPrefs():{};
      const generation=typeof pickerSelection==='number'?pickerSelection:null;if(preferredGeneration!==generation){preferred=null;preferredGeneration=generation}
      const selectedSlug=context.lost?'':context.active||'';
      if(context.lost){
        preferred=null;select.value='';select.disabled=this.kind!=='skill';
        if(this.kind!=='skill'){this.empty('The active project changed.','Choose a current repository.');return;}
      }
      const validToken=t=>typeof t==='string'&&/^[a-f0-9]{32}$/.test(t);
      const active=projects.find(p=>p.slug===selectedSlug&&validToken(p.scope_token)&&p.scope_token===context.activeToken);
      const remembered=preferred&&projects.find(p=>String(p.id)===preferred.id&&validToken(p.scope_token)&&p.scope_token===preferred.token);
      select.value=String(selectedSlug?(active?.id||''):(remembered?.id||''));
      if(preferred&&!remembered)preferred=null;
      if(selectedSlug){select.disabled=true;select.setAttribute('aria-label','Active project');}
      if(selectedSlug&&!active){this.empty('Project unavailable','Choose another repository.');return;}
      this.selectionToken=active?.scope_token||remembered?.scope_token||null;
      select.onchange=()=>{
        const project=projects.find(p=>String(p.id)===select.value&&validToken(p.scope_token));
        preferred=project?{id:String(project.id),token:project.scope_token}:null;
        this.selectionToken=preferred?.token||null;
        this.load();
      };
      this.load();
    }
    stateBadge(item) {
      const state=item.status;
      return sysTag(state==='enabled'?'good':state==='stale'?'warn':'neutral',
        state==='enabled'?'Enabled in project':state==='disabled'?'Pinned · disabled':state==='stale'?'Needs review':'Available');
    }
    empty(title,description) {
      const slot=this.querySelector('[data-r-detail]');
      const hasProjects=this.projects.length>0;
      slot.innerHTML='<div class="sys-registry-empty"><span class="sys-icon-bg">'+sysI(this.kind==='mcp'?'squares-four':'books',20)+'</span><div><h3>'+esc(title)+'</h3>'+(description?'<p>'+esc(description)+'</p>':'')+'</div><button type="button" class="btn primary" data-r-open-project>'+esc(hasProjects?'Choose project':'Import repository')+'</button></div>';
      slot.querySelector('[data-r-open-project]').onclick=()=>{
        const select=this.querySelector('[data-r-project]');
        if(hasProjects&&!select.disabled){focusPicker(select,true)}
        else if(typeof openProjectImport==='function')openProjectImport();else navigate('Projects');
      };
      this.syncSkills([]);
    }
    syncSkills(items) {
      if(this.kind!=='skill'||!this.isConnected)return;
      const map=new Map(items.map(item=>[item.name,item]));
      document.querySelectorAll('[data-system-skill]').forEach(button=>{
        const state=button.querySelector('[data-skill-state]');
        if(!state)return;
        const item=map.get(button.dataset.systemSkill);
        state.textContent=item?({enabled:'Enabled here',disabled:'Pinned',stale:'Needs review','not pinned':'Available'}[item.status]||'Not verified'):'Bundled';
        state.className='sys-skill-state '+(item?.status==='enabled'?'enabled':item?.status==='stale'?'needs-review':'');
      });
      const summary=document.querySelector('[data-skill-summary]');
      if(summary)summary.textContent=items.length?(this.querySelector('[data-r-project]').selectedOptions[0]?.textContent||'Selected project')+' · '+items.filter(i=>i.status==='enabled').length+' enabled · '+items.length+' definitions':'Choose a project to see its pins';
    }
    async load() {
      const pid=Number(this.querySelector('[data-r-project]').value), token=this.selectionToken;
      const slot=this.querySelector('[data-r-detail]'), seq=++this.sequence; this.pending=false;
      if (!pid||!token) {this.empty(this.kind==='mcp'?'No project selected':'Select a project to configure',this.projects.length?'':'Import a repository first.');return;}
      slot.innerHTML='<p class="sys-registry-loading" role="status">Reading project configuration…</p>';
      try {
        const data=await action({action:'registry_inspect',project_id:pid,project_token:token});
        if (!this.isConnected || seq!==this.sequence)return;
        if(data.project_id!==pid||data.project_token!==token)throw Error("Project identity changed; select the current project.");
        this.items=data.entries.filter(e=>e.kind===this.kind);
        this.project=pid; this.projectToken=token; this.syncSkills(this.items); this.show();
      } catch(e) {if(this.isConnected&&seq===this.sequence){this.syncSkills([]);slot.innerHTML='<div class="sys-registry-error" role="alert"><p>'+esc(e.message)+'</p><button type="button" class="btn" data-r-retry>Retry</button></div>';slot.querySelector('[data-r-retry]').onclick=()=>this.load();}}
    }
    show() {
      const slot=this.querySelector('[data-r-detail]');
      let i=this.items.find(x=>x.ref===this.ref)||this.items[0];
      if (!i) {slot.textContent='No reviewed entries.';return;}
      this.ref=i.ref; lastRef[this.kind]=i.ref;
      const ops= i.status==='not pinned'?['pin']:i.status==='stale'?['pin','uninstall']:i.status==='enabled'?['disable','uninstall']:['enable','uninstall'];
      const labels={pin:'Pin version',enable:'Enable',disable:'Disable',uninstall:'Remove pin'};
      const keyValue=(label,value)=>'<div><dt>'+esc(label)+'</dt><dd>'+esc(value)+'</dd></div>';
      const labelName=x=>x.kind==='mcp'?(x.name==='agent-hq'?'Agent HQ · stdio':x.name==='loopback-http'?'Local HTTP server':x.name):x.name.replace(/-/g,' ');
      const detail=keyValue('Version / license','v'+i.version+' · '+i.license+(i.kind==='mcp'?' (profile)':''))+
        keyValue('Requested scope',i.scopes.join(', '))+
        (i.kind==='mcp'?keyValue('Transport',i.transport)+keyValue('Last handshake',i.listed_at?i.listed_at+' · recorded':'Not observed')+
          keyValue('Advertised tools',i.listed_at?(i.observed_tools.length+' recorded'):'Not observed')+
          keyValue('Tool execution','Not performed here'):'');
      const enabled=this.items.filter(x=>x.status==='enabled').length;
      const pinned=this.items.filter(x=>x.status==='disabled'||x.status==='stale').length;
      const observed=this.items.filter(x=>x.listed_at).length;
      const stats='<div class="sys-registry-stats"><span><strong>'+enabled+'</strong> enabled</span><span><strong>'+pinned+'</strong> other pins</span><span><strong>'+this.items.filter(x=>x.status==='not pinned').length+'</strong> available</span>'+(i.kind==='mcp'?'<span><strong>'+observed+'</strong> observed listings</span>':'')+'</div>';
      const itemRow=x=>'<button type="button" class="sys-registry-row '+(x.ref===i.ref?'on':'')+'" data-r-select="'+esc(x.ref)+'" aria-pressed="'+(x.ref===i.ref)+'"><span class="sys-registry-row-icon">'+sysI(x.kind==='mcp'?'squares-four':'books',18)+'</span><span><strong>'+esc(labelName(x))+'</strong><small>'+esc(x.transport||'Bundled workflow')+'</small></span>'+this.stateBadge(x)+'</button>';
      const groups=i.kind==='mcp'?'<div class="sys-registry-list">'+this.items.map(itemRow).join('')+'</div>':'';
      const picker='<label class="sys-filter-label sys-registry-item-picker"><span>'+ (this.kind==='skill'?'Workflow':'Profile')+'</span><select data-r-item data-hq-picker data-hq-search>'+this.items.map(x=>'<option value="'+esc(x.ref)+'" '+(x.ref===i.ref?'selected':'')+'>'+esc(labelName(x))+'</option>').join('')+'</select></label>';
      const endpoint=i.endpoint?'<div class="sys-registry-endpoint"><span>Endpoint</span><code>'+esc(i.endpoint)+'</code></div>':'';
      const address=i.kind==='mcp'&&i.transport==='http'&&ops.includes('pin')?'<label class="sys-registry-address"><span>Loopback endpoint</span><input data-r-address type="text" placeholder="http://127.0.0.1:PORT/mcp" maxlength="40"><small>IPv4 loopback · port ≥ 1024.</small></label>':'';
      const listing=i.kind==='mcp'&&i.listed_at&&i.observed_tools.length?'<details class="sys-registry-tools"><summary>Observed tool names · '+i.observed_tools.length+'</summary><div>'+i.observed_tools.map(t=>'<code>'+esc(t)+'</code>').join('')+'</div></details>':'';
      const probe=i.kind==='mcp'&&i.status==='enabled'?'<details class="sys-registry-probe"><summary>Check connection in terminal</summary>'+sysCode('bin/agent-hq -p '+this.project+' registry probe '+i.ref+' --project-token '+this.projectToken+' --approve-listing','Metadata-only listing')+'<p>Terminal only. Handshake and tools/list; no tool execution.</p></details>':'';
      const html=stats+'<div class="sys-registry-layout '+(i.kind==='skill'?'skill':'')+'">'+groups+'<article class="sys-registry-detail">'+picker+
        '<div class="sys-registry-detail-head"><h3>'+esc(labelName(i))+'</h3>'+this.stateBadge(i)+'</div><dl class="sys-registry-facts">'+detail+'</dl>'+endpoint+address+listing+
        '<details class="sys-registry-fingerprint"><summary>Review fingerprint</summary><code class="sys-registry-digest">'+esc(i.sha256)+'</code></details>'+
        '<div class="sys-registry-actions">'+ops.map((op,n)=>'<button type="button" class="btn '+(n===0?'primary':'')+'" data-r-op="'+op+'">'+labels[op]+'</button>').join('')+'</div><div data-r-review></div>'+probe+'</article></div>';
      slot.innerHTML=html;
      this.querySelector('[data-r-item]').onchange=e=>{this.ref=e.target.value;this.show();requestAnimationFrame(()=>{if(this.isConnected)focusPicker(this.querySelector("[data-r-item]"));});};
      this.querySelectorAll('[data-r-select]').forEach(button=>button.onclick=()=>{
        this.ref=button.dataset.rSelect;this.show();
        [...this.querySelectorAll('[data-r-select]')].find(row=>row.dataset.rSelect===this.ref)?.focus({preventScroll:true});
      });
      this.querySelectorAll('[data-r-op]').forEach(b=>b.onclick=()=>{
        if(this.pending)return;
        const op=b.dataset.rOp, address=this.querySelector('[data-r-address]')?.value.trim()||'';
        const ref=i.ref, pid=this.project, token=this.projectToken, target=this.querySelector('[data-r-project]').selectedOptions[0].textContent;
        const review=this.querySelector('[data-r-review]');
        review.innerHTML='<p><strong>Review change</strong> · '+esc(labels[op])+' '+esc(ref)+' v'+esc(i.version)+' in '+esc(target)+(address?' at '+esc(address):'')+'. This project only; no host files changed.</p><button class="btn primary" type="button" data-r-confirm>Confirm change</button> <button class="btn" type="button" data-r-cancel>Cancel</button>';
        review.querySelector('[data-r-confirm]').focus({preventScroll:true});
        review.querySelector('[data-r-cancel]').onclick=()=>{review.replaceChildren();b.focus({preventScroll:true});};
        review.querySelector('[data-r-confirm]').onclick=async()=>{
          if (this.pending || pid!==this.project || ref!==this.ref || token!==this.projectToken)return;
          this.pending=true;
          review.querySelector('[data-r-confirm]').disabled=true;
          try {await action({action:'registry_change',project_id:pid,project_token:token,ref,operation:op,version:i.version,sha256:i.sha256,endpoint:address,expected_revision:i.revision});if(this.isConnected){await this.load();requestAnimationFrame(()=>{if(this.isConnected)focusPicker(this.querySelector("[data-r-item]"));});}}
          catch(e){if(this.isConnected){review.innerHTML='<p role="alert">'+esc(e.message)+' Refresh before retrying.</p><button type="button" class="btn" data-r-retry>Refresh profile</button>';review.querySelector('[data-r-retry]').onclick=()=>this.load();this.pending=false;}}
        };
      });
    }
  }
  customElements.define('hq-project-registry',ProjectRegistry);
})();
