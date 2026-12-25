// Operator-run local proof. Requires existing Playwright and local browser binaries.
const {chromium,webkit} = require(process.env.AGENTHQ_PLAYWRIGHT || 'playwright');
const {spawn, spawnSync} = require('node:child_process');
const {once} = require('node:events');
const {mkdtemp, mkdir, rm} = require('node:fs/promises');
const {tmpdir} = require('node:os');
const {join, resolve} = require('node:path');
const assert = require('node:assert/strict');

async function run(){
  const home=await mkdtemp(join(tmpdir(),'hq-registry-proof-')), evidence=process.argv[2] ? resolve(process.argv[2]) : null;
  let srv, browser;
  try {
    if(evidence)await mkdir(evidence,{recursive:true});
    const bootstrap=`from agenthq import core, server
c=core.connect()
for i,n in [(1,'Fixture Alpha'),(2,'Fixture Beta')]:
 c.execute("INSERT INTO projects(id,name,slug) VALUES(?,?,?)",(i,n,'fixture-'+str(i)))
c.commit();c.close()
s=server.ThreadingHTTPServer(('127.0.0.1',0),server.Handler)
print(s.server_port,flush=True)
s.serve_forever()`;
    srv=spawn(process.env.PYTHON || 'python3',['-B','-c',bootstrap],{cwd:resolve(__dirname,'..'),env:{PATH:process.env.PATH,HOME:home,AGENTHQ_DB:join(home,'fixture.db')},stdio:['ignore','pipe','inherit']});
    const [chunk]=await Promise.race([once(srv.stdout,'data'),once(srv,'exit').then(()=>{throw Error('fixture failed')})]);
    const origin='http://127.0.0.1:'+String(chunk).trim();
    const matrix=[['chromium',chromium],['webkit',webkit]].flatMap(([name,engine])=>[320,390,768,1440].flatMap(width=>['light','dark'].map(theme=>[name+'-'+width+'-'+theme,engine,width,theme])));
    for(const [name,engine,width,theme] of matrix){
      browser=await engine.launch({headless:true});
      const page=await browser.newPage({viewport:{width,height:820},colorScheme:theme});
      const faults=[];
      page.on('pageerror',e=>faults.push(e.message));
      await page.route('**/*',r=>new URL(r.request().url()).origin===origin?r.continue():r.abort());
      await page.goto(origin+'/#skills');
      const area=page.locator('hq-project-registry[kind=skill]');
      assert.match(await area.innerText(), /Select a project/);
      await area.locator('[data-r-project]').selectOption('1');
      await area.locator('[data-r-item]').selectOption('skill:backend-contract');
      await area.locator('[data-r-op=pin]').click();
      assert.equal(await area.locator('[data-r-confirm]').evaluate(e=>e===document.activeElement),true);
      await area.locator('[data-r-confirm]').press('Enter');
      await area.locator('[data-r-op=enable]').click();
      await area.locator('[data-r-confirm]').click();
      await area.locator('[data-r-op=disable]').waitFor();
      await area.getByText('Review fingerprint').click();
      assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth+1),true);
      if(evidence)await page.screenshot({path:join(evidence,'skills-'+name+'.png')});
      // Switching projects is not an implicit enable. Exercise stale/reordered reads.
      await page.route('**/api/action',async r=>{
        const body=r.request().postDataJSON();
        if(body?.action==='registry_inspect'&&body.project_id===1)await new Promise(ok=>setTimeout(ok,250));
        await r.continue();
      });
      const project=area.locator('[data-r-project]');
      await project.selectOption('2');await project.selectOption('1');await project.selectOption('2');
      await area.locator('[data-r-op=pin]').waitFor();
      await page.waitForTimeout(330);
      assert.equal(await area.locator('[data-r-op=enable]').count(),0);
      assert.equal(await area.locator('[data-r-op=disable]').count(),0);
      assert.equal(await project.inputValue(),'2');
      await project.selectOption('1');await area.locator('[data-r-op=uninstall]').click();
      await area.locator('[data-r-confirm]').click();await area.locator('[data-r-op=pin]').waitFor();
      await page.goto(origin+'/#access');
      const mcp=page.locator('hq-project-registry[kind=mcp]');
      await mcp.locator('[data-r-project]').selectOption('1');
      await mcp.locator('[data-r-item]').selectOption('mcp:loopback-http');
      await mcp.locator('[data-r-address]').fill('http://127.0.0.1:9999/mcp');
      await mcp.locator('[data-r-op=pin]').click();
      await mcp.locator('[data-r-cancel]').click();await mcp.locator('[data-r-op=pin]').waitFor();
      assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth+1),true);
      if(evidence)await page.screenshot({path:join(evidence,'mcp-'+name+'.png')});
      await mcp.locator('[data-r-address]').fill('https://invalid.example/mcp');
      await mcp.locator('[data-r-op=pin]').click();await mcp.locator('[data-r-confirm]').click();
      await mcp.getByText(/expected http:/).waitFor();
      // A stale review that survives a project delete/re-create must not pin the replacement.
      await page.goto(origin+'/#skills');
      await area.locator('[data-r-project]').selectOption('1');
      await area.locator('[data-r-item]').selectOption('skill:backend-contract');
      await area.locator('[data-r-op=pin]').click();
      const replace=spawnSync(process.env.PYTHON || 'python3',['-B','-c',`from agenthq import core
c=core.connect()
core.forget_project(c,1)
c.execute("INSERT INTO projects(id,name,slug) VALUES(1,'Fixture Alpha','fixture-1')")
c.commit();c.close()`],{cwd:resolve(__dirname,'..'),env:{PATH:process.env.PATH,HOME:home,AGENTHQ_DB:join(home,'fixture.db')}});
      assert.equal(replace.status,0,String(replace.stderr));
      await area.locator('[data-r-confirm]').click();
      await area.getByText(/project identity changed/).waitFor();
      await page.reload();
      assert.equal(await area.locator('[data-r-project]').inputValue(),'');
      await page.goto(origin+'/#tasks');
      await page.locator('#workspace-task-project').selectOption('2');
      await page.goto(origin+'/#skills');
      await area.locator('[data-r-op=pin]').waitFor();
      assert.equal(await area.locator('[data-r-project]').inputValue(),'2');
      assert.equal(await area.locator('[data-r-project]').isDisabled(),true);
      await page.goto(origin+'/#access');
      await mcp.locator('[data-r-op=pin]').waitFor();
      assert.equal(await mcp.locator('[data-r-project]').inputValue(),'2');
      assert.equal(await mcp.locator('[data-r-project]').isDisabled(),true);
      // A global picker losing its identity must not fall back to another
      // previously remembered registry selection or to the recycled ID.
      const replaceActive=spawnSync(process.env.PYTHON || 'python3',['-B','-c',`from agenthq import core
c=core.connect()
core.forget_project(c,2)
c.execute("INSERT INTO projects(id,name,slug) VALUES(2,'Fixture Beta','fixture-2')")
c.commit();c.close()`],{cwd:resolve(__dirname,'..'),env:{PATH:process.env.PATH,HOME:home,AGENTHQ_DB:join(home,'fixture.db')}});
      assert.equal(replaceActive.status,0,String(replaceActive.stderr));
      await page.reload();
      await mcp.getByText('The active project changed.',{exact:false}).waitFor();
      assert.equal(await mcp.locator('[data-r-project]').inputValue(),'');
      assert.equal(await mcp.locator('[data-r-op]').count(),0);
      assert.deepEqual(faults,[]);
      console.log(name,theme,width,'pin/enable/remove, isolated selection, stale response, canceled MCP profile, recycled project rejected, selected scope carried Skills→Access, no overflow/error: PASS');
      await browser.close();browser=null;
    }
  }finally{if(browser)await browser.close();if(srv&&srv.exitCode===null){srv.kill();await once(srv,'exit')}await rm(home,{recursive:true,force:true});}
}
run().catch(e=>{console.error(e);process.exitCode=1;});
