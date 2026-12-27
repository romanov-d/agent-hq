/* End-to-end routed portfolio: real CLI, assets, shell and HTTP API; fake data only. */
const assert = require('node:assert/strict');
const {spawn, execFileSync} = require('node:child_process');
const {once} = require('node:events');
const fs = require('node:fs/promises');
const net = require('node:net');
const os = require('node:os');
const path = require('node:path');
const {setTimeout: delay} = require('node:timers/promises');
const pw = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const root = path.resolve(__dirname, '..');

async function main() {
  const home = await fs.mkdtemp(path.join(os.tmpdir(), 'hq-portfolio-cli-'));
  const env = {PATH:process.env.PATH, HOME:home, TMPDIR:home, AGENTHQ_DB:path.join(home,'store.db'),
    CODEX_HOME:path.join(home,'codex'), PYTHONDONTWRITEBYTECODE:'1', PYTHONUNBUFFERED:'1'};
  let cli, exited;
  try {
    const project = JSON.parse(execFileSync('python3',['-c',[
      'from agenthq import core', 'from contextlib import closing','import json',
      'with closing(core.connect()) as db, db:',
      '    pid=db.execute("insert into projects(slug,name) values(?,?)",("orbit-shell","Orbit Shell")).lastrowid',
      '    print(json.dumps(dict(db.execute("select id,scope_token from projects where id=?",(pid,)).fetchone())))',
    ].join('\n')], {cwd:root,env,encoding:'utf8'}));
    const reservation = net.createServer(); reservation.listen(0,'127.0.0.1');
    await once(reservation,'listening'); const port = reservation.address().port;
    await new Promise(resolve=>reservation.close(resolve));
    const origin = 'http://127.0.0.1:'+port;
    cli = spawn('python3',['bin/agent-hq','ui','--no-open','--port',String(port)],{cwd:root,env,stdio:['ignore','pipe','inherit']});
    exited=once(cli,'exit');
    let ready=false;
    for(let i=0; i<80 && cli.exitCode===null; i++){
      try{const r=await fetch(origin+'/api/state',{signal:AbortSignal.timeout(500)}); const s=await r.json();
        if(r.ok && s.projects.length===1 && s.projects[0].scope_token===project.scope_token){ready=true;break;}
      }catch{}
      await delay(125);
    }
    assert.ok(ready,'Disposable CLI did not serve its own unique synthetic registration');
    for(const [engine,width] of [['chromium',1440],['webkit',390]]){
      const browser=await pw[engine].launch();
      try {
        const page=await browser.newPage({viewport:{width,height:850}});
        const errors=[], external=[], assets=new Map(), reports=[];
        page.on('pageerror',e=>errors.push(String(e)));
        page.on('response',r=>{const u=new URL(r.url());if(u.pathname.startsWith('/assets/'))assets.set(u.pathname,r.status());});
        await page.route('**/*',async route=>{
          const r=route.request(),u=new URL(r.url());
          if(u.origin!==origin){external.push(u.hostname);return route.abort();}
          if(r.method()==='POST' && u.pathname==='/api/action'){
            const payload=r.postDataJSON();
            if(payload.action==='project_portfolio_report') reports.push(payload);
            else assert.ok(['project_history_summary','project_runtime_report','project_usage_report','project_history_page'].includes(payload.action),'Unexpected action: '+payload.action);
          }
          return route.continue();
        });
        await page.goto(origin+'/#overview');
        if(width<=800) await page.getByRole('button',{name:'Open navigation'}).click();
        const workspace=page.locator('#nav').getByRole('button',{name:'Workspace',exact:true});
        if(await workspace.getAttribute('aria-expanded')==='false')await workspace.click();
        await page.locator('#nav').getByRole('button',{name:'Portfolio',exact:true}).click();
        await page.getByRole('heading',{name:'Portfolio',exact:true}).waitFor();
        assert.equal(new URL(page.url()).hash,'#portfolio');
        assert.equal(assets.get('/assets/portfolio.js'),200);
        assert.equal(assets.get('/assets/portfolio.css'),200);
        assert.equal(reports.length,0,'No implicit workspace-wide report');
        await page.locator('.pf-project-list').getByRole('checkbox',{name:'Orbit Shell'}).check();
        await page.locator('.pf-kpis').waitFor();
        assert.deepEqual(reports.at(-1).projects,[{project_id:project.id,scope_token:project.scope_token}]);
        assert.equal(await page.locator('.pf-kpi[aria-label="Projects"] .pf-kpi-value').innerText(),'1');
        assert.equal(await page.locator('.pf-kpi[aria-label="Observed agent time"] .pf-kpi-value').innerText(),'—');
        const before=reports.length;
        await Promise.all([
          page.waitForResponse(r=>r.url()===origin+'/api/action' && r.request().postDataJSON()?.action==='project_portfolio_report'),
          page.getByRole('button',{name:'Refresh',exact:true}).click(),
        ]);
        await page.locator('.pf-kpis').waitFor();assert.ok(reports.length>before);
        await page.getByRole('button',{name:'Open Orbit Shell',exact:true}).click();
        await page.locator('hq-project-workspace h1').filter({hasText:'Orbit Shell'}).waitFor();
        const url=new URL(page.url());assert.equal(url.hash,'#projects');
        assert.equal(url.searchParams.get('project'),project.scope_token);
        assert.equal(url.searchParams.get('open'),'project:'+project.id);
        assert.equal(url.searchParams.get('tab'),'summary');
        await page.goBack();await page.locator('.pf-kpis').waitFor();
        const button=page.getByRole('button',{name:'Refresh',exact:true});
        await button.hover();
        const metrics=await button.evaluate(el=>({h:el.getBoundingClientRect().height,p:parseFloat(getComputedStyle(el).paddingInlineStart)}));
        assert.ok(metrics.p>=8); if(width<=800)assert.ok(metrics.h>=44);
        assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
        assert.deepEqual(errors,[]);assert.deepEqual(external,[]);
        console.log('PASS actual dashboard',engine,width,'navigation, real report, refresh, scoped project, back, spacing');
      } finally {await browser.close();}
    }
  } finally {
    if(cli && cli.exitCode===null){cli.kill('SIGTERM');await exited;}
    await fs.rm(home,{recursive:true,force:true});
  }
}
main().catch(e=>{console.error(e);process.exitCode=1;});
