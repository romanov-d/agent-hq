"use strict";
/* Bundled icon and color metadata; no user SVG, URL, CSS or executable inputs. */
(() => {
 const icons={'folder':'Folder','squares-four':'App','robot':'Automation','house':'Website','gauge':'Analytics','git-branch':'Code','notebook':'Notes','books':'Library','shield-check':'Security','users':'Team','target':'Target','archive':'Archive'};
 const colors={neutral:'Graphite',blue:'Blue',teal:'Teal',green:'Green',amber:'Amber',rose:'Rose',violet:'Violet'};
 const own=(obj,key)=>Object.prototype.hasOwnProperty.call(obj,key);
 const escape=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
 const valid=p=>!!p&&Number.isSafeInteger(p.id)&&p.id>0&&typeof p.scope_token==='string'&&/^[a-f0-9]{32}$/.test(p.scope_token);
 function visual(p){
  const v=p?.visual_identity;
  return {icon:own(icons,v?.icon)?v.icon:'folder',color:own(colors,v?.color)?v.color:'neutral',
   revision:Number.isSafeInteger(v?.revision)&&v.revision>=0?v.revision:0,available:v?.available!==false};
 }
 function glyph(p,size){const v=visual(p);return '<span class="pvi-glyph" data-pvi-icon="'+v.icon+'" data-pvi-color="'+v.color+'">'+icon(v.icon,size)+'</span>'}
 function markup(p,size,cls='',editable=false){
  const v=visual(p),className=escape(cls)+' pvi-mark'+(valid(p)?' pvi-assigned':'');
  if(editable&&valid(p)&&v.available)return '<button type="button" class="'+className+' pvi-edit" data-pvi-edit="'+p.id+'" aria-haspopup="dialog" aria-label="'+escape('Change project icon for '+p.name)+'" title="Change project icon and color">'+glyph(p,size)+'</button>';
  return '<span class="'+className+'" aria-hidden="true">'+glyph(p,size)+'</span>'
 }
 function node(p,size,cls,editable=false){const t=document.createElement('template');t.innerHTML=markup(p,size,cls,editable);return t.content.firstElementChild}
 function apply(outer,p,size){
  const v=visual(p);
  if(outer.dataset.pviSignature===v.icon+':'+v.color)return;
  outer.dataset.pviSignature=v.icon+':'+v.color;
  outer.innerHTML=glyph(p,size)
 }
 let dialog=null;
 function open(p,trigger){
  if(dialog||!valid(p)||!visual(p).available)return;
  const pid=p.id,token=p.scope_token,revision=visual(p).revision;
  let selectedIcon=visual(p).icon,selectedColor=visual(p).color,saving=false;
  const validCurrent=()=>typeof S!=='undefined'&&S?.projects.some(item=>item.id===pid&&item.scope_token===token);
  const d=document.createElement('dialog');d.className='pvi-dialog';d.setAttribute('aria-labelledby','pvi-title');
  d.innerHTML='<header><div><h2 id="pvi-title">Project appearance</h2><p>'+escape(p.name)+'</p></div><button class="pvi-close" type="button" aria-label="Close">'+icon('x',18)+'</button></header><div class="pvi-preview" aria-hidden="true"></div><div><h3>Icon</h3><div class="pvi-icons" role="group" aria-label="Project icon"></div></div><div><h3>Color</h3><div class="pvi-colors" role="group" aria-label="Project color"></div></div><div class="pvi-feedback" role="status" hidden></div><footer><button class="btn" type="button" data-pvi-reset>Reset</button><span></span><button class="btn" type="button" data-pvi-cancel>Cancel</button><button class="btn primary" type="button" data-pvi-save>Save</button></footer>';
  dialog=d;document.body.append(d);
  const status=d.querySelector('.pvi-feedback');
  function message(text){status.textContent=text;status.hidden=!text}
  function update(){
   const data={visual_identity:{icon:selectedIcon,color:selectedColor}};
   d.querySelector('.pvi-preview').innerHTML=glyph(data,30);
   d.querySelector('.pvi-icons').innerHTML=Object.keys(icons).map(key=>'<button type="button" data-pvi-choice="'+key+'" aria-label="'+icons[key]+'" title="'+icons[key]+'" aria-pressed="'+(selectedIcon===key)+'">'+icon(key,21)+'</button>').join('');
   d.querySelector('.pvi-colors').innerHTML=Object.keys(colors).map(key=>'<button type="button" data-pvi-hue="'+key+'" data-pvi-color="'+key+'" title="'+colors[key]+'" aria-label="'+colors[key]+'" aria-pressed="'+(selectedColor===key)+'"><span class="pvi-swatch">'+(selectedColor===key?icon('check',13):'')+'</span></button>').join('');
   d.querySelector('[data-pvi-save]').disabled=selectedIcon===visual(p).icon&&selectedColor===visual(p).color;
  }
  function close(){if(!saving&&d.open)d.close()}
  d.addEventListener('cancel',e=>{e.preventDefault();close()});
  d.addEventListener('close',()=>{d.remove();if(dialog===d)dialog=null;if(trigger?.isConnected)trigger.focus({preventScroll:true})});
  d.addEventListener('click',async e=>{
   if(e.target===d){const box=d.getBoundingClientRect();if(e.clientX<box.left||e.clientX>box.right||e.clientY<box.top||e.clientY>box.bottom)close();return}
   if(saving)return;
   const choice=e.target.closest('[data-pvi-choice]'),hue=e.target.closest('[data-pvi-hue]');
   if(choice&&own(icons,choice.dataset.pviChoice)){selectedIcon=choice.dataset.pviChoice;message('');update();d.querySelector('[data-pvi-choice="'+selectedIcon+'"]').focus();return}
   if(hue&&own(colors,hue.dataset.pviHue)){selectedColor=hue.dataset.pviHue;message('');update();d.querySelector('[data-pvi-hue="'+selectedColor+'"]').focus();return}
   if(e.target.closest('[data-pvi-reset]')){selectedIcon='folder';selectedColor='neutral';message('');update();return}
   if(e.target.closest('[data-pvi-cancel],.pvi-close')){close();return}
   if(!e.target.closest('[data-pvi-save]'))return;
   if(!validCurrent()){message('Project changed. Close and select it again.');return}
   saving=true;d.querySelectorAll('button').forEach(b=>b.disabled=true);message('Saving…');
   try{
    const response=await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json','X-AgentHQ':'1'},
     body:JSON.stringify({action:'project_visual_set',project_id:pid,project_token:token,icon:selectedIcon,color:selectedColor,expected_revision:revision})});
    const outcome=await response.json();
    if(!response.ok||outcome.error||outcome.project_id!==pid||outcome.visual_identity?.revision!==revision+1||outcome.visual_identity.icon!==selectedIcon||outcome.visual_identity.color!==selectedColor){
      const conflict=response.status===409;if(conflict&&typeof load==='function')await load();
      message(conflict?'Changed in another window. Close and reopen to review.':'Could not save project appearance.');return;
    }
    saving=false;close();if(typeof load==='function')await load();
    if(validCurrent())document.querySelector('[data-pvi-edit="'+pid+'"]')?.focus({preventScroll:true});
   }catch(_){message('Local server unavailable. Nothing was confirmed.')}
   finally{if(d.isConnected){saving=false;d.querySelectorAll('button').forEach(b=>b.disabled=false);d.querySelector('[data-pvi-save]').disabled=selectedIcon===visual(p).icon&&selectedColor===visual(p).color}}
  });
  update();d.showModal();
  // Anchor the compact chooser to the clicked card in desktop view. On phones
  // use the bottom-sheet layout, with all controls within the viewport.
  if(trigger&&window.innerWidth>640){
   const r=trigger.getBoundingClientRect(),b=d.getBoundingClientRect();
   d.style.left=Math.max(12,Math.min(window.innerWidth-b.width-12,r.left))+'px';
   d.style.top=Math.max(12,Math.min(window.innerHeight-b.height-12,r.bottom+8))+'px';
   d.style.margin='0';
  }
  d.querySelector('[data-pvi-choice="'+selectedIcon+'"]').focus({preventScroll:true});
 }
 document.addEventListener('click',e=>{
  const button=e.target.closest('[data-pvi-edit]');if(!button)return;
  e.preventDefault();e.stopImmediatePropagation();
  const p=typeof S!=='undefined'&&S?.projects.find(x=>x.id===Number(button.dataset.pviEdit));if(p)open(p,button)
 },true);
 window.HQProjectIdentity={markup,node,apply};
})();
