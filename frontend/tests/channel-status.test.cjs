const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const test=require('node:test');
const ts=require('../node_modules/typescript');
const scope={exports:{}};
vm.runInNewContext(ts.transpileModule(fs.readFileSync(path.join(__dirname,'../src/lib/channelStatus.ts'),'utf8'),{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS}}).outputText,scope);
const {hubStatus,whatsappStatus,websiteStatus}=scope.exports;
const on={enabled:true,mode:'automatic',privacy_confirmed:true}, ready={configured:true,in_plan:true};
test('phone and email name exactly one next step, in the order an owner can act on it',()=>{
  const next=(settings,readiness,granted,worker)=>{const row=hubStatus('phone',{...on,...settings},{...ready,...readiness},granted,worker);return [row.state,row.pane];};
  assert.deepEqual(next({enabled:false},{in_plan:false,configured:false},false,false),['setup','billing']);
  assert.deepEqual(next({enabled:false},{configured:false},false,false),['setup','setup']);
  assert.deepEqual(next({},{},false,true),['waiting',null]);
  assert.deepEqual(next({},{},true,false),['waiting',null]);
  assert.deepEqual(next({privacy_confirmed:false},{},true,true),['setup','settings']);
  assert.deepEqual(next({enabled:false},{},true,true),['setup','settings']);
  assert.deepEqual(next({},{},true,true),['live',null]);
});
test('a paused channel is never shown as live',()=>{
  assert.equal(hubStatus('email',on,ready,true,true,false).state,'paused');
  assert.equal(websiteStatus(['https://shop.example.test'],'shutdown').state,'paused');
  assert.equal(websiteStatus(['https://shop.example.test']).state,'live');
  assert.equal(websiteStatus([]).pane,'install');
});
test('WhatsApp needs a plan, a number and a finished connection before it is live',()=>{
  const value=(recipients,extra={})=>({ready:true,tenant_active:true,subscription_enabled:true,setup:{public_https:true},providers:{meta:{configured:true,recipients},twilio:{configured:false,recipients:[]}},...extra});
  assert.equal(whatsappStatus(value(['123'])).state,'live');
  assert.equal(whatsappStatus(value(['123']),false).state,'paused');
  assert.equal(whatsappStatus(value([])).pane,'setup');
  assert.equal(whatsappStatus(value(['123'],{ready:false})).state,'waiting');
  assert.equal(whatsappStatus(value(['123'],{setup:{public_https:false}})).state,'waiting');
  assert.equal(whatsappStatus(value(['123'],{subscription_enabled:false})).pane,'billing');
});

test('inactive workspaces and existing routes do not look ready to activate',()=>{
  const inactive=hubStatus('phone',on,{...ready,checks:{business_active:false}},true,true);
  assert.equal(inactive.pane,'billing');
  const routed=hubStatus('phone',on,{configured:false,recipients:['+447700900123']},true,true);
  assert.equal(routed.state,'waiting');
  assert.doesNotMatch(routed.next,/connect your phone number/i);
  assert.equal(websiteStatus(['https://shop.example.test']).title,'Website approved');
  assert.equal(hubStatus('phone',on,ready,true,true).title,'Configured');
});
