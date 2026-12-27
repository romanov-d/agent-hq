/* Actual agent-hq ui with a temporary HOME + database. No provider requests. */
const assert=require('node:assert/strict'),cp=require('node:child_process'),fs=require('node:fs');
const os=require('node:os'),path=require('node:path'),net=require('node:net');
const pw=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const root=path.resolve(__dirname,'..'),tmp=fs.mkdtempSync(path.join(os.tmpdir(),'hq-analytics-ui-'));
const env={...process.env,HOME:tmp,AGENTHQ_DB:path.join(tmp,'fixture.db'),PYTHONDONTWRITEBYTECODE:'1'};
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
const reserve=()=>new Promise(resolve=>{const s=net.createServer();s.listen(0,'127.0.0.1',()=>{const p=s.address().port;s.close(()=>resolve(p))})});
async function main(){
  const binary=path.join(root,'bin','agent-hq');
  cp.execFileSync(process.env.PYTHON||'python3',['-c',[
    "from contextlib import closing","from agenthq import core, mission, run_monitor","from unittest.mock import patch","import time","with closing(core.connect()) as c:",
    "  c.execute(\"INSERT INTO projects(slug,name) VALUES ('analytics-fixture','Analytics Fixture')\")",
    "  c.execute(\"INSERT INTO tasks(project_id,title,status) VALUES (1,'Synthetic work','todo')\")","  c.commit()",
    "  mid=mission.create_mission(c,1,'Fixture mission')['id']; clock=int(time.time())-86400",
    "  for back,duration in [(0,20),(2*86400,60)]:",
    "    with patch.object(time,'time',return_value=clock-back):",
    "      tid=mission.add_task(c,mid,'Fixture task',checks=[{'argv':['fixture'],'timeout':5}])['id']",
    "      job=mission.claim_next(c,mid,'fixture',task_id=tid,lease_seconds=500);o=run_monitor.Observation(c,job);o.start()",
    "    with patch.object(time,'time',return_value=clock-back+duration):",
    "      o.ping();o.stopped(0);sha='%040x'%job['attempt_id'];mission.checkpoint(c,tid,job['lease_token'],sha,'/private/fixture');mission.finish_attempt(c,tid,job['lease_token'],'review')",
  ].join('\n')],{env,cwd:root});
  const port=await reserve(),origin='http://127.0.0.1:'+port;
  const srv=cp.spawn(binary,['ui','--port',String(port),'--no-open'],{cwd:root,env,stdio:'ignore'});
  try{
    let state;for(let i=0;i<100&&!state;i++){try{state=await(await fetch(origin+'/api/state')).json()}catch{await sleep(100)}}
    assert.equal(state.projects.length,1);
    const pr=state.projects[0],route=origin+'/?open=project%3A'+pr.id+'&project='+pr.scope_token+'&tab=summary#projects';
    for(const engine of ['chromium','webkit']){
      const b=await pw[engine].launch({headless:true});
      try{
        for(const [width,theme] of [[320,'dark'],[1440,'light']]){
          const ctx=await b.newContext({viewport:{width,height:900},colorScheme:theme});
          await ctx.addInitScript(t=>localStorage.setItem('agent-hq.theme',t),theme);
          const p=await ctx.newPage(),errors=[],remote=[],writes=[],calls=[];
          p.on('pageerror',e=>errors.push(e.message));
          await p.route('**/*',r=>{
            const req=r.request();if(new URL(req.url()).origin!==origin){remote.push(req.url());return r.abort()}
            if(req.method()==='POST'){const data=req.postDataJSON();if(!['project_history_summary','project_analytics_report'].includes(data.action))writes.push(data.action);
              if(data.action==='project_analytics_report')calls.push(data)}
            return r.continue();
          });
          const reportResponse=()=>p.waitForResponse(r=>r.url()===origin+'/api/action'&&r.request().postDataJSON()?.action==='project_analytics_report');
          const loaded=async(resp)=>{const s=await(await resp).json();assert.ok(s.dataset_digest,s.error);await p.locator('[data-snapshot="'+s.dataset_digest+'"]').waitFor();return s};
          await p.goto(route);await p.getByRole('heading',{name:'Analytics Fixture'}).waitFor();
          let reply=reportResponse();await p.getByRole('tab',{name:'Analytics',exact:true}).click();let s=await loaded(reply);
          assert.equal(s.window.preset,'7d');assert.equal(Number(await p.locator('.pa-result .pw-num').textContent()),80);assert.equal(await p.locator('.pa-column').count(),s.buckets.length);
          assert.equal(await p.locator('.pa-table [data-scope=bucket]').count(),s.buckets.length);
          assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
          if(process.env.PROJECT_ANALYTICS_SCREENSHOTS&&engine==='chromium'){
            const out=path.join(process.env.PROJECT_ANALYTICS_SCREENSHOTS,'project-analytics-'+(width<801?'mobile':'desktop')+'.png');
            await p.evaluate(()=>window.scrollTo(0,0));await p.screenshot({path:out,animations:'disabled',fullPage:width<801});
          }
          for(const preset of [30,90]){
            reply=reportResponse();await p.getByRole('button',{name:preset+' days',exact:true}).click();s=await loaded(reply);assert.equal(s.window.preset,preset+'d');
          }
          await p.getByRole('button',{name:'Custom',exact:true}).click();
          await p.locator('.pa-dates .hq-date-trigger').first().click();
          const calendar=p.locator('.hq-date-popup');await calendar.getByLabel('Start date',{exact:true}).fill('2025-10-01');await calendar.getByLabel('End date',{exact:true}).fill('2025-10-01');await calendar.getByRole('button',{name:'Apply',exact:true}).click();
          assert.equal(await p.locator('.pa-dates input[type=date]').first().evaluate(el=>el.valueAsNumber),Date.UTC(2025,9,1));
          reply=reportResponse();await p.getByRole('button',{name:'Apply dates'}).click();s=await loaded(reply);
          assert.equal(s.window.duration_seconds,86400);
          assert.equal(await p.locator('.pa-bar.missing').count(),1);
          await p.getByRole('button',{name:'Metric: Agent runtime',exact:true}).click();
          await p.getByRole('option',{name:'Recorded proofs',exact:true}).click();
          assert.equal(await p.locator('.pa-bar.zero').count(),1);
          const select=p.locator('#pa-series');
          await select.selectOption({label:'Total tokens (all sources)'},{force:true});
          assert.equal(await p.locator('.pa-result .pw-num').textContent(),'Unknown');
          assert.equal(await p.locator('.pa-bar.missing').count(),1);
          await select.selectOption({label:'Stock open tasks'},{force:true});
          assert.equal(await p.locator('.pa-result .pw-num').textContent(),'1');
          assert.equal(await p.locator('.pa-column').count(),0);assert.equal(await p.locator('.pa-table [data-scope=current] td').innerText(),'1');
          const before=calls.length,download=p.waitForEvent('download');
          await p.getByRole('button',{name:'Export CSV'}).click();const d=await download;
          assert.equal(d.suggestedFilename(),'project-analytics-'+s.dataset_digest.slice(0,12)+'.csv');
          assert.equal(fs.readFileSync(await d.path(),'utf8'),s.csv);assert.equal(calls.length,before);
          const a=p.getByRole('button',{name:'Export CSV'});await a.hover();assert.ok(await a.evaluate(e=>parseFloat(getComputedStyle(e).paddingLeft)>=8&&e.offsetHeight>=(innerWidth<801?44:32)));
          assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
          assert.ok(calls.every(v=>v.project_token===pr.scope_token&&v.project_id===pr.id));
          await p.goto(route.replace(pr.scope_token,'f'.repeat(32)).replace('tab=summary','tab=analytics'));
          await p.getByRole('heading',{name:'Project unavailable'}).waitFor();assert.equal(await p.locator('.pa-table').count(),0);
          assert.deepEqual(errors,[]);assert.deepEqual(remote,[]);assert.deepEqual(writes,[]);
          await ctx.close();console.log(engine,width,theme,'periods, scope, rows, chart, exact CSV, no writes');
        }
      }finally{await b.close()}
    }
  }finally{srv.kill('SIGTERM');await new Promise(resolve=>{if(srv.exitCode!==null||srv.signalCode)resolve();else srv.once('exit',resolve)})}
}
main().catch(e=>{console.error(e);process.exitCode=1}).finally(()=>fs.rmSync(tmp,{recursive:true,force:true}));
