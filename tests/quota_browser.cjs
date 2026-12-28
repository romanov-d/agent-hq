/* Quota presentation: disposable HTTP fixture. HQ_REAL_QUOTA=1 is an
 * optional owner-authorized live account read, never used in default tests.
 */
const {chromium,webkit}=require('playwright'),assert=require('node:assert/strict'),
  fs=require('fs'),os=require('os'),path=require('path'),cp=require('child_process'),readline=require('readline');
(async()=>{for(const api of [chromium,webkit]){
 const root=fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(),'hq-quota-test-')));
 const env={PATH:process.env.PATH||'/usr/bin:/bin',HOME:root,CODEX_HOME:root+'/codex',CLAUDE_CONFIG_DIR:root+'/claude',
 AGENTHQ_DB:root+'/db',AGENTHQ_CODEX_LIMITS:'1',AGENTHQ_CLAUDE_LIMITS:'0',PYTHONDONTWRITEBYTECODE:'1'};
 const live=process.env.HQ_REAL_QUOTA==='1';
 if(live){env.HOME=process.env.HOME;delete env.CODEX_HOME;delete env.CLAUDE_CONFIG_DIR}
 const py=process.env.PYTHON||'python3';
 const fixture=String.raw`
from agenthq import server,quota_rpc,limit_setup
import os,time
if not os.environ.get('HQ_LIVE'):
  mode=os.environ['HQ_MODE']
  def mock(now):
    if mode=='missing':return []
    stamp=int(now-1200) if mode=='stale' else int(now)
    values={'full':(0,1),'low':(99,100),'mid':(65,20),'stale':(30,55)}[mode]
    return [dict(provider='Codex',minutes=m,used=u,observed=stamp,reset=int(now+3600),source='codex_app_server') for m,u in zip((300,10080),values)]
  quota_rpc.cached=mock
  limit_setup.status=lambda:{'codex':{'detected':True,'connected':True,'managed':True},'claude':{'detected':False,'connected':False,'managed':False}}
s=server.ThreadingHTTPServer(('127.0.0.1',0),server.Handler);print(s.server_port);s.serve_forever()
`;
 const cases=[
   ['full',['100%','99%'],'green','99 1'],
   ['low',['1%','0%'],'red','0 100'],
   ['mid',['35%','80%'],'amber','35 65'],
   ['stale',['70%*','45%*'],'neutral',null],
   ['missing',['—','—'],'neutral',null]];
 let browser;
 try{
  browser=await api.launch();
  for(const [mode,expected,color,dash] of (live?[['live',null,null,null]]:cases)){
   const proc=cp.spawn(py,['-u','-c',fixture],{env:{...env,HQ_MODE:mode,...(live?{HQ_LIVE:'1'}:{})},stdio:['ignore','pipe','inherit']});
   try{
    const url='http://127.0.0.1:'+(await readline.createInterface({input:proc.stdout})[Symbol.asyncIterator]().next()).value;
    const page=await browser.newPage({viewport:{width:1080,height:790},colorScheme:api===chromium?'dark':'light'});
    await page.addInitScript(()=>localStorage.setItem('agent-hq.onboarding.2','1'));
    page.setDefaultTimeout(20000);
    await page.goto(url);
    const tile=page.locator('#limit-tile'), codex=tile.locator('.limit-line').first(),claude=tile.locator('.limit-line').last();
    await tile.getByText('Not detected',{exact:true}).waitFor();
    assert.match(await tile.getAttribute('aria-label'),/^Remaining usage limits/);
    assert.equal(await tile.locator('.limit-line').count(),2);
    assert.equal(await claude.locator('svg.limit-ring-neutral').count(),1);
    assert.equal(await codex.locator('.limit-ring').evaluate(e=>e.nextElementSibling.tagName.toLowerCase()),'svg');
    if(live){
      const rows=await(await page.request.get(url+'/api/limits',{headers:{'X-AgentHQ':'1'}})).json();
      const reported=rows.filter(r=>r.source==='codex_app_server');
      assert.equal(reported.length,2);
      for(const row of reported)await tile.getByText((Math.round((100-row.used)*10)/10)+'%',{exact:true}).first().waitFor();
    }else{
      assert.deepEqual(await codex.locator('.limit-window b').allTextContents(),expected);
      assert.equal(await codex.locator('.limit-ring-'+color).count(),1);
      const arc=codex.locator('.limit-ring-value');
      if(dash!==null)assert.equal(await arc.getAttribute('stroke-dasharray'),dash);
      else assert.equal(await arc.count(),0);
      if(mode==='low')assert.match(await codex.locator('.limit-window').first().getAttribute('title'),/1% remaining.*Resets/);
      if(mode==='stale')assert.match(await codex.locator('.limit-window').first().getAttribute('title'),/stale.*70% remaining/);
    }
    const bounds=await codex.evaluate(el=>({width:el.getBoundingClientRect().width,scroll:el.scrollWidth}));
    assert.ok(bounds.scroll<=Math.ceil(bounds.width)+1,'quota row overflows sidebar');
    if(process.env.HQ_QUOTA_SCREEN&&!live)await tile.screenshot({path:process.env.HQ_QUOTA_SCREEN+'/quota-'+api.name()+'-'+mode+'.png'});
    await tile.click();
    await page.getByText(/Percentages show the amount remaining/).waitFor();
    if(mode==='low')await page.getByText(/1% remaining.*Resets/).first().waitFor();
    if(mode==='stale')await page.getByText('Connected · Last known usage is stale',{exact:true}).waitFor();
    if(mode!=='missing')await page.getByText(/Account read/).first().waitFor();
    await page.close();
    console.log(api.name(),mode,'remaining quota / ring / tooltip / layout PASS');
   }finally{proc.kill()}
  }
 }finally{await browser?.close();fs.rmSync(root,{recursive:true,force:true})}
}})().catch(e=>{console.error(e);process.exit(1)});
