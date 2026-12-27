/* Real pinned local TLS, synthetic delayed response and offline/revocation. */
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const f=JSON.parse(fs.readFileSync(0,'utf8')),base=f.origin+'/api/private/';
(async()=>{const browser=await chromium.launch({args:['--ignore-certificate-errors-spki-list='+f.pin]});
try{
 const ctx=await browser.newContext({viewport:{width:1440,height:900},colorScheme:'dark'}),page=await ctx.newPage();
 const errors=[];page.on('pageerror',e=>errors.push(String(e)));await ctx.route('**/*',r=>new URL(r.request().url()).origin===f.origin?r.continue():r.abort());
 await page.goto(base+'ui');await page.locator('#sign-in').waitFor({state:'visible'});
 await page.locator('#credential').fill(f.credential);await page.getByRole('button',{name:'Sign in',exact:true}).click();
 const heading=()=>page.getByRole('heading',{name:'Project #'+f.allowed,exact:true});
 await heading().waitFor();assert.equal(await page.getByRole('heading',{name:'Project #'+f.forbidden,exact:true}).count(),0);
 assert.equal(await page.locator('#credential').inputValue(),'');assert.equal(await page.evaluate(()=>localStorage.length+sessionStorage.length),0);
 await page.getByRole('button',{name:'Show jobs'}).click();await page.getByText('Job #'+f.job+' · queued',{exact:true}).waitFor();
 assert.equal(await page.getByText('Job #'+f.foreign_job+' · queued',{exact:true}).count(),0);
 assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
 if(f.output)await page.screenshot({path:path.join(f.output,'private-dark-1440.png')});
 await page.setViewportSize({width:390,height:844});await page.reload();await heading().waitFor();
 assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
 if(f.output)await page.screenshot({path:path.join(f.output,'private-dark-390.png')});
 // An authenticated response cannot repopulate the DOM when disconnected.
 await ctx.setOffline(true);await page.locator('#sign-in').waitFor({state:'visible'});assert.equal(await page.locator('#projects article').count(),0);
 await ctx.setOffline(false);await heading().waitFor();
 // Capture a real successful authenticated projection, then delay that
 // response until after a completed logout to simulate a network race.
 const captured=page.waitForResponse(r=>r.url()===base+'projects'&&r.status()===200);
 await page.getByRole('button',{name:'Refresh'}).click();const data=await (await captured).json();await heading().waitFor();
 let release,entered;const started=new Promise(r=>entered=r),hold=new Promise(r=>release=r);
 await page.route(base+'projects',async r=>{entered();await hold;await r.fulfill({status:200,contentType:'application/json',body:JSON.stringify(data)})});
 await page.getByRole('button',{name:'Refresh'}).click();await started;
 await page.getByRole('button',{name:'Sign out',exact:true}).click();
 await page.getByText('Signed out.',{exact:true}).waitFor();release();
 await page.waitForTimeout(250);
 assert.equal(await page.locator('#projects article').count(),0);assert.ok(await page.locator('#sign-in').isVisible());
 await page.unroute(base+'projects');
 const status=await page.evaluate(async()=> (await fetch('/api/private/projects',{credentials:'same-origin'})).status);
 assert.equal(status,401);assert.deepEqual(errors,[]);
 await ctx.close();console.log('Scoped owner TLS UI: job ledger, offline clear, delayed response fenced after logout, no additional private fields.');
}finally{await browser.close()}})().catch(e=>{console.error('Private synthetic UI check failed:',e.message);process.exitCode=1});
