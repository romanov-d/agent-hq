/* Actual scoped P3 projections and local-only controls, Chromium/WebKit. */
const{test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs/promises'),path=require('node:path'),os=require('node:os');
const{spawn,execFileSync}=require('node:child_process');
const root=path.resolve(__dirname,'..'),python=process.env.PYTHON||'python3',pw=require(process.env.PLAYWRIGHT_MODULE||'playwright');
for(const [engine,width] of [['chromium',1440],['webkit',390]]){
 test('all P3 screens scope, read controls and safe drafts / '+engine,{timeout:65000},async()=>{
  const dir=await fs.mkdtemp(path.join(os.tmpdir(),'hq-p3-polish-')),fixture=path.join(dir,'fixture'),env={...process.env,HOME:dir,CODEX_HOME:path.join(dir,'codex'),PYTHONPATH:root,PYTHONDONTWRITEBYTECODE:'1',AGENTHQ_DB:path.join(fixture,'ecosystem.db')};
  let server,browser;
  try{
   execFileSync(python,['-B','demo/ecosystem_demo.py','--root',fixture],{cwd:root,env});
   server=spawn(python,['-u','-c',"from agenthq.server import Handler,ThreadingHTTPServer; s=ThreadingHTTPServer(('127.0.0.1',0),Handler); print(s.server_port); s.serve_forever()"],{cwd:root,env,stdio:['ignore','pipe','inherit']});
   const port=await new Promise((ok,no)=>{server.stdout.once('data',d=>ok(Number(d.toString().trim())));server.once('error',no);server.once('exit',c=>no(Error('server stopped '+c)))});
   const url='http://127.0.0.1:'+port;browser=await pw[engine].launch();const page=await browser.newPage({viewport:{width,height:900}}),errors=[],outside=[],unexpected=[];
   page.on('pageerror',e=>errors.push(String(e)));await page.route('**/*',r=>{const req=r.request();if(new URL(req.url()).origin!==url){outside.push(req.url());return r.abort()}
   if(req.method()==='POST'&&!req.postDataJSON()?.action?.startsWith('p3_')&&!['workflow_marketplace','workflow_review','project_context'].includes(req.postDataJSON()?.action)){unexpected.push(req.postDataJSON()?.action);return r.abort()}return r.continue()});
   const go=async(hash,title)=>{await page.goto(url+'/#'+hash);await page.getByRole('heading',{name:title,exact:true}).waitFor()};
   const pick=async(id,name)=>{await page.locator('#'+id+' + .hq-picker-trigger').click();await page.getByRole('option',{name,exact:false}).click()};
   const fit=async()=>assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
   await go('extensions','Extensions');assert.equal(await page.locator('[data-eco-refresh]').isDisabled(),true);await pick('eco-project','Ecosystem demo');
   await page.getByText('evidence-review · 1.0.0',{exact:true}).waitFor();
   await page.getByRole('button',{name:'Inspect package'}).click();await page.getByRole('heading',{name:'Package record'}).waitFor();
   await page.getByRole('button',{name:'Inspect extension'}).click();await page.getByRole('heading',{name:'Extension review'}).waitFor();
   assert.equal(await page.getByRole('button',{name:/^Install|^Run extension/}).count(),0);await fit();
   await pick('eco-project','Companion demo');await page.getByText('No reviewed package records for this project.',{exact:true}).waitFor();assert.equal(await page.getByRole('heading',{name:'Extension review'}).count(),0);
   await page.locator('[data-eco-refresh]').click();await page.getByText('No reviewed package records for this project.',{exact:true}).waitFor();
   // Returning to the page remembers its exact manual choice only until an
   // intentional global project change / clear.
   await page.evaluate(()=>{navigate('Artifacts');navigate('Extensions')});
   await page.getByText('No reviewed package records for this project.',{exact:true}).waitFor();
   assert.match(await page.locator('#eco-project option:checked').innerText(),/Companion/);
   await page.evaluate(async()=>{await pickerSelectBoard('1',true);navigate('Extensions')});
   await page.getByText('evidence-review · 1.0.0',{exact:true}).waitFor();
   assert.match(await page.locator('#eco-project option:checked').innerText(),/Ecosystem/);
   await page.evaluate(async()=>{await pickerSelectBoard('',true);navigate('Extensions')});
   await page.getByText('Choose a registered repository to inspect its local records.',{exact:true}).waitFor();
   assert.equal(await page.locator('#eco-project').inputValue(),'');
   await go('artifacts','Artifacts');await pick('eco-project','Ecosystem demo');await page.getByRole('button',{name:'Inspect artifacts'}).click();await page.getByRole('button',{name:'Preview architecture.mmd'}).click();
   await page.getByRole('heading',{name:'Artifact preview'}).waitFor();assert.ok(await page.locator('.eco-diagram-scroll svg').count());await page.getByRole('button',{name:'Build knowledge map'}).click();await page.getByRole('heading',{name:'Source-linked knowledge'}).waitFor();await fit();
   await go('proof-exchange','Proof exchange');await pick('eco-project','Ecosystem demo');await page.getByRole('button',{name:'Inspect',exact:true}).first().click();await page.getByRole('heading',{name:'Current evidence inspection'}).waitFor();await page.getByText('source rechecked',{exact:true}).waitFor();await fit();
   await go('evaluation-lab','Evaluation Lab');await page.getByRole('heading',{name:'Development cases'}).waitFor();await page.getByText('Model calls: 0.',{exact:false}).waitFor();await page.getByRole('button',{name:'Reload report'}).click();await page.getByRole('heading',{name:'Holdout cases'}).waitFor();await fit();
   await page.getByRole('heading',{name:'Saved example'}).waitFor();
   await page.locator('[data-run]').click();
   await page.getByRole('heading',{name:'Fresh local result'}).waitFor();
   await page.locator('[data-garden-content] summary').last().click();
   assert.match(await page.locator('[data-garden-content]').innerText(),/guarded-v1/);
   await fit();
   await go('routing-&-releases','Routing & releases');await pick('eco-project','Ecosystem demo');await page.getByRole('button',{name:'Inspect policy'}).click();await page.getByRole('heading',{name:'Policy inspection'}).waitFor();await page.getByRole('button',{name:'Inspect release'}).click();await page.getByRole('heading',{name:'Recorded release'}).waitFor();await fit();
   await go('integration-receipts','Integration receipts');await pick('eco-project','Ecosystem demo');await page.getByRole('button',{name:'Inspect receipt'}).click();await page.getByRole('heading',{name:'Imported receipt'}).waitFor();await page.getByText('provider authenticated',{exact:true}).waitFor();await fit();
   await go('workflow-builder','Workflow builder');await pick('wb-project','Ecosystem demo');await page.getByRole('heading',{name:'Workflow graph'}).waitFor();
   await page.getByRole('button',{name:'Attach reference',exact:true}).first().click();await page.getByRole('button',{name:'Review draft',exact:true}).click();await page.getByRole('heading',{name:'Review candidate'}).waitFor();await fit();
   page.once('dialog',d=>d.dismiss());await pick('wb-project','Companion demo');await page.getByRole('heading',{name:'Workflow graph'}).waitFor();assert.equal(await page.locator('#wb-project option:checked').innerText(),'Ecosystem demo');
   page.once('dialog',d=>d.accept());await pick('wb-project','Companion demo');await page.getByRole('heading',{name:'Workflow graph'}).waitFor();assert.equal(await page.locator('#wb-project option:checked').innerText(),'Companion demo');
   await page.getByText('No extension or community package recorded.',{exact:false}).waitFor();
   assert.deepEqual(errors,[]);assert.deepEqual(outside,[]);assert.deepEqual(unexpected,[])
  }finally{if(browser)await browser.close();if(server&&server.exitCode===null){const done=new Promise(r=>server.once('exit',r));server.kill();await done}await fs.rm(dir,{recursive:true,force:true})}
 })
}
