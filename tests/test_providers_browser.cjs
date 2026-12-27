/* Dashboard metadata fixture. No live model or provider session. */
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),os=require('node:os');
const {spawn,execFileSync}=require('node:child_process');
const net=require('node:net');
const root=path.resolve(__dirname,'..');
let pw;try{pw=require(process.env.PLAYWRIGHT_MODULE||'playwright')}catch{}
const reserve=()=>new Promise(resolve=>{const s=net.createServer();s.listen(0,'127.0.0.1',()=>{const p=s.address().port;s.close(()=>resolve(p))})});
const sleep=n=>new Promise(r=>setTimeout(r,n));
for(const [engine,width,theme] of [['chromium',320,'dark'],['webkit',1440,'light']]){
 test('provider capabilities and profiles: '+engine+'/'+width,{skip:!pw,timeout:45000},async()=>{
  const dir=fs.mkdtempSync(path.join(os.tmpdir(),'hq-provider-ui-')),db=path.join(dir,'sandbox.db'),cli=path.join(root,'bin','agent-hq');
  let child,browser;
  try{
   const env={...process.env,HOME:dir,AGENTHQ_DB:db,PYTHONDONTWRITEBYTECODE:'1'};
   execFileSync(cli,['sandbox','init','--db',db],{env});
   const fixture=[
    'from agenthq import core,mission,providers',
    'c=core.connect()',
    'p=core.register(c,"/tmp/example-provider-project")',
    'm=mission.create_mission(c,p["id"],"Provider fixture")',
    'mission.add_task(c,m["id"],"Native synthetic",provider_profile={"model":"example-"+"x"*120,"effort":"high","role":"tester"})',
    'mission.add_task(c,m["id"],"Secondary synthetic",provider_profile={"provider":"opencode","role":"reviewer"})',
    'j=mission.claim_next(c,m["id"],"synthetic-worker")',
    'providers.record_run(c,j,j["provider_profile"],{"session_id":"PRIVATE-NATIVE-ID","outcome":"provider_auth_suspected","events":3,"observed_terminal":True})',
    'mission.finish_attempt(c,j["id"],j["lease_token"],"blocked",message="Synthetic authentication diagnostic")'
   ].join('\n');
   execFileSync('python3',['-c',fixture],{cwd:root,env});
   const port=await reserve(),url='http://127.0.0.1:'+port;
   child=spawn(cli,['ui','--port',String(port),'--no-open'],{env,stdio:'ignore'});
   for(let i=0;i<100;i++){try{if((await fetch(url+'/api/state')).ok)break}catch{}await sleep(50)}
   browser=await pw[engine].launch({headless:true});const page=await browser.newPage({viewport:{width,height:844},colorScheme:theme}),errors=[];
   page.on('pageerror',e=>errors.push(String(e)));
   await page.goto(url+'/#missions');page.setDefaultTimeout(7500);await page.locator('[data-mtask="1"]').click();await page.locator('[data-run-summary="1"]').click();
   await page.getByText('Possible authentication failure',{exact:false}).waitFor();await page.getByText('Native session observed',{exact:false}).waitFor();
   assert.match(await page.locator('.provider-profile-label').innerText(),/high · tester/);
   assert.doesNotMatch(await page.locator('#app').innerText(),/PRIVATE-NATIVE-ID/);
   assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
   await page.locator('[data-mtask="2"]').click();await page.getByText('Native launch not validated',{exact:false}).waitFor();
   await page.goto(url+'/#access');await page.getByRole('heading',{name:'Provider runtimes'}).waitFor();
   assert.match(await page.locator('#app').innerText(),/OpenCode|Claude Code|GitHub Copilot CLI/);
   assert.ok(await page.getByText('Launch not validated',{exact:true}).count()>=3);
   assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
   assert.deepEqual(errors,[]);
  }finally{if(browser)await browser.close();if(child&&child.exitCode===null){const exited=new Promise(r=>child.once('exit',r));child.kill();await exited}fs.rmSync(dir,{recursive:true,force:true})}
 });
}
