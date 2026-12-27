/* Synthetic TLS browser: exact ephemeral SPKI pin, no global ignoreTLS. */
const fs=require('node:fs');const path=require('node:path');const assert=require('node:assert/strict');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const f=JSON.parse(fs.readFileSync(0,'utf8'));const prefix='/api/mobile/v1/',owner=prefix+'owner/',device=prefix+'device/';
(async()=>{const browser=await chromium.launch({args:['--ignore-certificate-errors-spki-list='+f.pin]});try{
 const octx=await browser.newContext({viewport:{width:1080,height:800}}),dctx=await browser.newContext({viewport:{width:390,height:844},colorScheme:'dark'});
 const op=await octx.newPage(),dp=await dctx.newPage(),errors=[];for(const p of [op,dp])p.on('pageerror',()=>errors.push('pageerror'));
 await op.goto(f.origin+owner+'ui');await op.locator('#owner-credential').fill(f.credential);await op.getByRole('button',{name:'Sign in'}).click();await op.locator('#owner-workspace').waitFor({state:'visible'});
 await op.getByRole('button',{name:'Create one-time pairing'}).click();await op.locator('#pairing-result').waitFor({state:'visible'});
 const qr=await op.locator('#pairing-code').inputValue();assert.ok(JSON.parse(qr).code);assert.ok(!qr.includes(f.credential));
 await dp.goto(f.origin+device+'ui');await dp.locator('#device-code').fill(qr);await dp.getByRole('button',{name:'Connect',exact:true}).click();await dp.getByRole('heading',{name:'Project #'+f.allowed,exact:true}).waitFor();await dp.getByText('Job #'+f.job,{exact:true}).waitFor();assert.ok(!(await dp.locator('body').innerText()).includes(f.marker));
 const dck=await dctx.cookies(),ock=await octx.cookies();assert.equal(dck.length,1);assert.equal(ock.length,1);assert.equal(dck[0].name,'__Secure-HQMobileSession');assert.equal(dck[0].path,device);assert.equal(ock[0].name,'__Secure-HQMobileOwner');assert.equal(ock[0].path,owner);assert.ok(dck[0].httpOnly&&dck[0].secure&&dck[0].sameSite==='Strict');assert.ok(ock[0].httpOnly&&ock[0].secure&&ock[0].sameSite==='Strict');
 const store=await dp.evaluate(()=>({cookie:document.cookie,local:localStorage.length,session:sessionStorage.length}));assert.deepEqual(store,{cookie:'',local:0,session:0});
 for(const width of [320,390,768,1440]){await dp.setViewportSize({width,height:844});assert.ok(await dp.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))}
 if(f.output){await dp.setViewportSize({width:390,height:844});await dp.screenshot({path:path.join(f.output,'mobile-dark-390.png')});await dp.setViewportSize({width:1440,height:900});await dp.emulateMedia({colorScheme:'light'});await dp.screenshot({path:path.join(f.output,'mobile-light-1440.png')})}
 await dp.waitForFunction(()=>navigator.serviceWorker&&navigator.serviceWorker.controller,{timeout:15000});
 const keys=await dp.evaluate(async()=>{const c=await caches.open('agenthq-mobile-static-v2');return (await c.keys()).map(x=>new URL(x.url).pathname).sort()});
 assert.deepEqual(keys,[device+'app.js',device+'icon.svg',device+'manifest.webmanifest',device+'style.css',device+'ui'].sort());
 if(f.actions){
  await op.getByRole('link',{name:'Delegate a reviewed action'}).click();
  await op.locator('#inspect').click();await op.getByText('Cancel job #'+f.job+' in project #'+f.allowed+' (queued).',{exact:true}).waitFor();
  await op.getByRole('button',{name:'Issue one-time grant'}).click();await op.locator('#result').waitFor({state:'visible'});
  const envelope=await op.locator('#envelope').inputValue();assert.equal(JSON.parse(envelope).body.job_id,f.job);
  await dp.getByRole('link',{name:'Confirm an owner grant'}).click();await dp.locator('#envelope').fill(envelope);await dp.locator('#inspect').click();
  await dp.locator('#confirm').click();await dp.getByText('Recorded: cancelled',{exact:true}).waitFor();
  await dp.locator('#envelope').fill(envelope);await dp.locator('#inspect').click();await dp.locator('#confirm').click();
  await dp.getByText('Already recorded: cancelled',{exact:true}).waitFor();
  assert.deepEqual(await dp.evaluate(()=>[localStorage.length,sessionStorage.length]),[0,0]);
  await dp.goto(f.origin+device+'ui');await dp.getByText('cancelled · cancel requested').waitFor();
  await op.goto(f.origin+owner+'ui');await op.locator('#owner-workspace').waitFor({state:'visible'});
 }else{assert.equal(await op.locator('#action-link').isVisible(),false);assert.equal(await dp.locator('#action-link').isVisible(),false)}
 await dctx.setOffline(true);await dp.locator('#device-workspace').waitFor({state:'hidden'});assert.equal(await dp.locator('#jobs li').count(),0);await dp.reload();await dp.locator('#device-pair').waitFor({state:'visible'});assert.equal(await dp.locator('#jobs li').count(),0);assert.ok(!(await dp.locator('body').innerText()).includes('Job #'+f.job));
 op.once('dialog',d=>d.accept());await op.getByRole('button',{name:'Revoke mobile devices'}).click();await op.getByText('Revoked 1 devices',{exact:true}).waitFor();
 await dctx.setOffline(false);await dp.reload();await dp.getByText('Pair a device to see live status',{exact:true}).waitFor();assert.equal(await dp.locator('#jobs li').count(),0);assert.deepEqual(errors,[]);
 await octx.close();await dctx.close();console.log('Pinned TLS browser: owner pairing; scoped session; static-only cache; offline clear; revoked device denied; 320/390/768/1440 fit');
}finally{await browser.close()}})().catch(()=>{console.error('Mobile TLS browser check failed');process.exitCode=1});
