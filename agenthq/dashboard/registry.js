/* Project configuration only. No shell, external discovery, auth or tool execution. */
(() => {
  let preferred = 0;
  const lastRef = {skill:"",mcp:""};
  const action = async body => {
    const r = await fetch('/api/action', {method:'POST', headers:{'Content-Type':'application/json','X-AgentHQ':'1'}, body:JSON.stringify(body)});
    const data = await r.json();
    if (!r.ok || data.error) throw Error(data.error || 'Local registry unavailable');
    return data;
  };
  class ProjectRegistry extends HTMLElement {
    connectedCallback() {
      this.kind=this.getAttribute('kind'); this.ref=lastRef[this.kind]; this.pending=false; this.sequence=0;
      const projects=Array.isArray(S?.projects)?S.projects:[];
      this.innerHTML = '<section class="sys-sheet sys-registry-control"><div class="sys-sheet-head"><div><h2>'+ (this.kind==='skill'?'Project workflow pins':'Project MCP profiles')+'</h2><p>'+ (this.kind==='skill'?'Choose which instructions the project exports. No agent permissions or host installs change.':'Decide which profiles may be listed from the CLI. This page never connects to a server.')+'</p></div></div><div class="sys-registry-body"><label class="sys-filter-label"><span>Project</span><select data-r-project><option value="">Select a project</option>'+projects.map(p=>'<option value="'+esc(p.id)+'">'+esc(p.name)+'</option>').join('')+'</select></label><div data-r-detail aria-live="polite"></div></div></section>';
      const select=this.querySelector('[data-r-project]');
      const selectedSlug=typeof pickerPrefs==='function'?pickerPrefs()?.active:'';
      const active=projects.find(p=>p.slug===selectedSlug);
      select.value=String(selectedSlug?(active?.id||''):(preferred||''));
      if(selectedSlug){select.disabled=true;select.setAttribute('aria-label','Active project');}
      if(selectedSlug&&!active){this.querySelector('[data-r-detail]').textContent='The active project is unavailable. Select another project in the workspace picker.';return;}
      select.onchange=()=>{preferred=Number(select.value);this.load();};
      this.load();
    }
    async load() {
      const pid=Number(this.querySelector('[data-r-project]').value);
      const slot=this.querySelector('[data-r-detail]'), seq=++this.sequence; this.pending=false;
      if (!pid) {slot.textContent='Select a project to inspect its local configuration.';return;}
      slot.textContent='Reading local configuration…';
      try {
        const data=await action({action:'registry_inspect',project_id:pid});
        if (!this.isConnected || seq!==this.sequence)return;
        this.items=data.entries.filter(e=>e.kind===this.kind);
        this.project=pid; this.show();
      } catch(e) {if(seq===this.sequence)slot.textContent=e.message;}
    }
    show() {
      const slot=this.querySelector('[data-r-detail]');
      let i=this.items.find(x=>x.ref===this.ref)||this.items[0];
      if (!i) {slot.textContent='No reviewed entries.';return;}
      this.ref=i.ref; lastRef[this.kind]=i.ref;
      const ops= i.status==='not pinned'?['pin']:i.status==='stale'?['pin','uninstall']:i.status==='enabled'?['disable','uninstall']:['enable','uninstall'];
      const labels={pin:'Pin version',enable:'Enable',disable:'Disable',uninstall:'Remove pin'};
      const labelsExtra={enabled:'Enabled here',disabled:'Pinned · disabled',stale:'Changed · needs review','not pinned':'Not pinned'};
      const keyValue=(label,value)=>'<div><dt>'+esc(label)+'</dt><dd>'+esc(value)+'</dd></div>';
      const detail=keyValue('Source',i.kind==='skill'?'Bundled instructions':'Reviewed local profile')+
        keyValue('Version / license','v'+i.version+' · '+i.license+(i.kind==='mcp'?' (profile)':''))+
        keyValue('Project state',labelsExtra[i.status]||i.status)+keyValue('Requested scope',i.scopes.join(', '))+
        (i.kind==='mcp'?keyValue('Transport',i.transport)+keyValue('Last handshake',i.listed_at?i.listed_at+' · server time':'Not observed')+
          keyValue('Advertised tools',i.listed_at?(i.observed_tools.join(', ')||'None returned'):'No observed list')+
          keyValue('Tool execution','Not performed by this registry'):'');
      const html='<label class="sys-filter-label"><span>'+ (this.kind==='skill'?'Workflow':'Profile')+'</span><select data-r-item>'+this.items.map(x=>'<option value="'+esc(x.ref)+'" '+(x.ref===i.ref?'selected':'')+'>'+esc(x.name)+'</option>').join('')+'</select></label><dl class="sys-registry-facts">'+detail+'</dl><details><summary>Review fingerprint</summary><code class="sys-registry-digest">'+esc(i.sha256)+'</code></details>'
       +(i.endpoint?'<p>Endpoint: <code>'+esc(i.endpoint)+'</code></p>':'')
       +(i.kind==='mcp'&&i.transport==='http'&&ops.includes('pin')?'<label class="sys-filter-label"><span>Loopback endpoint</span><input data-r-address type="text" placeholder="http://127.0.0.1:PORT/mcp" maxlength="40"></label>':'')
       +'<div class="sys-registry-actions">'+ops.map((op,n)=>'<button type="button" class="btn '+(n===0?'primary':'')+'" data-r-op="'+op+'">'+labels[op]+'</button>').join('')+'</div><div data-r-review></div>';
      slot.innerHTML=html;
      this.querySelector('[data-r-item]').onchange=e=>{this.ref=e.target.value;this.show();this.querySelector("[data-r-item]").focus({preventScroll:true});};
      this.querySelectorAll('[data-r-op]').forEach(b=>b.onclick=()=>{
        if(this.pending)return;
        const op=b.dataset.rOp, address=this.querySelector('[data-r-address]')?.value.trim()||'';
        const ref=i.ref, pid=this.project, target=this.querySelector('[data-r-project]').selectedOptions[0].textContent;
        const review=this.querySelector('[data-r-review]');
        review.innerHTML='<p><strong>Review change</strong> · '+esc(labels[op])+' '+esc(ref)+' v'+esc(i.version)+' in '+esc(target)+(address?' at '+esc(address):'')+'. Other projects and host files are unchanged.</p><button class="btn primary" type="button" data-r-confirm>Confirm change</button> <button class="btn" type="button" data-r-cancel>Cancel</button>';
        review.querySelector('[data-r-confirm]').focus({preventScroll:true});
        review.querySelector('[data-r-cancel]').onclick=()=>{review.replaceChildren();b.focus({preventScroll:true});};
        review.querySelector('[data-r-confirm]').onclick=async()=>{
          if (this.pending || pid!==this.project || ref!==this.ref)return;
          this.pending=true;
          review.querySelector('[data-r-confirm]').disabled=true;
          try {await action({action:'registry_change',project_id:pid,ref,operation:op,version:i.version,sha256:i.sha256,endpoint:address,expected_revision:i.revision});if(this.isConnected){await this.load();this.querySelector("[data-r-item]")?.focus({preventScroll:true});}}
          catch(e){if(this.isConnected){review.textContent=e.message+' Reload the project to review the current pin.';this.pending=false;}}
        };
      });
    }
  }
  customElements.define('hq-project-registry',ProjectRegistry);
})();
