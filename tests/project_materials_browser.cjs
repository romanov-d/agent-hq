/* Exact Git file list/preview and persistent project knowledge pins in actual UI. */
const assert=require('node:assert/strict'),path=require('node:path'),cp=require('node:child_process'),readline=require('node:readline');
const pw=require(process.env.PLAYWRIGHT_MODULE||'playwright');
async function one(engine,width){
 const fixture=cp.spawn(process.env.PYTHON||'python3',[path.join(__dirname,'project_materials_browser_fixture.py')],{stdio:['ignore','pipe','inherit'],env:{...process.env,PYTHONDONTWRITEBYTECODE:'1'}});let browser;
 try{
  const f=await new Promise((resolve,reject)=>{const rl=readline.createInterface({input:fixture.stdout});rl.once('line',s=>{rl.close();try{resolve(JSON.parse(s))}catch(e){reject(e)}});fixture.once('exit',code=>reject(Error('Fixture exited '+code)))});
  browser=await pw[engine].launch({headless:true});const context=await browser.newContext({viewport:{width,height:900}});
  const requests=[],outside=[],errors=[];await context.route('**/*',r=>{const q=r.request();if(new URL(q.url()).origin!==f.origin){outside.push(q.url());return r.abort()}if(q.method()==='POST')requests.push(q.postDataJSON());return r.continue()});
  const p=await context.newPage();p.setDefaultTimeout(12000);p.on('pageerror',e=>errors.push(String(e)));
  await p.goto(f.origin+'/#projects');await p.getByRole('button',{name:'Open project Materials fixture',exact:true}).click({position:{x:125,y:15}});
  await p.getByRole('tab',{name:'Materials',exact:true}).click();
  const view=p.locator('hq-project-materials');await view.getByRole('heading',{name:'Tracked files',exact:true}).waitFor();
  assert.match(await view.innerText(),new RegExp(f.head));assert.equal(await view.getByRole('button',{name:'Preview .env.example',exact:true}).count(),0);
  await view.getByRole('button',{name:'Preview README.md',exact:true}).click();await view.getByText('Visible committed text.',{exact:true}).waitFor();
  await view.getByRole('button',{name:'Pin exact reference',exact:true}).click();await view.getByText('Exact reference pinned.',{exact:true}).waitFor();
  await view.locator('.pm-ref-list').getByText('README.md',{exact:true}).waitFor();assert.equal(await view.getByRole('button',{name:'Pinned',exact:true}).isDisabled(),true);
  await p.reload();await view.locator('.pm-ref-list').getByText('README.md',{exact:true}).waitFor();
  await view.locator('.pm-ref-list').getByRole('button',{name:'Preview',exact:true}).click();await view.getByText('Visible committed text.',{exact:true}).waitFor();
  if(engine==='chromium'&&width===1440&&process.env.MATERIALS_SCREENSHOT)await view.screenshot({path:process.env.MATERIALS_SCREENSHOT,animations:'disabled'});
  await view.getByRole('button',{name:'Preview photo.png',exact:true}).click();await view.getByText('PNG',{exact:true}).waitFor();
  assert.equal(await view.getByRole('button',{name:'Pin exact reference',exact:true}).count(),0);
  await view.getByRole('button',{name:'Preview src/demo.py',exact:true}).click();await view.getByText("print('not executed')",{exact:false}).waitFor();
  await view.getByRole('searchbox',{name:'Search tracked files'}).fill('photo');assert.equal(await view.getByRole('button',{name:'Preview README.md',exact:true}).count(),0);
  p.on('dialog',dialog=>dialog.accept());
  const png=await p.evaluate(()=>document.createElement('canvas').toDataURL().split(',')[1]);
  await view.locator('input[type=file]').setInputFiles({name:'sample.png',mimeType:'image/png',buffer:Buffer.from(png,'base64')});
  await view.getByText('Image saved locally.').waitFor();
  await p.reload();await view.getByRole('button',{name:'View',exact:true}).click();
  await view.locator('img[alt^="Local project"]').evaluate(img=>img.decode());
  await view.getByRole('button',{name:'Remove',exact:true}).click();
  await view.getByText('Image removed.').waitFor();
  assert.equal(await view.locator('img[alt^="Local project"]').count(),0);
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  const pins=requests.filter(x=>x.action==='project_materials_pin');assert.equal(pins.length,1);assert.equal(pins[0].commit,f.head);assert.equal(pins[0].confirm,true);assert.match(pins[0].reviewed_sha256,/^[a-f0-9]{64}$/);
  assert.deepEqual(outside,[]);assert.deepEqual(errors,[]);await context.close();console.log('PASS',engine,width,'exact material list/text/image metadata/pin/reload; local image add/view/remove');
 }finally{if(browser)await browser.close();fixture.kill('SIGTERM')}
}
(async()=>{for(const e of ['chromium','webkit'])for(const w of [390,1440])await one(e,w)})().catch(e=>{console.error(e);process.exitCode=1});
