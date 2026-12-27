'use strict';
/* Optional private synthetic-fixture trace. Native Playwright Trace Viewer only;
 * the QA report/exit criteria remain governed by journey-proof.cjs. */
const fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto');
const MAX_ZIP=16*1024*1024,MAX_WORK=48*1024*1024,MAX_FILES=1024,TRACE_MS=6000;
const digest=b=>crypto.createHash('sha256').update(b).digest('hex');
function bounded(promise){let timer;return Promise.race([promise,new Promise((_,no)=>timer=setTimeout(()=>no(Error('trace timeout')),TRACE_MS))]).finally(()=>clearTimeout(timer))}
// Soft temporary-directory monitor, not an OS disk quota. All retained bytes
// have a hard cap and the owning process has a separate bounded lifetime.
function underBudget(root){let n=0,bytes=0;const work=[root];while(work.length){const file=work.pop(),st=fs.lstatSync(file);if(++n>MAX_FILES||st.isSymbolicLink())return false;if(st.isDirectory()){for(const name of fs.readdirSync(file))work.push(path.join(file,name))}else if(st.isFile())bytes+=st.size;else return false;if(bytes>MAX_WORK)return false}return true}
class PrivateTrace{
 constructor(out){this.out=out;this.work=path.join(out,'trace-work');this.zip=path.join(out,'trace.zip');this.reason='not_started';this.started=false;this.stopPromise=null;this.timer=null;fs.mkdirSync(this.work,{mode:0o700})}
 async start(context){this.context=context;if(!context.tracing?.start||!context.tracing?.stop){this.reason='trace_unsupported';return}try{await bounded(context.tracing.start({screenshots:true,snapshots:true,sources:false}));this.started=true;this.reason=null;this.timer=setInterval(()=>{try{if(underBudget(this.work))return}catch{}this.reason='temporary_budget';this.stop(false)},150);this.timer.unref?.()}catch{this.reason='trace_start_failed'}}
 stop(retain=true){if(this.timer){clearInterval(this.timer);this.timer=null}if(!this.started)return Promise.resolve();if(this.stopPromise)return this.stopPromise;this.stopPromise=bounded(Promise.resolve().then(()=>this.context.tracing.stop(retain?{path:this.zip}:undefined))).catch(()=>{this.reason=this.reason||'trace_stop_failed'});return this.stopPromise}
 async finish(){await this.stop(this.reason===null)}
 persist(report,reportHash,cleanup){let artifact=null;try{
   if(!cleanup||!['pass','fail'].includes(report.status))this.reason='journey_unobserved';
   if(this.reason===null){const st=fs.lstatSync(this.zip);if(!st.isFile()||st.isSymbolicLink()||st.nlink!==1||st.size<22||st.size>MAX_ZIP){this.reason='artifact_budget_or_invalid'}else{fs.chmodSync(this.zip,0o600);const bytes=fs.readFileSync(this.zip);if(bytes.length!==st.size||!bytes.subarray(0,4).equals(Buffer.from([0x50,0x4b,0x03,0x04])))this.reason='artifact_budget_or_invalid';else artifact={file:'trace.zip',bytes:bytes.length,sha256:digest(bytes)}}}
  }catch{this.reason=this.reason||'artifact_budget_or_invalid'}
  // Only directories/files created by this opt-in invocation; never follow a
  // user path or remove anything before browser cleanup was confirmed.
  if(cleanup){try{fs.rmSync(this.work,{recursive:true,force:true})}catch{this.reason=this.reason||'trace_cleanup_failed';artifact=null}if(this.reason!==null)try{fs.rmSync(this.zip,{force:true})}catch{this.reason='trace_cleanup_failed'}}
  const sidecar={schema:'agenthq.journey.native-trace/1',case_id:report.case_id,scenario_sha256:report.scenario_sha256,manifest_sha256:report.manifest_sha256,report_sha256:reportHash,status:artifact&&this.reason===null?'recorded':'incomplete',browser:report.browser};
  if(sidecar.status==='recorded')sidecar.artifact=artifact;else sidecar.reason=this.reason||'trace_unavailable';
  fs.writeFileSync(path.join(this.out,'native-trace.json'),JSON.stringify(sidecar,null,2)+'\n',{flag:'wx',mode:0o600});return sidecar;
 }
}
module.exports={PrivateTrace,MAX_ZIP,underBudget};
