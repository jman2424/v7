const assert = require('node:assert/strict');
const fs = require('node:fs');
const test = require('node:test');
const vm = require('node:vm');
const path = require('node:path');
const source = name => fs.readFileSync(path.join(__dirname, '../src/lib', name), 'utf8');
const consoleSource = source('Console.svelte');
const tools = source('ChannelTools.svelte');
const gate = consoleSource.match(/\{#if ([^\n]+)\}\s*\{#key tenant\+section\}\s*\{#await import\('\.\/ChannelTools\.svelte'\)/)[1];
const controls = consoleSource.match(/this=\{tools\.default\}[^\n]+showControls=\{([^}]+)\}/)[1];
function visible(section, isOwner, isPlatform) {
  const context = {section, isOwner, isPlatform, isWidgetSection: value => value === 'website'};
  const shown = vm.runInNewContext(gate, context);
  return [shown, shown && vm.runInNewContext(controls, context)];
}
test('phone tester is visible to owners and platform operators, not staff', () => {
  assert.deepEqual(visible('phone', true, false), [true, true]);
  assert.deepEqual(visible('phone', false, true), [true, false]);
  assert.deepEqual(visible('phone', true, true), [true, false]);
  assert.deepEqual(visible('phone', false, false), [false, false]);
});
test('platform access does not expose other previews or controls', () => {
  for (const section of ['email','whatsapp-qr','website']) {
    assert.deepEqual(visible(section, false, true), [false, false]);
    assert.deepEqual(visible(section, true, false), [true, true]);
  }
  assert.match(tools, /onMount\(\(\)=>\{if\(showControls\) void update\(\)\}\)/);
  assert.match(tools, /\{#if showControls && state\}/);
  assert.match(tools, /<details open=\{channel==='phone'\}>\s*<summary>Test Assistant/);
});
