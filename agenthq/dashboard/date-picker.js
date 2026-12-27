"use strict";
/* Progressive date UI. The original real form controls remain the value and
 * constraint authority (YYYY-MM-DD, valueAsNumber, input/change). No API/math. */
window.HQDatePicker=(()=>{
 const DAY=86400000,lower='0001-01-01',upper='9999-12-31',entries=new WeakMap();let popup=null,queued=false,serial=0;
 const el=(tag,cls,text)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=text;return n};
 const parsed=v=>{if(typeof v!=='string'||!/^\d{4}-\d{2}-\d{2}$/.test(v)||v<lower||v>upper)return null;const n=Date.parse(v+'T00:00:00Z');return Number.isFinite(n)&&new Date(n).toISOString().slice(0,10)===v?n:null};
 const iso=n=>{try{const v=new Date(n).toISOString().slice(0,10);return parsed(v)===null?'':v}catch(_){return ''}};
 const today=()=>new Date().toISOString().slice(0,10);
 const fmt=new Intl.DateTimeFormat(undefined,{timeZone:'UTC',month:'long',year:'numeric'});
 const pretty=new Intl.DateTimeFormat(undefined,{timeZone:'UTC',day:'numeric',month:'short',year:'numeric'});
 const weekdays=['Mon','Tue','Wed','Thu','Fri','Sat','Sun'];
 function bound(source,value){const min=parsed(source.min)===null?lower:source.min,max=parsed(source.max)===null?upper:source.max;return value>=min&&value<=max}
 function month(v,offset=0){const d=new Date(parsed(v.slice(0,7)+'-01'));d.setUTCMonth(d.getUTCMonth()+offset);return iso(d.getTime())}
 function shiftDay(v,days){return iso(parsed(v)+days*DAY)}
 function monthStep(v,delta){const target=month(v,delta);if(!target)return '';const d=new Date(parsed(target));d.setUTCMonth(d.getUTCMonth()+1);const last=new Date(d.getTime()-DAY).getUTCDate();return target.slice(0,7)+'-'+String(Math.min(Number(v.slice(-2)),last)).padStart(2,'0')}
 function label(source){if(source.getAttribute('aria-label'))return source.getAttribute('aria-label');const l=source.labels?.[0];if(l){const copy=l.cloneNode(true);copy.querySelectorAll('input,button,.hq-date-error').forEach(x=>x.remove());const text=copy.textContent.trim();if(text)return text}return 'Date'}
 function button(title,handler,cls='btn'){const b=el('button',cls,title);b.type='button';b.onclick=handler;return b}
 function sync(source){
  const record=entries.get(source);if(!record)return;
  const v=parsed(source.value)===null?'':pretty.format(parsed(source.value));
  if(record.value.textContent!==(v||'Choose date'))record.value.textContent=v||'Choose date';
  record.button.setAttribute('aria-label',record.label+': '+(v||'Choose date'));
  const disabled=source.disabled||source.readOnly;if(record.button.disabled!==disabled)record.button.disabled=disabled;
 }
 function attach(source){
  if(entries.has(source)){sync(source);return}
  const title=label(source),id='hq-date-error-'+(++serial),wrap=el('span','hq-date-control'),trigger=button('',()=>open(source),'hq-date-trigger btn');
  const value=el('span','hq-date-value'),mark=el('span','hq-date-icon');mark.setAttribute('aria-hidden','true');
  if(typeof icon==='function')mark.innerHTML=icon('calendar',17);else mark.textContent='◷';trigger.append(mark,value);
  trigger.setAttribute('aria-haspopup','dialog');trigger.setAttribute('aria-describedby',id);
  const error=el('small','hq-date-error');error.id=id;error.hidden=true;error.setAttribute('role','status');
  wrap.append(trigger,error);source.after(wrap);
  source.classList.add('hq-date-native');source.tabIndex=-1;source.setAttribute('aria-hidden','true');
  entries.set(source,{label:title,value,button:trigger,error});
  const updated=()=>{sync(source);error.hidden=true;trigger.removeAttribute('aria-invalid')};
  source.addEventListener('input',updated);source.addEventListener('change',updated);
  source.addEventListener('invalid',e=>{e.preventDefault();error.textContent=source.validationMessage;error.hidden=false;trigger.setAttribute('aria-invalid','true');queueMicrotask(()=>{if(trigger.isConnected)trigger.focus({preventScroll:true})})});
  sync(source);
 }
 function refresh(){
  queued=false;if(popup&&popup.sources.some(s=>!s.isConnected||s.disabled||s.readOnly))dismiss(false);
  document.querySelectorAll('input[type=date]').forEach(attach);
 }
 function schedule(){if(!queued){queued=true;queueMicrotask(refresh)}}
 function grouped(source){
  // Only the existing, actual two-date forms are ranges. Any independent
  // date (including inside a deal modal) stays a single-date control.
  const peers=source.form?[...source.form.querySelectorAll('input[type=date]')]:[];
  return peers.length===2&&peers.includes(source)?peers:[source]
 }
 function validDraft(st){
  const values=st.texts.map(i=>i.value.trim());
  for(let i=0;i<values.length;i++){const v=values[i],source=st.sources[i];
   if(!v){if(source.required)return {error:'Select '+st.names[i]+'.',index:i};continue}
   const clone=source.cloneNode();clone.value=v;
   if(parsed(v)===null||clone.value!==v||!clone.validity.valid)return {error:'Enter a valid '+st.names[i]+' within its allowed dates (YYYY-MM-DD).',index:i};
  }
  if(values.length===2&&values[0]&&values[1]&&values[0]>values[1])return {error:'The end date cannot be before the start date.',index:1};
  return {values}
 }
 function dismiss(restore=true){
  const st=popup;if(!st)return;popup=null;st.dialog.close();st.dialog.remove();
  if(restore&&st.origin?.isConnected)st.origin.focus({preventScroll:true})
 }
 function apply(){
  const st=popup;if(!st)return;if(st.sources.some(s=>!s.isConnected||s.disabled||s.readOnly)){dismiss(false);return}
  const check=validDraft(st);if(check.error){st.message.textContent=check.error;st.texts[check.index].focus();return}
  const updates=st.sources.map((source,i)=>({source,value:check.values[i],changed:source.value!==check.values[i]}));
  for(const {source,value} of updates)source.value=value;
  dismiss();
  // Assign the complete range first. Existing page filters calculate only
  // on their own Apply; drawer single-date onchange saves exactly once.
  for(const {source,changed} of updates){if(changed&&source.isConnected)source.dispatchEvent(new Event('input',{bubbles:true}))}
  for(const {source,changed} of updates){if(changed&&source.isConnected)source.dispatchEvent(new Event('change',{bubbles:true}))}
  for(const {source} of updates)if(source.isConnected)sync(source);
 }
 function setCursor(st,v){if(parsed(v)===null)return;st.cursor=v;st.month=month(v)}
 function chooseDay(st,v){
  if(!bound(st.sources[st.active],v))return;
  if(st.texts.length===1){st.texts[0].value=v}
  else if(st.active===0){st.texts[0].value=v;if(st.texts[1].value&&st.texts[1].value<v)st.texts[1].value='';st.active=1}
  else{if(st.texts[0].value&&v<st.texts[0].value){st.texts[1].value=st.texts[0].value;st.texts[0].value=v}else st.texts[1].value=v}
  st.message.textContent='';setCursor(st,v);render(st,true)
 }
 function preset(st,period){
  const now=today(),d=new Date(parsed(now));let a=now,b=now;
  if(period==='week'){a=shiftDay(now,-((d.getUTCDay()+6)%7));b=shiftDay(a,6)}
  if(['month','quarter','half-year','year'].includes(period)){
   const count={month:1,quarter:3,'half-year':6,year:12}[period],start=Math.floor(d.getUTCMonth()/count)*count;
   d.setUTCDate(1);d.setUTCMonth(start);a=iso(d.getTime());d.setUTCMonth(start+count);b=iso(d.getTime()-DAY)
  }
  st.texts[0].value=a;if(st.texts.length===2)st.texts[1].value=b;
  st.message.textContent='';setCursor(st,a);render(st)
 }
 function render(st,focus=false){
  if(popup!==st)return;
  st.texts.forEach((x,i)=>x.classList.toggle('active',i===st.active));
  st.heading.textContent=fmt.format(parsed(st.month));
  st.prev.disabled=!month(st.month,-1);st.next.disabled=!month(st.month,1);
  st.grid.replaceChildren();for(const w of weekdays)st.grid.append(el('span','hq-date-weekday',w));
  const m=parsed(st.month),offset=(new Date(m).getUTCDay()+6)%7,first=m-offset*DAY;
  const start=st.texts[0].value,end=st.texts.length===2?st.texts[1].value:start;
  for(let i=0;i<42;i++){
   const v=iso(first+i*DAY);if(!v){st.grid.append(el('span','hq-date-day-empty'));continue}
   const b=button(String(Number(v.slice(-2))),()=>chooseDay(st,v),'hq-date-day');
   b.dataset.date=v;b.setAttribute('aria-label',v);b.disabled=!bound(st.sources[st.active],v);
   b.tabIndex=v===st.cursor&&!b.disabled?0:-1;
   if(v.slice(0,7)!==st.month.slice(0,7))b.classList.add('outside');
   if(v===today())b.setAttribute('aria-current','date');
   if(v===start||v===end){b.classList.add('selected');b.setAttribute('aria-pressed','true')}
   else{b.setAttribute('aria-pressed','false');if(start&&end&&v>start&&v<end)b.classList.add('between')}
   st.grid.append(b)
  }
  let chosen=st.grid.querySelector('[tabindex="0"]');if(!chosen){chosen=st.grid.querySelector('button:not(:disabled)');if(chosen)chosen.tabIndex=0}
  if(focus)chosen?.focus({preventScroll:true});
 }
 function open(source){
  refresh();if(source.disabled||source.readOnly||!source.isConnected)return;
  if(popup)dismiss(false);
  const sources=grouped(source),index=sources.indexOf(source);sources.forEach(attach);
  if(sources.some(s=>s.disabled||s.readOnly))return; // don't edit a locked counterpart
  const dialog=el('dialog','hq-date-popup');dialog.setAttribute('aria-labelledby','hq-date-picker-title');dialog.setAttribute('aria-modal','true');
  const head=el('div','hq-date-head'),title=el('h2','','');title.id='hq-date-picker-title';title.textContent=sources.length===2?'Select date range':'Select date';
  head.append(title,button('Close',()=>dismiss(),'btn hq-date-close'));dialog.append(head);
  const note=el('p','hq-date-note',sources.length===2?'Calendar dates · UTC · inclusive endpoints':'Calendar date · UTC');dialog.append(note);
  const dates=el('div','hq-date-endpoints'),names=sources.map(s=>entries.get(s).label);
  const texts=sources.map((s,i)=>{const l=el('label','hq-date-field',sources.length===2?(i===0?'Start date':'End date'):names[i]),inp=el('input');
   inp.type='text';inp.inputMode='numeric';inp.maxLength=10;inp.autocomplete='off';inp.placeholder='YYYY-MM-DD';inp.value=s.value;l.append(inp);dates.append(l);return inp});
  dialog.append(dates);const presets=el('div','hq-date-presets');
  const move=el('div','hq-date-month'),heading=el('strong','',''),grid=el('div','hq-date-grid');grid.setAttribute('role','group');grid.setAttribute('aria-label','Calendar days');
  const message=el('div','hq-date-message');message.setAttribute('role','status');message.setAttribute('aria-live','polite');
  const value=parsed(sources[index].value)!==null?sources[index].value:parsed(sources[0].value)!==null?sources[0].value:today();
  const st={dialog,sources,texts,names,origin:entries.get(source).button,active:index,month:month(value),cursor:value,heading,grid,message};
  popup=st;
  const periods=sources.length===2?[['day','Today'],['week','Week'],['month','Month'],['quarter','Quarter'],['half-year','Half-year'],['year','Year']]:[['day','Today']];
  for(const [key,name] of periods){const b=button(name,()=>preset(st,key),'btn hq-date-preset');b.title=key==='day'?'Today (UTC)':'Current calendar '+key+' (UTC)';presets.append(b)}
  if(sources.length===2)presets.append(button('Same day',()=>{const v=texts[0].value||texts[1].value||today();texts[0].value=v;texts[1].value=v;setCursor(st,v);render(st)},'btn hq-date-preset'));
  dialog.append(presets);
  const prev=button('‹',()=>{const v=month(st.month,-1);if(v){setCursor(st,v);render(st)}},'btn hq-date-arrow');prev.setAttribute('aria-label','Previous month');
  const next=button('›',()=>{const v=month(st.month,1);if(v){setCursor(st,v);render(st)}},'btn hq-date-arrow');next.setAttribute('aria-label','Next month');
  st.prev=prev;st.next=next;move.append(prev,heading,next);dialog.append(move,grid,message);
  const actions=el('div','hq-date-actions');
  for(const [i,s] of sources.entries())if(!s.required)actions.append(button(sources.length===1?'Clear':i===0?'Clear start':'Clear end',()=>{texts[i].value='';render(st)},'btn'));
  actions.append(button('Cancel',()=>dismiss(),'btn'),button('Apply',apply,'btn primary'));dialog.append(actions);
  texts.forEach((inp,i)=>{
   inp.addEventListener('focus',()=>{st.active=i;if(parsed(inp.value)!==null)setCursor(st,inp.value);render(st)});
   inp.addEventListener('input',()=>{st.message.textContent='';if(parsed(inp.value)!==null)setCursor(st,inp.value);render(st)})
  });
  dialog.addEventListener('cancel',e=>{e.preventDefault();dismiss()});
  document.body.append(dialog);dialog.showModal();render(st);texts[index].focus();
 }
 // Capture before drawer/navigation shortcut handlers: a nested date dialog
 // inside a drawer or Add deal modal is its own top-layer focus scope.
 document.addEventListener('keydown',e=>{
  const st=popup;if(!st||!st.dialog.contains(e.target))return;
  if(e.key==='Escape'){e.preventDefault();e.stopImmediatePropagation();dismiss();return}
  if(e.key==='Tab'){
   const items=[...st.dialog.querySelectorAll('button:not([disabled]),input:not([disabled])')].filter(x=>x.tabIndex>=0),i=items.indexOf(document.activeElement);
   if(items.length){e.preventDefault();e.stopImmediatePropagation();items[(i+(e.shiftKey?items.length-1:1)+items.length)%items.length].focus({preventScroll:true})}return
  }
  if(e.target.matches('.hq-date-day')&&['ArrowLeft','ArrowRight','ArrowUp','ArrowDown','Home','End','PageUp','PageDown'].includes(e.key)){
   e.preventDefault();e.stopImmediatePropagation();const v=e.target.dataset.date,weekday=(new Date(parsed(v)).getUTCDay()+6)%7;
   const delta={ArrowLeft:-1,ArrowRight:1,ArrowUp:-7,ArrowDown:7,Home:-weekday,End:6-weekday}[e.key];
   let next=delta===undefined?monthStep(v,e.key==='PageUp'?-1:1):shiftDay(v,delta);
   if(next&&bound(st.sources[st.active],next)){setCursor(st,next);render(st,true)}
  }
 },true);
 const observer=new MutationObserver(schedule);observer.observe(document.body,{childList:true,subtree:true,attributes:true,attributeFilter:['disabled','readonly','min','max','required','value']});
 document.addEventListener('input',e=>{if(e.target.matches('input[type=date]'))sync(e.target)});
 queueMicrotask(refresh);
 return {focus(source){if(!source)return;attach(source);entries.get(source).button.focus({preventScroll:true})},refresh};
})();
