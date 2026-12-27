// Disposable exact Git/SQLite/project fixtures; no remote requests.
const {chromium,webkit}=require(process.env.PLAYWRIGHT_MODULE||"playwright");
const {spawn}=require("node:child_process");
const {once}=require("node:events");
const {join,resolve}=require("node:path");
const {mkdtemp,mkdir,rm}=require("node:fs/promises");
const {tmpdir}=require("node:os");
const assert=require("node:assert/strict");
async function run(){
 const out=process.argv[2]&&resolve(process.argv[2]);if(out)await mkdir(out,{recursive:true});
 for(const [name,engine,width,theme] of [["chromium",chromium,1440,"light"],["webkit",webkit,390,"dark"]]){
  const home=await mkdtemp(join(tmpdir(),"hq-collab-"));let server,browser;
  try {
   server=spawn(process.env.PYTHON||"python3",["-B",join(__dirname,"collab_fixture.py")],
    {cwd:resolve(__dirname,".."),env:{HOME:home,TMPDIR:home,PATH:process.env.PATH},stdio:["ignore","pipe","inherit"]});
   const [chunk]=await Promise.race([once(server.stdout,"data"),once(server,"exit").then(()=>{throw Error("fixture exited")})]);
   const f=JSON.parse(String(chunk)),origin="http://127.0.0.1:"+f.port;
   browser=await engine.launch({headless:true});
   const page=await browser.newPage({viewport:{width,height:820},colorScheme:theme});const errors=[];
   page.on("pageerror",e=>errors.push(String(e)));
   await page.route("**/*",r=>new URL(r.request().url()).origin===origin?r.continue():r.abort());
   await page.goto(origin+"/#review-&-docs");
   await page.locator("#collab-project").selectOption(f.token);
   await page.locator("[data-collab-attempt]").click();
   await page.locator('#collab-decision [name="actor"]').fill("Independent reviewer");
   await page.locator('#collab-decision [name="decision"]').selectOption("accept");
   await page.locator('#collab-decision [name="comment"]').fill("Synthetic independent recommendation");
   await page.locator('#collab-decision [name="approved"]').check();
   await page.locator('#collab-decision button[type="submit"]').click();
   await page.getByText("Record human decision",{exact:true}).waitFor();
   await page.locator('#collab-decision [name="actor"]').fill("Operator");
   await page.locator('#collab-decision [name="decision"]').selectOption("accept");
   await page.locator('#collab-decision [name="comment"]').fill("Synthetic human acceptance");
   await page.locator('#collab-decision [name="approved"]').check();
   await page.locator('#collab-decision button[type="submit"]').click();
   await page.getByText("Accepted locally · no merge performed").waitFor();
   if(out)await page.screenshot({path:join(out,name+"-review.png")});
   await page.locator('[data-collab-tab="providers"]').click();
   const form=page.locator("#collab-fixture");
   await form.locator('[name="repo"]').fill("example/repo");
   await form.locator('[name="number"]').fill("7");
   await form.locator('[name="raw"]').fill(JSON.stringify({number:7,title:"Synthetic issue",state:"open",body:"Fixture provider description."}));
   await form.locator('[name="approved"]').check();
   await form.getByRole("button",{name:"Stage fixture"}).click();
   const importForm=page.locator("[data-import-id]");
   await importForm.locator('[name="approved"]').check();
   await importForm.getByRole("button",{name:"Import issue"}).click();
   await page.getByText("fixture · issue · imported").waitFor();
   if(out)await page.screenshot({path:join(out,name+"-provider.png")});
   const draft=page.locator("#collab-draft");
   for(const [key,value] of Object.entries({repo:"example/repo",base:"main",head:"fixture",revision:f.head,title:"Local draft",body:"Proposal only"}))await draft.locator('[name="'+key+'"]').fill(value);
   await draft.locator('[name="approved"]').check();
   await draft.getByRole("button",{name:"Save draft"}).click();
   await page.getByText("operator-draft · pull-draft · staged").waitFor();
   const ci=page.locator("#collab-ci");
   await ci.locator('[name="event_id"]').fill("synthetic-event");
   await ci.locator('[name="head"]').fill(f.head);
   await ci.locator('[name="status"]').selectOption("passed");
   await ci.locator('[name="approved"]').check();
   await ci.getByRole("button",{name:"Record CI event"}).click();
   await page.getByText("github · passed",{exact:false}).waitFor();
   await page.locator('[data-collab-tab="docs"]').click();
   await page.locator('#collab-docs [name="base"]').fill(f.base);
   await page.locator('#collab-docs [name="head"]').fill(f.head);
   await page.locator('#collab-docs [name="approved"]').check();
   await page.getByRole("button",{name:"Check docs drift"}).click();
   await page.getByText("Drift: review").waitFor();
   await page.getByText("documented API signature changed; review required",{exact:false}).waitFor();
   assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth+1),true);
   assert.deepEqual(errors,[]);
   if(out)await page.screenshot({path:join(out,name+"-docs.png")});
   console.log(name,width,theme,"review recommendation + operator decision, fixture task import, committed API drift PASS");
  }finally{if(browser)await browser.close();if(server&&server.exitCode===null){server.kill();await once(server,"exit")}await rm(home,{recursive:true,force:true})}
 }
}
run().catch(e=>{console.error(e);process.exitCode=1;});
