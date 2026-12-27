"use strict";
/* Read-only P3 project views; no install, sign, run, deploy, or approval routes. */
(() => {
 const memory=new Map();
 const config={
  packages:{title:'Extensions',description:'Review local packages and extensions. No installation or execution.'},
  artifacts:{title:'Artifacts',description:'Preview committed files and source relationships.'},
  proofs:{title:'Proof exchange',description:'Inspect proof and recheck its exact source.'},
  routing:{title:'Routing & releases',description:'Review model routing and release records, without launching anything.'},
  integrations:{title:'Integration receipts',description:'Inspect imported provider observations, not live webhooks.'}
 };
 const empty=t=>'<p class="eco-empty">'+esc(t)+'</p>';
 const label=t=>'<span class="eco-label">'+esc(t)+'</span>';
 const line=(t,sub,right='')=>'<div class="eco-row"><div><h3 class="eco-title">'+esc(t)+'</h3>'+(sub?'<p class="eco-muted eco-code">'+esc(sub)+'</p>':'')+'</div><div>'+right+'</div></div>';
 const section=(title,body)=>'<section class="eco-panel"><h2>'+esc(title)+'</h2>'+body+'</section>';
 const detail=(obj,keys)=>'<dl>'+keys.filter(k=>obj[k]!==undefined).map(k=>'<dt>'+esc(k.replace(/_/g,' '))+'</dt><dd class="eco-code">'+esc(obj[k]===null?'Unknown':typeof obj[k]==='object'?JSON.stringify(obj[k]):obj[k])+'</dd>').join('')+'</dl>';
 const short=v=>typeof v==='string'&&v.length>20?v.slice(0,12)+'…':String(v??'Unknown');
 // Render data-only graphs and canvas primitives, never external markup or a third-party renderer.
 const clipped=(v,n=24)=>{const a=String(v??'');return a.length>n?a.slice(0,n-1)+'…':a};
 function coverageView(result){const c=result.coverage||{};const stat=(key,title)=>'<div class="eco-stat"><span>'+esc(title)+'</span><strong>'+esc(Number.isInteger(c[key])?c[key]:'—')+'</strong></div>';const missing=Array.isArray(c.missing)?c.missing:[];return '<div class="eco-stat-grid">'+stat('inspected_sources','Files inspected')+stat('eligible_sources','Eligible files')+stat('unresolved_candidates','Unresolved links')+stat('omitted_edges','Omitted links')+'</div><p class="eco-muted">'+esc(result.stale===true?'Historical source: current HEAD differs.':result.stale===false?'Exact current committed source.':'Current source unknown.')+' Static source relationships, never observed runtime traffic.</p>'+(missing.length?'<h3>Coverage gaps</h3>'+missing.slice(0,20).map(x=>line(x.path,x.reason)).join(''):'');}
 function graphView(graph){const all=Array.isArray(graph?.nodes)?graph.nodes:[], nodes=all.slice(0,24), edges=Array.isArray(graph?.edges)?graph.edges:[];if(!nodes.length)return empty('No nodes observed.');
  const cols=Math.min(3,nodes.length),w=cols*230+20,h=Math.ceil(nodes.length/cols)*110+20;const positions=new Map(nodes.map((n,i)=>[n.id,{x:20+(i%cols)*230,y:20+Math.floor(i/cols)*110}]));
  const lines=edges.filter(e=>positions.has(e.source)&&positions.has(e.target)).slice(0,80).map(e=>{const a=positions.get(e.source),b=positions.get(e.target),x1=a.x+100,y1=a.y+30,x2=b.x+100,y2=b.y+30;const dx=x2-x1,dy=y2-y1;const bez=dx===0&&dy===0?'M '+x1+' '+(y1-30)+' c 120 -45 120 45 0 30':'M '+x1+' '+y1+' C '+(x1+dx/2)+' '+y1+' '+(x2-dx/2)+' '+y2+' '+x2+' '+y2;return '<path d="'+bez+'" class="eco-graph-edge'+(e.confidence==='inferred'||e.style==='dotted'?' inferred':'')+'"><title>'+esc((e.relation||e.label||'Relationship')+' · '+(e.confidence||'declared'))+'</title></path>'}).join('');
  const boxes=nodes.map(n=>{const p=positions.get(n.id),title=n.label??n.id;return '<g><title>'+esc(title)+'</title><rect x="'+p.x+'" y="'+p.y+'" width="200" height="60" rx="8" class="eco-graph-node"/><text x="'+(p.x+100)+'" y="'+(p.y+35)+'" text-anchor="middle" class="eco-graph-text">'+esc(clipped(title))+'</text></g>'}).join('');
  return '<div class="eco-diagram-scroll" tabindex="0" role="region" aria-label="Source relationship diagram, scrollable"><svg viewBox="0 0 '+w+' '+h+'" role="img" aria-label="Diagram showing '+nodes.length+' observed nodes">'+lines+boxes+'</svg></div>'+(all.length>nodes.length?'<p class="eco-muted">Visual summary: '+nodes.length+' of '+all.length+' nodes. Full observed relationships are listed below.</p>':'');}
 function canvasView(v){const shapes=Array.isArray(v?.elements)?v.elements.slice(0,100):[];const num=n=>typeof n==='number'&&Number.isFinite(n)&&Math.abs(n)<=1000000;const good=shapes.filter(x=>['x','y','width','height'].every(k=>num(x[k]))&&x.width>=0&&x.height>=0);if(!good.length)return empty('No supported visible canvas elements.');
  const minX=Math.min(...good.map(x=>x.x))-20,minY=Math.min(...good.map(x=>x.y))-20,maxX=Math.max(...good.map(x=>x.x+x.width))+20,maxY=Math.max(...good.map(x=>x.y+x.height))+20;const color=(v,f)=>typeof v==='string'&&(/^(#[0-9a-f]{3,8}|transparent)$/i).test(v)?v:f;
  const items=good.map(x=>{const xx=x.x,yy=x.y,w=x.width,h=x.height,cx=xx+w/2,cy=yy+h/2,stroke=color(x.stroke,'#757575'),fill=color(x.fill,'transparent'),sw=num(x.stroke_width)?Math.max(0,Math.min(32,x.stroke_width)):1,op=num(x.opacity)?Math.max(0,Math.min(1,x.opacity/100)):1,angle=num(x.angle)?x.angle*180/Math.PI:0;const attr=' stroke="'+stroke+'" fill="'+fill+'" stroke-width="'+sw+'" opacity="'+op+'" transform="rotate('+angle+' '+cx+' '+cy+')"';if(x.type==='rectangle')return '<rect x="'+xx+'" y="'+yy+'" width="'+w+'" height="'+h+'" rx="3"'+attr+'/>';if(x.type==='ellipse')return '<ellipse cx="'+cx+'" cy="'+cy+'" rx="'+(w/2)+'" ry="'+(h/2)+'"'+attr+'/>';if(x.type==='diamond')return '<polygon points="'+cx+','+yy+' '+(xx+w)+','+cy+' '+cx+','+(yy+h)+' '+xx+','+cy+'"'+attr+'/>';if(x.type==='text'){const size=num(x.font_size)?Math.max(1,Math.min(256,x.font_size)):20;return '<text x="'+xx+'" y="'+(yy+size)+'" font-size="'+size+'" fill="'+stroke+'" opacity="'+op+'" transform="rotate('+angle+' '+cx+' '+cy+')">'+esc(clipped(x.text,120))+'</text>'}if(['line','arrow','freedraw'].includes(x.type)){const points=(Array.isArray(x.points)?x.points:[]).slice(0,512).filter(q=>Array.isArray(q)&&q.length===2&&q.every(num)).map(q=>(xx+q[0])+','+(yy+q[1])).join(' ');return '<polyline points="'+points+'" stroke="'+stroke+'" fill="none" stroke-width="'+sw+'" opacity="'+op+'" transform="rotate('+angle+' '+cx+' '+cy+')"/>'}return ''}).join('');return '<div class="eco-diagram-scroll" tabindex="0" role="region" aria-label="Canvas preview, scrollable"><svg viewBox="'+[minX,minY,Math.max(40,maxX-minX),Math.max(40,maxY-minY)].join(' ')+'" role="img" aria-label="Safe primitive canvas preview">'+items+'</svg></div><p class="eco-muted">Primitive-only preview; fonts, images, external links and exact hand-drawn styling are not rendered.</p>';}
 function previewView(p){if(!p||typeof p!=='object')return empty('Preview unavailable.');if(p.format==='mermaid-graph')return graphView(p);if(p.format==='excalidraw-shapes')return canvasView(p);if(p.format==='image-metadata')return detail(p,['media_type','width','height','raw_image_returned','validation']);if(p.format==='markdown-blocks'){const blocks=Array.isArray(p.blocks)?p.blocks:[];return '<div class="eco-markdown">'+blocks.map(b=>b.type==='heading'?'<h3>'+esc(b.text)+'</h3>':b.type==='diagram'?graphView(b.graph):b.type==='code'?'<pre>'+esc(b.text)+'</pre>':b.type==='list-item'?'<p>• '+esc(b.text)+'</p>':'<p>'+esc(b.text)+'</p>').join('')+'</div>'}return empty('Unsupported preview format.');}
 // The editor uses numeric geometry and escaped labels. Mermaid source is never evaluated.
 function editorDiagram(graph,selected,interactive=true){
  const horizontal=['LR','RL'].includes(graph.direction),reverse=['RL','BT'].includes(graph.direction),nodes=graph.nodes,positions=new Map();
  // Stable topological levels for acyclic portions, bounded fallback for cycles.
  const left=new Set(nodes.map(n=>n.id)),done=new Set(),groups=[];
  while(left.size){
   let next=nodes.filter(n=>left.has(n.id)&&graph.edges.every(e=>e.target!==n.id||done.has(e.source))).map(n=>n.id);
   if(!next.length)next=[...left].slice(0,1);
   groups.push(next);next.forEach(id=>{left.delete(id);done.add(id)});
  }
  const span=Math.max(...groups.map(g=>g.length)),w=(horizontal?groups.length:span)*240+40,height=(horizontal?span:groups.length)*100+28;
  groups.forEach((group,i)=>{const level=reverse?groups.length-1-i:i;
   group.forEach((id,j)=>{const x=horizontal?140+level*240:w/2+(j-(group.length-1)/2)*240,y=horizontal?height/2+(j-(group.length-1)/2)*100:64+level*100;positions.set(id,{x,y})});
  });
  const edges=graph.edges.map(e=>{const a=positions.get(e.source),b=positions.get(e.target);if(!a||!b)return '';const dx=b.x-a.x,dy=b.y-a.y;
   const horizontalEdge=Math.abs(dx)>Math.abs(dy),dir=horizontalEdge?Math.sign(dx):Math.sign(dy);
   const x1=a.x+(horizontalEdge?dir*102:0),y1=a.y+(horizontalEdge?0:dir*30),x2=b.x-(horizontalEdge?dir*102:0),y2=b.y-(horizontalEdge?0:dir*30);
   const self=e.source===e.target,path=self?'M'+(a.x+102)+' '+(a.y-12)+' C'+(a.x+142)+' '+(a.y-42)+' '+(a.x+142)+' '+(a.y+40)+' '+(a.x+102)+' '+(a.y+14):'M'+x1+' '+y1+' L'+x2+' '+y2;
   const tip=e.style==='line'||self?'':horizontalEdge?'M'+(x2-dir*8)+' '+(y2-5)+' L'+x2+' '+y2+' L'+(x2-dir*8)+' '+(y2+5):'M'+(x2-5)+' '+(y2-dir*8)+' L'+x2+' '+y2+' L'+(x2+5)+' '+(y2-dir*8);
   return '<path d="'+path+'" class="eco-graph-edge'+(e.style==='dotted'?' inferred':'')+'"'+(e.style==='thick'?' style="stroke-width:3"':'')+'><title>'+esc(e.label||e.source+' → '+e.target)+'</title></path>'+(tip?'<path class="eco-graph-edge" d="'+tip+'"/>':'');
  }).join('');
  const boxes=nodes.map(n=>{const p=positions.get(n.id),x=p.x,y=p.y,chosen=selected===n.id,cl=' class="eco-graph-node'+(chosen?' selected':'')+'"';
   let shape=n.shape==='diamond'?'<polygon points="'+[x+','+(y-30),(x+102)+','+y,x+','+(y+30),(x-102)+','+y].join(' ')+'"'+cl+'/>':'<rect x="'+(x-102)+'" y="'+(y-30)+'" width="204" height="60" rx="'+(n.shape==='rounded'?30:5)+'"'+cl+'/>';
   return '<g'+(interactive?' role="button" tabindex="0" aria-label="'+esc('Select node '+n.label)+'" aria-pressed="'+chosen+'" data-diagram-node="'+esc(n.id)+'"':'')+'><title>'+esc(n.label)+'</title>'+shape+'<text x="'+x+'" y="'+(y+4)+'" text-anchor="middle" class="eco-graph-text">'+esc(clipped(n.label,25))+'</text></g>'}).join('');
  return '<div class="eco-diagram-scroll ae-diagram" role="region" aria-label="'+(interactive?'Editable diagram':'Reviewed diagram')+'"><svg style="--ae-width:'+w+'px" viewBox="0 0 '+w+' '+height+'">'+edges+boxes+'</svg></div>';
 }
 function attachEditor(host,artifact,requestReview){
  const graph=JSON.parse(JSON.stringify(artifact.preview));let selected=graph.nodes[0]?.id,reviewSeq=0,editSeq=0;
  const node=()=>graph.nodes.find(x=>x.id===selected),field=(label,control)=>'<label class="ae-field">'+esc(label)+control+'</label>';
  const options=(values,selected)=>values.map(v=>'<option value="'+esc(v)+'"'+(v===selected?' selected':'')+'>'+esc(v)+'</option>').join('');
  const button=(name,label,disabled=false)=>'<button class="btn" type="button" data-edit="'+name+'"'+(disabled?' disabled':'')+'>'+esc(label)+'</button>';
  const select=(id,label,values,value)=>field(label,'<select id="'+id+'" data-hq-picker data-hq-label="'+esc(label)+'">'+options(values,value)+'</select>');
  function clearResult(){editSeq++;reviewSeq++;host.querySelector('[data-ae-review]').replaceChildren()}
  function render(){
   const n=node(),ids=graph.nodes.map(x=>x.id);
   host.innerHTML='<div><h2>Diagram editor</h2><p class="eco-muted eco-code">'+esc(artifact.path)+' · '+esc(artifact.commit)+'</p></div><div class="ae-workspace"><div class="ae-board-col">'+select('ae-direction','Direction',['TD','TB','LR','RL','BT'],graph.direction)+'<div data-ae-board>'+editorDiagram(graph,selected)+'</div>'+
    '<div class="eco-actions">'+button('add-node','Add node',graph.nodes.length>=24)+button('remove-node','Remove node',graph.nodes.length<=1)+'</div></div><div class="ae-inspector">'+
    '<div class="ae-controls">'+field('Node label','<input id="ae-label" maxlength="160" value="'+esc(n.label)+'" autocomplete="off">')+select('ae-shape','Shape',['rectangle','diamond','rounded'],n.shape)+'</div>'+
    '<h3>Connections</h3><div class="ae-connections">'+graph.edges.map((e,i)=>'<div class="ae-edge"><span>'+esc(e.source+' → '+e.target+' · '+e.style+(e.label?' · '+e.label:''))+'</span><button type="button" class="btn" data-remove-edge="'+i+'" aria-label="'+esc('Remove connection '+(i+1))+'">Remove</button></div>').join('')+'</div>'+
    '<div class="ae-controls">'+select('ae-target','Connect to',ids.filter(id=>id!==selected),ids.find(id=>id!==selected))+select('ae-line','Connection style',['arrow','line','dotted','thick'],'arrow')+field('Connection label','<input id="ae-edge-label" maxlength="120" autocomplete="off">')+'</div>'+
    '<div class="eco-actions">'+button('add-edge','Add connection',graph.edges.length>=64||ids.length<2)+button('review','Review changes')+'</div></div></div><div data-ae-review aria-live="polite"></div>';
   host.querySelector('#ae-direction').onchange=e=>{graph.direction=e.target.value;clearResult();redraw()};
   host.querySelector('#ae-shape').onchange=e=>{node().shape=e.target.value;clearResult();redraw()};
   host.querySelector('#ae-label').oninput=e=>{node().label=e.target.value;clearResult();redraw()};
   if(window.HQPicker?.refresh)window.HQPicker.refresh();
  }
  function redraw(){host.querySelector('[data-ae-board]').innerHTML=editorDiagram(graph,selected)}
  function choose(event){const ctrl=event.target.closest('[data-diagram-node]');if(ctrl&&graph.nodes.some(n=>n.id===ctrl.dataset.diagramNode)){selected=ctrl.dataset.diagramNode;reviewSeq++;render()}}
  host.addEventListener('keydown',e=>{if((e.key==='Enter'||e.key===' ')&&e.target.closest('[data-diagram-node]')){e.preventDefault();choose(e)}});
  host.addEventListener('click',async e=>{
   if(e.target.closest('[data-diagram-node]')){choose(e);return}
   const remove=e.target.closest('[data-remove-edge]');if(remove){graph.edges.splice(Number(remove.dataset.removeEdge),1);clearResult();render();return}
   const op=e.target.closest('[data-edit]')?.dataset.edit;if(!op)return;
   if(op==='add-node'&&graph.nodes.length<24){let i=1;while(graph.nodes.some(x=>x.id==='Node'+i))i++;selected='Node'+i;graph.nodes.push({id:selected,label:'New node',shape:'rectangle'});clearResult();render()}
   else if(op==='remove-node'&&graph.nodes.length>1){graph.nodes=graph.nodes.filter(n=>n.id!==selected);graph.edges=graph.edges.filter(e=>e.source!==selected&&e.target!==selected);selected=graph.nodes[0].id;clearResult();render()}
   else if(op==='add-edge'&&graph.edges.length<64){const to=host.querySelector('#ae-target').value;if(to&&to!==selected){graph.edges.push({source:selected,target:to,style:host.querySelector('#ae-line').value,label:host.querySelector('#ae-edge-label').value});clearResult();render()}}
   else if(op==='review'){
    const seq=++reviewSeq,edit=editSeq,snapshot=JSON.parse(JSON.stringify(graph)),slot=host.querySelector('[data-ae-review]');
    const current=()=>host.isConnected&&seq===reviewSeq&&edit===editSeq&&slot.isConnected;
    slot.textContent='Checking current Git source…';
    try{
     const data=await requestReview(snapshot);if(!current())return;
     if(data.review?.written!==false||!data.proposal||data.review.review_digest!==data.proposal.reviewed_digest)throw Error('Invalid review');
     slot.innerHTML='<div class="ae-workspace"><div><h3>Reviewed preview</h3>'+editorDiagram(data.preview,null,false)+'</div><div><h3>Exact diff</h3><pre class="ae-diff">'+esc(data.review.diff)+'</pre></div></div><p class="eco-muted">No file has changed. Apply this proposal only from the local owner CLI after reviewing the full diff.</p><p class="eco-code">'+esc(data.review.review_digest)+'</p>'+button('proposal','Download proposal');
     slot.querySelector('[data-edit=proposal]').onclick=()=>{
      if(!current())return;const url=URL.createObjectURL(new Blob([JSON.stringify(data.proposal,null,2)],{type:'application/json'})),link=document.createElement('a');link.href=url;link.download='mermaid-proposal.json';link.click();setTimeout(()=>URL.revokeObjectURL(url),1000)
     };
     slot.insertAdjacentHTML('beforeend','<p class="eco-code">agent-hq artifact-edit --db /absolute/workspace.sqlite --project-id '+esc(data.proposal.project_id)+' &lt; mermaid-proposal.json</p><p class="eco-muted">Review again locally, then append --approve-digest with the exact digest. Use the owner-selected database path.</p>')
    }catch(_){if(current())slot.textContent='Review rejected. Use plain labels and current, unchanged committed files.'}
   }
  });
  render();
 }
 const btn=(name,n,title,accessible=title)=>'<button class="btn" type="button" aria-label="'+esc(accessible)+'" data-eco-action="'+esc(name)+'" data-index="'+esc(n)+'">'+esc(title)+'</button>';
 class EcosystemView extends HTMLElement {
  connectedCallback(){this.kind=this.getAttribute('kind');this.data={};this.seq=0;this.detailSeq=0;this.projects=(Array.isArray(S?.projects)?S.projects:[]).filter(p=>p.scope_token&&p.status!=='archive');const context=typeof pickerPrefs==='function'?pickerPrefs():{};const held=memory.get(this.kind);
   const heldCurrent=held&&held.workspace===S.project_picker_scope&&held.context===(context.activeToken||'')&&held.turn===(typeof pickerSelection==='number'?pickerSelection:0);
   const exact=context.lost?null:context.activeToken?this.projects.find(p=>p.scope_token===context.activeToken):heldCurrent?this.projects.find(p=>p.id===held.id&&p.scope_token===held.token):this.projects.find(p=>context.activeToken&&p.scope_token===context.activeToken);
   this.innerHTML='<section class="eco-toolbar"><label for="eco-project">Page project<select id="eco-project" data-hq-picker data-hq-search data-hq-projects data-hq-label="Project"><option value="">Choose a project</option>'+this.projects.map(p=>'<option value="'+esc(p.id)+'" data-project-token="'+esc(p.scope_token)+'">'+esc(p.name)+'</option>').join('')+'</select></label><button class="btn" type="button" data-eco-refresh>Refresh</button></section><div class="eco-content" data-eco-content aria-live="polite"></div>';
   this.sel=this.querySelector('select');this.sel.value=exact?String(exact.id):'';if(context.activeToken&&exact){
    this.sel.disabled=true;this.sel.parentElement.style.display='none';
    this.sel.parentElement.after(document.createTextNode('Active project · '+exact.name));
   }
   this.sel.onchange=()=>this.load(true);this.refreshBtn=this.querySelector('[data-eco-refresh]');this.refreshBtn.onclick=()=>this.load();this.addEventListener('click',this.onClick.bind(this));this.load();
  }
  project(){const o=this.sel.selectedOptions[0];return this.projects.find(p=>String(p.id)===this.sel.value&&p.scope_token===o?.dataset.projectToken&&S.projects.some(q=>q.id===p.id&&q.scope_token===p.scope_token&&q.status!=='archive'))}
  box(){return this.querySelector('[data-eco-content]')}
  async request(action,p,extra={}){const res=await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json','X-AgentHQ':'1'},body:JSON.stringify({action,project_id:p.id,project_token:p.scope_token,...extra})});const data=await res.json();if(!res.ok||data.error||data.project_id!==p.id||data.mode!=='local_read_only')throw Error('Local evidence unavailable');return data}
  async load(explicit=false){const p=this.project(),seq=++this.seq;this.detailSeq++;this.data={};this.refreshBtn.disabled=true;const context=typeof pickerPrefs==='function'?pickerPrefs():{},scopeMemory={workspace:S.project_picker_scope,context:context.activeToken||'',turn:typeof pickerSelection==='number'?pickerSelection:0};if(!p){if(explicit)memory.set(this.kind,{...scopeMemory,id:null,token:null});this.box().innerHTML=section('Select a project',empty(this.projects.length?'Choose a registered repository to inspect its local records.':'No registered projects. Import a repository first.')+(!this.projects.length?'<button class="btn" type="button" onclick="openProjectImport()">Import repository</button>':''));return}memory.set(this.kind,{...scopeMemory,id:p.id,token:p.scope_token});this.box().textContent='Reading scoped local records…';
   try{const next={};if(this.kind==='packages')next.packages=await this.request('p3_packages',p);else if(this.kind==='artifacts')next.head=await this.request('p3_head',p);else if(this.kind==='proofs')next.proofs=await this.request('p3_proofs',p);else if(this.kind==='integrations')next.integrations=await this.request('p3_integrations',p);else if(this.kind==='routing'){const [r,l]=await Promise.all([this.request('p3_routing',p),this.request('p3_releases',p)]);next.routing=r;next.releases=l}if(!this.isConnected||seq!==this.seq)return;this.data=next;this.render()}catch(e){if(this.isConnected&&seq===this.seq)this.box().textContent='Local records are unavailable. Try Refresh or select the repository again.'}finally{if(this.isConnected&&seq===this.seq)this.refreshBtn.disabled=!this.project()}
  }
  render(){const d=this.data;let html='';if(this.kind==='packages'){
    const items=d.packages.items||[];html=section('Community packages',items.length?items.map((x,i)=>line((x.name||x.id)+' · '+x.version,(x.license||'License unknown')+' / '+short(x.manifest_digest),label(x.active?(x.effective===false?'Active pointer · not effective':'Reviewed active pointer'):(x.state||'Unknown'))+' '+btn('package-record',i,'Inspect package'))).join(''):empty('No reviewed package records for this project.'));
    const ext=d.packages.extensions||[];html+=section('Extension SDK reviews',ext.length?ext.map((x,i)=>line(x.extension_id+' · '+x.version,(x.permissions||[]).join(' / ')+' · '+short(x.review_digest),label(x.state+' · execution blocked')+' '+btn('extension-record',i,'Inspect extension'))).join(''):empty('No extension reviews for this project.'));html+='<div data-eco-detail></div><p class="eco-status-note">An active package pointer is not a permission grant, publisher verification, or code execution.</p>';
   }else if(this.kind==='artifacts'){
    const head=d.head.head;html=section('Committed source',head?'<div class="eco-source"><span class="eco-muted">Current Git HEAD</span><code class="eco-code">'+esc(head)+'</code></div><div class="eco-actions">'+btn('artifact-list',0,'Inspect artifacts')+btn('knowledge',0,'Build knowledge map')+'</div>':empty('Current Git HEAD not available. Import a valid local repository.'));
    html+='<div data-eco-detail></div><p class="eco-status-note">External scripts and raw HTML are never executed. Image preview is bounded metadata unless explicitly supported by the local artifact inspector.</p>';
   }else if(this.kind==='proofs'){
    const items=d.proofs.items||[];html=section('Evidence candidates',items.length?items.map((x,i)=>line('Task #'+x.task_id+' / Attempt #'+x.attempt_id,short(x.source_sha),label(x.proof_current?'Recorded current proof':x.proof_recorded?'Recorded proof · recheck needed':'No proof recorded')+' '+btn('proof-detail',i,'Inspect'))).join(''):empty('No proof candidates recorded.'));html+='<div data-eco-detail></div><p class="eco-status-note">A recorded proof is distinct from a live source recheck and signed portable attestation.</p>';
   }else if(this.kind==='integrations'){const rows=d.integrations.items||[];html=section('Imported deliveries',rows.length?rows.map((x,i)=>line(x.item.provider+' / '+x.item.kind,x.item.source+' · '+(x.item.head?short(x.item.head):x.item.number),label(x.item.status||x.item.state||'Unknown')+' '+btn('integration-record',i,'Inspect receipt'))).join(''):empty('No reviewed delivery receipts for this project.'))+'<div data-eco-detail></div><p class="eco-status-note">Fixtures are explicitly unauthenticated. A reported CI success is not a trusted local verification.</p>';}else{const ps=d.routing.items||[],rs=d.releases.items||[];html=section('Model routing policies',ps.length?ps.map((x,i)=>line(x.role+' · '+x.candidate_count+' candidates',short(x.policy_digest),btn('route-detail',i,'Inspect policy'))).join(''):empty('No reviewed routing policies for this project.'));html+=section('Release train',rs.length?rs.map((x,i)=>line(x.release_key+' / '+x.node_key,'Candidate '+short(x.candidate_sha)+' · rollback '+short(x.rollback_sha),label(x.proof_count+' proof refs · '+x.dependency_count+' dependencies')+' '+btn('release-record',i,'Inspect release'))).join(''):empty('No release records for this project.'));html+='<div data-eco-detail></div><p class="eco-status-note">Account authorization is unverified. Inspecting a policy or release does not launch a model or deploy code.</p>'}
   this.box().innerHTML=html;
  }
  async onClick(e){const control=e.target.closest('[data-eco-action]');if(!control||!this.contains(control))return;const op=control.dataset.ecoAction,p=this.project(),slot=this.querySelector(op==='artifact-detail'?'[data-eco-preview]':'[data-eco-detail]');if(!p||!slot)return;const i=Number(control.dataset.index),seq=this.seq,ds=++this.detailSeq;let action,extra={};
   const labels={
    'package-record':['Package record',this.data.packages?.items?.[i],['id','version','kind','publisher','license','manifest_digest','state','effective','compatible','compatibility_reason','integrity_verified','publisher_verified','signature_verified','execution']],
    'extension-record':['Extension review',this.data.packages?.extensions?.[i],['extension_id','version','sdk_version','manifest_digest','review_digest','state','selected_tools','permissions','runtime_state','execution_authorized','current_bundle_verified']],
    'integration-record':['Imported receipt',this.data.integrations?.items?.[i],['receipt_id','delivery_id','payload_sha256','review_digest','observed','proposal_id','bridge_event_id']],
    'release-record':['Recorded release',this.data.releases?.items?.[i],['release_key','node_key','candidate_sha','rollback_sha','proof_count','dependency_count']]
   };
   if(labels[op]){
    const [title,row,fields]=labels[op];if(!row)return;
    const extra=op==='integration-record'?{...row,provider_authenticated:false,external_write:false}:row;
    slot.innerHTML=section(title,'<div class="eco-detail">'+detail(extra,op==='integration-record'?[...fields,'provider_authenticated','external_write']:fields)+'</div><p class="eco-muted">Recorded local data · no action performed.</p>');
    slot.querySelector('h2').tabIndex=-1;slot.querySelector('h2').focus({preventScroll:true});return;
   }
   if(op==='artifact-list'){action='p3_artifacts';extra.commit=this.data.head.head}else if(op==='artifact-detail'){const a=this.data.artifacts?.artifacts?.[i];if(!a)return;action='p3_artifact_detail';extra={commit:this.data.artifacts.commit,path:a.path};for(const button of this.querySelectorAll('[data-eco-action=artifact-detail]'))button.setAttribute('aria-pressed',String(button===control))}
   else if(op==='knowledge'){action='p3_knowledge';extra.commit=this.data.head.head}else if(op==='proof-detail'){const a=this.data.proofs.items[i];if(!a)return;action='p3_proof_detail';extra.attempt_id=a.attempt_id}else if(op==='route-detail'){const a=this.data.routing.items[i];if(!a)return;action='p3_routing_detail';extra.policy_digest=a.policy_digest}else return;
   slot.textContent='Inspecting reviewed local data…';try{const result=await this.request(action,p,extra);if(!this.isConnected||seq!==this.seq||ds!==this.detailSeq)return;if(op==='artifact-list'){this.data.artifacts=result;const rows=result.artifacts||[];slot.innerHTML=section('Artifacts at '+short(result.commit),rows.length?rows.map((x,j)=>line(x.path,x.kind+' · '+short(x.blob_oid),btn('artifact-detail',j,'Preview','Preview '+x.path))).join(''):empty('No supported committed artifacts.'));slot.insertAdjacentHTML('beforeend','<div data-eco-preview aria-live="polite"></div>')}
    else if(op==='artifact-detail'){slot.innerHTML=section('Artifact preview','<div class="eco-detail">'+detail(result,['path','kind','commit','head_commit','stale','sha256','bytes'])+previewView(result.preview)+'</div>');
     if(result.visual_editor_supported===true){
      const toggle=document.createElement('button');toggle.type='button';toggle.className='btn';toggle.textContent='Edit diagram';toggle.setAttribute('aria-expanded','false');
      const editor=document.createElement('section');editor.className='eco-panel ae-editor';editor.hidden=true;
      toggle.onclick=()=>{if(editor.hidden){toggle.disabled=true;toggle.setAttribute('aria-expanded','true');editor.hidden=false;attachEditor(editor,result,graph=>this.request('p3_artifact_graph_review',p,{commit:result.commit,path:result.path,graph}))}};
      slot.append(toggle,editor)
     }}
    else if(op==='knowledge'){slot.innerHTML=section('Source-linked knowledge', '<div class="eco-detail">'+coverageView(result)+graphView(result)+'<h3>Relationships</h3>'+((result.edges||[]).length?result.edges.map(x=>line(x.source+' → '+x.target,(x.relation||'')+' · '+(x.evidence?.path||'')+':'+(x.evidence?.line||''),label(x.confidence))).join(''):empty('No relationships recorded.'))+'</div>')}
    else if(op==='proof-detail'){slot.innerHTML=section('Current evidence inspection','<div class="eco-detail">'+detail(result,['source_sha','tree_oid','source_digest','proof_digest','packet_digest','evidence_digest','verdict','tests_status','human_acceptance','source_rechecked','compliance_certificate'])+'</div>')}
    else{slot.innerHTML=section('Policy inspection','<div class="eco-detail">'+detail(result,['policy_digest','role','required_capabilities','max_estimated_cost_usd_micros','allow_unknown_cost','account_authorization','routing_performed'])+((result.candidates||[]).map(x=>line(x.key,(x.reasons||[]).join(' / '),label(x.eligible?'Eligible for reviewed selection':'Blocked'))).join('')||empty('No candidates.'))+'</div>')}
   }catch(e){if(this.isConnected&&seq===this.seq&&ds===this.detailSeq)slot.textContent='Inspection unavailable or no longer current. Select the exact scope and retry.'}
  }
 }
 customElements.define('hq-p3-ecosystem',EcosystemView);
 function page(kind){return '<div class="top"><div><h1>'+esc(config[kind].title)+'</h1><p class="muted">'+esc(config[kind].description)+'</p></div></div><hq-p3-ecosystem kind="'+esc(kind)+'"></hq-p3-ecosystem>'}
 class EvalGarden extends HTMLElement{
  connectedCallback(){
   this.seq=0;
   this.innerHTML=section('Offline rule comparison',`
    <p>Compare direct and guarded decisions on 15 synthetic cases. Six examples help develop rules. Nine separate cases test them.</p>
    <p class="eco-muted">No agent runs automatically. This exercise uses no project files, model calls or provider credits. Repeats check whether identical inputs produce identical results.</p>
    <div class="eco-toolbar">
     <label>Budget <select data-budget><option value="standard">Standard</option><option value="tight-budget">Tight · expose skipped cases</option></select></label>
     <label>Holdout runs <select data-repeats><option>2</option><option selected>3</option><option>4</option><option>5</option></select></label>
     <button class="btn primary" data-run>Run comparison</button>
     <button class="btn" data-garden-refresh>Reload report</button>
    </div>`)+ '<div class="eco-content" data-garden-content aria-live="polite"></div>';
   this.querySelector('[data-garden-refresh]').onclick=()=>this.load();
   this.querySelector('[data-run]').onclick=()=>this.load(true);
   this.load()
  }
  async load(fresh=false){
   const ticket=++this.seq,slot=this.querySelector('[data-garden-content]');
   const controls=this.querySelectorAll('button,select');
   const request=fresh?{action:'p3_run_garden',preset:this.querySelector('[data-budget]').value,repetitions:Number(this.querySelector('[data-repeats]').value)}:{action:'p3_eval_garden'};
   controls.forEach(c=>c.disabled=true);
   slot.textContent=fresh?'Running local rules and replaying results…':'Reading saved example…';
   try{
    const r=await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json','X-AgentHQ':'1'},body:JSON.stringify(request)});
    const d=await r.json();
    if(!r.ok||d.mode!==(fresh?'fresh_offline_fixture':'historical_offline_fixture'))throw Error('Unavailable');
    if(!this.isConnected||ticket!==this.seq)return;
    const cases=split=>'<details><summary>Inspect '+split.variants[0].cases.length+' cases</summary>'+split.variants[0].cases.map((c,i)=>
     line(c.id.replace(/^(dev|hold)-/,'').replaceAll('-',' '),split.variants.map(v=>v.id+' · '+v.cases[i].status+' ('+v.cases[i].steps+' steps)').join(' / '))).join('')+'</details>';
   const bars=s=>(s.variants||[]).map(v=>{const width=typeof v.correct==='number'&&typeof v.total==='number'&&v.total>0?Math.max(0,Math.min(100,100*v.correct/v.total)):0;return '<div class="eco-eval-row"><div><strong>'+esc(v.id)+'</strong><p class="eco-muted">'+esc(v.harness)+'</p></div><div class="eco-eval-bar"><svg viewBox="0 0 100 8" preserveAspectRatio="none" role="img" aria-label="'+esc(v.correct+' of '+v.total+' correct')+'"><rect width="100" height="8" rx="2" class="eco-eval-track"/><rect width="'+width+'" height="8" rx="2" class="eco-eval-fill '+(v.id==='candidate'?'candidate':'baseline')+'"/></svg></div><strong>'+esc(v.correct)+'/'+esc(v.total)+'</strong></div>'}).join('');
   const first=d.holdout[0];slot.innerHTML=section(fresh?'Fresh local result':'Saved example','<p>'+esc(d.preset)+' · '+d.holdout.length+' holdout run(s) · correct answers / all cases</p><p class="eco-muted">Ledger totals, tenant access and safe retries. Skipped cases count against the score.</p>')+section('Development cases',bars(d.development)+cases(d.development))+section('Holdout cases',first?bars(first)+cases(first):empty('No holdout report.'))+section('Repeated holdout checks',d.holdout.map((h,i)=>line('Repeat '+(i+1),h.variants.map(v=>v.id+' '+v.correct+'/'+v.total).join(' · '),label('Recorded'))).join('')+'<p class="eco-muted">Deterministic replay: '+esc(d.replay_match?'matched':'not matched')+'. Repeated results: '+esc(d.repeat_match?'matched':'not matched')+'.</p>')+section('Evidence boundaries','<div class="eco-detail">'+detail(d,['source_sha','report_digest','historical_execution_attested','historical_timing_verified','model_improvement_claimed'])+'</div><p>Model calls: '+esc(d.development.model_calls)+'. Provider cost: '+esc(d.development.provider_cost_usd_micros===null?'Unknown / not applicable to this offline fixture':d.development.provider_cost_usd_micros) +'. These are deterministic rule comparisons on synthetic cases, not a model-quality or speed claim.</p>');
  }catch(e){if(this.isConnected&&ticket===this.seq)slot.textContent=fresh?'Comparison failed. Check the local installation and retry.':'Saved example unavailable. Try a fresh comparison.'}finally{if(this.isConnected&&ticket===this.seq)controls.forEach(c=>c.disabled=false)}}
 }
 customElements.define('hq-p3-garden',EvalGarden);
 window.EcosystemEval=()=>'<div class="top"><div><h1>Evaluation Lab</h1></div></div><hq-p3-garden></hq-p3-garden>';
 window.HQArtifactPreview={render:previewView};
 window.EcosystemExtensions=()=>page('packages');window.EcosystemArtifacts=()=>page('artifacts');window.EcosystemProofs=()=>page('proofs');window.EcosystemRouting=()=>page('routing');window.EcosystemIntegrations=()=>page('integrations');
})();
