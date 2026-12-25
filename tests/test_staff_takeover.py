"""Staff takeover: plan and permission gates, AI silence, races, release and WhatsApp's reply window."""
import json
import os
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
from xml.etree import ElementTree

import pytest
from flask import Flask
from twilio.request_validator import RequestValidator

from app.middleware import install_rate_limit
from connectors import whatsapp
from service import business_operations, session_store, staff_takeover as takeover, subscriptions
from tests.conftest import set_test_identity
from tests.test_whatsapp_delivery import question, wa as _wa
from tests.test_whatsapp_webhook import whatsapp_config as _config

wa = _wa
whatsapp_config = _config
SID = 'wa:447700900123'
STAFF = {'conversations.read', 'conversations.reply'}


@pytest.fixture(autouse=True)
def plan(monkeypatch):
    """An active Business plan unless a test changes it."""
    chosen = {'active_plan': 'business', 'whatsapp_paused': False}
    monkeypatch.setattr(subscriptions, 'plan_state', lambda tenant: dict(chosen))
    monkeypatch.setattr(subscriptions, 'whatsapp_enabled', lambda tenant: True)
    monkeypatch.setattr('service.plan_usage.use_resource', lambda *args: True)
    return chosen


@pytest.fixture
def clock(monkeypatch):
    """Move the takeover service's own clock without touching the rest of the app."""
    offset = [0]
    monkeypatch.setattr(takeover, 'time', SimpleNamespace(time=lambda: time.time() + offset[0]))
    return offset


@pytest.fixture
def generated(app, monkeypatch):
    calls = []

    def handle(text, **kwargs):
        calls.append(text)
        return {'reply': 'The AI answer', 'intent': 'faq'}

    monkeypatch.setattr(app.container.for_tenant('EXAMPLE').handler, 'handle', handle)
    return calls


def login(app, name='owner', role='business_owner', permissions=None, tenant='EXAMPLE'):
    client = app.test_client()
    identity = {'id': name, 'roles': [role], 'tenant': tenant}
    if role == 'business_staff':
        identity['permissions'] = sorted(STAFF if permissions is None else permissions)
    with client.session_transaction() as state:
        set_test_identity(client, state, identity)
    return client


def chat(client, text, token=None, tenant='EXAMPLE'):
    return client.post('/chat_api', json={'tenant': tenant, 'message': text, 'conversation_token': token})


def updates(client, token, after=0, tenant='EXAMPLE'):
    return client.post('/chat/updates', json={'tenant': tenant, 'conversation_token': token, 'after': after})


def refs(client, channel='web'):
    messages = client.get('/admin/api/conversations').get_json()['messages']
    return [m['conversation_ref'] for m in messages if m['channel'] == channel]


def say(client, ref, text='Hello from the team', request='request-0001', **extra):
    return client.post(f'/admin/api/takeover/{ref}/reply', json={'text': text, 'request_id': request, **extra})


def claim(client, ref, **body):
    return client.post(f'/admin/api/takeover/{ref}/claim', json=body)


def release(client, ref):
    return client.post(f'/admin/api/takeover/{ref}/release', json={})


def test_web_takeover_reply_and_release(app, client, generated):
    first = chat(client, 'Do you deliver?').get_json()
    token = first['conversation_token']
    owner = login(app)
    ref = refs(owner)[0]
    assert owner.get('/admin/api/takeover').get_json()['chats'] == {}
    assert claim(owner, ref).get_json()['hold']['mine'] is True

    held = chat(client, 'Are you there?', token).get_json()
    assert held['handover']['mode'] == 'team' and held['reply'] == takeover.WEB_NOTICE
    assert generated == ['Do you deliver?']
    assert updates(client, token).get_json() == {'mode': 'team', 'turn': held['handover']['turn'], 'messages': []}

    assert say(owner, ref).get_json()['state'] == 'sent'
    waiting = updates(client, token).get_json()
    assert [m['text'] for m in waiting['messages']] == ['Hello from the team']
    # The visitor is told a person replied, never which person.
    assert 'owner' not in json.dumps(waiting)
    assert updates(client, token, after=waiting['messages'][0]['id']).get_json()['messages'] == []

    thread = owner.get('/admin/api/takeover/' + ref).get_json()
    assert [(m['text'], m['from_staff']) for m in thread['messages']] == [
        ('Do you deliver?', False), ('The AI answer', False), ('Are you there?', False), ('Hello from the team', True)]
    assert thread['window_seconds'] is None and thread['visitor_seen_seconds'] is not None
    listed = owner.get('/admin/api/conversations').get_json()['messages']
    assert [m['from_staff'] for m in listed if m['text'] in ('The AI answer', 'Hello from the team')] == [True, False]

    assert release(owner, ref).get_json()['hold'] is None
    assert updates(client, token).get_json()['mode'] == 'ai'
    assert chat(client, 'Thanks', token).get_json()['reply'] == 'The AI answer'


