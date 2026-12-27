/* Actual dashboard hash route, HTTP router, editor and disposable local SQLite.
   No mock endpoint, owner credentials, provider or external request. */
const assert = require('node:assert/strict');
const path = require('node:path');
const cp = require('node:child_process');
const readline = require('node:readline');
const pw = require(process.env.PLAYWRIGHT_MODULE || 'playwright');

async function run(engine,width) {
  const fixture=cp.spawn(process.env.PYTHON||'python3',[path.join(__dirname,'workflow_builder_browser_fixture.py'),'--dashboard'],
    {stdio:['ignore','pipe','inherit'],env:{PATH:process.env.PATH,PYTHONDONTWRITEBYTECODE:'1'}});
  let browser;
  try {
    const {origin}=await new Promise((resolve,reject)=>{
      const lines=readline.createInterface({input:fixture.stdout});
      lines.once('line',s=>{lines.close();try{resolve(JSON.parse(s))}catch(e){reject(e)}});
      fixture.once('exit',code=>reject(Error('Fixture exited '+code)));
    });
    browser=await pw[engine].launch({headless:true});
    const contexts=[], errors=[];
    async function tab(){
      const ctx=await browser.newContext({viewport:{width,height:900}});contexts.push(ctx);
      await ctx.route('**/*',r=>new URL(r.request().url()).origin===origin?r.continue():r.abort());
      const p=await ctx.newPage();p.on('pageerror',e=>errors.push(String(e)));p.setDefaultTimeout(8000);
      await p.goto(origin+'/#workflow-builder');await project(p,'Workflow fixture');return p;
    }
    async function project(p,name){
      const sel=p.locator('#wb-project');await sel.waitFor({state:'attached'});
      if((await sel.inputValue()) !== (await sel.locator('option').filter({hasText:name}).getAttribute('value'))){
        await p.locator('#wb-project + .hq-picker-trigger').click();await p.getByRole('option',{name,exact:true}).click();
      }
      await p.getByRole('heading',{name:'Workflow graph',exact:true}).waitFor();
    }
    async function review(p){await p.getByRole('button',{name:'Review draft',exact:true}).click();await p.locator('.wb-digest').waitFor()}
    async function save(p){await review(p);await p.getByRole('button',{name:'Save draft',exact:true}).click()}
    const p=await tab(), stale=await tab();
    const tools=p.locator('.wb-planning');
    const click=name=>tools.getByRole('button',{name,exact:true}).click();
    await tools.locator('summary').click();
    await click('Preview steps');
    await tools.getByText('Preview only. No step has run.').waitFor();
    await click('Import JSON');
    await tools.locator('textarea').fill('{');
    await click('Check JSON');
    await tools.getByText(/Could not validate/).waitFor();
    const raw=await p.locator('hq-workflow-builder').evaluate(b=>JSON.stringify(b.draft));
    await tools.locator('textarea').fill(raw);
    await click('Check JSON');
    await tools.getByRole('button',{name:'Load as unsaved draft'}).waitFor();
    await click('Schedules');
    await tools.getByText(/No eligible plan/).waitFor();
    await project(p,'scheduled');
    await tools.locator('summary').click();
    await click('Schedules');
    await p.locator('#wb-schedule-name').fill('daily');
    await click('Preview schedule');
    await click('Save disabled schedule');
    await tools.getByText(/Saved disabled/).waitFor();
    await click('Schedules');
    await click('daily · Disabled');
    await tools.getByText(/0 queued/).waitFor();
    await project(p,'Workflow fixture');
    await p.getByRole('button',{name:'Add step',exact:true}).click();
    await p.locator('#wb-label').fill('Manual QA');await p.locator('.wb-inspector').getByRole('button',{name:'Inspect project tasks',exact:true}).click();
    await save(p);await p.getByText('Saved draft · v1',{exact:true}).waitFor();
    await p.reload();await project(p,'Workflow fixture');
    assert.equal(await p.locator('.wb-node').count(),4);
    await p.getByRole('button',{name:'Select Manual QA',exact:true}).click();
    assert.equal(await p.locator('.wb-inspector').getByRole('button',{name:'Inspect project tasks',exact:true}).getAttribute('aria-pressed'),'true');
    assert.equal(await p.locator('.wb-review').count(),0);await review(p);
    assert.match(await p.locator('.wb-digest').innerText(),/^[a-f0-9]{64}$/);
    await stale.locator('#wb-label').fill('Older tab');await save(stale);
    await stale.getByRole('status').filter({hasText:'Another tab saved changes'}).waitFor();
    stale.once('dialog',d=>d.accept());await stale.getByRole('button',{name:'Reopen saved',exact:true}).click();
    await stale.getByRole('button',{name:'Select Manual QA',exact:true}).waitFor();
    await project(stale,'Empty fixture');assert.equal(await stale.locator('.wb-node').count(),3);
    assert.equal(await stale.getByText('Manual QA',{exact:true}).count(),0);
    assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    await p.locator('#wb-name').fill('renamed-workflow');
    p.once('dialog',d=>d.dismiss());await save(p);
    assert.equal(await p.getByText('Saved draft · v2',{exact:true}).count(),0);
    p.once('dialog',d=>d.accept());await p.getByRole('button',{name:'Save draft',exact:true}).click();
    await p.getByText('Saved draft · v2',{exact:true}).waitFor();await p.reload();await project(p,'Workflow fixture');
    assert.equal(await p.locator('#wb-name').inputValue(),'renamed-workflow');
    assert.deepEqual(errors,[]);await Promise.all(contexts.map(c=>c.close()));
    console.log('PASS',engine,width,'dashboard edit → save → reload → review; stale tab denied; projects isolated');
  } finally { if(browser)await browser.close();fixture.kill('SIGTERM') }
}
(async()=>{for(const e of ['chromium','webkit'])for(const w of [390,1440])await run(e,w)})().catch(e=>{console.error(e);process.exitCode=1});
