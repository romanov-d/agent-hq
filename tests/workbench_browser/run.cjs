const {chromium,webkit}=require('playwright'),assert=require('node:assert/strict'),fs=require('node:fs/promises'),p=require('node:path');
const {spawn,execFileSync}=require('node:child_process'),os=require('node:os');
(async()=>{
const root=p.resolve(__dirname,'../..');
const output=await fs.mkdtemp(p.join(os.tmpdir(),'agenthq-workbench-evidence-'));
const env={...process.env,PYTHONPATH:root,PYTHONDONTWRITEBYTECODE:'1',AGENTHQ_DB:p.join(output,'synthetic.db')};
const python=process.env.PYTHON||'python3';
execFileSync(python,[p.join(__dirname,'fixture.py')],{cwd:root,env});
const server=spawn(python,['-u','-c',"from agenthq.server import Handler,ThreadingHTTPServer; s=ThreadingHTTPServer(('127.0.0.1',0),Handler); print(s.server_port); s.serve_forever()"],{cwd:root,env,stdio:['ignore','pipe','inherit']});
try {
const port=await new Promise((ok,no)=>{const exited=()=>no(Error('Fixture server stopped'));server.once('exit',exited);server.stdout.once('data',d=>{server.off('exit',exited);ok(Number(d.toString().trim()))});server.once('error',no)});
const url='http://127.0.0.1:'+port,errors=[];
console.log('Synthetic evidence:', output);
for(const [engine,browserType] of [['chromium',chromium],['webkit',webkit]]){
const browser=await browserType.launch({headless:true});
try{for(const [width,theme] of [320,390,768,1440].flatMap(w=>['light','dark'].map(t=>[w,t]))){
const context=await browser.newContext({viewport:{width,height:width<768?844:920},colorScheme:theme,acceptDownloads:true});const page=await context.newPage();page.setDefaultTimeout(5000);
page.on('pageerror',e=>errors.push(String(e)));const tag=engine+'-'+width+'-'+theme;
await page.goto(url+'/#overview'); const inbox=page.getByRole('region',{name:'Attention inbox'});
await inbox.getByText(/Proof failed/).waitFor();
for(const label of ['Lease expired','Awaiting proof','Needs review','Overdue']) await inbox.getByText(label,{exact:false}).waitFor();
assert.equal(await page.getByRole('progressbar',{name:'Verified mission tasks'}).getAttribute('aria-valuenow'),'25');
assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1),false,'inbox overflow '+tag);
await page.screenshot({path:p.join(output,tag+'-inbox.png')});
await inbox.getByRole('button',{name:/Gate.*Proof failed/}).click();await page.locator('#mission-inspector h3',{hasText:'Gate'}).waitFor();
await page.goto(url+'/#agents');await page.locator('#ledger-query').fill('garden journal');await page.getByText('1 matching record',{exact:true}).waitFor();
await page.locator('.ledger-group h3',{hasText:'Garden journal'}).waitFor();
await page.screenshot({path:p.join(output,tag+'-ledger.png')});
const overflow=await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1);assert.equal(overflow,false,'page overflow '+tag);
if(engine==='chromium'&&width===1440&&theme==='light'){
  const group=page.locator('.ledger-row input');await group.fill('Garden journal 2');await group.press('Tab');await page.locator('.ledger-group h3',{hasText:'Garden journal 2'}).waitFor();
  await group.fill('Garden journal');await group.press('Tab');await page.getByRole('heading',{name:'Garden journal',exact:true}).waitFor();
  const dlPromise=page.waitForEvent('download');await page.getByRole('button',{name:'Export this page'}).click();const dl=await dlPromise;const path=await dl.path(); const raw=await fs.readFile(path,'utf8');const b=JSON.parse(raw);
  assert(!raw.includes('/tmp/'));assert(!raw.includes('synthetic-id'));assert.equal(b.sessions.length,1);
  await page.locator('#ledger-file').setInputFiles({name:'sessions.json',mimeType:'application/json',buffer:Buffer.from(raw)});await page.getByText('Imported 0; 1 already present.').waitFor();
  await page.getByRole('button',{name:'Archive',exact:true}).click();await page.getByText('0 matching records').waitFor();
  await page.locator('#ledger-archive').selectOption('1');await page.getByText('1 matching record',{exact:true}).waitFor();
  await page.getByRole('button',{name:'Restore',exact:true}).click();await page.getByText('0 matching records').waitFor();
  await page.goto(url+'/#tasks');const card=page.locator('[data-task="2"]').first();await card.click();await page.locator('#ws-field-tags').fill('team, research');await page.locator('#ws-field-tags').press('Tab');
  await page.waitForFunction(()=>S.tasks.some(t=>t.tags==='team, research'));await page.keyboard.press('Escape');
  await card.dragTo(page.locator('.col[data-key="doing"]'));await page.waitForFunction(()=>S.tasks.some(t=>t.id===2&&t.status==='doing'));
}
await page.goto(url+'/#tasks');await page.locator('.ws-board').waitFor();assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1),false,'board overflow '+tag);
if(engine==='webkit'&&width===320&&theme==='dark'){
  await page.goto(url+'/#overview');
  const first=page.locator('[data-attention-task]').first();
  await first.focus();await page.keyboard.press('Enter');await page.locator('#mission-inspector h3',{hasText:'Clock'}).waitFor();
  await page.goto(url+'/#overview');await page.locator('[data-attention-task]').first().waitFor();
  await page.route('**/api/state',route=>route.abort());await page.evaluate(()=>load());await page.getByText('Attention state unavailable').waitFor();
  assert.equal(await page.getByText('Nothing needs attention').count(),0);
  await page.unroute('**/api/state');await page.evaluate(()=>load());
  await page.goto(url+'/#tasks');await page.locator('.ws-board').waitFor();
}
await page.screenshot({path:p.join(output,tag+'-board.png')});console.log('PASS',tag);await context.close();
}}finally{await browser.close()}
}
assert.deepEqual(errors,[]);console.log('0 page errors')
}finally{server.kill()}
})().catch(err=>{console.error(err);process.exit(1)});
