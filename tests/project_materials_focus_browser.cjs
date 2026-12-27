/* Keyboard acceptance against the real Materials view, temporary Git repo and local DB. */
const assert=require('node:assert/strict'),path=require('node:path'),cp=require('node:child_process'),readline=require('node:readline');
const pw=require(process.env.PLAYWRIGHT_MODULE||'playwright');
async function run(engine){
 const fixture=cp.spawn(process.env.PYTHON||'python3',[path.join(__dirname,'project_materials_browser_fixture.py')],{stdio:['ignore','pipe','inherit'],env:{...process.env,PYTHONDONTWRITEBYTECODE:'1'}});
 let browser;
 try{
  const f=await new Promise((ok,fail)=>{readline.createInterface({input:fixture.stdout}).once('line',s=>ok(JSON.parse(s)));fixture.once('exit',c=>fail(Error('fixture exit '+c)))});
  browser=await pw[engine].launch({headless:true});const page=await browser.newPage();page.setDefaultTimeout(7500);
  let hold=null,deferred=null;const errors=[],outside=[];page.on('pageerror',e=>errors.push(String(e)));
  await page.route('**/*',async r=>{const q=r.request();if(new URL(q.url()).origin!==f.origin){outside.push(q.url());return r.abort()}if(hold&&q.method()==='POST'&&q.postDataJSON().action===hold){hold=null;await new Promise(ok=>{deferred=ok})}return r.continue()});
  await page.goto(f.origin+'/#projects');await page.getByRole('button',{name:'Open project Materials fixture',exact:true}).click();
  await page.getByRole('tab',{name:'Materials',exact:true}).click();
  const m=page.locator('hq-project-materials'),file=m.getByRole('button',{name:'Preview README.md',exact:true}),pin=m.getByRole('button',{name:'Pin exact reference'}),copy=m.getByRole('button',{name:'Copy reference'}),refresh=m.getByRole('button',{name:'Refresh',exact:true}),search=m.getByRole('searchbox');
  const focused=target=>target.evaluate(e=>document.activeElement===e);
  await file.focus();await page.keyboard.press('Enter');await m.getByText('Visible committed text.',{exact:true}).waitFor();
  assert.ok(await focused(m.getByRole('heading',{name:'Material preview'})),'keyboard preview should move focus to results');
  // macOS WebKit defaults to text-only Tab navigation; Option-Tab traverses controls.
  await page.keyboard.press(engine==='webkit'&&process.platform==='darwin'?'Alt+Tab':'Tab');assert.ok(await focused(pin),'next focusable control should be Pin; got '+await page.evaluate(()=>document.activeElement?.outerHTML.slice(0,200)));
  await page.keyboard.press('Enter');await m.getByText('Exact reference pinned.',{exact:true}).waitFor();assert.ok(await focused(copy),'post-pin focus should move to Copy, not disabled Pinned or BODY');
  const ref=m.locator('.pm-ref-list').getByRole('button',{name:'Preview',exact:true});await ref.focus();await page.keyboard.press('Space');await m.getByText('Visible committed text.',{exact:true}).waitFor();assert.ok(await focused(m.getByRole('heading',{name:'Material preview'})),'pinned preview should announce results');
  await refresh.focus();const response=page.waitForResponse(r=>r.request().method()==='POST'&&r.request().postDataJSON().action==='project_materials_list');await page.keyboard.press('Enter');await response;await m.getByText('Select a file or pinned reference.').waitFor();
  assert.ok(await focused(refresh),'refresh should keep focus');
  hold='project_materials_preview';await file.focus();const started=page.waitForRequest(q=>q.method()==='POST'&&q.postDataJSON().action==='project_materials_preview');await page.keyboard.press('Enter');await started;
  await search.focus();await page.keyboard.type('REA');await page.keyboard.press('ArrowLeft');const caret=await search.evaluate(e=>e.selectionStart);
  assert.equal(typeof deferred,'function');deferred();await m.getByText('Visible committed text.',{exact:true}).waitFor();
  assert.ok(await focused(search),'late reply should not steal focus');assert.equal(await search.inputValue(),'REA');assert.equal(await search.evaluate(e=>e.selectionStart),caret);
  assert.deepEqual(errors,[]);assert.deepEqual(outside,[]);console.log('PASS',engine,'preview / pin / reference / refresh / late reply + search caret');
 }finally{if(browser)await browser.close();fixture.kill('SIGTERM')}
}
(async()=>{let failed=false;for(const e of ['chromium','webkit']){try{await run(e)}catch(err){failed=true;console.error(e,err)}}process.exitCode=failed?1:0})();