def test_ai_remembers_what_the_team_said(app, client):
    token = chat(client, 'Hello').get_json()['conversation_token']
    owner = login(app)
    ref = refs(owner)[0]
    claim(owner, ref)
    chat(client, 'Can I collect on Sunday?', token)
    say(owner, ref, 'Yes, from ten.')
    memory = app.container.for_tenant('EXAMPLE').handler.memory
    session_id = takeover.overview('EXAMPLE')[1][0][1]
    with memory.turn(session_id, channel='web'):
        rows = memory.get(session_id, 'conversation_history')
    assert rows[-2:] == [{'role': 'user', 'content': 'Can I collect on Sunday?'},
                         {'role': 'assistant', 'content': 'Team member: Yes, from ten.'}]


@pytest.mark.parametrize('handed_back', [False, True])
def test_web_reply_already_in_progress_is_dropped(app, client, monkeypatch, handed_back):
    token = chat(client, 'Hello').get_json()['conversation_token']
    owner = login(app)
    ref = refs(owner)[0]

    def slow(text, **kwargs):
        # A person steps in while the AI is still writing.
        assert claim(owner, ref).status_code == 200
        if handed_back:
            assert release(owner, ref).status_code == 200
        return {'reply': 'Too late', 'intent': 'faq'}

    monkeypatch.setattr(app.container.for_tenant('EXAMPLE').handler, 'handle', slow)
    answer = chat(client, 'What about Sunday?', token).get_json()
    assert answer['reply'] == (takeover.WEB_RETURNED if handed_back else takeover.WEB_NOTICE)
    assert 'Too late' not in json.dumps(owner.get('/admin/api/conversations').get_json())


def test_real_agent_leaves_no_trace_of_a_dropped_reply(app, client, monkeypatch):
    token = chat(client, 'Hello').get_json()['conversation_token']
    owner = login(app)
    ref = refs(owner)[0]
    handler = app.container.for_tenant('EXAMPLE').handler
    remembered = []
    monkeypatch.setattr(handler, '_remember_turn', lambda *args: remembered.append(args))
    original = takeover.interrupted
    monkeypatch.setattr(takeover, 'interrupted', lambda *args: (claim(owner, ref), original(*args))[1])
    assert chat(client, 'What are your opening hours?', token).get_json()['handover']['mode'] == 'team'
    assert remembered == []


def test_unreadable_takeover_state_fails_closed(app, client, generated, monkeypatch):
    def broken(*args):
        raise sqlite3.OperationalError('unavailable')
    monkeypatch.setattr(takeover, 'snapshot', broken)
    app.config['PROPAGATE_EXCEPTIONS'] = False
    assert chat(client, 'Hello').status_code == 500
    assert generated == []


@pytest.mark.parametrize('active', ['starter', None])
def test_plan_is_enforced_but_release_always_works(app, client, generated, plan, active):
    chat(client, 'Hello')
    owner = login(app)
    ref = refs(owner)[0]
    assert claim(owner, ref).status_code == 200
    plan['active_plan'] = active
    for response in (claim(owner, ref), say(owner, ref),
                     owner.post('/admin/api/takeover/all', json={'action': 'claim'})):
        assert response.status_code == 403 and response.get_json()['error'] == 'takeover_not_in_plan'
    assert owner.get('/admin/api/takeover').get_json()['included'] is False
    assert release(owner, ref).status_code == 200


