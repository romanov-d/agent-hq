const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict'),{chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const f=JSON.parse(fs.readFileSync(0,'utf8'));let stage='launch';
(async()=>{const browser=await chromium.launch(f.mode==='solo'?{}:{args:['--ignore-certificate-errors-spki-list='+f.pin]});try{
 const errors=[],outside=[];async function page(width){const c=await browser.newContext({viewport:{width,height:width<600?844:900},colorScheme:'dark'}),p=await c.newPage();p.on('pageerror',()=>errors.push('pageerror'));await p.route('**/*',r=>{if(new URL(r.request().url()).origin!==f.origin){outside.push('external');return r.abort()}return r.continue()});p.setDefaultTimeout(15000);return [c,p]}
 const [ctx,p]=await page(1440);
 if(f.mode==='solo'){stage='projects';await p.goto(f.origin+'/#projects');await p.getByRole('button',{name:'Open project '+f.project,exact:true}).waitFor();await p.screenshot({path:path.join(f.output,f.label+'.png')});}
 else if(f.mode==='private'){stage='private-signin';await p.goto(f.origin+'/api/private/ui');await p.locator('#credential').fill(f.credential);await p.getByRole('button',{name:'Sign in',exact:true}).click();await p.getByRole('heading',{name:'Project #'+f.pid,exact:true}).waitFor();await p.screenshot({path:path.join(f.output,f.label+'.png')});await p.getByRole('button',{name:'Sign out',exact:true}).click();await p.getByText('Signed out.',{exact:true}).waitFor();}
 else if(f.mode==='mobile'){stage='mobile-owner';
  const owner='/api/mobile/v1/owner/',device='/api/mobile/v1/device/',[dctx,d]=await page(390);
  await p.goto(f.origin+owner+'ui');await p.locator('#owner-credential').fill(f.credential);await p.getByRole('button',{name:'Sign in',exact:true}).click();await p.locator('#owner-workspace').waitFor({state:'visible'});
  await p.getByRole('button',{name:'Create one-time pairing'}).click();await p.locator('#pairing-result').waitFor({state:'visible'});const pair=await p.locator('#pairing-code').inputValue();
  stage='mobile-device';await d.goto(f.origin+device+'ui');await d.locator('#device-code').fill(pair);await d.getByRole('button',{name:'Connect',exact:true}).click();await d.getByRole('heading',{name:'Project #'+f.pid,exact:true}).waitFor();
  assert.equal(await d.locator('#action-link').isVisible(),false);assert.ok(await d.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));await d.screenshot({path:path.join(f.output,f.label+'.png')});
  // Ordinary device self-disconnect. Existing separate API fixture pair remains
  // active until backup. This does not revoke all owner project devices.
  stage='mobile-disconnect';const disconnect=d.getByRole('button',{name:'Disconnect device',exact:true});await disconnect.click();await d.locator('#device-pair').waitFor({state:'visible'});await dctx.close();
 }
 stage='browser-health';assert.deepEqual(errors,[]);assert.deepEqual(outside,[]);await ctx.close();console.log(JSON.stringify({engine:'chromium',status:'pass',external_requests:0,mode:f.mode}));
}finally{await browser.close()}})().catch(()=>{console.error('Local browser recovery view failed: '+stage);process.exitCode=1});
