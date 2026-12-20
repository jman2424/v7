"""Signed Meta buyer turns through the real V7 dispatcher and HTTP adapter."""
from dataclasses import replace
from types import SimpleNamespace
import time

import pytest

from connectors import whatsapp
from service import subscriptions, plan_catalog
from tests.test_whatsapp_webhook import cloud_post, _cloud_payload

ORIGIN = 'https://vertex-seven.com'
APPLY = ORIGIN+'/console/?apply=1'


@pytest.fixture
def buyer(app, client, monkeypatch):
    from service.tenant_access import register
    monkeypatch.delenv('OPENAI_API_KEY', raising=False)
    root = app.container
    tenant = 'EXAMPLE'
    root.settings = replace(root.settings, BASE_URL=ORIGIN, PLATFORM_MARKETING_TENANT=tenant,
                            WHATSAPP_APP_SECRET='configured-secret', WHATSAPP_TOKEN='test-token',
                            WHATSAPP_PHONE_ID='phone-id')
    register(tenant)
    with app.app_context():
        subscriptions.grant_complimentary_scale(tenant)
        assert subscriptions.internal_business(tenant)
    root.invalidate_tenant(tenant)
    sent = []

    def post(url, **kwargs):
        assert url.endswith('/messages')
        sent.append(kwargs['json'])
        return SimpleNamespace(status_code=200, json=lambda: {'messages':[{'id':f'out-{len(sent)}'}]})

    monkeypatch.setattr(whatsapp.requests, 'post', post)

    def ask(question, *, sender='447700900123', recipient='phone-id', mid=None):
        payload = _cloud_payload(recipient)
        msg = payload['entry'][0]['changes'][0]['value']['messages'][0]
        msg.update(id=mid or f'wamid.fixture-{len(sent)}', text={'body':question})
        msg['from'] = sender
        before = time.perf_counter()
        count = len(sent)
        response = cloud_post(client, payload)
        assert response.status_code == 200
        assert len(sent) == count+1 and sent[-1]['to'] == sender
        body = sent[-1]['text']['body']
        print('SYNTHETIC', round((time.perf_counter()-before)*1000), repr(body[:500]))
        assert body.strip()
        return body
    ask.sent = sent
    return ask


def test_recurring_correction_and_next_step(buyer):
    first = buyer('what are the meberhips')
    second = buyer('monthly subscriptions')
    details = buyer("what’s included in each?")
    third = buyer('where do I buy it?')
    for plan in plan_catalog.public_plans():
        if plan['purchasable']:
            assert plan['channel_summary'] in details
            assert f"{plan['staff_accounts']} staff accounts" in details
    assert 'setup' not in details.lower() and 'https://' not in details
    for answer in [first, second]:
        assert 'Starter' in answer and 'Business' in answer
        assert 'setup' not in answer.lower() and 'https://' not in answer and len(answer)<240
    assert third.count(APPLY)==1 and 'approv' in third.lower()
    assert buyer('send me the link again').count(APPLY) == 1


def test_apply_journey(buyer):
    for question in ('where can I get the subscription?', 'a place to sign up'):
        reply = buyer(question)
        assert reply.count(APPLY)==1 and 'approv' in reply.lower()


def test_correction_does_not_mix_assistance_credit_or_old_plan(buyer, monkeypatch):
    monkeypatch.setitem(plan_catalog.PLANS['business'], 'monthly_pence', 20725)
    monkeypatch.setitem(plan_catalog.PLANS['scale'], 'purchasable', False)
    setup = buyer('How much is the setup fee?')
    assert '£100' in setup and 'optional' in setup and 'once' in setup and 'Starter' not in setup
    for turn in ['No, monthly', 'I meant the recurring plans', 'monthly subscriptions, not setup']:
        reply = buyer(turn)
        assert '£207.25' in reply and 'Scale' not in reply and '£100' not in reply
    assert APPLY in buyer('where do I get it?')
    assert 'separate' in buyer('Does that include AI credits?')
    assert 'not open' in buyer('Is Scale available?')
    assert 'apply=' not in buyer('Can I subscribe to Scale?')


