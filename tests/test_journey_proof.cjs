const {test}=require('node:test'),assert=require('node:assert/strict');
const {validateJourney,validate,parseArgs}=require('../toolchain/journey-proof.cjs');
const plan=()=>({schema:'agenthq.journey/1',scenario_id:'focus-status-save',entry:'status.html',files:['status.html','status.mjs'],matrix:[{browser:'chromium',width:1280,height:900,theme:'light'}],steps:[{id:'focus-choice',action:'click',target:{role:'radio',name:'Focus'}},{id:'save',action:'click',target:{role:'button',name:'Save status'}},{id:'expect-focus-after-save',action:'expect',target:{role:'status',name:'Current status'},assertion:'text',value:'Current status: Focus'}]});
test('native driver accepts only typed reviewed fixture grammar',()=>{
 const journey=plan(),env={schema:'agenthq.journey.native/1',url:'http://127.0.0.1:12345/status.html',journey,case_id:'chromium-1280x900-light',scenario_sha256:'a'.repeat(64)};
 assert.equal(validateJourney(journey),journey);assert.equal(validate(env).c.browser,'chromium');
 for(const edit of [j=>j.steps[0].action='scroll',j=>j.steps[1].id=j.steps[0].id,j=>j.steps[0].target={selector:'#target'},j=>j.steps.splice(2,1),j=>j.matrix[0].extra=true]){const bad=plan();edit(bad);assert.throws(()=>validateJourney(bad))}
 assert.throws(()=>validate({...env,case_id:'webkit-390x844-light'}));assert.throws(()=>validate({...env,url:'http://127.0.0.1:12345/non-entry.html'}));
 assert.throws(()=>parseArgs(['--manifest','x','--output','y','--extra']));assert.deepEqual(parseArgs(['--manifest','x','--output','y','--allow-execute']),{manifest:'x',output:'y',allowExecute:true});
});
