"""Tests for fast phone replies, broad grounded answering, backup ringing, and live dashboard alerts."""
import json
from types import SimpleNamespace
from xml.etree import ElementTree

import pytest
from twilio.request_validator import RequestValidator

from service import business_channels as channels, channel_worker, grounded_conversation, live_ring
from service.channel_intelligence import render_queued_reply
from tests.test_business_channel_providers import ACCOUNT, CALL, configured as _configured, phone

configured = _configured
TEAM = '+447700900555'
BACKUP = '+447700900556'


def _set_phone(configured, **values):
    prefs = channels.settings(configured.storage, 'EXAMPLE')
    prefs['phone'].update(values)
    configured.storage.write_json('EXAMPLE', channels.FILENAME, channels.validate(prefs))


def _gather_path(response):
    return ElementTree.fromstring(response.data).find('Gather').attrib['action']


def _post_twilio(client, app, path, **values):
    data = {'AccountSid': ACCOUNT, 'CallSid': CALL, 'To': '+447700900001', 'From': '+447700900002',
            'Direction': 'inbound', **values}
    url = app.container.settings.BASE_URL.rstrip('/') + path
    signed = RequestValidator('synthetic-phone-token').compute_signature(url, data)
    return client.post(path, data=data, headers={'X-Twilio-Signature': signed})


def test_phone_grounded_answer_uses_low_latency_options_and_trimmed_history(monkeypatch):
    captured = {}

    def fake_complete(_client, **kwargs):
        captured.update(kwargs)
        payload = {
            'kind': 'answer',
            'answer': 'We open Monday to Friday 8am to 6pm.',
            'sources': ['faq:hours'],
        }
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(payload)))])

    monkeypatch.setattr(grounded_conversation, 'tracked_completion', fake_complete)
    history = [{'role': 'user' if i % 2 == 0 else 'assistant', 'content': f'Turn {i}'} for i in range(12)]
    reply = grounded_conversation.answer(
        client=object(),
        model='gpt-6-luna',
        question='What time do you open?',
        knowledge={'faq:hours': {'answer': 'We open Monday to Friday 8am to 6pm.'}},
        history=history,
        tone='friendly',
        response_channel='phone',
    )
    assert reply and '8am' in reply
    assert captured['max_tokens'] == 360
    assert captured['timeout'] == 12
    assert captured['reasoning_effort'] == 'none'
    user_payload = json.loads(captured['messages'][1]['content'])
    assert len(user_payload['recent_conversation']) <= 6


def test_priority_tenant_wakeup_processes_calling_tenant_first(monkeypatch):
    order = []

    def fake_process_one(_container, tenant, *, lane='all'):
        order.append((tenant, lane))
        return False

    monkeypatch.setattr(channel_worker, 'process_one', fake_process_one)
    channel_worker.wake(tenant='TENANT_B', lane='phone')
    channel_worker.run_pending(object(), tenants=['TENANT_A', 'TENANT_B', 'TENANT_C'], lane='phone')
    assert order[0] == ('TENANT_B', 'phone')


@pytest.mark.parametrize('question', [
    'How do I book an appointment?',
    'Can I cancel if my plans change?',
    'How do we pay for services?',
    'What is your process for quotes?',
    'Do you offer free estimates?',
])
def test_general_howto_and_policy_questions_are_not_treated_as_private(question):
    assert channel_worker._is_private_account_request(question) is False


@pytest.mark.parametrize('question', [
    'What is my monthly bill?',
    'What is our monthly pricing?',
    'Cancel my subscription now',
    'Refund my last payment',
    'Can you book that for me?',
    'How much per month? Book it.',
    'Give me a bespoke quote for my boiler',
])
def test_private_account_and_consequential_requests_stay_protected(question):
    assert channel_worker._is_private_account_request(question) is True


def test_verified_local_phone_answer_and_informational_form_reply_are_routine():
    local = {'intent': 'store_info', 'reply': 'We are open Monday to Friday 8am to 6pm.', 'facts': {'source': 'store_info'}}
    assert channel_worker._is_verified_local_phone_answer(local) is True

    unconfirmed = {'intent': 'price_check', 'reply': 'Unknown', 'facts': {'source': 'unconfirmed_service'}}
    assert channel_worker._is_verified_local_phone_answer(unconfirmed) is False

    flagged = {'intent': 'store_info', 'reply': 'Need team', '_phone_needs_human': True}
    assert channel_worker._is_verified_local_phone_answer(flagged) is False

    info_reply = {
        'reply': 'Standard boiler servicing starts at £90 and you can book online.',
        'intent': 'grounded_answer',
        '_validated_channel_answer': True,
        'agent': {'intent': 'inform', 'next_action': 'open_request_form', 'requested_action': None},
    }
    text, routine = render_queued_reply(info_reply, 'phone', lambda: [])
    assert routine is True and '£90' in text


