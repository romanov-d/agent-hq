/* Local synthetic fixture only; no external requests. */
const assert=require('node:assert/strict');
const pw=require(process.env.PLAYWRIGHT_MODULE);
const origin=process.env.PLAN_TEST_ORIGIN;
assert.equal(new URL(origin).hostname,'127.0.0.1');
(async()=>{
 const engine=process.env.PLAN_TEST_ENGINE||'chromium';
 const browser=await pw[engine].launch();
 try {
  await Promise.all([[320,720],[390,844],[768,980],[1440,1000]].flatMap(([width,height])=>['light','dark'].map(async theme=>{
   const ctx=await browser.newContext({viewport:{width,height},colorScheme:theme,serviceWorkers:'block'});
   await ctx.route('**/*',r=>new URL(r.request().url()).origin===origin?r.continue():r.abort());
   const page=await ctx.newPage();const errors=[];page.on('pageerror',e=>errors.push(String(e)));
   await page.goto(origin+'/#missions');
   const panel=page.locator('.plan-panel');
   await panel.waitFor();
   assert.match(await panel.textContent(),/2 \/ 2 checks verified/);
   assert.match(await panel.textContent(),/Passing tests is not human approval/);
   const target=panel.getByRole('button',{name:"Inspect Web fixture in web"});
   assert.match(await target.textContent(),/Stage 2/);
   assert.match(await target.textContent(),/exact external receipt/);
   await target.click();
   assert.equal(await page.locator('#mission-inspector h3').textContent(),'Web fixture');
   await panel.getByRole('button',{name:"Inspect API fixture in api"}).click();
   assert.equal(await page.locator('#mission-inspector h3').textContent(),'API fixture');
   assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth-innerWidth),0);
   assert.deepEqual(errors,[]);
   if(process.env.PLAN_TEST_EVIDENCE)await page.screenshot({path:process.env.PLAN_TEST_EVIDENCE+'/plan-'+engine+'-'+width+'-'+theme+'.png',fullPage:true});
   console.log(JSON.stringify({engine,width,theme,node:'API fixture',proof:'2/2',errors,overflow:0}));
   await ctx.close();
  })));
 }finally{await browser.close()}
})().catch(err=>{console.error(err);process.exitCode=1});
