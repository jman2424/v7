const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');

const page = fs.readFileSync(path.join(__dirname, '../src/lib/ErrorsHealth.svelte'), 'utf8');
const consolePage = fs.readFileSync(path.join(__dirname, '../src/lib/Console.svelte'), 'utf8');

test('platform Errors and health can send a CSRF-protected test email with no recipient field', () => {
  assert.match(page, /\{#if platform\}/);
  assert.match(page, /Send test email/);
  assert.match(page, /\/admin\/api\/platform\/test-email/);
  assert.match(page, /'X-CSRF-Token': csrf/);
  assert.match(page, /JSON\.stringify\(\{\}\)/);
  assert.doesNotMatch(page, /recipient|name="email"|bind:value=\{email\}/);
  assert.match(page, /platform_admin_email_missing/);
  assert.match(page, /error_class/);
  assert.match(consolePage, /loadedErrorsHealth\.default\} \{tenant\} \{csrf\}/);
});
