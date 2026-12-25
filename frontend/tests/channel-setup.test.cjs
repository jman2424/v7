const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const test=require('node:test');
const ts=require('../node_modules/typescript');
const source=fs.readFileSync(path.join(__dirname,'../src/lib/channelSetup.ts'),'utf8');
const scope={exports:{}};
vm.runInNewContext(ts.transpileModule(source,{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS}}).outputText,scope);
const {setupMessage,setupNumber,relatesTo}=scope.exports;

test('one combined request can be tracked from either channel',()=>{
  const message=setupMessage('both',true,'+44 (7700) 900-123','United Kingdom','twilio');
  const row={kind:'setup',message,state:'needs_review'};
  assert.match(message,/Keep existing number: \+447700900123/);
  assert.match(message,/WhatsApp provider: Twilio/);
  assert.ok(['phone','whatsapp','both'].every(key=>relatesTo(row,key)));
  assert.ok(!relatesTo({...row,kind:'billing'},'phone'));
  assert.ok(!relatesTo({...row,message:'Other support request'},'whatsapp'));
});
test('a single outstanding request also blocks a second combined request',()=>{
  for(const channel of ['phone','whatsapp']){
    const row={kind:'setup',message:setupMessage(channel,false,'+447700900000','GB','meta'),state:'needs_review'};
    assert.equal(relatesTo(row,'both'),true);
    assert.equal(relatesTo(row,channel==='phone'?'whatsapp':'phone'),false);
    assert.doesNotMatch(row.message,/4477009/);
    if(channel==='phone')assert.doesNotMatch(row.message,/Meta Cloud/);
  }
});
test('setup accepts international numbers without guessing a country or allowing hidden instructions',()=>{
  assert.equal(setupNumber('0044 7700 900123'),'+447700900123');
  for(const value of ['07700900123','123456789','+44 7700 900123 ext 7','+44\n7700900123',null,{},'+12345678901234567']){
    assert.equal(setupNumber(value),'');
    assert.throws(()=>setupMessage('both',true,value,'UK','meta'));
  }
  assert.throws(()=>setupMessage('phone',false,'','  ','twilio'));
  assert.throws(()=>setupMessage('phone',false,'','UK\nDifferent number','twilio'));
});