def test_plan_catalog_gives_takeover_to_business_and_above():
    from service.plan_catalog import PLANS
    assert {key: plan.get('staff_takeover') for key, plan in PLANS.items()} == {
        'starter': False, 'business': True, 'scale': True}


def test_permissions_csrf_and_audit(app, client, generated, monkeypatch, tmp_path):
    monkeypatch.setenv('AUDIT_LOG_PATH', str(tmp_path / 'audit.jsonl'))
    chat(client, 'Hello, my secret question')
    ref = refs(login(app))[0]
    reader = login(app, 'reader', 'business_staff', {'conversations.read'})
    assert reader.get('/admin/api/takeover').get_json()['can_reply'] is False
    for response in (claim(reader, ref), release(reader, ref), say(reader, ref),
                     reader.post('/admin/api/takeover/all', json={'action': 'claim'})):
        assert response.status_code == 403
    writer = login(app, 'writer', 'business_staff', {'conversations.reply'})
    assert claim(writer, ref).status_code == 403
    assert writer.get('/admin/api/takeover').status_code == 403
    assert client.get('/admin/api/takeover').status_code == 401

    staff = login(app, 'staff', 'business_staff')
    assert staff.post(f'/admin/api/takeover/{ref}/claim', json={}, headers={'X-CSRF-Token': 'wrong'}).status_code == 403
    assert claim(staff, ref).status_code == 200
    say(staff, ref, 'A private answer')
    release(staff, ref)
    recorded = [json.loads(line) for line in Path(os.environ['AUDIT_LOG_PATH']).read_text('utf-8').splitlines()]
    entries = [row for row in recorded if row['action'].startswith('conversation.')]
    assert {row['action'] for row in entries} == {
        'conversation.takeover', 'conversation.reply', 'conversation.release'}
    assert 'private' not in json.dumps(entries, default=str)
    assert all('staff' in str(row['user']) for row in entries)


def test_existing_staff_do_not_gain_the_permission():
    from service.account_service import STAFF_PERMISSIONS
    from service.security import ALL_PERMISSIONS, account_permissions
    assert 'conversations.reply' in STAFF_PERMISSIONS and 'conversations.reply' in ALL_PERMISSIONS
    assert 'conversations.reply' not in account_permissions({'roles': ['business_staff'], 'permissions': ['conversations.read']})
    assert 'conversations.reply' in account_permissions({'roles': ['business_owner']})


def test_businesses_are_isolated(app, client, generated):
    token = chat(client, 'Hello').get_json()['conversation_token']
    owner = login(app)
    ref = refs(owner)[0]
    session_id = 'shared-session'
    user = {'id': 'a', 'email': 'a@example.test'}
    takeover.claim('EXAMPLE', 'web', session_id, user)
    takeover.claim_all('EXAMPLE', user)
    assert not takeover.snapshot('OTHER', 'web', session_id).held
    with pytest.raises(takeover.TakeoverError, match='takeover_required'):
        takeover.reply('OTHER', 'web', session_id, user, 'Hello', 'request-0001')
    assert takeover.overview('OTHER')[1] == []

    outsider = login(app, 'outsider', tenant='OTHER')
    for response in (claim(outsider, ref), say(outsider, ref), release(outsider, ref),
                     outsider.get('/admin/api/takeover/' + ref)):
        assert response.status_code in (403, 404)
    crossed = outsider.post(f'/admin/api/takeover/{ref}/claim?tenant=EXAMPLE', json={})
    assert crossed.status_code == 403
    assert updates(client, token, tenant='EXAMPLE').status_code == 200
    assert updates(client, token + 'x').status_code == 403


def test_only_the_first_of_two_simultaneous_claims_wins(app):
    gate = Barrier(2)

    def attempt(name):
        gate.wait()
        try:
            return takeover.claim('EXAMPLE', 'web', 'chat', {'id': name, 'email': name + '@example.test'}).holder
        except takeover.TakeoverError as error:
            return error.code, error.holder

    takeover.snapshot('EXAMPLE', 'web', 'chat')
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(attempt, ['amy', 'ben']))
    winner = next(result for result in results if isinstance(result, str))
    assert ('takeover_held', winner + '@example.test') in results


