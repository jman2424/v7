"""A verified general policy question is answered on the phone; account-specific wording still goes to the team."""
import pytest
from xml.etree import ElementTree as ET

from service import channel_worker, phone_general_question as general
from tests.test_business_channel_providers import configured as _configured, fake_answer, phone
from tests.test_voice_turns import gather

configured = _configured


@pytest.mark.parametrize('text', ['Do you do free quotes?', 'What is your refund policy?', "What's the cancellation policy",
                                  'And do you offer refunds please?', 'Sorry, does the shop provide estimates'])
def test_general_policy_questions_are_recognised(text):
    assert general.is_general_policy_question(text)


@pytest.mark.parametrize('text', [
    'Refund my last payment', 'Can you give me a bespoke monthly quote?', 'Do you do free quotes? Give me one',
    'What is my refund policy?', 'Do you offer refunds on my invoice', 'I want to cancel', 'Update my payment details',
])
def test_account_specific_wording_is_not_general(text):
    assert not general.is_general_policy_question(text)


def _turn(client, app, configured, text, sid):
    call = {'CallSid': 'CA' + sid * 32}
    path = gather(phone(client, app, **call)).get('action')
    response = phone(client, app, path, **call, SpeechResult=text, Confidence='0.95')
    redirect = ET.fromstring(response.data).findtext('Redirect')
    if redirect:
        assert channel_worker.process_one(configured, 'EXAMPLE')
        response = phone(client, app, redirect, **call)
    return response.text


@pytest.mark.parametrize('text', ['Do you do free quotes?', 'What is your refund policy?'])
def test_verified_general_question_is_answered_not_held_for_the_team(client, app, configured, monkeypatch, text):
    fake_answer(monkeypatch, configured, verified=True)
    body = _turn(client, app, configured, text, 'c')
    assert 'starting price' in body and 'saved for the team' not in body


def test_control_account_request_is_still_held_for_the_team(client, app, configured, monkeypatch):
    fake_answer(monkeypatch, configured, verified=True)
    body = _turn(client, app, configured, 'Refund my last payment', 'd')
    assert 'saved for the team' in body and 'starting price' not in body


def test_control_ordinary_followup_is_unchanged(client, app, configured, monkeypatch):
    fake_answer(monkeypatch, configured, verified=True)
    body = _turn(client, app, configured, 'No sorry, I meant Sunday', 'e')
    assert 'starting price' in body and 'saved for the team' not in body


@pytest.mark.parametrize(('phrase', 'expected'), [
    ('What is 17 plus 26?', '43.'),
    ("What's one plus one?", '2.'),
])
def test_automatic_phone_arithmetic_answers_without_worker(client, app, configured, monkeypatch, phrase, expected):
    def unexpected(*args, **kwargs):
        raise AssertionError('standalone arithmetic must not reach the worker')

    monkeypatch.setattr(channel_worker, 'process_one', unexpected)
    assert expected in _turn(client, app, configured, phrase, 'a')


def test_automatic_phone_arithmetic_preserves_verified_plan_scope():
    previous = {'public_plan_context': True, 'phone_scope': {'selected': 'Business'}}
    reply, payload = general.instant_turn('EXAMPLE', {'text': '17 plus 26'}, previous)
    assert reply == '43.'
    assert payload['public_plan_context'] and payload['phone_reply_verified']
    assert payload['phone_scope'] == previous['phone_scope']


@pytest.fixture
def service_owner(configured, monkeypatch):
    monkeypatch.delenv('OPENAI_API_KEY', raising=False)
    configured.storage.write_json('EXAMPLE', 'catalog.json', {
        'currency': 'GBP', 'categories': [{'id': 'services', 'name': 'Services', 'items': [
            {'name': 'Annual Inspection', 'sku': 'inspect', 'unit': 'visit', 'price': 72, 'in_stock': True},
            {'name': 'Filter Replacement', 'sku': 'filter', 'unit': 'visit', 'price': 105, 'in_stock': True}]}]})
    configured.storage.write_json('EXAMPLE', 'website_destinations.json', [
        {'id': 'quote', 'label': 'Get a quote', 'purpose': 'Request a quote',
         'url': 'https://workshop.example/quote', 'enabled': True}])
    configured.invalidate_tenant('EXAMPLE')
    return configured


def test_phone_public_price_and_page(app, service_owner):
    job = {'tenant': 'EXAMPLE', 'channel': 'phone', 'conversation_id': 'synthetic-owner'}
    with app.app_context():
        for text, expected in [('How much is an annual inspection?', '72'),
                               ('Actually I meant Filter Replacement', '105'),
                               ('Send me a quote link', 'Get a quote')]:
            body, routine = channel_worker._answer(service_owner, job, text)
            assert routine and expected in body and 'https://' not in body
            assert 'delivery' not in body and 'booked' not in body
        for text in ('Give me a bespoke quote', 'How much is a partial inspection?'):
            assert not channel_worker._answer(service_owner, job, text)[1]


@pytest.mark.parametrize('channel', ['web', 'whatsapp', 'email'])
def test_other_channels_keep_existing_answers(app, service_owner, channel):
    with app.app_context():
        handler = service_owner.for_tenant('EXAMPLE').handler
        text = 'How much is an annual inspection?'
        result = handler.handle(text, tenant='EXAMPLE', session_id='control-'+channel, channel=channel, metadata={})
        assert '72' in result['reply']
        assert (result.get('facts') or {}).get('source') != 'phone_service_price'
        if channel != 'email':
            page = handler.handle('Send me a quote link', tenant='EXAMPLE', session_id='control-'+channel,
                                  channel=channel, metadata={})
            url = 'https://workshop.example/quote'
            if channel == 'web':
                assert [row['url'] for row in page['actions']] == [url]
            else:
                assert page['reply'].count(url) == 1


def test_unavailable_or_ambiguous_phone_information():
    from types import SimpleNamespace

    page = {'id': 'quote', 'label': 'Quote', 'url': 'https://workshop.example/quote', 'enabled': True}
    for pages in ([], [dict(page, enabled=False)], [page, dict(page, id='quote2')]):
        assert general.public_page('Send me a quote link', pages) is None
    for text in ('Send me a quote', 'Book an appointment', 'Where is my quote?', 'Cancel my booking'):
        assert general.public_page(text, [page]) is None
    item = {'name': 'Inspection', '_category_id': 'services', 'price': 72, 'in_stock': True}
    for rows in ([], [item, item], [dict(item, price=None)], [dict(item, in_stock=False)]):
        runtime = SimpleNamespace(catalog=SimpleNamespace(list_all_items=lambda: rows))
        assert general.service_price(runtime, 'How much is an inspection?', None) is None
    assert general.service_price(None, 'What about inspection?', None) is None
