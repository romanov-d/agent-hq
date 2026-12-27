const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),os=require('node:os');
const {spawn,execFileSync}=require('node:child_process');
const net=require('node:net');
const pw=require(process.env.PLAYWRIGHT_MODULE);
const root=path.resolve(__dirname,'..');
const reserve=()=>new Promise(resolve=>{const s=net.createServer();s.listen(0,'127.0.0.1',()=>{const p=s.address().port;s.close(()=>resolve(p))})});
const sleep=n=>new Promise(r=>setTimeout(r,n));
for(const [engine,width] of [['chromium',390],['webkit',1440]]){
 test('actual dynamic select routes and modal refresh '+engine,{timeout:45000},async()=>{
  const dir=fs.mkdtempSync(path.join(os.tmpdir(),'hq-cross-picker-')),db=path.join(dir,'sandbox.db'),cli=path.join(root,'bin','agent-hq');
  let child,browser;
  try{
   const env={...process.env,HOME:dir,AGENTHQ_DB:db,PYTHONDONTWRITEBYTECODE:'1'};
   execFileSync(cli,['sandbox','init','--db',db],{env});
   const names=['Aster','Birch'];names.forEach(n=>execFileSync('git',['init','-q',path.join(dir,n)]));
   const fixture=['from agenthq import core,mission','import sys','c=core.connect()',
    'a=core.register(c,sys.argv[1])','b=core.register(c,sys.argv[2])',
    'm=mission.create_mission(c,a["id"],"Aster mission")','mission.add_task(c,m["id"],"Aster task")',
    'm=mission.create_mission(c,b["id"],"Birch mission")','mission.add_task(c,m["id"],"Birch task")',
    'c.execute("INSERT INTO sessions(project_id,provider,started_at) VALUES(?,?,?)",(a["id"],"codex",core.now()))',
    'c.execute("INSERT INTO sessions(project_id,provider,started_at) VALUES(?,?,?)",(b["id"],"other-fixture",core.now()))','c.commit()'].join('\n');
   execFileSync('python3',['-c',fixture,...names.map(n=>path.join(dir,n))],{cwd:root,env});
   const port=await reserve(),url='http://127.0.0.1:'+port;
   child=spawn(cli,['ui','--port',String(port),'--no-open'],{env,stdio:'ignore'});
   for(let i=0;i<100;i++){try{if((await fetch(url+'/api/state')).ok)break}catch{}await sleep(50)}
   browser=await pw[engine].launch({headless:true});const page=await browser.newPage({viewport:{width,height:844},colorScheme:'dark'});page.setDefaultTimeout(7500);
   const errors=[];page.on('pageerror',e=>errors.push(String(e)));
   await page.goto(url+'/#agents');await page.locator('#ledger-provider + .hq-picker-trigger').click();
   let dlg=page.getByRole('dialog',{name:'Provider',exact:true});await dlg.waitFor();console.log('provider dialog title:',engine,await dlg.locator('h3').innerText());
   await page.evaluate(()=>refreshLedger());
   await dlg.getByRole('option',{name:'other-fixture',exact:true}).click();
   assert.equal(await page.locator('#ledger-provider').inputValue(),'other-fixture');
   await page.waitForFunction(()=>document.querySelector('.ledger-summary strong')?.textContent==='1');
   await page.goto(url+'/#workstream');await page.locator('#hqws-project + .hq-picker-trigger').click();
   dlg=page.getByRole('dialog',{name:'Project scope',exact:true});await dlg.waitFor();await dlg.getByRole('option',{name:/Birch/}).click();
   const selected=await page.locator('#hqws-project').inputValue();assert.notEqual(selected,'');
   await page.goto(url+'/#skills');const native=page.locator('select[data-r-project]').first();
   await native.locator('xpath=following-sibling::button').click();dlg=page.getByRole('dialog',{name:'Project',exact:true});await dlg.waitFor();await dlg.getByRole('option',{name:/Aster/}).click();
   assert.notEqual(await native.inputValue(),'');
   await page.goto(url+'/#missions');const mission=page.locator('#mission-switch + .hq-picker-trigger');
   await mission.click();dlg=page.getByRole('dialog',{name:'Select mission',exact:true});await dlg.waitFor();
   assert.equal(await page.evaluate(()=>HQPicker.isOpen()),true);
   assert.equal(await page.evaluate(()=>document.activeElement.getAttribute('role')),'listbox');
   // The real Missions periodic refresh runs every five seconds.
   await page.waitForTimeout(6200);
   const stillOpen=await page.evaluate(()=>HQPicker.isOpen());
   console.log('mission picker after scheduled refresh:',engine,stillOpen);
   assert.equal(stillOpen,true,'mission picker closed while operator was still choosing');
   await dlg.getByRole('option',{name:'Aster mission',exact:true}).click();
   await page.getByText('Aster task',{exact:true}).first().waitFor();
   assert.equal(await page.evaluate(()=>HQPicker.isOpen()),false);
   // After the close, ordinary periodic refresh must still observe newly saved real task data.
   execFileSync('python3',['-c','from agenthq import core,mission;c=core.connect();m=c.execute("SELECT id FROM missions WHERE title=?",( "Aster mission",)).fetchone();mission.add_task(c,m[0],"Arrived after picker closed")'],{cwd:root,env});
   await page.evaluate(()=>document.activeElement?.blur());
   await page.getByText('Arrived after picker closed',{exact:true}).first().waitFor({timeout:8000});
   assert.deepEqual(errors,[]);
  }finally{if(browser)await browser.close();if(child&&child.exitCode===null){const exited=new Promise(r=>child.once('exit',r));child.kill();await exited}fs.rmSync(dir,{recursive:true,force:true})}
 });
}
