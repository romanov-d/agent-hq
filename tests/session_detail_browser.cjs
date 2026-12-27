/* Actual full shell/API; recorded session metadata only. */
const assert=require('node:assert/strict'),path=require('node:path'),cp=require('node:child_process'),rl=require('node:readline');
const pw=require(process.env.PLAYWRIGHT_MODULE||'playwright');
async function fixture(){
 const p=cp.spawn('python3',[path.join(__dirname,'session_detail_browser_fixture.py')],{stdio:['pipe','pipe','inherit'],env:process.env});
 const exit=new Promise((res,rej)=>{p.once('exit',res);p.once('error',rej)});
 const lines=rl.createInterface({input:p.stdout});const url=await new Promise((res,rej)=>{lines.once('line',res);p.once('error',rej);p.once('exit',code=>rej(Error('fixture exit '+code)))});
 assert.match(url,/^http:\/\/127\.0\.0\.1:\d+$/);
 return {url,stop:async()=>{p.stdin.end('stop\n');assert.equal(await exit,0);lines.close()}};
}
(async()=>{let passed=0;
 for(const engine of ['chromium','webkit']){
  const b=await pw[engine].launch({headless:true});
  try{for(const width of [1440,390]){
   const fx=await fixture();const c=await b.newContext({viewport:{width,height:900},colorScheme:width===390?'dark':'light'});
   try{
    const page=await c.newPage(),errors=[];
    page.on('pageerror',e=>errors.push(String(e)));page.on('console',m=>{if(m.type()==='error')errors.push(m.text())});
    await page.route('**/*',r=>r.request().url().startsWith(fx.url+'/')?r.continue():r.abort());
    const ready=async(n)=>page.waitForFunction(n=>document.querySelectorAll('[data-ledger-open]').length===n,n);
    await page.goto(fx.url+'/#agents');
    await page.getByRole('heading',{name:'Session ledger',exact:true}).waitFor();await ready(3);
    const row=page.locator('.ledger-row').filter({has:page.getByText('Alpha fixture',{exact:true})});
    const button=row.locator('[data-ledger-open]');await button.click();
    const details=row.locator('.ledger-session-details');assert.equal(await details.isVisible(),true);
    const text=await details.innerText();assert.match(text,/2026-01-01 10:20:00/);assert.match(text,/20 min/);assert.match(text,/Recorded metadata only/);
    assert.doesNotMatch(text,/raw-provider-session-fixture|private-fixture-path/);
    if(process.env.SESSION_SCREENSHOTS&&engine==='chromium')await page.screenshot({path:path.join(process.env.SESSION_SCREENSHOTS,'agent-detail-'+width+'.png'),fullPage:true});
    await button.click();assert.equal(await details.isVisible(),false);
    await page.locator('#ledger-project').selectOption({label:'Beta fixture'},{force:true});await ready(1);
    assert.equal(await page.locator('.ledger-row').getByText('Alpha fixture',{exact:true}).count(),0);
    const global=width===390?'#mobile-project-select':'#shell-project-select';
    await page.locator(global).selectOption({label:'Alpha fixture'},{force:true});
    await page.goto(fx.url+'/#agents');await ready(1);
    assert.match(await page.locator('.ledger-project-name').innerText(),/Alpha fixture/);
    assert.equal(await page.locator('#ledger-project').count(),0);
    assert.equal(await page.locator('#ledger-file').isDisabled(),true);
    await page.locator(global).selectOption({label:'Beta fixture'},{force:true});
    await page.goto(fx.url+'/#journal');
    await page.getByText('No recent journal entries for this project',{exact:true}).waitFor();
    assert.equal(await page.getByText('Recorded Alpha result only',{exact:true}).count(),0);
    assert.match(await page.locator('.sys-journal .ledger-scope-label').innerText(),/Beta fixture/);
    await page.locator(global).selectOption({label:'All projects'},{force:true});
    await page.goto(fx.url+'/#journal');
    await page.locator('#sys-journal-project').selectOption({label:'Beta fixture'},{force:true});
    await page.getByText('No recent journal entries for this project',{exact:true}).waitFor();
    assert.equal(await page.getByText('Recorded Alpha result only',{exact:true}).count(),0);
    if(process.env.SESSION_SCREENSHOTS&&engine==='chromium')await page.screenshot({path:path.join(process.env.SESSION_SCREENSHOTS,'journal-empty-scope-'+width+'.png'),fullPage:true});
    await page.locator('#sys-journal-project').selectOption({label:'All projects'},{force:true});
    await page.getByText('Recorded Alpha result only',{exact:true}).waitFor();
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
    assert.deepEqual(errors,[]);
    passed++;console.log('PASS',engine,width);
   }finally{await c.close();await fx.stop()}
  }}finally{await b.close()}
 } console.log('Agents/Journal browser PASS',passed);
})().catch(e=>{console.error(e);process.exitCode=1});
