"""Synthetic customer-owned Twilio and Resend journeys, including signed callbacks."""
from dataclasses import replace
import json

import pytest
from twilio.request_validator import RequestValidator

from connectors import owner_channels as providers, business_email
from service import business_channels as channels, channel_routes, owner_connections, channel_worker
from tests.conftest import set_test_identity
from tests.test_business_channel_providers import ACCOUNT, CALL, EMAIL_ID, SECRET, owner, signature, received
from tests.test_agent_modules import operator

PATH = '/admin/api/channel-connections?tenant=EXAMPLE'
ROOT = 'https://agent.example.test'
NUMBER = '+447700900144'
EMAIL = 'support@shop.example.test'
TOKEN = '9' * 32
KEY = 're_' + 'synthetic' * 3


@pytest.fixture(autouse=True)
def isolated(app, monkeypatch):
    monkeypatch.setattr(app.container, 'settings', replace(app.container.settings, BASE_URL=ROOT,
        TWILIO_WHATSAPP_TENANT_MAP={}, TWILIO_AUTH_TOKEN='', WHATSAPP_PROVIDER_MODE='both'))
    for key in ('TWILIO_AUTH_TOKEN', 'V7_PHONE_ACCOUNT_SID', 'V7_PHONE_AUTH_TOKEN', 'V7_EMAIL_WEBHOOK_SECRET',
                'V7_EMAIL_ROUTES_JSON', 'V7_PHONE_ROUTES_JSON', 'V7_CHANNEL_RESEND_API_KEY'):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv('V7_CHANNEL_WORKER', 'true')
    monkeypatch.setenv('V7_SYNC_ENCRYPTION_KEY', 'fixture-' * 6)
    channel_routes.invalidate()
    yield
    channel_routes.invalidate()


@pytest.fixture
def provider(monkeypatch):
    calls = []

    def api(url, **options):
        calls.append((url, options))
        if url.endswith('/IncomingPhoneNumbers.json'):
            return {'incoming_phone_numbers': [{'account_sid': ACCOUNT, 'phone_number': NUMBER,
                    'capabilities': {'voice': True}, 'voice_url': ROOT+'/channels/phone/incoming',
                    'voice_method': 'POST'}]}
        if url.endswith('/Channels/Senders'):
            return {'senders': [{'sender_id': 'whatsapp:'+NUMBER, 'account_sid': ACCOUNT, 'status': 'ONLINE',
                    'webhook': {'callback_url': ROOT+'/whatsapp/webhook', 'callback_method': 'POST'}}]}
        if url.endswith('/domains'):
            return {'data': [{'name': EMAIL.split('@')[1], 'status': 'verified',
                              'capabilities': {'sending': 'enabled', 'receiving': 'enabled'}}]}
        if url.endswith('/webhooks'):
            return {'signing_secret': SECRET} if options.get('create') else {'data': []}
        pytest.fail('Unexpected provider call')
    monkeypatch.setattr(providers, '_api', api)
    return calls


def status(client, name):
    response = client.get(PATH+'&channel='+name)
    assert response.status_code == 200, response.text
    return response.json


def submit(client, name, action='connect', **overrides):
    data = {'channel': name, 'confirmed': True, 'action': action, 'revision': status(client, name)['revision']}
    if action == 'connect':
        data.update({'token': KEY, 'recipient': EMAIL} if name == 'email' else
                    {'account': ACCOUNT, 'token': TOKEN, 'recipient': NUMBER})
    return client.post(PATH, json={**data, **overrides})


def connect(client, name):
    response = submit(client, name)
    assert response.status_code == 200, response.text
    assert response.json['connected']
    assert TOKEN not in response.text and SECRET not in response.text and KEY not in response.text
    return response.json


def enable(client, name):
    path = '/admin/api/business-channels?tenant=EXAMPLE'
    before = client.get(path).json
    assert before['channels'][name]['configured']
    assert before['grants'][name]
    settings = before['settings']
    assert not settings[name]['enabled']
    settings[name].update(enabled=True, privacy_confirmed=True)
    result = client.put(path, json={'settings': settings, 'revision': before['revision']})
    assert result.status_code == 200, result.text


def signed(client, path, values, token=TOKEN):
    sig = RequestValidator(token).compute_signature(ROOT+path, values)
    return client.post(path, data=values, headers={'X-Twilio-Signature': sig})


