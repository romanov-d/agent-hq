/* Offline browser regression: stale rendered target and valid new registration. */
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs/promises'),p=require('node:path'),os=require('node:os');
const {spawn,execFileSync}=require('node:child_process');
const root=p.resolve(__dirname,'..');
const moduleName=process.env.PLAYWRIGHT_MODULE||'playwright';
let pw;try{pw=require(moduleName)}catch{}
const python=process.env.PYTHON||'python3';
for(const [engine,width,theme] of [['chromium',320,'dark'],['webkit',1440,'light']]){
  test('rendered task transfer snapshot / '+engine,{skip:!pw,timeout:45000},async()=>{
    const dir=await fs.mkdtemp(p.join(os.tmpdir(),'agenthq-transfer-fixture-'));
    const env={...process.env,HOME:dir,CODEX_HOME:p.join(dir,'codex'),PYTHONPATH:root,PYTHONDONTWRITEBYTECODE:'1',AGENTHQ_DB:p.join(dir,'fixture.sqlite')};
    let server,browser;
    function run(code){return execFileSync(python,['-c',code],{cwd:root,env,encoding:'utf8'}).trim()}
    try {
      execFileSync(p.join(root,'bin','agent-hq'),['sandbox','init','--db',env.AGENTHQ_DB],{env});
      run(`from agenthq import core,sandbox_store
db=core.connect();sandbox_store.marked(db)
with db:
    db.execute("INSERT INTO projects(slug,name) VALUES('source','Source')")
    db.execute("INSERT INTO projects(slug,name) VALUES('target','Target')")
core.add_task(db,'Transfer example',1)
`);
      server=spawn(python,['-u','-c',"from agenthq.server import Handler,ThreadingHTTPServer; s=ThreadingHTTPServer(('127.0.0.1',0),Handler); print(s.server_port); s.serve_forever()"],{cwd:root,env,stdio:['ignore','pipe','inherit']});
      const port=await new Promise((ok,no)=>{
        server.stdout.once('data',d=>ok(Number(d.toString().trim())));
        server.once('exit',code=>no(Error('server stopped: '+code)));server.once('error',no)
      });
      browser=await pw[engine].launch({headless:true});
      const page=await browser.newPage({viewport:{width,height:844},colorScheme:theme}),errors=[];
      page.on('pageerror',err=>errors.push(String(err)));
      await page.goto('http://127.0.0.1:'+port+'/#tasks');
      await page.getByRole('button',{name:'Open task Transfer example',exact:true}).click();
      const select=page.locator('#ws-field-project_id');
      const target=select.locator('option[value="2"]');
      const stale=await target.getAttribute('data-project-token');
      assert.match(stale,/^[0-9a-f]{32}$/);
      const replacement=run(`from agenthq import core,sandbox_store
db=core.connect();sandbox_store.marked(db)
core.forget_project(db,2)
with db:
    id=db.execute("INSERT INTO projects(slug,name) VALUES('replacement','Replacement')").lastrowid
    assert id==2
print(db.execute("SELECT scope_token FROM projects WHERE id=2").fetchone()[0])
`);
      assert.notEqual(stale,replacement);
      // The drawer remains open and contains the old destination, not the new DB identity.
      assert.equal(await target.getAttribute('data-project-token'),stale);
      const response=page.waitForResponse(r=>r.url().endsWith('/api/action')&&r.request().postDataJSON().action==='board_edit');
      await select.selectOption('2');
      const rejected=await response;assert.equal(rejected.status(),409);
      assert.equal(rejected.request().postDataJSON().target_project_token,stale);
      assert.equal(run("from agenthq import core; print(core.get_task(core.connect(),1)['project_id'])"),'1');
      // Conflict refresh repopulates the options so an explicit new choice can proceed.
      await page.waitForFunction(()=>document.querySelector('#ws-field-project_id option[value="2"]')?.textContent==='Replacement');
      assert.equal(await target.getAttribute('data-project-token'),replacement);
      const response2=page.waitForResponse(r=>r.url().endsWith('/api/action')&&r.request().postDataJSON().action==='board_edit');
      await select.selectOption('2');
      assert.equal((await response2).status(),200);
      assert.equal(run("from agenthq import core; print(core.get_task(core.connect(),1)['project_id'])"),'2');
      await page.waitForFunction(()=>document.querySelector('#ws-field-project_id option:checked')?.textContent==='Replacement');
      assert.deepEqual(errors,[]);
    }finally{
      if(browser)await browser.close();
      if(server&&server.exitCode===null){const exited=new Promise(r=>server.once('exit',r));server.kill();await exited;}
      await fs.rm(dir,{recursive:true,force:true});
    }
  });
}
