const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const ts=require('../node_modules/typescript');
const test=require('node:test');
function moduleFor(name){
 const source=fs.readFileSync(path.join(__dirname,'../src/lib/'+name+'.ts'),'utf8');
 const compiled=ts.transpileModule(source,{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS,esModuleInterop:true}}).outputText;
 const scope={exports:{},URLSearchParams,require:()=>JSON.parse(fs.readFileSync(path.join(__dirname,'../../service/console_navigation.json'),'utf8'))};
 vm.runInNewContext(compiled,scope);return scope.exports;
}
const architecture=moduleFor('workspaceArchitecture');
test('unsaved form coordination covers tenant changes without storing content or repeating dialogs',()=>{
 const drafts=moduleFor('draftNavigation');let dirty=false;
 const remove=drafts.registerDraft(()=>dirty);
 assert.equal(drafts.hasUnsavedDrafts(),false);dirty=true;assert.equal(drafts.hasUnsavedDrafts(),true);
 assert.equal(drafts.beginDraftPrompt(),true);assert.equal(drafts.beginDraftPrompt(),false);
 drafts.approveDraftNavigation('https://example.test/console/home?tenant=FIRST');
 assert.equal(drafts.navigationApproved('https://example.test/console/home?tenant=FIRST'),true);
 assert.equal(drafts.navigationApproved('https://example.test/console/home?tenant=SECOND'),false);
 drafts.finishDraftPrompt();assert.equal(drafts.navigationApproved('https://example.test/console/home?tenant=FIRST'),false);
 remove();assert.equal(drafts.hasUnsavedDrafts(),false);
});
test('six workspaces retain every legacy capability and tenant context',()=>{
 assert.deepEqual(Array.from(architecture.workspaces.map(item=>item.id)),['home','business','customers','channels','billing','settings']);
 for(const workspace of architecture.workspaces){for(const view of workspace.views){
   const location=architecture.resolveWorkspace(workspace.id,view.id);
   assert.equal(location.section,view.section);
   const url=new URL(architecture.workspaceHref('/console',workspace.id,view.id,'BUSINESS_A'),'https://example.test');
   assert.equal(url.searchParams.get('tenant'),'BUSINESS_A');assert.equal(url.searchParams.get('view'),view.id);
 }}
 assert.equal(architecture.sectionHref('/console','test','FIRST'),'/console/channels?tenant=FIRST&view=website&panel=test');
 assert.equal(architecture.sectionHref('/console','implementation','FIRST'),'/console/channels?tenant=FIRST&view=website&panel=install');
 assert.equal(architecture.resolveWorkspace('operations').panel,'approvals');
 assert.equal(architecture.legacyLocation('platform').workspace,'platform');
 assert.equal(architecture.workspaceAllowed('platform',false),false);
 assert.equal(architecture.workspaceAllowed('platform',true),true);
 assert.equal(architecture.workspaceAllowed('business',false),true);
 assert.equal(architecture.workspaceAllowed('unknown',true),false);
});
test('workspace search offers permitted shortcuts and ranks destination names over descriptions',()=>{
 const {findSections}=moduleFor('sectionSearch');
 const items=[
   {key:'integrations',label:'Integrations',description:'WhatsApp setup',keywords:''},
   {key:'whatsapp-qr',label:'WhatsApp',description:'Connect your number',keywords:'whats app setup'},
   {key:'profile',label:'Business profile',description:'',keywords:''}
 ];
 assert.deepEqual(Array.from(findSections(items,'').map(row=>row.key)),['profile','whatsapp-qr']);
 assert.equal(findSections(items,'WhatsApp setup')[0].key,'whatsapp-qr');
 assert.equal(findSections(items,'whats app setup')[0].key,'whatsapp-qr');
 assert.equal(findSections(items,'statistics').length,0);
});

test('partial title outranks incidental text in workspace search',()=>{
  const {findSections}=moduleFor('sectionSearch');
  const items=[
    {key:'profile',label:'Business profile',description:'Business details',keywords:'contact details'},
    {key:'operations',label:'Business hub',description:'Manage email and phone',keywords:'approvals'},
    {key:'budget',label:'AI Budget',description:'Manage your balance',keywords:'credit'}
  ];
  assert.deepEqual(Array.from(findSections(items,'ai bu'),item=>item.key),['budget']);
});
