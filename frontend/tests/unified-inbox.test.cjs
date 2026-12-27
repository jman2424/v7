const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const ts=require('typescript');
const lib=path.join(__dirname,'../src/lib');
const source=name=>fs.readFileSync(path.join(lib,name),'utf8');
function load(name){
  const exports={};
  new Function('exports','require',ts.transpileModule(source(name+'.ts'),{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText)(exports,spec=>load(spec.replace('./','')));
  return exports;
}
const inbox=load('conversationInbox'), phone=load('phoneTakeover');
const thread=(ref,latest_utc,extra={})=>({ref,latest_utc,channel:'web',contact:'',title:'',preview:'',preview_from:'',status:'replied',attention:false,count:1,has_transcript:true,...extra});

test('new activity rises to the top and never drops or repeats older conversations',()=>{
  const loaded=[thread('a','2026-01-03T00:00:00Z'),thread('b','2026-01-02T00:00:00Z'),thread('c','2026-01-01T00:00:00Z')];
  const merged=inbox.mergeThreads(loaded,[thread('c','2026-01-04T00:00:00Z',{preview:'New'}),thread('a','2026-01-03T00:00:00Z')]);
  assert.deepEqual(merged.map(item=>item.ref),['c','a','b']);
  assert.equal(merged[0].preview,'New');
});

test('a call without words is explained, never presented as a transcript',()=>{
  for(const status of ['no_transcript','no_speech','in_progress']){
    const call=thread('a','2026-01-01T00:00:00Z',{channel:'phone',status,has_transcript:false,count:0});
    assert.equal(inbox.threadPreview(call),'');
    assert.equal(inbox.threadTitle(call),'Phone call');
    assert.match(inbox.transcriptGap(status).title,/^No /);
  }
  const held=thread('b','2026-01-01T00:00:00Z',{channel:'phone',status:'review'});
  assert.equal(inbox.threadPreview(held),'No transcript for this call');
  assert.equal(inbox.threadTitle(held),'Caller, number withheld');
  assert.match(inbox.messageEvidence({state:'playback_requested'},'phone'),/cannot confirm the caller heard/);
  assert.equal(inbox.threadStatus('playback_requested').label,'Playback unconfirmed');
  assert.match(inbox.messageEvidence({state:'draft'},'phone'),/Not recorded as played/);
  assert.match(inbox.messageEvidence({state:'draft'},'email'),/Not sent/);
  assert.equal(inbox.speakerName({event_type:'draft'},'email'),'AI draft');
  assert.equal(inbox.threadStatus('constructor').label,'Status unknown');
});

test('the phone shortcut always says why nothing was taken over',()=>{
  const now=Date.parse('2026-01-01T10:05:00Z'), base={phone:'on',calls:[],takeover:{available:false,reason:'not_supported'},team_number:true};
  const call={ref:null,started_utc:'2026-01-01T10:03:00Z',with_team:false};
  assert.equal(phone.phoneCallState(base,false,now).title,'No active phone call');
  assert.equal(phone.phoneCallState({...base,phone:'off'},false,now).title,'Phone answering is off');
  assert.equal(phone.phoneCallState(undefined,true,now).title,'Call status is unavailable');
  const live=phone.phoneCallState({...base,calls:[call]},false,now);
  assert.ok(live.live);
  assert.match(live.detail,/2 min ago.*cannot take over.*press 0/);
  assert.doesNotMatch(phone.phoneCallState({...base,team_number:false,calls:[call]},false,now).detail,/press 0/);
  assert.match(phone.phoneCallState({...base,calls:[{...call,with_team:true}]},false,now).detail,/transfer was requested/);
  for(const state of [live,phone.phoneCallState(base,false,now),phone.phoneCallState(undefined,false,now)])assert.ok(state.refusal);
  const strip=source('PhoneTakeover.svelte');
  assert.match(strip,/aria-disabled="true".*>Take over phone call</);
  assert.match(strip,/X-CSRF-Token/);
  assert.match(strip,/await receiver.register/);
  assert.match(strip,/Ring team number/);
  assert.match(strip,/Answer in browser/);
});

test('Home keeps its review panel and offers the phone shortcut only to people who may reply',()=>{
  const home=source('WorkspaceHome.svelte');
  assert.match(home,/\{#if may\('conversations\.read'\) && may\('conversations\.reply'\)\}\s*<PhoneTakeover/);
  assert.ok(home.indexOf('<PhoneTakeover')<home.indexOf('class="review-panel"'));
  assert.match(home,/Flagged for review/);
});

test('browser answering needs a document that was loaded at Home',()=>{
  const loaded=path=>phone.loadedForVoice('https://example.test'+path,'/console');
  for(const path of ['/console/','/console/home','/console/home?tenant=A&view=overview','/console/home/','/console/home.html','/console/?next=home'])assert.ok(loaded(path),path);
  for(const path of ['/console/customers?tenant=A','/console/profile','/console/homes'])assert.ok(!loaded(path),path);
});

test('a refused takeover says why and never claims a change',()=>{
  assert.match(phone.refusalText('inactive'),/ended or was already passed on.*Nothing was changed/);
  assert.match(phone.refusalText('unsafe_destination'),/Phone settings/);
  for(const reason of [undefined,'unavailable','constructor'])assert.equal(phone.refusalText(reason),'V7 could not transfer this call. Nothing was changed.');
});

test('a rejected voice key is not reported as a microphone problem',()=>{
  assert.match(phone.voiceErrorText(20101),/rejected the voice key/);
  assert.match(phone.voiceErrorText(31005),/Could not connect/);
  assert.match(phone.voiceErrorText(),/Nothing was changed/);
});

test('a browser call ends only when Twilio closes it',()=>{
  const {EventEmitter}=require('node:events');
  const run=()=>{const call=new EventEmitter(), seen=[];let state='open', clock=1000;call.status=()=>state;
    phone.followCall(call,{connected:()=>seen.push('connected'),reconnecting:()=>seen.push('reconnecting'),ended:text=>seen.push(text)},()=>clock);
    return {call,seen,close:()=>{state='closed';},wait:ms=>{clock+=ms;}};};
  const kept=run();
  kept.call.emit('accept');kept.wait(1500);kept.call.emit('error',{code:31000});
  assert.deepEqual(kept.seen,['connected']);
  kept.call.emit('reconnecting',{code:53405});kept.call.emit('reconnected');kept.wait(500);kept.close();kept.call.emit('disconnect');
  assert.deepEqual(kept.seen,['connected','reconnecting','connected','Browser call ended after 2 seconds.']);
  const lost=run();
  lost.call.emit('accept');lost.wait(2000);lost.close();lost.call.emit('error',{code:53405});lost.call.emit('disconnect');
  assert.deepEqual(lost.seen,['connected','Browser call ended after 2 seconds. Twilio error 53405.']);
  const early=run();early.call.emit('cancel');
  assert.deepEqual(early.seen,['The browser call ended before it connected.']);
});

test('the call keeps the microphone that was already allowed',async()=>{
  const track={readyState:'live'}, first={getAudioTracks:()=>[track]};let opened=0;
  const open=phone.sharedMicrophone(first,async()=>{opened++;return 'again';});
  assert.equal(await open({audio:true}),first);assert.equal(opened,0);
  track.readyState='ended';
  assert.equal(await open({audio:true}),'again');
});
