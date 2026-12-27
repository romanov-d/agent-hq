/* Offline interaction proof. Use a preinstalled playwright via PLAYWRIGHT_MODULE. */
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),os=require('node:os');
const {spawn,execFileSync}=require('node:child_process');
const net=require('node:net');
const root=path.resolve(__dirname,'..'), moduleName=process.env.PLAYWRIGHT_MODULE||'playwright';
let pw;try{pw=require(moduleName)}catch{}
const reserve=()=>new Promise(resolve=>{const s=net.createServer();s.listen(0,'127.0.0.1',()=>{const p=s.address().port;s.close(()=>resolve(p))})});
const sleep=n=>new Promise(r=>setTimeout(r,n));
const scopedKeys=['open','project','tab'];
const assertUnscoped=page=>{const u=new URL(page.url());assert.ok(scopedKeys.every(k=>!u.searchParams.has(k)),page.url());};
async function workspace(page,name,tab='summary'){
 await page.locator('hq-project-workspace h1').filter({hasText:name}).waitFor();
 await page.waitForFunction(()=>!!document.querySelector('.pw-body')?.innerText.trim()&&!document.querySelector('.pw-body').innerText.includes('Reading project…'));
 assert.equal(await page.locator('hq-project-workspace h1').innerText(),name);
 const u=new URL(page.url());assert.equal(u.hash,'#projects');assert.ok(/^project:[1-9][0-9]*$/.test(u.searchParams.get('open')));assert.match(u.searchParams.get('project'),/^[a-f0-9]{32}$/);assert.equal(u.searchParams.get('tab')||'summary',tab);
 assert.equal(await page.locator('#drawer.open').count(),0);
}
async function selectTab(page,name,tab){await page.getByRole('tab',{name:tab,exact:true}).click();await workspace(page,name,tab.toLowerCase());}
async function library(page){await page.locator('.pw-back').click();await page.locator('.ws-projects').waitFor();assertUnscoped(page);}

