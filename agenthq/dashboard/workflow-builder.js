"use strict";
/* Local metadata-only builder. Never evaluates scripts, installs a package,
   submits a workflow for execution, or renders package/source HTML. */
(() => {
 let scopeMemory=null;
 const SCHEMA='agenthq.native-workflow/v1', KINDS=new Set(['checklist','review','handoff','project.counts','artifact.inspect','snapshot.describe','workflow.inspect']);
 const glyph={checklist:'list-checks',review:'shield-check',handoff:'arrow-right','project.counts':'gauge','artifact.inspect':'archive','snapshot.describe':'git-branch','workflow.inspect':'squares-four'};
 const clone=v=>JSON.parse(JSON.stringify(v)); const key=p=>`${p.source}:${p.id}`;
 const el=(tag,cls,text)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(text!==undefined)e.textContent=String(text);return e};
 const iconEl=name=>{const e=el('span','wb-icon');if(typeof icon==='function')e.innerHTML=icon(name,16);return e}; // fixed locally bundled Phosphor only
 const btn=(label,action,ico,cls='btn')=>{let b=el('button',cls);b.type='button';if(ico)b.append(iconEl(ico));b.append(el('span','',label));b.addEventListener('click',action);return b};
 const pill=(text,cls='')=>el('span','wb-pill '+cls,text);
 function select(label, options, value, change,id){let wrap=el('div','wb-field'),l=el('label','',label),s=el('select');s.id=id;s.setAttribute('data-hq-picker','');s.setAttribute('data-hq-label',label);l.htmlFor=id;for(const o of options){let item=el('option','',o.label);item.value=String(o.value);if(o.token)item.dataset.projectToken=o.token;s.append(item)}s.value=String(value??'');s.addEventListener('change',()=>change(s.value,s.selectedOptions[0]?.dataset.projectToken));wrap.append(l,s);return wrap}
 function input(label,value,change,id,{pattern,maxLength=120}={}){let wrap=el('div','wb-field'),l=el('label','',label),i=el('input');i.id=id;l.htmlFor=id;i.value=value??'';i.maxLength=maxLength;i.autocomplete='off';i.spellcheck=false;if(pattern)i.pattern=pattern;i.addEventListener('input',()=>change(i.value));wrap.append(l,i);return wrap}
 function topology(d){const ids=new Set(d.nodes.map(n=>n.id)), deps=new Map(d.nodes.map(n=>[n.id,new Set()]));if(ids.size!==d.nodes.length||!ids.size)return null;for(const e of d.edges){if(!ids.has(e.from)||!ids.has(e.to)||e.from===e.to||deps.get(e.to).has(e.from))return null;deps.get(e.to).add(e.from)}let done=new Set(),levels=[];while(done.size<ids.size){let row=[...ids].filter(id=>!done.has(id)&&[...deps.get(id)].every(v=>done.has(v))).sort();if(!row.length)return null;levels.push(row);row.forEach(id=>done.add(id))}return levels}
 function pinEqual(a,b){if(!a||!b)return false;const keys=['source','id','version','manifest_digest','revision','head_revision'];return keys.every(k=>a[k]===b[k])&&JSON.stringify(a.capabilities)===JSON.stringify(b.capabilities)&&JSON.stringify(a.tools)===JSON.stringify(b.tools)}
 class Builder extends HTMLElement{
  connectedCallback(){this.projects=typeof S!=='undefined'&&Array.isArray(S.projects)?S.projects.filter(p=>p.scope_token&&p.status!=='archive'):[];this.project=null;this.catalog=null;this.draft=null;this.selected=null;this.review=null;this.notice='';this.generation=0;this.editGeneration=0;this.copySequence=0;this.reviewSequence=0;this.draftRevision=0;this.draftDirty=false;this.saving=false;this.exportText=null;this.templateName='';this.kind='checklist';this.ro=new ResizeObserver(()=>this.draw());this.render();try{const p=typeof pickerPrefs==='function'?pickerPrefs():{};const held=scopeMemory&&scopeMemory.workspace===S.project_picker_scope&&scopeMemory.turn===(typeof pickerSelection==='number'?pickerSelection:0);const exact=p.lost?null:held?this.projects.find(v=>v.scope_token===scopeMemory.token):this.projects.find(v=>v.scope_token===p.activeToken);if(exact)this.chooseProject(String(exact.id),exact.scope_token)}catch(_){}}
  disconnectedCallback(){this.generation++;this.copySequence++;this.reviewSequence++;this.ro?.disconnect()}
  async request(action,payload){const res=await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json','X-AgentHQ':'1'},body:JSON.stringify({action,...payload})});const data=await res.json();if(!res.ok||data.error||data.project_id!==this.project?.id)throw Error(data?.error==='workflow_draft_conflict'?'draft-conflict':'request-failed');return data}
  chooseProject(id,token){const next=this.projects.find(p=>String(p.id)===id&&p.scope_token===token&&S.projects.some(q=>q.id===p.id&&q.scope_token===token&&q.status!=='archive'))||null;if(this.saving){this.render();return}if(this.draftDirty&&this.project?.scope_token!==next?.scope_token&&!confirm('Discard unsaved draft changes and switch project?')){this.render();return}if(this.project?.scope_token!==next?.scope_token){this.draft=null;this.selected=null;this.review=null;this.exportText=null;this.templateName='';this.catalog=null;this.draftRevision=0;this.draftDirty=false;this.saving=false;this.hasConflict=false;this.editGeneration++;this.copySequence++;this.reviewSequence++;this.reviewing=false}this.project=next;scopeMemory={token:next?.scope_token||null,workspace:S.project_picker_scope,turn:typeof pickerSelection==='number'?pickerSelection:0};this.notice='';this.refresh()}
  async refresh(reopen=false){const seq=++this.generation,p=this.project;if(!p){this.catalog=null;this.render();return}this.loading=true;this.review=null;this.exportText=null;this.reviewing=false;this.copySequence++;this.reviewSequence++;this.render();try{const result=await this.request('workflow_marketplace',{project_id:p.id,project_token:p.scope_token});if(seq!==this.generation||!this.isConnected)return;this.catalog=result;const first=this.templates()[0];if((!this.draft||reopen)&&first){const saved=result.saved_draft;this.templateName=first.name;this.draftRevision=saved?.revision||0;this.draftDirty=false;this.draft=clone(saved?.workflow||first);this.selected=topology(this.draft)?.[0]?.[0]||this.draft.nodes[0]?.id;this.editGeneration++}this.notice=this.draft&&this.invalidPins().length?'A linked package changed. Remove it or attach its current revision.':''}catch(_){if(seq===this.generation){this.catalog=null;this.notice='Could not read the current local catalogue. Retry with Refresh.'}}finally{if(seq===this.generation){this.loading=false;this.render()}}}
  templates(){return Array.isArray(this.catalog?.native_templates)?this.catalog.native_templates:[]}
  ops(){let result={};for(const kind of KINDS){const value=this.catalog?.operations?.[kind];if(value&&typeof value==='object')result[kind]=value}return result}
  packages(){return [...(Array.isArray(this.catalog?.extensions)?this.catalog.extensions:[]),...(Array.isArray(this.catalog?.community)?this.catalog.community:[])]}
  invalidPins(){return (this.draft?.packages||[]).filter(pin=>!this.packages().some(item=>item.eligible&&pinEqual(item.pin,pin)))}
  changed(){this.draftDirty=true;this.review=null;this.exportText=null;this.editGeneration++;this.copySequence++;this.reviewSequence++;this.reviewing=false;this.notice='';this.render()}
  fieldEdit(node){this.draftDirty=true;const badge=this.querySelector('[data-wb-draft-state]');if(badge)badge.textContent='Unsaved changes';this.review=null;this.exportText=null;this.notice='';this.editGeneration++;this.copySequence++;this.reviewSequence++;this.reviewing=false;this.querySelector('.wb-review')?.remove();this.querySelector('.wb-export')?.remove();this.querySelector('.wb-notice')?.remove();let review=this.querySelector('[data-wb-review]');if(review)review.disabled=!this.valid()||this.reviewing;if(node){let card=[...this.querySelectorAll('.wb-node')].find(e=>e.dataset.node===node.id);if(card){card.querySelector('strong').textContent=node.label;card.setAttribute('aria-label',`Select ${node.label}`)}}}
  loadTemplate(){const template=this.templates().find(v=>v.name===this.templateName);if(!template)return;this.draft=clone(template);this.selected=topology(this.draft)?.[0]?.[0]||this.draft.nodes[0]?.id;this.changed()}
  newDraft(){const op=this.ops().checklist;if(!op)return;this.draft={schema:SCHEMA,name:'untitled-workflow',nodes:[{id:'step-1',kind:'checklist',label:'New checklist',params:{},capabilities:[]}],edges:[],packages:[]};this.selected='step-1';this.changed()}
  addNode(){const op=this.ops()[this.kind];if(!op||!this.draft||this.draft.nodes.length>=24)return;let n=1;while(this.draft.nodes.some(v=>v.id===`step-${n}`))n++;const params={};for(const [k,s] of Object.entries(op.params||{}))params[k]=Array.isArray(s.enum)?s.enum[0]:'';const node={id:`step-${n}`,kind:this.kind,label:op.label,params,capabilities:clone(op.capabilities||[])};this.draft.nodes.push(node);this.selected=node.id;this.changed()}
  removeNode(id){if(this.draft.nodes.length<=1)return;this.draft.nodes=this.draft.nodes.filter(n=>n.id!==id);this.draft.edges=this.draft.edges.filter(e=>e.from!==id&&e.to!==id);this.selected=this.draft.nodes[0].id;this.changed()}
  connect(from,to){const index=this.draft.edges.findIndex(e=>e.from===from&&e.to===to);if(index>=0)this.draft.edges.splice(index,1);else{if(this.draft.edges.length>=64){this.notice='The draft has reached its connection limit.';this.render();return}this.draft.edges.push({from,to});if(!topology(this.draft)){this.draft.edges.pop();this.notice='Connection not added: a workflow cannot depend on itself through a cycle.';this.render();return}}this.changed()}
  attach(item){if(!item.eligible||!item.pin||this.draft.packages.length>=16)return;this.draft.packages=this.draft.packages.filter(p=>key(p)!==key(item.pin));this.draft.packages.push(clone(item.pin));this.changed()}
  detach(pin){this.draft.packages=this.draft.packages.filter(p=>key(p)!==key(pin));this.changed()}
  valid(){if(!this.draft||!topology(this.draft)||! /^[a-z][a-z0-9-]{0,47}$/.test(this.draft.name)||this.invalidPins().length)return false;for(const n of this.draft.nodes){const op=this.ops()[n.kind];if(!op||!n.label.trim()||/[<>]/.test(n.label)||n.label.trim()!==n.label||n.label.length>120)return false;for(const [k,s] of Object.entries(op.params||{})){const v=n.params[k];if(Array.isArray(s.enum)&&!s.enum.includes(v))return false;if(s.format==='sha256'&&!/^[a-f0-9]{64}$/.test(v))return false;if(s.format==='git-oid'&&!/^(?:[a-f0-9]{40}|[a-f0-9]{64})$/.test(v))return false}}return true}
  planning(){
   const box=el('details','wb-panel wb-planning'), p=this.project, gen=this.generation;
   const current=()=>box.isConnected&&this.project===p&&this.generation===gen;
   box.append(el('summary','','Import, preview or schedule'));
   const actions=el('div','wb-toolbar'),body=el('div','wb-local'),message=el('p','muted');
   message.setAttribute('role','status');
   let revision=0;
   const reset=()=>{revision++;body.replaceChildren();message.textContent=''};
   const request=async(action,fields,done)=>{
    const seq=++revision;
    message.textContent='Checking this project…';
    try{
     const r=await this.request(action,{project_id:p.id,project_token:p.scope_token,...fields});
     if(current()&&revision===seq){message.textContent='';done(r)}
    }catch(error){
     if(current()&&revision===seq)message.textContent='Could not validate this request. Check the project, input and current revision.';
    }
   };
   const showSteps=(result,importing)=>{
    if(result.nodes_executed!==0||result.mode!=='topology-only')throw Error('Invalid preview');
    const list=el('ol');
    for(const step of result.steps)list.append(el('li','','Stage '+step.stage+' · '+step.node_id+' · '+step.kind));
    body.replaceChildren(el('strong','',result.workflow.name),list,el('p','muted','Preview only. No step has run.'));
    if(importing)body.append(btn('Load as unsaved draft',()=>{
     if(!current()||this.saving||(this.draftDirty&&!confirm('Replace your unsaved changes?')))return;
     this.draft=clone(result.workflow);this.selected=this.draft.nodes[0]?.id;this.changed();
    }));
   };
   actions.append(btn('Preview steps',()=>{reset();request('workflow_dry_run',{workflow:clone(this.draft)},r=>showSteps(r,false))}),
    btn('Import JSON',()=>{
     reset();
     const source=el('textarea','wb-export');source.setAttribute('aria-label','Workflow to import');
     source.placeholder='Paste a workflow copied from Agent HQ';source.addEventListener('input',()=>{revision++;message.textContent=''});
     body.append(source,btn('Check JSON',()=>request('workflow_import_json',{source:source.value},r=>showSteps(r,true))));
    }),
    btn('Schedules',()=>{reset();request('workflow_schedule_catalog',{},data=>{
     body.append(el('p','muted','Schedules use a saved project plan. Saving a schedule leaves it disabled and starts no background process.'));
     const details=el('div'),form=el('div','wb-toolbar'),review=el('div');
     for(const item of data.schedules){
      body.append(btn(item.key+' · '+(item.enabled?'Enabled':'Disabled'),()=>{
       review.replaceChildren();request('workflow_schedule_inspect',{schedule_id:item.id},r=>{
        details.textContent='UTC schedule · '+item.spec.cron+' · '+r.history.queued.length+' queued · '+r.history.missed.length+' missed intervals';
       });
      }));
     }
     body.append(details);
     if(!data.plans.length){body.append(el('p','','No eligible plan yet. Create a single-project mission plan first.'));return}
     let plan=data.plans[0],key='',cron='0 9 * * *';
     const clear=()=>{revision++;review.replaceChildren();message.textContent=''};
     const selectPlan=select('Plan',data.plans.map(v=>({label:v.label,value:v.id})),plan.id,v=>{clear();plan=data.plans.find(x=>String(x.id)===v)},'wb-plan');
     form.append(selectPlan,input('Schedule name',key,v=>{clear();key=v.trim()},'wb-schedule-name',{maxLength:48}),
      select('Time (UTC)',[{label:'Daily at 09:00',value:cron},{label:'Every hour',value:'*/60 * * * *'},{label:'Every 15 minutes',value:'*/15 * * * *'}],cron,v=>{clear();cron=v},'wb-time'),
      btn('Preview schedule',()=>{
       clear();
       if(!plan||!/^[a-z0-9][a-z0-9_-]{0,47}$/.test(key)){message.textContent='Use a short name with lowercase letters, digits, hyphens or underscores.';return}
       const manifest={schema:1,key,plan_id:plan.id,plan_digest:plan.digest,cron,start_at:Math.floor(Date.now()/1000),grace_seconds:300,max_attempts:1};
       request('workflow_schedule_review',{manifest},r=>{
        if(!r.new_schedule_disabled||r.saved||r.execution!=='none'||!r.review_digest)throw Error('Unexpected review');
        review.append(el('p','',key+' · Next scheduled time '+new Date(r.next_at*1000).toUTCString()+' · 5 minute grace period · 1 attempt'),
         btn('Save disabled schedule',()=>{
          review.replaceChildren();
          request('workflow_schedule_save',{manifest,review_digest:r.review_digest},saved=>{
           if(!saved.saved||saved.enabled||saved.execution!=='none')throw Error('Invalid save');
           message.textContent='Saved disabled. Open Schedules again to inspect the record.';
          });
         }));
       });
      }));
     body.append(form,review);window.HQPicker?.refresh?.();
    })}));
   box.append(actions,body,message);return box;
  }
  async inspect(){if(!this.valid()||!this.project||this.reviewing)return;const p=this.project,snapshot=clone(this.draft),edit=this.editGeneration,seq=this.generation,attempt=++this.reviewSequence;const current=()=>this.isConnected&&this.project?.scope_token===p.scope_token&&seq===this.generation&&edit===this.editGeneration&&attempt===this.reviewSequence;this.reviewing=true;this.notice='';this.render();try{const result=await this.request('workflow_review',{project_id:p.id,project_token:p.scope_token,workflow:snapshot});if(!current())return;if(result.execution_authorized!==false||result.saved!==false||!result.review_digest)throw Error('Invalid review response');this.review=result;this.notice='Review candidate validated. No execution or persisted approval.'}catch(_){if(current())this.notice='Review failed: check typed inputs and current package revisions.'}finally{if(current()){this.reviewing=false;this.render()}}}
  async saveDraft(){
   if(!this.review||this.saving||!this.project)return;
   const existing=this.catalog?.saved_draft?.workflow?.name,snapshot=clone(this.draft);
   if(existing&&existing!==snapshot.name&&!window.confirm('Replace the saved project draft “'+existing+'” with “'+snapshot.name+'”?'))return;
   const p=this.project,gen=this.generation,edit=this.editGeneration,digest=this.review.review_digest,expected=this.draftRevision;
   const sameProject=()=>this.isConnected&&this.project?.scope_token===p.scope_token&&gen===this.generation;
   this.saving=true;this.notice='';this.render();
   try{
    const result=await this.request('workflow_save_draft',{project_id:p.id,project_token:p.scope_token,workflow:snapshot,expected_revision:expected,reviewed_digest:digest});
    if(!sameProject())return;
    if(result.state!=='draft'||result.approved!==false||result.execution_authorized!==false||result.revision!==expected+1)throw Error('invalid-result');
    this.draftRevision=result.revision;
    this.catalog.saved_draft={revision:result.revision,workflow:snapshot};
    if(edit===this.editGeneration){this.draftDirty=false;this.review=null;this.notice='Draft saved.'}
   }catch(err){
    if(sameProject()){
     this.review=null;
     this.notice=err.message==='draft-conflict'?'Another tab saved changes. Copy JSON to keep your edits, or reopen the saved draft.':'Draft not saved. Review the graph and current package references again.';
     if(err.message==='draft-conflict')this.hasConflict=true;
    }
   }finally{if(sameProject()){this.saving=false;this.render()}}
  }
  reopen(){
   if(this.saving)return;
   if(this.draftDirty&&!window.confirm('Discard unsaved changes and reopen the saved draft?'))return;
   this.hasConflict=false;this.refresh(true)
  }
  async copy(){if(!this.draft||!this.project)return;const text=JSON.stringify(this.draft,null,2),token=this.project.scope_token,seq=this.generation,edit=this.editGeneration,attempt=++this.copySequence;const current=()=>this.isConnected&&this.project?.scope_token===token&&seq===this.generation&&edit===this.editGeneration&&attempt===this.copySequence;try{await navigator.clipboard.writeText(text);if(!current())return;this.exportText=null;this.notice='Draft JSON copied.'}catch(_){if(!current())return;this.exportText=text;this.notice='Copy the JSON from the text field below.'}if(current())this.render()}
  render(){this.ro?.disconnect();this.canvas=null;this.lines=null;this.replaceChildren();let top=el('section','wb-top');top.append(select('Project',[{value:'',label:'Choose a project'},...this.projects.map(p=>({value:p.id,label:p.name,token:p.scope_token}))],this.project?.id??'',(v,t)=>this.chooseProject(v,t),'wb-project'));const ps=top.querySelector('#wb-project');ps.setAttribute('data-hq-projects','');ps.disabled=this.saving;let refresh=btn('Refresh',()=>this.refresh(),'arrows-clockwise');refresh.disabled=!this.project||this.loading||this.saving;top.append(refresh);this.append(top);
   if(!this.project){const empty=el('div','wb-empty',this.projects.length?'Choose a project to edit a local draft.':'No registered projects.');if(!this.projects.length)empty.append(btn('Import repository',()=>openProjectImport(),'plus'));this.append(empty);this.finish();return}
   if(this.loading){this.append(el('div','wb-empty','Reading local catalogue…'));this.finish();return}
   if(!this.catalog||!this.draft){this.append(el('div','wb-empty',this.notice||'No native template available.'));this.finish();return}
   const tools=el('section','wb-toolbar');tools.append(select('Built-in template',this.templates().map(v=>({value:v.name,label:v.name.replaceAll('-',' ')})),this.templateName,v=>{this.templateName=v;this.render()},'wb-template'));
   const load=btn('Load template',()=>this.loadTemplate(),'books');load.title='Replaces the unsaved local draft';tools.append(load,btn('New draft',()=>this.newDraft(),'plus'));const spacer=el('span','wb-spacer');tools.append(spacer);const review=btn(this.reviewing?'Reviewing…':'Review draft',()=>this.inspect(),'shield-check','btn primary wb-primary');review.dataset.wbReview='';review.disabled=!this.valid()||this.reviewing;if(this.catalog.saved_draft||this.hasConflict){let reopen=btn('Reopen saved',()=>this.reopen(),'books');reopen.disabled=this.saving;tools.append(reopen)}tools.append(review,btn('Copy JSON',()=>this.copy(),'list'));this.append(tools);this.append(this.planning());
   let summary=el('div','wb-summary');const state=pill(this.draftDirty?'Unsaved changes':this.draftRevision?'Saved draft · v'+this.draftRevision:'Local draft','wb-neutral');state.dataset.wbDraftState='';summary.append(state,pill('No execution','wb-neutral'),el('span','muted',`${this.draft.nodes.length} steps · ${this.draft.edges.length} connections · ${this.draft.packages.length} package references`));this.append(summary);
   if(this.notice){let notice=el('div','wb-notice',this.notice);notice.setAttribute('role','status');this.append(notice)}
   const workspace=el('div','wb-workspace');workspace.append(this.library(),this.board(),this.inspector());this.append(workspace);
   if(this.review){let r=el('section','wb-review');r.append(el('h2','','Review candidate'),pill('Schema and current pins validated','wb-ok'),el('p','muted','Review only · not approved'),el('code','wb-digest',this.review.review_digest));let caps=el('div','wb-chips');for(const c of this.review.declared_capabilities||[])caps.append(pill(c));if(!caps.children.length)caps.append(el('span','muted','No native capability requested'));r.append(caps);let save=btn(this.saving?'Saving…':'Save draft',()=>this.saveDraft(),'check','btn primary wb-primary');save.title='Save the editable draft for this project';save.disabled=this.saving;r.append(save);this.append(r)}
   if(this.exportText){let field=el('textarea','wb-export');field.readOnly=true;field.value=this.exportText;field.setAttribute('aria-label','Workflow JSON');this.append(field)}
   this.finish()
  }
  finish(){if(window.HQPicker?.refresh)window.HQPicker.refresh();if(this.canvas){this.ro.observe(this.canvas);requestAnimationFrame(()=>this.draw())}}
  library(){let pane=el('section','wb-panel wb-library');pane.append(el('h2','','Local packages'),el('p','muted','Attach references, not executable code'));const list=this.packages();if(!list.length)pane.append(el('div','wb-empty-small','No extension or community package recorded. Native templates work without packages.'));
   for(const item of list){let box=el('div','wb-package');let line=el('div','wb-package-title');line.append(el('strong','',item.id));box.append(line,el('div','muted wb-small',`${item.source} · ${item.version}`));let states=el('div','wb-chips');states.append(pill(item.state||'unknown',item.state==='revoked'?'wb-warn':'wb-neutral'),pill(item.eligible?'reference available':'not attachable',item.eligible?'wb-ok':'wb-neutral'));box.append(states);let permission=el('div','wb-chips');for(const c of item.capabilities||[])permission.append(pill(c));box.append(permission);const attached=this.draft.packages.some(p=>item.pin&&pinEqual(p,item.pin));let b=btn(attached?'Attached':'Attach reference',()=>this.attach(item),attached?'check':'plus');b.disabled=!item.eligible||attached||this.draft.packages.length>=16;box.append(b);pane.append(box)}
   return pane
  }
  board(){let pane=el('section','wb-panel wb-canvas-pane');let head=el('div','wb-panel-title');head.append(el('h2','','Workflow graph'));pane.append(head,input('Workflow name',this.draft.name,v=>{this.draft.name=v;this.fieldEdit()},'wb-name',{maxLength:48}));let add=el('div','wb-add');add.append(select('Step type',Object.entries(this.ops()).map(([k,v])=>({value:k,label:v.label})),this.kind,v=>{this.kind=v;this.render()},'wb-new-kind'));const addButton=btn('Add step',()=>this.addNode(),'plus');addButton.disabled=this.draft.nodes.length>=24;add.append(addButton);pane.append(add);
   let board=el('div','wb-canvas');this.canvas=board;const ns='http://www.w3.org/2000/svg';const svg=document.createElementNS(ns,'svg');svg.setAttribute('class','wb-lines');svg.setAttribute('aria-hidden','true');svg.setAttribute('focusable','false');this.lines=svg;board.append(svg);const groups=topology(this.draft)||[this.draft.nodes.map(n=>n.id)];for(let idx=0;idx<groups.length;idx++){let stage=el('div','wb-stage');stage.append(el('span','wb-stage-label',`Stage ${idx+1}`));let row=el('div','wb-stage-nodes');for(const id of groups[idx]){let n=this.draft.nodes.find(v=>v.id===id);let card=el('button','wb-node');card.type='button';card.dataset.node=id;card.setAttribute('aria-pressed',String(this.selected===id));card.setAttribute('aria-label',`Select ${n.label}`);let first=el('div','wb-node-top');first.append(iconEl(glyph[n.kind]||'list-checks'),el('strong','',n.label));card.append(first,el('span','wb-node-kind',this.ops()[n.kind]?.label||n.kind),el('span','wb-node-id',n.id));card.addEventListener('click',()=>{this.selected=id;this.render()});row.append(card)}stage.append(row);board.append(stage)}pane.append(board);pane.append(el('p','muted wb-small','Select a step to edit its label, typed inputs and dependencies.'));return pane
  }
  draw(){if(!this.canvas?.isConnected||!this.lines)return;const svg=this.lines,ns='http://www.w3.org/2000/svg',bounds=this.canvas.getBoundingClientRect();svg.replaceChildren();svg.setAttribute('viewBox',`0 0 ${Math.max(1,bounds.width)} ${Math.max(1,bounds.height)}`);const cards=new Map([...this.canvas.querySelectorAll('.wb-node')].map(e=>[e.dataset.node,e.getBoundingClientRect()]));for(const edge of this.draft?.edges||[]){const from=cards.get(edge.from),to=cards.get(edge.to);if(!from||!to)continue;const x1=from.x+from.width/2-bounds.x,y1=from.bottom-bounds.y,x2=to.x+to.width/2-bounds.x,y2=to.top-bounds.y,mid=(y1+y2)/2;let path=document.createElementNS(ns,'path');path.setAttribute('d',`M${x1} ${y1} C${x1} ${mid} ${x2} ${mid} ${x2} ${y2}`);path.setAttribute('class','wb-edge');svg.append(path);let tip=document.createElementNS(ns,'path');tip.setAttribute('d',`M${x2-4} ${y2-7} L${x2} ${y2} L${x2+4} ${y2-7}`);tip.setAttribute('class','wb-edge');svg.append(tip)}}
  inspector(){let pane=el('section','wb-panel wb-inspector');pane.append(el('h2','','Step inspector'));const node=this.draft.nodes.find(n=>n.id===this.selected);if(!node){pane.append(el('p','muted','Select a step.'));return pane}const op=this.ops()[node.kind];pane.append(pill(op?.label||node.kind),input('Step label',node.label,v=>{node.label=v;this.fieldEdit(node)},'wb-label'));
   for(const [k,s] of Object.entries(op?.params||{})){const label=k.replaceAll('_',' ');if(Array.isArray(s.enum))pane.append(select(label,s.enum.map(v=>({value:v,label:v})),node.params[k],v=>{node.params[k]=v;this.changed()},'wb-param-'+k));else pane.append(input(label,node.params[k],v=>{node.params[k]=v;this.fieldEdit()},'wb-param-'+k,{maxLength:64,pattern:s.format==='sha256'?'[a-f0-9]{64}':'[a-f0-9]{40}|[a-f0-9]{64}'}))}
   pane.append(el('h3','','Declared capabilities'));let caps=el('div','wb-chips');for(const c of node.capabilities)caps.append(pill(c));if(!caps.children.length)caps.append(el('span','muted wb-small','None · human step'));pane.append(caps,el('h3','','Depends on'));let other=this.draft.nodes.filter(n=>n.id!==node.id);if(!other.length)pane.append(el('p','muted wb-small','No other steps.'));for(const n of other){const on=this.draft.edges.some(e=>e.from===n.id&&e.to===node.id),b=btn(n.label,()=>this.connect(n.id,node.id),on?'check':'plus','wb-dependency');b.setAttribute('aria-pressed',String(on));pane.append(b)}const remove=btn('Remove step',()=>this.removeNode(node.id),'x','btn wb-danger');remove.disabled=this.draft.nodes.length<=1;pane.append(remove,el('h3','','Linked package metadata'));
   if(!this.draft.packages.length)pane.append(el('p','muted wb-small','None attached.'));for(const pin of this.draft.packages){let row=el('div','wb-linked');row.append(el('span','',`${pin.id} · ${pin.version}`));if(this.invalidPins().some(p=>key(p)===key(pin)))row.append(pill('Stale','wb-warn'));const x=btn('Remove reference',()=>this.detach(pin),'x','wb-link-remove');row.append(x);pane.append(row)}return pane
  }
 }
 customElements.define('hq-workflow-builder',Builder);
})();
function WorkflowBuilder(){return '<div class="top"><div><h1>Workflow builder</h1><p class="muted">Create, review and save local workflow drafts. Nothing is executed.</p></div></div><hq-workflow-builder></hq-workflow-builder>'}
