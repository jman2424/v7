const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const {stripTypeScriptTypes} = require('node:module');

const widgetSource = fs.readFileSync(path.join(__dirname, '../../dashboard/static/js/widget.js'), 'utf8');

/** The real widget with a hand-driven clock, so each poll runs when the test says so. */
function widget(respond, config = {}) {
  const elements = new Map(), timers = [], listeners = {};
  const makeElement = () => ({
    value: '', textContent: '', children: [], dataset: {}, style: {setProperty() {}},
    listeners: {}, classList: {toggle() {}}, setAttribute() {}, focus() {},
    querySelector() { return null; }, replaceChildren() { this.children = []; },
    append(...children) { this.children.push(...children); },
    addEventListener(event, handler) { this.listeners[event] = handler; }
  });
  const document = {
    body: makeElement(), hidden: false, createElement: makeElement,
    addEventListener(event, handler) { listeners[event] = handler; },
    getElementById(id) {
      if (!elements.has(id)) elements.set(id, {...makeElement(), parentElement: {}});
      return elements.get(id);
    }
  };
  const window = {
    __WIDGET__: {tenant: 'TEST', endpoint: '/chat_api', actionsEndpoint: '/chat/actions', deferActions: false, teamUpdatesEndpoint: '/chat/updates', ...config},
    location: {origin: 'https://example.test'}, addEventListener() {}
  };
  window.parent = window;
  const calls = [];
  vm.runInNewContext(widgetSource, {
    window, document, URL, AbortController, crypto: require('node:crypto').webcrypto,
    fetch: async (url, options) => {
      // Booking options load too, but these tests are only about messages.
      if (!options.body) return {status: 503, ok: false, headers: {get: () => ''}};
      const body = JSON.parse(options.body); calls.push({url, body});
      const payload = respond(url, body);
      return {status: payload.status || 200, ok: !payload.status, headers: {get: () => 'application/json'}, json: async () => payload};
    },
    setTimeout: (run, delay) => { timers.push({run, delay}); return timers.length; },
    clearTimeout: id => { if (timers[id - 1]) timers[id - 1].run = null; }
  });
  const get = document.getElementById.bind(document);
  return {
    calls, document, listeners, banner: get('chat-handover'),
    rows: () => get('chat-log').children.map(row => {
      const bubble = row.children.at(-1);
      return [row.className.replace(/^msg ?/, ''), bubble.children[0].textContent];
    }),
    labels: () => get('chat-log').children.filter(row => row.children.length > 1).map(row => row.children[0].textContent),
    submit(text) { get('chat-input').value = text; return get('chat-form').listeners.submit({preventDefault() {}}); },
    waiting: () => timers.filter(timer => timer.run && [0, 4000, 12000].includes(timer.delay)),
    async poll() {
      const [timer] = this.waiting().slice(-1);
      assert.ok(timer, 'a check for new replies should be waiting');
      const run = timer.run; timer.run = null; await run();
    }
  };
}

test('the visitor sees when a person takes over, their labelled replies, and the return of the AI', async () => {
  let next = {mode: 'ai', turn: 0, messages: []};
  const chat = widget(url => url === '/chat_api' ? {reply: 'AI answer', conversation_token: 'token'} : next);
  await chat.submit('Hello');
  assert.equal(chat.waiting().at(-1).delay, 12000);
  next = {mode: 'team', turn: 7, messages: [{id: 1, text: 'Hi, this is Sam'}]};
  await chat.poll();
  assert.equal(chat.waiting().at(-1).delay, 4000);
  assert.equal(chat.banner.hidden, false);
  assert.match(chat.banner.textContent, /A person will reply/);
  assert.deepEqual(chat.labels(), ['Team member · a person']);
  // The same reply is never shown twice, even if the server repeats it.
  await chat.poll();
  assert.equal(chat.calls.at(-1).body.after, 1);
  next = {mode: 'ai', turn: 0, messages: []};
  await chat.poll();
  assert.equal(chat.banner.hidden, true);
  assert.deepEqual(chat.rows().map(row => row[0]), ['msg--me', '', 'msg--activity', 'msg--team', 'msg--activity']);
  assert.match(chat.rows().at(-1)[1], /AI assistant is answering/);
});

