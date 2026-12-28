/* Real HTTP project/global task routes; synthetic fixture only, no owner DB. */
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs/promises'),path=require('node:path'),os=require('node:os');
const {spawn,execFileSync}=require('node:child_process');
const root=path.resolve(__dirname,'..'),pw=require(process.env.PLAYWRIGHT_MODULE||'playwright'),python=process.env.PYTHON||'python3';
const states=['todo','doing','review','blocked','done'];
const sort=ids=>ids.sort((a,b)=>a-b);
async function ids(locator){const a=await locator.evaluateAll(es=>es.map(e=>Number(e.dataset.task)));assert.equal(new Set(a).size,a.length);return sort(a);}
async function board(page,expected){
  for(const s of states){
    const col=page.locator('.ws-board .ws-col[data-key="'+s+'"]');
    assert.equal(Number(await col.locator('.ws-col-count').innerText()),expected[s].length,s);
    assert.deepEqual(await ids(col.locator('.tc')),sort([...expected[s]]),s);
  }
}
async function list(page,expected){
  for(const s of states){
    const group=page.locator('.ws-table-wrap .tr[data-status="'+s+'"]');
    assert.deepEqual(await ids(group),sort([...expected[s]]),s);
  }
  assert.equal(await page.locator('.ws-table-wrap .tr[data-task]').count(),states.reduce((n,k)=>n+expected[k].length,0));
}
for(const engine of ['chromium','webkit']){
test('tasks project 33 exact ID projection and child drag / '+engine,{timeout:120000},async()=>{
 let browser,server;
 const dir=await fs.mkdtemp(path.join(os.tmpdir(),'agenthq-task-projection-'));
 const env={...process.env,HOME:dir,CODEX_HOME:path.join(dir,'codex'),AGENTHQ_DB:path.join(dir,'fixture.sqlite'),PYTHONPATH:root,PYTHONDONTWRITEBYTECODE:'1'};
 const run=code=>execFileSync(python,['-c',code],{cwd:root,env,encoding:'utf8'}).trim();
 const expected=(pid,search='')=>JSON.parse(run("import json;from agenthq import core; c=core.connect(); rows=core.state(c)['tasks']; print(json.dumps({status:[row['id'] for row in rows if row['project_id']=="+pid+" and row['status']==status and "+JSON.stringify(search)+" in row['title']] for status in "+JSON.stringify(states)+"}))"));
 try{
  execFileSync(path.join(root,'bin','agent-hq'),['sandbox','init','--db',env.AGENTHQ_DB],{env});
  const fixture=run(`import json
from agenthq import core
c=core.connect()
c.execute("INSERT INTO projects(id,slug,name) VALUES (33,'german-fixture','Cedar workspace fixture'),(34,'other','Other fixture')")
c.commit()
anchor=core.add_task(c,'Root reviewing',33,status='review')
for i in range(34):core.add_task(c,'Review root '+str(i),33,status='review')
branch=core.add_task(c,'Review branch',33,anchor,status='review')
deep=core.add_task(c,'Review grandchild',33,branch,status='review')
for i in range(63):core.add_task(c,'Review child '+str(i),33,anchor,status='review')
target=core.add_task(c,'needle-0',33,deep,status='blocked',assignee='Marker')
for i in range(1,12):core.add_task(c,'needle-'+str(i),33,anchor,status='blocked',assignee='Marker')
for i in range(151):core.add_task(c,'Todo '+str(i),33,status='todo')
old=core.add_task(c,'Completed earlier',33,status='done')
new=core.add_task(c,'Completed today',33,status='done')
c.execute("UPDATE tasks SET done_at=date('now','-25 day') WHERE id=?",(old,))
c.execute("UPDATE tasks SET done_at=date('now') WHERE id=?",(new,))
c.commit()
core.add_task(c,'Foreign task',34,status='blocked')
print(json.dumps({'target':target,'parent':deep,'branch':branch}))
`);
  const info=JSON.parse(fixture);
  server=spawn(python,['-u','-c',"from agenthq.server import Handler,ThreadingHTTPServer; s=ThreadingHTTPServer(('127.0.0.1',0),Handler); print(s.server_port); s.serve_forever()"],{cwd:root,env,stdio:['ignore','pipe','inherit']});
  const port=await new Promise((ok,no)=>{server.stdout.once('data',d=>ok(Number(d.toString().trim())));server.once('error',no);server.once('exit',c=>no(Error('server stopped '+c)))});
  const host='http://127.0.0.1:'+port;
  browser=await pw[engine].launch({headless:true});
  const page=await browser.newPage({viewport:{width:1512,height:875}}),errors=[];
  page.setDefaultTimeout(15000);page.on('pageerror',e=>errors.push(String(e)));
  const state=await(await page.request.get(host+'/api/state')).json();
  const project=state.projects.find(x=>x.id===33);
  await page.goto(host+'/?open=project%3A33&project='+project.scope_token+'&tab=tasks#projects');
  await page.locator('hq-project-workspace .ws-board').waitFor();
  const ref=expected(33);
  assert.deepEqual([ref.review.length,ref.blocked.length,ref.todo.length,ref.done.length],[100,12,151,2]);
  await board(page,ref);
  assert.ok((await page.locator('.tc[data-task="'+info.target+'"]').innerText()).includes('#'+info.parent));
  await page.getByRole('button',{name:'List',exact:true}).click();await page.locator('.ws-table-wrap').waitFor();
  await list(page,ref);
  assert.equal(await page.locator('tr[data-task="'+info.target+'"] .ws-parent-ref').innerText(),'Parent #'+info.parent);
  await page.getByRole('button',{name:'Board',exact:true}).click();
  await page.locator('#workspace-task-search').fill('needle-');
  await page.locator('.ws-col[data-key=review] .ws-col-count').getByText('0',{exact:true}).waitFor();
  await board(page,expected(33,'needle-'));
  await page.getByRole('button',{name:'List',exact:true}).click();await page.locator('.ws-table-wrap').waitFor();
  await list(page,expected(33,'needle-'));
  await page.locator('#workspace-task-search').fill('');
  await page.locator('tr[data-task="1"]').waitFor();await page.getByRole('button',{name:'Board',exact:true}).click();
  await board(page,ref);
  const control=page.getByRole('button',{name:'Assignee: Anyone',exact:true});
  await control.click();await page.getByRole('option',{name:'Marker',exact:true}).click();
  await page.locator('.ws-col[data-key=review] .ws-col-count').getByText('0',{exact:true}).waitFor();
  await board(page,expected(33,'needle-'));
  await page.getByRole('button',{name:'Assignee: Marker',exact:true}).click();await page.getByRole('option',{name:'Anyone',exact:true}).click();
  await page.locator('.ws-col[data-key=review] .ws-col-count').getByText('100',{exact:true}).waitFor();
  const response=page.waitForResponse(r=>r.url().endsWith('/api/action')&&r.request().postDataJSON().action==='board_move');
  const moved=page.locator('.tc[data-task="'+info.target+'"]'),dest=page.locator('.ws-col[data-key=doing]');
  await moved.dragTo(dest,{targetPosition:{x:12,y:65}});
  const r=await response;assert.equal(r.status(),200,await r.text());
  const post=r.request().postDataJSON();assert.equal(post.id,info.target);assert.equal(post.project_id,33);
  await dest.locator('.tc[data-task="'+info.target+'"]').waitFor();
  assert.equal(expected(33).blocked.length,11);assert.deepEqual(expected(33).doing,[info.target]);
  await page.reload();await dest.locator('.tc[data-task="'+info.target+'"]').waitFor();
  await board(page,expected(33));
  await page.goto(host+'/#tasks');await page.locator('.ws-board').waitFor();
  await page.locator('#workspace-task-project + button').click();
  await page.getByRole('option',{name:/Cedar workspace fixture/}).click();
  await page.locator('#workspace-task-project').isHidden();
  await page.locator('.ws-col[data-key=blocked] .ws-col-count').getByText('11',{exact:true}).waitFor();
  await board(page,expected(33));
  await page.getByRole('button',{name:'List',exact:true}).click();await page.locator('.ws-table-wrap').waitFor();
  await list(page,expected(33));
  assert.deepEqual(errors,[]);
 }finally{if(browser)await browser.close();if(server)server.kill('SIGTERM');await fs.rm(dir,{recursive:true,force:true})}
});
}