def test_owner_can_take_a_chat_from_staff_but_staff_cannot(app, client, generated):
    chat(client, 'Hello')
    owner, amy, ben = login(app), login(app, 'amy', 'business_staff'), login(app, 'ben', 'business_staff')
    ref = refs(owner)[0]
    assert claim(amy, ref).status_code == 200
    refused = claim(ben, ref, override=True)
    assert refused.status_code == 409 and refused.get_json() == {'error': 'takeover_held', 'holder': 'amy@example.test'}
    assert release(ben, ref).status_code == say(ben, ref).status_code == 409
    # Owners must ask for it explicitly, so nobody takes a chat by accident.
    assert claim(owner, ref).status_code == 409
    assert claim(owner, ref, override=True).status_code == 200
    assert say(amy, ref).status_code == 409


def test_whole_business_takeover_covers_new_chats_and_one_can_go_back(app, client, generated):
    token = chat(client, 'Hello').get_json()['conversation_token']
    owner, amy = login(app), login(app, 'amy', 'business_staff')
    assert owner.post('/admin/api/takeover/all', json={'action': 'claim'}).get_json()['all']['mine'] is True
    assert chat(client, 'Anyone?', token).get_json()['handover']['mode'] == 'team'
    new = chat(client, 'A new visitor').get_json()
    assert new['handover']['mode'] == 'team'
    first, second = list(dict.fromkeys(refs(owner)))
    # Whoever replies first owns that chat.
    assert say(amy, first).status_code == 200
    assert say(owner, first, request='request-0002').status_code == 409
    assert release(owner, second).status_code == 200
    assert chat(client, 'Back to AI?', token).get_json()['reply'] == 'The AI answer'
    assert updates(client, new['conversation_token']).get_json()['mode'] == 'team'
    assert owner.post('/admin/api/takeover/all', json={'action': 'release'}).get_json()['all'] is None
    assert updates(client, new['conversation_token']).get_json()['mode'] == 'ai'


def test_ai_returns_after_thirty_quiet_minutes(app, client, generated, clock):
    token = chat(client, 'Hello').get_json()['conversation_token']
    owner = login(app)
    ref = refs(owner)[0]
    claim(owner, ref)
    clock[0] = 29 * 60
    assert say(owner, ref).status_code == 200  # Each reply starts the 30 minutes again.
    clock[0] = 58 * 60
    assert updates(client, token).get_json()['mode'] == 'team'
    clock[0] = 60 * 60
    assert updates(client, token).get_json()['mode'] == 'ai'
    assert say(owner, ref, request='request-0002').get_json()['error'] == 'takeover_required'
    assert chat(client, 'Still there?', token).get_json()['reply'] == 'The AI answer'


def test_repeating_a_reply_request_never_sends_twice(app, client, generated):
    token = chat(client, 'Hello').get_json()['conversation_token']
    owner = login(app)
    ref = refs(owner)[0]
    claim(owner, ref)
    assert say(owner, ref).status_code == say(owner, ref).status_code == 200
    assert say(owner, ref, 'Something else').get_json()['error'] == 'request_conflict'
    assert len(updates(client, token).get_json()['messages']) == 1


@pytest.mark.parametrize('text', ['', '   ', 'x' * 4001, 5])
def test_invalid_replies_are_refused(app, client, generated, text):
    chat(client, 'Hello')
    owner = login(app)
    ref = refs(owner)[0]
    claim(owner, ref)
    assert say(owner, ref, text).status_code == 400
    assert claim(owner, 'f' * 32).status_code == 404


def test_whatsapp_takeover_silences_ai_and_replies_from_the_business_number(app, wa):
    wa.post(question(1))
    owner = login(app)
    ref = refs(owner, 'whatsapp')[0]
    assert claim(owner, ref).status_code == 200
    assert wa.post(question(2, 'Is anyone there?')).status_code == 200
    assert len(wa.calls) == len(wa.attempts) == 1

    assert say(owner, ref, 'Yes, how can I help?').get_json()['state'] == 'sent'
    assert 'Reply from a person' in wa.attempts[-1] and wa.attempts[-1].endswith('\n\nYes, how can I help?')
    say(owner, ref, 'Yes, how can I help?')
    assert len(wa.attempts) == 2
    wa.post(statuses=[{'id': 'out-2', 'status': 'delivered'}])
    thread = owner.get('/admin/api/takeover/' + ref).get_json()
    assert thread['messages'][-1]['state'] == 'delivered'
    assert 86300 < thread['window_seconds'] <= 86400
    assert [m['text'] for m in thread['messages']][-2:] == ['Is anyone there?', 'Yes, how can I help?']

    release(owner, ref)
    wa.post(question(3, 'Thanks'))
    assert wa.calls[-1] == 'Thanks'


