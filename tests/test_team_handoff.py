"""Staff handoff uses owner settings and existing channel review paths."""
from xml.etree import ElementTree

import pytest

from connectors import business_email
from service import business_operations as operations, channel_worker
from service.conversion_actions import validate_actions_config
from tests.conftest import set_test_identity
from tests.test_business_channel_providers import configured as _configured, intake, phone, received
from tests.test_widget_tenancy import _add_tenant


configured = _configured
TEAM = 'https://support.example.test/live-chat'


def settings(url=TEAM, *, callback=False):
    return {'consultation': {'enabled': False, 'slots': []}, 'quote': {'enabled': False},
            'callback': {'enabled': callback}, 'team_support_url': url}


@pytest.mark.parametrize('value', ['http://support.example.test', 'https://localhost/', '/chat',
                                  'https://support.example.test/chat?token=private',
                                  'https://support.example.test/chat#private', 42])
def test_team_link_must_be_public_https_without_credentials(value):
    with pytest.raises(ValueError, match='public HTTPS'):
        validate_actions_config(settings(value))


def test_widget_uses_only_own_configured_team_link_and_omits_in_owner_preview(app, client, monkeypatch):
    _add_tenant(app)
    app.container.storage.write_json('EXAMPLE', 'sales_actions.json', settings())
    monkeypatch.setattr(app.container.for_tenant('EXAMPLE').handler, 'handle', lambda *args, **kwargs: {
        'reply': 'I cannot check a private account.', 'intent': 'human_handoff'
    })
    html = client.get('/chat_ui?tenant=EXAMPLE').text
    assert f'href="{TEAM}" target="_blank" rel="noopener noreferrer">Contact the team' in html
    assert TEAM not in client.get('/chat_ui?tenant=EXAMPLE&embed=panel&preview=1').text
    assert TEAM not in client.get('/chat_ui?tenant=ALT').text
    reply = client.post('/chat_api?tenant=EXAMPLE', json={'message': 'Please cancel my previous order.'})
    assert reply.status_code == 200
    first = reply.json['actions'][0]
    assert {k: first[k] for k in ('type', 'label', 'url')} == {'type': 'navigate', 'label': 'Contact the team', 'url': TEAM}
    assert isinstance(first.get('click_token'), str) and first['click_token']
    assert reply.json['conversation_token'] not in first['url']


def test_owner_can_save_and_remove_team_route_without_enabling_other_actions(app, client):
    with client.session_transaction() as session:
        set_test_identity(client, session, {'id': 'owner', 'roles': ['business_owner'], 'tenant': 'EXAMPLE'})
    response = client.put('/admin/api/sales-actions?tenant=EXAMPLE', json=settings())
    assert response.status_code == 200
    assert response.json['settings']['team_support_url'] == TEAM
    assert response.json['settings']['callback']['enabled'] is False
    assert client.put('/admin/api/sales-actions?tenant=EXAMPLE', json=settings('')).status_code == 200
    assert 'Contact the team' not in client.get('/chat_ui?tenant=EXAMPLE').text


@pytest.mark.parametrize('enabled', [True, False])
def test_widget_fallback_only_offers_configured_callback(app, client, monkeypatch, enabled):
    app.container.storage.write_json('EXAMPLE', 'sales_actions.json', settings('', callback=enabled))
    monkeypatch.setattr(app.container.for_tenant('EXAMPLE').handler, 'handle', lambda *args, **kwargs: {
        'reply': 'This needs a person.', 'intent': 'human_handoff'
    })
    reply = client.post('/chat_api?tenant=EXAMPLE', json={'message': 'Please connect me to a manager.'})
    assert reply.status_code == 200
    assert (reply.json['actions'] == [{'type': 'callback', 'label': 'Request callback'}]) is enabled


def test_verified_email_with_staff_handoff_outcome_goes_to_review(client, app, configured, monkeypatch):
    runtime = configured.for_tenant('EXAMPLE')
    monkeypatch.setattr(runtime.handler, 'handle', lambda *args, **kwargs: {
        'reply': 'A staff member needs to check the request.', 'intent': 'grounded_answer',
        'agent': {'next_action': 'request_handoff'}, '_validated_channel_answer': True
    })
    monkeypatch.setattr(business_email, 'receive', lambda _: received(text='Please check my refund.'))
    monkeypatch.setattr(business_email, 'send_reply', lambda *args: pytest.fail('Unexpected send'))
    identifier = intake(client).json['reference']
    with app.app_context():
        assert channel_worker.process_one(configured, 'EXAMPLE')
    job = operations.get('EXAMPLE', identifier)
    assert job['state'] == 'needs_review'
    assert job['error_code'] == 'email_human_followup' and not job['provider_id']


def test_verified_phone_reply_needing_cancel_action_is_not_spoken(client, app, configured, monkeypatch):
    runtime = configured.for_tenant('EXAMPLE')
    monkeypatch.setattr(runtime.handler, 'handle', lambda *args, **kwargs: {
        'reply': 'A staff member will need to look.', 'intent': 'cancel', '_validated_channel_answer': True
    })
    callback = ElementTree.fromstring(phone(client, app).data).find('Gather').attrib['action']
    response = phone(client, app, callback, SpeechResult='Cancel my order', Confidence='0.9')
    poll = ElementTree.fromstring(response.data).find('Redirect').text
    with app.app_context():
        assert channel_worker.process_one(configured, 'EXAMPLE', lane='phone')
    job = operations.listing('EXAMPLE')[0]
    assert job['state'] == 'needs_review' and job['error_code'] == 'call_followup_required'
    assert 'saved for the team to review' in phone(client, app, poll).text
