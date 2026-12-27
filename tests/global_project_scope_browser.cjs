/* Real local browser/SQLite scope-selector regression; synthetic projects only. */
const {test}=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),os=require('node:os');
const {spawn,execFileSync}=require('node:child_process');
const root=path.resolve(__dirname,'..'),python=process.env.PYTHON||'python3';
let pw;try{pw=require(process.env.PLAYWRIGHT_MODULE||'playwright')}catch(_){}
const sleep=n=>new Promise(r=>setTimeout(r,n));

for(const [engine,width] of [['chromium',1440],['webkit',390]]){
  test('global project scope keeps current route, clears memoized scope and fences dirty editor '+engine,{skip:!pw,timeout:60000},async()=>{
    const dir=fs.mkdtempSync(path.join(os.tmpdir(),'hq-global-scope-'));
    const env={...process.env,HOME:dir,CODEX_HOME:path.join(dir,'codex'),PYTHONPATH:root,PYTHONDONTWRITEBYTECODE:'1',
      AGENTHQ_DB:path.join(dir,'synthetic.sqlite'),GIT_CONFIG_NOSYSTEM:'1',GIT_CONFIG_GLOBAL:path.join(dir,'gitconfig')};
    let server,browser,context;
    try{
      execFileSync(path.join(root,'bin','agent-hq'),['sandbox','init','--db',env.AGENTHQ_DB],{env});
      execFileSync(python,[path.join(root,'tests','workstream_browser','fixture.py')],{cwd:root,env});
      server=spawn(python,['-u','-c',"from agenthq.server import Handler,ThreadingHTTPServer; s=ThreadingHTTPServer(('127.0.0.1',0),Handler);print(s.server_port,flush=True);s.serve_forever()"],{cwd:root,env,stdio:['ignore','pipe','ignore']});
      const port=await new Promise((resolve,reject)=>{server.stdout.once('data',d=>resolve(Number(d.toString().trim())));server.once('exit',()=>reject(Error('local fixture server ended')));});
      const origin='http://127.0.0.1:'+port;
      const state=await (await fetch(origin+'/api/state')).json(),a=state.projects.find(p=>p.name==='Aster'),b=state.projects.find(p=>p.name==='Birch');
      assert.ok(a&&b&&a.scope_token!==b.scope_token);
      browser=await pw[engine].launch({headless:true});
      context=await browser.newContext({viewport:{width,height:900}});
      const page=await context.newPage(),requests=[],errors=[],external=[];
      page.setDefaultTimeout(8000);
      page.on('pageerror',e=>errors.push(String(e)));
      page.on('request',r=>{if(r.url()===origin+'/api/action'){try{requests.push(r.postDataJSON())}catch(_){}}});
      await page.route('**/*',route=>{if(new URL(route.request().url()).origin!==origin){external.push('blocked');return route.abort()}return route.continue()});
      const global=page.locator(width===390?'#mobile-project-select':'#shell-project-select');
      const label=page.locator(width===390?'#mobile-project .scope-copy small':'#shell-project .scope-copy small');
      async function view(route,selector){
        await page.evaluate(r=>location.hash=r,route);await page.waitForURL('**/#'+route);await page.locator(selector).waitFor({state:'attached'});
      }
      async function selection(id,route,selector,want){
        await global.selectOption({value:id===''?'':String(id)},{force:true});
        await page.waitForURL('**/#'+route);
        await page.waitForFunction(({selector,want})=>document.querySelector(selector)?.value===String(want),{selector,want});
      }
      async function receipt(action,project,after){
        await page.waitForFunction(()=>true);
        for(let i=0;i<80;i++){
          const matches=requests.slice(after).filter(x=>x.action===action);
          if(matches.some(x=>x.project_id===project.id&&x.project_token===project.scope_token)){
            assert.ok(matches.every(x=>x.project_id===project.id&&x.project_token===project.scope_token),action+' crossed project scope');
            return;
          }
          await sleep(35);
        }
        assert.fail('No exact scoped request for '+action);
      }
      await page.goto(origin+'/#projects');
      await global.waitFor({state:'attached'});
      await page.waitForFunction(()=>!!document.querySelector('#shell-project-select option[value]:not([value=""])'));
      // Preserve the legacy Projects→Tasks shortcut.
      await selection(a.id,'tasks','#workspace-task-project',a.id);
      assert.match(await label.innerText(),/Task board/);
      // Explicit project selection keeps the scoped view; global clear does
      // not resurrect a locally remembered project selected earlier.
      for(const [route,selector,action,tokenValue] of [
        ['workstream','#hqws-project','workspace_context_list',false],
        ['runtime','#runtime-project','p2_inspect',false],
        ['review-&-docs','#collab-project','collab_queue',true],
        ['mcp','[data-r-project]','registry_inspect',false],
      ]){
        await view(route,selector);
        let start=requests.length;
        await selection(b.id,route,selector,tokenValue?b.scope_token:b.id);
        await receipt(action,b,start);
        assert.match(await label.innerText(),/Project scope/);
        assert.equal(await page.locator(selector).isDisabled(),true);
        start=requests.length;
        await selection('',route,selector,'');
        // Clear, then explicitly choose via that page's local selector.
        assert.equal(await page.locator(selector).isDisabled(),false);
        await page.locator(selector).selectOption({value:tokenValue?a.scope_token:String(a.id)},{force:true});
        await receipt(action,a,start);
        start=requests.length;
        await selection(b.id,route,selector,tokenValue?b.scope_token:b.id);
        await receipt(action,b,start);
        if(route!=='mcp'){
          // Registry generation is independently owned and integrated by
          // the Skills/MCP workstream; this branch verifies actual scoped
          // registry requests without duplicating those changes.
          start=requests.length;
          await selection('',route,selector,'');
          await sleep(160);
          assert.equal(requests.slice(start).filter(x=>x.action===action).length,0);
        }
      }
      // Nonproject aggregate route remains aggregate, not a task board redirect.
      await view('portfolio','#app');await global.selectOption({value:String(a.id)},{force:true});
      assert.equal(new URL(page.url()).hash,'#portfolio');
      // Actual workflow template edit, dismissed switch retains the draft and selector.
      await view('workflow-builder','#wb-project');await page.locator('#wb-label').waitFor({state:'attached'});
      await page.locator('#wb-label').fill('Synthetic unsaved scope edit');
      await page.waitForFunction(()=>document.querySelector('hq-workflow-builder')?.draftDirty===true);
      page.once('dialog',dialog=>dialog.dismiss());
      await global.selectOption({value:String(b.id)},{force:true});
      await page.waitForFunction(({id})=>document.querySelector('#shell-project-select')?.value===String(id),{id:a.id});
      assert.equal(new URL(page.url()).hash,'#workflow-builder');
      assert.equal(await page.locator('#wb-project').inputValue(),String(a.id));
      assert.equal(await page.locator('#wb-label').inputValue(),'Synthetic unsaved scope edit');
      // Save-in-flight must not allow switching/losing the selected draft.
      await page.evaluate(()=>document.querySelector('hq-workflow-builder').saving=true);
      await global.selectOption({value:String(b.id)},{force:true});
      await page.waitForFunction(({id})=>document.querySelector('#shell-project-select')?.value===String(id),{id:a.id});
      assert.equal(await page.locator('#wb-label').inputValue(),'Synthetic unsaved scope edit');
      await page.evaluate(()=>document.querySelector('hq-workflow-builder').saving=false);
      page.once('dialog',dialog=>dialog.accept());
      await selection(b.id,'workflow-builder','#wb-project',b.id);
      await page.locator('#wb-label').waitFor({state:'attached'});
      assert.notEqual(await page.locator('#wb-label').inputValue(),'Synthetic unsaved scope edit');
      assert.equal(await page.evaluate(()=>document.querySelector('hq-workflow-builder').draftDirty),false);
      assert.deepEqual(errors,[]);assert.deepEqual(external,[]);
    }finally{
      if(context)await context.close();if(browser)await browser.close();
      // Only the synthetic server owned by this test is terminated.
      if(server&&!server.killed){server.kill('SIGTERM');await new Promise(r=>{if(server.exitCode!==null||server.signalCode!==null)r();else server.once('exit',r);});}
      fs.rmSync(dir,{recursive:true,force:true});
    }
  });
}