def test_unknown_context_and_disabled_link(buyer, app, monkeypatch):
    assert 'https://' not in buyer('where do I get it?', sender='447700900134')
    app.container.storage.write_json('EXAMPLE', 'website_destinations.json', [
        {'id':'platform_apply','label':'Apply','url':APPLY,'purpose':'Apply for a plan','enabled':False}])
    app.container.invalidate_tenant('EXAMPLE')
    body = buyer('a place to sign up')
    assert 'team' in body and 'https://' not in body
    monkeypatch.setattr('service.business_applications.settings', lambda **kwargs: {'intake_enabled':False})
    body = buyer('where can I get the subscription?')
    assert 'closed' in body and 'https://' not in body


def test_approved_pages_are_tenant_scoped(buyer, app):
    import shutil
    from pathlib import Path
    root = app.container
    base = Path(root.storage.business_root)
    shutil.copytree(base/'EXAMPLE', base/'STUDIO')
    pages = [('signup','Subscription'), ('book','Booking'), ('quote','Quote'),
             ('policy','Privacy policy'), ('help','Support')]
    root.storage.write_json('STUDIO', 'website_destinations.json', [
        {'id':key,'label':label,'url':'https://studio.example/'+key,'purpose':label,'enabled':True}
        for key,label in pages])
    root.storage.write_json('STUDIO','faq.json',[
        {'q':'How much is a membership?', 'a':'Studio membership is £31 per month.'},
        {'q':'What is included in each membership?', 'a':'Studio membership includes four classes per month.'} ])
    root.settings = replace(root.settings, WHATSAPP_META_TENANT_MAP={
        'phone-id':'EXAMPLE','studio-inbox':'STUDIO'})
    with subscriptions.connection('STUDIO') as db:
        db.execute("INSERT INTO billing_plan_state(tenant,selected_plan,active_plan) VALUES ('STUDIO','business','business')")
        db.execute("INSERT INTO billing_contracts(tenant,kind,ref,status,next_due) VALUES ('STUDIO','platform','fixture','active',?)",
                   (int(time.time()+3600),))
    branding = root.storage.read_json('STUDIO','branding.json')
    branding.setdefault('widget', {})['assistant_name'] = 'Luna'
    root.storage.write_json('STUDIO','branding.json', branding)
    root.invalidate_tenant('STUDIO')
    assert '£99' in buyer('How much is a membership?')
    assert APPLY in buyer('where can I get the subscription?')
    for text, expected in [('How much is a membership?', '£31'), ('Where can I get the subscription?', 'signup'),
                            ('what are the meberhips','£31'), ('monthly subscriptions','£31'),
                            ('what’s included in each?', 'four classes'), ('where do I buy it?', 'signup'),
                            ('send the link again', 'signup'),
                            ('Where can I book?', 'book'), ('Send me a quote link', 'quote'),
                            ('Where is your privacy policy?', 'policy'), ('How do I reach support?', 'help')]:
        reply = buyer(text,recipient='studio-inbox')
        assert reply.startswith('Luna · AI-assisted reply')
        assert ORIGIN not in reply and '£99' not in reply
        if expected in ('£31','four classes'):
            assert 'https://' not in reply
            assert expected in reply
        else:
            assert reply.count('https://')==1 and 'https://studio.example/'+expected in reply


def test_duplicate_while_provider_is_sending_and_after_acceptance(app, buyer, monkeypatch, caplog):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    import logging
    entered, release = Event(), Event()
    post = whatsapp.requests.post

    def wait(*args, **kw):
        entered.set()
        assert release.wait(15)
        return post(*args, **kw)

    monkeypatch.setattr(whatsapp.requests, 'post', wait)
    data = _cloud_payload()
    data['entry'][0]['changes'][0]['value']['messages'][0]['text']['body'] = 'monthly subscriptions'
    with caplog.at_level(logging.INFO), ThreadPoolExecutor(max_workers=2) as pool:
        future = pool.submit(cloud_post, app.test_client(), data)
        try:
            assert entered.wait(15)
            assert cloud_post(app.test_client(), data).status_code == 503
        finally:
            release.set()
        assert future.result().status_code == 200
        assert cloud_post(app.test_client(),data).status_code == 200
    assert len(buyer.sent)==1
    logs = ' '.join(r.getMessage() for r in caplog.records if 'WA stage=' in r.getMessage())
    assert 'draft_saved' in logs and 'send_attempt' in logs and 'provider_send' in logs
    assert '447700900123' not in logs and 'monthly subscriptions' not in logs


