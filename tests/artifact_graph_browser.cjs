/* Actual dashboard + HTTP + synthetic Git repository + trusted CLI owner handoff. */
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),cp=require('node:child_process'),readline=require('node:readline');
const pw=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const cli=path.join(__dirname,'../bin/agent-hq');
async function one(engine,width){
 const fixture=cp.spawn(process.env.PYTHON||'python3',[path.join(__dirname,'artifact_graph_browser_fixture.py')],{stdio:['ignore','pipe','inherit'],env:{...process.env,PYTHONDONTWRITEBYTECODE:'1'}});let browser;
 try{
  const f=await new Promise((resolve,reject)=>{const rl=readline.createInterface({input:fixture.stdout});rl.once('line',s=>{try{resolve(JSON.parse(s))}catch(e){reject(e)}rl.close()});fixture.once('exit',code=>reject(Error('Fixture exited '+code)))});
  browser=await pw[engine].launch({headless:true});const c=await browser.newContext({viewport:{width,height:900},acceptDownloads:true});
  const offline=[],errors=[];await c.route('**/*',r=>{if(new URL(r.request().url()).origin!==f.origin){offline.push(r.request().url());return r.abort()}return r.continue()});
  const p=await c.newPage();p.setDefaultTimeout(15000);p.on('pageerror',e=>errors.push(String(e)));
  await p.goto(f.origin+'/#artifacts');await p.locator('#eco-project + .hq-picker-trigger').click();await p.getByRole('option',{name:'Graph editor fixture',exact:true}).click();
  await p.getByRole('button',{name:'Inspect artifacts'}).click();await p.getByRole('button',{name:'Preview flow.mmd'}).click();await p.getByRole('button',{name:'Edit diagram'}).click();
  await p.locator('[data-diagram-node="B"]').click();await p.locator('#ae-label').fill('Decision revised');
  await p.getByRole('button',{name:'Add node',exact:true}).click();await p.locator('#ae-label').fill('Manual review');
  await p.locator('#ae-shape + .hq-picker-trigger').click();await p.getByRole('option',{name:'rounded',exact:true}).click();
  await p.locator('#ae-target + .hq-picker-trigger').click();await p.getByRole('option',{name:'C',exact:true}).click();
  await p.getByRole('button',{name:'Add connection',exact:true}).click();
  await p.getByRole('button',{name:'Review changes',exact:true}).click();await p.locator('.ae-diff').waitFor();
  const diff=await p.locator('.ae-diff').innerText();assert.match(diff,/Decision revised/);assert.match(diff,/Node1\(Manual review\)/);assert.match(diff,/Node1 --> C/);
  if(process.env.ARTIFACT_EDITOR_SCREENSHOT&&engine==='chromium'&&width===1440){
    await p.setViewportSize({width,height:1600});
    await p.evaluate(()=>window.scrollTo(0,document.querySelector('.ae-editor').getBoundingClientRect().top+scrollY-80));
    await p.locator('.ae-editor').screenshot({path:process.env.ARTIFACT_EDITOR_SCREENSHOT,animations:'disabled'});
    await p.setViewportSize({width,height:900});
  }
  assert.equal(fs.readFileSync(f.path,'utf8'),'flowchart TD\nA[Start] --> B{Choice}\nB --> C(End)\n');
  const dlPromise=p.waitForEvent('download');await p.getByRole('button',{name:'Download proposal'}).click();const dl=await dlPromise,proposal=fs.readFileSync(await dl.path(),'utf8'),doc=JSON.parse(proposal);assert.ok(doc.reviewed_digest);assert.equal(doc.project_id,f.project_id);
  const run=(...args)=>cp.execFileSync(process.env.PYTHON||'python3',[cli,'artifact-edit','--db',f.db,'--project-id',String(f.project_id),...args],{input:proposal,encoding:'utf8',timeout:40000,env:{...process.env,HOME:f.root,PYTHONDONTWRITEBYTECODE:'1'}});
  const review=JSON.parse(run());assert.equal(review.written,false);assert.equal(review.review_digest,doc.reviewed_digest);
  await p.locator('#ae-label').fill('Unreviewed change');assert.equal(await p.getByRole('button',{name:'Download proposal'}).count(),0);
  const applied=JSON.parse(run('--approve-digest',doc.reviewed_digest));assert.equal(applied.written,true);assert.equal(applied.committed,false);assert.match(fs.readFileSync(f.path,'utf8'),/Node1\(Manual review\)/);assert.doesNotMatch(fs.readFileSync(f.path,'utf8'),/Unreviewed change/);
  await p.getByRole('button',{name:'Review changes',exact:true}).click();await p.getByText('Review rejected.',{exact:false}).waitFor();
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));assert.deepEqual(offline,[]);assert.deepEqual(errors,[]);
  await c.close();console.log('PASS',engine,width,'graph edit, preview, exact diff, owner CLI apply, dirty source rejected');
 }finally{if(browser)await browser.close();fixture.kill('SIGTERM')}
}
(async()=>{for(const e of ['chromium','webkit'])for(const w of [390,1440])await one(e,w)})().catch(e=>{console.error(e);process.exitCode=1});
