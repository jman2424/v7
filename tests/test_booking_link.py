"""Owners can point customers at an existing booking page without calendar sync."""
import pytest

from service.conversion_actions import DEFAULT_ACTIONS, validate_actions_config
from tests.conftest import set_test_identity
from tests.test_whatsapp_webhook import _cloud_payload, cloud_post
from tests.test_whatsapp_webhook import whatsapp_config as _whatsapp_config
from tests.test_widget_tenancy import _add_tenant

whatsapp_config = _whatsapp_config

BOOK = 'https://book.example.test/salon?service=cut'


def settings(url=BOOK):
    return {**DEFAULT_ACTIONS, 'booking_url': url}


@pytest.mark.parametrize('value', [
    'http://book.example.test/salon', 'https://localhost/book', '/book',
    'https://book.example.test/salon?access_token=secret', 42,
])
def test_booking_link_must_be_public_https_without_credentials(value):
    with pytest.raises(ValueError, match='booking page'):
        validate_actions_config(settings(value))


def test_booking_link_may_include_a_provider_query_string():
    saved = validate_actions_config(settings())
    assert saved['booking_url'] == BOOK


def test_widget_and_assistant_offer_the_configured_booking_page(app, client, monkeypatch):
    _add_tenant(app)
    app.container.storage.write_json('EXAMPLE', 'sales_actions.json', settings())
    monkeypatch.setattr(app.container.for_tenant('EXAMPLE').handler, 'handle', lambda *args, **kwargs: {
        'reply': 'You can book a time that suits you.', 'intent': 'book',
    })
    html = client.get('/chat_ui?tenant=EXAMPLE').text
    assert f'href="{BOOK}" target="_blank" rel="noopener noreferrer">Book here' in html
    assert BOOK not in client.get('/chat_ui?tenant=EXAMPLE&embed=panel&preview=1').text
    assert BOOK not in client.get('/chat_ui?tenant=ALT').text
    reply = client.post('/chat_api?tenant=EXAMPLE', json={'message': 'I want to book an appointment.'})
    assert reply.status_code == 200
    assert any(item.get('type') == 'navigate' and item.get('label') == 'Book here'
               and item.get('url') == BOOK for item in reply.json['actions'])
    assert 'confirmed' not in reply.json['reply'].lower()


def test_owner_can_save_and_remove_the_booking_page(app, client):
    with client.session_transaction() as session:
        set_test_identity(client, session, {'id': 'owner', 'roles': ['business_owner'], 'tenant': 'EXAMPLE'})
    response = client.put('/admin/api/sales-actions?tenant=EXAMPLE', json=settings())
    assert response.status_code == 200
    assert response.json['settings']['booking_url'] == BOOK
    assert client.put('/admin/api/sales-actions?tenant=EXAMPLE', json=settings('')).status_code == 200
    assert 'Book here' not in client.get('/chat_ui?tenant=EXAMPLE').text


def test_whatsapp_appends_the_booking_page_when_the_customer_asks_to_book(client, app, monkeypatch):
    app.container.storage.write_json('EXAMPLE', 'sales_actions.json', settings())
    monkeypatch.setattr(app.container.for_tenant('EXAMPLE').handler, 'handle', lambda *_args, **_kwargs: {
        'reply': 'Tell me which service you want.', 'intent': 'book',
    })
    sent = []
    monkeypatch.setattr('routes.whatsapp_routes.send_reply', lambda _event, reply, **_: sent.append(reply))
    payload = _cloud_payload()
    payload['entry'][0]['changes'][0]['value']['messages'][0]['text']['body'] = 'Can I book a haircut?'
    assert cloud_post(client, payload).status_code == 200
    assert sent and ('Book here: ' + BOOK) in sent[0]