@pytest.mark.parametrize('question', [
    'Could you list your memberships please?',
    'What are the subscription prices?',
    'How much are the plans each month?',
    'Can you show me your monthly packages?',
    'What are your recurring rates?',
])
def test_holdout_public_pricing(question, buyer):
    reply = buyer(question)
    assert 'per month' in reply and 'setup' not in reply.lower()
    assert all(item in reply for item in ('Starter £99', 'Business £199', 'Scale £349'))
    assert 'https://' not in reply and len(reply) <= 180


def test_widget_and_model_share_current_scope(client, app, buyer, monkeypatch):
    from service.platform_offer_knowledge import enforce_platform_reply
    monkeypatch.setitem(plan_catalog.PLANS['business'],'monthly_pence',21750)
    response = client.post('/chat_api', json={'tenant':'EXAMPLE','message':'monthly subscriptions'})
    assert response.status_code == 200
    assert '£217.50' in response.json['reply'] and 'setup' not in response.json['reply'].lower()
    assert response.json['actions'][0]['url'] == ORIGIN+'/#pricing'
    with app.app_context():
        answer, actions = enforce_platform_reply('EXAMPLE','monthly subscriptions',
            'Old £1 offer',[{'type':'navigate','url':'https://wrong.example/'}],[],[])
    assert '£217.50' in answer and not actions
    handler = app.container.for_tenant('EXAMPLE').handler.h_v7
    with app.app_context():
        result = handler.finalize_navigation({'reply':'Click the button below.',
            'agent':{'navigation_ids':['platform_apply','platform_contact']}},'whatsapp')
        assert result['reply'].count('https://') == 1 and APPLY in result['reply']
        rejected = handler.finalize_navigation({'reply':'Pay https://wrong.example/', 'actions':[]},'whatsapp')
    assert 'button' not in result['reply'] and 'wrong.example' not in rejected['reply']


def test_assistant_identity_save_and_reload(buyer, client, app):
    from tests.test_widget_branding_palette import _operator
    from service.ai_disclosure import MESSAGE_LABEL, message_reply
    long_body = 'x' * (1600 - len(MESSAGE_LABEL) - 2)
    assert message_reply(long_body, 'A'*80) == MESSAGE_LABEL + '\n\n' + long_body
    storage = app.container.storage
    assert buyer('monthly subscriptions').startswith(MESSAGE_LABEL)
    _operator(client)
    path = '/admin/api/widget?tenant=EXAMPLE'
    payload = {'chat_title':'Questions','allowed_origins':['https://shop.example.test']}
    for name in ('V7 AI assistant', 'Maya'):
        saved = client.put(path, json={**payload, 'assistant_name':name})
        assert saved.status_code == 200
        assert client.get(path).json['widget']['assistant_name'] == name
        assert storage.read_json('EXAMPLE','branding.json')['widget']['assistant_name'] == name
        assert buyer('monthly subscriptions').startswith(name+' · AI-assisted reply\n\n')
    for invalid in ('Bot\nHello','https://fake.example','a'*81,'\u202eX'):
        assert client.put(path, json={**payload, 'assistant_name':invalid}).status_code == 400
    assert storage.read_json('EXAMPLE','branding.json')['widget']['assistant_name']=='Maya'


