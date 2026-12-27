/* Actual HTML drag, scope/revision and keyboard fallback on synthetic local board. */
const {test}=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs/promises'),path=require('node:path'),os=require('node:os');
const {spawn,execFileSync}=require('node:child_process');
const root=path.resolve(__dirname,'..'),pw=require(process.env.PLAYWRIGHT_MODULE||'playwright'),python=process.env.PYTHON||'python3';
for(const engine of ['chromium','webkit']){
 test('real status drag and persisted task / '+engine,{timeout:45000},async()=>{
  const dir=await fs.mkdtemp(path.join(os.tmpdir(),'agenthq-drag-fixture-'));
  const env={...process.env,HOME:dir,CODEX_HOME:path.join(dir,'codex'),PYTHONPATH:root,PYTHONDONTWRITEBYTECODE:'1',AGENTHQ_DB:path.join(dir,'fixture.sqlite')};
  let server,browser;
  const run=code=>execFileSync(python,['-c',code],{cwd:root,env,encoding:'utf8'}).trim();
  const row=()=>JSON.parse(run("import json; from agenthq import core; print(json.dumps(core.get_task(core.connect(),1)))"));
  try{
   execFileSync(path.join(root,'bin','agent-hq'),['sandbox','init','--db',env.AGENTHQ_DB],{env});
   run("from agenthq import core; db=core.connect(); db.execute(\"INSERT INTO projects(slug,name) VALUES('drag','Drag project')\"); db.commit(); core.add_task(db,'Move example',1)");
   server=spawn(python,['-u','-c',"from agenthq.server import Handler,ThreadingHTTPServer; s=ThreadingHTTPServer(('127.0.0.1',0),Handler); print(s.server_port); s.serve_forever()"],{cwd:root,env,stdio:['ignore','pipe','inherit']});
   const port=await new Promise((ok,no)=>{server.stdout.once('data',d=>ok(Number(d.toString().trim())));server.once('error',no);server.once('exit',c=>no(Error('server stopped '+c)))});
   const url='http://127.0.0.1:'+port;
   browser=await pw[engine].launch();const page=await browser.newPage({viewport:{width:1440,height:900}}),errors=[];
   page.on('pageerror',err=>errors.push(String(err)));await page.goto(url+'/#tasks');
   const card=page.locator('.tc[data-task="1"]'),col=state=>page.locator('.board .col[data-key="'+state+'"]');
   await card.waitFor();
   const response=page.waitForResponse(r=>r.url().endsWith('/api/action')&&['board_edit','board_move'].includes(r.request().postDataJSON().action));
   await card.dragTo(col('doing'),{targetPosition:{x:15,y:75}});
   const r=await response;assert.equal(r.status(),200,await r.text());
   await col('doing').locator('.tc[data-task="1"]').waitFor();assert.equal(row().status,'doing');
   await page.reload();await col('doing').locator('.tc[data-task="1"]').waitFor();assert.equal(row().status,'doing');
   // A rejected actual server write must leave the board and storage unchanged.
   run("from agenthq import core; core.set_task(core.connect(),1,title='Changed independently')");
   const stale=page.waitForResponse(r=>r.url().endsWith('/api/action')&&r.request().postDataJSON().action==='board_move');
   await col('doing').locator('.tc[data-task="1"]').dragTo(col('review'),{targetPosition:{x:15,y:75}});
   assert.equal((await stale).status(),409);assert.equal(row().status,'doing');
   await page.getByText('Task changed since it was displayed. Refresh and retry.',{exact:true}).waitFor();
   await col('doing').getByText('Changed independently',{exact:true}).waitFor();
   // A malicious external plain-text drag cannot trigger the board status API.
   await col('review').evaluate(target=>{const transfer=new DataTransfer();transfer.setData('text/plain','1');target.dispatchEvent(new DragEvent('drop',{bubbles:true,dataTransfer:transfer}))});
   await page.getByText('Task drag no longer current. Refresh and retry.',{exact:true}).waitFor();assert.equal(row().status,'doing');
   // Keyboard opening then native status select uses the same reviewed action.
   await col('doing').locator('.tc[data-task="1"]').focus();await page.keyboard.press('Enter');
   const statusField=page.locator('#ws-field-status');await statusField.waitFor({state:'attached'});
   // Actual keyboard entry waits for the animated inspector's focus handoff.
   // A programmatic .focus() on a merely attached offscreen element is racy.
   await page.waitForFunction(()=>document.querySelector('#drawer.open')?.contains(document.activeElement));
   // A normal drawer render arms the same delayed focus retry while the
   // already-open inspector is visible. Exercise the portal race deterministically.
   await page.evaluate(()=>renderDrawer());
   const trigger=page.locator('#ws-field-status + button.hq-picker-trigger');await trigger.focus();await page.waitForFunction(()=>document.activeElement?.matches('#ws-field-status + button.hq-picker-trigger'));await page.keyboard.press('Enter');
   const popup=page.locator('.hq-picker-popup');await popup.waitFor();
   // Keep the portaled menu open across the drawer's 210ms deferred focus
   // retry. Previously it focused the drawer close button and swallowed keys.
   await page.waitForTimeout(260);
   assert.equal(await popup.evaluate(e=>e.contains(document.activeElement)),true,'drawer focus retry stole picker keyboard focus');
   await page.keyboard.press('ArrowDown');
   assert.equal(await popup.locator('.is-active').innerText(),'Review');
   const [keyboard]=await Promise.all([page.waitForResponse(r=>r.url().endsWith('/api/action')&&r.request().postDataJSON().action==='board_move'),page.keyboard.press('Enter')]);
   assert.equal(keyboard.status(),200);assert.equal(row().status,'review');
   await page.getByRole('button',{name:'Close details'}).click();await col('review').locator('.tc[data-task="1"]').waitFor();
   // Missing same-origin mutation header is a real server denial (not fake UI).
   const reject=async route=>{
     const request=route.request();if(request.postDataJSON()?.action!=='board_move')return route.continue();
     const headers=await request.allHeaders();delete headers['x-agenthq'];return route.continue({headers});
   };
   await page.route('**/api/action',reject);
   const forbidden=page.waitForResponse(r=>r.url().endsWith('/api/action')&&r.request().postDataJSON().action==='board_move');
   await col('review').locator('.tc[data-task="1"]').dragTo(col('doing'),{targetPosition:{x:15,y:75}});
   assert.equal((await forbidden).status(),403);await page.getByText('Task move not permitted. Reopen the local workspace.',{exact:true}).waitFor();
   assert.equal(row().status,'review');await page.unroute('**/api/action',reject);
   // Wrong scope token denied by the same local server.
   const denial=await page.evaluate(async current=>{const response=await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json','X-AgentHQ':'1'},body:JSON.stringify({action:'board_move',id:current.id,revision:current.revision,project_id:1,project_token:'f'.repeat(32),status:'done'})});return [response.status,await response.json()]},row());
   assert.equal(denial[0],409);assert.equal(row().status,'review');
   // New project action is separate from project selection. Use explicit
   // non-native fallback, no OS folder dialog or host write.
   await page.route('**/api/state',async route=>{const response=await route.fetch();const data=await response.json();return route.fulfill({response,json:{...data,project_native_picker:false}})});
   await page.reload();await col('review').locator('.tc[data-task="1"]').waitFor();
   await page.locator('#shell-project').focus();await page.keyboard.press('Enter');
   const newProject=page.getByRole('button',{name:'New project',exact:true});
   await newProject.waitFor();await page.keyboard.press('Tab');await page.keyboard.press('Tab');
   assert.equal(await newProject.evaluate(el=>document.activeElement===el),true);await page.keyboard.press('Enter');
   await page.locator('#picker-root').waitFor({state:'visible'});
   assert.equal(await page.locator('#picker-root').evaluate(el=>document.activeElement===el),true);
   assert.equal(run("from agenthq import core; print(core.connect().execute('SELECT count(*) FROM projects').fetchone()[0])"),'1');
   assert.deepEqual(errors,[]);
  }finally{
   if(browser)await browser.close();
   if(server&&server.exitCode===null){const exited=new Promise(r=>server.once('exit',r));server.kill();await exited}
   await fs.rm(dir,{recursive:true,force:true});
  }
 })
}
