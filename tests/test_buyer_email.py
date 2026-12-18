"""Synthetic Resend thread with real intake, generation, approval gates and delivery adapter."""
import json
import time
from dataclasses import replace

import pytest

from connectors import business_email
from service import channel_worker, subscriptions, business_operations
from tests.test_business_channel_providers import configured as _configured, received, signature

configured = _configured
APPLY = 'https://vertex-seven.com/console/?apply=1'


def test_two_questions_and_thread_correction(client, app, configured, monkeypatch):
    from service.tenant_access import register
    configured.settings = replace(configured.settings, PLATFORM_MARKETING_TENANT='EXAMPLE',
                                  BASE_URL='https://vertex-seven.com')
    register('EXAMPLE')
    with app.app_context():
        subscriptions.grant_complimentary_scale('EXAMPLE')
    configured.invalidate_tenant('EXAMPLE')
    inbox = '00000000-0000-4000-8000-000000000002'
    thread = '00000000-0000-4000-8000-000000000003'
    monkeypatch.setenv('V7_EMAIL_INBOX_ROUTES_JSON', json.dumps({inbox:'business@example.com'}))
    messages = ['How much is setup assistance?', 'No, monthly subscriptions?\n\n> How much is setup assistance?',
                'What’s included in each? Where do I buy it?']
    sends = []

    def provider(method, path, **kwargs):
        if method == 'POST':
            sends.append((path, kwargs['data']))
            return {'id': 'accepted-'+str(len(sends))}
        identifier = path.rsplit('/', 1)[-1]
        return received(id=identifier, direction='inbound', subject='Re: Setup assistance',
                        text=messages[int(identifier[-1])-4])

    monkeypatch.setattr(business_email, '_request', provider)
    for i in range(4,7):
        start = time.perf_counter()
        identifier = '00000000-0000-4000-8000-00000000000'+str(i)
        event = {'type':'inbox.email.received', 'data':{
            'email_id':identifier,'inbox_id':inbox,'thread_id':thread,
            'email':{'id':identifier, 'direction':'inbound','from':'visitor@example.net','to':['business@example.com']}}}
        raw = json.dumps(event).encode()
        res = client.post('/channels/email/webhook', data=raw, content_type='application/json', headers=signature(raw))
        received_at = time.perf_counter()
        assert res.status_code == 200
        with app.app_context():
            assert channel_worker.process_one(configured, 'EXAMPLE')
            drafted_at = time.perf_counter()
            assert channel_worker.process_one(configured, 'EXAMPLE')
        sent_at = time.perf_counter()
        print('synthetic stages ms', [round(1000 * d) for d in (
            received_at-start, drafted_at-received_at, sent_at-drafted_at)])
        job = business_operations.get('EXAMPLE', res.json['reference'])
        print('synthetic mail ms', round((time.perf_counter()-start)*1000), job['state'], sends[-1][1]['text'][:100])
        assert job['state']=='completed'
        assert thread in sends[-1][0] and sends[-1][0].endswith(identifier+'/reply')
    first, second, third = [data for _, data in sends]
    assert '£100' in first['text'] and 'optional' in first['text']
    assert '£99' in second['text'] and '£100' not in second['text']
    for kind in ('text','html'):
        assert '5 staff accounts' in third[kind] and APPLY in third[kind]
        assert 'approval' in third[kind].lower() and 'AI-assisted reply' in third[kind]
    assert third['text'].count(APPLY)==1 and third['html'].count('href="'+APPLY+'"')==1
    assert third['headers']['Auto-Submitted']=='auto-replied'


def test_sensitive_subject_and_untrusted_html(monkeypatch):
    monkeypatch.setattr(subscriptions, 'internal_business', lambda _: True)
    for subject in ('Refund needed', 'Cancel my subscription', 'Change payment card', 'Book an appointment', 'Update address'):
        job = {'tenant':'EXAMPLE','payload':{'subject':subject,'text':'monthly subscriptions'}}
        assert channel_worker._public_buyer_email(None, job, '') is None
    parts = business_email._email_parts('<img src=x> https://studio.example/signup?a=1&b=2')
    assert '<img' not in parts['html']
    assert 'href="https://studio.example/signup?a=1&amp;b=2"' in parts['html']


