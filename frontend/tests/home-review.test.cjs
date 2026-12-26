const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');

const srcDir = path.join(__dirname, '../src');
const readSrc = (rel) => fs.readFileSync(path.join(srcDir, rel), 'utf8');

const { createRequire } = require('node:module');

function loadHomeReview() {
  // Compile minimal TS syntax to runnable CJS in-memory for pure helper verification.
  const ts = require('typescript');
  const modPath = path.join(srcDir, 'lib/homeReview.ts');
  const waPath = path.join(srcDir, 'lib/workspaceArchitecture.ts');
  const waRequire = createRequire(waPath);
  const compile = (file) =>
    ts.transpileModule(fs.readFileSync(file, 'utf8'), {
      compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 }
    }).outputText;

  const waExports = {};
  new Function('exports', 'require', compile(waPath))(waExports, waRequire);
  const hrExports = {};
  new Function('exports', 'require', compile(modPath))(hrExports, (spec) => {
    if (spec === './workspaceArchitecture') return waExports;
    return waRequire(spec);
  });
  return hrExports;
}

test('buildFlaggedOperations keeps only needs_review, uncertain and failed items with channel review links', () => {
  const { buildFlaggedOperations } = loadHomeReview();
  const items = buildFlaggedOperations(
    [
      { id: '1', channel: 'email', state: 'completed', source_address: 'done@example.com', created: 100 },
      { id: '2', channel: 'email', state: 'needs_review', source_address: 'buyer@example.com', error_code: 'email_human_followup', created: 200, payload: { subject: 'Refund question' } },
      { id: '3', channel: 'phone', state: 'failed', source_address: '+447700900123', error_code: 'call_followup_required', created: 300, payload: { text: 'Need boiler callback' } },
      { id: '4', channel: 'phone', state: 'queued', source_address: '+447700900124', created: 400 }
    ],
    '/console',
    'ACME'
  );
  assert.equal(items.length, 2);
  assert.equal(items[0].title, 'Refund question');
  assert.equal(items[0].badge, 'Needs review');
  assert.ok(items[0].href.includes('view=email') && items[0].href.includes('panel=review'));
  assert.equal(items[1].badge, 'Failed');
  assert.equal(items[1].tone, 'danger');
  assert.ok(items[1].href.includes('view=phone') && items[1].href.includes('panel=review'));
});

test('buildFlaggedApplications surfaces only PENDING_REVIEW and NEEDS_INFORMATION applications', () => {
  const { buildFlaggedApplications } = loadHomeReview();
  const items = buildFlaggedApplications(
    [
      { tenant: 'T1', business_name: 'Oak Bakery', status: 'APPROVED', created: 100 },
      { tenant: 'T2', business_name: 'Harbour Trades', status: 'PENDING_REVIEW', website: 'https://harbour.example', created: 200 },
      { tenant: 'T3', business_name: 'North Clinic', status: 'NEEDS_INFORMATION', created: 250 }
    ],
    '/console',
    'ACME'
  );
  assert.equal(items.length, 2);
  assert.equal(items[0].title, 'Harbour Trades');
  assert.equal(items[0].badge, 'Pending review');
  assert.ok(items[0].href.includes('view=applications'));
  assert.equal(items[1].title, 'North Clinic');
  assert.equal(items[1].badge, 'More info requested');
});

test('buildFlaggedKnowledge and buildFlaggedTakeovers build direct actionable links and sort cleanly', () => {
  const { buildFlaggedKnowledge, buildFlaggedTakeovers, combineFlaggedItems } = loadHomeReview();
  const kb = buildFlaggedKnowledge(
    [
      { code: 'dup_faq', message: 'Two FAQs cover opening hours.', section: 'faqs', severity: 'warning' },
      { code: 'missing_profile', message: 'Add a customer contact method.', section: 'profile', severity: 'error' }
    ],
    '/console',
    'ACME'
  );
  const chats = buildFlaggedTakeovers(
    { all: null, chats: { ref123: { scope: 'chat', mine: true, name: 'Sam', seconds_left: 600 } } },
    '/console',
    'ACME'
  );
  const merged = combineFlaggedItems([kb, chats]);
  assert.equal(merged.length, 3);
  assert.equal(merged[0].category, 'chat');
  assert.equal(merged[1].tone, 'danger');
  assert.ok(merged[1].href.includes('tenant=ACME') && merged[1].href.includes('/business'));
  assert.ok(merged[2].href.includes('tenant=ACME') && merged[2].href.includes('view=answers'));
});

test('WorkspaceHome gates review queue fetches by role/permission and renders Flagged for review panel', () => {
  const home = readSrc('lib/WorkspaceHome.svelte');
  assert.ok(home.includes('Flagged for review'));
  assert.match(home, /isOwner \|\| isPlatform/);
  assert.match(home, /reviewSources\(tenant/);
  assert.match(home, /reviewController/);
});

test('each person only requests the queues they may open, with waiting items first', () => {
  const { reviewSources } = loadHomeReview();
  const none = { operations: false, applications: false, knowledge: false, takeovers: false };
  assert.equal(reviewSources('ACME', none).length, 0);
  assert.deepEqual(Array.from(reviewSources('A&B', { ...none, operations: true }), row => row.path), [
    '/admin/api/business-operations?tenant=A%26B&review=email',
    '/admin/api/business-operations?tenant=A%26B&review=phone'
  ]);
  assert.deepEqual(Array.from(reviewSources('ACME', { ...none, applications: true }), row => row.path), [
    '/business-applications/queue?page=1&status=PENDING_REVIEW',
    '/business-applications/queue?page=1&status=NEEDS_INFORMATION'
  ]);
});

test('a failed check is never reported as all clear', () => {
  const { reviewSummary } = loadHomeReview();
  assert.equal(reviewSummary(0, false), 'All clear');
  assert.equal(reviewSummary(0, true), 'Check incomplete');
  assert.equal(reviewSummary(3, false), '3 to review');
  assert.equal(reviewSummary(3, true), '3+ to review');
});

test('several FAQ issues of the same kind keep distinct list keys', () => {
  const { buildFlaggedKnowledge } = loadHomeReview();
  const items = buildFlaggedKnowledge([
    { code: 'faq_conflict', message: 'Hours differ.', section: 'faqs', severity: 'error' },
    { code: 'faq_conflict', message: 'Prices differ.', section: 'faqs', severity: 'error' }
  ], '/console', 'ACME');
  assert.equal(new Set(items.map(item => item.id)).size, 2);
});
