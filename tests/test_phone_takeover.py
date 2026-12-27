"""Offline Twilio leg selection, browser grants and transfer outcomes."""
import json
from types import SimpleNamespace
from xml.etree import ElementTree

import pytest
from twilio.rest.api.v2010.account.call import CallInstance

from service import business_channels, business_operations, phone_takeover
from tests.test_business_channel_providers import ACCOUNT, CALL, phone, configured as _configured
from tests.test_inbox import active
from tests.test_owner_console import sign_in

configured = _configured
BASE = '/admin/api/phone-calls/'


@pytest.fixture
def line(app, client, configured, monkeypatch):
    config = business_channels.settings(configured.storage, 'EXAMPLE')
    config['phone']['handover_number'] = '+447700900003'
    configured.storage.write_json('EXAMPLE', business_channels.FILENAME, business_channels.validate(config))
    monkeypatch.setenv('V7_VOICE_KEYS_JSON', json.dumps({ACCOUNT: {'sid': 'SK'+'1'*32, 'secret': 'test'*10}}))
    leg = CallInstance(None, {'account_sid': ACCOUNT, 'to': '+447700900001', 'from': '+447700900002',
                              'sid': CALL, 'status': 'in-progress', 'direction': 'inbound'}, ACCOUNT)
    updates = []

    class Calls:
        def list(self, **params):
            if 'parent_call_sid' in params:
                return [SimpleNamespace(account_sid=ACCOUNT, parent_call_sid=CALL, status='in-progress')]
            return [leg]

        def __call__(self, sid):
            assert sid == CALL
            return self

        def update(self, twiml):
            updates.append(ElementTree.fromstring(twiml))

    monkeypatch.setattr(phone_takeover, '_client', lambda *_: SimpleNamespace(calls=Calls()))
    sign_in(client)
    phone(client, app)
    ref = active(client)['calls'][0]['ref']
    return BASE + ref + '/takeover?tenant=EXAMPLE', leg, updates


def test_number_transfer_once_and_confirm_status(client, line):
    url, leg, updates = line
    assert client.post(url, json={'mode': 'number', 'target': 'other'}).status_code == 400
    result = client.post(url, json={'mode': 'number'})
    assert result.status_code == 200 and result.json['state'] == 'requested'
    assert updates[0].findtext('Dial/Number') == '+447700900003'
    assert client.post(url, json={'mode': 'number'}).status_code == 409
    assert len(updates) == 1
    assert client.get(BASE + result.json['operation'] + '/status?tenant=EXAMPLE').json['state'] == 'answered'


def test_browser_ticket_and_no_answer(app, client, line):
    url, leg, updates = line
    result = client.post(url, json={'mode': 'prepare'})
    assert result.status_code == 200 and result.json['token'] and not updates
    assert client.post(url, json={'mode': 'browser', 'ticket': 'invalid'}).status_code == 409
    assert client.post(url, json={'mode': 'browser', 'ticket': result.json['ticket']}).status_code == 200
    assert updates[0].findtext('Dial/Client').startswith('v7_')
    action = updates[0].find('Dial').get('action').removeprefix(app.container.settings.BASE_URL.rstrip('/'))
    missed = phone(client, app, action, DialCallStatus='no-answer')
    assert ElementTree.fromstring(missed.data).find('Gather') is not None


def test_scope_and_ended_calls(client, line):
    url, leg, updates = line
    assert client.post(url.replace('EXAMPLE', 'OTHER'), json={'mode': 'number'}).status_code == 403
    leg.status = 'completed'
    assert client.post(url, json={'mode': 'number'}).status_code == 409
    leg.status = 'in-progress'
    sign_in(client, 'business_staff', permissions=['conversations.read', 'conversations.reply'])
    assert client.post(url, json={'mode': 'number'}).status_code == 403
    assert not updates


def test_home_voice_permissions_only_when_configured(client, monkeypatch):
    monkeypatch.delenv('V7_VOICE_KEYS_JSON', raising=False)
    before = client.get('/console/')
    assert 'voice-js' not in before.headers['Content-Security-Policy']
    assert 'microphone=()' in before.headers['Permissions-Policy']
    monkeypatch.setenv('V7_VOICE_KEYS_JSON', json.dumps({ACCOUNT: {'sid': 'SK'+'1'*32, 'secret': 'test'*10}}))
    home = client.get('/console/home')
    assert 'wss://voice-js.roaming.twilio.com' in home.headers['Content-Security-Policy']
    assert 'microphone=(self)' in home.headers['Permissions-Policy']
    assert 'voice-js' not in client.get('/console/profile').headers['Content-Security-Policy']


def _caller_speaks():
    """The first saved words turn a wordless call into a conversation with its own reference."""
    business_operations.enqueue('EXAMPLE', 'phone', CALL + ':1', 'phone:' + CALL, '+447700900002',
                                {'recipient': '+447700900001', 'call': CALL, 'turn': 1, 'text': 'Hello'}, daily_limit=100)


def test_takeover_survives_the_caller_speaking_after_the_call_was_listed(client, line):
    url, leg, updates = line
    before = active(client)['calls'][0]['ref']
    ticket = client.post(url, json={'mode': 'prepare'}).json['ticket']
    _caller_speaks()
    assert active(client)['calls'][0]['ref'] != before
    result = client.post(url, json={'mode': 'browser', 'ticket': ticket})
    assert result.status_code == 200 and len(updates) == 1


def test_refusals_name_a_safe_reason(client, line):
    url, leg, updates = line
    leg.status = 'completed'
    refused = client.post(url, json={'mode': 'number'})
    assert refused.status_code == 409 and refused.json == {'error': 'takeover_unavailable', 'reason': 'inactive'}
    leg.status = 'in-progress'
    assert client.post(url, json={'mode': 'browser', 'ticket': 'bad'}).json['reason'] == 'expired_device'
    assert client.post(url, json={'mode': 'number'}).status_code == 200
    assert client.post(url, json={'mode': 'number'}).json['reason'] in ('inactive', 'already_transferred')
    assert len(updates) == 1