def test_call_binding_requires_consent_and_exact_account_and_preserves_explicit_blocks(client, app, provider):
    owner(client)
    assert submit(client, 'phone', confirmed=False).status_code == 400
    assert submit(client, 'phone', revision='stale').status_code == 409
    assert not provider
    connect(client, 'phone')
    assert provider[0][1]['params'] == {'PhoneNumber': NUMBER}
    assert TOKEN not in json.dumps(app.container.storage.read_json('EXAMPLE', owner_connections.VAULT))
    assert TOKEN not in json.dumps(app.container.storage.read_json('EXAMPLE', channel_routes.FILENAME))
    enable(client, 'phone')
    path = '/channels/phone/incoming'
    data = {'AccountSid': ACCOUNT, 'CallSid': CALL, 'To': NUMBER, 'From': '+447700900299', 'Direction': 'inbound'}
    assert signed(client, path, data, 'another').status_code == 403
    assert signed(client, path, {**data, 'AccountSid': 'AC'+'3'*32}).status_code == 403
    assert signed(client, path, data).status_code == 200
    assert submit(client, 'phone', 'disconnect').json['error'] == 'disable_first'
    app.container.storage.write_json('EXAMPLE', channels.GRANTS_FILE, {'phone': False, 'email': False})
    assert signed(client, path, data).status_code == 503


def test_whatsapp_connect_receive_and_revoke(client, app, provider, monkeypatch):
    owner(client)
    connect(client, 'whatsapp')
    monkeypatch.setattr('routes.whatsapp_routes._process', lambda *args: 'Welcome to the shop')
    data = {'AccountSid': ACCOUNT, 'MessageSid': 'SMcustomer', 'To': 'whatsapp:'+NUMBER,
            'From': 'whatsapp:+447700900211', 'Body': 'hello'}
    path = '/whatsapp/webhook'
    assert signed(client, path, data, 'wrong').status_code == 403
    assert signed(client, path, {**data, 'AccountSid': 'AC'+'3'*32}).status_code == 403
    reply = signed(client, path, data)
    assert reply.status_code == 200 and 'Welcome to the shop' in reply.text
    assert submit(client, 'whatsapp', 'disconnect').json['connected'] is False
    assert signed(client, path, data).status_code in (403, 503)
    assert not app.container.storage.read_json('EXAMPLE', owner_connections.VAULT)


def test_resend_owner_receives_only_matching_domain_signed_for_this_connection(client, app, provider, monkeypatch):
    owner(client)
    assert submit(client, 'email', recipient='support@other.example.test').json['error'] == 'domain_not_ready'
    connect(client, 'email')
    creation = provider[-1][1]['create']
    assert creation['events'] == ['email.received']
    path = creation['endpoint'].removeprefix(ROOT)
    assert path.startswith('/channels/email/webhook?link=')
    assert client.get('/admin/api/business-email-setup?tenant=EXAMPLE').json['can_enable']
    enable(client, 'email')
    message = {'email_id': EMAIL_ID, 'from': 'Visitor <visitor@example.net>', 'to': [EMAIL]}
    raw = json.dumps({'type': 'email.received', 'data': message}).encode()
    assert client.post(path, data=raw).status_code == 403
    assert client.post(path+'x', data=raw, headers=signature(raw)).status_code == 403
    assert client.post(path, data=raw, headers=signature(raw)).json['queued']
    calls = []

    def fetch(identifier, **kwargs):
        calls.append(kwargs)
        return received(to=[EMAIL])

    monkeypatch.setattr(business_email, 'receive', fetch)
    monkeypatch.setattr(channel_worker, '_answer', lambda *args, **kwargs: 'Thank you.')
    channel_worker.process_one(app.container, 'EXAMPLE')
    assert calls == [{'api_key': KEY}]
    from service import business_operations as operations
    row = operations.listing('EXAMPLE')[0]
    if row['state'] == 'needs_review':
        operations.decide('EXAMPLE', row['id'], row['version'], 'approve', reply='An approved reply.')
    sent = []
    def transport(method, url, **kwargs):
        sent.append((method, url, kwargs.get('api_key'), kwargs['data']['from']))
        return {'id':'synthetic-sent'}
    monkeypatch.setattr(business_email, '_request', transport)
    assert channel_worker.process_one(app.container, 'EXAMPLE')
    assert sent == [('POST', '/emails', KEY, EMAIL)]


