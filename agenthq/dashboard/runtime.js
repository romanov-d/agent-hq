"use strict";
/* P2 project-scoped read-only surface. Data is retrieved from the real local API. */
(() => {
 let prior=null, priorGeneration=-1;
 class RuntimeStatus extends HTMLElement {
  connectedCallback(){const projects=Array.isArray(S?.projects)?S.projects:[];const current=typeof pickerPrefs==='function'?pickerPrefs():{};
   const generation=typeof pickerSelection==='number'?pickerSelection:0;
   if(priorGeneration!==generation){priorGeneration=generation;prior=null}
   const exact=current.lost?null:projects.find(p=>p.scope_token&&p.scope_token===current.activeToken)||(!current.activeToken?projects.find(p=>prior&&p.id===prior.id&&p.scope_token===prior.token):null);
   this.innerHTML='<section class="runtime-head"><div><label for="runtime-project">Project</label><select id="runtime-project" data-hq-picker data-hq-search data-hq-label="Project"><option value="">Choose a project</option>'+projects.filter(p=>p.scope_token).map(p=>'<option value="'+esc(p.id)+'">'+esc(p.name)+'</option>').join('')+'</select></div><button class="btn" type="button" data-runtime-refresh>Refresh</button></section><div data-runtime-body aria-live="polite"></div>';
   this.sel=this.querySelector('select');this.sel.value=exact?String(exact.id):'';this.sel.disabled=!!current.activeToken||!!current.lost;this.projects=projects;this.click=0;
   this.sel.onchange=()=>this.load();this.querySelector('[data-runtime-refresh]').onclick=()=>this.load();this.load();
  }
  async load(){const p=this.projects.find(p=>String(p.id)===this.sel.value&&p.scope_token),el=this.querySelector('[data-runtime-body]'),seq=++this.click;
   if(!p){prior=null;el.textContent='Select a registered project to inspect its local operational records.';return}prior={id:p.id,token:p.scope_token};el.textContent='Reading scoped local records…';
   try{const res=await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json','X-AgentHQ':'1'},body:JSON.stringify({action:'p2_inspect',project_id:p.id,project_token:p.scope_token})});const data=await res.json();if(!res.ok||data.error||data.project_id!==p.id)throw Error('Local runtime records unavailable');if(!this.isConnected||seq!==this.click)return;this.renderData(data)}catch(e){if(this.isConnected&&seq===this.click)el.textContent='Could not read current records. Retry with Refresh.'}
  }
  renderData(d){const el=this.querySelector('[data-runtime-body]');const cells=(label,obj)=>'<section class="runtime-block"><h2>'+esc(label)+'</h2>'+(obj===null?'<p class="muted">No recorded data.</p>':'<dl>'+Object.entries(obj).map(([k,v])=>'<div><dt>'+esc(k.replace(/_/g,' '))+'</dt><dd>'+esc(v)+'</dd></div>').join('')+'</dl>')+'</section>';
   const rows=d.jobs.map(j=>'<tr><td>#'+esc(j.id)+'</td><td>Task #'+esc(j.task_id)+'</td><td><span class="runtime-state">'+esc(j.state)+'</span></td><td>'+esc(j.generation)+'</td><td>'+esc(j.checkpoint_sha?j.checkpoint_sha.slice(0,12):'—')+'</td></tr>').join('');
   el.innerHTML='<div class="runtime-grid">'+cells('Workers · enrollment, not live status',d.workers)+cells('Budget reservations',d.budget)+cells('Secret references · no values',d.secret_references)+cells('Notification subscriptions',d.notifications)+cells('Audit · recorded events, not authenticity',d.audit_recorded===null?null:{events:d.audit_recorded})+'</div><section class="runtime-block"><h2>Durable jobs</h2><p class="muted">Latest '+esc(d.job_limit)+' records. An ended dispatch is not verified proof.</p>'+(rows?'<p class="runtime-table-hint muted">Swipe or scroll to see generation and checkpoint.</p><div class="runtime-scroll" tabindex="0" role="region" aria-label="Durable jobs table, horizontally scrollable"><table><thead><tr><th>Job</th><th>Task</th><th>State</th><th>Generation</th><th>Checkpoint</th></tr></thead><tbody>'+rows+'</tbody></table></div>':'<p class="muted">No durable jobs recorded.</p>')+'</section><section class="runtime-block runtime-limit"><h2>Runtime boundaries</h2><p>Remote execution and OS isolation have not been verified. This page does not grant tools, start jobs or send notifications.</p><p class="muted">Use the reviewed local CLI for exact operations. Connected workers and actual provider spending require separate evidence.</p></section>';
  }
 }
 customElements.define('hq-p2-runtime',RuntimeStatus);
})();
function RuntimeOperations(){return '<div class="top"><div><h1>Runtime operations</h1><span class="muted small">Read-only</span></div></div><hq-p2-runtime></hq-p2-runtime>'}
