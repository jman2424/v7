const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const test = require('node:test');
const ts = require('../node_modules/typescript');
const source = fs.readFileSync(path.join(__dirname, '../src/lib/WhatsAppConnection.svelte'), 'utf8');
const script = source.match(/<script lang="ts">([\s\S]*?)<\/script>/)[1];
const tree = ts.createSourceFile('WhatsAppConnection.ts', script, ts.ScriptTarget.Latest, true);
const functions = ts.transpileModule(tree.statements.filter(ts.isFunctionDeclaration).map(node => node.getText(tree)).join('\n'), {compilerOptions: {target: ts.ScriptTarget.ES2022}}).outputText;
function harness() {
  const requests = [];
  const context = vm.createContext({AbortController, setTimeout, clearTimeout, fetch(url, options) {
    let resolve;
    const promise = new Promise(done => resolve = done);
    requests.push({url, options, resolve});
    return promise;
  }});
  vm.runInContext(`let tenant='ALPHA',apiPrefix='',controller,busy=false,error='',copied='',status=null,providerChosen=false,provider='meta',disposed=false,lastCheck=0;
    ${functions}
    globalThis.subject={load,chooseProvider,assignedNumbers,provider(){return provider;},abort(){controller.abort();},dispose(){disposed=true;controller?.abort();},state(){return {status,error};}};`, context);
  return {subject: context.subject, requests};
}
const configuration = {providers: {meta: {configured: true, enabled: true}, twilio: {configured: false}}};
test('WhatsApp setup discards another company response', async () => {
  const {subject, requests} = harness();
  const pending = subject.load();
  assert.equal(requests[0].url, '/admin/api/integrations?tenant=ALPHA');
  assert.equal(requests[0].options.credentials, 'same-origin');
  requests[0].resolve({ok: true, json: async () => ({tenant: 'BETA', whatsapp: configuration})});
  await pending;
  assert.equal(subject.state().status, null);
  assert.ok(subject.state().error);
});
test('WhatsApp setup accepts its company and discards an aborted late response', async () => {
  const {subject, requests} = harness();
  let pending = subject.load();
  requests[0].resolve({ok: true, json: async () => ({tenant: 'ALPHA', whatsapp: configuration})});
  await pending;
  assert.equal(subject.state().status, configuration);
  pending = subject.load();
  subject.abort();
  requests[1].resolve({ok: true, json: async () => ({tenant: 'ALPHA', whatsapp: {...configuration, changed: true}})});
  await pending;
  assert.equal(subject.state().status, configuration);
});
test('leaving WhatsApp suppresses late errors and prevents new requests', async () => {
  const {subject, requests} = harness();
  const pending = subject.load();
  subject.dispose();
  requests[0].resolve({ok: false, status: 401});
  await pending;
  await subject.load();
  assert.equal(subject.state().error, '');
  assert.equal(requests.length, 1);
});
test('network error details are replaced with a safe translatable message', async () => {
  const {subject, requests} = harness();
  const pending = subject.load();
  requests[0].resolve({ok: true, json: async () => {throw new Error('private server details');}});
  await pending;
  assert.equal(subject.state().error, 'Could not load WhatsApp setup. Try refreshing.');
});

test('an assigned sender wins over an empty default, but refresh respects a manual provider choice', async () => {
  const {subject,requests}=harness();
  const whatsapp={providers:{
    meta:{enabled:true,configured:false,recipients:[]},
    twilio:{enabled:true,configured:false,recipients:['447700900222']},
  }};
  const refresh=async()=>{
    const pending=subject.load();
    const request=requests.at(-1);
    assert.equal(request.options.cache,'no-store');
    request.resolve({ok:true,json:async()=>({tenant:'ALPHA',whatsapp})});
    await pending;
  };
  await refresh();
  assert.equal(subject.provider(),'twilio');
  subject.chooseProvider('meta');
  await refresh();
  assert.equal(subject.provider(),'meta');
  assert.ok(source.indexOf('aria-pressed={provider') < source.indexOf('<SupportRequests'));
});

test('only valid configured Twilio senders can be suggested for a QR, never numeric Meta IDs',()=>{
  const {subject}=harness();
  const whatsapp={ready:true,setup:{public_https:true},providers:{
    meta:{enabled:true,configured:true,recipients:['123456789012345']},
    twilio:{enabled:true,configured:true,recipients:['447700900321','123456789012345','01234567890','not-a-number','44555']},
  }};
  const suggestions=()=>Array.from(subject.assignedNumbers(whatsapp));
  assert.deepEqual(suggestions(),['+447700900321']);
  for (const [obj,key] of [[whatsapp,'ready'],[whatsapp.setup,'public_https'],[whatsapp.providers.twilio,'configured'],[whatsapp.providers.twilio,'enabled']]) {
    obj[key]=false;
    assert.deepEqual(suggestions(),[]);
    obj[key]=true;
  }
  const qr=fs.readFileSync(path.join(__dirname,'../src/lib/WhatsAppQr.svelte'),'utf8');
  assert.match(qr,/chosenSender && !whatsappSenders.includes\(chosenSender\)/);
  assert.match(qr,/on:click=\{\(\)=>useSender\(number\)\}/);
  assert.match(qr,/on:submit\|preventDefault=\{generate\}/);
});

test('setup summary contains only the chosen provider, tenant, routing IDs and public callbacks',()=>{
  const scope=vm.createContext({
    tenant:'ALPHA',provider:'twilio',providerName:'Twilio',
    status:{setup:{webhook_url:'https://demo.example/whatsapp/webhook', status_callback_url:'https://demo.example/whatsapp/status'},billing:{private:'must-stay-private'}},
    selected:{recipients:['447700900222'],secret:'never-copy-this'},
    $t:(key,params={})=>key.replace(/\{(\w+)\}/g,(_,name)=>params[name]),
  });
  vm.runInContext(`${functions}
    copy=value=>globalThis.summary=value;
    copySetup();`,scope);
  assert.match(scope.summary,/ALPHA/);
  assert.match(scope.summary,/Twilio/);
  assert.match(scope.summary,/447700900222/);
  assert.match(scope.summary,/whatsapp\/webhook/);
  assert.match(scope.summary,/whatsapp\/status/);
  assert.doesNotMatch(scope.summary,/never-copy-this|must-stay-private/);
  vm.runInContext("provider='meta';providerName='Meta';copySetup()",scope);
  assert.doesNotMatch(scope.summary,/whatsapp\/status/);
});
