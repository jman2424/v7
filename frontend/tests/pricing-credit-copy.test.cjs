const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');

function read(name) {
  return fs.readFileSync(path.join(__dirname, '../src/lib', name), 'utf8');
}

test('approved application copy includes monthly AI credit and does not promise a trial', () => {
  const source = read('BusinessApplication.svelte');
  assert.match(source, /Each paid month includes AI credit for the plan/);
  assert.doesNotMatch(source, /AI usage credit is separate/);
  assert.doesNotMatch(source, /14-day trial/);
});

test('API usage model-change copy charges current plans against included credit', () => {
  const source = read('ApiUsage.svelte');
  assert.match(source, /included monthly AI credit/);
  assert.match(source, /Complimentary access still uses a separate AI credit balance/);
  assert.match(source, /Older approved API charges keep their existing billing/);
  assert.doesNotMatch(source, /billed separately from your platform subscription/);
});

test('billing overview no longer says AI processing is funded separately from the subscription', () => {
  const source = read('BillingOverview.svelte');
  assert.match(source, /Current paid plans include monthly AI credit/);
  assert.doesNotMatch(source, /AI processing is funded separately from your subscription/);
});
