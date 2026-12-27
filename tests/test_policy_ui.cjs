// Optional offline UI acceptance: PLAYWRIGHT_MODULE=/.../playwright node tests/test_policy_ui.cjs
// Set POLICY_SCREENSHOTS to an existing trusted local directory for two synthetic screenshots.
'use strict';
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const assert = require('node:assert/strict');
const {spawnSync} = require('node:child_process');
const browsers = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const cli = path.resolve(__dirname, '../bin/agent-hq');

(async () => {
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'policy-ui-'));
  const root = fs.realpathSync(temp);
  let count = 0;
  try {
    const file = 'scope-' + 'long-'.repeat(14) + 'path';
    fs.writeFileSync(path.join(root, file), 'synthetic');
    const config = path.join(root, 'config.json'), proposal = path.join(root, 'plan.json');
    const rule = {id:'public-read',effect:'allow',tool:'files',action:'read',cwd_prefix:'.',path_prefix:'.',argv:[]};
    const policy = {schema:1,project:root,rules:[rule]};
    const plan = {schema:1,project:root,tool:'files',action:'read',cwd:'.',path:file,argv:[],
                  expires_at:Math.floor(Date.now()/1000)+600};
    fs.writeFileSync(config,JSON.stringify(policy)); fs.writeFileSync(proposal,JSON.stringify(plan));
    function run(format,extra,expected){
      const p=spawnSync(cli,['policy','explain','--root',root,'--rules',config,'--plan',proposal,
        '--format',format,...extra],{encoding:'utf8',env:{HOME:root, PATH:process.env.PATH,PYTHONDONTWRITEBYTECODE:'1'}});
      assert.equal(p.status,expected,p.stderr); return p.stdout;
    }
    const digest=JSON.parse(run('json',[],1)).digest;
    const cases=[
      ['ask',run('html',[],1),'Needs review','exact_review_required'],
      ['allow',run('html',['--reviewed-digest',digest],0),'Allow','rule_allow'],
      ['stale',run('html',['--reviewed-digest','0'.repeat(64)],2),'Deny','review_digest_mismatch'],
    ];
    rule.effect='deny'; fs.writeFileSync(config,JSON.stringify(policy));
    cases.push(['deny',run('html',[],2),'Deny','rule_deny']);
    fs.writeFileSync(proposal,'{}'); cases.push(['invalid',run('html',[],2),'Deny','invalid_fields']);
    for (const browserName of ['chromium','webkit']) {
      const browser=await browsers[browserName].launch({headless:true});
      try {
        for (const width of [320,390,768,1440]) for (const scheme of ['light','dark']) {
          const page=await browser.newPage({viewport:{width,height:900},colorScheme:scheme,offline:true});
          let requests=0; page.on('request',()=>requests++); const errors=[];page.on('pageerror',e=>errors.push(String(e)));
          try {
            for (const [name,markup,title,reason] of cases){
              await page.setContent(markup);
              assert.match(await page.locator('.out').innerText(),new RegExp(title));
              assert.match(await page.locator('main').innerText(),/not an OS sandbox/);
              assert.equal(await page.locator('script,form,button').count(),0);
              const summary=page.locator('summary'); await summary.focus();await page.keyboard.press('Enter');
              assert.equal(await page.locator('details').evaluate(el=>el.open),true);
              assert.match(await page.locator('details').innerText(),new RegExp(reason));
              if(name!=='invalid')assert.match(await page.locator('main').innerText(),new RegExp(file));
              assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
              assert.equal(errors.length,0); assert.equal(requests,0);
              if(process.env.POLICY_SCREENSHOTS && name==='stale' &&
                  ((width===390 && scheme==='dark' && browserName==='webkit') ||
                   (width===1440 && scheme==='light' && browserName==='chromium'))){
                await page.screenshot({path:path.join(process.env.POLICY_SCREENSHOTS,'policy-'+width+'-'+scheme+'.png'),fullPage:true});
              }
              count++;
            }
          } finally {await page.close();}
        }
      } finally {await browser.close();}
    }
    console.log(count+' real CLI preflight views passed; Chromium+WebKit / 4 widths / 2 themes / 5 cases');
  } finally {fs.rmSync(temp,{recursive:true,force:true});}
})().catch(err=>{console.error(err);process.exitCode=1;});
