#!/usr/bin/env node
'use strict';
const fs=require('node:fs');
const path=require('node:path');
const http=require('node:http');
const {run}=require('../toolchain/visual-proof.cjs');
const assert=require('node:assert/strict');
function fixture(bad){
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Visual Proof fixture</title><style>
    *{box-sizing:border-box}body{margin:0;background:#f2f1ef;color:#242528;font:16px/1.5 system-ui,sans-serif}main{max-width:${bad?'none':'560px'};width:${bad?'680px':'100%'};padding:22px;margin:auto}h1{font-size:26px;letter-spacing:-.03em;margin:8px 0}p{font-size:14px;color:#42444a;margin:0 0 24px}form{background:white;border-radius:12px;padding:20px;display:grid;gap:12px}label,span{font-size:14px;font-weight:600}input{font:16px system-ui;width:100%;height:${bad?'24px':'44px'};border:1px solid #6c7080;border-radius:7px;padding:4px 10px}button{height:44px;background:#3956bc;border:0;border-radius:7px;color:white;font:600 16px system-ui;cursor:pointer}button:focus-visible,input:focus-visible{outline:2px solid #3956bc;outline-offset:3px}</style></head>
    <body><main><h1>Account settings</h1><p>Synthetic local fixture · no account or personal data</p><form><${bad?'span':'label for="name"'}>Display name</${bad?'span':'label'}><input id="name" value="Sample workspace"><label for="workspace">Workspace</label><input id="workspace" value="Design QA" ${bad?'tabindex="-1"':''}><button id="save" type="button">Save</button></form></main></body></html>`;
}
async function main(){
  const args=process.argv.slice(2),allow=args.includes('--allow-execute'),axe=args.includes('--axe'),diff=args.includes('--diff');
  const rest=args.filter(a=>!['--allow-execute','--axe','--diff'].includes(a));
  if(!allow||rest.length!==1||rest[0].startsWith('-'))throw new Error('Usage: node demo/visual_proof_demo.cjs NEW_DIRECTORY --allow-execute [--axe] [--diff]');
  const out=path.resolve(rest[0]);fs.mkdirSync(out,{mode:0o700});
  const server=http.createServer((req,res)=>{if(req.url==='/favicon.ico'){res.writeHead(204);res.end();return}if(!['/bad','/good'].includes(req.url)){res.writeHead(404);res.end();return}res.writeHead(200,{'Content-Type':'text/html; charset=utf-8','Cache-Control':'no-store','Content-Security-Policy':"default-src 'none'; style-src 'unsafe-inline'; form-action 'none'; base-uri 'none'"});res.end(fixture(req.url==='/bad'));});
  await new Promise((resolve,reject)=>{server.once('error',reject);server.listen(0,'127.0.0.1',resolve)});
  try{
    const origin=`http://127.0.0.1:${server.address().port}`, results=[];
    for(const browser of ['chromium','webkit']){
      const browserRoot=path.join(out,browser);fs.mkdirSync(browserRoot,{mode:0o700});
      async function sample(name,route,baseline){
        const manifest={schema:1,url:origin+'/'+route,browser,width:390,height:844,theme:'light',keyboard:{start:'#name',expected:'#workspace',key:'Tab'},axe,...(baseline?{baseline}:{})};
        const file=path.join(browserRoot,name+'.json');fs.writeFileSync(file,JSON.stringify(manifest,null,2)+'\n',{flag:'wx',mode:0o600});
        const report=await run(file,path.join(browserRoot,name),{allowExecute:true});return report;
      }
      const bad=await sample('before','bad'),good=await sample('after','good');
      assert.equal(bad.status,'fail',browser+' intentionally bad fixture must fail');assert.equal(bad.checks.layout.status,'fail');assert.equal(bad.checks.input_height.status,'fail');assert.equal(bad.checks.keyboard.status,'fail');
      assert.equal(good.status,'pass',browser+' fixed fixture must pass');assert.equal(good.checks.layout.status,'pass');assert.equal(good.checks.input_height.status,'pass');assert.equal(good.checks.keyboard.status,'pass');
      if(axe){assert.equal(bad.checks.accessibility.status,'fail');assert.equal(good.checks.accessibility.status,'pass')}
      if(diff){
        const same=await sample('approved-baseline-recheck','good','after/actual.png');
        const changed=await sample('regression-diff','bad','after/actual.png');
        assert.equal(same.checks.baseline.status,'pass');assert.equal(same.checks.baseline.changed_pixels,0);
        assert.equal(changed.checks.baseline.status,'fail');assert.ok(changed.checks.baseline.changed_pixels>0);
        results.push({browser,match_pixels:same.checks.baseline.changed_pixels,changed_pixels:changed.checks.baseline.changed_pixels});
      }
      results.push({browser,before:bad.status,after:good.status,overflow_before:bad.checks.layout.overflow_px,overflow_after:good.checks.layout.overflow_px,input_before:bad.checks.input_height.smallest_height,input_after:good.checks.input_height.smallest_height,keyboard_before:bad.checks.keyboard.status,keyboard_after:good.checks.keyboard.status,axe:good.checks.accessibility.status});
    }
    fs.writeFileSync(path.join(out,'demo-results.json'),JSON.stringify(results,null,2)+'\n',{flag:'wx',mode:0o600});
    console.log(JSON.stringify(results,null,2));
  }finally{await new Promise(resolve=>server.close(resolve))}
}
if(require.main===module)main().catch(e=>{console.error(e.message);process.exitCode=2});
module.exports={fixture};
