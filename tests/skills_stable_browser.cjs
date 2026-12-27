/* Actual dashboard and project registry fixture. Assert DOM continuity, not just pixels. */
const assert=require('node:assert/strict'),path=require('node:path'),cp=require('node:child_process'),readline=require('node:readline');
const pw=require(process.env.PLAYWRIGHT_MODULE||'playwright');
async function run(engine,width){
 const fixture=cp.spawn(process.env.PYTHON||'python3',[path.join(__dirname,'project_identity_browser_fixture.py')],{stdio:['ignore','pipe','inherit'],env:{...process.env,PYTHONDONTWRITEBYTECODE:'1'}});let browser;
 try{
  const f=await new Promise((resolve,reject)=>{const rl=readline.createInterface({input:fixture.stdout});rl.once('line',s=>{rl.close();try{resolve(JSON.parse(s))}catch(e){reject(e)}});fixture.once('exit',code=>reject(Error('Fixture exited '+code)))});
  browser=await pw[engine].launch({headless:true});const context=await browser.newContext({viewport:{width,height:900}});const p=await context.newPage();p.setDefaultTimeout(10000);
  const errors=[],requests=[];p.on('pageerror',e=>errors.push(String(e)));p.on('request',q=>{if(q.method()==='POST'&&q.url().endsWith('/api/action'))requests.push(q.postDataJSON())});
  await context.route('**/*',r=>new URL(r.request().url()).origin===f.origin?r.continue():r.abort());
  await p.goto(f.origin+'/#skills');const reg=p.locator('hq-project-registry[kind=skill]');
  await reg.locator('select[data-r-project] + button').click();await p.getByRole('option',{name:'Alpha fixture',exact:false}).click();
  await p.locator('[data-skill-summary]').filter({hasText:'Alpha fixture'}).waitFor();
  await p.evaluate(()=>{window.__skillRegistry=document.querySelector('hq-project-registry[kind=skill]');window.__skillList=document.querySelector('#sys-skill-list');window.__detail=document.querySelector('#sys-skill-detail');});
  const button=p.locator('[data-system-skill="agent-hq"]'),detail=p.locator('#sys-skill-detail');
  await detail.locator('details.sys-skill-content summary').click();assert.equal(await detail.locator('details.sys-skill-content').getAttribute('open'),'');
  const prior=requests.filter(r=>r.action==='registry_inspect').length;
  await button.click();
  assert.ok(await p.evaluate(()=>document.querySelector('hq-project-registry[kind=skill]')===window.__skillRegistry),'registry remounted on repeated skill click');
  assert.equal(await detail.locator('details.sys-skill-content').getAttribute('open'),'');
  await p.locator('[data-system-skill="ui-design"]').click();
  assert.ok(await p.evaluate(()=>document.querySelector('#sys-skill-list')===window.__skillList&&document.querySelector('#sys-skill-detail')===window.__detail&&document.querySelector('hq-project-registry[kind=skill]')===window.__skillRegistry),'whole page remounted on skill change');
  assert.equal(await p.locator('[data-system-skill="ui-design"]').getAttribute('aria-pressed'),'true');
  assert.equal(await reg.locator('select[data-r-project]').inputValue(),String(f.a));
  assert.equal(requests.filter(r=>r.action==='registry_inspect').length,prior);
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  assert.deepEqual(errors,[]);await context.close();console.log('PASS',engine,width,'stable skill list/registry, reopened instructions preserved, no duplicate registry read');
 }finally{if(browser)await browser.close();fixture.kill('SIGTERM')}
}
(async()=>{for(const e of (process.env.SKILL_ENGINE?[process.env.SKILL_ENGINE]:['chromium','webkit']))for(const w of [390,1440])await run(e,w)})().catch(e=>{console.error(e);process.exitCode=1});