def test_whatsapp_reply_in_progress_is_never_sent(app, wa, monkeypatch):
    wa.post(question(1))
    owner = login(app)
    ref = refs(owner, 'whatsapp')[0]

    def slow(text, **kwargs):
        claim(owner, ref)
        return {'reply': 'Too late', 'intent': 'faq'}

    monkeypatch.setattr(app.container.for_tenant('EXAMPLE').handler, 'handle', slow)
    assert wa.post(question(2, 'Hello?')).status_code == 200
    assert wa.post(question(2, 'Hello?')).status_code == 200
    assert len(wa.attempts) == 1
    texts = [m['text'] for m in owner.get('/admin/api/takeover/' + ref).get_json()['messages']]
    assert texts.count('Hello?') == 1 and 'Too late' not in ' '.join(texts)


def test_takeover_between_parts_stops_the_rest_of_a_long_reply(app, wa, monkeypatch):
    wa.post(question(1))
    owner = login(app)
    ref = refs(owner, 'whatsapp')[0]
    monkeypatch.setattr('service.whatsapp_message_layout.plan_delivery_parts', lambda reply: ['Part one', 'Part two'])
    original = whatsapp.send_reply

    def send(event, reply, **kwargs):
        sent = original(event, reply, **kwargs)
        claim(owner, ref)
        return sent

    monkeypatch.setattr('routes.whatsapp_routes.send_reply', send)
    assert wa.post(question(2)).status_code == 200
    assert wa.attempts[1:] == ['Part one']
    texts = [m['text'] for m in owner.get('/admin/api/takeover/' + ref).get_json()['messages']]
    assert texts[-1] == 'Part one'


def test_whatsapp_window_closes_a_day_after_the_customers_last_message(app, wa, clock):
    wa.post(question(1, timestamp=str(int(time.time()) - 3600)))
    owner = login(app)
    ref = refs(owner, 'whatsapp')[0]
    claim(owner, ref)
    assert 82700 < owner.get('/admin/api/takeover/' + ref).get_json()['window_seconds'] <= 82800
    clock[0] = 23 * 3600 + 5
    claim(owner, ref)
    refused = say(owner, ref)
    assert refused.status_code == 409 and refused.get_json()['error'] == 'whatsapp_window_closed'
    assert len(wa.attempts) == 1


def test_a_new_customer_message_reopens_the_window(app):
    route = {'source': 'cloud', 'number': 'phone-id', 'account': ''}
    now = time.time()
    user = {'id': 'amy', 'email': 'amy@example.test'}
    takeover.note_inbound('EXAMPLE', SID, now - 90000, route)
    takeover.claim('EXAMPLE', 'whatsapp', SID, user)
    with pytest.raises(takeover.TakeoverError, match='whatsapp_window_closed'):
        takeover.reply('EXAMPLE', 'whatsapp', SID, user, 'Hello', 'request-0001')
    takeover.note_inbound('EXAMPLE', SID, now - 10, route)
    takeover.note_inbound('EXAMPLE', SID, now - 95000, route)  # A late webhook must not shorten it.
    assert takeover.reply('EXAMPLE', 'whatsapp', SID, user, 'Hello', 'request-0001')[1] is True


def test_a_reassigned_number_is_never_used(app, wa, monkeypatch):
    wa.post(question(1))
    owner = login(app)
    ref = refs(owner, 'whatsapp')[0]
    claim(owner, ref)
    monkeypatch.setattr('service.whatsapp_configuration.recipient_tenant', lambda *args: None)
    assert say(owner, ref).get_json()['reason'] == 'channel_route_changed'
    assert len(wa.attempts) == 1


