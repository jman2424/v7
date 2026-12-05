const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../../dashboard/static/js/widget.js'), 'utf8');

function widget(fetchReply) {
  const elements = new Map();
  const makeElement = () => ({
    value: '', textContent: '', children: [], dataset: {}, style: {setProperty() {}},
    listeners: {}, classList: {toggle() {}}, setAttribute() {}, focus() {},
    querySelector() { return null; },
    append(...children) { this.children.push(...children); },
    addEventListener(event, handler) { this.listeners[event] = handler; }
  });
  const document = {
    body: makeElement(), addEventListener() {}, createElement: makeElement,
    getElementById(id) {
      if (!elements.has(id)) elements.set(id, {...makeElement(), parentElement: {}});
      return elements.get(id);
    }
  };
  const window = {
    __WIDGET__: {tenant: 'TEST', endpoint: '/chat_api', streaming: true, deferActions: true},
    location: {origin: 'https://example.test'}, addEventListener() {}
  };
  window.parent = window;
  vm.runInNewContext(source, {
    window, document, fetch: fetchReply, AbortController, ReadableStream, TextDecoder,
    setTimeout, clearTimeout, crypto: require('node:crypto').webcrypto
  });
  const get = document.getElementById.bind(document);
  const input = get('chat-input');
  return {
    input,
    status: get('chat-status'),
    send: get('chat-send'),
    messages: () => get('chat-log').children.map(row => row.children[0].children[0].textContent),
    submit(text = input.value) {
      input.value = text;
      return get('chat-form').listeners.submit({preventDefault() {}});
    }
  };
}

const json = (status, payload) => ({
  status, ok: status < 400, headers: {get: name => name === 'Content-Type' ? 'application/json' : ''},
  json: async () => payload
});

test('an unavailable chat gives a clear status, keeps the draft and does not duplicate it on retry', async () => {
  let calls = 0;
  const chat = widget(async () => ++calls === 1
    ? json(503, {error: 'agent_failure', reply: 'Internal fallback'})
    : json(200, {reply: 'Here are our service areas.'}));
  await chat.submit('What areas do you cover?');
  assert.match(chat.status.textContent, /temporarily unavailable/);
  assert.equal(chat.input.value, 'What areas do you cover?');
  assert.equal(chat.send.disabled, false);
  assert.deepEqual(chat.messages(), ['What areas do you cover?']);
  await chat.submit();
  assert.equal(calls, 2);
  assert.equal(chat.status.textContent, '');
  assert.deepEqual(chat.messages(), ['What areas do you cover?', 'Here are our service areas.']);
});

test('aborted response bodies are reported as timeouts and keep the draft', async () => {
  const chat = widget(async () => ({
    ...json(200, {}),
    headers: {get: name => name === 'Content-Type' ? 'text/event-stream' : ''},
    body: {getReader: () => ({
      async read() { throw new DOMException('body aborted', 'AbortError'); },
      async cancel() {},
      releaseLock() {}
    })}
  }));
  await chat.submit('How soon can you come?');
  assert.match(chat.status.textContent, /reply took too long/);
  assert.equal(chat.input.value, 'How soon can you come?');
  assert.equal(chat.send.disabled, false);
});

test('an edited draft is a new message rather than an identical retry', async () => {
  let calls = 0;
  const chat = widget(async () => ++calls === 1 ? json(503, {}) : json(200, {reply: 'Yes.'}));
  await chat.submit('Can you come Monday?');
  await chat.submit('Can you come Tuesday?');
  assert.deepEqual(chat.messages(), ['Can you come Monday?', 'Can you come Tuesday?', 'Yes.']);
});
