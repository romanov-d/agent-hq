/* Full installed dashboard, real disposable SQLite/API, no external accounts. */
const assert=require('node:assert/strict'),path=require('node:path'),cp=require('node:child_process'),readline=require('node:readline'),fs=require('node:fs');
const pw=require(process.env.PLAYWRIGHT_MODULE||'playwright');
async function fixture(mode){
 const child=cp.spawn('python3',[path.join(__dirname,'overview_browser_fixture.py'),mode],{stdio:['pipe','pipe','inherit'],env:process.env});
 const exit=new Promise((resolve,reject)=>{child.on('error',reject);child.on('exit',resolve)});
 const lines=readline.createInterface({input:child.stdout});
 const url=await Promise.race([new Promise((resolve,reject)=>{lines.once('line',resolve);child.once('error',reject);child.once('exit',code=>reject(Error('fixture exit '+code)))}),new Promise((_,reject)=>setTimeout(()=>reject(Error('fixture did not start')),5000))]);
 assert.match(url,/^http:\/\/127\.0\.0\.1:\d+$/);
 return {url,stop:async()=>{child.stdin.end('stop\n');assert.equal(await exit,0);lines.close()}};
}
(async()=>{
 let total=0;const screenshots=process.env.OVERVIEW_SCREENSHOTS;
 for(const mode of ['empty','sparse','seeded'].filter(x=>!process.env.OVERVIEW_MODE||x===process.env.OVERVIEW_MODE))for(const engine of ['chromium','webkit']){
   const b=await pw[engine].launch({headless:true});
   try{for(const theme of ['light','dark'])for(const width of [1440,1120,390]){
    // Each page gets a fresh snapshot and owned heartbeat fixture. Earlier
    // screenshots must not silently turn a stale heartbeat into an active run.
    const fx=await fixture(mode);
    const context=await b.newContext({viewport:{width,height:width===1120?740:900},colorScheme:theme});
    try{
     const page=await context.newPage();const errors=[],remote=[];
     page.on('pageerror',e=>errors.push(String(e)));page.on('console',m=>{if(m.type()==='error')errors.push(m.text())});
     await page.route('**/*',r=>{if(!r.request().url().startsWith(fx.url+'/')){remote.push(r.request().url());return r.abort()}return r.continue()});
     await page.goto(fx.url+'/#overview');await page.locator('.ov-kpis').waitFor({timeout:12000});
     assert.equal(await page.locator('html').getAttribute('data-theme'),theme);
     const value=key=>page.locator('[data-kpi="'+key+'"] .ov-kpi-number').innerText();
     assert.equal(await value('projects'),mode==='empty'?'0':'1');
     assert.equal(await value('tasks'),mode==='seeded'?'2':mode==='sparse'?'1':'0');
     assert.equal(await value('sessions'),mode==='seeded'?'208':'0');
     assert.equal(await value('managed'),mode==='seeded'?'1':'0');
     assert.equal(await value('tokens'),mode==='seeded'?'15':'—');
     assert.equal(await page.getByRole('heading',{name:'Agent session history',exact:true}).count(),1);
     assert.equal(await page.getByRole('heading',{name:'Codex session history',exact:true}).count(),0);
     if(mode==='seeded'){
      assert.match(await page.locator('[data-kpi="managed"]').innerText(),/3 valid leases/);
      assert.match(await page.locator('[data-kpi="tokens"]').innerText(),/Legacy imports 15/);
      assert.match(await page.locator('.ov-provider-summary').innerText(),/opencode/);
      assert.match(await page.locator('.ov-provider-summary').innerText(),/copilot/);
     }
     const layout=await page.evaluate(()=>{
      const panel=document.querySelector('.ov-kpis');const b=panel.getBoundingClientRect();
      return {viewport:innerWidth,scroll:document.documentElement.scrollWidth,right:b.right,kpis:panel.children.length,columns:getComputedStyle(panel).gridTemplateColumns.split(' ').length,
              overflow:[...panel.children].filter(c=>c.scrollWidth>c.clientWidth+1).length,last:panel.lastElementChild.getBoundingClientRect().right};
     });
     assert.equal(layout.kpis,5);assert.equal(layout.overflow,0);assert.ok(layout.right<=layout.viewport+1);assert.ok(layout.scroll<=layout.viewport+1);
     assert.equal(layout.columns,width===1440?5:width===1120?6:2);assert.ok(Math.abs(layout.last-layout.right)<=1,'KPI last row leaves an unfilled column');
     const cards=await page.evaluate(()=>{
      const container=document.querySelector('.ov-layout'),box=el=>{const r=el.getBoundingClientRect();return {x:r.x,y:r.y,right:r.right,bottom:r.bottom,width:r.width,height:r.height,over:el.scrollWidth>el.clientWidth+1}};
      const named={};for(const key of ['wb-attention','ov-hero','ov-queue','ov-projects','ov-session','ov-journal']){
       const el=container.querySelector('.'+key);named[key]={...box(el),direct:el.parentElement===container};
      }
      return {container:box(container),named,overlap:[...container.children].filter((el,i,arr)=>arr.some((other,j)=>i<j&&(()=>{const a=el.getBoundingClientRect(),b=other.getBoundingClientRect();return a.left<b.right-1&&b.left<a.right-1&&a.top<b.bottom-1&&b.top<a.bottom-1})())).length};
     });
     const {named:n}=cards,q=n['ov-queue'],p=n['ov-projects'],sessions=n['ov-session'],journal=n['ov-journal'];
     assert.equal(cards.overlap,0,JSON.stringify(cards));
     assert.equal(Object.values(n).filter(x=>x.over||!x.direct).length,0,JSON.stringify(cards));
     for(const a of Object.values(n)){assert.ok(a.x>=cards.container.x-1&&a.right<=cards.container.right+1,JSON.stringify(cards))}
     if(width>800){
      // Independent vertical columns let every following right-hand card hang
      // below the left column. Queue/projects pair up; history and notes
      // each own a complete row, even when the journal has long entries.
      assert.ok(Math.abs(q.y-p.y)<=1&&q.right<p.x,JSON.stringify(cards));
      const gap=sessions.y-Math.max(q.bottom,p.bottom);assert.ok(gap>=0&&gap<=16,JSON.stringify(cards));
      assert.ok(journal.y>=sessions.bottom&&journal.y-sessions.bottom<=16,JSON.stringify(cards));
      assert.ok([n['ov-hero'],sessions,journal].every(x=>Math.abs(x.width-cards.container.width)<=1),JSON.stringify(cards));
      if(mode==='sparse')assert.ok(q.height<150&&p.height<150,'Sparse cards inflated rather than flowing: '+JSON.stringify(cards));
     }else{
      const order=[n['wb-attention'],n['ov-hero'],q,p,sessions,journal];
      assert.ok(order.every((x,i)=>!i||x.y>=order[i-1].bottom),JSON.stringify(cards));
      assert.ok(order.every(x=>Math.abs(x.width-cards.container.width)<=1),JSON.stringify(cards));
     }
     assert.equal(await page.locator('.ov-journal .ov-note').count(),mode==='empty'?0:4);
     assert.equal(await page.locator('.ov-session .ov-chart').count(),mode==='seeded'?1:0);
     if(screenshots&&engine==='chromium')await page.screenshot({path:path.join(screenshots,mode+'-'+theme+'-'+width+'.png'),fullPage:true});
     // Playwright's click trial verifies actual visibility, scroll and hit
     // targeting without modifying data or changing routes during the proof.
     for(const selector of ['.ov-queue .ov-link','.ov-projects .ov-link','.ov-session .ov-link','.ov-journal .ov-link'])await page.locator(selector).click({trial:true});
     assert.deepEqual(remote,[]);assert.deepEqual(errors,[]);
     total++;console.log('PASS',mode,engine,theme,width);
    }finally{await context.close();await fx.stop()}
   }}finally{await b.close()}
 }
 console.log('OVERVIEW matrix PASS',total);
})().catch(e=>{console.error(e);process.exitCode=1});
