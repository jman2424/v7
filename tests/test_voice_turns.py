"""Offline signed Twilio turns. Timings exclude ASR, provider pauses and audio."""
import statistics
import time
from xml.etree import ElementTree as ET

import pytest

from service import business_operations as operations, channel_worker, subscriptions, plan_catalog
from tests.test_business_channel_providers import configured as _configured, fake_answer, phone

configured = _configured


def gather(response):
    assert response.status_code == 200
    return ET.fromstring(response.data).find('Gather')


def test_monthly_turn_timing(client, app, configured, monkeypatch):
    monkeypatch.setattr(subscriptions, 'internal_business', lambda tenant: tenant == 'EXAMPLE')
    calls = fake_answer(monkeypatch, configured, verified=False)
    durations = []
    for index in range(12):
        call = {'CallSid': f'CA{index:032x}'}
        start = gather(phone(client, app, **call)).get('action')
        before = time.perf_counter()
        result = phone(client, app, start, **call, SpeechResult=[
            "What's the monthly pricing?", "How much per month?", "What’s the monthly pricing?"
        ][index % 3], Confidence='0.95')
        redirect = ET.fromstring(result.data).findtext('Redirect')
        if redirect:
            channel_worker.process_one(configured, 'EXAMPLE')
            result = phone(client, app, redirect, **call)
        durations.append(round((time.perf_counter()-before)*1000, 1))
    print('monthly ms', statistics.median(durations), max(durations), 'worker calls', len(calls),
          'states', {j['state'] for j in operations.listing('EXAMPLE')})
    assert not calls
    for plan in plan_catalog.public_plans():
        assert (plan['name'] in result.text) == plan['purchasable']
    assert 'Press 0' not in result.text
    assert gather(result).find('Say/prosody').get('rate') == '110%'


@pytest.mark.parametrize('question', [
    'Monthly prices?', 'What is your monthly price?', 'What is the month lee pricing?',
    'How much a month?', 'How much is V Seven per month?', 'Whats the monthly prizing?',
    'How much do you charge per month?', 'What is the monthly price in?',
])
def test_public_pricing_is_catalogue_driven(monkeypatch, question):
    from service.public_faq_content import public_phone_answer
    monkeypatch.setattr(subscriptions, 'internal_business', lambda tenant: tenant == 'EXAMPLE')
    monkeypatch.setitem(plan_catalog.PLANS['starter'], 'monthly_pence', 4215)
    monkeypatch.setitem(plan_catalog.PLANS['scale'], 'purchasable', False)
    reply = public_phone_answer('EXAMPLE', question)
    assert '42 pounds and 15 pence' in reply and 'Scale' not in reply
    assert 'AI credit is separate' in reply
    assert not public_phone_answer('OTHER', question)


@pytest.mark.parametrize('question', [
    'How much per month am I paying?', 'What is my monthly pricing?', 'Refund my last payment',
    'What is the monthly pricing? Change my plan.', 'Can you give me a bespoke monthly quote?',
    'What is our monthly bill?', 'How much per month? Book it.', 'Update my payment details',
])
def test_private_and_consequential_turns_never_read_generic_faq(client, app, configured, monkeypatch, question):
    monkeypatch.setattr(subscriptions, 'internal_business', lambda tenant: True)
    fake_answer(monkeypatch, configured, verified=True)
    action = gather(phone(client, app)).get('action')
    poll = ET.fromstring(phone(client, app, action, SpeechResult=question).data).findtext('Redirect')
    assert poll and channel_worker.process_one(configured, 'EXAMPLE')
    result = phone(client, app, poll)
    assert 'saved for the team' in result.text and 'starting price' not in result.text
    assert gather(result).get('input') == 'speech dtmf'


def test_interruptible_answer_duplicate_and_stale_poll(client, app, configured, monkeypatch):
    monkeypatch.setattr(subscriptions, 'internal_business', lambda tenant: True)
    calls = fake_answer(monkeypatch, configured)
    opening = gather(phone(client, app))
    assert 'Press 0' in opening.findtext('Say')
    action = opening.get('action')
    poll = ET.fromstring(phone(client, app, action, SpeechResult='When do you open?').data).findtext('Redirect')
    assert channel_worker.process_one(configured, 'EXAMPLE')
    first = phone(client, app, poll)
    assert ET.fromstring(first.data)[0].tag == 'Gather'
    assert 'starting price' in gather(first).findtext('Say/prosody')
    assert 'Press 0' not in first.text
    second = gather(first).get('action')
    for _ in range(2):
        response = phone(client, app, second, SpeechResult='How much per month?')
        assert 'Starter' in response.text and 'Press 0' not in response.text
    assert phone(client, app, second, SpeechResult='Something different').status_code == 204
    assert phone(client, app, poll).status_code == 204
    assert phone(client, app, action, SpeechResult='When do you open?').status_code == 204
    assert len(calls) == 1 and len(operations.listing('EXAMPLE')) == 2
    leave = phone(client, app, gather(response).get('action'), Digits='0')
    assert 'Please say' in gather(leave).findtext('Say')


def test_noise_clarifies_once_and_review_first_never_quotes(client, app, configured, monkeypatch):
    from tests.test_phone_channel_flow import _change_mode
    monkeypatch.setattr(subscriptions, 'internal_business', lambda tenant: True)
    first = gather(phone(client, app))
    assert first.get('language') == 'en-GB' and 'per month' in first.get('hints')
    retry = phone(client, app, first.get('action'), SpeechResult='Monthly pricing', Confidence='0.58')
    assert 'say it again' in retry.text and not operations.listing('EXAMPLE')
    held = phone(client, app, gather(retry).get('action'), SpeechResult='Monthly pricing', Confidence='0.58')
    assert 'saved for the team' in held.text and 'Starter' not in held.text
    _change_mode(configured, 'review')
    call = {'CallSid':'CA'+'b'*32}
    path = gather(phone(client, app, **call)).get('action')
    review = phone(client, app, path, **call, SpeechResult='Monthly pricing', Confidence='0.99')
    assert 'Starter' not in review.text and 'saved for the team' in review.text
