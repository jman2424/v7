const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');

const srcDir = path.join(__dirname, '../src');
const readSrc = (rel) => fs.readFileSync(path.join(srcDir, rel), 'utf8');

test('app.css enforces AA selection/placeholder contrast and flat ruled console panels', () => {
  const css = readSrc('app.css');
  assert.match(css, /::selection\s*\{[^}]*color:\s*var\(--v7-brand-deep\)/);
  assert.match(css, /::placeholder\s*\{[^}]*opacity:\s*1/);
  assert.match(css, /--v7-card-shadow:\s*none;/);
  assert.match(css, /dialog\s*\{[^}]*background:\s*var\(--v7-surface\)/);
});

test('WorkspaceNav uses theme-aware mobile surface and 44px sign-out touch target', () => {
  const nav = readSrc('lib/WorkspaceNav.svelte');
  assert.doesNotMatch(nav, /#fffffff7/i);
  assert.match(nav, /\.mobile-navigation\{[^}]*background:color-mix\(in srgb,var\(--v7-surface\)/);
  assert.match(nav, /\.account-strip button\{[^}]*min-width:44px;min-height:44px/);
  assert.match(nav, /nav>a\.active\{[^}]*background:var\(--v7-mint\);color:var\(--v7-brand-deep\)/);
});

test('WorkspaceHome provides the five-step guided setup checklist with abortable reads', () => {
  const home = readSrc('lib/WorkspaceHome.svelte');
  for (const step of ['Business details', 'Knowledge & FAQs', 'Widget style', 'Test reply', 'Website install']) {
    assert.ok(home.includes(step), 'Expected guided setup step: ' + step);
  }
  assert.match(home, /new AbortController\(\)/);
  assert.match(home, /onDestroy\(\(\)\s*=>\s*setupController\.abort\(\)\)/);
  assert.match(home, /status-pill/);
});

test('Console renders 1-line section subtitles and avoids dark-mode contrast regressions', () => {
  const consoleFile = readSrc('lib/Console.svelte');
  assert.match(consoleFile, /class="workspace-subtitle"/);
  assert.match(consoleFile, /\.agent-starter h3\s*\{[^}]*color:\s*var\(--v7-ink\)/);
  assert.doesNotMatch(consoleFile, /\.agent-starter h3\s*\{[^}]*color:\s*var\(--v7-brand\)/);
  assert.match(consoleFile, /\.metric-grid > div \+ div\s*\{\s*border-inline-start:/);
});
