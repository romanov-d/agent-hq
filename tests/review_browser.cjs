/* Explicit, local-only Chromium/WebKit smoke. Playwright must be already installed. */
const {spawn}=require('node:child_process'), readline=require('node:readline'), path=require('node:path');
const assert=require('node:assert/strict');
const pw=require(process.env.PLAYWRIGHT_MODULE||'playwright');
async function main(){
  const output=process.argv[2];if(!output)throw Error('Provide an existing screenshot directory');
  const fixture=spawn('python3',[path.join(__dirname,'review_browser_fixture.py')],{env:{...process.env,PYTHONDONTWRITEBYTECODE:'1'},stdio:['pipe','pipe','inherit']});
  try {
    const rl=readline.createInterface({input:fixture.stdout});
    const line=await Promise.race([rl[Symbol.asyncIterator]().next(),new Promise((_,no)=>fixture.on('exit',()=>no(Error('Fixture exited'))))]);
    const {url,head}=JSON.parse(line.value);
    for(const browser of ['chromium','webkit'])for(const width of [320,390,768,1440])for(const color of ['light','dark']){
      const height=width===320?640:width===390?844:900;
      const b=await pw[browser].launch({headless:true});
      try{
        const save=browser==='chromium'&&width===1440&&color==='light'||browser==='webkit'&&width===390&&color==='dark';
        const page=await b.newPage({viewport:{width,height},colorScheme:color});
        const errors=[];page.on('pageerror',e=>errors.push(String(e)));
        await page.route('**/*',async r=>new URL(r.request().url()).origin===new URL(url).origin?r.continue():r.abort());
        assert.equal((await page.goto(url)).status(),200);
        assert.equal(await page.locator('.badge').textContent(),'INCOMPLETE');
        assert.equal(await page.getByText(head,{exact:true}).count(),1);
        assert.equal(await page.getByText(/No evidence · source, time and tool version unknown/).count(),2);
        await page.getByRole('link',{name:'Proof',exact:true}).focus();await page.keyboard.press('Enter');assert.equal(new URL(page.url()).hash,'#evidence');await page.evaluate(()=>scrollTo(0,0));
        const exported=await (await page.request.get(url+'/packet.json')).json();
        assert.equal(exported.head,head);assert.equal(exported.verdict,'incomplete');
        assert.equal(await page.locator('details > summary').filter({hasText:'ui.html'}).count(),1);
        assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
        if(save) await page.screenshot({path:path.join(output,'packet-'+browser+'.png')});
        const summary=page.locator('details > summary').filter({hasText:'ui.html'});await summary.focus();await page.keyboard.press('Space');assert.ok(await summary.locator('..').getAttribute('open')!==null);
        assert.match(await summary.locator('..').textContent(),/@@/);
        await summary.evaluate(el=>el.scrollIntoView({block:"start"}));
        if(save) await page.screenshot({path:path.join(output,'diff-'+browser+'.png')});
        assert.equal((await page.request.get(url+'?path=fake')).status(),404);
        assert.equal((await page.request.get(url+'/extra')).status(),404);
        assert.deepEqual(errors,[]);
        console.log(browser+' '+width+' '+color+' exact SHA, incomplete, diff hunk, bounded viewport, 2 invalid routes OK');
      }finally{await b.close()}
    }
  }finally{fixture.stdin.end('\n')}
}
main().catch(e=>{console.error(e.message);process.exitCode=1;});
