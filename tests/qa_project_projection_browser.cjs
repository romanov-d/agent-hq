/* Exact current project receipt path against disposable local DB and Git checkout. */
const assert=require('node:assert/strict'),path=require('node:path');
const pw=require(process.env.PLAYWRIGHT_MODULE||'playwright');
(async()=>{
 const [origin,head,expected,archived,security]=process.argv.slice(2),n=Number(archived);
 for(const [engine,width] of [['chromium',1440],['webkit',390]]){
  const b=await pw[engine].launch({headless:true});try{
   const context=await b.newContext({viewport:{width,height:900}}),errors=[],outside=[],requests=[];
   await context.route('**/*',r=>{const q=r.request();if(new URL(q.url()).origin!==origin){outside.push(q.url());return r.abort()}if(q.method()==='POST')requests.push(q.postDataJSON());return r.continue()});
   const page=await context.newPage();page.on('pageerror',e=>errors.push(String(e)));
   for(const [route,wanted,count] of [['crash-lab','Synthetic compatibility matrix',n],['visual-proof','Committed static browser bundle',n],['security-gate','Local native scanners',0]]){
    await page.goto(origin+'/#'+route);const scope=page.locator('hq-verification-project');const choice=scope.locator('select');
    await choice.locator('xpath=following-sibling::button').click();await page.getByRole('option',{name:'project',exact:true}).click();
    if(route==='security-gate'&&security!=='1'){
     await scope.getByRole('heading',{name:'No project report recorded'}).waitFor();continue;
    }
    await scope.getByRole('heading',{name:'Current project reports'}).waitFor();const card=scope.locator('.sys-qa-report-list').first().locator('.sys-qa-report');
    assert.equal(await card.count(),1);assert.match(await card.innerText(),new RegExp(wanted));assert.match(await scope.locator('.sys-qa-current').innerText(),new RegExp(head));
    assert.match(await card.innerText(),new RegExp(route==='security-gate'?'Incomplete|Fail':expected==='pass'?'Pass':'Fail'));
    if(count){const old=scope.locator('.sys-qa-archive');assert.equal(await old.getAttribute('open'),null);await old.locator('summary').first().click();assert.equal(await old.locator('.sys-qa-report').count(),count);await old.locator('summary').first().click()}
    await card.getByText('Evidence references',{exact:true}).click();assert.equal(await card.getByText(head,{exact:true}).count(),1);
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'horizontal overflow');
    assert.ok(await scope.locator('.sys-qa-project-label').evaluate(e=>e.getBoundingClientRect().height<=parseFloat(getComputedStyle(e).fontSize)*1.6),'Project label wraps');
    if(process.env.QA_PROJECT_SCREENSHOTS)await page.screenshot({path:path.join(process.env.QA_PROJECT_SCREENSHOTS,[route,await card.getAttribute('data-receipt-status'),head.slice(0,8),engine].join('-')+'.png'),fullPage:true});
   }
   assert.deepEqual(errors,[]);assert.deepEqual(outside,[]);
   // Visual Proof reads the journey separately from static browser evidence.
   const reports=requests.filter(x=>x.action==='p3_qa_reports');
   assert.deepEqual(reports.map(x=>x.kind).sort(),['browser','crash','journey','security']);
   assert.ok(reports[0].project_id && reports[0].project_token);
   assert.ok(reports.every(x=>x.project_id===reports[0].project_id && x.project_token===reports[0].project_token));
   console.log('PASS project receipt UI',engine,width,expected,head);
   await context.close();
  }finally{await b.close()}
 }
})().catch(e=>{console.error(e);process.exitCode=1});
