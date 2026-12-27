/* Real project-scoped source read; archived evidence never appears by default. */
const assert=require('node:assert/strict'),path=require('node:path'),cp=require('node:child_process'),readline=require('node:readline');
const pw=require(process.env.PLAYWRIGHT_MODULE||'playwright');
async function one(engine,width){
 const fixture=cp.spawn(process.env.PYTHON||'python3',[path.join(__dirname,'artifact_graph_browser_fixture.py')],{stdio:['ignore','pipe','inherit'],env:{...process.env,PYTHONDONTWRITEBYTECODE:'1'}});let browser;
 try{
  const f=await new Promise((resolve,reject)=>{const rl=readline.createInterface({input:fixture.stdout});rl.once('line',s=>{rl.close();try{resolve(JSON.parse(s))}catch(e){reject(e)}});fixture.once('exit',code=>reject(Error('Fixture exited '+code)))});
  const sha=cp.execFileSync('git',['-C',path.dirname(f.path),'rev-parse','HEAD'],{encoding:'utf8'}).trim();
  browser=await pw[engine].launch({headless:true});const context=await browser.newContext({viewport:{width,height:900}});
  const requests=[],errors=[],outside=[];
  await context.route('**/*',r=>{const q=r.request();if(new URL(q.url()).origin!==f.origin){outside.push(q.url());return r.abort()}if(q.method()==='POST')requests.push(q.postDataJSON());return r.continue()});
  const p=await context.newPage();p.setDefaultTimeout(12000);p.on('pageerror',e=>errors.push(String(e)));
  for(const [route,archived,cli] of [['crash-lab','Compatibility matrix','qa collect ATTEMPT_ID crash'],['security-gate','Recorded security rehearsal','qa collect ATTEMPT_ID security'],['visual-proof','Synthetic browser evidence','qa collect ATTEMPT_ID browser']]){
   await p.goto(f.origin+'/#'+route);const scope=p.locator('hq-verification-project'),choice=scope.locator('select');
   await scope.getByRole('heading',{name:'Choose a project',exact:true}).waitFor();
   assert.equal(await p.getByRole('heading',{name:archived,exact:true}).count(),0);
   await choice.locator('xpath=following-sibling::button').click();await p.getByRole('option',{name:'Graph editor fixture',exact:false}).click();
   await scope.getByRole('heading',{name:'No project report recorded',exact:true}).waitFor();assert.match(await scope.innerText(),new RegExp(sha));
   assert.equal(await choice.inputValue(),String(f.project_id));
   await scope.getByText('Run on this project (CLI)',{exact:true}).click();assert.match(await scope.innerText(),new RegExp(cli));
   assert.equal(await p.getByRole('heading',{name:archived,exact:true}).count(),0);
   await p.getByText('Archived example',{exact:true}).click();await p.getByRole('heading',{name:archived,exact:true}).waitFor();
   const reads=requests.filter(r=>r.action==='p3_qa_reports').length;
   if(route==='crash-lab'){
    await p.locator('[data-crash-index]').last().click();await p.getByRole('heading',{name:archived,exact:true}).waitFor();
    assert.equal(await choice.inputValue(),String(f.project_id));assert.equal(requests.filter(r=>r.action==='p3_qa_reports').length,reads);
   }
   await p.getByText('Archived example',{exact:true}).click();await p.getByRole('heading',{name:archived,exact:true}).waitFor({state:'detached'});
   assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  }
  assert.ok(requests.length>=3&&requests.every(x=>x.action==='p3_qa_reports'&&x.project_id===f.project_id&&typeof x.project_token==='string'));assert.deepEqual(outside,[]);assert.deepEqual(errors,[]);
  await context.close();console.log('PASS',engine,width,'three project selectors, actual HEAD, honest empty reports, explicit archived example, no write/execution');
 }finally{if(browser)await browser.close();fixture.kill('SIGTERM')}
}
(async()=>{for(const e of ['chromium','webkit'])for(const w of [390,1440])await one(e,w)})().catch(e=>{console.error(e);process.exitCode=1});
