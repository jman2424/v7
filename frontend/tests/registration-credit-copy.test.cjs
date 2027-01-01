const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');

test('apply and onboarding copy includes monthly AI credit, the trial amount and extra credit', () => {
  const source = fs.readFileSync(path.join(__dirname, '../src/lib/Registration.svelte'), 'utf8');
  assert.doesNotMatch(source, /AI credit for paid replies is separate/);
  assert.match(source, /Each plan includes monthly AI credit, and extra credit can be bought. Eligible new businesses get a 14-day trial with £1 of trial credit/);
});

test('apply and onboarding copy matches the homepage FAQ auto-screening wording', () => {
  const source = fs.readFileSync(path.join(__dirname, '../src/lib/Registration.svelte'), 'utf8');
  assert.match(source, /Eligible businesses can be approved automatically when auto-screening is enabled; others wait for a personal review/);
  assert.doesNotMatch(source, /Eligible businesses can be approved automatically; others wait for a personal review/);
});