@pytest.mark.parametrize('subject, body, expected', [
    ('', 'How long is a boiler service?', '45 minutes'),
    ('Service duration', 'How long is a boiler service?', '45 minutes'),
    ('Pricing', 'What are the subscription prices?', 'Starter'),
    ('Plans', 'Can you send me a link to see your plans?', '#pricing'),
    ('Plans', 'Compare your subscription plans', '#pricing'),
    ('Plans', 'How can I apply for Starter?', 'apply=1'),
])
def test_public_email(client, app, configured, monkeypatch, subject, body, expected):
    from service import plan_catalog
    from service.ai_disclosure import EMAIL_NOTICE
    from service.tenant_access import register
    from tests.test_business_channel_providers import EMAIL_ID, intake

    monkeypatch.delenv('OPENAI_API_KEY', raising=False)
    if 'boiler' in body:
        configured.storage.write_json('EXAMPLE', 'faq.json', [
            {'q': body, 'a': 'A standard boiler service takes 45 minutes.'}])
    else:
        configured.settings = replace(configured.settings, PLATFORM_MARKETING_TENANT='EXAMPLE',
                                      BASE_URL='https://vertex-seven.com')
        register('EXAMPLE')
        with app.app_context():
            subscriptions.grant_complimentary_scale('EXAMPLE')
    configured.invalidate_tenant('EXAMPLE')
    sent = []

    def provider(method, path, **kwargs):
        if method == 'GET':
            return received(id=EMAIL_ID, subject=subject, text=body)
        assert method == 'POST' and path == '/emails'
        sent.append(kwargs['data'])
        return {'id': 'synthetic'}

    monkeypatch.setattr(business_email, '_request', provider)
    ref = intake(client).json['reference']
    with app.app_context():
        assert channel_worker.process_one(configured, 'EXAMPLE')
        draft = business_operations.get('EXAMPLE', ref)
        assert expected in draft['reply'], draft['reply']
        assert draft['state'] == 'approved'
        assert channel_worker.process_one(configured, 'EXAMPLE')
        assert business_operations.get('EXAMPLE', ref)['state'] == 'completed'
    assert len(sent) == 1 and EMAIL_NOTICE in sent[0]['text']
    if subject:
        assert sent[0]['subject'] == 'Re: '+subject
    for content in (draft['reply'], sent[0]['text'], sent[0]['html']):
        assert expected in content
        if expected == '#pricing':
            assert 'https://vertex-seven.com/#pricing' in content
            assert all(p['name'] in content for p in plan_catalog.public_plans() if p['purchasable'])
        assert ('apply=1' in content) == (expected == 'apply=1')


def test_email_plan_links_respect_current_availability(app, configured, monkeypatch):
    from service import plan_catalog
    from service.tenant_access import register

    monkeypatch.delenv('OPENAI_API_KEY', raising=False)
    configured.settings = replace(configured.settings, PLATFORM_MARKETING_TENANT='EXAMPLE',
                                  BASE_URL='https://vertex-seven.com')
    register('EXAMPLE')
    with app.app_context():
        subscriptions.grant_complimentary_scale('EXAMPLE')
        configured.storage.write_json('EXAMPLE', 'website_destinations.json', [
            {'id': 'platform_plans', 'label': 'Plans', 'purpose': 'Compare plans',
             'url': 'https://vertex-seven.com/#pricing', 'enabled': False}])
        configured.invalidate_tenant('EXAMPLE')
        runtime = configured.for_tenant('EXAMPLE')

        def answer(body):
            job = {'tenant': 'EXAMPLE', 'payload': {'subject': 'Plans', 'text': body}, 'test_history': []}
            return channel_worker._public_buyer_email(runtime, job, body)

        overview = answer('Compare plans')
        assert 'Starter' in overview and 'https://' not in overview
        monkeypatch.setitem(plan_catalog.PLANS['scale'], 'purchasable', False)
        unavailable = answer('How can I apply for Scale?')
        assert 'not open' in unavailable and 'https://' not in unavailable
        monkeypatch.setattr('service.business_applications.settings', lambda **kwargs: {'intake_enabled': False})
        closed = answer('How can I apply for Starter?')
        assert 'closed' in closed and 'https://' not in closed


def test_independent_email_subject_stays_in_context():
    for subject in ('Request a quote', 'Cancel my appointment', 'How much does it cost?'):
        payload = {'subject': subject, 'text': 'How long is a boiler service?'}
        combined = business_email.question_text(payload)
        assert subject in combined
        assert channel_worker._email_faq_body(None, payload, combined) == combined
