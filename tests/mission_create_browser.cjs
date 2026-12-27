/* Real local mission create/queue in a disposable SQLite only. */
const assert=require('node:assert/strict'),path=require('node:path'),cp=require('node:child_process'),rl=require('node:readline');
const pw=require(process.env.PLAYWRIGHT_MODULE||'playwright');
async function fixture(){
 const p=cp.spawn('python3',[path.join(__dirname,'mission_create_browser_fixture.py')],{stdio:['pipe','pipe','inherit'],env:process.env});
 const exit=new Promise((res,rej)=>{p.once('exit',res);p.once('error',rej)});
 const lines=rl.createInterface({input:p.stdout});const url=await new Promise((res,rej)=>{lines.once('line',res);p.once('error',rej);p.once('exit',code=>rej(Error('fixture exit '+code)))});
 assert.match(url,/^http:\/\/127\.0\.0\.1:\d+$/);
 return {url,stop:async()=>{p.stdin.end('stop\n');assert.equal(await exit,0);lines.close()}};
}
(async()=>{let passed=0;
 for(const engine of ['chromium','webkit']){
  const browser=await pw[engine].launch({headless:true});
  try{for(const width of [1440,390]){
   const fx=await fixture();const c=await browser.newContext({viewport:{width,height:900},colorScheme:width===390?'dark':'light'});
   try{
    const page=await c.newPage();const errors=[];
    page.on('pageerror',e=>errors.push(String(e)));page.on('console',m=>{if(m.type()==='error')errors.push(m.text())});
    await page.route('**/*',r=>r.request().url().startsWith(fx.url+'/')?r.continue():r.abort());
    await page.goto(fx.url+'/#missions');
    await page.getByRole('heading',{name:'Mission control',exact:true}).waitFor({timeout:12000});
    await page.locator('#mission-project-scope').selectOption({label:'Fixture alpha'},{force:true});
    await page.getByRole('button',{name:'New mission',exact:true}).click();
    await page.getByLabel('Mission title',{exact:true}).fill('Create a real plan');
    await page.getByRole('button',{name:'Create mission',exact:true}).click();
    await page.getByRole('heading',{name:'Create a real plan',exact:true}).waitFor();
    await page.getByRole('button',{name:'Add task',exact:true}).click();
    await page.getByLabel('Task title',{exact:true}).fill('Deliver scoped task');
    await page.getByLabel('Acceptance criteria',{exact:true}).fill('Review expected changes.');
    await page.getByLabel('Add Git whitespace check').check();
    await page.getByRole('button',{name:'Add to queue',exact:true}).click();
    await page.getByRole('button',{name:/Deliver scoped task/}).waitFor();
    const state=await page.evaluate(async()=>await (await fetch('/api/state')).json());
    assert.equal(state.mission_control.missions.length,1);assert.equal(state.mission_control.tasks.length,1);
    assert.equal(state.mission_control.tasks[0].status,'queued');assert.equal(state.mission_control.tasks[0].check_count,1);
    assert.equal(state.mission_control.attempts.length,0);assert.equal(state.mission_control.evidence.length,0);
    assert.equal(state.projects.find(x=>x.id===state.mission_control.missions[0].project_id).name,'Fixture alpha');
    if(process.env.MISSION_SCREENSHOTS&&engine==='chromium')await page.screenshot({path:path.join(process.env.MISSION_SCREENSHOTS,'mission-created-'+width+'.png'),fullPage:true});
    await page.locator('#mission-project-scope').selectOption({label:'Fixture beta'},{force:true});
    await page.getByRole('heading',{name:'No missions yet',exact:true}).waitFor();
    assert.equal(await page.getByText('Create a real plan',{exact:true}).count(),0);
    // Shell selection overrides the view's remembered local project.
    await page.locator(width===390?'#mobile-project-select':'#shell-project-select').selectOption({label:'Fixture alpha'},{force:true});
    await page.goto(fx.url+'/#missions');
    await page.getByRole('heading',{name:'Create a real plan',exact:true}).waitFor();
    assert.equal(await page.locator('#mission-project-scope').count(),0);
    assert.match(await page.locator('.mission-scope-label').innerText(),/Fixture alpha/);
    await page.getByRole('button',{name:'New mission',exact:true}).click();
    assert.equal(await page.locator('#mission-create-project option').count(),2);
    assert.equal(await page.locator('#mission-create-project option').last().innerText(),'Fixture alpha');
    await page.getByRole('button',{name:'Cancel',exact:true}).click();
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
    assert.deepEqual(errors,[]);
    passed++;console.log('PASS',engine,width);
   }finally{await c.close();await fx.stop()}
  }}finally{await browser.close()}
 } console.log('Mission creation browser PASS',passed);
})().catch(e=>{console.error(e);process.exitCode=1});
