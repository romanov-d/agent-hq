/* Actual scoped settings and user-facing usage from a synthetic full dashboard. */
const assert=require('node:assert/strict'),path=require('node:path'),readline=require('node:readline'),{spawn}=require('node:child_process');
const pw=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const fixture=spawn(process.env.PYTHON||'python3',[path.join(__dirname,'design_review_fixture.py')],{cwd:path.resolve(__dirname,'..'),env:{...process.env,PYTHONDONTWRITEBYTECODE:'1'},stdio:['pipe','pipe','inherit']});
async function ready(){const rl=readline.createInterface({input:fixture.stdout});try{return JSON.parse((await rl[Symbol.asyncIterator]().next()).value)}finally{rl.close()}}
(async()=>{try{const f=await ready();for(const engine of ['chromium','webkit']){
 const browser=await pw[engine].launch({headless:true});try{for(const [width,theme] of [[1440,'dark'],[390,'light']]){
  const ctx=await browser.newContext({viewport:{width,height:820},colorScheme:theme,reducedMotion:'reduce'}),p=await ctx.newPage(),errors=[],writes=[],outside=[];p.on('pageerror',e=>errors.push(String(e)));
  await ctx.route('**/*',r=>{const q=r.request();if(new URL(q.url()).origin!==f.url){outside.push(q.url());return r.abort()}if(q.method()==='POST'&&q.postDataJSON()?.action==='project_set')writes.push(q.postDataJSON());return r.continue()});
  const url=f.url+'/?open=project:'+f.pid+'&project='+f.token+'&tab=settings#projects';
  await p.goto(url);await p.getByRole('heading',{name:'Project settings',exact:true}).waitFor();
  const baseline=await p.evaluate(async()=>await(await fetch('/api/state')).json());
  const row=baseline.projects.find(x=>x.id===f.pid),other=baseline.projects.find(x=>x.id!==f.pid);
  assert.equal(await p.getByRole('button',{name:'Open Appearance',exact:true}).count(),0);
  await p.getByRole('button',{name:'Edit project settings',exact:true}).click();
  const choose=async(field,option,value)=>{
   const native=p.locator('#ws-field-'+field);await native.waitFor({state:'attached'});
   const trigger=p.locator('#ws-field-'+field+' + button.hq-picker-trigger');await trigger.click();
   const response=p.waitForResponse(r=>r.url().endsWith('/api/action')&&r.request().postDataJSON()?.action==='project_set');
   await p.getByRole('option',{name:option,exact:true}).click();assert.equal((await response).status(),200);
   await p.waitForFunction(([id,v])=>document.querySelector(id)?.value===v,['#ws-field-'+field,value]);
   await p.waitForFunction(()=>!loading);
  };
  const status=row.status==='paused'?'active':'paused',section=row.section==='bot'?'app':'bot',priority=row.priority===1?'2':'1';
  await choose('status',status==='paused'?'Paused':'Active',status);
  await choose('section',section==='bot'?'Bots':'Web apps',section);
  await choose('priority',priority==='1'?'P1 high':'P2 normal',priority);
  await p.getByRole('button',{name:'Close details',exact:true}).click();
  await p.reload();await p.getByRole('heading',{name:'Project settings',exact:true}).waitFor();
  const after=await p.evaluate(async()=>await(await fetch('/api/state')).json()),changed=after.projects.find(x=>x.id===f.pid);
  assert.equal(changed.status,status);assert.equal(changed.section,section);assert.equal(changed.priority,Number(priority));
  assert.equal(changed.scope_token,row.scope_token);assert.ok(changed.updated_at>=row.updated_at);
  assert.deepEqual(after.projects.find(x=>x.id===other.id),other);
  assert.equal(writes.length,3);assert.ok(writes.every(w=>w.id===f.pid&&w.project_token===f.token));
  assert.equal(await p.locator('.pw-settings .pw-data').filter({hasText:'Priority'}).locator('strong').innerText(),'P'+priority);
  assert.ok(await p.locator('.pw-settings-actions').evaluate(e=>parseFloat(getComputedStyle(e).gap)>=8));
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
  assert.deepEqual(errors,[]);assert.deepEqual(outside,[]);await ctx.close();console.log('PASS project settings',engine,width,theme,'three scoped changes persisted and other project unchanged');
 }}finally{await browser.close()}
}}finally{fixture.stdin.end('\n')}})().catch(e=>{console.error(e);process.exitCode=1;fixture.stdin.end('\n')});
