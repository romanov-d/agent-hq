#!/usr/bin/env node
'use strict';
/* Deterministic reviewed fixture interaction. No external browsing or arbitrary JS. */
const fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto');
const ROOT=path.resolve(__dirname,'..'),IDS=/^[a-z0-9][a-z0-9-]{0,63}$/,TEST_ID=/^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/;
const FILE=/^[A-Za-z0-9_][A-Za-z0-9_.-]*(?:\/[A-Za-z0-9_][A-Za-z0-9_.-]*)*$/;
const SCHEMA='agenthq.journey/1',NATIVE='agenthq.journey.native/1',REPORT='agenthq.journey.native-report/1',SOURCE='committed_static_journey_bundle';
const ROLES=['button','textbox','radio','checkbox','switch','status','heading','link','tab','combobox'];
const ACTIONS=['click','fill','press','expect'],ASSERTIONS=['text','value','visible','checked','focused'],KEYS=['Tab','Shift+Tab','Enter','Space','Escape'];
const INCIDENTS=['requests','blocked','failed_requests','http_errors','console_errors','page_errors','dialogs','downloads','popups'];
const EXT=['.html','.htm','.css','.js','.mjs','.json','.svg','.png','.jpg','.jpeg','.webp','.woff','.woff2'];
const sha256=x=>crypto.createHash('sha256').update(x).digest('hex');
const MAX_REQUESTS=128,INTERACTION_MS=15000,STEP_MS=2000;
class JourneyError extends Error{}
function need(ok,msg){if(!ok)throw new JourneyError(msg)}
function exact(value,fields){need(value&&typeof value==='object'&&!Array.isArray(value)&&Object.keys(value).sort().join('\0')===[...fields].sort().join('\0'),'Unsupported journey fields')}
function text(v,n,nonempty=false){return typeof v==='string'&&[...v].length<=n&&(!nonempty||v.trim())&&!/[\p{C}\p{Zl}\p{Zp}]/u.test(v)}
function profile(c){exact(c,['browser','width','height','theme']);need(['chromium','webkit'].includes(c.browser)&&['light','dark'].includes(c.theme)&&Number.isInteger(c.width)&&c.width>=320&&c.width<=1920&&Number.isInteger(c.height)&&c.height>=320&&c.height<=1800,'Invalid browser profile');return `${c.browser}-${c.width}x${c.height}-${c.theme}`}
function target(t){if(t&&Object.keys(t).length===1&&Object.hasOwn(t,'test_id')){exact(t,['test_id']);need(typeof t.test_id==='string'&&TEST_ID.test(t.test_id),'Invalid test id')}else{exact(t,['role','name']);need(ROLES.includes(t.role)&&text(t.name,100,true),'Invalid exact named role')}}
function validateJourney(s){
 exact(s,['schema','scenario_id','entry','files','matrix','steps']);need(s.schema===SCHEMA&&typeof s.scenario_id==='string'&&IDS.test(s.scenario_id),'Invalid journey schema');
 need(Array.isArray(s.files)&&s.files.length>0&&s.files.length<=64&&new Set(s.files).size===s.files.length&&s.files.every(f=>typeof f==='string'&&f.length<=200&&FILE.test(f)&&EXT.includes(path.extname(f).toLowerCase())&&!/secret|credential|token|password/i.test(f)),'Invalid reviewed bundle');
 need(s.files.includes(s.entry)&&['.html','.htm'].includes(path.extname(s.entry).toLowerCase()),'Invalid fixture entry');need(Array.isArray(s.matrix)&&s.matrix.length>0&&s.matrix.length<=2,'Invalid matrix');const profiles=s.matrix.map(profile);need(new Set(profiles).size===profiles.length,'Duplicate profile');
 need(Array.isArray(s.steps)&&s.steps.length>0&&s.steps.length<=8,'Invalid step list');const ids=new Set(),actions=new Set();
 for(const row of s.steps){need(row&&ACTIONS.includes(row.action),'Invalid action');const extra={click:[],fill:['value'],press:['key'],expect:['assertion','value']}[row.action];exact(row,['id','action','target',...extra]);need(typeof row.id==='string'&&IDS.test(row.id)&&!ids.has(row.id),'Invalid step ID');ids.add(row.id);actions.add(row.action);target(row.target);
  if(row.action==='fill')need(text(row.value,80)&&(!row.target.role||row.target.role==='textbox'),'Only a literal fixture text field may be filled');
  if(row.action==='press')need(KEYS.includes(row.key),'Unsupported key');
  if(row.action==='expect')need(ASSERTIONS.includes(row.assertion)&&(['text','value'].includes(row.assertion)?text(row.value,160):typeof row.value==='boolean'),'Invalid expectation');
 }
 need(actions.has('expect')&&['click','fill','press'].some(a=>actions.has(a)),'Interaction and assertion required');return s;
}
function validate(spec){
 exact(spec,['schema','url','journey','case_id','scenario_sha256']);need(spec.schema===NATIVE&&typeof spec.scenario_sha256==='string'&&/^[a-f0-9]{64}$/.test(spec.scenario_sha256),'Invalid native journey envelope');const j=validateJourney(spec.journey);
 need(typeof spec.url==='string'&&/^http:\/\/127\.0\.0\.1:[0-9]+\/[A-Za-z0-9_./-]+$/.test(spec.url),'Only an assigned loopback fixture URL is supported');let url;try{url=new URL(spec.url)}catch{throw new JourneyError('Invalid fixture URL')}
 need(url.protocol==='http:'&&url.hostname==='127.0.0.1'&&url.port&&+url.port>=1024&&url.pathname==='/'+j.entry&&!url.username&&!url.password&&!url.search&&!url.hash&&url.href===spec.url,'Fixture URL must match entry');
 const c=j.matrix.find(x=>profile(x)===spec.case_id);need(c,'Unknown browser case');return {spec,j,c,url};
}
function readManifest(file){const st=fs.lstatSync(file);need(st.isFile()&&!st.isSymbolicLink()&&st.size<=64*1024,'Small regular manifest required');const raw=fs.readFileSync(file);return {...validate(JSON.parse(raw.toString('utf8'))),sha:sha256(raw)}}
function packageInfo(){try{const override=process.env.PLAYWRIGHT_MODULE;if(override&&!path.isAbsolute(override))return null;const loc=override?require.resolve(override):require.resolve('playwright',{paths:[ROOT]});const mod=require(loc);let dir=path.dirname(loc),ver=null;for(let i=0;i<5;i++){try{const pkg=JSON.parse(fs.readFileSync(path.join(dir,'package.json'),'utf8'));if(pkg.name==='playwright'){ver=pkg.version;break}}catch{}const p=path.dirname(dir);if(p===dir)break;dir=p}return {mod,version:ver}}catch{return null}}
function writeNew(dir,name,data){fs.writeFileSync(path.join(dir,name),data,{flag:'wx',mode:0o600})}
function signature(row){const out={id:row.id,action:row.action};if(row.action==='expect')out.assertion=row.assertion;return out}
function rowFailure(row,kind){return {...signature(row),status:'fail',failure_class:kind,...(row.action==='expect'?{matched:false}:{})}}
function rowPass(row){return {...signature(row),status:'pass',...(row.action==='expect'?{matched:true}:{})}}
function locator(page,t){return t.test_id!==undefined?page.getByTestId(t.test_id):page.getByRole(t.role,{name:t.name,exact:true})}
function remaining(deadline){const n=deadline-Date.now();if(n<=0)throw new JourneyError('Interaction deadline');return n}
async function bounded(promise,deadline){let timer;try{return await Promise.race([promise,new Promise((_,no)=>timer=setTimeout(()=>no(new JourneyError('Bounded operation timed out')),remaining(deadline)))])}finally{clearTimeout(timer)}}
async function pause(deadline){const ms=deadline-Date.now();if(ms>0)await new Promise(r=>setTimeout(r,Math.min(ms,60)))}
// Only fixed DOM probes, not manifest JS. The runtime never reads or fills
// password/file/etc. inputs and no literal observed value is written to report.
async function plainField(l,deadline){return await bounded(l.evaluate(el=>el instanceof HTMLTextAreaElement||el instanceof HTMLInputElement&&['text','search'].includes(el.type)),deadline)}
async function focused(l,deadline){return await bounded(l.evaluate(el=>el===document.activeElement),deadline)}
async function find(l,deadline){const n=await bounded(l.count(),deadline);return n===1}
async function waitUsable(l,deadline){while(true){const remain=deadline-Date.now();if(remain<=0)return false;const probeDeadline=Math.min(deadline,Date.now()+500);if(await find(l,probeDeadline)&&await bounded(l.isVisible(),probeDeadline)&&await bounded(l.isEnabled(),probeDeadline))return true;if(deadline-Date.now()<80)return false;await pause(deadline)}}
async function observe(l,row,deadline){
 if(row.assertion==='visible')return await bounded(l.isVisible(),deadline);
 if(row.assertion==='focused')return await focused(l,deadline);
 if(row.assertion==='checked')return await bounded(l.isChecked({timeout:Math.max(1,remaining(deadline))}),deadline);
 if(row.assertion==='value'){
  if(!await plainField(l,deadline))throw new JourneyError('Unsupported fixture field');
  return await bounded(l.inputValue({timeout:Math.max(1,remaining(deadline))}),deadline);
 }
 return (await bounded(l.innerText({timeout:Math.max(1,remaining(deadline))}),deadline)).trim();
}
async function step(page,row,globalDeadline){
 const stepDeadline=Date.now()+STEP_MS,deadline=Math.min(globalDeadline,stepDeadline),l=locator(page,row.target);
 const observedFailure=kind=>{if(deadline<stepDeadline)throw new JourneyError('Interaction budget exhausted');return rowFailure(row,kind)};
 if(row.action==='expect'){
  let measured=false;
  while(true){
   if(deadline-Date.now()<=0)return observedFailure(measured?'assertion_mismatch':'target_unavailable');
   const probeDeadline=Math.min(deadline,Date.now()+500);
   const unique=await find(l,probeDeadline);
   const available=unique&&(row.assertion==='visible'||await bounded(l.isVisible(),probeDeadline));
   // Last responsive observation, never assume a vanished target is a mismatch.
   measured=!!available;
   if(available){const value=await observe(l,row,probeDeadline);if(value===row.value)return rowPass(row)}
   if(deadline-Date.now()<80)return observedFailure(measured?'assertion_mismatch':'target_unavailable');
   await pause(deadline);
  }
 }
 if(!await waitUsable(l,deadline))return observedFailure('target_unavailable');
 if(row.action==='click'){await bounded(l.click({timeout:remaining(deadline)}),deadline)}
 else if(row.action==='fill'){
  if(!await plainField(l,deadline))throw new JourneyError('Unsupported fixture field');
  await bounded(l.fill(row.value,{timeout:remaining(deadline)}),deadline);
 }else if(row.action==='press'){
  if(!await focused(l,deadline))return rowFailure(row,'interaction_blocked');
  await bounded(page.keyboard.press(row.key),deadline);
 }
 return rowPass(row);
}
async function run(manifestFile,out,{allowExecute=false,privateTrace=false}={}){
 need(allowExecute===true,'Explicit --allow-execute required for trusted static fixtures');const {spec,j,c,url,sha}=readManifest(manifestFile);
 if(privateTrace===true){const parent=path.dirname(out),st=fs.lstatSync(parent);need(path.isAbsolute(out)&&path.resolve(out)===out&&fs.realpathSync(parent)===parent&&st.isDirectory()&&!st.isSymbolicLink()&&st.uid===process.getuid()&&!(st.mode&0o077),'Private trace requires a canonical owner-only parent directory');for(let p=parent;;p=path.dirname(p)){need(!fs.existsSync(path.join(p,'.git')),'Private trace output must be outside Git repositories');if(path.dirname(p)===p)break}}
 fs.mkdirSync(out,{mode:0o700});
 const report={schema:REPORT,source:SOURCE,manifest_sha256:sha,scenario_id:j.scenario_id,scenario_sha256:spec.scenario_sha256,case_id:spec.case_id,browser:{name:c.browser},viewport:{width:c.width,height:c.height,theme:c.theme},steps:j.steps.map(x=>({...signature(x),status:'not_run'})),incidents:Object.fromEntries(INCIDENTS.map(k=>[k,0])),status:'incomplete'};
 const incidents=report.incidents,requested=new Set(j.files.map(f=>'/'+f));requested.add('/favicon.ico');let browser,context,page,phase='browser launch',cleanup=true,trace=null;
 if(privateTrace===true)trace=new (require('./private-journey-trace.cjs').PrivateTrace)(out);
 try{
  const pkg=packageInfo();need(pkg&&pkg.mod[c.browser],'Reviewed Playwright unavailable');report.browser.playwright_version=pkg.version;
  browser=await pkg.mod[c.browser].launch({headless:true,timeout:12000,...(trace?{tracesDir:trace.work}:{})});report.browser.version=browser.version();phase='browser context';
  context=await browser.newContext({viewport:{width:c.width,height:c.height},deviceScaleFactor:1,colorScheme:c.theme,reducedMotion:'reduce',timezoneId:'UTC',locale:'en-US',acceptDownloads:false,serviceWorkers:'block'});
  need(typeof context.routeWebSocket==='function','WebSocket interception required');
  await context.routeWebSocket('**/*',ws=>{incidents.blocked++;Promise.resolve(ws.close()).catch(()=>{})});
  await context.route('**/*',async route=>{
   incidents.requests++;const req=route.request();let u;try{u=new URL(req.url())}catch{}
   if(!u||incidents.requests>MAX_REQUESTS||u.origin!==url.origin||u.search||u.hash||!requested.has(u.pathname)||!['GET','HEAD'].includes(req.method())){incidents.blocked++;await route.abort().catch(()=>{});return}
   try{const res=await route.fetch({maxRedirects:0,timeout:4000});if(res.status()>=300&&res.status()<400&&res.status()!==304){incidents.blocked++;await route.abort().catch(()=>{});return}await route.fulfill({response:res})}catch{await route.abort().catch(()=>{})}
  });
  page=await context.newPage();page.setDefaultTimeout(2000);context.on('page',other=>{incidents.popups++;other.close().catch(()=>{})});
  page.on('requestfailed',()=>incidents.failed_requests++);page.on('response',r=>{if(r.status()>=400)incidents.http_errors++});page.on('console',m=>{if(m.type()==='error')incidents.console_errors++});page.on('pageerror',()=>incidents.page_errors++);
  page.on('dialog',d=>{incidents.dialogs++;d.dismiss().catch(()=>{})});page.on('download',d=>{incidents.downloads++;d.cancel().catch(()=>{})});
  if(trace)await trace.start(context);
  phase='navigation';const resp=await page.goto(spec.url,{waitUntil:'load',timeout:8000});need(resp&&resp.ok()&&page.url()===spec.url,'Fixture document response invalid');
  report.document_sha256=sha256(await bounded(resp.body(),Date.now()+4000));
  phase='interaction';const deadline=Date.now()+INTERACTION_MS;
  for(let i=0;i<j.steps.length;i++){
   const row=j.steps[i];try{remaining(deadline);report.steps[i]=await step(page,row,deadline)}catch{report.steps[i]={...signature(row),status:'incomplete',failure_class:'runner_incomplete'};report.execution_error='interaction'}
   if(report.steps[i].status!=='pass')break;
  }
  phase='screenshot';const png=await page.screenshot({animations:'disabled',caret:'hide',timeout:5000});writeNew(out,'actual.png',png);report.screenshot={file:'actual.png',sha256:sha256(png),bytes:png.length};
 }catch{report.execution_error=phase}
 finally{
  // Wait cooperatively for Playwright cleanup; the Python coordinator has a
  // bounded owned-process wait, and native exit 4 fences uncertain cleanup.
  if(trace){try{await trace.finish()}catch{trace.reason='trace_stop_failed'}}
  if(context){try{await context.close()}catch{cleanup=false}}
  if(browser){try{await browser.close()}catch{cleanup=false}}
  if(!cleanup)report.execution_error='cleanup';
 }
 const hadIncident=INCIDENTS.some(k=>k!=='requests'&&incidents[k]>0);
 const states=report.steps.map(x=>x.status);
 if(!report.execution_error&&!hadIncident&&report.screenshot&&report.document_sha256){if(states.every(s=>s==='pass'))report.status='pass';else if(states.includes('fail'))report.status='fail'}
 const raw=JSON.stringify(report,null,2)+'\n';writeNew(out,'report.json',raw);if(trace)trace.persist(report,sha256(raw),cleanup);return report;
}
function parseArgs(args){const seen=new Set(),opts={};for(let i=0;i<args.length;i++){const arg=args[i];need(!seen.has(arg),'Duplicate option');seen.add(arg);if(arg==='--allow-execute')opts.allowExecute=true;else if(arg==='--private-trace')opts.privateTrace=true;else if(arg==='--manifest'||arg==='--output'){const v=args[++i];need(v&&!v.startsWith('--'),'Missing option value');opts[arg.slice(2)]=v}else throw new JourneyError('Unknown option')}need(opts.manifest&&opts.output,'Use --manifest FILE --output NEW_DIRECTORY --allow-execute');return opts}
if(require.main===module)(async()=>{try{const opt=parseArgs(process.argv.slice(2)),r=await run(opt.manifest,opt.output,{allowExecute:opt.allowExecute===true,privateTrace:opt.privateTrace===true});console.log(JSON.stringify({status:r.status,screenshot:r.screenshot?.file||null,report:'report.json'}));process.exitCode=r.execution_error==='cleanup'?4:r.status==='pass'?0:r.status==='fail'?1:3}catch(e){console.error(e instanceof JourneyError?e.message:'Journey setup failed; review manifest and local tools');process.exitCode=2}})();
module.exports={validateJourney,validate,run,parseArgs};
