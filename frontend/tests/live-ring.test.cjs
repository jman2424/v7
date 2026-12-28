const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const { createRequire } = require('node:module');

const srcDir = path.join(__dirname, '../src');
const readSrc = (rel) => fs.readFileSync(path.join(srcDir, rel), 'utf8');

function loadLiveRing() {
  const ts = require('typescript');
  const modPath = path.join(srcDir, 'lib/liveRing.ts');
  const waPath = path.join(srcDir, 'lib/workspaceArchitecture.ts');
  const waRequire = createRequire(waPath);
  const compile = (file) =>
    ts.transpileModule(fs.readFileSync(file, 'utf8'), {
      compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 }
    }).outputText;

  const waExports = {};
  new Function('exports', 'require', compile(waPath))(waExports, waRequire);
  const lrExports = {};
  new Function('exports', 'require', compile(modPath))(lrExports, (spec) => {
    if (spec === './workspaceArchitecture') return waExports;
    return waRequire(spec);
  });
  return lrExports;
}

test('channelLabel and dialStateCopy return clear operator labels and tones', () => {
  const { channelLabel, dialStateCopy } = loadLiveRing();
  assert.equal(channelLabel('phone'), 'Phone call');
  assert.equal(channelLabel('whatsapp'), 'WhatsApp');
  assert.equal(channelLabel('web'), 'Website chat');
  assert.deepEqual(dialStateCopy('ringing_team'), { label: 'Ringing team line', tone: 'ringing' });
  assert.deepEqual(dialStateCopy('ringing_backup'), { label: 'Trying backup number', tone: 'attention' });
  assert.deepEqual(dialStateCopy('missed'), { label: 'No answer — call back', tone: 'attention' });
  assert.deepEqual(dialStateCopy('dashboard_only'), { label: 'Needs a real person', tone: 'ringing' });
});

test('alertTargetHref routes phone alerts to phone review and web/whatsapp alerts to customer messages', () => {
  const { alertTargetHref } = loadLiveRing();
  const phoneUrl = alertTargetHref({ channel: 'phone', action_section: 'phone' }, '/console', 'ACME');
  assert.ok(phoneUrl.includes('/console/channels?') && phoneUrl.includes('view=phone') && phoneUrl.includes('panel=review') && phoneUrl.includes('tenant=ACME'));
  const chatUrl = alertTargetHref({ channel: 'web', action_section: 'conversations' }, '/console', 'ACME');
  assert.ok(chatUrl.includes('/console/customers?') && chatUrl.includes('view=messages') && chatUrl.includes('tenant=ACME'));
});

test('formatElapsed renders readable human intervals', () => {
  const { formatElapsed } = loadLiveRing();
  const now = 1_700_000_000_000;
  assert.equal(formatElapsed(1_700_000_000 - 2, now), 'Just now');
  assert.equal(formatElapsed(1_700_000_000 - 27, now), '27s ago');
  assert.equal(formatElapsed(1_700_000_000 - 185, now), '3m ago');
});

test('LiveRingBanner pauses polling when hidden, uses AbortController, and is mounted in Console', () => {
  const banner = readSrc('lib/LiveRingBanner.svelte');
  const consoleSrc = readSrc('lib/Console.svelte');
  assert.ok(banner.includes('document.hidden'));
  assert.ok(banner.includes('visibilitychange'));
  assert.ok(banner.includes('new AbortController()'));
  assert.ok(banner.includes('/admin/api/live-ring'));
  assert.ok(banner.includes('X-CSRF-Token'));
  assert.ok(banner.includes('role="alert"'));
  assert.ok(consoleSrc.includes("import LiveRingBanner from './LiveRingBanner.svelte'"));
  assert.ok(consoleSrc.includes('<LiveRingBanner'));
});
