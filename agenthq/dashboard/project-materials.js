"use strict";
/* Scoped, committed project materials. Local image copies. No arbitrary path or execution. */
(() => {
 const el=(tag,cls,text)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(text!==undefined)e.textContent=String(text);return e};
 const button=(label,fn,glyph,cls='btn')=>{const b=el('button',cls);b.type='button';if(glyph){const s=el('span','pm-icon');s.innerHTML=icon(glyph,16);b.append(s)}b.append(el('span','',label));b.onclick=fn;return b};
 const keyed=(element,key)=>{element.dataset.pmFocus=key;return element};
 const short=sha=>typeof sha==='string'?sha.slice(0,12):'—';
 const oid=sha=>typeof sha==='string'&&/^(?:[a-f0-9]{40}|[a-f0-9]{64})$/.test(sha);
 const array=v=>Array.isArray(v)?v:[];
 const size=n=>Number.isSafeInteger(n)&&n>=0?(n<1024?n+' B':(n/1024).toFixed(1)+' KiB'):'—';
 function panel(title,sub){const box=el('section','pm-panel');box.append(el('h2','',title));if(sub)box.append(el('p','muted',sub));return box}
 class Materials extends HTMLElement{
  connectedCallback(){this.picture=null;this.seq=0;this.rows=null;this.selected=null;this.data=null;this.query='';this.notice='';this.busy=false;this.refresh()}
  disconnectedCallback(){this.seq++}
  current(seq){const route=typeof projectWorkspaceLocation==='function'?projectWorkspaceLocation():null;return this.isConnected&&seq===this.seq&&route?.tab==='materials'&&route.id===this.route.id&&route.token===this.route.token&&S?.projects.some(p=>p.id===route.id&&p.scope_token===route.token)}
  async request(action,extra,seq){
   const response=await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json','X-AgentHQ':'1'},body:JSON.stringify({action,project_id:this.route.id,project_token:this.route.token,...extra})});
   const result=await response.json();
   if(!response.ok||result.error||result.project_id!==this.route.id||!this.current(seq))throw Error('Scoped material unavailable');return result
  }
  async refresh({notice='',preserve=false}={}){
   const seq=++this.seq;this.busy=true;this.notice=notice;const selected=preserve?this.selected:null,data=preserve?this.data:null;this.selected=null;this.data=null;if(!preserve)this.render();
   try{
    const d=await this.request('project_materials_list',{},seq);
    if(!oid(d.commit)||d.stale!==false||!Array.isArray(d.files)||!Array.isArray(d.references)||d.uploads_supported!==true||!Array.isArray(d.photos))throw Error('Invalid materials');
    this.rows=d;
    if(selected&&data?.head_commit===d.commit){this.selected=selected;this.data=data}
   }catch(_){if(this.current(seq)){this.rows=null;this.notice='No committed project materials available. Check the registered repository and refresh.'}}
   finally{if(this.current(seq)){this.busy=false;this.render()}}
  }
  async inspect(item,commit,event){
   const trigger=event?.currentTarget?.dataset.pmFocus,keyboard=event?.detail===0;
   const seq=++this.seq;this.busy=true;this.notice='';this.selected={path:item.path,blob_oid:item.blob_oid,commit};this.data=null;this.render();
   try{
    const result=await this.request('project_materials_preview',this.selected,seq);
    if(result.path!==item.path||result.blob_oid!==item.blob_oid||result.commit!==commit||!result.preview)throw Error('Changed blob');
    this.data=result;
   }catch(_){if(this.current(seq))this.notice='Preview unavailable. Only bounded safe tracked files are supported.'}
   finally{
    if(this.current(seq)){
     this.busy=false;this.render();
     // A delayed reply must never pull a user back from another control.
     const sameTrigger=!!trigger&&document.activeElement?.dataset.pmFocus===trigger;
     if(this.data&&keyboard&&sameTrigger)this.querySelector('.pm-inspector h2')?.focus();
     else if(this.data&&!keyboard&&matchMedia('(max-width:800px)').matches&&(sameTrigger||document.activeElement===document.body))this.querySelector('.pm-inspector')?.scrollIntoView({block:'start'});
    }
   }
  }
  async photo(action,source){
   if(this.busy||!this.current(this.seq))return;
   if(action==='photo_remove'&&!confirm('Remove this local copy from the project?'))return;
   const seq=++this.seq;this.busy=true;this.notice='';this.picture=null;this.render();
   try{
    let fields;
    if(action==='photo_add'){
     if(!source||source.size>12000000||!['image/png','image/jpeg'].includes(source.type))throw Error();
     const image=new Image(),reader=new FileReader();
     image.src=await new Promise((resolve,reject)=>{reader.onload=()=>resolve(reader.result);reader.onerror=reject;reader.readAsDataURL(source)});
     await image.decode();
     const canvas=el('canvas'),context=canvas.getContext('2d');
     let scale=Math.min(1,1600/Math.max(image.width,image.height)),png;
     do{
      canvas.width=Math.max(1,Math.floor(image.width*scale));
      canvas.height=Math.max(1,Math.floor(image.height*scale));
      context.drawImage(image,0,0,canvas.width,canvas.height);
      png=canvas.toDataURL('image/png').split(',')[1];scale*=.75;
     }while(png.length>800000);
     if(!this.current(seq)||!confirm('Save a '+canvas.width+' × '+canvas.height+' copy in this local project database?'))return;
     fields={png,confirm:true};
    }else fields=action==='photo_remove'?{digest:source,confirm:true}:{digest:source};
    const result=await this.request(action,fields,seq);
    if(action==='photo_view'){
     if(result.digest!==source||typeof result.png!=='string')throw Error();
     this.picture=result;
    }else await this.refresh({notice:action==='photo_add'?'Image saved locally.':'Image removed.',preserve:true});
   }catch(_){if(this.current(seq))this.notice='Image unavailable. Check the project and choose a PNG or JPEG up to 12 MB.'}
   finally{if(this.current(seq)){this.busy=false;this.render()}}
  }
  photoPanel(d){
   const box=panel('Local images','Screenshots and photos stay in the local database and its backups. No Git changes. Up to 20 resized copies.');
   const input=el('input');input.type='file';input.accept='image/png,image/jpeg';input.hidden=true;
   input.onchange=()=>this.photo('photo_add',input.files[0]);
   const add=keyed(button('Add image',()=>input.click()),'photo-add');
   add.disabled=this.busy||d.photos.length>=20;box.append(input,add);
   for(const [i,p] of d.photos.entries()){
    const row=el('div','pm-actions'),open=this.picture?.digest===p.digest;
    const view=keyed(button(open?'Hide':'View',()=>{if(open){this.picture=null;this.render()}else this.photo('photo_view',p.digest)}),'view-'+p.digest);
    const remove=keyed(button('Remove',()=>this.photo('photo_remove',p.digest)),'remove-'+p.digest);
    view.disabled=remove.disabled=this.busy;
    row.append(el('span','muted','Image '+(d.photos.length-i)+' · '+p.width+' × '+p.height+' · '+size(p.bytes)),view,remove);box.append(row);
    if(open){
     const img=el('img');img.alt='Local project image '+(d.photos.length-i);img.style.maxWidth='100%';
     img.src='data:image/png;base64,'+this.picture.png;box.append(img);
    }
   }
   this.append(box)
  }
  async pin(){
   const current=this.data;
   if(this.busy||!current?.can_pin||current.stale!==false||!this.selected)return;
   const seq=++this.seq;this.busy=true;this.notice='';this.render();
   try{
    const result=await this.request('project_materials_pin',{...this.selected,reviewed_sha256:current.sha256,confirm:true},seq);
    if(result.repository_written!==false||result.execution_authorized!==false||result.reference?.blob_oid!==current.blob_oid)throw Error('Invalid reference');
    await this.refresh({notice:'Exact reference pinned.',preserve:true})
   }catch(_){if(this.current(seq)){this.busy=false;this.notice='Pin rejected. Refresh and review the unchanged current commit.';this.render()}}
  }
  render(){
   const active=document.activeElement, key=this.contains(active)?active.dataset.pmFocus:null;
   const caret=key==='search'?[active.selectionStart,active.selectionEnd,active.selectionDirection]:null;
   this.renderContents();
   if(!key)return;
   const controls=[...this.querySelectorAll('[data-pm-focus]')];
   let target=controls.find(e=>e.dataset.pmFocus===key&&!e.disabled);
   if(!target&&key==='pin')target=controls.find(e=>e.dataset.pmFocus==='copy');
   if(!target)target=controls.find(e=>e.dataset.pmFocus==='refresh');
   target?.focus({preventScroll:true});
   if(caret&&target?.dataset.pmFocus==='search')target.setSelectionRange(...caret);
  }
  renderContents(){
   this.replaceChildren();const head=el('div','pm-heading'),title=el('div');title.append(el('h2','','Project materials'),el('p','muted','Local images, committed files and pinned references.'));head.append(title,keyed(button('Refresh',()=>this.refresh(),'arrows-clockwise'),'refresh'));this.append(head);
   if(this.notice){const msg=el('p','pm-notice',this.notice);msg.setAttribute('role','status');this.append(msg)}
   if(!this.rows){if(this.busy)this.append(el('p','muted','Reading committed file metadata…'));return}
   this.photoPanel(this.rows);
   const d=this.rows,source=el('div','pm-source');source.append(el('span','muted','Current commit'),el('code','',d.commit));this.append(source);
   const grid=el('div','pm-grid'),files=panel('Tracked files'),inspector=panel('Material preview');inspector.classList.add('pm-inspector');const heading=keyed(inspector.querySelector('h2'),'inspector');heading.tabIndex=-1;
   const search=keyed(el('input','pm-search'),'search');search.type='search';search.placeholder='Find a tracked file…';search.setAttribute('aria-label','Search tracked files');search.value=this.query;
   const list=el('div','pm-file-list');
   files.append(search,list,el('p','muted pm-small',d.files_limited?`First ${d.files.length} of ${d.file_count} safe tracked files · excluded ${d.excluded_count}`:`${d.file_count} safe tracked files · excluded ${d.excluded_count}`));
   this.list=list;search.oninput=()=>{this.query=search.value;this.renderFiles()};this.renderFiles();
   if(!this.selected)inspector.append(el('p','muted pm-empty','Select a file or pinned reference.'));
   else if(this.busy&&!this.data)inspector.append(el('p','muted pm-empty','Reading exact committed blob…'));
   else if(this.data){
    const r=this.data,meta=el('div','pm-info');meta.append(el('strong','',r.path),el('span','muted',(r.kind==='image'?'Image metadata':r.kind)+' · '+size(r.bytes)),el('code','',r.commit+' · '+short(r.blob_oid)));
    if(r.stale===true)meta.append(el('span','pm-tag','Historical revision'));else if(r.stale===false)meta.append(el('span','pm-tag','Current committed source'));
    inspector.append(meta);
    const preview=el('div','pm-preview');
    if(r.preview.format==='plain-text')preview.append(el('pre','',r.preview.text));
    else if(window.HQArtifactPreview)preview.innerHTML=HQArtifactPreview.render(r.preview);
    else preview.append(el('p','muted','Structured preview unavailable.'));
    inspector.append(preview);
    const actions=el('div','pm-actions'),pinned=array(d.references).some(x=>x.path===r.path&&x.commit===r.commit&&x.blob_oid===r.blob_oid);
    const pin=button(pinned?'Pinned':'Pin exact reference',()=>this.pin(),'check','btn primary');pin.disabled=pinned||this.busy||!r.can_pin;
    if(r.can_pin||pinned)actions.append(keyed(pin,'pin'));
    const copy=button('Copy reference',async()=>{const value=r.commit+':'+r.path;try{await navigator.clipboard.writeText(value);if(typeof toast==='function')toast('Reference copied')}catch(_){const input=el('textarea','pm-copy');input.value=value;input.readOnly=true;inspector.append(input);input.select()}},'git-branch');actions.append(keyed(copy,'copy'));inspector.append(actions);
    if(!r.can_pin&&!pinned)inspector.append(el('p','muted pm-small','Only current, reviewed UTF-8 text can be pinned.'));
   }else inspector.append(el('p','muted pm-empty','Preview unavailable.'));
   grid.append(files,inspector);this.append(grid);
   const refs=panel('Pinned references'),refList=el('div','pm-ref-list');
   for(const r of d.references){const row=el('div','pm-ref-row'),info=el('div','pm-ref-copy');info.append(el('strong','',r.path),el('span','muted',short(r.commit)+' · '+(r.current?'Current':'Historical')));row.append(info,keyed(button('Preview',e=>this.inspect(r,r.commit,e),null),'ref:'+r.commit+':'+r.path));refList.append(row)}
   if(!d.references.length)refs.append(el('p','muted pm-empty','No pinned references.'));
   else refs.append(refList);
   if(d.references_limited)refs.append(el('p','muted pm-small','Latest 100 references.'));
   const guidance=panel('Project guidance');
   if(d.guidance){const g=d.guidance;
    guidance.append(el('p','',g.enabled_skills.length+' enabled skill pins'),el('p','muted',g.drafts_listed+' drafts · '+g.published_listed+' listed published versions (up to '+g.list_limit+' each)'));
    if(g.enabled_skills.length){const tags=el('div','pm-tags');for(const skill of g.enabled_skills)tags.append(el('span','pm-tag',skill));guidance.append(tags)}
    guidance.append(el('p','muted pm-small','Guidance metadata, not agent execution.'));
   }else guidance.append(el('p','muted pm-empty','Guidance inventory unavailable.'));
   const lower=el('div','pm-grid pm-lower');lower.append(refs,guidance);this.append(lower);
  }
  renderFiles(){
   const list=this.list;if(!list)return;list.replaceChildren();const q=this.query.trim().toLowerCase(),d=this.rows;
   const items=d.files.filter(f=>f.path.toLowerCase().includes(q));
   if(!items.length){list.append(el('p','muted pm-empty','No matching tracked files.'));return}
   for(const item of items){
    const b=el('button','pm-file-row');b.type='button';const glyph=el('span','pm-icon');glyph.innerHTML=icon(item.kind==='image'?'archive':'notebook',18);const text=el('span','pm-file-copy');text.append(el('strong','',item.path),el('small','muted',item.kind));b.append(glyph,text);
    b.setAttribute('aria-label','Preview '+item.path);b.setAttribute('aria-pressed',String(this.selected?.path===item.path&&this.selected?.commit===d.commit));keyed(b,'file:'+d.commit+':'+item.path);b.onclick=e=>this.inspect(item,d.commit,e);list.append(b);
   }
  }
 }
 customElements.define('hq-project-materials',Materials);
 window.HQProjectMaterials={view(route){const e=document.createElement('hq-project-materials');e.route={id:route.id,token:route.token};return e}};
})();