def test_opt_out_during_takeover_blocks_the_reply(app, wa):
    wa.post(question(1))
    owner = login(app)
    ref = refs(owner, 'whatsapp')[0]
    claim(owner, ref)
    wa.post(question(2, 'STOP'))
    blocked = say(owner, ref).get_json()
    assert blocked == {'ok': False, 'state': 'failed', 'reason': 'opt_out'}
    assert len(wa.attempts) == 1


@pytest.mark.parametrize('error,state', [
    (whatsapp.DeliveryError('provider_rejected'), 'failed'),
    (whatsapp.DeliveryError('provider_unknown', uncertain=True), 'uncertain'),
    (OSError('lost'), 'uncertain'), (RuntimeError('not configured'), 'failed')])
def test_provider_failures_are_shown_to_staff(app, wa, monkeypatch, error, state):
    wa.post(question(1))
    owner = login(app)
    ref = refs(owner, 'whatsapp')[0]
    claim(owner, ref)

    def fail(*args, **kwargs):
        raise error
    monkeypatch.setattr(whatsapp, 'send_reply', fail)
    assert say(owner, ref).get_json()['state'] == state
    assert owner.get('/admin/api/takeover/' + ref).get_json()['messages'][-1]['state'] == state


def twilio(client, app, sid, body='Hello', **extra):
    form = {'Body': body, 'From': 'whatsapp:+447700900123', 'To': 'whatsapp:+447700900999',
            'MessageSid': sid, 'AccountSid': 'AC' + 'a' * 32, **extra}
    signed = RequestValidator('configured-token').compute_signature(
        app.container.settings.BASE_URL + '/whatsapp/webhook', form)
    response = client.post('/whatsapp/webhook', data=form, headers={'X-Twilio-Signature': signed})
    assert response.status_code == 200
    message = ElementTree.fromstring(response.data).find('Message')
    return message.text if message is not None else None


def test_twilio_takeover(app, client, whatsapp_config, generated, monkeypatch):
    assert 'The AI answer' in twilio(client, app, 'SM1')
    owner = login(app)
    ref = refs(owner, 'whatsapp')[0]
    claim(owner, ref)
    # A held chat gets no AI reply, and a repeated webhook must not release the old one.
    assert twilio(client, app, 'SM2', 'Anyone?') is None
    assert twilio(client, app, 'SM1') is None
    assert twilio(client, app, 'SM3', '', NumMedia='1', MediaContentType0='audio/ogg',
                  MediaUrl0='https://api.twilio.com/x') is None
    assert len(generated) == 1

    sent = []

    def post(url, **kwargs):
        sent.append((url, kwargs))
        return SimpleNamespace(status_code=201, json=lambda: {'sid': 'SMout'})
    monkeypatch.setattr(whatsapp.requests, 'post', post)
    assert say(owner, ref, 'Yes').get_json()['state'] == 'sent'
    url, kwargs = sent[0]
    assert url == f"https://api.twilio.com/2010-04-01/Accounts/AC{'a' * 32}/Messages.json"
    assert kwargs['data']['From'] == 'whatsapp:+447700900999' and kwargs['data']['To'] == 'whatsapp:+447700900123'
    assert kwargs['auth'] == ('AC' + 'a' * 32, 'configured-token') and kwargs['allow_redirects'] is False
    texts = [m['text'] for m in owner.get('/admin/api/takeover/' + ref).get_json()['messages']]
    assert any('Voice message' in text for text in texts)


def test_twilio_reply_in_progress_is_never_returned(app, client, whatsapp_config, monkeypatch):
    twilio(client, app, 'SM1')
    owner = login(app)
    ref = refs(owner, 'whatsapp')[0]

    def slow(text, **kwargs):
        claim(owner, ref)
        return {'reply': 'Too late', 'intent': 'faq'}
    monkeypatch.setattr(app.container.for_tenant('EXAMPLE').handler, 'handle', slow)
    assert twilio(client, app, 'SM2') is None