def test_restrictions_fail_closed_and_existing_operator_assignments_survive(client, app, provider, monkeypatch):
    assert client.get(PATH+'&channel=phone').status_code == 401
    with client.session_transaction() as state:
        set_test_identity(client, state, {'role': 'business_staff', 'tenant': 'EXAMPLE', 'id':'staff'})
    assert client.get(PATH+'&channel=phone').status_code == 403
    owner(client)
    assert client.get(PATH.replace('EXAMPLE', 'OTHER')+'&channel=phone').status_code == 403
    monkeypatch.setenv('V7_PHONE_ROUTES_JSON', json.dumps({NUMBER: 'OTHER'}))
    assert submit(client, 'phone').json['error'] == 'route_in_use'
    app.container.storage.write_json('EXAMPLE', channels.GRANTS_FILE, {'phone': False, 'email': False})
    assert submit(client, 'email').json['error'] == 'channel_restricted'
    assert not provider
    connect(client, 'whatsapp')
    operator(client)
    path = '/admin/api/channel-routes?tenant=EXAMPLE'
    value = client.get(path).json
    assert '_owner' not in value['routes']
    value['routes']['whatsapp_twilio'] = []
    assert client.put(path, json=value).status_code == 409


def test_provider_preflight_fails_closed_without_changing_routes(client, provider, monkeypatch):
    owner(client)
    def other(url, **kwargs):
        return {'incoming_phone_numbers': [{'account_sid': ACCOUNT, 'phone_number': NUMBER,
                'capabilities': {'voice': True}, 'voice_url': 'https://elsewhere.example.test/', 'voice_method': 'POST'}]}
    monkeypatch.setattr(providers, '_api', other)
    assert submit(client, 'phone').json['error'] == 'callback_required'
    assert not status(client, 'phone')['connected']
    assert submit(client, 'phone', recipient='+447700900111').json['error'] == 'number_not_found'


def test_account_reuse_revalidates_second_number_and_leaves_the_first_link_intact(client, provider):
    owner(client)
    first = connect(client, 'phone')
    data = {'action':'connect', 'channel':'whatsapp', 'confirmed':True, 'reuse':True,
            'revision':first['revision'], 'recipient':'+447700900155'}
    assert client.post(PATH, json=data).json['error'] == 'number_not_found'
    assert client.post(PATH, json={**data, 'recipient':NUMBER}).json['connected']
    assert provider[-1][1]['account'] == ACCOUNT
    assert provider[-1][1]['token'] == TOKEN
    assert submit(client, 'phone', 'disconnect').status_code == 200
    assert not status(client, 'phone')['connected']
    assert status(client, 'whatsapp')['connected']
    assert status(client, 'whatsapp')['reuse'] == ''


def test_disconnect_email_removes_authority_and_old_callback_cannot_enqueue(client, app, provider):
    owner(client)
    connect(client, 'email')
    callback = provider[-1][1]['create']['endpoint'].removeprefix(ROOT)
    assert submit(client, 'email', 'disconnect').status_code == 200
    assert client.get('/admin/api/business-email-setup?tenant=EXAMPLE').json['state'] == 'not_started'
    assert app.container.storage.read_json('EXAMPLE', owner_connections.VAULT) == {}
    assert client.post(callback, data=b'{}', headers=signature(b'{}')).status_code == 403
    assert EMAIL not in channels.bindings('email')


def test_unverified_number_and_reused_webhook_must_match_exact_target(monkeypatch):
    endpoint = ROOT+'/channels/email/webhook?link=example'
    monkeypatch.setattr(providers.time, 'sleep', lambda _: None)
    def api(url, **kwargs):
        assert 'create' not in kwargs
        if url.endswith('/domains'):
            return {'data':[{'name':'shop.example.test', 'status':'verified',
                             'capabilities':{'sending':'enabled', 'receiving':'enabled'}}]}
        if url.endswith('/webhooks'):
            return {'data':[{'endpoint':endpoint, 'id':EMAIL_ID}]}
        return {'endpoint':endpoint+'wrong', 'signing_secret': SECRET, 'status':'enabled', 'events':['email.received']}
    monkeypatch.setattr(providers, '_api', api)
    with pytest.raises(providers.SetupError, match='webhook_disabled'):
        providers.resend(EMAIL, KEY, endpoint)


def test_secrets_never_sent_to_redirect_or_exposed_in_errors(client, monkeypatch):
    owner(client)
    sent = []
    def redirect(method, url, **options):
        sent.append((method, url, options['allow_redirects']))
        return type('Response', (), {'status_code':302, 'content':TOKEN.encode()})()
    monkeypatch.setattr(providers.requests, 'request', redirect)
    response = submit(client, 'phone')
    assert response.json == {'error':'provider_unavailable'}
    assert sent == [('GET', 'https://api.twilio.com/2010-04-01/Accounts/'+ACCOUNT+'/IncomingPhoneNumbers.json', False)]
    assert submit(client, 'phone', account='AC../unsafe').json == {'error':'invalid_twilio_details'}
    assert len(sent) == 1
