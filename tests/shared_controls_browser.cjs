/* Real local dashboard, synthetic records. Shared action controls only:
 * workspace-specific, project pickers, appearance, inline prose links and
 * wide row/card layouts have independent styles and acceptance suites. */
const assert=require('node:assert/strict'),path=require('node:path'),readline=require('node:readline'),{spawn}=require('node:child_process');
const {chromium,webkit}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const baseline=process.env.SHARED_CONTROLS_BASELINE==='1';
const routes=['Missions','Agents','Workstream','Review & Docs','Journal','Crash Lab','Capabilities','Skills','Access','MCP','Security Gate','Visual Proof','Runtime','Extensions','Artifacts','Proof exchange','Evaluation Lab','Routing & releases','Integration receipts','Workflow builder'];
const selectors=['.btn','.sys-link','.sys-external','.sys-copy','.review-tertiary','.review-action','.review-inline','.ledger-archive-action','.wb-link-remove','.wb-dependency','.hqws-filter','.mission-filter','.seg button','.tabs2 button','.sys-tabs button','.hqws-tabs button','.collab-tabs button','.review-disclosure summary','.hqws-detail summary','.sys-registry-control details>summary','.nav-row','.theme-action','.icon-btn'];
const visible=selectors.map(s=>s+':visible').join(',');
const settle=ms=>new Promise(r=>setTimeout(r,ms));
function viewHash(v){return v.toLowerCase().replace(/ +/g,'-')}
async function selectProject(p){
 for(const id of ['wb-project','eco-project']){
  const trigger=p.locator('#'+id+' + .hq-picker-trigger');
  if(await trigger.count()&&await trigger.isVisible()){await trigger.click();const opt=p.getByRole('option',{name:'Studio fixture',exact:false});if(await opt.count())await opt.first().click();else await p.keyboard.press('Escape');await settle(100)}
 }
}
async function fixtureReady(fixture){const rl=readline.createInterface({input:fixture.stdout});try{const line=await Promise.race([rl[Symbol.asyncIterator]().next(),new Promise((_,no)=>fixture.on('exit',()=>no(Error('Fixture exited'))))]);return JSON.parse(line.value)}finally{rl.close()}}
async function run(){
 const fixture=spawn(process.env.PYTHON||'python3',[path.join(__dirname,'design_review_fixture.py')],{cwd:path.join(__dirname,'..'),env:{...process.env,PYTHONDONTWRITEBYTECODE:'1'},stdio:['pipe','pipe','inherit']});
 let views=0,controls=0,hovers=0; const failures=[];
 try {
  const f=await fixtureReady(fixture),origin=new URL(f.url).origin;
  for(const [name,engine] of baseline?[['chromium',chromium]]:[['chromium',chromium],['webkit',webkit]]){
   const browser=await engine.launch({headless:true});try{
    const widths=baseline?[1440,768,390]:[320,390,768,1440],themes=baseline?['light']:['light','dark'];
    for(const width of widths)for(const theme of themes){
     const c=await browser.newContext({viewport:{width,height:width<600?844:920},colorScheme:theme,reducedMotion:'reduce'});
     const p=await c.newPage(),errors=[];p.on('pageerror',e=>errors.push(String(e)));
     await c.route('**/*',r=>new URL(r.request().url()).origin===origin?r.continue():r.abort());
     try{
      // All scoped shared surfaces in one desktop/middle/mobile baseline;
      // focused representative routes in every responsive/theme engine cell.
      const chosen=baseline||width===1440&&theme==='light'?routes:['Missions','Agents','Workstream','Review & Docs','Capabilities','Skills','Access','Workflow builder'];
      for(const route of chosen){
       await p.goto(f.url+'/#'+encodeURIComponent(viewHash(route)));await p.locator('#app h1').waitFor();await selectProject(p);await settle(75);views++;
       const report=await p.locator(visible).evaluateAll(es=>es.filter(e=>!e.closest('[hidden],.hq-picker-menu,.hq-picker-trigger')&&!e.disabled&&e.getAttribute('aria-disabled')!=='true').map(e=>{const s=getComputedStyle(e),b=e.getBoundingClientRect();return {className:typeof e.className==='string'?e.className:'',text:e.innerText?.trim().slice(0,40)||'',h:b.height,w:b.width,left:parseFloat(s.paddingLeft)||0,right:parseFloat(s.paddingRight)||0,icon:e.classList.contains('icon-btn'),button:e.tagName==='BUTTON',part:e.closest('.sidebar')?'sidebar':e.closest('#app')?'app':'chrome'}}));
       controls+=report.length;
       for(const r of report){const scope=`${name}/${width}/${theme}/${route}/${r.className}/${r.text}`;
        // Desktop dense nav has an established 30px target, all other
        // compact controls >=32. Mobile shell and action targets >=44.
        const min=width<=800?44:/\bnav-row\b/.test(r.className)?30:32;
        if(r.h+0.6<min)failures.push(`${scope} height=${r.h.toFixed(1)} expected>=${min}`);
        if(r.icon&&r.w+0.6<min)failures.push(`${scope} icon width=${r.w.toFixed(1)} expected>=${min}`);
        if(!r.icon&&r.text&&(r.left<7.9||r.right<7.9))failures.push(`${scope} padding=${r.left},${r.right} expected>=8`);
       }
       if(!baseline){
        const candidates=p.locator('#app '+selectors.map(x=>x+':visible').join(',#app '));
        let hovered=0;
        for(let i=0,n=Math.min(await candidates.count(),15);i<n && hovered<2;i++){
         const loc=candidates.nth(i);if(!await loc.isEnabled()||!await loc.isVisible())continue;
         await loc.scrollIntoViewIfNeeded();const before=await loc.evaluate(e=>{const b=e.getBoundingClientRect(),s=getComputedStyle(e);return [b.width,b.height,s.paddingLeft,s.paddingRight,s.paddingTop,s.paddingBottom]});
         try{await loc.hover({timeout:800});}catch{continue}
         const after=await loc.evaluate(e=>{const b=e.getBoundingClientRect(),s=getComputedStyle(e);return [b.width,b.height,s.paddingLeft,s.paddingRight,s.paddingTop,s.paddingBottom]});
         assert.ok(Math.abs(before[0]-after[0])<0.6&&Math.abs(before[1]-after[1])<0.6&&JSON.stringify(before.slice(2))===JSON.stringify(after.slice(2)),`${route} hover changed control geometry`);hovered++;hovers++;
         await p.mouse.move(0,0);
        }
        assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),`${route} horizontal overflow @${width}`);
        assert.deepEqual(errors,[],`${route} page errors`);
       }
      }
     }finally{await c.close()}
    }
   }finally{await browser.close()}
  }
  console.log(JSON.stringify({views,controls,hovers,failureCount:failures.length,failures:failures.slice(0,120)},null,2));
  if(!baseline)assert.deepEqual(failures,[],'shared control target failures');
 }finally{fixture.stdin.end('\n')}
}
run().catch(e=>{console.error(e);process.exitCode=1;});
