const assert = require('node:assert/strict');
const fs = require('node:fs');
const test = require('node:test');
const vm = require('node:vm');
const path = require('node:path');
const source = name => fs.readFileSync(path.join(__dirname, '../src/lib', name), 'utf8');
const consoleSource = source('Console.svelte');
const expression = name => consoleSource.match(new RegExp('\\$: ' + name + ' = ([^\\n]+);'))[1].replace(' as const', '');
function access(isOwner, isPlatform) {
  const context = {isOwner, isPlatform, mayOpenScreen: () => true};
  context.mayControlChannels = vm.runInNewContext(expression('mayControlChannels'), context);
  return {controls: context.mayControlChannels, tests: Array.from(vm.runInNewContext(expression('testableChannels'), context))};
}
test('customer channel previews and pause controls belong to business owners', () => {
  assert.deepEqual(access(true, false), {controls: true, tests: ['chat','whatsapp','phone','email']});
  assert.deepEqual(access(false, false), {controls: false, tests: ['chat']});
});
test('platform operators may preview calls but not other channels or controls', () => {
  for (const owner of [true, false]) assert.deepEqual(access(owner, true), {controls: false, tests: ['chat','phone']});
});
test('channel pages and the overview use those permissions', () => {
  assert.match(consoleSource, /canTest=\{testableChannels\.includes\(channel\)\} showControls=\{mayControlChannels&&canEditWidget\}/);
  assert.match(consoleSource, /testChannels=\{testableChannels\}/);
  const page = source('ChannelPage.svelte');
  assert.match(page, /\{#if showControls\}/);
  assert.match(page, /\{#if testOpened&&canTest\}/);
});