def test_erasing_a_customer_removes_takeover_records(app):
    user = {'id': 'amy', 'email': 'amy@example.test'}
    takeover.note_inbound('EXAMPLE', SID, time.time(), {'source': 'cloud', 'number': 'phone-id', 'account': ''})
    takeover.claim('EXAMPLE', 'whatsapp', SID, user)
    takeover.reply('EXAMPLE', 'whatsapp', SID, user, 'Hello', 'request-0001')
    takeover.erase('EXAMPLE', SID)
    with business_operations.connection('EXAMPLE') as db:
        assert db.execute('SELECT COUNT(*) FROM staff_messages').fetchone()[0] == 0
        assert db.execute('SELECT COUNT(*) FROM staff_takeovers').fetchone()[0] == 0


def test_old_records_are_pruned(app, clock):
    user = {'id': 'amy', 'email': 'amy@example.test'}
    takeover.claim('EXAMPLE', 'web', 'old', user)
    takeover.reply('EXAMPLE', 'web', 'old', user, 'Hello', 'request-0001')
    clock[0] = takeover.KEEP_SECONDS + 60
    takeover.claim('EXAMPLE', 'web', 'new', user)
    with business_operations.connection('EXAMPLE') as db:
        assert [row[0] for row in db.execute('SELECT session_id FROM staff_takeovers').fetchall()] == ['new']
        assert db.execute('SELECT COUNT(*) FROM staff_messages').fetchone()[0] == 0


def test_before_the_migration_chat_works_and_takeover_says_not_ready(app, monkeypatch):
    class Database:
        def execute(self, sql, args=()):
            assert 'to_regclass' in sql
            return SimpleNamespace(fetchone=lambda: {'ready': False})

    from contextlib import contextmanager

    @contextmanager
    def connection(tenant, write=False):
        yield Database()
    monkeypatch.setattr(session_store, '_using_postgres', lambda: True)
    monkeypatch.setattr(takeover, 'connection', connection)
    monkeypatch.setattr(takeover, '_migrated', False)
    assert not takeover.snapshot('EXAMPLE', 'web', 'chat').held
    takeover.note_inbound('EXAMPLE', SID, 1, {})
    with pytest.raises(takeover.TakeoverError, match='takeover_not_ready'):
        takeover.claim('EXAMPLE', 'web', 'chat', {'id': 'amy'})


def test_live_checks_have_their_own_limit_and_replies_keep_the_global_one(monkeypatch):
    app = Flask(__name__)
    install_rate_limit(app, SimpleNamespace(RATE_LIMIT_PER_MIN=2, RATE_LIMIT_BURST=0))
    for path in ('/chat/updates', '/chat_api', '/admin/api/takeover', '/admin/api/takeover/x/reply'):
        app.add_url_rule(path, endpoint=path, view_func=lambda: 'ok', methods=['GET', 'POST'])
    monkeypatch.setattr('app.middleware.time.monotonic', lambda: 100)
    client = app.test_client()
    codes = [client.post('/chat/updates').status_code for _ in range(100)]
    codes += [client.get('/admin/api/takeover').status_code for _ in range(100)]
    assert set(codes) == {200}
    assert client.post('/chat/updates').status_code == 429
    # Open chats did not use up the allowance for messages, and replies still share it.
    assert client.post('/chat_api').status_code == 200
    assert client.post('/admin/api/takeover/x/reply').status_code == 200
    assert client.post('/admin/api/takeover/x/reply').status_code == 429


def test_reply_numbers_are_never_reused_after_old_replies_are_pruned(app, clock):
    user = {'id': 'amy', 'email': 'amy@example.test'}
    takeover.claim('EXAMPLE', 'web', 'visit', user)
    first, _ = takeover.reply('EXAMPLE', 'web', 'visit', user, 'One', 'request-0001')
    second, _ = takeover.reply('EXAMPLE', 'web', 'visit', user, 'Two', 'request-0002')
    clock[0] = takeover.KEEP_SECONDS + 3600
    takeover.claim('EXAMPLE', 'web', 'visit', user)
    assert takeover.details('EXAMPLE', 'web', 'visit')['states'] == {}
    later, _ = takeover.reply('EXAMPLE', 'web', 'visit', user, 'Three', 'request-0003')
    assert first['seq'] < second['seq'] < later['seq'] < 2 ** 31
    shown = takeover.visitor_updates('EXAMPLE', 'visit', second['seq'])[1]
    assert [row['body'] for row in shown] == ['Three']
