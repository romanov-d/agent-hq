/* Ordinary approved cancel/requeue/accept flows through the existing local UI.
   No route fixtures, model calls, raw grants in output or production account.
   Chromium pins fixture SPKI; WebKit's isolated test context accepts only the
   routed ephemeral loopback fixture. Playwright emulation != physical device. */
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict'),pw=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const f=JSON.parse(fs.readFileSync(0,'utf8')),owner='/api/mobile/v1/owner/',device='/api/mobile/v1/device/';let step='setup';
(async()=>{const browser=await pw[f.engine].launch(f.engine==='chromium'?{args:['--ignore-certificate-errors-spki-list='+f.pin]}:{});try{
 const octx=await browser.newContext({viewport:{width:1080,height:800},ignoreHTTPSErrors:f.engine==='webkit'}),dctx=await browser.newContext({viewport:{width:390,height:844},isMobile:true,hasTouch:true,colorScheme:'dark',ignoreHTTPSErrors:f.engine==='webkit'});
 const op=await octx.newPage(),dp=await dctx.newPage(),errors=[],outside=[];
 for(const c of [octx,dctx])await c.route('**/*',r=>{if(new URL(r.request().url()).origin!==f.origin){outside.push('external');return r.abort()}return r.continue()});
 for(const p of [op,dp]){p.on('pageerror',()=>errors.push('pageerror'));p.setDefaultTimeout(15000)}
 step='owner sign-in';await op.goto(f.origin+owner+'ui');await op.locator('#owner-credential').fill(f.credential);await op.getByRole('button',{name:'Sign in'}).click();await op.locator('#owner-workspace').waitFor({state:'visible'});
 step='pair device';await op.getByRole('button',{name:'Create one-time pairing'}).click();await op.locator('#pairing-result').waitFor({state:'visible'});
 const pair=await op.locator('#pairing-code').inputValue();await dp.goto(f.origin+device+'ui');await dp.locator('#device-code').fill(pair);await dp.getByRole('button',{name:'Connect',exact:true}).click();await dp.getByRole('heading',{name:'Project #'+f.pid,exact:true}).waitFor();
 step='review entry';await op.getByRole('link',{name:'Delegate a reviewed action'}).click();await dp.getByRole('link',{name:'Confirm an owner grant'}).click();
 for(const target of f.targets){
  step=target.action+' review';await op.locator('#item option',{hasText:target.action+' #'+target.subject}).waitFor({state:'attached'});
  await op.locator('#item').selectOption({label:target.action+' #'+target.subject});await op.getByRole('button',{name:'Review action',exact:true}).click();await op.locator('#grant').waitFor({state:'visible'});
  await op.getByRole('button',{name:'Issue one-time grant',exact:true}).click();await op.locator('#result').waitFor({state:'visible'});const grant=await op.locator('#envelope').inputValue();
  step=target.action+' confirmation';await dp.locator('#envelope').fill(grant);await dp.getByRole('button',{name:'Show action',exact:true}).click();await dp.getByRole('button',{name:'Confirm action',exact:true}).waitFor();
  await dp.getByRole('button',{name:'Confirm action',exact:true}).click();await dp.getByText('Recorded: '+target.state,{exact:true}).waitFor();assert.equal(await dp.locator('#envelope').inputValue(),'');
  assert.ok(await dp.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'mobile horizontal overflow');
  assert.deepEqual(await dp.evaluate(()=>[localStorage.length,sessionStorage.length]),[0,0]);
  if(f.output)await dp.screenshot({path:path.join(f.output,f.engine+'-'+target.action+'.png')});
 }
 assert.deepEqual(errors,[]);assert.deepEqual(outside,[]);await octx.close();await dctx.close();console.log('ALL_ACTIONS_PASS');
}finally{await browser.close()}})().catch(()=>{console.error('Ordinary mobile action workflow failed: '+step);process.exitCode=1});
