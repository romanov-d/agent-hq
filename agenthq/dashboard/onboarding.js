(() => {
'use strict';
const by=id=>document.getElementById(id), dialog=by('agent-onboarding'), content=by('ao-content'), next=by('ao-next'), close=by('ao-close');
const key='agent-hq.onboarding.2'; let busy=false, state=null, plan=null, checks=[];
const E=(tag,text='')=>{const el=document.createElement(tag);el.textContent=text;return el;};
const post=payload=>request({method:'POST',body:JSON.stringify(payload)});
async function request(extra={}){
  const res=await fetch('/api/onboarding',{headers:{'X-AgentHQ':'1','Content-Type':'application/json'},...extra});
  const data=await res.json();if(!res.ok)throw Error(data.error||'Setup is unavailable');return data;
}
function toggle(section,label,apply,checked=false){
  const field=E('label'), box=E('input');box.type='checkbox';box.checked=checked;
  field.append(box,E('span',label));section.append(field);checks.push({box,apply});return box;
}
function form(s){
  const P=s.providers;checks=[];content.replaceChildren();
  for(const name of ['codex','claude']){
    const p=P[name], title=name==='codex'?'Codex':'Claude', section=E('section');
    section.append(E('strong',title),E('small',p.cli?'CLI detected':p.detected?'Local configuration detected, CLI unavailable':'Not detected'));
    if(name==='codex'&&p.can_setup){
      toggle(section,p.existing?'Remove owned MCP & hooks':'Connect MCP & hooks',o=>o.codex=p.existing?'disconnect':'connect',!p.existing);
    }else if(name==='codex'&&p.registered===true){section.append(E('small','MCP already registered; managed separately.'));}
    else if(name==='codex'&&p.registered===null){section.append(E('small','Cannot verify current configuration. No setup changes offered.'));}
    else if(name==='claude'){section.append(E('small','MCP & lifecycle hooks unavailable in this build.'));}
    if(!p.managed&&(p.connected||(p.detected&&(name==='codex'||p.cli)))){
      toggle(section,p.connected?'Disconnect usage limits':'Connect usage limits',o=>(o.limits??={})[name]=!p.connected,!p.connected&&p.cli);
    }else if(p.managed){section.append(E('small','Usage connection managed by the host.'));}
    content.append(section);
  }
  if(s.project_memory&&s.projects.length){
    const sec=E('section');sec.append(E('strong','Project memory'));
    const picker=E('select');picker.setAttribute('aria-label','Project');const none=E('option','Choose project');none.value='';picker.append(none);
    for(const p of s.projects){const opt=E('option',p.name);opt.value=String(p.id);picker.append(opt);}
    const file=E('select');file.setAttribute('aria-label','Agent instructions');for(const f of ['AGENTS.md','CLAUDE.md'])file.append(E('option',f));
    const op=E('select');op.setAttribute('aria-label','Memory action');for(const a of ['install','uninstall'])op.append(E('option',a));
    sec.append(picker,file,op);
    toggle(sec,'Update only selected project',o=>{const p=s.projects.find(p=>String(p.id)===picker.value);if(!p)throw Error('Choose a project for memory.');o.memory={id:p.id,token:p.token,file:file.value,operation:op.value};});
    content.append(sec);
  }
  content.append(E('small','Autostart is managed by the desktop app. No login items change here.'));
  next.hidden=false;next.textContent='Review';close.textContent='Not now';plan=null;
}
async function open(initial){
  if(!dialog.open)dialog.showModal();
  next.hidden=true;content.replaceChildren(E('p','Detecting local agents…'));close.textContent='Not now';
  try{state=initial?.providers?initial:await request();if(dialog.open)form(state);}catch(e){content.replaceChildren(E('p',e.message));}
}
const finish=()=>{if(busy)return;try{localStorage.setItem(key,'1');}catch(_){}dialog.close();};
close.onclick=finish;dialog.addEventListener('cancel',e=>{e.preventDefault();finish();});
next.onclick=async()=>{
  if(busy)return;
  busy=true;next.disabled=close.disabled=true;
  try{
    if(!plan){
      const selected={};for(const item of checks)if(item.box.checked)item.apply(selected);
      if(!Object.keys(selected).length)throw Error('Select at least one action.');
      plan=await post({operation:'preview',selected});
      content.replaceChildren(...plan.items.map(x=>E('p',x)));
      if(plan.excerpt){const d=E('details');d.append(E('summary','Review managed guidance'),E('pre',plan.excerpt));content.append(d);}
      next.textContent='Confirm changes';close.textContent='Cancel';
    }else{
      const data=await post({operation:'apply',review:plan.review,consent:true});
      content.replaceChildren(...data.results.map(x=>E('p',x.name+': '+(x.ok?'Completed':'Could not complete; review again'))));
      if(data.results.some(x=>x.name==='Codex MCP & hooks'&&x.ok))content.append(E('small','If connected, restart Codex and confirm hook trust there.'));
      next.hidden=true;close.textContent='Done';plan=null;document.dispatchEvent(new Event('agenthq:onboarding-changed'));
    }
  }catch(e){content.append(E('p',e.message));if(plan){next.hidden=true;close.textContent='Close';plan=null;}}
  finally{busy=false;next.disabled=close.disabled=false;}
};
document.addEventListener('click',e=>{if(e.target.closest?.('#agent-setup'))open();});
try{if(!localStorage.getItem(key))request().then(s=>{if(s.autoprompt&&!dialog.open)open(s);}).catch(()=>{});}catch(_){}
})();