test('a message sent while a person has the chat shows one notice, never an AI reply', async () => {
  const chat = widget(url => url === '/chat_api'
    ? {reply: 'Your message has been sent to the team.', conversation_token: 'token', handover: {mode: 'team', turn: 3}}
    : {mode: 'team', turn: 3, messages: []});
  await chat.submit('One');
  await chat.submit('Two');
  assert.deepEqual(chat.rows().map(row => row[0]), ['msg--me', 'msg--activity', 'msg--me']);
});

test('nothing is polled for plans without takeover, before a chat starts, or while hidden', async () => {
  const none = widget(() => ({reply: 'AI answer', conversation_token: 'token'}), {teamUpdatesEndpoint: ''});
  await none.submit('Hello');
  assert.equal(none.waiting().length, 0);
  const chat = widget(() => ({reply: 'AI answer', conversation_token: 'token'}));
  assert.equal(chat.waiting().length, 0);
  await chat.submit('Hello');
  assert.equal(chat.waiting().length, 1);
  chat.document.hidden = true; chat.listeners.visibilitychange();
  assert.equal(chat.waiting().length, 0);
});

test('an expired chat stops checking', async () => {
  const chat = widget(url => url === '/chat_api' ? {reply: 'AI answer', conversation_token: 'token'} : {status: 403});
  await chat.submit('Hello');
  await chat.poll();
  assert.equal(chat.waiting().length, 0);
});

test('console helpers label people, merge live messages once and explain refusals', async () => {
  const source = stripTypeScriptTypes(fs.readFileSync(path.join(__dirname, '../src/lib/takeover.ts'), 'utf8'));
  const {author, duration, failure, sendProblem, withLive} = await import('data:text/javascript,' + encodeURIComponent(source));
  assert.equal(author({event_type: 'msg_out', from_staff: true}), 'Your team');
  assert.equal(author({event_type: 'msg_out'}), 'AI assistant');
  assert.equal(duration(30 * 60), '30 min');
  assert.equal(duration(23 * 3600 + 90), '23 hr 2 min');
  const old = {id: 1, ts_utc: '2026-01-01', event_type: 'msg_in', text: 'Old', channel: 'web'};
  const seen = {id: 2, ts_utc: '2026-01-02', event_type: 'msg_in', text: 'Seen', channel: 'web'};
  const live = [{key: 'a', ts_utc: '2026-01-02', event_type: 'msg_in', text: 'Seen'},
    {key: 'b', ts_utc: '2026-01-03', event_type: 'msg_out', text: 'New', from_staff: true}];
  assert.deepEqual(withLive([old, seen], live).map(row => [row.id, row.text]), [[1, 'Old'], [2, 'Seen'], [-2, 'New']]);
  assert.match(failure(409, {error: 'takeover_held', holder: 'amy@example.test'}), /^amy@example.test already has/);
  assert.match(failure(409, {error: 'constructor'}), /did not work/);
  assert.match(sendProblem('uncertain'), /Check with the customer/);
  assert.equal(sendProblem('sent'), '');
});


/** Exercise the console's actual actions using an offline clock and fake network. */
function component(file, names, context) {
  const ts = require('../node_modules/typescript');
  const source = fs.readFileSync(path.join(__dirname, '../src/lib', file), 'utf8').split('<script lang="ts">')[1].split('</script>')[0];
  const tree = ts.createSourceFile(file + '.ts', source, ts.ScriptTarget.Latest, true);
  const statements = tree.statements.filter(node =>
    ts.isFunctionDeclaration(node) && names.includes(node.name?.text)
    || ts.isLabeledStatement(node) && names.includes(node.statement.expression?.left?.text));
  assert.equal(statements.length, names.length);
  const code = ts.transpileModule(statements.map(node => node.getText(tree)).join('\n'),
    {compilerOptions: {target: ts.ScriptTarget.ES2022}}).outputText;
  vm.runInNewContext(code, context);
  return context;
}

