/* Real dashboard + synthetic fixture, independent responsive matrix.
   In isolated design worktrees, inject the lane stylesheet as the actual shell
   imports it only once integration is merged. Integrated run uses served CSS. */
const {spawn}=require('node:child_process'), readline=require('node:readline'), path=require('node:path');
const assert=require('node:assert/strict');
const pw=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const css=path.join(__dirname,'../agenthq/dashboard/review.css');
async function loadView(page,f,view){
  await page.goto(f.url+'/#'+encodeURIComponent(view));
  if(!await page.locator('link[href="/assets/review.css"]').count())await page.addStyleTag({path:css});
}
async function scope(page,f){
  const select=page.locator('#collab-project');
  await select.waitFor();
  if(!await select.isDisabled())await select.selectOption(f.token);
  await page.locator('[data-collab-attempt="'+f.attempt+'"]').waitFor();
}
async function main(){
 const out=process.argv[2];if(!out)throw Error('Provide private existing capture directory');
 const fixture=spawn('python3',[path.join(__dirname,'design_review_fixture.py')],{env:{...process.env,PYTHONDONTWRITEBYTECODE:'1'},stdio:['pipe','pipe','inherit']});
 try{
   const rl=readline.createInterface({input:fixture.stdout});
   const line=await Promise.race([rl[Symbol.asyncIterator]().next(),new Promise((_,no)=>fixture.on('exit',()=>no(Error('Fixture exited'))))]);
   const f=JSON.parse(line.value),origin=new URL(f.url).origin;
   if(!process.argv.includes('--actions-only'))for(const engine of ['chromium','webkit']){
     const b=await pw[engine].launch({headless:true});
     try{
       for(const width of [320,390,768,1440])for(const theme of ['light','dark']){
         const ctx=await b.newContext({viewport:{width,height:width<500?844:930},colorScheme:theme,acceptDownloads:true});
         const page=await ctx.newPage(),errors=[];page.on('pageerror',e=>errors.push(String(e)));
         await ctx.route('**/*',r=>new URL(r.request().url()).origin===origin?r.continue():r.abort());
         const save=(engine==='chromium'&&width===1440&&theme==='light')||(engine==='webkit'&&width===390&&theme==='dark');
         const suffix=engine+(width===1440?'-desktop':'-mobile');
         await loadView(page,f,'agents');
         await page.locator('.ledger-row').first().waitFor();
         assert.equal(await page.locator('.ledger-row').count(),3);
         assert.match(await page.locator('.ledger-summary').textContent(),/3 matching records/);
         assert.match(await page.locator('.ledger-panel').textContent(),/Open record/);
         assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'ledger overflow');
         const search=page.locator('#ledger-query');await search.fill('Launch QA');await page.waitForFunction(()=>document.querySelector('.ledger-summary')?.textContent.includes('2 matching records'));
         await search.fill('');await page.waitForFunction(()=>document.querySelector('.ledger-summary')?.textContent.includes('3 matching records'));
         if(save)await page.screenshot({path:path.join(out,'agents-'+suffix+'.png')});
         await loadView(page,f,'review-&-docs');
         await scope(page,f);
         const row=page.locator('[data-collab-attempt="'+f.attempt+'"]');
         assert.match(await row.textContent(),/Recorded verified/);assert.match(await row.textContent(),/Awaiting decision/);
         const packetLink=page.locator('.review-queue-row .review-tertiary');
         assert.equal(await packetLink.getAttribute('href'),'/review/'+f.attempt);
         if(save)await page.screenshot({path:path.join(out,'queue-'+suffix+'.png')});
         await row.click();
         const back=page.locator('#collab-back');await back.waitFor();
         assert.equal(await page.locator('.review-revision code').textContent(),f.head);
         assert.match(await page.locator('.review-inspector').textContent(),/Record separate reviewer recommendation/);
         assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'review overflow');
         if(save)await page.screenshot({path:path.join(out,'inspector-'+suffix+'.png')});
         // Exact packet opens in another tab without losing selected review.
         const popup=page.waitForEvent('popup');await page.getByRole('link',{name:/Exact review packet/}).click();
         const packet=await popup;await packet.waitForLoadState('domcontentloaded');assert.ok(packet.url().endsWith('/review/'+f.attempt));
         await packet.close();assert.equal(await page.locator('.review-revision code').textContent(),f.head);
         await back.click();await row.waitFor();assert.equal(await row.evaluate(e=>document.activeElement===e),true);
         await page.locator('[data-collab-tab="providers"]').click();
         await page.getByText('Inspect fixture access guard',{exact:true}).waitFor();
         assert.match(await page.locator('#collab-content').textContent(),/Reported passed/);
         assert.match(await page.locator('#collab-content').textContent(),/not independent proof/);
         await page.locator('.review-operation-disclosure summary').first().click();
         assert.ok(await page.locator('#collab-fixture').isVisible());
         if(save)await page.screenshot({path:path.join(out,'providers-'+suffix+'.png')});
         assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'provider overflow');
         await page.locator('[data-collab-tab="docs"]').click();await page.locator('#collab-docs').waitFor();
         await page.locator('#collab-docs input[name=base]').fill(f.base);
         await page.locator('#collab-docs input[name=head]').fill(f.head);
         await page.locator('#collab-docs input[name=approved]').check();
         await page.locator('#collab-docs button[type=submit]').click();
         await page.getByText('Documentation drift',{exact:true}).waitFor();
         assert.match(await page.locator('#collab-doc-results').textContent(),/indexed symbols/);
         assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'docs overflow');
         if(save)await page.screenshot({path:path.join(out,'docs-'+suffix+'.png')});
         assert.deepEqual(errors,[]);
         console.log(engine+' '+width+' '+theme+' real session filters, exact link/back, provider local forms, docs result');
         await ctx.close();
       }
     }finally{await b.close()}
   }
   // Explicit action tests once against the same disposable server: check scope,
   // draft persistence/consent boundary, local recommendation + human approval.
   const b=await pw.chromium.launch({headless:true});
   try{
     const ctx=await b.newContext({viewport:{width:1440,height:930},acceptDownloads:true});
     await ctx.route('**/*',r=>new URL(r.request().url()).origin===origin?r.continue():r.abort());
     const page=await ctx.newPage();
     await loadView(page,f,'review-&-docs');await scope(page,f);
     await page.locator('[data-collab-attempt="'+f.attempt+'"]').click();await page.locator('#collab-decision').waitFor();
     await page.locator('#collab-decision input[name=actor]').fill('Synthetic independent reviewer');
     await page.locator('#collab-decision textarea[name=comment]').fill('Inspected exact fixture');
     await page.locator('#collab-decision select[name=decision]').selectOption('accept');
     await page.locator('#collab-decision input[name=approved]').check();
     await page.evaluate(()=>render());await page.locator('#collab-decision textarea[name=comment]').waitFor();
     assert.equal(await page.locator('#collab-decision textarea[name=comment]').inputValue(),'Inspected exact fixture');
     assert.equal(await page.locator('#collab-decision input[name=approved]').isChecked(),false);
     await page.locator('#collab-decision button[type=submit]').click();await page.getByText('Confirm the reviewed local operation first.').waitFor();
     await page.locator('#collab-decision input[name=approved]').check();await page.locator('#collab-decision button[type=submit]').click();
     await page.getByText('Record human decision',{exact:true}).waitFor();
     await page.locator('#collab-decision input[name=actor]').fill('Synthetic human operator');
     await page.locator('#collab-decision textarea[name=comment]').fill('Approved locally only');
     await page.locator('#collab-decision select[name=decision]').selectOption('accept');
     await page.locator('#collab-decision input[name=approved]').check();
     await page.locator('#collab-decision button[type=submit]').click();await page.getByText('No merge performed.',{exact:false}).last().waitFor();
     assert.match(await page.locator('.review-inspector').textContent(),/Accepted locally/);
     // Local provider draft form and session archive/restore/export still execute.
     await page.locator('[data-collab-tab="providers"]').click();await page.locator('.review-operation-disclosure').nth(1).locator('summary').click();
     const draft=page.locator('#collab-draft');
     for(const [name,value] of Object.entries({repo:'synthetic/repo',base:'main',head:'fixture-branch',revision:f.head,title:'Synthetic local proposal',body:'No merge'}))await draft.locator('[name="'+name+'"]').fill(value);
     await draft.locator('[name=approved]').check();await draft.locator('button[type=submit]').click();
     await page.getByText('Synthetic local proposal',{exact:true}).waitFor();
     await page.locator('.review-operation-disclosure').first().locator('summary').click();
     const stage=page.locator('#collab-fixture');
     await stage.locator('[name=repo]').fill('synthetic/repo');
     await stage.locator('[name=number]').fill('8');
     await stage.locator('[name=raw]').fill(JSON.stringify({number:8,title:'Synthetic offline issue',body:'Offline only',state:'open'}));
     await stage.locator('[name=approved]').check();await stage.locator('button[type=submit]').click();
     const item=page.locator('.review-provider-row').filter({hasText:'Synthetic offline issue'});await item.waitFor();
     await item.locator('[name=approved]').check();await item.getByRole('button',{name:'Import issue'}).click();
     await page.waitForFunction(()=>[...document.querySelectorAll('.review-provider-row')].some(e=>e.textContent.includes('Synthetic offline issue')&&e.textContent.includes('imported')));
     await page.locator('.review-operation-disclosure').nth(2).locator('summary').click();
     const ci=page.locator('#collab-ci');
     await ci.locator('[name=event_id]').fill('synthetic-ui-ci');
     await ci.locator('[name=head]').fill(f.head);
     await ci.locator('[name=status]').selectOption('failed');
     await ci.locator('[name=approved]').check();await ci.locator('button[type=submit]').click();
     await page.getByText('Reported failed',{exact:true}).waitFor();
     await loadView(page,f,'agents');await page.locator('.ledger-row').first().waitFor();
     const work=page.locator('[data-ledger-group]').first();
     await work.fill('Renamed local workstream');await work.press('Tab');
     await page.locator('.ledger-group-head h3').filter({hasText:'Renamed local workstream'}).waitFor();
     const exportPromise=page.waitForEvent('download');await page.locator('#ledger-export').click();
     const downloaded=await exportPromise;assert.equal(downloaded.suggestedFilename(),'agent-hq-sessions.json');
     const metadataPath=await downloaded.path();await page.locator('#ledger-file').setInputFiles(metadataPath);
     await page.waitForFunction(()=>document.querySelector('.ledger-summary')?.textContent.includes('3 matching records'));
     await page.locator('[data-ledger-archive]').first().click();await page.waitForFunction(()=>document.querySelector('.ledger-summary')?.textContent.includes('2 matching records'));
     await page.locator('#ledger-archive').selectOption('1');await page.waitForFunction(()=>document.querySelector('.ledger-summary')?.textContent.includes('1 matching record'));
     await page.locator('[data-ledger-archive]').first().click();await page.waitForFunction(()=>document.querySelector('.ledger-summary')?.textContent.includes('0 matching records'));
     console.log('actual reviewer/human decisions, draft fence, local PR, offline stage/import, CI event, ledger edit/import/export/archive/restore PASS');
     await ctx.close();
   }finally{await b.close()}
 }finally{fixture.stdin.end('\n')}
}
main().catch(e=>{console.error(e);process.exitCode=1;});
