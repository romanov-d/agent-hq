const engines=require(process.env.PLAYWRIGHT_MODULE);
const assert=require('node:assert/strict');
// Optional Playwright regression, invoked by test_run_monitor.py against a disposable loopback fixture.
assert.equal(new URL(process.env.BASE).hostname,'127.0.0.1');
const out=process.env.EVIDENCE;
(async()=>{
 const engine=process.env.AGENTHQ_TEST_ENGINE||'chromium';
 assert(['chromium','webkit'].includes(engine));
 const browser=await engines[engine].launch();
 try{
   await Promise.all([['desktop',1440,1000],['tablet',768,980],['mobile',390,844],['compact',320,700]].flatMap(([name,width,height])=>['dark','light'].map(async theme=>{
     const ctx=await browser.newContext({viewport:{width,height},colorScheme:theme,serviceWorkers:'block'}),page=await ctx.newPage(),errors=[];
     await ctx.route('**/*',r=>new URL(r.request().url()).origin===process.env.BASE?r.continue():r.abort());
     page.on('pageerror',e=>errors.push(String(e)));
     await page.goto(process.env.BASE+'/#missions');
     await page.locator('[data-worker-task]').waitFor();
     await page.locator('[data-worker-task]').first().click();
     const task=await page.locator('#mission-inspector h3').textContent();
     assert.equal(task,'Recovery fixture');
     await page.locator('[data-inspect-attempt="1"]').click();
     const focused=page.locator('[data-inspect-attempt="1"]');
     await page.locator('[data-run-details="1"] summary').click();
     await focused.focus();
     const before=await page.locator('.lease-note').textContent();
     let requests=0;page.on('response',r=>{if(r.url().endsWith('/api/state')&&r.status()===200)requests++});
     await page.waitForResponse(r=>r.url().endsWith('/api/state')&&r.status()===200,{timeout:8500});
     await page.waitForFunction(t=>document.querySelector('.lease-note')?.textContent!==t,before,{timeout:8500});
     assert.equal(await page.locator('#mission-inspector h3').textContent(),task);
     const link=page.getByRole('link',{name:'Download JSON'});
     const handoff=await (await page.request.get(process.env.BASE+await link.getAttribute('href'))).json();
     assert.equal(handoff.runtime.health,'ended');assert.equal(handoff.runtime.exit_code,-9);
     assert.equal(await focused.getAttribute('aria-pressed'),'true');assert(await focused.evaluate(el=>el===document.activeElement));
     assert(await page.locator('[data-run-details="1"]').getAttribute('open')!==null);assert(!JSON.stringify(handoff).includes('PRIVATE-PROMPT'));
     const overflow=await page.evaluate(()=>document.documentElement.scrollWidth-innerWidth);
     assert(overflow<=1,'overflow '+overflow);
     assert.deepEqual(errors,[]);
     if(out)await page.screenshot({path:out+'/runtime-'+engine+'-'+name+'-'+theme+'.png',fullPage:true});
     console.log(JSON.stringify({engine,name,theme,task,status:handoff.status,health:handoff.runtime.health,requests,overflow,errors}));
     await ctx.close();
   })));
 }finally{await browser.close()}
})().catch(err=>{console.error(err);process.exitCode=1});