function livePanel(call) {
  return component('LiveReply.svelte', ['load'], {
    lifetime: new AbortController(), reference: 'thread', document: {hidden: false},
    channel: 'whatsapp', revision: 0, timer: null, call,
    chat:undefined, closed:false, refreshProblem:'', received:0, clock:0, messages:[],
    setTimeout(fn, delay) { return {fn, delay}; }, clearTimeout() {}
  });
}

test('the selected WhatsApp thread resumes when a customer reopens the reply window', async () => {
  let calls = 0;
  const panel = livePanel(async () => {
    if (++calls === 1) throw Object.assign(new Error('Expired'), {code: 'conversation_not_found'});
    return {messages: [{text: 'Are you there?'}], hold: {mine: true}};
  });
  await panel.load();
  assert.equal(panel.closed, true);
  assert.equal(panel.timer.delay, 30000);
  await panel.timer.fn();
  assert.equal(panel.closed, false);
  assert.equal(panel.messages[0].text, 'Are you there?');
  assert.equal(panel.timer.delay, 4000);
  panel.document.hidden = true;
  await panel.timer.fn();
  assert.equal(calls, 2);
});

test('a slow poll cannot erase a newer takeover or overwrite a different open chat', async () => {
  const pending = [];
  const panel = livePanel(() => new Promise(resolve => pending.push(resolve)));
  const old = panel.load(), current = panel.load();
  pending[1]({messages: [{text:'Live'}], hold: {mine:true}});
  await current;
  pending[0]({messages: [], hold: null});
  await old;
  assert.equal(panel.chat.hold.mine, true);
  const leaving = panel.load();
  panel.lifetime.abort();
  pending[2]({messages: [], hold: null});
  await leaving;
  assert.equal(panel.messages[0].text, 'Live');
});

test('search leaves staff and customer replies visible and preserves the reading position', async () => {
  const source = stripTypeScriptTypes(fs.readFileSync(path.join(__dirname, '../src/lib/takeover.ts'), 'utf8'));
  const {withLive} = await import('data:text/javascript,' + encodeURIComponent(source));
  const bubbles = {scrollHeight: 500, clientHeight: 100, scrollTop: 0};
  const inbox = component('Conversations.svelte', ['shown','followLive','jumpToLatest','atLatest'], {
    query:'quote', currentThread: {messages:[{ts_utc:'2026-01-01',text:'Old quote'}]}, withLive,
    live:[{key:'one',ts_utc:'2026-01-02',text:'Our reply',from_staff:true},
          {key:'two',ts_utc:'2026-01-03',text:'Thanks'}],
    bubbles, disposed:false, liveKey:'chat', followed:'', shown:[], unseen:false, lastSeen:'', tick:async()=>{}
  });
  assert.deepEqual(Array.from(inbox.shown, item=>item.text), ['Old quote','Our reply','Thanks']);
  await inbox.followLive('chat','two',true);
  assert.equal(bubbles.scrollTop, 0);
  assert.equal(inbox.unseen, true);
  inbox.jumpToLatest();
  assert.equal(inbox.unseen, false);
  bubbles.scrollTop=400;
  const incoming=inbox.followLive('chat','three',true);
  bubbles.scrollHeight=650;
  await incoming;
  assert.equal(bubbles.scrollTop,650);
});

test('typing the next WhatsApp message while sending keeps the new draft', async () => {
  let finish;
  const panel = component('LiveReply.svelte', ['send'], {
    text:'First', canType:true, busy:false, problem:'', notice:'', limit:1400, requestId:'known-id', requestText:'First',
    lifetime:new AbortController(), reference:'thread', call:()=>new Promise(resolve=>{finish=resolve;}),
    sendProblem:()=>'', load:async()=>{}, dispatch:()=>{}
  });
  const sending=panel.send();
  panel.text='Second';
  finish({state:'sent'});
  await sending;
  assert.equal(panel.text,'Second');
  assert.equal(panel.busy,false);
});
