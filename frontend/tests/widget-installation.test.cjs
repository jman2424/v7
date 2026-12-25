const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const test = require('node:test');
const ts = require('typescript');

const read = name => fs.readFileSync(path.join(__dirname, '../src/lib', name), 'utf8');
const context = {exports: {}, URL};
vm.runInNewContext(ts.transpileModule(read('widgetInstallation.ts'), {
  compilerOptions: {target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS}
}).outputText, context);
const {websiteOrigin, websiteApproval} = context.exports;

test('the profile proposes exactly one HTTPS origin without paths, query strings or fragments', () => {
  assert.equal(websiteOrigin(' https://WWW.Shop.Example:443/contact?ref=home#support '), 'https://www.shop.example');
  assert.equal(websiteOrigin('https://shop.example:8443/items'), 'https://shop.example:8443');
  for (const unsafe of ['', 'no host', 'http://shop.example', '//shop.example',
    'https://*.example', 'https://example.test@other.test', 'https://@other.test',
    'https://shop.example:0', 'https://shop.example:70000', 'https://a.test\\@other.test',
    'https:///host.test', 'https://one.test\nhttps://two.test', 'javascript:alert(1)']) {
    assert.equal(websiteOrigin(unsafe), '', unsafe);
  }
});

test('adding a site preserves existing addresses and unsaved edits until the server confirms approval', () => {
  const saved = ['https://example.test'];
  const draft = 'https://example.test\nhttps://shop.example.test\n';
  const site = 'https://www.example.test/about';
  const suggestion = websiteApproval(site, draft, saved);
  assert.equal(suggestion.canAdd, true);
  assert.equal(suggestion.proposed, draft + 'https://www.example.test');
  const pending = websiteApproval(site, suggestion.proposed, saved);
  assert.equal(pending.canAdd, false);
  assert.equal(pending.changed, true);
  assert.equal(pending.proposed, suggestion.proposed);
  assert.deepEqual(saved, ['https://example.test']);
  const confirmed = websiteApproval(site, pending.proposed, pending.proposed.split('\n'));
  assert.equal(confirmed.changed, false);
  assert.equal(confirmed.canAdd, false);
});

test('profile suggestions distinguish ports and subdomains, prevent duplicates and respect the origin cap', () => {
  const site = 'https://example.test/';
  assert.equal(websiteApproval(site, 'https://EXAMPLE.test:443', []).canAdd, false);
  for (const other of ['https://shop.example.test', 'https://example.test:9443', 'https://example.test.other']) {
    const next = websiteApproval(site, other, [other]);
    assert.equal(next.proposed, other + '\nhttps://example.test');
  }
  const full = Array.from({length: 30}, (_, i) => 'https://site' + i + '.test');
  assert.equal(websiteApproval(site, full.join('\n'), full).canAdd, false);
  assert.equal(websiteApproval('http://example.test', '', []).proposed, '');
});

test('embedded setup uses the existing approval form and only offers quick copy after a confirmed save', () => {
  const implementation = read('Implementation.svelte');
  const parent = read('Console.svelte');
  assert.match(parent, /profileWebsite=\{profile\.website\}/);
  assert.match(parent, /bind:originText(?:=\{originText\})?/);
  assert.match(implementation, /onMount\(\(\) => \{ if \(!savedSetup\) void refresh\(\)/);
  assert.match(implementation, /data = savedSetup \?\? fetched/);
  assert.match(implementation, /canEditWidget && approval.canAdd/);
  assert.match(implementation, /on:click=\{\(\) => originText = approval\.proposed\}/);
  assert.match(implementation, /<slot name="approve" \/>/);
  assert.doesNotMatch(implementation, /method:\s*['"](?:PUT|POST)['"]/);
  assert.match(implementation, /quick && \(widgetSaving \|\| approval.changed \|\| !data\?\.widget\.allowed_origins\.length\)/);
  assert.match(implementation, /sectionHref\(base,'implementation',tenant\)/);
});
