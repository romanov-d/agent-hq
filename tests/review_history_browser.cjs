/* Run against a disposable local ledger; verify actual inspector/link, not hand-written markup. */
const {spawn}=require('node:child_process'), readline=require('node:readline'), path=require('node:path');
const assert=require('node:assert/strict');
const pw=require(process.env.PLAYWRIGHT_MODULE||'playwright');
async function main(){
 const fixture=spawn('python3',[path.join(__dirname,'review_history_fixture.py')],{
   env:{...process.env,PYTHONDONTWRITEBYTECODE:'1'},stdio:['pipe','pipe','inherit']});
 try{
   const rl=readline.createInterface({input:fixture.stdout});
   const line=await Promise.race([rl[Symbol.asyncIterator]().next(),new Promise((_,no)=>fixture.on('exit',()=>no(Error('Fixture exited'))))]);
   const f=JSON.parse(line.value),out=process.argv[2];
   for(const engine of ['chromium','webkit']){
     const b=await pw[engine].launch({headless:true});
     try{
       const ctx=await b.newContext({viewport:{width:engine==='chromium'?1440:390,height:900},colorScheme:engine==='chromium'?'light':'dark'});
       await ctx.route('**/*',r=>new URL(r.request().url()).origin===f.url?r.continue():r.abort());
       const page=await ctx.newPage(),errors=[];page.on('pageerror',e=>errors.push(String(e)));
       await page.goto(f.url+'/#missions');const switcher=page.locator('#mission-switch');await switcher.selectOption(String(f.mission));
       assert.match(await page.locator('.hero-project').textContent(),new RegExp(f.project,'i'));
       const newBtn=page.locator('[data-inspect-attempt="'+f.new+'"]');
       assert.equal(await newBtn.getAttribute('aria-pressed'),'true');
       const newDetails=page.locator('[data-run-details="'+f.new+'"]');
       await newDetails.locator('summary').click();
       assert.equal(await newDetails.getByRole('link',{name:'Review packet & diff'}).getAttribute('href'),'/review/'+f.new);
       const curr=await(await page.request.get(f.url+'/api/handoff/'+f.task+'/'+f.new)).json();
       assert.equal(curr.checkpoint_sha,f.head);assert.equal(curr.proof_current,false);
       await page.locator('[data-inspect-attempt="'+f.old+'"]').click();
       const priorDetails=page.locator('[data-run-details="'+f.old+'"]');await priorDetails.locator('summary').click();
       assert.match(await priorDetails.textContent(),/Historical/);
       assert.equal(await page.locator('.proof-pass').count(),0);
       assert.equal(await page.locator('.proof-historical').count(),1);
       assert.match(await page.locator('.proof-historical').textContent(),/Historical pass · not current proof/);
       const old=await(await page.request.get(f.url+'/api/handoff/'+f.task+'/'+f.old)).json();
       assert.equal(old.checkpoint_sha,f.prior);assert.equal(old.historical,true);
       assert.equal(old.evidence[0].passed,true);assert.equal(old.proof_current,false);
       const popup=page.waitForEvent('popup');await priorDetails.getByRole('link',{name:'Review packet & diff'}).click();
       const review=await popup;await review.waitForLoadState('domcontentloaded');
       assert.ok(review.url().endsWith('/review/'+f.old));
       await review.getByText('Historical attempt. This checkpoint cannot verify the latest attempt.').waitFor();
       assert.equal(await review.locator('.badge').textContent(),'INCOMPLETE');
       assert.equal(await review.getByText(f.prior,{exact:true}).count(),1);
       assert.equal(await switcher.inputValue(),String(f.mission));
       const st=await(await page.request.get(f.url+'/api/state')).json();
       assert.equal(st.mission_control.tasks.find(t=>t.id===f.task).proof_current,false);
       assert.equal(st.mission_control.missions.find(m=>m.id===f.mission).verified_count,0);
       assert.deepEqual(errors,[]);
       if(out)await page.screenshot({path:path.join(out,'history-'+engine+'.png'),fullPage:true});
       console.log(engine+' current/historical selection, neutral badge, exact project/SHA/handoff, 0 verified, popup preserved');
       await ctx.close();
     }finally{await b.close()}
   }
 }finally{fixture.stdin.end('\n')}
}
main().catch(e=>{console.error(e);process.exitCode=1;});