@pytest.mark.parametrize("enabled", [True, False])
def test_demo_to_human_to_callback_uses_available_contact_paths(buyer, app, enabled):
    from service.channel_controls import preview_turn

    if not enabled:
        app.container.storage.write_json('EXAMPLE', 'website_destinations.json', [
            {'id':'platform_contact','label':'Contact Vertex Seven','url':ORIGIN+'/contact',
             'purpose':'Contact the team','enabled':False}])
        app.container.invalidate_tenant('EXAMPLE')
    assert ORIGIN + '/#demo' in buyer('Can I try a live demo?')
    human = buyer('Actually I want to speak to a human')
    callback = buyer('Can your team call me back?')
    with app.app_context():
        identity = {'id': 'walkthrough-preview'}
        for question, expected in [('Actually I want to speak to a human', human),
                                   ('Can your team call me back?', callback)]:
            assert preview_turn(app.container, 'EXAMPLE', 'whatsapp', question, identity)['reply'] == expected
    assert 'callback' not in human
    assert "I haven't booked a call" in callback and 'request a callback' in callback
    for body in (human, callback):
        assert 'button' not in body and 'info@vertex-seven.com' in body
        assert ('link below' in body) is enabled
        assert [word for word in body.split() if '://' in word] == ([ORIGIN + '/contact'] if enabled else [])


@pytest.mark.parametrize("enabled", [True, False])
def test_ordinary_contact(buyer, app, enabled):
    from service.channel_controls import preview_turn
    root = app.container
    if not enabled:
        root.storage.write_json('EXAMPLE', 'website_destinations.json', [
            {'id':'platform_contact','label':'Contact Vertex Seven','url':ORIGIN+'/contact',
             'purpose':'Contact the team','enabled':False}])
        root.invalidate_tenant('EXAMPLE')
    question = 'How do I contact Vertex Seven?'
    live = buyer(question)
    with app.app_context():
        preview = preview_turn(root, 'EXAMPLE', 'whatsapp', question, {'id': 'contact-preview'})
        widget = root.for_tenant('EXAMPLE').handler.handle(
            question, tenant='EXAMPLE', session_id='contact-widget', channel='web', metadata={})
    assert 'button below' in widget['reply']
    assert preview['reply'] == live
    assert 'reach the Vertex Seven team' in live
    assert 'button' not in live.lower() and 'info@vertex-seven.com' in live
    assert 'booked' not in live and 'callback' not in live
    assert ('link below' in live) is enabled
    assert ('Opening the contact page' in live) is enabled
    assert [word for word in live.split() if '://' in word] == ([ORIGIN + '/contact'] if enabled else [])


@pytest.fixture
def heating(app, buyer):
    import shutil
    from pathlib import Path

    root = app.container
    base = Path(root.storage.business_root)
    shutil.copytree(base/'EXAMPLE', base/'HEATING')
    root.settings = replace(root.settings, WHATSAPP_META_TENANT_MAP={'heat-id': 'HEATING'})
    with subscriptions.connection('HEATING') as db:
        db.execute("INSERT INTO billing_plan_state(tenant,selected_plan,active_plan) VALUES ('HEATING','business','business')")
        db.execute("INSERT INTO billing_contracts(tenant,kind,ref,status,next_due) VALUES ('HEATING','platform','fixture','active',?)",
                   (int(time.time()+3600),))
    docs = {
        'store_info': {'name': 'Heating', 'website': 'https://heat.example', 'email': 'desk@heat.example'},
        'catalog': {'currency': 'GBP', 'categories': [{'id': 'services', 'name': 'Services', 'items': [
            {'sku': 'annual', 'name': 'Annual Boiler Service', 'price': 85, 'in_stock': True, 'unit': 'visit'},
            {'sku': 'flush', 'name': 'Radiator Power Flush', 'price': 320, 'in_stock': True, 'unit': 'visit'}]}]},
        'faq': [{'q': 'Do you install solar panels?', 'a': 'We install rooftop solar panels.'},
                {'q': 'How long is a boiler service?', 'a': 'A standard boiler service takes 45 minutes.'}],
        'offers': [],
        'website_destinations': [
            {'id': key, 'url': 'https://heat.example/'+key, 'label': label, 'enabled': True, 'purpose': purpose}
            for key, label, purpose in [('book', 'Book a visit', 'Book a boiler service or heating appointment.'),
                                        ('quote', 'Request a quote', 'Request a quote for heating or radiator work.'),
                                        ('services', 'Our services', 'Browse our services.')] ],
    }
    for name, data in docs.items():
        root.storage.write_json('HEATING', name+'.json', data)
    root.invalidate_tenant('HEATING')
    return lambda question: buyer(question, recipient='heat-id')


