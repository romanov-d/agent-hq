/* Shared custom calendar: real date fields, preserved form actions and UTC boundaries. */
const{test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs/promises'),path=require('node:path'),os=require('node:os');
const{spawn,execFileSync}=require('node:child_process');
const root=path.resolve(__dirname,'..'),python=process.env.PYTHON||'python3',pw=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const date=ms=>new Date(ms).toISOString().slice(0,10),D=86400000;
for(const [engine,width] of [['chromium',1440],['webkit',390]]){
 test('shared range and single calendar, real native values and actions / '+engine,{timeout:55000},async()=>{
  const dir=await fs.mkdtemp(path.join(os.tmpdir(),'hq-calendar-')),env={...process.env,HOME:dir,CODEX_HOME:path.join(dir,'codex'),PYTHONPATH:root,PYTHONDONTWRITEBYTECODE:'1',AGENTHQ_DB:path.join(dir,'fixture.db')};
  let server,browser;const run=code=>execFileSync(python,['-c',code],{cwd:root,env,encoding:'utf8'}).trim();
  try{
   execFileSync(path.join(root,'bin','agent-hq'),['sandbox','init','--db',env.AGENTHQ_DB],{env});
   run("from agenthq import core; db=core.connect(); db.execute(\"INSERT INTO projects(slug,name,path) VALUES('calendar','Calendar Project','/fixture/calendar')\"); db.commit(); core.add_task(db,'Calendar task',1,due='2026-06-01')");
   server=spawn(python,['-u','-c',"from agenthq.server import Handler,ThreadingHTTPServer; s=ThreadingHTTPServer(('127.0.0.1',0),Handler); print(s.server_port); s.serve_forever()"],{cwd:root,env,stdio:['ignore','pipe','inherit']});
   const port=await new Promise((ok,no)=>{server.stdout.once('data',d=>ok(Number(d.toString().trim())));server.once('error',no);server.once('exit',c=>no(Error('fixture stopped '+c)))});
   const url='http://127.0.0.1:'+port;browser=await pw[engine].launch();const page=await browser.newPage({viewport:{width,height:844}}),errors=[];
   page.on('pageerror',e=>errors.push(String(e)));await page.route('**/*',r=>new URL(r.request().url()).origin!==url?r.abort():r.continue());
   const calendar=()=>page.locator('dialog.hq-date-popup'),trigger=id=>page.locator('#'+id+' + .hq-date-control .hq-date-trigger');
   const action=name=>page.waitForResponse(r=>r.url().endsWith('/api/action')&&r.request().postDataJSON().action===name);
   await page.goto(url+'/#tasks');await page.getByRole('button',{name:'Open task Calendar task'}).click();
   await trigger('ws-field-due').click();await calendar().waitFor({state:'visible'});
   const single=calendar().getByRole('textbox');await single.fill('2026-06-10');
   await page.keyboard.press('Escape');await calendar().waitFor({state:'detached'});assert.equal(await page.locator('#ws-field-due').inputValue(),'2026-06-01');assert.ok(await page.locator('#drawer').evaluate(el=>el.classList.contains('open')));
   await trigger('ws-field-due').click();await calendar().getByRole('textbox').fill('2026-06-10');
   const day=calendar().getByRole('button',{name:'2026-06-10',exact:true});await day.focus();await page.keyboard.press('ArrowRight');await page.keyboard.press('Enter');
   assert.equal(await calendar().getByRole('textbox').inputValue(),'2026-06-11');
   const save=action('board_edit');await calendar().getByRole('button',{name:'Apply',exact:true}).click();assert.equal((await save).status(),200);
   await page.waitForFunction(()=>document.querySelector('#ws-field-due')?.value==='2026-06-11');
   assert.equal(run("from agenthq import core; print(core.get_task(core.connect(),1)['due'])"),'2026-06-11');
   await page.getByRole('button',{name:'Close details'}).click();
   // Calendar nested in the actual Add deal dialog, with no premature submit.
   await page.goto(url+'/#clients');await page.locator('#ws-add-deal').click();await trigger('ws-deal-date').click();
   await calendar().getByRole('textbox').fill('2026-07-04');
   await calendar().getByRole('button',{name:'Apply',exact:true}).click();await calendar().waitFor({state:'detached'});
   assert.ok(await page.locator('#ws-add-deal-dialog').isVisible());assert.equal(await page.locator('#ws-deal-date').inputValue(),'2026-07-04');
   assert.equal(run("from agenthq import core; print(core.connect().execute('SELECT count(*) FROM deals').fetchone()[0])"),'0');
   await page.locator('#ws-client').fill('Calendar deal');await page.locator('#ws-deal-project').selectOption('__unlinked__');
   const deal=action('deal_add');await page.locator('#ws-add-deal-dialog').getByRole('button',{name:'Add deal',exact:true}).click();assert.equal((await deal).status(),200);
   const card=page.getByRole('button',{name:'Open deal Calendar deal'});await card.click();await trigger('ws-field-next_at').click();
   await calendar().getByRole('textbox').fill('2026-07-06');const changed=action('deal_set');await calendar().getByRole('button',{name:'Apply',exact:true}).click();assert.equal((await changed).status(),200);
   assert.equal(run("from agenthq import core; print(core.connect().execute('SELECT next_at FROM deals').fetchone()[0])"),'2026-07-06');
   // Actual project filter range retains optional endpoints and UTC strings.
   const scope=run("from agenthq import core; print(core.connect().execute('SELECT scope_token FROM projects WHERE id=1').fetchone()[0])");
   await page.goto(url+'/?open=project:1&project='+scope+'&tab=tasks#projects');await page.getByRole('heading',{name:'Calendar Project',exact:true}).waitFor();
   await page.locator('input[name=start] + .hq-date-control .hq-date-trigger').click();
   const start=calendar().getByRole('textbox',{name:'Start date',exact:true}),end=calendar().getByRole('textbox',{name:'End date',exact:true});
   const now=new Date(),utcToday=date(Date.now()),y=now.getUTCFullYear(),m=now.getUTCMonth(),mon=D*((now.getUTCDay()+6)%7),mid=Date.parse(utcToday+'T00:00:00Z');
   const expected=[['Today',utcToday,utcToday],['Week',date(mid-mon),date(mid-mon+6*D)]];
   for(const [key,n] of [['Month',1],['Quarter',3],['Half-year',6],['Year',12]]){const a=Math.floor(m/n)*n;expected.push([key,date(Date.UTC(y,a,1)),date(Date.UTC(y,a+n,1)-D)])}
   for(const [label,a,b] of expected){await calendar().getByRole('button',{name:label,exact:true}).click();assert.equal(await start.inputValue(),a);assert.equal(await end.inputValue(),b)}
   assert.ok(await calendar().evaluate(el=>{const r=el.getBoundingClientRect();return r.left>=0&&r.right<=innerWidth&&el.scrollWidth<=el.clientWidth}));
   await start.fill('2026-06-12');await end.fill('2026-06-11');await calendar().getByRole('button',{name:'Apply',exact:true}).click();
   await calendar().getByText('The end date cannot be before the start date.',{exact:true}).waitFor();
   assert.ok(await calendar().isVisible());
   await start.fill('2026-06-11');await calendar().getByRole('button',{name:'Same day',exact:true}).click();assert.equal(await end.inputValue(),'2026-06-11');
   await calendar().getByRole('button',{name:'Apply',exact:true}).click();
   assert.equal(await page.locator('input[name=start]').inputValue(),'2026-06-11');assert.equal(await page.locator('input[name=end]').inputValue(),'2026-06-11');
   assert.equal(await page.locator('input[name=start]').evaluate(el=>el.valueAsNumber),Date.UTC(2026,5,11));
   const applied=action('project_history_page');await page.locator('.pw-filter-actions').getByRole('button',{name:'Apply',exact:true}).click();const req=(await applied).request().postDataJSON();
   assert.equal(req.filters.start,'2026-06-11');assert.equal(req.filters.end,'2026-06-11');
   await page.locator('input[name=end] + .hq-date-control .hq-date-trigger').click();await calendar().getByRole('button',{name:'Clear end',exact:true}).click();await calendar().getByRole('button',{name:'Apply',exact:true}).click();
   assert.equal(await page.locator('input[name=end]').inputValue(),'');
   const openRange=action('project_history_page');await page.locator('.pw-filter-actions').getByRole('button',{name:'Apply',exact:true}).click();const request=(await openRange).request().postDataJSON();
   assert.equal(request.filters.start,'2026-06-11');assert.ok(!('end' in request.filters));
   assert.deepEqual(errors,[]);
  }finally{if(browser)await browser.close();if(server&&server.exitCode===null){const done=new Promise(r=>server.once('exit',r));server.kill();await done}await fs.rm(dir,{recursive:true,force:true})}
 })
}