const matrix=process.env.HQ_PICKER_MATRIX==='full'?['chromium','webkit'].flatMap(engine=>[320,390,768,1440].flatMap(width=>['dark','light'].map(theme=>[engine,width,theme]))):[['chromium',390,'dark'],['webkit',1280,'light']];
for(const [engine,width,theme] of matrix){
  test('picker real import → favorites → recent → keyboard → project board → reload: '+[engine,width,theme].join('/'),{skip:!pw,timeout:55000},async()=>{
    const dir=fs.mkdtempSync(path.join(os.tmpdir(),'hq-picker-')),db=path.join(dir,'sandbox.db'),cli=path.join(root,'bin','agent-hq');
    let child,browser;
    try{
      const parent=path.join(dir,'synthetic-projects-'+('long-path-'.repeat(12)));fs.mkdirSync(parent);
      const names=['Aster','Birch'];for(const n of names)execFileSync('git',['init','-q',path.join(parent,n)]);
      const env={...process.env,HOME:dir,AGENTHQ_DB:db,PYTHONDONTWRITEBYTECODE:'1'};
      execFileSync(cli,['sandbox','init','--db',db],{env});
      const port=await reserve(),url='http://127.0.0.1:'+port;
      child=spawn(cli,['ui','--port',String(port),'--no-open'],{env,stdio:'ignore'});
      for(let i=0;i<100;i++){try{if((await fetch(url+'/api/state')).ok)break}catch{}await sleep(50)}
      browser=await pw[engine].launch({headless:true});
      const page=await browser.newPage({viewport:{width,height:844},colorScheme:theme}), errors=[];
      page.on('pageerror',e=>errors.push(String(e)));
      // Test explicit non-native fallback on every host; never open a real OS dialog.
      await page.route('**/api/state',async route=>{const response=await route.fetch();const state=await response.json();return route.fulfill({response,json:{...state,project_native_picker:false}})});
      await page.goto(url+'/#projects');await page.getByText('No projects yet',{exact:true}).waitFor();
      let permalink;
      for(const name of names){
        await page.locator('#picker-root').fill(path.join(parent,name));
        await page.getByRole('button',{name:'Import repository',exact:true}).click();await workspace(page,name);
        if(name==='Aster'){
          await page.getByRole('button',{name:'Add favorite'}).click();await workspace(page,name);
          await selectTab(page,name,'Settings');
          await page.getByRole('button',{name:'Edit project settings'}).click();await page.locator('#drawer.open #ws-field-name').waitFor();
          assert.equal(await page.locator('#ws-field-name').inputValue(),name);
          await page.locator('.picker-path summary').click();assert.match(await page.locator('.picker-path code').innerText(),/long-path-/);
          assert.equal(await page.evaluate(()=>document.querySelector('#drawer').scrollWidth<=document.querySelector('#drawer').clientWidth),true);
          permalink=await page.getByRole('link',{name:'Permalink to this project'}).getAttribute('href');
          const before=page.url();await page.keyboard.press('Escape');await workspace(page,name,'settings');assert.equal(page.url(),before);
        }
        await library(page);
      }
      await page.getByRole('button',{name:'Favorites',exact:true}).click();
      assert.equal(await page.locator('[data-proj]').count(),1);
      await page.reload();await page.locator('[data-proj]').waitFor();assert.equal(await page.locator('[data-proj]').count(),1);
      await page.getByRole('button',{name:'Recent',exact:true}).click();
      const cards=page.locator('.ws-projects [data-proj]');
      assert.match(await cards.first().getAttribute('aria-label'),/Birch/);
      if(process.env.HQ_PICKER_SCREENSHOTS){
        assert.ok(path.isAbsolute(process.env.HQ_PICKER_SCREENSHOTS));fs.mkdirSync(process.env.HQ_PICKER_SCREENSHOTS,{recursive:true});
        await page.screenshot({path:path.join(process.env.HQ_PICKER_SCREENSHOTS,'projects-'+engine+'-'+width+'-'+theme+'.png')});
      }
      await cards.first().focus();await page.keyboard.press('ArrowDown');assert.equal(await cards.nth(1).evaluate(x=>document.activeElement===x),true);
      await page.keyboard.press('/');await page.locator('#workspace-project-search').fill('Aster');
      await page.waitForFunction(()=>document.querySelectorAll('.ws-projects [data-proj]').length===1);
      await page.reload();await page.locator('#workspace-project-search').waitFor();assert.equal(await page.locator('#workspace-project-search').inputValue(),'Aster');
      assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
      // Card, library Back/Forward, old valid scoped permalink, refresh, and Overview all land in the full workspace.
      await page.locator('[aria-label="Open project Aster"]').focus();await page.keyboard.press('Enter');await workspace(page,'Aster');
      const aRoute=page.url(),aId=new URL(aRoute).searchParams.get('open');
      await page.getByRole('tab',{name:'Summary',exact:true}).focus();await page.keyboard.press('ArrowRight');assert.equal(await page.evaluate(()=>document.activeElement?.id),'pw-tab-tasks');await page.keyboard.press(' ');await workspace(page,'Aster','tasks');assert.equal(await page.evaluate(()=>document.activeElement?.id),'pw-tab-tasks');
      await selectTab(page,'Aster','Journal');await selectTab(page,'Aster','Usage');
      await page.goBack();await workspace(page,'Aster','journal');await page.goForward();await workspace(page,'Aster','usage');
      await page.reload();await workspace(page,'Aster','usage');
      await library(page);await page.goBack();await workspace(page,'Aster','usage');await page.goForward();await page.locator('.ws-projects').waitFor();assertUnscoped(page);
      await page.goto(url+'/');await page.goto(url+'/#overview');await page.locator('.ov-project').first().waitFor();
      await page.locator(`[data-overview-project="${aId.split(':')[1]}"]`).click();await workspace(page,'Aster');
      await selectTab(page,'Aster','Settings');assert.equal(await page.getByRole('button',{name:'Open Appearance',exact:true}).count(),0);if(width<=800)await page.getByRole('button',{name:'Open navigation',exact:true}).click();const globalSettings=page.locator('#nav').getByRole('button',{name:'Settings',exact:true});if(await globalSettings.getAttribute('aria-expanded')==='false')await globalSettings.click();await page.locator('#nav').getByRole('button',{name:'Appearance',exact:true}).click();await page.waitForURL('**/#appearance');assertUnscoped(page);await page.goBack();await workspace(page,'Aster','settings');
      const reads=[];page.on('request',req=>{if(req.url().endsWith('/api/action'))reads.push(req.postDataJSON()?.action)});
      await page.goto(url+'/?open='+aId+'#projects');await page.getByRole('heading',{name:'Project unavailable',exact:true}).waitFor();assert.equal(await page.locator('.pw-body').count(),0);assert.equal(reads.filter(x=>x==='project_history_summary').length,0);
      await page.goto(url+'/?open='+aId+'&project=00000000000000000000000000000000#projects');await page.getByRole('heading',{name:'Project unavailable',exact:true}).waitFor();assert.equal(reads.filter(x=>x==='project_history_summary').length,0);
      await page.goto(url+'/'+permalink);await workspace(page,'Aster');
      // Direct hash transitions also remove stale project query; reload must not jump back.
      await page.evaluate(()=>location.hash='agents');await page.waitForURL('**/#agents');assertUnscoped(page);await page.reload();await page.waitForURL('**/#agents');assert.equal(await page.locator('hq-project-workspace').count(),0);
      await page.goBack();await workspace(page,'Aster');
      await page.getByRole('button',{name:/Open board/}).click();await page.locator('#workspace-task-project').waitFor();assertUnscoped(page);
      assert.equal(await page.locator('#workspace-task-project option:checked').innerText(),'Aster');await page.waitForFunction(()=>document.querySelector('[data-picker-branch]')?.textContent.startsWith('Branch at selection:'));
      await page.goto(url+'/#tasks');await page.locator('#workspace-task-project').waitFor();
      assert.equal(await page.locator('#workspace-task-project option:checked').innerText(),'Aster');assert.deepEqual(errors,[]);
    }finally{
      if(browser)await browser.close();
      if(child&&child.exitCode===null){const exited=new Promise(r=>child.once('exit',r));child.kill();await exited}
      fs.rmSync(dir,{recursive:true,force:true});
    }
  });
}
test('stale project selection is cleared after same-ID replacement and server DB switch',{skip:!pw,timeout:55000},async()=>{
  const dir=fs.mkdtempSync(path.join(os.tmpdir(),'hq-scope-')),cli=path.join(root,'bin','agent-hq');
  let child,browser;
  const port=await reserve(),url='http://127.0.0.1:'+port;
  const post=async payload=>fetch(url+'/api/action',{method:'POST',headers:{'Content-Type':'application/json','X-AgentHQ':'1'},body:JSON.stringify(payload)});
  const stop=async()=>{if(child&&child.exitCode===null){const exited=new Promise(r=>child.once('exit',r));child.kill();await exited;child=null}};
  const start=async db=>{
    const env={...process.env,HOME:dir,AGENTHQ_DB:db,PYTHONDONTWRITEBYTECODE:'1'};
    execFileSync(cli,['sandbox','init','--db',db],{env});child=spawn(cli,['ui','--port',String(port),'--no-open'],{env,stdio:'ignore'});
    for(let i=0;i<100;i++){try{if((await fetch(url+'/api/state')).ok)return}catch{}await sleep(50)}
    throw Error('Fixture did not start');
  };
  try{
    const repo=path.join(dir,'Shared');execFileSync('git',['init','-q',repo]);
    await start(path.join(dir,'a.db'));
    const a=await (await post({action:'project_import',path:repo})).json();
    browser=await pw.chromium.launch({headless:true});const page=await browser.newPage({viewport:{width:390,height:844}});
    await page.goto(url+'/#tasks');await page.locator('#workspace-task-project').selectOption(String(a.id));
    await page.waitForFunction(()=>document.querySelector('[data-picker-branch]')?.textContent.startsWith('Branch at selection:'));
    await post({action:'project_forget',id:a.id,project_token:a.scope_token});
    const b=await (await post({action:'project_import',path:repo})).json();
    assert.equal(a.id,b.id);assert.notEqual(a.scope_token,b.scope_token);
    // Stale visible selection cannot insert a task in the reincarnated project.
    await page.locator('#qa').fill('stale title');await page.getByRole('button',{name:'Add task',exact:true}).click();
    await page.getByText('Previous project is no longer available.',{exact:false}).waitFor();
    assert.equal((await (await fetch(url+'/api/state')).json()).tasks.length,0);
    assert.equal(await page.locator('#workspace-task-project').inputValue(),'');
    await page.locator('#workspace-task-project').selectOption(String(b.id));await page.waitForFunction(()=>document.querySelector('[data-picker-branch]')?.textContent.startsWith('Branch at selection:'));
    await stop();await start(path.join(dir,'b.db'));
    const c=await (await post({action:'project_import',path:repo})).json();
    assert.equal(c.id,b.id);assert.notEqual(c.scope_token,b.scope_token);
    await page.evaluate(()=>load());await page.getByText('Previous project is no longer available.',{exact:false}).waitFor();
    assert.equal(await page.locator('#workspace-task-project').inputValue(),'');
    await page.goto(url+'/?open=project:'+a.id+'&project='+a.scope_token+'#projects');
    await page.getByRole('heading',{name:'Project unavailable',exact:true}).waitFor();
    assert.equal(await page.locator('#drawer.open').count(),0);
  }finally{if(browser)await browser.close();await stop();fs.rmSync(dir,{recursive:true,force:true})}
});
test('historically inconsistent parent and journal never render under a different project',{skip:!pw,timeout:45000},async()=>{
  const dir=fs.mkdtempSync(path.join(os.tmpdir(),'hq-old-links-')),db=path.join(dir,'sandbox.db'),cli=path.join(root,'bin','agent-hq');
  let child,browser;
  try{
    const env={...process.env,HOME:dir,AGENTHQ_DB:db,PYTHONDONTWRITEBYTECODE:'1'};
    execFileSync(cli,['sandbox','init','--db',db],{env});
    execFileSync('python3',['-c',[
      'from agenthq import core',
      'db=core.connect()',
      'p=db.execute("INSERT INTO projects(slug,name) VALUES(?,?)",("a","A")).lastrowid',
      'q=db.execute("INSERT INTO projects(slug,name) VALUES(?,?)",("b","B")).lastrowid',
      'a=core.add_task(db,"A-parent",p)',
      'b=core.add_task(db,"B-child",q)',
      // Bypass current validated operations to model a preexisting inconsistency.
      'db.execute("UPDATE tasks SET parent_id=? WHERE id=?",(a,b))',
      'db.execute("INSERT INTO entries(ts,task_id,project_id,text) VALUES(?,?,?,?)",(core.now(),a,q,"B-foreign-journal"))',
      'db.commit()'].join('\n')],{cwd:root,env});
    const port=await reserve(),url='http://127.0.0.1:'+port;
    child=spawn(cli,['ui','--port',String(port),'--no-open'],{env,stdio:'ignore'});
    for(let i=0;i<100;i++){try{if((await fetch(url+'/api/state')).ok)break}catch{}await sleep(50)}
    browser=await pw.chromium.launch({headless:true});
    const page=await browser.newPage({viewport:{width:390,height:844}});
    await page.goto(url+'/#tasks');await page.locator('.tc').first().waitFor();
    assert.equal(await page.locator('.tc').count(),2);
    await page.locator('[aria-label="Open task A-parent"]').click();
    await page.locator('#drawer.open #ws-field-title').waitFor();
    assert.doesNotMatch(await page.locator('#drawer').innerText(),/B-child|B-foreign-journal/);
    await page.keyboard.press('Escape');
    await page.locator('[aria-label="Open task B-child"]').click();
    await page.locator('#drawer.open #ws-field-title').waitFor();
    assert.doesNotMatch(await page.locator('#drawer .ws-drawer-head').innerText(),/subtask of/);
    await page.keyboard.press('Escape');await page.getByRole('button',{name:'List',exact:true}).click();
    const row=page.locator('tr[data-task="2"] td').first();
    assert.equal(await row.evaluate(x=>x.classList.contains('sub')),false);
    const state=await(await fetch(url+'/api/state')).json(),b=state.projects.find(x=>x.id===2),a=state.projects.find(x=>x.id===1);
    await page.goto(url+'/?open=project:2#projects');await page.getByRole('heading',{name:'Project unavailable',exact:true}).waitFor();
    await page.goto(url+'/?open=project:2&project='+b.scope_token+'#projects');await workspace(page,'B');await selectTab(page,'B','Tasks');
    assert.match(await page.locator('.pw-body').innerText(),/B-child/);assert.doesNotMatch(await page.locator('.pw-body').innerText(),/A-parent|B-foreign-journal/);
    // A task transferred after opening a scoped inspector must not leave the
    // foreign project's full task body visible above the original workspace.
    const post=async payload=>fetch(url+'/api/action',{method:'POST',headers:{'Content-Type':'application/json','X-AgentHQ':'1'},body:JSON.stringify(payload)});
    const added=await post({action:'task_add',title:'B movable task',project_id:b.id,project_token:b.scope_token});assert.ok(added.ok);
    await page.evaluate(()=>load());await workspace(page,'B','tasks');const rowB=page.locator('.pw-record').filter({hasText:'B movable task'});await rowB.getByRole('button',{name:'Open task',exact:true}).click();await page.locator('#drawer.open #ws-field-title').waitFor();
    const movable=(await(await fetch(url+'/api/state')).json()).tasks.find(x=>x.title==='B movable task');assert.ok(movable);
    const moved=await post({action:'board_edit',id:movable.id,revision:movable.revision,project_id:a.id,source_project_token:b.scope_token,target_project_token:a.scope_token,body:'A private scoped fixture note'});assert.ok(moved.ok,await moved.text());
    await page.evaluate(()=>load());await workspace(page,'B','tasks');assert.equal(await page.locator('#drawer.open').count(),0);assert.doesNotMatch(await page.locator('.pw-body').innerText(),/A private scoped fixture note|B movable task/);
    await page.goto(url+'/?open=project:2&project='+a.scope_token+'#projects');await page.getByRole('heading',{name:'Project unavailable',exact:true}).waitFor();assert.equal(await page.locator('.pw-body').count(),0);
  }finally{if(browser)await browser.close();if(child&&child.exitCode===null){const exited=new Promise(r=>child.once('exit',r));child.kill();await exited}fs.rmSync(dir,{recursive:true,force:true})}
});
