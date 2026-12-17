"""Synthetic Resend thread with real intake, generation, approval gates and delivery adapter."""
import json
import time
from dataclasses import replace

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
