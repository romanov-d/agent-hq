'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const os=require('node:os');
const path=require('node:path');
const http=require('node:http');
const {validate,run,parseArgs,VisualProofError}=require('../toolchain/visual-proof.cjs');
const {fixture}=require('../demo/visual_proof_demo.cjs');
const spec={schema:1,url:'http://127.0.0.1:12345/test#screen',browser:'chromium',width:390,height:844,theme:'light'};
const root=()=>fs.mkdtempSync(path.join(os.tmpdir(),'agenthq-visual-proof-test-'));
function manifest(dir,value){const f=path.join(dir,'manifest.json');fs.writeFileSync(f,JSON.stringify(value),{flag:'wx',mode:0o600});return f;}
let playwrightAvailable=false;
try{require.resolve(process.env.PLAYWRIGHT_MODULE||'playwright');playwrightAvailable=true}catch{}

function listen(handler){const server=http.createServer(handler);return new Promise((resolve,reject)=>{server.once('error',reject);server.listen(0,'127.0.0.1',()=>resolve(server))})}
const stop=server=>new Promise(resolve=>server.close(resolve));

test('manifest validation fails closed on arbitrary URL, size, browser and keyboard action',()=>{
  assert.equal(validate(spec).min_input_height,40);assert.equal(validate({...spec,width:1440}).min_input_height,32);
  for(const url of ['https://example.invalid/','http://localhost:3000/','http://127.0.0.1:1234/x?token=secret','http://127.0.0.1:1234@127.0.0.1:5678/','http://127.0.0.1/','http://127.0.0.1:80/','file:///etc/passwd','http://127.0.0.1:1234/https://a.example'])assert.throws(()=>validate({...spec,url}),VisualProofError);
  for(const change of [{width:319},{height:2000},{browser:'firefox'},{theme:'auto'},{min_input_height:0},{extra:true},{axe:'yes'},{keyboard:{start:'#x',expected:'#y',key:'Enter'}},{schema:2}])assert.throws(()=>validate({...spec,...change}),VisualProofError);
});
test('explicit opt-in is required before reading manifest or writing any output',async()=>{
  const dir=root();try{const out=path.join(dir,'report');await assert.rejects(run(path.join(dir,'missing'),out,{allowExecute:false}),VisualProofError);assert.equal(fs.existsSync(out),false)}finally{fs.rmSync(dir,{recursive:true,force:true})}
});
test('invalid manifest does not create output or launch browser',async()=>{
  const dir=root();try{const out=path.join(dir,'report');const file=manifest(dir,{...spec,url:'https://example.invalid/'});await assert.rejects(run(file,out,{allowExecute:true}),VisualProofError);assert.equal(fs.existsSync(out),false)}finally{fs.rmSync(dir,{recursive:true,force:true})}
});
test('CLI rejects repeated or unknown flags',()=>{
  assert.deepEqual(parseArgs(['--manifest','x','--output','y','--allow-execute']),{manifest:'x',output:'y',allowExecute:true});
  for(const args of [['--manifest','x','--output','y','--allow-execute','--allow-execute'],['--output','y'],['--manifest','x','--output','y','--unknown']])assert.throws(()=>parseArgs(args),VisualProofError)
});
test('actual Chromium evidence: trusted fixture pass, no overwrite, sanitized error and request guard',{skip:!playwrightAvailable},async()=>{
  const dir=root();let sink,server,sinkHits=0,localWrites=0;
  try{
    sink=await listen((req,res)=>{sinkHits++;res.writeHead(204);res.end()});sink.on('upgrade',(req,socket)=>{sinkHits++;socket.destroy()});
    const other='http://127.0.0.1:'+sink.address().port;
    server=await listen((req,res)=>{
      if(req.method!=='GET'){localWrites++;res.writeHead(204);res.end();return}
      if(req.url==='/favicon.ico'){res.writeHead(204);res.end();return}
      if(req.url==='/redirect'){res.writeHead(302,{Location:other+'/redirected'});res.end();return}
      if(req.url==='/guard'){
        res.writeHead(200,{'Content-Type':'text/html'});res.end(`<!doctype html><html lang="en"><title>Guard</title><body><main><h1>Guarded page</h1><img src="${other}/image"><img src="/redirect"><script>fetch('/write',{method:'POST'}).catch(()=>{});new WebSocket('${other.replace('http:','ws:')}/socket');throw new Error('PRIVATE_CONSOLE_MARKER')</script></main></body></html>`);return;
      }
      res.writeHead(200,{'Content-Type':'text/html'});res.end(fixture(false));
    });
    const local='http://127.0.0.1:'+server.address().port;
    const file=manifest(dir,{...spec,url:local+'/fixture',keyboard:{start:'#name',expected:'#workspace',key:'Tab'}}),out=path.join(dir,'capture');
    const good=await run(file,out,{allowExecute:true});assert.equal(good.status,'pass');assert.equal(good.checks.input_height.smallest_height,44);assert.equal(good.checks.layout.overflow_px,0);assert.equal(good.checks.keyboard.status,'pass');assert.match(good.document_sha256,/^[a-f0-9]{64}$/);assert.match(good.screenshot.sha256,/^[a-f0-9]{64}$/);
    const original=fs.readFileSync(path.join(out,'actual.png'));await assert.rejects(run(file,out,{allowExecute:true}));assert.deepEqual(fs.readFileSync(path.join(out,'actual.png')),original);
    const guard=path.join(dir,'guard.json');fs.writeFileSync(guard,JSON.stringify({...spec,url:local+'/guard'}));const guardOut=path.join(dir,'guard');const bad=await run(guard,guardOut,{allowExecute:true});
    assert.equal(bad.status,'fail');assert.ok(bad.checks.browser_errors.blocked>=3);assert.ok(bad.checks.browser_errors.page_errors>=1);assert.equal(sinkHits,0);assert.equal(localWrites,0);
    assert.equal(fs.readFileSync(path.join(guardOut,'report.json'),'utf8').includes('PRIVATE_CONSOLE_MARKER'),false);
  }finally{if(server)await stop(server);if(sink)await stop(sink);fs.rmSync(dir,{recursive:true,force:true})}
});
