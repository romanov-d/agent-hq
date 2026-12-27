"use strict";
/* All page modules have registered their handlers before the first render. */
initializeShell();
load();
// Analytical snapshots remain stable until the user changes period or refreshes.
const projectSnapshotOpen=()=>typeof projectWorkspaceLocation==='function'&&['analytics','materials'].includes(projectWorkspaceLocation()?.tab);
const pickerDialogOpen=()=>window.HQPicker?.isOpen?.()===true;
setInterval(()=>{if(!['Missions','Skills','Rules library','Crash Lab','Security Gate','Visual Proof'].includes(view)&&!projectSnapshotOpen()&&!loading&&!open&&!mobileMenuOpen&&!document.hidden&&!pickerDialogOpen()&&!document.activeElement.matches('input,textarea,select,button,a[role=tab],[contenteditable=true]'))load()},20000);

// An open task inspector keeps updating, including after a worker row was
// clicked. Do not disturb a dialog/selector or steal keyboard focus.
setInterval(async()=>{
  if(view!=='Missions'||loading||open||mobileMenuOpen||document.hidden||requeuePending||pickerDialogOpen())return;
  const focused=document.activeElement;
  if(focused?.matches('input,textarea,select,[contenteditable=true]'))return;
  const attrs=['data-mtask','data-worker-task','data-plan-node','data-inspect-attempt','data-run-summary','data-run-export','data-requeue','data-mission-refresh','data-all-events'];
  const attr=attrs.find(k=>focused?.hasAttribute(k));
  if(focused?.matches('button,a')&&!attr)return;
  const value=attr&&focused.getAttribute(attr);
  await load();
  if(attr&&document.activeElement===document.body){
    const same=[...document.querySelectorAll('['+attr+']')].find(el=>el.getAttribute(attr)===value);
    same?.focus({preventScroll:true});
  }
},5000);
