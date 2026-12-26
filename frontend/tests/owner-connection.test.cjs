const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const ts=require('typescript');

const script=fs.readFileSync(path.join(__dirname,'../src/lib/OwnerConnection.svelte'),'utf8')
  .match(/<script lang="ts">([\s\S]*?)<\/script>/)[1];
const tree=ts.createSourceFile('OwnerConnection.ts',script,ts.ScriptTarget.Latest,true);
const source=tree.statements.filter(node=>ts.isFunctionDeclaration(node) ||
  (ts.isVariableStatement(node)&&node.declarationList.declarations.some(d=>d.name.getText(tree)==='help')))
  .map(node=>node.getText(tree)).join('\n');
function harness(channel){
  const requests=[],events=[];
  const context=vm.createContext({channel,AbortController,setTimeout,clearTimeout,setupNumber:s=>s.replace(/ /g,''),
    dispatch:(name,value)=>events.push([name,value]),fetch(url,options){
      let resolve;const promise=new Promise(yes=>resolve=yes);
      requests.push({url,options,respond:(data,ok=true)=>resolve({ok,json:async()=>data})});return promise;
    }});
  vm.runInContext("let state=null,account='',token='',recipient='',error='',notice='',suggested='',disabled=false;"+
    "let busy=false,disposed=false,confirmed=false,removing=false,reuse=false,controller;"+
    "const tenant='ALPHA',csrf='test-csrf',apiPrefix='',email=channel==='email';"+
    ts.transpileModule(source,{compilerOptions:{target:ts.ScriptTarget.ES2022}}).outputText+
    "globalThis.ui={request,enter(ok,reuseAccount=false){confirmed=ok;recipient=email?'help@example.test':'+44 7700 900144';"+
    "account='test-account';token='private-test-only';reuse=reuseAccount;},inspect(){return {token,error,busy,state}}};",context);
  return {ui:context.ui,requests,events};
}

test('provider setup requires confirmation, uses the current business and never puts credentials in URLs',async()=>{
  for(const channel of ['phone','email','whatsapp']){
    const {ui,requests,events}=harness(channel);
    let job=ui.request('read');
    requests[0].respond({channel,revision:'current',connected:false});
    await job;ui.enter(false);await ui.request('connect');
    assert.equal(requests.length,1);
    ui.enter(true,channel==='whatsapp');job=ui.request('connect');
    await ui.request('connect');
    assert.equal(requests.length,2);
    assert.equal(ui.inspect().token,'');
    const request=requests[1];
    assert.equal(request.url,'/admin/api/channel-connections?tenant=ALPHA&channel='+channel);
    assert.equal(request.options.method,'POST');
    assert.equal(request.options.headers['X-CSRF-Token'],'test-csrf');
    const body=JSON.parse(request.options.body);
    assert.equal(body.revision,'current');
    assert.equal(body.confirmed,true);
    assert.equal(body.token,channel==='whatsapp'?undefined:'private-test-only');
    assert.equal(body.account,channel==='phone'?'test-account':undefined);
    request.respond({channel,revision:'new',connected:true});
    await job;
    assert.deepEqual(events,[['change',true]]);
    assert.equal(ui.inspect().state.connected,true);
  }
});

test('failed verification never reflects arbitrary provider errors or shows a connection',async()=>{
  const {ui,requests,events}=harness('email');
  const initial=ui.request('read');
  requests[0].respond({channel:'email',revision:'first',connected:false});await initial;
  ui.enter(true);
  const job=ui.request('connect');
  requests[1].respond({error:'private-test-only'},false);
  await job;
  assert.equal(ui.inspect().state.connected,false);
  assert.equal(ui.inspect().token,'');
  assert.doesNotMatch(ui.inspect().error,/private-test-only/);
  assert.deepEqual(events,[]);
});
