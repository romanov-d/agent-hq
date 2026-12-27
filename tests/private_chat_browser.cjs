/* Disposable exact TLS origin, no provider calls, no credentials in stdout.
   Chromium pins the ephemeral test certificate; WebKit uses an isolated
   context permitting only this ephemeral loopback fixture's test certificate. */
const assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path"),pw=require(process.env.PLAYWRIGHT_MODULE||"playwright");
const f=JSON.parse(fs.readFileSync(0,"utf8")),base=f.origin+"/api/private/";
(async()=>{
 const browser=await pw[f.engine].launch(f.engine==="chromium"?{args:["--ignore-certificate-errors-spki-list="+f.pin]}:{});
 try{
  const c=await browser.newContext({viewport:{width:f.width,height:f.width<600?844:900},colorScheme:f.width<600?"light":"dark",
                                    ignoreHTTPSErrors:f.engine==="webkit"}),p=await c.newPage();
  const errors=[],outside=[],postActions=[];let headers,scope,latest,showResponse;
  p.on("pageerror",e=>errors.push(String(e)));
  p.on("request",r=>{if(r.url()===base+"chat"){const d=r.postDataJSON();postActions.push(d.action);headers=r.headers();if(d.project_token)scope=d.project_token}});
  p.on("response",async r=>{if(r.url()===base+"chat"&&r.status()===200&&r.request().postDataJSON().action==="show"){showResponse=await r.json();latest=showResponse.result}});
  await p.route("**/*",r=>{if(new URL(r.request().url()).origin!==f.origin){outside.push(r.request().url());return r.abort()}return r.continue()});
  p.setDefaultTimeout(15000);
  // A slow first unauthenticated metadata request must not erase the token
  // the owner just typed, before the explicit Sign in action.
  let enteredInitial,releaseInitial;const initialStarted=new Promise(r=>enteredInitial=r),initialHold=new Promise(r=>releaseInitial=r);
  const initialRoute=async r=>{enteredInitial();await initialHold;return r.continue()};
  await p.route(base+"projects",initialRoute);await p.goto(base+"ui");await initialStarted;
  await p.locator("#credential").fill(f.credential);
  const initialResponse=p.waitForResponse(r=>r.url()===base+"projects"&&r.status()===401);
  releaseInitial();await initialResponse;await p.unroute(base+"projects",initialRoute);
  await p.waitForTimeout(100);
  assert.ok(await p.locator("#credential").inputValue()===f.credential,"initial metadata response erased the typed credential");
  await p.getByRole("button",{name:"Sign in",exact:true}).click();
  const project=p.getByRole("heading",{name:"Project #"+f.allowed,exact:true});
  await project.waitFor().catch(async e=>{throw Error("Initial sign-in did not show project: "+await p.locator("#status").innerText())});assert.equal(await p.getByRole("heading",{name:"Project #"+f.forbidden,exact:true}).count(),0);
  assert.equal(await p.getByRole("button",{name:"Private chat",exact:true}).count(),1);
  await p.getByRole("button",{name:"Private chat",exact:true}).click();await p.getByText("No model connected. Messages stay on this device.").waitFor();
  await p.getByRole("heading",{name:"Select a conversation"}).waitFor();
  await p.getByRole("button",{name:"New conversation",exact:true}).click();
  const title="Local "+f.engine+" "+f.width;
  await p.getByLabel("Title",{exact:true}).fill(title);await p.getByLabel("Provider label",{exact:true}).selectOption("codex");
  await p.getByRole("button",{name:"Create conversation",exact:true}).click();await p.locator("#chat-thread").getByRole("heading",{name:title}).waitFor();
  const msg="<script>window.__chatInjected=1</script> plain local draft";
  await p.getByLabel("Message draft",{exact:true}).fill(msg);await p.getByRole("button",{name:"Save draft",exact:true}).click();
  await p.getByText(msg,{exact:true}).waitFor();await p.getByText("Draft · not sent",{exact:true}).waitFor();
  assert.equal(await p.evaluate(()=>window.__chatInjected),undefined);
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  if(f.output)await p.screenshot({path:path.join(f.output,f.engine+"-"+f.width+"-chat.png")});
  await p.getByRole("button",{name:"Cancel draft",exact:true}).click();await p.getByText("Cancelled",{exact:true}).waitFor();
  await p.reload();await project.waitFor().catch(async e=>{throw Error("Reload did not show project: "+await p.locator("#status").innerText())});assert.equal(await p.getByText(msg,{exact:true}).count(),0);
  await p.getByRole("button",{name:"Private chat",exact:true}).click();
  await p.locator("#chat-list").getByRole("button",{name:title+" Codex"}).click();
  await p.getByText(msg,{exact:true}).waitFor();
  await p.waitForFunction(()=>document.querySelector("#chat-message")&&!document.querySelector("#chat-message").disabled);
  await p.waitForTimeout(100);
  assert.ok(latest&&scope&&headers["x-hq-csrf"]);
  // An actual second write advances the ledger, and the still-open composer must fail CAS.
  const second=await p.evaluate(async x=>{
   const r=await fetch("/api/private/chat",{method:"POST",headers:{"X-HQ-UI":"1","X-HQ-CSRF":x.csrf,"Content-Type":"application/json"},
    body:JSON.stringify({action:"send",project_id:x.pid,project_token:x.token,conversation_id:x.cid,
                          expected_revision:x.rev,allow_record:true,message:"Concurrent saved draft"})});return r.status
  },{csrf:headers["x-hq-csrf"],pid:f.allowed,token:scope,cid:latest.id,rev:latest.revision});
  assert.equal(second,200);
  await p.getByLabel("Message draft",{exact:true}).fill("Unsaved typing");await p.getByRole("button",{name:"Save draft",exact:true}).click();
  await p.getByText("Conversation changed. Refresh and retry.",{exact:true}).waitFor();
  assert.equal(await p.getByLabel("Message draft",{exact:true}).inputValue(),"Unsaved typing");
  await p.getByRole("button",{name:"Refresh chat",exact:true}).click();await p.getByText("Concurrent saved draft",{exact:true}).waitFor();
  assert.equal(await p.getByLabel("Message draft",{exact:true}).inputValue(),"Unsaved typing");
  await p.getByRole("button",{name:"Cancel draft",exact:true}).click();await p.getByText("Draft · not sent",{exact:true}).waitFor({state:"detached"});
  await p.waitForFunction(()=>document.querySelector("#chat-message")&&!document.querySelector("#chat-message").disabled);
  assert.equal(await p.getByLabel("Message draft",{exact:true}).inputValue(),"Unsaved typing");
  assert.equal(await p.evaluate(()=>localStorage.length+sessionStorage.length),0);
  const old=showResponse;
  // A replayed previous response must not rehydrate message bodies after logout.
  let entered,release;const started=new Promise(r=>entered=r),hold=new Promise(r=>release=r);
  await p.route(base+"chat",async r=>{if(r.request().postDataJSON().action==="show"){entered();await hold;return r.fulfill({status:200,contentType:"application/json",body:JSON.stringify(old)})}return r.continue()});
  await p.locator("#chat-list").getByRole("button",{name:title+" Codex"}).click();await started;
  await p.locator("#chat-logout").click();await p.getByText("Signed out.",{exact:true}).waitFor();release();await p.waitForTimeout(150);
  assert.ok(await p.locator("#sign-in").isVisible());assert.equal(await p.locator("#chat-thread").innerText(),"");
  assert.equal(await p.locator("#chat-list").innerText(),"");assert.equal(await p.evaluate(()=>document.body.textContent.includes("Concurrent saved draft")),false);
  assert.deepEqual(errors,[]);assert.deepEqual(outside,[]);assert.ok(postActions.every(a=>["scope","list","new","show","send","cancel"].includes(a)));
  await c.close();console.log("PASS",f.engine,f.width,"scoped chat persistence/draft/cancel, CAS, no external traffic, safe rendering and late-response logout");
 }finally{await browser.close()}
})().catch(e=>{console.error("Private chat UI verification failed:",e.message);process.exitCode=1});