@pytest.mark.parametrize('utterance', [
    'Can I talk to a real person about my order?',
    'Put me through to someone please',
    'Transfer me to the office',
])
def test_natural_real_person_requests_ring_team_backup_and_dashboard(client, app, configured, utterance):
    live_ring.clear('EXAMPLE')
    _set_phone(configured, handover_number=TEAM, backup_number=BACKUP)
    incoming = phone(client, app)
    response = phone(client, app, _gather_path(incoming), SpeechResult=utterance, Confidence='0.94')
    root = ElementTree.fromstring(response.data)
    dial = root.find('Dial')
    assert dial is not None and dial.find('Number').text == TEAM

    alerts = live_ring.active('EXAMPLE')
    assert len(alerts) == 1
    assert alerts[0]['channel'] == 'phone'
    assert alerts[0]['dial_state'] == 'ringing_team'
    assert alerts[0]['caller'].endswith('002') and '+447700' not in alerts[0]['caller']

    # Primary line fails -> automatically speaks transition and rings backup number + updates dashboard alert.
    backup_resp = _post_twilio(client, app, dial.attrib['action'], DialCallStatus='no-answer')
    backup_root = ElementTree.fromstring(backup_resp.data)
    backup_dial = backup_root.find('Dial')
    assert backup_dial is not None and backup_dial.find('Number').text == BACKUP
    assert 'backup number' in backup_resp.text.lower()
    assert live_ring.active('EXAMPLE')[0]['dial_state'] == 'ringing_backup'

    # Backup answers -> dashboard alert is marked answered and cleared from active ringing queue.
    done = _post_twilio(client, app, backup_dial.attrib['action'], DialCallStatus='completed')
    assert [node.tag for node in ElementTree.fromstring(done.data)] == ['Hangup']
    assert live_ring.active('EXAMPLE') == []


@pytest.mark.parametrize('utterance', [
    "Don't transfer me to a human",
    'I do not want to speak to a person',
    'Do you have a real team behind this?',
])
def test_negated_or_capability_mentions_do_not_trigger_handover(client, app, configured, utterance):
    live_ring.clear('EXAMPLE')
    _set_phone(configured, handover_number=TEAM)
    incoming = phone(client, app)
    response = phone(client, app, _gather_path(incoming), SpeechResult=utterance, Confidence='0.95')
    assert ElementTree.fromstring(response.data).find('Dial') is None
    assert live_ring.active('EXAMPLE') == []


def test_dashboard_only_ring_when_no_handover_number_configured(client, app, configured):
    live_ring.clear('EXAMPLE')
    incoming = phone(client, app)
    response = phone(client, app, _gather_path(incoming), Digits='0')
    assert '<Dial' not in response.text
    alerts = live_ring.active('EXAMPLE')
    assert len(alerts) == 1
    assert alerts[0]['dial_state'] == 'dashboard_only'
    assert alerts[0]['channel'] == 'phone'


def test_live_ring_admin_api_auth_csrf_tenant_isolation_and_ack(app, client):
    from tests.conftest import set_test_identity
    live_ring.clear('EXAMPLE')
    live_ring.clear('OTHER')

    # Unauthenticated request rejected.
    assert client.get('/admin/api/live-ring?tenant=EXAMPLE').status_code == 401

    a1 = live_ring.ring('EXAMPLE', channel='phone', caller='+447700900123',
                        summary='Caller asked for a plumber', dial_state='ringing_team', reference='ref-a1')
    a2 = live_ring.ring('OTHER', channel='web', caller='Website visitor',
                        summary='Other tenant visitor', dial_state='dashboard_only', reference='ref-a2')

    with client.session_transaction() as state:
        set_test_identity(client, state, {
            'id': 'ring-owner',
            'email': 'ring-owner@example.test',
            'roles': ['business_owner'],
            'tenant': 'EXAMPLE',
        })

    res = client.get('/admin/api/live-ring?tenant=EXAMPLE')
    assert res.status_code == 200
    assert 'no-store' in (res.headers.get('Cache-Control') or '')
    ids = [row['id'] for row in res.get_json()['alerts']]
    assert ids == [a1['id']]

    # Cannot acknowledge another tenant's alert.
    cross = client.post(
        f"/admin/api/live-ring/{a2['id']}/ack?tenant=EXAMPLE",
        json={'status': 'answered'},
    )
    assert cross.status_code == 404

    # Invalid alert id or invalid status rejected with 400.
    assert client.post(
        '/admin/api/live-ring/not-hex/ack?tenant=EXAMPLE',
        json={'status': 'answered'},
    ).status_code == 400
    assert client.post(
        f"/admin/api/live-ring/{a1['id']}/ack?tenant=EXAMPLE",
        json={'status': 'bogus'},
    ).status_code == 400

    # Invalid CSRF token rejected.
    assert client.post(
        f"/admin/api/live-ring/{a1['id']}/ack?tenant=EXAMPLE",
        json={'status': 'answered'},
        headers={'X-CSRF-Token': 'invalid-csrf-token'},
    ).status_code == 403

    # Valid ack clears active alert.
    ack = client.post(
        f"/admin/api/live-ring/{a1['id']}/ack?tenant=EXAMPLE",
        json={'status': 'answered'},
    )
    assert ack.status_code == 200 and ack.get_json()['ok'] is True
    assert client.get('/admin/api/live-ring?tenant=EXAMPLE').get_json()['alerts'] == []
    assert len(live_ring.active('OTHER')) == 1
    live_ring.clear('OTHER')
