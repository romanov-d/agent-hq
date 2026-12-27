"""Uncached, action-only local pages. Public shell contains no grant, owner or project data."""
from .mobile_http_assets import OWNER, DEVICE

def page(prefix, body):
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" '
            'content="width=device-width,initial-scale=1"><title>Agent HQ · Reviewed actions</title>'
            '<link rel="stylesheet" href="style.css"><script defer src="actions.js"></script></head>'
            '<body><main><a href="ui">← Back to '+('pairing' if prefix==OWNER else 'status')+'</a>'+body+
            '<output id="message" role="status" aria-live="polite"></output></main></body></html>').encode()

OWNER_HTML=page(OWNER,'''<h1>Delegate one action</h1><div class="panel"><label>Project<select id="project"></select></label>
<label>Paired device<select id="device"></select></label><label>Action<select id="item"></select></label>
<button id="inspect">Review action</button><p id="detail" class="small"></p><button id="grant" hidden>Issue one-time grant</button>
<div id="result" hidden><label>Paste this on the selected device<textarea readonly id="envelope"></textarea></label>
<button id="copy">Copy grant</button></div></div>''')
DEVICE_HTML=page(DEVICE,'''<h1>Confirm an action</h1><div class="panel"><label>One-time owner grant
<textarea id="envelope" autocomplete="off" spellcheck="false"></textarea></label><button id="inspect">Show action</button>
<p id="detail"></p><button class="primary" id="confirm" hidden>Confirm action</button></div>''')
COMMON="""'use strict';const el=id=>document.getElementById(id);let epoch=0,review=null,csrf='';
function clear(){epoch++;review=null;el('detail').textContent='';el('envelope').value='';el('message').textContent='';
 for(const id of ['result','grant','confirm'])if(el(id))el(id).hidden=true}
function visible(id){return id===epoch&&!document.hidden&&navigator.onLine}
function option(list,value,label){const o=document.createElement('option');o.value=value;o.textContent=label;list.append(o)}
async function post(path,body){const h={'X-HQ-Mobile':'1','X-HQ-CSRF':csrf},o={method:'POST',headers:h,cache:'no-store',credentials:'same-origin'};
 if(body!==undefined){h['Content-Type']='application/json';o.body=JSON.stringify(body)}
 const r=await fetch(path,o);if(!r.ok)throw Error('Denied or stale. Refresh the review.');return r.json()}
function info(v){const action=v.action;
 if(action==='cancel')return 'Cancel job #'+(v.subject??v.job_id)+' in project #'+(v.project??v.project_id)+' ('+(v.state??v.job_state)+').';
 if(action==='requeue')return 'Requeue task #'+v.subject+' in project #'+v.project+' ('+v.state+', attempt '+(v.attempt??'none')+'). No worker is launched.';
 if(action==='approve')return 'Accept verified checkpoint '+v.head+' on task #'+v.subject+', project #'+v.project+'. No merge or deploy.';
 throw Error('Unknown action')}
for(const e of ['offline','pagehide'])addEventListener(e,clear);document.addEventListener('visibilitychange',()=>{if(document.hidden)clear()});
"""
OWNER_JS=COMMON+"""
async function load(){clear();const id=epoch;const project=Number(el('project').value);el('device').replaceChildren();el('item').replaceChildren();
 const r=await post('action-options',{project_id:project});if(!visible(id))return;
 for(const d of r.devices)option(el('device'),d,'Device '+d.slice(-8));for(const i of r.items)option(el('item'),JSON.stringify(i),i.action+' #'+i.subject);
 el('inspect').disabled=!r.devices.length||!r.items.length;if(el('inspect').disabled)el('message').textContent='No eligible action or paired device.'}
const err=e=>{clear();el('message').textContent=e.message};
el('project').onchange=()=>load().catch(err);el('device').onchange=el('item').onchange=clear;
function selection(){return {project_id:Number(el('project').value),device:el('device').value,...JSON.parse(el('item').value)}}
el('inspect').onclick=async()=>{clear();const id=epoch;try{const r=await post('action-review',selection());if(!visible(id))return;
 review=r;el('detail').textContent=info(r);el('grant').hidden=false}catch(e){if(visible(id))err(e)}};
el('grant').onclick=async()=>{if(!review)return;const q={...selection(),reviewed:review,confirm:true};clear();const id=epoch;try{
 const r=await post('action-grant',q);if(!visible(id))return;el('envelope').value=JSON.stringify(r);el('result').hidden=false;
 setTimeout(()=>{if(id===epoch)clear()},Math.max(0,(r.body.expires??r.body.expires_at)*1000-Date.now()))}catch(e){if(visible(id))err(e)}};
el('copy').onclick=async()=>{try{await navigator.clipboard.writeText(el('envelope').value)}catch(_){el('envelope').select()}};
function scrub(){clear();csrf='';for(const k of ['project','device','item'])el(k).replaceChildren();el('inspect').disabled=true}
async function bootstrap(){scrub();const id=epoch;if(!visible(id))return;const token=(await post('session')).csrf;
 const r=await fetch('projects',{cache:'no-store'});if(!r.ok)throw Error('Sign in on the pairing page first.');
 const result=await r.json();if(!visible(id))return;csrf=token;for(const p of result.projects)option(el('project'),p.project_id,'Project #'+p.project_id);
 if(result.projects.length)await load()}
for(const event of ['pagehide','offline'])addEventListener(event,scrub);
document.addEventListener('visibilitychange',()=>{if(document.hidden)scrub();else bootstrap().catch(err)});
addEventListener('online',()=>bootstrap().catch(err));bootstrap().catch(err);
"""
DEVICE_JS=COMMON+"""
el('envelope').oninput=()=>{review=null;el('detail').textContent='';el('confirm').hidden=true};
el('inspect').onclick=()=>{try{const e=JSON.parse(el('envelope').value);const b=e.body;
 if(!Number.isFinite(b.expires??b.expires_at)||(b.expires??b.expires_at)*1000<=Date.now())throw Error();
 el('detail').textContent=info(b.target??b);review=e;el('confirm').hidden=false;el('message').textContent=''}catch(_){clear();el('message').textContent='Invalid or expired grant.'}};
el('confirm').onclick=async()=>{if(!review)return;const env=review;clear();const id=epoch;try{
 const r=await post('action-consume',{confirm:true,envelope:env});if(visible(id))el('message').textContent=(r.replayed?'Already recorded: ':'Recorded: ')+r.state;
 }catch(_){if(visible(id))el('message').textContent='Denied or stale. Request a new grant.'}};
"""
ASSETS={OWNER+'review-ui':('text/html; charset=utf-8',OWNER_HTML),DEVICE+'review-ui':('text/html; charset=utf-8',DEVICE_HTML),
        OWNER+'actions.js':('text/javascript; charset=utf-8',OWNER_JS.encode()),DEVICE+'actions.js':('text/javascript; charset=utf-8',DEVICE_JS.encode())}
