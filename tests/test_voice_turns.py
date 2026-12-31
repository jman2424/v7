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
    assert gather(result).find('Say/prosody').get('rate') == '120%'


@pytest.mark.parametrize('question', [
    'What are the memberships?', 'Monthly subscriptions', 'No, monthly',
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
    assert 'includes AI credit' in reply
    assert 'Scale' not in reply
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
    assert 'Press 0' in opening.findtext('Say/prosody')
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
    assert 'Please say' in gather(leave).findtext('Say/prosody')


def test_noise_clarifies_twice_and_review_first_never_quotes(client, app, configured, monkeypatch):
    from tests.test_phone_channel_flow import _change_mode
    monkeypatch.setattr(subscriptions, 'internal_business', lambda tenant: True)
    first = gather(phone(client, app))
    assert first.get('language') == 'en-GB' and 'per month' in first.get('hints')
    retry = phone(client, app, first.get('action'), SpeechResult='Ayesha Khan monthly pricing', Confidence='0.58')
    assert 'say it again' in retry.text and not operations.listing('EXAMPLE')
    retry = phone(client, app, gather(retry).get('action'), SpeechResult='Monthly pricing', Confidence='0.58')
    assert 'Starter' not in retry.text and not operations.listing('EXAMPLE')
    held = phone(client, app, gather(retry).get('action'), SpeechResult='Monthly pricing', Confidence='0.58')
    assert 'saved for the team' in held.text and 'Starter' not in held.text
    _change_mode(configured, 'review')
    call = {'CallSid':'CA'+'b'*32}
    path = gather(phone(client, app, **call)).get('action')
    review = phone(client, app, path, **call, SpeechResult='Monthly pricing', Confidence='0.99')
    assert 'Starter' not in review.text and 'saved for the team' in review.text


def test_public_sales_call_does_not_loop_into_review(client, app, configured, monkeypatch):
    monkeypatch.setattr(subscriptions, 'internal_business', lambda tenant: tenant == 'EXAMPLE')
    monkeypatch.setattr('service.business_applications.settings', lambda **kwargs: {'intake_enabled': True})
    response = phone(client, app)
    for question, expected in [
        ('Hi, what does Vertex Seven do?', 'Vertex Seven'),
        ('How much does it cost a month?', 'Per month'),
        ('Does that include AI credit?', '£10'),
        ('How do I sign up?', 'approval'),
    ]:
        action = gather(response).get('action')
        response = phone(client, app, action, SpeechResult=question, Confidence='0.91')
        prompt = gather(response)
        assert prompt is not None and prompt.get('input') == 'speech dtmf', question
        speech = prompt.find('Say/prosody')
        assert expected in speech.text and speech.get('rate') == '120%'
        assert 'saved for' not in response.text and 'Press 0' not in response.text
    jobs = operations.listing('EXAMPLE')
    assert len(jobs) == 4 and all(job['state'] == 'completed' for job in jobs)


def test_public_answers_respect_closed_intake_and_private_context(monkeypatch):
    from service.public_faq_content import public_phone_answer
    monkeypatch.setattr(subscriptions, 'internal_business', lambda tenant: tenant == 'EXAMPLE')
    monkeypatch.setattr('service.business_applications.settings', lambda **kwargs: {'intake_enabled': False})
    assert 'closed' in public_phone_answer('EXAMPLE', 'How do I sign up?')
    assert not public_phone_answer('OTHER', 'Does that include AI credit?')
    for text in ('Sign me up', 'How do I sign up and change my card?', 'How much is my plan?',
                 'How much is it for my team?', 'Does my account include AI credit?',
                 'How do I get a refund?', 'What does it cost? Cancel it.'):
        assert not public_phone_answer('EXAMPLE', text)


def test_phone_faq_requires_verbatim_public_answer_and_preserves_review():
    from types import SimpleNamespace
    rows = [{'q': 'When do you open?', 'a': 'At nine.'}]
    result = {'intent': 'faq', 'reply': 'At nine.'}
    handler = SimpleNamespace(handle=lambda *a, **kw: result,
                              h_v7=SimpleNamespace(_optional_faq_rows=lambda: rows))
    runtime = SimpleNamespace(handler=handler)
    container = SimpleNamespace(for_tenant=lambda tenant: runtime)
    job = {'tenant': 'EXAMPLE', 'channel': 'phone', 'conversation_id': 'call', 'payload': {'language': 'en-GB'}}

    def routine():
        return channel_worker._answer(container, job, rows[0]['q'])[1]

    assert routine()
    result['reply'] = 'At noon.'
    assert not routine()
    result['reply'] = 'At nine.'
    handler.h_v7.request_copy = lambda: SimpleNamespace(_optional_faq_rows=lambda: [])
    assert not routine()
    del handler.h_v7.request_copy
    rows[0]['public'] = False
    assert not routine()
    rows[0]['public'] = True
    rows.append({'q': 'When do you open?', 'a': 'At ten.'})
    assert not routine()
    rows.pop()
    result['_phone_needs_human'] = True
    assert not routine()
    result.pop('_phone_needs_human')
    rows[0]['q'] = 'Can you refund my invoice?'
    assert not routine()


def test_corrected_callback_confirmed_once(client, app, configured):
    from service import analytics_db
    configured.storage.write_json('EXAMPLE','sales_actions.json',{
        'consultation':{'enabled':False,'slots':[]},'quote':{'enabled':False},'callback':{'enabled':True}})
    path=gather(phone(client,app)).get('action')
    for text, expected in [('Please call me back','Say yes'), ('my name is Aisha','Aisha'),
                           ('no, my name is Aysha','Aysha'), ('postcode SW1A 1AA','S W 1 A'),
                           ('my number is 07700 900455','4 5 5')]:
        response=phone(client,app,path,SpeechResult=text,Confidence='0.95')
        assert expected in response.text, response.text[:380]
        path=gather(response).get('action')
        assert 'Aysha' not in path
    assert not operations.listing('EXAMPLE')
    for _ in range(2):
        result=phone(client,app,path,SpeechResult='yes',Confidence='0.99')
        assert 'Callback request saved' in result.text
    jobs=operations.listing('EXAMPLE')
    assert len(jobs)==1
    leads=analytics_db.get_leads(tenant='EXAMPLE',lead_id='phone:callback:'+jobs[0]['id'])
    assert len(leads)==1 and leads[0]['name']=='Aysha' and leads[0]['phone']=='07700900455'


def test_synthetic_call_journeys(app, client, configured, monkeypatch):
    """CI uses deterministic transcripts. The offline fixture can supply actual local ASR output."""
    import json
    import os
    from pathlib import Path
    from service import analytics_db
    phrases = ['call me back','no my name is maya','yes','monthly subscriptions',
               'what is included in each','where do i buy it']
    if os.environ.get('V7_SYNTHETIC_VOICE_FIXTURE'):
        decoded = json.loads(Path(os.environ['V7_SYNTHETIC_VOICE_FIXTURE']).read_text())
        assert decoded == phrases
        phrases = decoded
    configured.storage.write_json('EXAMPLE','sales_actions.json',{
        'consultation':{'enabled':False,'slots':[]},'quote':{'enabled':False},'callback':{'enabled':True}})
    monkeypatch.setattr(subscriptions,'internal_business',lambda tenant: tenant=='EXAMPLE')
    for sequence, expected in [(0,['Say yes','maya','Callback request saved']),
                               (1,['Per month','Website chat','After approval'])]:
        call={'CallSid':'CA'+str(sequence+3)*32}
        path=gather(phone(client,app,**call)).get('action')
        for index, phrase in enumerate(phrases[sequence*3:sequence*3+3]):
            response=phone(client,app,path,**call,SpeechResult=phrase,Confidence='0.96')
            assert expected[index] in response.text, response.text[:400]
            assert 'https://' not in response.text and 'Press 0' not in response.text
            if index<2:
                path=gather(response).get('action')
    job=next(x for x in operations.listing('EXAMPLE') if x['payload'].get('confirmed_callback'))
    leads=analytics_db.get_leads(tenant='EXAMPLE',lead_id='phone:callback:'+job['id'])
    assert len(leads)==1 and leads[0]['name']=='maya'
