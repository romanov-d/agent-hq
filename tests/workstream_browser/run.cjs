/* Explicit synthetic browser test; never reads the user's default SQLite or external network. */
const assert=require('node:assert/strict'),fs=require('node:fs/promises'),p=require('node:path'),os=require('node:os');
const {spawn,execFileSync}=require('node:child_process'),http=require('node:http');
let pw;try{pw=require(process.env.PLAYWRIGHT_MODULE||'playwright')}catch(e){console.error('Preinstalled Playwright required');process.exit(1)}
const root=p.resolve(__dirname,'../..'),python=process.env.PYTHON||'python3';
const outArg=process.env.HQ_WORKSTREAM_SCREENSHOTS;
const matrix=process.env.HQ_WORKSTREAM_MATRIX==='full'?
  ['chromium','webkit'].flatMap(engine=>[320,390,768,1440].flatMap(width=>['dark','light'].map(theme=>[engine,width,theme]))):
  [['chromium',320,'dark'],['webkit',1440,'light']];
async function check(browser,engine,width,theme,out){
  const tag=engine+'-'+width+'-'+theme,dir=await fs.mkdtemp(p.join(os.tmpdir(),'agenthq-workstream-ui-'));
  const env={...process.env,HOME:dir,CODEX_HOME:p.join(dir,'codex'),PYTHONPATH:root,PYTHONDONTWRITEBYTECODE:'1',AGENTHQ_DB:p.join(dir,'synthetic.sqlite'),
    GIT_CONFIG_NOSYSTEM:'1',GIT_CONFIG_GLOBAL:p.join(dir,'gitconfig')};
  let server, context, preview;
  const errors=[]; let hits=0;
  try {
    execFileSync(p.join(root,'bin','agent-hq'),['sandbox','init','--db',env.AGENTHQ_DB],{env});
    const fixture=JSON.parse(execFileSync(python,[p.join(__dirname,'fixture.py')],{cwd:root,env,encoding:'utf8'}));
    preview=http.createServer((req,res)=>{hits++;res.writeHead(200,{'Content-Type':'text/html'});res.end('<h1>Trusted synthetic preview</h1>')});
    await new Promise(resolve=>preview.listen(0,'127.0.0.1',resolve));
    const localUrl='http://127.0.0.1:'+preview.address().port+'/';
    server=spawn(python,['-u','-c',"from agenthq.server import Handler,ThreadingHTTPServer; s=ThreadingHTTPServer(('127.0.0.1',0),Handler); print(s.server_port); s.serve_forever()"],{cwd:root,env,stdio:['ignore','pipe','pipe']});
    const port=await new Promise((ok,no)=>{server.stdout.once('data',d=>ok(Number(d.toString().trim())));server.once('exit',code=>no(Error('server stopped: '+code)));server.once('error',no)});
    context=await browser.newContext({viewport:{width,height:width<768?844:920},colorScheme:theme});
    const page=await context.newPage();page.setDefaultTimeout(7500);
    page.on('pageerror',err=>errors.push(String(err)));page.on('console',msg=>{if(msg.type()==='error')errors.push(msg.text())});
    await page.goto('http://127.0.0.1:'+port+'/#workstream');
    const select=page.locator('#hqws-project');
    await page.getByText('No project selected',{exact:true}).waitFor();
    await select.selectOption({label:'Aster'});
    await page.getByText('No packets yet',{exact:true}).waitFor();
    const screen=async(label, locator)=>{
      assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth+1),true,tag+' horizontal page overflow');
      assert.equal(await page.locator('.shell-error').count(),0);
      await page.locator('.toast').first().waitFor({state:'hidden',timeout:3000}).catch(()=>{});
      if(locator)await locator.screenshot({path:p.join(out,tag+'-'+label+'.png'),animations:'disabled'});
      else await page.screenshot({path:p.join(out,tag+'-'+label+'.png'),animations:'disabled'});
    };
    await page.locator('input[name="commit"]').fill(fixture.commit);
    await page.locator('textarea[name="files"]').fill('instructions:AGENTS.md\nspec:spec.md');
    await page.getByRole('button',{name:'Prepare and inspect'}).click();
    await page.getByRole('heading',{name:/Review exact packet/}).waitFor();
    await page.locator('.hqws-review summary',{hasText:'spec.md'}).click();
    await page.getByText('Aster test needle. Only selected files may be read.',{exact:false}).waitFor();
    assert.equal(await page.getByText(/UNSELECTED_FIXTURE_NEEDLE/).count(),0);
    await screen('packet-review',page.locator('.hqws-review'));
    await page.getByRole('button',{name:'Approve this exact digest'}).click();
    await page.getByText(/Packet #\d+ · Approved/).waitFor();
    await page.getByText('Bind an approved packet to a queued task',{exact:true}).click();
    await page.locator('select[name="task"]').selectOption(String(fixture.task));
    await page.getByRole('button',{name:'Pin context'}).click();
    await page.getByText('Task #'+fixture.task,{exact:true}).waitFor();
    await screen('context');

    await page.getByRole('button',{name:'Handoffs',exact:true}).click();
    await page.getByText('Review parser behavior',{exact:true}).waitFor();
    await page.locator('.hqws-detail summary',{hasText:'Review parser behavior'}).click();
    await page.getByText('Worker report, reference only: see committed spec.',{exact:true}).waitFor();
    assert.equal(await page.getByText(/fixture-private-record/).count(),0);
    await screen('handoffs');

    await page.getByRole('button',{name:'Memory',exact:true}).click();
    await page.getByText(/Parser spec anchor/).waitFor();
    await page.getByText('New knowledge record',{exact:true}).click();
    const form=page.locator('form[data-hqws-form="node"]');
    await form.locator('input[name="title"]').fill('Recorded UI decision');
    await form.locator('textarea[name="body"]').fill('Use the explicit selected context packet.');
    await form.getByRole('button',{name:'Save knowledge',exact:true}).click();
    await page.getByText(/#\d+ · Recorded UI decision/).waitFor();
    await page.getByText('Record a relationship',{exact:true}).click();
    const relations=page.locator('form[data-hqws-form="link"]');
    await relations.locator('select[name="from"]').selectOption({label:'#'+fixture.artifact+' Parser spec anchor'});
    const target=await relations.locator('select[name="to"] option').filter({hasText:'Recorded UI decision'}).getAttribute('value');
    await relations.locator('select[name="to"]').selectOption(target);
    await relations.locator('select[name="relation"]').selectOption('supports');
    await page.getByRole('button',{name:'Record relation',exact:true}).click();
    await page.locator('.hqws-edge').getByText('supports',{exact:true}).waitFor();
    await page.locator('input[name="query"]').fill('Aster test needle');
    await page.locator('select[name="packet"]').selectOption({index:1});
    await page.getByRole('button',{name:'Search',exact:true}).click();
    await page.getByText(/1 file hits/).waitFor();
    await page.locator('[data-hqws-search-results]').getByText('spec.md:1',{exact:true}).waitFor();
    await screen('memory');
    await screen('memory-relation',page.locator('.hqws-edge'));

    await page.getByRole('button',{name:'Run desk',exact:true}).click();
    await page.getByText('No preview registered',{exact:true}).waitFor();
    await page.getByText('Register preview link',{exact:true}).click();
    await page.locator('input[name="label"]').fill('Synthetic local view');
    await page.locator('input[name="url"]').fill(localUrl);
    await page.locator('input[name="approved"]').check();
    await page.getByRole('button',{name:'Register link',exact:true}).click();
    const link=page.getByRole('link',{name:'Open preview',exact:true});await link.waitFor();
    assert.equal(hits,0,'preview fetched before explicit opening');
    assert.equal(await link.getAttribute('href'),localUrl);
    assert.equal(await page.getByText('Registered · availability not checked',{exact:true}).count(),1);
    const opened=context.waitForEvent('page');await link.click();
    const tab=await opened;await tab.getByRole('heading',{name:'Trusted synthetic preview'}).waitFor();
    assert(hits>=1);await tab.close();
    await page.getByText(/Attempt #\d+ · Failed/).waitFor();
    await screen('run-desk');

    // Scope switch must discard review/search and all prior workstream records.
    await page.getByRole('button',{name:'Memory',exact:true}).click();
    await page.getByText(/Recorded UI decision/).first().waitFor();
    await select.selectOption({label:'Birch'});
    await page.getByText(/Birch-only record/).waitFor();
    assert.equal(await page.getByText(/Recorded UI decision/).count(),0);
    assert.deepEqual(errors,[]);
    console.log('PASS',tag);
  }catch(err){
    console.error('FAIL',tag,err,errors);
    if(context)for(const page of context.pages())await page.screenshot({path:p.join(out,tag+'-FAIL.png'),animations:'disabled'}).catch(()=>{});
    throw err;
  }finally{
    if(context)await context.close().catch(()=>{});
    if(preview)await new Promise(r=>preview.close(r));
    if(server&&server.exitCode===null){const exited=new Promise(r=>server.once('exit',r));server.kill();await exited;}
    await fs.rm(dir,{recursive:true,force:true});
  }
}
(async()=>{
  const out=outArg?p.resolve(outArg):await fs.mkdtemp(p.join(os.tmpdir(),'agenthq-workstream-screens-'));
  await fs.mkdir(out,{recursive:true});console.log('Synthetic evidence:',out);
  for(const [engine,width,theme] of matrix){
    const browser=await pw[engine].launch({headless:true});
    try{await check(browser,engine,width,theme,out)}finally{await browser.close()}
  }
  console.log('PASS',matrix.length,'combinations; no JS errors or horizontal page overflow');
})().catch(err=>{process.exitCode=1;console.error(err)});
