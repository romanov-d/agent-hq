#!/usr/bin/env node
'use strict';
/* Optional local tool. A trusted page is not an OS/network sandbox. */
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const ROOT = path.resolve(__dirname, '..');
const sha256 = value => crypto.createHash('sha256').update(value).digest('hex');
const MAX_BASELINE = 16 * 1024 * 1024;
const MAX_REQUESTS = 128;
class VisualProofError extends Error {}

function validate(spec) {
  const allowed = ['schema','url','browser','width','height','theme','min_input_height','keyboard','axe','baseline'];
  if (!spec || typeof spec !== 'object' || Array.isArray(spec) || Object.keys(spec).some(k => !allowed.includes(k)) || spec.schema !== 1) throw new VisualProofError('Invalid visual proof manifest');
  // No credentials, query tokens, DNS names, arbitrary hosts or protocols.
  if (typeof spec.url !== 'string' || spec.url.length > 1024 || !/^http:\/\/127\.0\.0\.1:[0-9]+\/[A-Za-z0-9_./~%-]*(?:#[A-Za-z0-9_.-]+)?$/.test(spec.url)) throw new VisualProofError('Use an explicit http://127.0.0.1:PORT/path URL without query or credentials');
  let url;try{url=new URL(spec.url)}catch{throw new VisualProofError('Invalid loopback URL')}
  if (url.protocol !== 'http:' || url.hostname !== '127.0.0.1' || !url.port || +url.port < 1024 || url.username || url.password || url.search) throw new VisualProofError('Use an explicit unprivileged loopback port');
  if (!['chromium','webkit'].includes(spec.browser)) throw new VisualProofError('Unsupported browser');
  if (!Number.isInteger(spec.width) || spec.width < 320 || spec.width > 1920 || !Number.isInteger(spec.height) || spec.height < 320 || spec.height > 1800) throw new VisualProofError('Unsupported viewport');
  if (!['light','dark'].includes(spec.theme)) throw new VisualProofError('Unsupported theme');
  const min_input_height = spec.min_input_height ?? (spec.width <= 800 ? 40 : 32);
  if (!Number.isInteger(min_input_height) || min_input_height < 24 || min_input_height > 80) throw new VisualProofError('Invalid input-height threshold');
  if (spec.keyboard !== undefined) {
    const k=spec.keyboard;
    if (!k || typeof k !== 'object' || Array.isArray(k) || Object.keys(k).sort().join(',')!=='expected,key,start' ||
      !['Tab','Shift+Tab','Escape'].includes(k.key) || ![k.start,k.expected].every(v => typeof v==='string' && v.length>0 && v.length<=256 && !/[\x00-\x1f]/.test(v))) throw new VisualProofError('Invalid keyboard check');
  }
  if (spec.axe !== undefined && typeof spec.axe !== 'boolean') throw new VisualProofError('axe must be a boolean');
  if (spec.baseline !== undefined && (typeof spec.baseline !== 'string' || !spec.baseline || spec.baseline.length>1024 || /[\x00-\x1f]/.test(spec.baseline))) throw new VisualProofError('Invalid baseline path');
  return {...spec, url:url.href, min_input_height};
}
function packageInfo(name, envName) {
  try {
    const override=process.env[envName];
    if (override && !path.isAbsolute(override)) return null;
    const entry=override ? require.resolve(override) : require.resolve(name,{paths:[ROOT]});
    // The local package or an explicit module path is the only dependency source.
    const mod=require(entry);
    let version=null, dir=path.dirname(entry);
    for (let i=0;i<5;i++) {
      try{const pkg=JSON.parse(fs.readFileSync(path.join(dir,'package.json'),'utf8'));if(pkg.name===name){version=pkg.version;break}}catch{}
      const parent=path.dirname(dir);if(parent===dir)break;dir=parent;
    }
    return {mod,version};
  }catch{return null}
}
function writeNew(dir, name, data) { fs.writeFileSync(path.join(dir,name),data,{flag:'wx',mode:0o600}); }
function readManifest(file) {
  const st=fs.lstatSync(file);
  if (!st.isFile() || st.isSymbolicLink() || st.size>32*1024) throw new VisualProofError('Expected a small regular manifest file');
  const raw=fs.readFileSync(file);
  return {spec:validate(JSON.parse(raw.toString('utf8'))),sha:sha256(raw),parent:path.dirname(path.resolve(file))};
}
function readPng(file) {
  const st=fs.lstatSync(file);
  if(!st.isFile() || st.isSymbolicLink() || st.size>MAX_BASELINE || st.size<33)throw new VisualProofError('Invalid baseline PNG');
  const bytes=fs.readFileSync(file);
  if(!bytes.subarray(0,8).equals(Buffer.from('89504e470d0a1a0a','hex')) || bytes.toString('ascii',12,16)!=='IHDR' || bytes.readUInt32BE(16)>1920 || bytes.readUInt32BE(20)>1800)throw new VisualProofError('Unsupported baseline PNG');
  return bytes;
}
function compareImages(actual, baseline, dir) {
  const png=packageInfo('pngjs','PNGJS_MODULE');
  if(!png || !png.mod.PNG?.sync) return {status:'unsupported', reason:'PNG decoder not available'};
  try {
    const before=png.mod.PNG.sync.read(baseline), after=png.mod.PNG.sync.read(actual);
    const meta={baseline_sha256:sha256(baseline),decoder_version:png.version,before_dimensions:[before.width,before.height],after_dimensions:[after.width,after.height]};
    if(before.width!==after.width || before.height!==after.height)return {...meta,status:'fail',reason:'Dimensions differ'};
    const diff=new png.mod.PNG({width:after.width,height:after.height});let changed=0;
    for(let i=0;i<after.data.length;i+=4){
      const same=before.data[i]===after.data[i] && before.data[i+1]===after.data[i+1] && before.data[i+2]===after.data[i+2] && before.data[i+3]===after.data[i+3];
      if(!same) changed++;
      if(same){const gray=Math.round((after.data[i]*.299+after.data[i+1]*.587+after.data[i+2]*.114)*.45+90);diff.data[i]=diff.data[i+1]=diff.data[i+2]=gray}
      else{diff.data[i]=255;diff.data[i+1]=40;diff.data[i+2]=125}
      diff.data[i+3]=255;
    }
    const difference=png.mod.PNG.sync.write(diff);
    writeNew(dir,'diff.png',difference);
    return {...meta,status:changed?'fail':'pass',changed_pixels:changed,total_pixels:after.width*after.height,changed_fraction:changed/(after.width*after.height),diff:{file:'diff.png',sha256:sha256(difference)}};
  }catch{return {status:'error',reason:'Could not decode or compare PNG files'}}
}
async function bounded(promise, ms=6000) {
  let timeout;try{return await Promise.race([promise,new Promise((_,reject)=>{timeout=setTimeout(()=>reject(new Error('bounded timeout')),ms)})])}finally{clearTimeout(timeout)}
}
async function run(manifestFile, out, {allowExecute=false}={}) {
  if(allowExecute!==true)throw new VisualProofError('Explicit --allow-execute is required for trusted local pages');
  const {spec,sha,parent}=readManifest(manifestFile);
  const baseline=spec.baseline===undefined?null:readPng(path.resolve(parent,spec.baseline));
  const packageData=packageInfo('playwright','PLAYWRIGHT_MODULE');
  if(!packageData || !packageData.mod[spec.browser])throw new VisualProofError('Playwright unavailable; use pinned local dependency or PLAYWRIGHT_MODULE absolute path');
  // Refuse existing directories, symlink or otherwise. Never update a baseline.
  fs.mkdirSync(out,{mode:0o700});
  const report={schema:1,source:'trusted_local_page',url:spec.url,manifest_sha256:sha,
    browser:{name:spec.browser,playwright_version:packageData.version},
    viewport:{width:spec.width,height:spec.height,device_scale_factor:1,theme:spec.theme,reduced_motion:'reduce',locale:'en-US',timezone:'UTC'},checks:{},status:'incomplete'};
  const incidents={requests:0,blocked:0,failed_requests:0,http_errors:0,console_errors:0,page_errors:0,dialogs:0,downloads:0,popups:0};
  let browser,context,page,phase='browser launch',screenshot;
  try {
    browser=await packageData.mod[spec.browser].launch({headless:true,timeout:15000});
    report.browser.version=browser.version();
    phase='browser context';
    context=await browser.newContext({viewport:{width:spec.width,height:spec.height},deviceScaleFactor:1,colorScheme:spec.theme,reducedMotion:'reduce',timezoneId:'UTC',locale:'en-US',acceptDownloads:false,serviceWorkers:'block'});
    // Browser routing is an additional guard against accidental requests, not a
    // security boundary against malicious page code. No redirects, POSTs,
    // external origins, persistent profile, or web socket connections.
    if(typeof context.routeWebSocket!=='function')throw new Error('WebSocket interception required');
    const origin=new URL(spec.url).origin;
    await context.routeWebSocket('**/*',ws=>{incidents.blocked++;Promise.resolve(ws.close()).catch(()=>{})});
    await context.route('**/*',async route=>{
      incidents.requests++;
      const req=route.request();
      if(incidents.requests>MAX_REQUESTS || new URL(req.url()).origin!==origin || !['GET','HEAD'].includes(req.method())){incidents.blocked++;await route.abort().catch(()=>{});return}
      try {
        const response=await route.fetch({maxRedirects:0,timeout:5000});
        if(response.status()>=300&&response.status()<400&&response.status()!==304){incidents.blocked++;await route.abort();return}
        await route.fulfill({response});
      }catch{await route.abort().catch(()=>{})}
    });
    page=await context.newPage();page.setDefaultTimeout(5000);
    context.on('page',p=>{incidents.popups++;p.close().catch(()=>{})});
    page.on('requestfailed',()=>incidents.failed_requests++);page.on('response',r=>{if(r.status()>=400)incidents.http_errors++});
    page.on('console',m=>{if(m.type()==='error')incidents.console_errors++});page.on('pageerror',()=>incidents.page_errors++);
    page.on('dialog',d=>{incidents.dialogs++;d.dismiss().catch(()=>{})});page.on('download',d=>{incidents.downloads++;d.cancel().catch(()=>{})});
    phase='navigation';
    const response=await page.goto(spec.url,{waitUntil:'load',timeout:12000});
    if(!response||!response.ok()||page.url()!==spec.url)throw new Error('Invalid document response');
    report.document_sha256=sha256(await bounded(response.body()));
    phase='layout';
    await bounded(page.evaluate(()=>document.fonts.ready.then(()=>true)));
    const metrics=await bounded(page.evaluate(({min})=>{
      const root=document.documentElement, fields=[...document.querySelectorAll('input:not([type=hidden]):not([type=checkbox]):not([type=radio]):not([type=button]):not([type=submit]):not([type=reset]):not([type=file]):not([type=color]):not([type=range]):not([type=image]),select,textarea')];
      const heights=fields.filter(el=>{const r=el.getBoundingClientRect(),s=getComputedStyle(el);return r.width>0&&r.height>0&&s.visibility==='visible'&&s.display!=='none'&&!el.disabled;}).map(el=>Math.round(el.getBoundingClientRect().height*100)/100);
      const width=root.clientWidth,scroll=Math.max(root.scrollWidth,document.body?.scrollWidth||0);
      return {viewport_width:width,scroll_width:scroll,overflow_px:Math.max(0,scroll-width),input_count:heights.length,min_observed_height:heights.length?Math.min(...heights):null,too_short:heights.filter(h=>h<min).length};
    },{min:spec.min_input_height}));
    report.checks.layout={status:metrics.overflow_px<=1?'pass':'fail',viewport_width:metrics.viewport_width,scroll_width:metrics.scroll_width,overflow_px:metrics.overflow_px};
    report.checks.input_height={status:metrics.input_count?(metrics.too_short?'fail':'pass'):'not_applicable',threshold:spec.min_input_height,observed_count:metrics.input_count,smallest_height:metrics.min_observed_height,too_short_count:metrics.too_short};
    phase='screenshot';
    screenshot=await page.screenshot({animations:'disabled',caret:'hide',timeout:8000});
    writeNew(out,'actual.png',screenshot);report.screenshot={file:'actual.png',sha256:sha256(screenshot),bytes:screenshot.length};
    phase='keyboard';
    if(spec.keyboard){
      let from=false,to=false;
      try{const {start,expected,key}=spec.keyboard;const first=page.locator(start),last=page.locator(expected);await first.focus();from=await first.evaluate(el=>el===document.activeElement);await page.keyboard.press(key);to=await last.evaluate(el=>el===document.activeElement)}catch{}
      report.checks.keyboard={status:from&&to?'pass':'fail',key:spec.keyboard.key,start_focused:from,expected_focused:to};
    }else report.checks.keyboard={status:'not_requested'};
    phase='accessibility';
    if(spec.axe){
      const axe=packageInfo('axe-core','AXE_CORE_MODULE');
      if(!axe||typeof axe.mod.source!=='string')report.checks.accessibility={status:'unsupported',reason:'Local axe-core not available'};
      else try {
        await bounded(page.evaluate(axe.mod.source));
        const data=await bounded(page.evaluate(async()=>{const r=await axe.run({runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21a','wcag21aa','wcag22aa']}});return {violations:r.violations.map(v=>({rule:v.id,impact:v.impact,count:v.nodes.length})),incomplete:r.incomplete.length,passes:r.passes.length}},null),12000);
        report.checks.accessibility={status:data.violations.length?'fail':'pass',version:axe.version,...data};
      }catch{report.checks.accessibility={status:'error',reason:'axe-core scan did not complete'}}
    }else report.checks.accessibility={status:'not_requested'};
    phase='baseline comparison';
    report.checks.baseline=baseline?compareImages(screenshot,baseline,out):{status:'not_requested'};
  }catch{report.execution_error=phase;}
  finally {if(context)await context.close().catch(()=>{});if(browser)await browser.close().catch(()=>{})}
  const problems=Object.entries(incidents).filter(([k])=>k!=='requests').some(([,v])=>v>0);
  report.checks.browser_errors={status:problems?'fail':'pass',...incidents};
  const states=Object.values(report.checks).map(c=>c.status);
  report.status=report.execution_error||states.includes('error')||states.includes('unsupported')?'incomplete':states.includes('fail')?'fail':'pass';
  writeNew(out,'report.json',JSON.stringify(report,null,2)+'\n');
  return report;
}
function parseArgs(args){
  const seen=new Set(),opts={};
  for(let i=0;i<args.length;i++){
    const arg=args[i];if(seen.has(arg))throw new VisualProofError('Duplicate option');seen.add(arg);
    if(arg==='--allow-execute')opts.allowExecute=true;
    else if(arg==='--manifest'||arg==='--output'){const value=args[++i];if(!value||value.startsWith('--'))throw new VisualProofError('Missing option value');opts[arg.slice(2)]=value}
    else throw new VisualProofError('Unknown option');
  }
  if(!opts.manifest||!opts.output)throw new VisualProofError('Usage: node toolchain/visual-proof.cjs --manifest file.json --output NEW_DIRECTORY --allow-execute');
  return opts;
}
if(require.main===module)(async()=>{
  try{const opt=parseArgs(process.argv.slice(2)),r=await run(opt.manifest,opt.output,{allowExecute:opt.allowExecute===true});console.log(JSON.stringify({status:r.status,screenshot:r.screenshot?.file||null,report:'report.json'}));process.exitCode=r.status==='pass'?0:r.status==='fail'?1:3;}
  catch(e){console.error(e instanceof VisualProofError?e.message:'Visual proof setup failed; check inputs and use a new output directory');process.exitCode=2;}
})();
module.exports={run,validate,compareImages,parseArgs,VisualProofError};
