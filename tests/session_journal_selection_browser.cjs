/* Independent exact-source scope regression, actual synthetic SQLite and browser. */
const {test}=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),os=require('node:os');
const {spawn,execFileSync}=require('node:child_process');
const root=path.resolve(__dirname,'..'),python=process.env.PYTHON||'python3';
let pw;try{pw=require(process.env.PLAYWRIGHT_MODULE||'playwright')}catch(_){}
for(const engine of ['chromium','webkit']){
 test('explicit all-projects clears previous local scopes; journal rebind is fenced '+engine,{skip:!pw,timeout:45000},async()=>{
  const dir=fs.mkdtempSync(path.join(os.tmpdir(),'hq-gate1-extra-'));
  const env={...process.env,HOME:dir,CODEX_HOME:path.join(dir,'codex'),AGENTHQ_DB:path.join(dir,'synthetic.sqlite'),PYTHONPATH:root,PYTHONDONTWRITEBYTECODE:'1',
             GIT_CONFIG_NOSYSTEM:'1',GIT_CONFIG_GLOBAL:path.join(dir,'gitconfig')};
  let server,browser,context;
  const issues=[];
  try{
   execFileSync(path.join(root,'bin','agent-hq'),['sandbox','init','--db',env.AGENTHQ_DB],{env});
   execFileSync(python,[path.join(root,'tests','workstream_browser','fixture.py')],{cwd:root,env});
   execFileSync(python,['-c',[
    'from agenthq import core,mission','c=core.connect()',
    'a=core.resolve_project(c,"aster")','b=core.resolve_project(c,"birch")',
    'c.execute("INSERT INTO sessions(project_id,provider,started_at,workstream) VALUES(?,?,?,?)",(a["id"],"codex",core.now(),"Aster scoped session"))',
    'c.execute("INSERT INTO sessions(project_id,provider,started_at,workstream) VALUES(?,?,?,?)",(b["id"],"opencode",core.now(),"Birch scoped session"))','c.commit()',
    'core.log(c,"Aster JOURNAL sentinel","result",a["id"])','core.log(c,"Birch JOURNAL sentinel","result",b["id"])',
    'm=mission.create_mission(c,b["id"],"Birch mission sentinel")','mission.add_task(c,m["id"],"Birch task sentinel")','c.close()',
   ].join('\n')],{cwd:root,env});
   server=spawn(python,['-u','-c',"from agenthq.server import Handler,ThreadingHTTPServer; s=ThreadingHTTPServer(('127.0.0.1',0),Handler);print(s.server_port,flush=True);s.serve_forever()"],{cwd:root,env,stdio:['ignore','pipe','ignore']});
   const port=await new Promise((resolve,reject)=>{server.stdout.once('data',d=>resolve(Number(d.toString().trim())));server.once('exit',()=>reject(Error('fixture server ended')));});
   const origin='http://127.0.0.1:'+port,initial=await (await fetch(origin+'/api/state')).json(),a=initial.projects.find(p=>p.name==='Aster'),b=initial.projects.find(p=>p.name==='Birch');
   assert.ok(a&&b);
   browser=await pw[engine].launch({headless:true});context=await browser.newContext({viewport:{width:engine==='chromium'?1440:390,height:900}});
   const page=await context.newPage(),errors=[],requests=[];
   page.setDefaultTimeout(8000);page.on('pageerror',e=>errors.push(String(e)));
   page.on('request',r=>{if(r.url()===origin+'/api/action')try{requests.push(r.postDataJSON())}catch(_){}});
   await page.route('**/*',r=>r.request().url().startsWith(origin+'/')?r.continue():r.abort());
   const global=engine==='chromium'?'#shell-project':'#mobile-project';
   async function choose(trigger,label){
    await page.locator(trigger).click();
    await page.getByRole('dialog').getByText(label,{exact:true}).click();
   }
   async function navigate(route,selector){await page.evaluate(r=>location.hash=r,route);await page.waitForURL('**/#'+route);await page.locator(selector).waitFor({state:'attached'});}
   async function select(id,route){
    await choose(global,id===''?'All projects':String(id)===String(a.id)?a.name:b.name);await page.waitForURL('**/#'+route);
    await page.waitForFunction(v=>document.querySelector('#shell-project-select').value===String(v),id);
   }
   const check=(ok,label)=>{if(!ok)issues.push(label)};
   await page.goto(origin+'/#agents');
   await page.locator('#ledger-project').waitFor({state:'attached'});
   await choose('#ledger-project + button',a.name);
   await page.getByRole('heading',{name:'Aster scoped session',exact:true}).waitFor();
   await select(b.id,'agents');await page.getByRole('heading',{name:'Birch scoped session',exact:true}).waitFor();
   check(!(await page.getByRole('heading',{name:'Aster scoped session',exact:true}).count()),'Agents leaked prior local scope under explicit B');
   await select('','agents');await page.locator('#ledger-project').waitFor({state:'attached'});await page.locator('#ledger-results .ledger-group-head').first().waitFor();
   check(await page.locator('#ledger-project').inputValue()==='','Agents did not clear remembered local scope');
   check((await page.getByRole('heading',{name:'Birch scoped session',exact:true}).count())>0,'Agents All Projects omitted B after local A');

   await navigate('journal','#sys-journal-project');
   await choose('#sys-journal-project + button',a.name);
   await page.getByText('Aster JOURNAL sentinel',{exact:true}).waitFor();
   await select(b.id,'journal');await page.getByText('Birch JOURNAL sentinel',{exact:true}).waitFor();
   check(!(await page.getByText('Aster JOURNAL sentinel',{exact:true}).count()),'Journal leaked A under global B');
   await select('','journal');await page.locator('#sys-journal-project').waitFor({state:'attached'});
   check(await page.locator('#sys-journal-project').inputValue()==='','Journal did not clear remembered local scope');
   check((await page.getByText('Birch JOURNAL sentinel',{exact:true}).count())>0,'Journal All Projects omitted B after local A');

   // A global scope may intentionally differ from a deep-opened workspace.
   // Explicit links to related views must switch to the exact workspace
   // registration, leave the deep route and survive a page reload.
   const deep=tab=>origin+'/?open=project:'+a.id+'&project='+a.scope_token+'&tab='+tab+'#projects';
   const shellLabel=page.locator(global+' .scope-copy strong');
   await select(b.id,'journal');
   await page.goto(deep('journal'));
   await page.getByRole('heading',{name:a.name,exact:true}).waitFor();
   check(await shellLabel.innerText()===b.name,'Merely opening project A changed global B scope');
   let start=requests.length;
   await page.getByRole('button',{name:'Open recent journal view',exact:true}).click();
   await page.waitForURL('**/#journal');
   check(await shellLabel.innerText()===a.name,'Workspace Journal shortcut retained global B');
   check((await page.getByText('Aster JOURNAL sentinel',{exact:true}).count())>0,'Workspace Journal shortcut omitted A');
   check(!(await page.getByText('Birch JOURNAL sentinel',{exact:true}).count()),'Workspace Journal shortcut showed B');
   check(new URL(page.url()).search==='','Workspace Journal shortcut retained deep-route keys');
   const exactContext=()=>requests.slice(start).some(r=>r.action==='project_context'&&r.id===a.id&&r.project_token===a.scope_token);
   await page.waitForFunction(id=>document.querySelector('#shell-project-select')?.value===String(id),a.id);
   check(exactContext(),'Workspace Journal did not request exact A registration context');
   await page.reload();await page.getByRole('heading',{name:'Journal',exact:true}).waitFor();
   check(await shellLabel.innerText()===a.name,'Workspace Journal shortcut scope not persisted');
   check(!(await page.getByText('Birch JOURNAL sentinel',{exact:true}).count()),'Journal reload silently restored B');


   // Neighboring workspace mission handoff must likewise not silently
   // choose a mission belonging to the former global project.
   await select(b.id,'journal');
   await page.goto(deep('runs'));
   start=requests.length;
   await page.getByRole('button',{name:'Open mission',exact:true}).first().click();
   await page.waitForURL('**/#missions');
   check(await shellLabel.innerText()===a.name,'Workspace mission shortcut retained global B');
   check((await page.getByText('Synthetic release',{exact:true}).count())>0,'Workspace mission shortcut omitted A');
   check(!(await page.getByText('Birch mission sentinel',{exact:true}).count()),'Workspace mission shortcut showed B');
   check(new URL(page.url()).search==='','Workspace mission shortcut retained deep-route keys');
   await page.waitForFunction(id=>document.querySelector('#shell-project-select')?.value===String(id),a.id);
   check(exactContext(),'Workspace mission did not request exact A registration context');
   await page.reload();await page.getByRole('heading',{name:'Mission control',exact:true}).waitFor();
   check(await shellLabel.innerText()===a.name,'Workspace mission shortcut scope not persisted');
   check(!(await page.getByText('Birch mission sentinel',{exact:true}).count()),'Mission reload silently restored B');


   await select('','missions');
   await navigate('journal','#sys-journal-project');
   // Actual same integer ID with changed registration token in the synthetic SQLite.
   await choose('#sys-journal-project + button',a.name);
   execFileSync(python,['-c',[
     'from agenthq import core','c=core.connect()','p=core.resolve_project(c,"aster")',
     'c.execute("UPDATE projects SET scope_token=? WHERE id=?",("f"*32,p["id"]))','c.commit()',
     'core.log(c,"NEW REGISTRATION sentinel","result",p["id"])','c.close()'
   ].join('\n')],{cwd:root,env});
   await page.evaluate(()=>load());
   check(!(await page.getByText('NEW REGISTRATION sentinel',{exact:true}).count()),'Journal showed a replacement registration under stale local ID');
   check((await page.getByText('Project selection expired',{exact:true}).count())>0,'Journal local re-registration did not fail closed');

   // A bookmark bound to a deleted/rebound registration offers no shortcut,
   // and does not change the explicitly selected global project.
   await select(b.id,'journal');
   start=requests.length;
   await page.goto(deep('journal'));
   await page.getByRole('heading',{name:'Project unavailable',exact:true}).waitFor();
   check(await shellLabel.innerText()===b.name,'Expired workspace bookmark changed global scope');
   check(!(await page.getByRole('button',{name:'Open recent journal view',exact:true}).count()),'Expired workspace bookmark exposed a journal handoff');
   check(!requests.slice(start).some(r=>r.action==='project_context'),'Expired workspace requested replacement context');


   assert.deepEqual(errors,[]);
   assert.deepEqual(issues,[]);
  }finally{
   if(context)await context.close();if(browser)await browser.close();
   if(server&&!server.killed){server.kill('SIGTERM');await new Promise(r=>{if(server.exitCode!==null||server.signalCode!==null)r();else server.once('exit',r);});}
   fs.rmSync(dir,{recursive:true,force:true});
  }
 });
}
