"""A caller who gives the callback number in the request is read back and saved without a review queue."""
import pytest

from service import analytics_db, business_operations as operations, phone_callback
from tests.test_business_channel_providers import configured as _configured, phone
from tests.test_voice_turns import gather

configured = _configured

SYNTHETIC = '07700 900455'


@pytest.mark.parametrize('text', [
    'Can you call me back on 07700 900455',
    'Could you call me back? My number is 07700 900455',
    'please call me back, number is 07700-900-455.',
    'Call me back at 07700900455 please',
])
def test_request_with_a_number_is_a_callback_turn(text):
    assert phone_callback.is_request(text)
    state, prompt = phone_callback.advance(text, '07700900002')
    assert state['phone'] == '07700900455' and state['ready'] and 'Say yes' in prompt


@pytest.mark.parametrize('text', [
    'call me back tomorrow', 'call me back on 12345', 'call me back on 07700 90045',
    'call me back on 07700 900455 or 07700 900456', 'what is your number 07700 900455',
])
def test_other_phrasing_is_not_a_callback_turn(text):
    assert not phone_callback.is_request(text)
    assert phone_callback.advance(text, '07700900002') is None


def test_plain_request_still_uses_the_caller_id():
    state, _ = phone_callback.advance('call me back', '07700900002')
    assert state['phone'] == '07700900002'


def test_inline_number_is_confirmed_and_saved_once_without_waiting(client, app, configured):
    configured.storage.write_json('EXAMPLE', 'sales_actions.json', {
        'consultation': {'enabled': False, 'slots': []}, 'quote': {'enabled': False}, 'callback': {'enabled': True}})
    path = gather(phone(client, app)).get('action')
    first = phone(client, app, path, SpeechResult='Can you call me back on ' + SYNTHETIC, Confidence='0.95')
    assert '<Redirect' not in first.text and '4 5 5' in first.text and 'Say yes' in first.text
    assert not operations.listing('EXAMPLE')
    assert SYNTHETIC.replace(' ', '') not in gather(first).get('action')
    for _ in range(2):
        done = phone(client, app, gather(first).get('action'), SpeechResult='yes', Confidence='0.99')
        assert 'Callback request saved' in done.text
    jobs = operations.listing('EXAMPLE')
    assert len(jobs) == 1 and jobs[0]['payload']['confirmed_callback']
    leads = analytics_db.get_leads(tenant='EXAMPLE', lead_id='phone:callback:' + jobs[0]['id'])
    assert len(leads) == 1 and leads[0]['phone'] == '07700900455'
    assert 'Goodbye' not in done.text
    answer = phone(client, app, gather(done).get('action'), SpeechResult='What is two plus three?')
    assert '5.' in answer.text and len(operations.listing('EXAMPLE')) == 2
    assert phone(client, app, gather(first).get('action'), SpeechResult='yes').status_code == 204


def test_cancel_callback_and_continue_without_a_lead(client, app, configured):
    configured.storage.write_json('EXAMPLE', 'sales_actions.json', {
        'consultation': {'enabled': False, 'slots': []}, 'quote': {'enabled': False}, 'callback': {'enabled': True}})
    path = gather(phone(client, app)).get('action')
    draft = phone(client, app, path, SpeechResult='Call me back')
    silent = phone(client, app, gather(draft).get('action'))
    cancelled = phone(client, app, gather(silent).get('action'), SpeechResult='cancel')
    assert 'Callback cancelled' in cancelled.text and not operations.listing('EXAMPLE')
    next_turn = phone(client, app, gather(cancelled).get('action'), SpeechResult='What is two plus three?')
    assert '5.' in next_turn.text and len(operations.listing('EXAMPLE')) == 1


@pytest.mark.parametrize('text', [
    'Can someone call me back?', 'Could somebody please ring me back?',
    'Would your team call me back please?', 'Can I request a callback?',
    'Could I get a call back?', 'Can someone from your team call me back?',
])
def test_natural_request_starts_readback_only(text):
    assert phone_callback.is_request(text)
    state, prompt = phone_callback.advance(text, '07700900002')
    assert state['ready'] and 'Say yes' in prompt and '0 7 7 0 0 9 0 0 0 0 2' in prompt
    assert phone_callback.advance('cancel', '07700900002', state) == ({}, 'Callback cancelled.')


@pytest.mark.parametrize('text', [
    "Don't call me back", 'Can someone not call me back?', 'Can someone call him back?',
    'Can someone call me back tomorrow?', 'Do you offer callbacks?', 'Maybe a callback',
    'If necessary can someone call me back?', 'Can someone call me back or email me?',
])
def test_non_request_does_not_start_capture(text):
    assert not phone_callback.is_request(text)
    assert phone_callback.advance(text, '07700900002') is None


def test_natural_callback_waits_for_confirmation(client, app, configured):
    configured.storage.write_json('EXAMPLE', 'sales_actions.json', {
        'consultation': {'enabled': False, 'slots': []}, 'quote': {'enabled': False}, 'callback': {'enabled': True}})
    path = gather(phone(client, app)).get('action')
    first = phone(client, app, path, SpeechResult='Can someone call me back?', Confidence='0.99')
    assert 'Say yes' in first.text and '0 7 7 0 0 9 0 0 0 0 2' in first.text
    assert not operations.listing('EXAMPLE')
    corrected = phone(client, app, gather(first).get('action'), SpeechResult='Use ' + SYNTHETIC, Confidence='0.99')
    assert '4 5 5' in corrected.text and 'Say yes' in corrected.text
    assert not operations.listing('EXAMPLE')
    for _ in range(2):
        done = phone(client, app, gather(corrected).get('action'), SpeechResult='yes', Confidence='0.99')
        assert 'Callback request saved' in done.text
    jobs = operations.listing('EXAMPLE')
    assert len(jobs) == 1 and jobs[0]['payload']['confirmed_callback']
    leads = analytics_db.get_leads(tenant='EXAMPLE', lead_id='phone:callback:' + jobs[0]['id'])
    assert len(leads) == 1 and leads[0]['phone'] == '07700900455'


def test_callback_missing_lead_never_claims_success(client, app, configured, monkeypatch):
    configured.storage.write_json('EXAMPLE', 'sales_actions.json', {
        'consultation': {'enabled': False, 'slots': []}, 'quote': {'enabled': False}, 'callback': {'enabled': True}})
    path = gather(phone(client, app)).get('action')
    first = phone(client, app, path, SpeechResult='Please call me back on ' + SYNTHETIC, Confidence='0.99')
    assert 'Say yes' in first.text
    monkeypatch.setattr(analytics_db, 'upsert_lead', lambda **kwargs: None)
    result = phone(client, app, gather(first).get('action'), SpeechResult='yes', Confidence='0.99')
    assert 'could not verify' in result.text and 'saved' not in result.text.lower()
