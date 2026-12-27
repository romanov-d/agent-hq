/* Actual dashboard, SQLite, card icon picker, project workspace and global picker. */
const assert=require('node:assert/strict'),path=require('node:path'),cp=require('node:child_process'),readline=require('node:readline');
const pw=require(process.env.PLAYWRIGHT_MODULE||'playwright');
async function one(engine,width){
 const fixture=cp.spawn(process.env.PYTHON||'python3',[path.join(__dirname,'project_identity_browser_fixture.py')],{stdio:['ignore','pipe','inherit'],env:{...process.env,PYTHONDONTWRITEBYTECODE:'1'}});let browser;
 try{
  const f=await new Promise((resolve,reject)=>{const rl=readline.createInterface({input:fixture.stdout});rl.once('line',s=>{rl.close();try{resolve(JSON.parse(s))}catch(e){reject(e)}});fixture.once('exit',code=>reject(Error('Fixture exited '+code)))});
  browser=await pw[engine].launch({headless:true});const contexts=[],errors=[],outside=[];
  async function page(){
   const ctx=await browser.newContext({viewport:{width,height:900},colorScheme:'light'});contexts.push(ctx);
   await ctx.route('**/*',r=>{if(new URL(r.request().url()).origin!==f.origin){outside.push(r.request().url());return r.abort()}return r.continue()});
   const p=await ctx.newPage();p.on('pageerror',e=>errors.push(String(e)));p.setDefaultTimeout(10000);await p.goto(f.origin+'/#projects');return p
  }
  const p=await page(),stale=await page();
  const a=q=>q.locator('.ws-projects [data-pvi-edit="'+f.a+'"]'),b=q=>q.locator('.ws-projects [data-pvi-edit="'+f.b+'"]'),dialog=q=>q.locator('.pvi-dialog');
  async function choose(q,icon,color){await dialog(q).getByRole('button',{name:icon,exact:true}).click();await dialog(q).getByRole('button',{name:color,exact:true}).click()}
  await a(p).click();await dialog(p).waitFor();await a(stale).click();await dialog(stale).waitFor();
  await choose(p,'Automation','Teal');
  assert.match(p.url(),/#projects$/);assert.equal(await p.locator('hq-project-workspace').count(),0);
  if(engine==='chromium'&&width===1440&&process.env.PROJECT_IDENTITY_SCREENSHOT)await dialog(p).screenshot({path:process.env.PROJECT_IDENTITY_SCREENSHOT,animations:'disabled'});
  await dialog(p).getByRole('button',{name:'Save',exact:true}).click();await dialog(p).waitFor({state:'detached'});
  await a(p).locator('[data-pvi-icon="robot"][data-pvi-color="teal"]').waitFor();
  assert.equal(await b(p).locator('[data-pvi-icon="folder"][data-pvi-color="neutral"]').count(),1);
  await choose(stale,'Target','Rose');await dialog(stale).getByRole('button',{name:'Save',exact:true}).click();
  await dialog(stale).getByText('Changed in another window.',{exact:false}).waitFor();
  await dialog(stale).getByRole('button',{name:'Cancel',exact:true}).click();await a(stale).locator('[data-pvi-icon="robot"][data-pvi-color="teal"]').waitFor();
  await p.reload();await a(p).locator('[data-pvi-icon="robot"][data-pvi-color="teal"]').waitFor();
  await p.getByRole('button',{name:'Open project Alpha fixture',exact:true}).click({position:{x:130,y:15}});
  await p.locator('.pw-project-mark [data-pvi-icon="robot"][data-pvi-color="teal"]').waitFor();
  await p.locator('.pw-project-mark').click();await dialog(p).getByRole('button',{name:'Close',exact:true}).click();
  const picker=p.locator(width<641?'#mobile-project':'#shell-project');await picker.click();
  const option=p.getByRole('option',{name:'Alpha fixture',exact:false});await option.waitFor();
  assert.equal(await option.locator('[data-pvi-icon="robot"][data-pvi-color="teal"]').count(),1);
  await option.click();await p.locator(width<641?'#mobile-project':'#shell-project').locator('[data-pvi-icon="robot"][data-pvi-color="teal"]').waitFor();
  await p.locator('#workspace-task-project + .hq-picker-trigger [data-pvi-icon="robot"][data-pvi-color="teal"]').waitFor();
  await p.goto(f.origin+'/#projects');await a(p).click();await dialog(p).getByRole('button',{name:'Reset',exact:true}).click();
  await dialog(p).getByRole('button',{name:'Save',exact:true}).click();await a(p).locator('[data-pvi-icon="folder"][data-pvi-color="neutral"]').waitFor();
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  assert.deepEqual(errors,[]);assert.deepEqual(outside,[]);
  await Promise.all(contexts.map(ctx=>ctx.close()));console.log('PASS',engine,width,'icon/color persisted across reload, scope isolation, stale rejected, card/workspace/picker and reset')
 }finally{if(browser)await browser.close();fixture.kill('SIGTERM')}
}
(async()=>{for(const engine of ['chromium','webkit'])for(const width of [320,390,1440])await one(engine,width)})().catch(e=>{console.error(e);process.exitCode=1});
