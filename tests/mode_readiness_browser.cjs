/* Real packaged Access route + real readiness endpoint, disposable workspace.
   No outbound request, no authorization/runtime side effects. */
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),cp=require('node:child_process'),readline=require('node:readline');
const pw=require(process.env.PLAYWRIGHT_MODULE||'playwright');
async function run(engine,width){
 const fixture=cp.spawn(process.env.PYTHON||'python3',[path.join(__dirname,'mode_readiness_browser_fixture.py')],{stdio:['ignore','pipe','inherit'],env:{...process.env,PYTHONDONTWRITEBYTECODE:'1'}});let browser;
 try{
  const f=await new Promise((resolve,reject)=>{const rl=readline.createInterface({input:fixture.stdout});rl.once('line',s=>{rl.close();try{resolve(JSON.parse(s))}catch(e){reject(e)}});fixture.once('exit',code=>reject(Error('Fixture exited '+code)))});
  const before=fs.readFileSync(f.db);
  browser=await pw[engine].launch({headless:true});const context=await browser.newContext({viewport:{width,height:900},colorScheme:'light'});
  let hold=null,delayPrivate=false,fail=false;
  const errors=[],outside=[],requests=[];
  await context.route('**/*',async r=>{
   const request=r.request();if(new URL(request.url()).origin!==f.origin){outside.push(request.url());return r.abort()}
   if(request.method()==='POST'&&request.url().endsWith('/api/action')){
    const body=request.postDataJSON();requests.push(body);
    if(body.action==='selfhost_mode_readiness'){
     if(fail){fail=false;return r.abort()}
     if(delayPrivate&&body.mode==='private'){hold=r;delayPrivate=false;return}
    }
   }
   await r.continue();
  });
  const p=await context.newPage();p.setDefaultTimeout(15000);p.on('pageerror',e=>errors.push(String(e)));
  await p.goto(f.origin+'/#access');
  const result=p.locator('[data-mode-result]');
  await p.getByRole('heading',{name:'Solo readiness',exact:true}).waitFor();
  assert.equal(await result.getAttribute('data-result-state'),'prerequisites-pass');
  assert.equal(await result.getByText('Runtime not verified',{exact:true}).count(),1);
  assert.equal(await p.getByRole('heading',{name:'Provider runtimes'}).count(),1);
  assert.equal(await p.locator('.sys-access hq-project-registry').count(),0);
  assert.equal(await p.getByRole('button',{name:'Open MCP',exact:true}).count(),1);
  assert.equal(await p.getByRole('heading',{name:'Browser MCP package pins'}).count(),0);
  assert.ok(await p.locator('.sys-access .sys-access-row').evaluateAll(rows=>rows.length>0&&rows.every(row=>getComputedStyle(row).alignItems==='center')));
  const provider=p.locator('.mode-provider').filter({hasText:'OpenCode'});
  assert.match(await provider.innerText(),/On server PATH/);assert.match(await provider.innerText(),/Launch not validated/);
  assert.match(await provider.innerText(),/Authorization\s+Not verified/);assert.match(await provider.innerText(),/Model access\s+Not verified/);
  delayPrivate=true;await p.getByRole('button',{name:'Private remote',exact:false}).click();
  await p.getByRole('button',{name:'Solo',exact:false}).click();
  await p.getByRole('heading',{name:'Solo readiness',exact:true}).waitFor();
  for(let i=0;!hold&&i<20;i++)await p.waitForTimeout(50);assert.ok(hold);await hold.continue();await p.waitForTimeout(150);
  assert.equal(await result.getByText('Solo readiness',{exact:true}).count(),1);
  assert.equal(await p.locator('[data-target-mode=team]').count(),0);
  assert.equal(await p.getByText('Organization SSO',{exact:true}).count(),0);
  await p.evaluate(()=>{const key=Object.keys(localStorage).find(k=>k.startsWith('agent-hq.mode-choice:'));if(key)localStorage.setItem(key,'team')});
  await p.reload();await p.getByRole('heading',{name:'Solo readiness',exact:true}).waitFor();
  assert.equal(await p.getByRole('button',{name:'Solo',exact:false}).getAttribute('aria-pressed'),'true');
  if(width===1440&&engine==='chromium'&&process.env.MODE_READINESS_SCREENSHOT){
   await p.setViewportSize({width,height:1450});
   await p.evaluate(()=>scrollTo(0,document.querySelector('hq-mode-readiness').getBoundingClientRect().top+scrollY-80));
   await p.locator('hq-mode-readiness').screenshot({path:process.env.MODE_READINESS_SCREENSHOT,animations:'disabled'});
   await p.setViewportSize({width,height:900});
  }
  await p.getByRole('button',{name:'Private remote',exact:false}).click();await p.getByRole('heading',{name:'Private remote readiness',exact:true}).waitFor();
  assert.equal(await result.getAttribute('data-result-state'),'blocked');
  assert.match(await result.innerText(),/Private TLS\/auth unverified/);
  await p.getByRole('button',{name:'Solo',exact:false}).click();await p.getByRole('heading',{name:'Solo readiness',exact:true}).waitFor();
  fs.chmodSync(f.db,0o644);await p.getByRole('button',{name:'Refresh readiness',exact:true}).click();await p.getByRole('heading',{name:'Solo readiness',exact:true}).waitFor();
  assert.equal(await result.getAttribute('data-result-state'),'blocked');assert.match(await result.innerText(),/Owner-only permissions needed/);
  fs.chmodSync(f.db,0o600);
  fail=true;await p.getByRole('button',{name:'Refresh readiness',exact:true}).click();await p.getByText('Readiness unavailable.',{exact:false}).waitFor();
  assert.equal(await result.getAttribute('data-result-state'),'unavailable');assert.equal(await result.getByText('Local prerequisites passed',{exact:true}).count(),0);
  assert.ok(requests.filter(r=>r.action==='selfhost_mode_readiness').every(r=>Object.keys(r).length===2&&['solo','private'].includes(r.mode)));
  assert.deepEqual(fs.readFileSync(f.db),before);assert.equal(fs.existsSync(f.marker),false);
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));assert.deepEqual(errors,[]);assert.deepEqual(outside,[]);
  await context.close();console.log('PASS',engine,width,'solo/private, preference reload, stale response ignored, permissions blocker, failure, no provider launch or workspace write')
 }finally{if(browser)await browser.close();fixture.kill('SIGTERM')}
}
(async()=>{for(const e of ['chromium','webkit'])for(const w of [390,1440])await run(e,w)})().catch(e=>{console.error(e);process.exitCode=1});
