const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');

test('apply and onboarding copy includes monthly AI credit, the trial amount and extra credit', () => {
  const source = fs.readFileSync(path.join(__dirname, '../src/lib/Registration.svelte'), 'utf8');
  assert.doesNotMatch(source, /AI credit for paid replies is separate/);
  assert.match(source, /Each plan includes monthly AI credit, the 14-day trial includes £1, and extra credit can be bought/);
});
