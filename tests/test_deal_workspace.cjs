/* Real responsive Clients modal, exact project linkage and scoped project summary. */
const{test}=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs/promises'),path=require('node:path'),os=require('node:os');
const{spawn,execFileSync}=require('node:child_process');
const root=path.resolve(__dirname,'..'),pw=require(process.env.PLAYWRIGHT_MODULE||'playwright'),python=process.env.PYTHON||'python3';
for(const [engine,width] of [['chromium',1440],['webkit',390]]){
 test('real deal modal, persistence, invalid scope and project summary / '+engine,{timeout:45000},async()=>{
  const dir=await fs.mkdtemp(path.join(os.tmpdir(),'agenthq-deal-fixture-')),env={...process.env,HOME:dir,CODEX_HOME:path.join(dir,'codex'),PYTHONPATH:root,PYTHONDONTWRITEBYTECODE:'1',AGENTHQ_DB:path.join(dir,'fixture.sqlite')};
  let server,browser;const run=code=>execFileSync(python,['-c',code],{cwd:root,env,encoding:'utf8'}).trim();
  const rows=()=>JSON.parse(run("import json; from agenthq import core; print(json.dumps(core.rows(core.connect(),'SELECT client,project_id,currency,amount FROM deals ORDER BY id')))"));
  try{
   execFileSync(path.join(root,'bin','agent-hq'),['sandbox','init','--db',env.AGENTHQ_DB],{env});
   run("from agenthq import core; db=core.connect(); db.execute(\"INSERT INTO projects(slug,name,path) VALUES('one','Project One','/fixture/one'),('two','Project Two','/fixture/two')\"); db.commit(); core.add_deal(db,'Legacy lead',20,currency='EUR'); core.add_deal(db,'Foreign lead',100,project_id=2,currency='USD')");
   server=spawn(python,['-u','-c',"from agenthq.server import Handler,ThreadingHTTPServer; s=ThreadingHTTPServer(('127.0.0.1',0),Handler); print(s.server_port); s.serve_forever()"],{cwd:root,env,stdio:['ignore','pipe','inherit']});
   const port=await new Promise((ok,no)=>{server.stdout.once('data',d=>ok(Number(d.toString().trim())));server.once('error',no);server.once('exit',c=>no(Error('server stopped '+c)))});
   const url='http://127.0.0.1:'+port;browser=await pw[engine].launch();const page=await browser.newPage({viewport:{width,height:844}}),errors=[];
   page.on('pageerror',err=>errors.push(String(err)));await page.goto(url+'/#clients');
   const button=()=>page.locator('#ws-add-deal'),modal=()=>page.locator('#ws-add-deal-dialog');
   await button().waitFor();assert.equal(await modal().count(),0);assert.equal(await page.locator('#ws-client').count(),0);
   const legacy=page.locator('.deal').filter({hasText:'Legacy lead'});await legacy.getByText('Unlinked',{exact:true}).waitFor();
   await button().click();await modal().waitFor({state:'visible'});
   assert.equal(await page.locator('#ws-client').evaluate(el=>document.activeElement===el),true);
   assert.ok(await modal().evaluate(el=>{const r=el.getBoundingClientRect();return r.left>=0&&r.right<=innerWidth&&r.width<=innerWidth}));
   await modal().getByRole('button',{name:'Cancel',exact:true}).click();await modal().waitFor({state:'detached'});
   assert.equal(rows().length,2);assert.equal(await button().evaluate(el=>document.activeElement===el),true);
   await button().click();await page.locator('#ws-client').fill('Linked deal');
   // A project/explicit unlinked choice is required.
   await modal().getByRole('button',{name:'Add deal',exact:true}).click();assert.equal(rows().length,2);
   await page.locator('#ws-deal-project').selectOption('1');await page.locator('#ws-deal-amount').fill('42');
   await page.locator('#ws-deal-currency').fill('EUR');
   const submit=page.waitForResponse(r=>r.url().endsWith('/api/action')&&r.request().postDataJSON().action==='deal_add');
   await modal().getByRole('button',{name:'Add deal',exact:true}).click();assert.equal((await submit).status(),200);await modal().waitFor({state:'detached'});
   await page.locator('.deal').filter({hasText:'Linked deal'}).getByText('Project One',{exact:true}).waitFor();
   assert.deepEqual(rows().at(-1),{client:'Linked deal',project_id:1,currency:'EUR',amount:42});
   await button().click();await page.locator('#ws-client').fill('Rejected stale deal');await page.locator('#ws-deal-project').selectOption('2');
   run("from agenthq import core; db=core.connect(); db.execute(\"UPDATE projects SET path='/fixture/replaced' WHERE id=2\"); db.commit()");
   const denied=page.waitForResponse(r=>r.url().endsWith('/api/action')&&r.request().postDataJSON().action==='deal_add');
   await modal().getByRole('button',{name:'Add deal',exact:true}).click();assert.equal((await denied).status(),409);
   await modal().getByRole('alert').getByText('Project was replaced or removed. Select the repository again.',{exact:true}).waitFor();
   await modal().getByRole('button',{name:'Cancel',exact:true}).click();assert.equal(rows().length,3);
   await page.reload();await legacy.waitFor();await legacy.click();
   const field=page.locator('#ws-field-project_id');await field.waitFor({state:'attached'});
   const link=page.waitForResponse(r=>r.url().endsWith('/api/action')&&r.request().postDataJSON().action==='deal_link');
   await field.selectOption('1');assert.equal((await link).status(),200);
   assert.equal(rows()[0].project_id,1);await page.getByRole('button',{name:'Close details'}).click();
   await legacy.getByText('Project One',{exact:true}).waitFor();
   // Actual explicit unlinked choice, not a blank default.
   await button().click();await page.locator('#ws-client').fill('Explicit unlinked');await page.locator('#ws-deal-project').selectOption('__unlinked__');
   const unlinked=page.waitForResponse(r=>r.url().endsWith('/api/action')&&r.request().postDataJSON().action==='deal_add');
   await modal().getByRole('button',{name:'Add deal',exact:true}).click();assert.equal((await unlinked).status(),200);await modal().waitFor({state:'detached'});
   assert.equal(rows().at(-1).project_id,null);
   run("from agenthq import core; db=core.connect(); core.pay(db,1,3); core.pay(db,3,5)");
   const scope=run("from agenthq import core; print(core.connect().execute('SELECT scope_token FROM projects WHERE id=1').fetchone()[0])");
   await page.goto(url+'/?open=project:1&project='+scope+'#projects');
   await page.getByText('Linked deals',{exact:true}).waitFor();await page.getByText('Linked deal',{exact:true}).waitFor();
   await page.getByText('Legacy lead',{exact:true}).waitFor();assert.equal(await page.getByText('Foreign lead',{exact:true}).count(),0);
   await page.getByText('Recorded payments: 8 EUR',{exact:true}).waitFor();assert.deepEqual(errors,[]);
  }finally{if(browser)await browser.close();if(server&&server.exitCode===null){const done=new Promise(r=>server.once('exit',r));server.kill();await done}await fs.rm(dir,{recursive:true,force:true})}
 })
}
