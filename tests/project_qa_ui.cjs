/* Capture local project QA receipts; no external origins or user account. */
const {spawn}=require('node:child_process'), readline=require('node:readline'), path=require('node:path');
const assert=require('node:assert/strict');
const pw=require(process.env.PLAYWRIGHT_MODULE||'playwright');
async function main(){
 const out=process.argv[2];if(!out)throw Error('Provide private existing capture directory');
 const fixture=spawn('python3',[path.join(__dirname,'project_qa_ui_fixture.py'),out],{env:{...process.env,PYTHONDONTWRITEBYTECODE:'1'},stdio:['pipe','pipe','inherit']});
 try{
   const rl=readline.createInterface({input:fixture.stdout});
   const line=await Promise.race([rl[Symbol.asyncIterator]().next(),new Promise((_,no)=>fixture.on('exit',()=>no(Error('Fixture exited'))))]);
   const f=JSON.parse(line.value),origin=new URL(f.url).origin;
   for(const engine of ['chromium','webkit']){
     const b=await pw[engine].launch({headless:true});
     try{
       for(const width of [320,390,768,1440])for(const theme of ['light','dark']){
         const ctx=await b.newContext({viewport:{width,height:width<500?844:920},colorScheme:theme});
         const page=await ctx.newPage(),errors=[];page.on('pageerror',e=>errors.push(String(e)));
         await ctx.route('**/*',r=>new URL(r.request().url()).origin===origin?r.continue():r.abort());
         await page.goto(f.url);
         assert.equal(await page.locator('.badge').textContent(),'INCOMPLETE');
         assert.equal(await page.getByText(f.head,{exact:true}).count(),1);
         await page.getByRole('link',{name:'QA',exact:true}).focus();await page.keyboard.press('Enter');
         assert.equal(new URL(page.url()).hash,'#qa');
         const section=page.locator('section#qa');
         assert.match(await section.textContent(),/do not automatically satisfy the Evidence Gate/);
         for(const label of ['Browser matrix','HTTP contract','Readiness before / after']){
           const sm=section.locator('summary').filter({hasText:label});await sm.focus();await page.keyboard.press('Space');
           assert.notEqual(await sm.locator('..').getAttribute('open'),null);
         }
         assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'horizontal overflow');
         const packet=await(await page.request.get(f.url+'/packet.json')).json();
         assert.equal(packet.verdict,'incomplete');assert.equal(packet.qa_receipts.length,3);
         assert.ok(packet.qa_receipts.every(x=>x.head===f.head));
         assert.deepEqual(errors,[]);
         if((engine==='chromium'&&width===1440&&theme==='light')||(engine==='webkit'&&width===390&&theme==='dark')){
           await section.evaluate(el=>el.scrollIntoView({block:'start'}));
           await page.screenshot({path:path.join(out,'receipts-'+engine+'.png')});
         }
         console.log(engine+' '+width+' '+theme+' real receipts + exact SHA, keyboard, gate independent');
         await ctx.close();
       }
     }finally{await b.close()}
   }
 }finally{fixture.stdin.end('\n')}
}
main().catch(e=>{console.error(e);process.exitCode=1;});
