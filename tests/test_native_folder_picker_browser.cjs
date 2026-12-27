/* Native host chooser simulated at the browser boundary; actual local Git import.
   No unsolicited real macOS dialog, external network or production database. */
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),os=require('node:os'),net=require('node:net');
const {execFileSync,spawn}=require('node:child_process');const pw=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const root=fs.mkdtempSync(path.join(os.tmpdir(),'agenthq-native-picker-')),db=path.join(root,'demo.db'),repo=path.join(root,'Example repo'),manualRepo=path.join(root,'Manual repo'),cli=path.resolve(__dirname,'../bin/agent-hq');const env={...process.env,HOME:root,AGENTHQ_DB:db,PYTHONDONTWRITEBYTECODE:'1'};
const reserve=()=>new Promise(resolve=>{const s=net.createServer();s.listen(0,'127.0.0.1',()=>{let p=s.address().port;s.close(()=>resolve(p))})});const sleep=ms=>new Promise(r=>setTimeout(r,ms));
(async()=>{let server;try{
 for(const r of [repo,manualRepo]){fs.mkdirSync(r);execFileSync('git',['init','-q',r],{stdio:'ignore'});}
 execFileSync(cli,['sandbox','init','--db',db],{env,stdio:'ignore'});const port=await reserve(),url=`http://127.0.0.1:${port}`;
 server=spawn(cli,['ui','--port',String(port),'--no-open'],{env,stdio:'ignore'});for(let i=0;i<100;i++){try{if((await fetch(url+'/api/state')).ok)break}catch{}await sleep(50)}
 let passed=0;
 for(const [engine,width,theme] of [['chromium',390,'dark'],['webkit',1280,'light']]){
  const b=await pw[engine].launch({headless:true});try{
   const p=await b.newPage({viewport:{width,height:844},colorScheme:theme});let answer='cancelled',calls=0,imports=0,capability=true,gate=null;
   await p.route('**/api/state',async route=>{const response=await route.fetch();const state=await response.json();return route.fulfill({response,json:{...state,project_native_picker:capability}})});
   await p.route('**/api/action',async r=>{const a=r.request().postDataJSON();if(a?.action==='project_choose_folder'){
      calls++;assert.deepEqual(a,{action:'project_choose_folder'});if(gate)await gate;
      return r.fulfill({status:200,json:{ok:true,status:answer,path:answer==='selected'?repo:null,native:true}});
    }if(a?.action==='project_import')imports++;return r.continue();});
   const errors=[];p.on('pageerror',e=>errors.push(String(e)));await p.goto(url+'/#projects');
   const button=p.getByRole('button',{name:'Import repository',exact:true});await button.waitFor();
   assert.equal(await p.locator('.picker-import details,.picker-import summary,[data-manual-picker],#picker-root').count(),0);
   assert.equal(await p.getByText('Explore your repositories and track delivery.',{exact:true}).count(),0);
   assert.equal(await p.locator('.ws-projects .ws-metric-detail,.ws-projects .pc .sm,.ws-projects .prog').count(),0);
   const style=()=>button.evaluate(e=>{let s=getComputedStyle(e);const r=e.getBoundingClientRect();return [parseFloat(s.paddingLeft),parseFloat(s.paddingTop),r.width,r.height]});
   const normal=await style();assert.ok(normal[0]>=8);assert.ok(normal[3]>=(width<800?44:32));await button.hover();assert.deepEqual(await style(),normal);
   const before=(await(await fetch(url+'/api/state')).json()).projects.length;
   await button.click();await p.getByText('No folder selected.',{exact:true}).waitFor();assert.equal(calls,1);assert.equal(imports,0);
   assert.equal((await(await fetch(url+'/api/state')).json()).projects.length,before);
   answer='busy';await button.click();await p.getByText('A folder chooser is already open.',{exact:true}).waitFor();assert.equal(calls,2);assert.equal(imports,0);
   answer='unavailable';await button.click();await p.getByText('Folder chooser unavailable. Try again.',{exact:true}).waitFor();assert.equal(calls,3);assert.equal(imports,0);assert.equal(await p.locator('#picker-root').count(),0);
   // A selected folder may return after a user-triggered/periodic state refresh.
   answer='selected';let release;gate=new Promise(r=>{release=r});await button.click();
   for(let i=0;i<50&&calls!==4;i++)await sleep(20);assert.equal(calls,4);assert.equal(await button.isDisabled(),true);
   await p.evaluate(()=>load());await button.waitFor();assert.equal(await button.isDisabled(),true);assert.equal(imports,0);
   release();gate=null;for(let i=0;i<100&&imports!==1;i++)await sleep(30);assert.equal(imports,1);
   await p.waitForFunction(()=>S.projects.some(x=>x.name==='Example repo'));await p.locator('hq-project-workspace h1').filter({hasText:'Example repo'}).waitFor();
   assert.equal(new URL(p.url()).searchParams.get('tab'),'summary');assert.equal(await p.locator('#drawer.open').count(),0);
   for(let i=0;i<100;i++){if((await(await fetch(url+'/api/state')).json()).projects.filter(x=>x.name==='Example repo').length===1)break;await sleep(30)}
   assert.equal((await(await fetch(url+'/api/state')).json()).projects.filter(x=>x.name==='Example repo').length,1);
   // A delayed chooser must not import or steal navigation after entering a different workspace.
   await p.locator('.pw-back').click();await p.locator('.ws-projects').waitFor();
   let releaseStale;gate=new Promise(r=>{releaseStale=r});await button.click();for(let i=0;i<50&&calls!==5;i++)await sleep(20);assert.equal(calls,5);
   await p.locator('[aria-label="Open project Example repo"]').click();await p.locator('hq-project-workspace h1').filter({hasText:'Example repo'}).waitFor();
   const selectedUrl=p.url();releaseStale();gate=null;await p.waitForFunction(()=>pickerImportRun===null);assert.equal(imports,1);assert.equal(p.url(),selectedUrl);
   // For non-native hosts, a direct concise path field and import button replaces the OS action.
   capability=false;await p.locator('.pw-back').click();await p.locator('.ws-projects').waitFor();assert.equal(new URL(p.url()).searchParams.has('project'),false);await p.reload();await p.locator('#picker-root').waitFor();
   assert.equal(await p.locator('[data-native-picker],.picker-import details,.picker-import summary').count(),0);
   await p.locator('#picker-root').fill(manualRepo);await button.click();
   for(let i=0;i<100&&imports!==2;i++)await sleep(30);assert.equal(imports,2);assert.equal(calls,5);
   await p.waitForFunction(()=>S.projects.some(x=>x.name==='Manual repo'));await p.locator('hq-project-workspace h1').filter({hasText:'Manual repo'}).waitFor();assert.equal(await p.locator('#drawer.open').count(),0);
   assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));assert.deepEqual(errors,[]);passed++;
  }finally{await b.close()}
 }
 console.log('PASS',passed,'(direct native chooser response fixture, stable refresh, cancel/busy/unavailable, exact local import, non-native fallback)');
 }finally{if(server)server.kill('SIGTERM');fs.rmSync(root,{recursive:true,force:true})}})().catch(e=>{console.error(e);process.exit(1)})
