const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const test=require('node:test');
const ts=require('../node_modules/typescript');
const source=fs.readFileSync(path.join(__dirname,'../src/lib/BusinessEmailSetup.svelte'),'utf8').match(/<script lang="ts">([\s\S]*?)<\/script>/)[1];
const tree=ts.createSourceFile('Setup.ts',source,ts.ScriptTarget.Latest,true);
const functions=ts.transpileModule(tree.statements.filter(ts.isFunctionDeclaration).map(node=>node.getText(tree)).join('\n'),{compilerOptions:{target:ts.ScriptTarget.ES2022}}).outputText;
function harness(){
  const requests=[];
  const context=vm.createContext({AbortController,setTimeout,clearTimeout,fetch(url,options){
    let resolve;const promise=new Promise(yes=>resolve=yes);requests.push({url,options,resolve});return promise;
  }});
  vm.runInContext(`let dirty=false,savedDraft='';let tenant='ONE',csrf='synthetic-csrf',canManage=true,apiPrefix='';
    let address='',connectedAddress='',provider='hosted_email',revision='',state='not_started',loading=true,busy=false,disposed=false;
    let storageAvailable=false,cleanupCounts=null,forwardTo=[],message='',error=false;const controllers=new Set();
    let linkedByOwner=false,connectionReady=false,senders=[],profileAddress='',connectedProvider='',handlingEnabled=false,inPlan=true,
      lastChecked=0,setup,profileLookup,document={hidden:false},savedMailbox=false;
    ${functions}
    globalThis.subject={load,save,edit(value){address=value;},readOnly(){canManage=false;},
      instructions(){savedMailbox=Boolean(connectedAddress&&address===connectedAddress&&provider===connectedProvider);return forwardingInstructions();},
      resume(edited){dirty=edited;lastChecked=0;recheckOnReturn();},
      dispose(){disposed=true;for(const c of controllers)c.abort();},
      state(){return {address,revision,state,busy,message,error,profileAddress,senders,forwardTo,connectionReady};}};`,context);
  return {subject:context.subject,requests};
}
function respond(request,data,ok=true){request.resolve({ok,json:async()=>data});}
const data={settings:{address:'help@company.example',provider:'google_workspace'},revision:'revision-one',state:'requested',storage_available:false,cleanup_counts:null,forward_to:[]};
test('setup saves only the scoped address and provider with CSRF and revision',async()=>{
  const {subject,requests}=harness();const load=subject.load();respond(requests[0],data);await load;
  assert.equal(requests[0].options.headers['Content-Type'],undefined);
  const save=subject.save();await subject.save();assert.equal(requests.length,2);
  const request=requests[1];assert.equal(request.url,'/admin/api/business-email-setup?tenant=ONE');
  assert.equal(request.options.credentials,'same-origin');assert.equal(request.options.headers['X-CSRF-Token'],'synthetic-csrf');
  assert.deepEqual(JSON.parse(request.options.body),{revision:'revision-one',settings:{address:'help@company.example',provider:'google_workspace',purpose:'support'}});
  respond(request,data);await save;assert.match(subject.state().message,/must verify/);
});
test('leaving a company aborts setup and discards its late response',async()=>{
  const {subject,requests}=harness();const load=subject.load();subject.dispose();
  assert.ok(requests[0].options.signal.aborted);respond(requests[0],data);await load;
  assert.equal(subject.state().address,'');
});
test('read-only users cannot submit setup and provider details are never displayed',async()=>{
  const {subject,requests}=harness();subject.readOnly();await subject.save();assert.equal(requests.length,0);
  const load=subject.load();respond(requests[0],{error:'PRIVATE_SECRET'},false);await load;
  assert.equal(subject.state().error,true);assert.doesNotMatch(subject.state().message,/PRIVATE_SECRET/);
});
const blank={...data,settings:{address:'',provider:'hosted_email'},state:'not_started'};
test('one scoped sender is suggested without saving or treating it as connected',async()=>{
  const {subject,requests}=harness();const load=subject.load();
  respond(requests[0],{...blank,sending_addresses:['mail@company.example']});await load;
  assert.equal(subject.state().address,'mail@company.example');
  assert.equal(subject.state().state,'not_started');assert.equal(subject.state().connectionReady,false);
  assert.equal(requests.length,1);
});
test('multiple routes require a choice and never override a saved mailbox',async()=>{
  for(const value of [data,blank]){
    const {subject,requests}=harness();const load=subject.load();
    respond(requests[0],{...value,sending_addresses:['first@company.example','second@company.example']});await load;
    assert.equal(subject.state().address,value.settings.address);assert.equal(requests.length,1);
  }
});
test('an optional profile read is scoped and cannot overwrite typing or leak across navigation',async()=>{
  for(const leave of [false,true]){
    const {subject,requests}=harness();const load=subject.load();respond(requests[0],blank);await load;
    assert.equal(requests[1].url,'/admin/api/profile?tenant=ONE');
    assert.equal(requests[1].options.credentials,'same-origin');assert.equal(requests[1].options.cache,'no-store');
    subject.edit('typed@company.example');if(leave)subject.dispose();
    respond(requests[1],{email:'info@company.example'});await new Promise(resolve=>setImmediate(resolve));
    assert.equal(subject.state().profileAddress,leave?'':'info@company.example');
    assert.equal(subject.state().address,'typed@company.example');assert.equal(requests.length,2);
  }
});
test('a declined profile read leaves manual setup available and a read-only user never fetches it',async()=>{
  for(const readOnly of [false,true]){
    const {subject,requests}=harness();if(readOnly)subject.readOnly();
    const load=subject.load();respond(requests[0],blank);await load;
    assert.equal(requests.length,readOnly?1:2);
    if(!readOnly){respond(requests[1],{email:'private@company.example'},false);await new Promise(resolve=>setImmediate(resolve));}
    assert.equal(subject.state().profileAddress,'');assert.equal(subject.state().error,false);
  }
});
test('a late profile lookup cannot replace the suggestion after rechecking',async()=>{
  const {subject,requests}=harness();
  const first=subject.load();respond(requests[0],blank);await first;
  const refresh=subject.load();respond(requests[2],blank);await refresh;
  assert.equal(requests[1].options.signal.aborted,true);
  respond(requests[3],{email:'current@company.example'});respond(requests[1],{email:'stale@company.example'});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(subject.state().profileAddress,'current@company.example');
});
test('copyable instructions require one confirmed route for the saved address',async()=>{
  const {subject,requests}=harness();
  for(const fields of [
    {state:'requested',forward_to:['pending@receiver.example']},
    {state:'routing_configured',forward_to:['one@receiver.example','two@receiver.example']},
    {state:'routing_configured',forward_to:['one@receiver.example']},
  ]){
    const load=subject.load();respond(requests.at(-1),{...data,...fields});await load;
    if(fields.state==='requested'||fields.forward_to.length!==1)assert.equal(subject.instructions(),'');
    else assert.match(subject.instructions(),/help@company.example to one@receiver.example.*original sender/);
  }
  subject.edit('edited@company.example');assert.equal(subject.instructions(),'');
});
test('returning from the mail provider rechecks the saved route without a write or discarding edits',async()=>{
  const {subject,requests}=harness();const load=subject.load();respond(requests[0],data);await load;
  subject.resume(true);assert.equal(requests.length,1);
  subject.resume(false);assert.equal(requests.length,2);assert.equal(requests[1].options.method,'GET');
  respond(requests[1],{...data,state:'routing_configured',can_enable:true});await new Promise(resolve=>setImmediate(resolve));
  assert.equal(subject.state().connectionReady,true);
});