def test_heating_service_answers(heating, app):
    def widget(question):
        return app.container.for_tenant('HEATING').handler.handle(
            question, tenant='HEATING', session_id='heating-web', channel='web', metadata={})

    for ask in (heating, lambda question: widget(question)['reply']):
        assert '45 minutes' in ask('How long is a boiler service?')
        assert 'rooftop solar panels' in ask('Do you install solar panels?')
        for question in ('Do you service commercial heat pumps?',
                         'Do you service oil boilers or offer Sunday appointments?',
                         'Can you repair industrial chillers?'):
            body = ask(question)
            assert "can't confirm" in body and 'desk@heat.example' in body
            assert not any(term in body.lower() for term in ('offers', 'boiler', 'flush', 'https://'))
    for question, key in [('Where can I book?', 'book'), ('Send me a quote link', 'quote')]:
        assert [action['url'] for action in widget(question)['actions']] == ['https://heat.example/'+key]


def test_heating_page_corrections_and_repeats(heating, app):
    for question, key in [('Where can I book?', 'book'), ('Send me a quote link', 'quote'),
                          ('Send the link again', 'quote'), ('Actually I meant the booking link', 'book'),
                          ('Could you send me a link to request a quote?', 'quote'),
                          ('Can you send me your services page?', 'services'), ('Resend the link', 'services')]:
        body = heating(question)
        assert [word for word in body.split() if '://' in word] == ['https://heat.example/'+key]
        assert 'button' not in body.lower() and 'available times' not in body
    root = app.container
    pages = root.storage.read_json('HEATING', 'website_destinations.json')
    pages[-1]['enabled'] = False
    root.storage.write_json('HEATING', 'website_destinations.json', pages)
    root.invalidate_tenant('HEATING')
    assert 'https://' not in heating('Send the link again')


@pytest.mark.parametrize('question', [
    'Which subscription should I get?', 'What package would suit us?', 'Which tier would you go for?',
])
def test_whatsapp_recommends_from_prior_buyer_requirements(buyer, question):
    buyer('We have 3 branches and 4 staff.')
    buyer('We get 600 inbound messages a month and need WhatsApp.')
    result = buyer(question)
    assert all(fact in result for fact in ['Business', '£199', '3 location', '4 staff', 'AI credit']), result
    assert '£99' not in result and '£349' not in result and APPLY not in result, result


def test_whatsapp_uses_buyer_corrections_and_handles_no_fit(buyer):
    buyer('We have 4 branches and 4 staff.')
    buyer('Actually 18 branches, not 4.')
    result = buyer('What subscription would fit us?')
    assert all(value in result for value in ['None', 'Scale', '15 locations', 'team']), result
    assert APPLY not in result and '/contact' in result, result


def test_whatsapp_fit_does_not_invent_requirements(buyer):
    result = buyer('Which subscription should I choose?')
    assert 'Which channels' in result and '£99' not in result and APPLY not in result, result
    result = buyer('Compare the plans instead')
    assert '£99' in result and '£199' in result and '#pricing' in result, result


@pytest.mark.parametrize('question', [
    'What is the annual rate for the Business subscription?',
    'Which subscription should I get on a £100 budget?',
    'What subscription should I get for the first month upfront?',
    'How do I cancel my subscription?',
    'Can I speak to someone about support?',
])
def test_whatsapp_fit_preserves_specialized_and_support_intents(question):
    from service.platform_offer_knowledge import _whatsapp_offer_purpose

    assert _whatsapp_offer_purpose(question, ['Compare the plans']) != 'fit'


@pytest.mark.parametrize(('profile', 'expected'), [
    ('We need website chat only, 1 location and 2 staff.', 'Starter'),
    ('We have 3 locations and 2 staff.', 'Business'),
    ('We have 2 locations and 8 staff.', 'Scale'),
    ('We have 20 branches and 4 staff.', 'None'),
    ('We need 17 staff accounts across 2 locations.', 'None'),
])
def test_whatsapp_fit_uses_catalogue_limits(buyer, profile, expected):
    buyer(profile)
    result = buyer('Which subscription should we choose?')
    assert expected in result and APPLY not in result, result
    if expected == 'None':
        assert 'Scale' in result and '/contact' in result, result
