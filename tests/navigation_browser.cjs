/* Real loopback dashboard fixture. No production state or external requests. */
const assert=require('node:assert/strict'),path=require('node:path'),fs=require('node:fs'),readline=require('node:readline'),{spawn}=require('node:child_process');
const {chromium,webkit}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const GROUPS=['Workspace','Verification','Engineering'];
const SETTINGS=['Appearance','Access','Capabilities','Skills','Rules library','MCP'];
const ROUTES=['Overview','Missions','Projects','Portfolio','Tasks','Agents','Workstream','Review & Docs','Journal','Crash Lab','Security Gate','Visual Proof','Runtime','Capabilities','Skills','Rules library','MCP','Access','Appearance','Extensions','Artifacts','Proof exchange','Evaluation Lab','Routing & releases','Integration receipts','Workflow builder','Clients'];
const hash=v=>v.toLowerCase().replace(/ +/g,'-');
const navGroup=(page,g)=>page.locator('#nav').getByRole('button',{name:g,exact:true});
const rect=page=>page.evaluate(()=>Object.fromEntries(['.sidebar-top','#shell-project','#limit-tile','.side-links a','#settings','#theme'].map(s=>{
 const r=document.querySelector(s).getBoundingClientRect();return [s,[r.x,r.y,r.width,r.height]];
})));
const wait=ms=>new Promise(r=>setTimeout(r,ms));
async function fixtureReady(child){
 const rl=readline.createInterface({input:child.stdout});
 try {const item=await Promise.race([rl[Symbol.asyncIterator]().next(),new Promise((_,reject)=>child.once('exit',()=>reject(Error('fixture exited'))))]);return JSON.parse(item.value)}
 finally{rl.close()}
}
async function opened(p,mobile){
 if(mobile){await p.getByRole('button',{name:'Open navigation',exact:true}).click();await p.waitForFunction(()=>document.querySelector('#sidebar').dataset.open==='true')}
}
async function active(p,v){
 await p.waitForFunction(name=>document.querySelector(':is(#nav,.settings-tabs) [aria-current="page"]')?.dataset.view===name,v);
}
async function verifyGuide(p,group,expanded){
 const section=p.locator('#nav [data-nav-group="'+group+'"]');
 const items=section.locator('.nav-items');
 const observed=await section.evaluate(s=>{
  const items=s.querySelector('.nav-items'),guide=getComputedStyle(items,'::before'),r=items.getBoundingClientRect();
  const head=s.querySelector('.nav-toggle>svg').getBoundingClientRect(),rows=[...items.querySelectorAll('.nav-row')].map(e=>{const b=e.getBoundingClientRect(),text=e.querySelector('.nav-name').getBoundingClientRect();return {left:b.left,right:b.right,textLeft:text.left,svg:e.querySelectorAll('svg').length}});
  const x=r.left+parseFloat(guide.left);
  return {hidden:items.hidden,content:guide.content,position:guide.position,width:guide.width,background:guide.backgroundColor,pointer:guide.pointerEvents,aligned:Math.abs(x+0.5-(head.left+head.width/2))<1,contained:parseFloat(guide.top)===0&&parseFloat(guide.bottom)>=3,rows,clear:rows.every(e=>e.left>x+1&&e.textLeft>e.left&&e.right<=r.right+1),height:r.height};
 });
 assert.equal(observed.hidden,!expanded);
 assert.ok(observed.rows.length>=5&&observed.rows.every(r=>r.svg===0),'child routes must be text-only');
 if(expanded){assert.equal(observed.content,'""');assert.equal(observed.width,'1px');assert.equal(observed.position,'absolute');assert.equal(observed.pointer,'none');assert.ok(observed.aligned&&observed.contained&&observed.clear&&observed.height>0,JSON.stringify(observed));assert.notEqual(observed.background,'rgba(0, 0, 0, 0)');}
 else {assert.equal(observed.content,'none');assert.equal(observed.height,0);assert.equal(await items.isVisible(),false);}
}
async function verifyCell(browser,origin,width,height,theme,engine,out){
 const mobile=width<=800,ctx=await browser.newContext({viewport:{width,height},colorScheme:theme,reducedMotion:'reduce',hasTouch:mobile});
 const p=await ctx.newPage(),errors=[],outside=[],writes=[];
 p.on('pageerror',err=>errors.push(String(err)));
 await ctx.route('**/*',r=>{const req=r.request();if(new URL(req.url()).origin!==origin){outside.push(req.url());return r.abort()}if(req.method()!=='GET')writes.push(req.method()+' '+new URL(req.url()).pathname);return r.continue()});
 try{
  await p.goto(origin+'/#overview');await active(p,'Overview');await opened(p,mobile);
  assert.deepEqual((await p.locator('#nav [data-view]').evaluateAll(els=>els.map(e=>e.dataset.view))).sort(),ROUTES.filter(v=>!SETTINGS.includes(v)).sort());
  for(const g of GROUPS){assert.equal(await navGroup(p,g).getAttribute('aria-expanded'),'false');await verifyGuide(p,g,false)}
  assert.equal(await p.locator('#nav .nav-pinned .nav-row>svg').count(),4);
  assert.equal(await p.locator('#nav [data-view="Appearance"]').isVisible(),false);
  if(out)await p.screenshot({path:path.join(out,`${engine}-${width}x${height}-${theme}-compact.png`)});
  const gaps=()=>p.evaluate(()=>{
    const rows=[...document.querySelectorAll('#nav .nav-pinned .nav-row,#nav .nav-toggle')].map(e=>e.getBoundingClientRect());
    return rows.slice(1).map((r,i)=>r.top-rows[i].bottom);
  });
  await navGroup(p,'Workspace').hover();
  assert.deepEqual(await gaps(),[2,2,2,2,2,2]);
  assert.deepEqual(await p.locator('#limit-tile .limit-line span:first-of-type').allTextContents(),['Codex','Claude']);
  assert.equal(await p.locator('#limit-tile svg').count(),2);
  assert.equal(await p.locator('#nav [data-view="Missions"]').count(),1);
  const settings=p.locator('#settings');
  assert.equal(await settings.getAttribute('aria-expanded'),null);
  await settings.press('Enter');await active(p,'Appearance');
  assert.deepEqual(await p.locator('.settings-tabs button').allTextContents(),SETTINGS);
  await p.locator('.settings-tabs [data-view="Skills"]').click();await active(p,'Skills');
  await p.goto(origin+'/#overview');await active(p,'Overview');await opened(p,mobile);
  const engineering=navGroup(p,'Engineering');await engineering.click();
  assert.equal(await engineering.getAttribute('aria-expanded'),'true');
  if(mobile)await p.getByRole('button',{name:'Close navigation',exact:true}).click();
  await p.reload();await active(p,'Overview');await opened(p,mobile);
  assert.equal(await navGroup(p,'Engineering').getAttribute('aria-expanded'),'true','persisted per-browser group state');
  await p.locator('#nav').getByRole('button',{name:'Runtime',exact:true}).click();
  await active(p,'Runtime');
  assert.equal(new URL(p.url()).hash,'#runtime');
  // Direct deep-link + history and active disclosure.
  await p.goto(origin+'/#appearance');await active(p,'Appearance');await opened(p,mobile);
  assert.ok(await settings.evaluate(e=>e.classList.contains('on')));
  assert.equal(await p.locator('.settings-tabs [data-view="Appearance"]').getAttribute('aria-current'),'page');
  for(const g of GROUPS){const b=navGroup(p,g);if(await b.getAttribute('aria-expanded')==='false')await b.click();await verifyGuide(p,g,true)}
  if(out){await navGroup(p,'Workspace').scrollIntoViewIfNeeded();await p.screenshot({path:path.join(out,`${engine}-${width}x${height}-${theme}-tree.png`)});}
  await p.locator('#nav').evaluate(e=>e.scrollTop=0);
  const before=await rect(p),nav=await p.locator('#nav').boundingBox();
  assert.ok(nav.height>30,'middle navigation has usable height');
  const metrics=await p.locator('#nav').evaluate(e=>({full:e.scrollHeight,visible:e.clientHeight,overflow:getComputedStyle(e).overflowY,scrollbar:getComputedStyle(e).scrollbarWidth}));
  assert.ok(metrics.full>metrics.visible,'expanded nav actually scrolls');
  assert.equal(metrics.overflow,'auto');assert.equal(metrics.scrollbar,'none');
  const fade=()=>p.locator('#nav').evaluate(e=>parseFloat(e.style.getPropertyValue('--nav-fade'))||0);
  await p.waitForFunction(()=>parseFloat(document.querySelector('#nav').style.getPropertyValue('--nav-fade'))>0);
  assert.ok(await fade()<=40);
  const first=await p.locator('#nav [data-view="Overview"]').boundingBox();
  await p.mouse.move(nav.x+nav.width/2,nav.y+nav.height/2);await p.mouse.wheel(0,650);
  await p.waitForFunction(()=>document.querySelector('#nav').scrollTop>0);
  await wait(175);
  const after=await rect(p);
  for(const k of Object.keys(before))for(let i=0;i<4;i++)assert.ok(Math.abs(before[k][i]-after[k][i])<1,`${k} shifted under scroll ${before[k]} / ${after[k]}`);
  assert.ok((await p.locator('#nav [data-view="Overview"]').boundingBox()).y<first.y);
  assert.equal(await p.locator('#sidebar').evaluate(e=>e.scrollTop),0);
  await p.locator('#nav').evaluate(e=>e.scrollTop=e.scrollHeight);
  await p.waitForFunction(()=>!document.querySelector('#nav').style.getPropertyValue('--nav-fade'));
  assert.equal(await fade(),0);
  // Keyboard focus can bring hidden-offscreen (but expanded) items into view.
  await p.locator('#nav [data-view="Workflow builder"]').focus();await wait(80);
  assert.ok(await p.locator('#nav [data-view="Workflow builder"]').evaluate(e=>{const r=e.getBoundingClientRect(),n=document.querySelector('#nav').getBoundingClientRect();return r.top>=n.top-2&&r.bottom<=n.bottom+2}));
  const g=settings;await g.scrollIntoViewIfNeeded();
  const geometry=async()=>g.evaluate(e=>{const s=getComputedStyle(e),r=e.getBoundingClientRect();return [r.width,r.height,s.paddingLeft,s.paddingRight,s.paddingTop,s.paddingBottom]});
  const geom=await geometry();assert.ok(geom[1]>=(mobile?44:32)&&parseFloat(geom[2])>=8&&parseFloat(geom[3])>=8);
  await g.hover();assert.deepEqual(await geometry(),geom);
  if(out)await p.screenshot({path:path.join(out,`${engine}-${width}x${height}-${theme}-scrolled.png`)});
  if(mobile){await p.keyboard.press('Escape');assert.equal(await p.locator('#sidebar').getAttribute('aria-hidden'),'true');assert.equal(await p.locator('#menu').evaluate(e=>e===document.activeElement),true)}
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
  if(!mobile){
    await p.click('#rail-toggle');
    assert.equal((await p.locator('#sidebar').boundingBox()).width,56);
    await p.reload();await active(p,'Appearance');
    assert.equal(await p.locator('#rail-toggle').getAttribute('aria-expanded'),'false');
    await settings.click();
    assert.equal(await p.locator('#rail-toggle').getAttribute('aria-expanded'),'false');
    assert.ok(await p.locator('.settings-tabs [data-view="Appearance"]').isVisible());
  }
  if(mobile){await opened(p,true);await p.click('.jump-trigger')}
  else await p.keyboard.press('Control+k');
  await p.fill('.jump input','Tasks');
  await p.keyboard.press('Enter');
  await active(p,'Tasks');
  await p.click('.density');
  await p.reload();
  await p.waitForSelector('.ws-tasks.compact');
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
  await p.keyboard.press('Control+k');
  await p.fill('.jump input','no such view or record');
  assert.equal(await p.locator('#jump-list [role=option]').count(),0);
  await p.keyboard.press('Escape');
  assert.equal(await p.locator('.jump').isVisible(),false);
  assert.deepEqual(errors,[]);assert.deepEqual(outside,[]);assert.deepEqual(writes,[]);
  console.log(engine,width,height,theme,'group keyboard/reload/deep link, scroll fixed header/footer/hover passed');
 }finally{await ctx.close()}
}
(async()=>{
 const fixture=spawn(process.env.PYTHON||'python3',[path.join(__dirname,'design_review_fixture.py')],{cwd:path.join(__dirname,'..'),env:{...process.env,PYTHONDONTWRITEBYTECODE:'1'},stdio:['pipe','pipe','inherit']});
 const out=process.env.NAV_SCREENSHOTS;if(out)fs.mkdirSync(out,{recursive:true});
 try{
  const f=await fixtureReady(fixture),origin=new URL(f.url).origin;
  for(const [engine,api] of [['chromium',chromium],['webkit',webkit]]){
   const browser=await api.launch({headless:true});
   try{
    for(const [w,h] of [[1440,700],[1024,480],[390,640],[320,568]])for(const theme of ['dark','light'])await verifyCell(browser,origin,w,h,theme,engine,out);
    if(engine==='chromium'){
     const p=await browser.newPage({viewport:{width:1440,height:850}}),errors=[];p.on('pageerror',e=>errors.push(String(e)));
     await p.route('**/*',r=>new URL(r.request().url()).origin===origin?r.continue():r.abort());
     await p.goto(origin+'/#overview');
     for(const v of ROUTES){await p.evaluate(h=>location.hash=h,hash(v));await active(p,v);const item=p.locator(':is(#nav,.settings-tabs) [aria-current="page"]');assert.equal(await item.getAttribute('data-view'),v);assert.equal(await item.isVisible(),true)}
     assert.deepEqual(errors,[]);await p.close();console.log('all 27 legacy direct routes retained');
    }
   }finally{await browser.close()}
  }
 }finally{fixture.stdin.end('\n')}
})().catch(e=>{console.error(e);process.exitCode=1});
