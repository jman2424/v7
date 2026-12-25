const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const {stripTypeScriptTypes} = require('node:module');

const source = stripTypeScriptTypes(fs.readFileSync(path.join(__dirname, '../src/lib/lastCompany.ts'), 'utf8'))
  .replace(/export function/g, 'function');

function load(saved, broken = false) {
  const store = new Map(saved ? [['v7.company', saved]] : []);
  const guard = action => (...args) => { if (broken) throw new Error('blocked'); return action(...args); };
  const context = vm.createContext({localStorage: {
    getItem: guard(key => store.get(key) ?? null), setItem: guard((key, value) => store.set(key, value)),
    removeItem: guard(key => store.delete(key))}});
  vm.runInContext(source + ';globalThis.api={openingCompany,rememberCompany}', context);
  return {...context.api, store};
}
// The server gives an administrator's session its default company.
const admin = {roles: ['platform_admin'], tenant: 'EXAMPLE'};
const owner = {roles: ['business_owner'], tenant: 'SHOP'};

test('an administrator returns to the last company, and a link still wins', () => {
  const page = load();
  page.rememberCompany('VERTEX', ['EXAMPLE', 'VERTEX']);
  assert.equal(page.openingCompany(admin, '', 'EXAMPLE'), 'VERTEX');
  assert.equal(page.openingCompany(admin, 'OTHER', 'EXAMPLE'), 'OTHER');
  assert.equal(load().openingCompany(admin, '', 'EXAMPLE'), 'EXAMPLE');
});

test('owners and signed-out visitors never get a saved company', () => {
  const page = load('VERTEX');
  assert.equal(page.openingCompany(owner, '', 'EXAMPLE'), 'SHOP');
  assert.equal(page.openingCompany(null, '', 'EXAMPLE'), 'EXAMPLE');
});

test('a removed company is forgotten and a bad value or blocked storage is ignored', () => {
  const page = load('GONE');
  page.rememberCompany('GONE', []);
  assert.equal(page.store.get('v7.company'), 'GONE');
  page.rememberCompany('GONE', ['EXAMPLE']);
  assert.equal(page.store.has('v7.company'), false);
  assert.equal(load('../bad').openingCompany(admin, '', 'EXAMPLE'), 'EXAMPLE');
  const blocked = load('VERTEX', true);
  blocked.rememberCompany('VERTEX', ['VERTEX']);
  assert.equal(blocked.openingCompany(admin, '', 'EXAMPLE'), 'EXAMPLE');
});
