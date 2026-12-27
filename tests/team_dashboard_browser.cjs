/* Ordinary two-organization local fixture. No external traffic or account.
   Chromium pins the ephemeral certificate; WebKit is an isolated fixture
   context with trust exception for this routed local origin only. */
const assert=require('node:assert/strict'),readline=require('node:readline'),path=require('node:path'),pw=require(process.env.PLAYWRIGHT_MODULE||'playwright');
let stage="setup";
const input=readline.createInterface({input:process.stdin,crlfDelay:Infinity})[Symbol.asyncIterator]();
(async()=>{
 const f=JSON.parse((await input.next()).value),base=f.origin+'/api/team/';
 const browser=await pw[f.engine].launch(f.engine==='chromium'?{args:['--ignore-certificate-errors-spki-list='+f.pin]}:{});
 try{
 const ctx=await browser.newContext({viewport:{width:f.width,height:f.width<600?844:900},colorScheme:f.width<600?'light':'dark',ignoreHTTPSErrors:f.engine==='webkit'}),p=await ctx.newPage();
 p.setDefaultTimeout(10000);const errors=[],outside=[];
 p.on('pageerror',()=>errors.push('page error'));
 await p.route('**/*',r=>{if(new URL(r.request().url()).origin!==f.origin){outside.push('external request');return r.abort()}return r.continue()});
 const checkLayout=async()=>assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'horizontal overflow');
 const screenshot=async suffix=>{if(f.output)await p.screenshot({path:path.join(f.output,f.engine+'-'+f.width+'-'+suffix+'.png')})};
 const project=name=>p.locator('#projects').getByRole('checkbox',{name:'Select '+name+' project',exact:true});
 const report=async(name,n)=>{
  await project(name).check();await p.locator('#report').click();
  await p.locator('#report-content').getByText(n+' tasks',{exact:false}).waitFor();
  const counts=await p.locator('#report-content .count').allTextContents();
  assert.ok(counts.includes('1Projects')&&counts.includes('1Missions')&&counts.includes(n+'Mission tasks'),'counts do not match synthetic database');
  assert.ok((await p.locator('#report-content').textContent()).includes('Not aggregated'));
  assert.ok((await p.locator('#report-content').textContent()).includes('Not exposed'));
  const text=await p.locator('body').textContent();
  for(const marker of ['Owner-only workspace','Private synthetic mission title','Private synthetic task','/fixture/private/'])assert.ok(!text.includes(marker));
  await checkLayout();
 };
 stage="open";await p.goto(base+'ui');await p.locator('#sign-in').waitFor();await checkLayout();await screenshot('sign-in');
 stage='alpha login';await p.getByLabel('Organization ID').fill('alpha');await p.getByLabel('Access credential').fill(f.alpha_credential);await p.locator('#submit-login').click();
 await project('Alpha').waitFor();assert.equal(await project('Beta').count(),0);assert.equal(await p.locator('#credential').inputValue(),'');
 stage='alpha report';assert.ok(await p.locator('#report').isDisabled());await report('Alpha',2);await screenshot('alpha-report');
 stage='period report';await p.locator('.range button[data-days="30"]').click();assert.ok((await p.locator('#report-content').textContent()).includes('Select projects'));
 await p.locator('#report').click();await p.locator('#report-content').getByText('2 tasks',{exact:false}).waitFor();
 stage='reload';await p.reload();await project('Alpha').waitFor();assert.equal(await project('Alpha').isChecked(),false);await report('Alpha',2);
 stage='role revoke';process.stdout.write('ROLE_READY\n');assert.equal((await input.next()).value,'ROLE_REVOKED');
 await p.locator('#report').click();await p.getByText('No current project grants.',{exact:true}).waitFor();
 await p.getByText('Project access changed. Select projects again.',{exact:true}).waitFor();assert.equal(await project('Alpha').count(),0);assert.equal(await p.locator('#report-content .count').count(),0);assert.ok(await p.locator('#report').isDisabled());
 stage='logout';await p.locator('#logout').click();await p.getByText('Signed out.',{exact:true}).waitFor();assert.equal(await p.locator('#projects .project-line').count(),0);
 await p.reload();await p.locator('#sign-in').waitFor();
 stage='beta invite';await p.locator('#mode-invite').click();await p.getByLabel('Organization ID').fill('beta');await p.getByLabel('Invitation',{exact:true}).fill(f.beta_invitation);await p.locator('#submit-login').click();
 await project('Beta').waitFor();assert.equal(await project('Alpha').count(),0);await p.getByText('reviewer',{exact:true}).waitFor();await report('Beta',3);await screenshot('beta-report');
 stage='member revoke';process.stdout.write('MEMBER_READY\n');assert.equal((await input.next()).value,'MEMBER_REVOKED');
 await p.locator('#refresh').click();await p.getByText('Session expired or revoked.',{exact:true}).waitFor();
 assert.equal(await p.locator('#projects .project-line').count(),0);assert.equal(await p.locator('#report-content .count').count(),0);
 assert.deepEqual(await p.evaluate(()=>[localStorage.length,sessionStorage.length]),[0,0]);assert.deepEqual(errors,[]);assert.deepEqual(outside,[]);
 await ctx.close();console.log('TEAM_UI_PASS');
 }finally{await browser.close()}
})().catch(()=>{console.error('Team UI ordinary workflow failed: '+stage);process.exitCode=1});
