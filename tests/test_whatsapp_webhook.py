"""
WhatsApp webhook tests:
- GET verification handshake
- Signed inbound messages, replay handling and delivery status callbacks
"""

from __future__ import annotations
import json
import hmac
import hashlib
import logging
import shutil
from pathlib import Path
from types import SimpleNamespace
import pytest
from dataclasses import replace
from twilio.request_validator import RequestValidator


@pytest.fixture(autouse=True)
def whatsapp_config(app, monkeypatch):
    app.container.settings = replace(app.container.settings, WHATSAPP_APP_SECRET="configured-secret",
        WHATSAPP_TOKEN="test-token", WHATSAPP_PHONE_ID="phone-id", WHATSAPP_VERIFY_TOKEN="testtoken")
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "configured-token")
    monkeypatch.setenv("TWILIO_WHATSAPP_NUMBER", "whatsapp:+447700900999")
    monkeypatch.setattr("routes.whatsapp_routes.send_reply", lambda *args, **kwargs: None)


def cloud_post(client, payload):
    body = json.dumps(payload).encode()
    signature = hmac.new(b"configured-secret", body, hashlib.sha256).hexdigest()
    return client.post("/whatsapp/webhook", data=body,
        headers={"Content-Type": "application/json", "X-Hub-Signature-256": "sha256=" + signature})


def _cloud_payload(phone_number_id: str = "phone-id"):
    return {
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "metadata": {"phone_number_id": phone_number_id},
                            "messages": [{"id": "wamid.test-1", "type": "text", "from": "447700900123", "text": {"body": "hello there"}}],
                        }
                    }
                ]
            }
        ]
    }


def test_webhook_verify_challenge(client, app, monkeypatch):
    # Ensure app has a known verify token
    app.config["WA_VERIFY_TOKEN"] = "testtoken"
    r = client.get("/whatsapp/webhook?hub.mode=subscribe&hub.verify_token=testtoken&hub.challenge=12345")
    # Some frameworks return text/plain, others JSON; status 200 is key
    assert r.status_code == 200
    # Body should contain the challenge or echo JSON
    body = r.get_data(as_text=True)
    assert "12345" in body or r.is_json and (r.get_json() or {}).get("challenge") == "12345"


def test_webhook_inbound_dispatch_ok(client):
    response = cloud_post(client, _cloud_payload())
    assert response.status_code == 200
    assert response.get_json() == {"ok": True, "events": 1}


@pytest.mark.parametrize('provider', ['cloud', 'twilio'])
def test_assistant_disclosure_survives_retries_without_duplicate_answers(client, app, monkeypatch, provider):
    from service.ai_disclosure import MESSAGE_LABEL
    from xml.etree import ElementTree
    app.container.settings = replace(app.container.settings, BASE_URL='https://platform.example.test')
    answer = 'Small £100\nMedium £150\nLarge £200'
    calls, sends = [], []
    def handle(*args, **kwargs):
        calls.append(kwargs)
        return {'reply': answer, 'intent': 'question'}
    monkeypatch.setattr(app.container.for_tenant('EXAMPLE').handler, 'handle', handle)
    monkeypatch.setattr('routes.whatsapp_routes.send_reply', lambda event, reply, **kwargs: sends.append(reply))
    if provider == 'cloud':
        assert cloud_post(client, _cloud_payload()).status_code == 200
        assert cloud_post(client, _cloud_payload()).status_code == 200
        assert len(sends) == 1
        reply = sends[0]
    else:
        form = {'Body': 'What are your prices?', 'From': 'whatsapp:+447700900123',
                'To': 'whatsapp:+447700900999', 'MessageSid': 'SMdisclosure'}
        signed = RequestValidator('configured-token').compute_signature(app.container.settings.BASE_URL+'/whatsapp/webhook', form)
        first = client.post('/whatsapp/webhook', data=form, headers={'X-Twilio-Signature': signed})
        replay = client.post('/whatsapp/webhook', data=form, headers={'X-Twilio-Signature': signed})
        assert first.status_code == replay.status_code == 200
        message = ElementTree.fromstring(first.data).find('Message')
        assert message.attrib['action'] == message.attrib['statusCallback'] == 'https://platform.example.test/whatsapp/status'
        assert message.attrib['method'] == 'POST'
        reply = message.text
        assert ElementTree.fromstring(replay.data).find('Message').text == reply
    assert len(calls) == 1
    assert reply == MESSAGE_LABEL+'\n\n'+answer


def test_cloud_delivery_retry_reuses_answer_without_another_paid_turn(client, app, monkeypatch):
    calls, attempts = [], []
    def generate(text, **kwargs):
        calls.append(text)
        return {'reply': 'We open at nine.', 'intent': 'store_info'}

    def deliver(event, reply, **kwargs):
        attempts.append(reply)
        if len(attempts) == 1:
            raise RuntimeError('simulated provider failure')

    monkeypatch.setattr(app.container.for_tenant('EXAMPLE').handler, 'handle', generate)
    monkeypatch.setattr('routes.whatsapp_routes.send_reply', deliver)
    assert cloud_post(client, _cloud_payload()).status_code == 503
    mismatch = _cloud_payload()
    mismatch['entry'][0]['changes'][0]['value']['messages'][0]['from'] = '447700900321'
    assert cloud_post(client, mismatch).status_code == 503
    assert len(attempts) == 1
    assert cloud_post(client, _cloud_payload()).status_code == 200
    assert cloud_post(client, _cloud_payload()).status_code == 200
    assert len(calls) == 1
    assert len(attempts) == 2 and attempts[0] == attempts[1]


def test_twilio_webhook_keeps_customer_content_out_of_operational_logs(client, app, caplog):
    caplog.set_level(logging.INFO)
    caplog.clear()
    message = "Please call +447123456789 or email customer@example.test"

    form = {"Body": message, "From": "whatsapp:+447123456789", "To": "whatsapp:+447700900999", "MessageSid": "SMtest-1"}
    signature = RequestValidator("configured-token").compute_signature(app.container.settings.BASE_URL + "/whatsapp/webhook", form)
    response = client.post("/whatsapp/webhook", data=form, headers={"X-Twilio-Signature": signature})

    logs = "\n".join(record.getMessage() for record in caplog.records)
    assert response.status_code == 200
    assert message not in logs
    assert "+447123456789" not in logs
    assert "customer@example.test" not in logs
    assert "message_len=" in logs


def test_cloud_webhook_uses_mapped_tenant_runtime(client, app):
    business_root = Path(app.container.storage.business_root)
    shutil.copytree(business_root / "EXAMPLE", business_root / "ALT")
    object.__setattr__(app.container.settings, "WHATSAPP_TENANT_MAP", {"alternate-phone-id": "ALT"})

    calls = []
    app.container.for_tenant("ALT").handler.handle = lambda *_args, **kwargs: calls.append(kwargs) or {
        "reply": "Alternate tenant reply",
        "intent": "faq",
    }

    response = cloud_post(client, _cloud_payload("alternate-phone-id"))

    assert response.status_code == 200
    assert response.get_json() == {"ok": True, "events": 1}
    assert calls == [
        {
            "tenant": "ALT",
            "session_id": "wa:447700900123",
            "channel": "whatsapp",
            "metadata": {"wa_id": "447700900123", "source": "cloud", "phone_number_id": "alternate-phone-id"},
        }
    ]


def test_cloud_webhook_rejects_unsigned_requests_in_production(client, app, monkeypatch):
    object.__setattr__(app.container.settings, "ENVIRONMENT", "production")
    object.__setattr__(app.container.settings, "WHATSAPP_APP_SECRET", "configured-secret")
    app.config["TESTING"] = False
    app.config["DEBUG"] = False

    response = client.post("/whatsapp/webhook", json=_cloud_payload())

    assert response.status_code == 403


def test_twilio_webhook_rejects_unsigned_requests_in_production(client, app):
    object.__setattr__(app.container.settings, "ENVIRONMENT", "production")
    object.__setattr__(app.container.settings, "TWILIO_AUTH_TOKEN", "configured-token")
    app.config["TESTING"] = False
    app.config["DEBUG"] = False

    response = client.post(
        "/whatsapp/webhook",
        data={"Body": "hello", "From": "whatsapp:+447700900123"},
        content_type="application/x-www-form-urlencoded",
    )

    assert response.status_code == 403


def test_cloud_reply_uses_the_inbound_business_phone_id(monkeypatch):
    from connectors.whatsapp import send_reply

    sent = {}

    class Response:
        status_code = 200

    def fake_post(url, **kwargs):
        sent["url"] = url
        sent["payload"] = kwargs["json"]
        return Response()

    monkeypatch.setattr("connectors.whatsapp.requests.post", fake_post)
    settings = SimpleNamespace(
        WHATSAPP_TOKEN="token",
        WHATSAPP_PHONE_ID="default-phone-id",
        WHATSAPP_API_URL="https://api.example.test",
    )

    send_reply(
        {"from": "447700900123", "metadata": {"phone_number_id": "alternate-phone-id"}, "source": "cloud"},
        "Hello",
        settings=settings,
    )

    assert sent["url"] == "https://api.example.test/alternate-phone-id/messages"
    assert sent["payload"]["to"] == "447700900123"

@pytest.mark.parametrize('intent,expected', [('human_handoff', True), ('faq', False)])
def test_whatsapp_offers_only_configured_team_link_on_handoff(client, app, monkeypatch, intent, expected):
    from service.conversion_actions import DEFAULT_ACTIONS
    url = 'https://support.example.test/team'
    app.container.storage.write_json('EXAMPLE', 'sales_actions.json', {**DEFAULT_ACTIONS, 'team_support_url': url})
    monkeypatch.setattr(app.container.for_tenant('EXAMPLE').handler, 'handle', lambda *_args, **_kwargs: {
        'reply': 'Here is the next step.', 'intent': intent,
    })
    sent = []
    monkeypatch.setattr('routes.whatsapp_routes.send_reply', lambda _event, reply, **_: sent.append(reply))
    assert cloud_post(client, _cloud_payload()).status_code == 200
    assert cloud_post(client, _cloud_payload()).status_code == 200
    assert len(sent) == 1
    assert ('Contact the team: ' + url in sent[0]) is expected


def test_signed_delivery_receipts_monotonic_without_ai(client, app, monkeypatch):
    from service import webhook_inbox
    monkeypatch.setattr('routes.whatsapp_routes._reply', lambda *_: pytest.fail('status invoked AI'))
    payload = _cloud_payload()
    value = payload['entry'][0]['changes'][0]['value']
    del value['messages']
    value['statuses'] = [{'id': 'wamid.1', 'status': status} for status in ('sent', 'read', 'delivered', 'failed')]
    assert client.post('/whatsapp/webhook', json=payload).status_code == 403
    assert cloud_post(client, payload).status_code == 200
    assert cloud_post(client, payload).status_code == 200
    assert webhook_inbox.delivery_counts('EXAMPLE', 60) == dict(sent=0, delivered=0, read=1, failed=0)
    assert sum(webhook_inbox.delivery_counts('OTHER', 60).values()) == 0
    value['metadata']['phone_number_id'] = 'unmapped'
    assert cloud_post(client, payload).status_code == 403


def test_twilio_delivery_failure_uses_signed_business_sender(client, app):
    from service import webhook_inbox
    path = '/whatsapp/status'
    data = {'From':'whatsapp:+447700900999','MessageSid':'SM_test','MessageStatus':'undelivered'}
    sig = RequestValidator('configured-token').compute_signature(app.container.settings.BASE_URL.rstrip('/') + path, data)
    assert client.post(path, data=data).status_code == 403
    assert client.post(path, data=data, headers={'X-Twilio-Signature':sig}).status_code == 204
    assert webhook_inbox.delivery_counts('EXAMPLE', 60)['failed'] == 1


def test_complimentary_scale_grants_whatsapp_without_a_paid_contract(client, app, monkeypatch):
    from service import subscriptions
    from tests.test_subscriptions import identity

    monkeypatch.setattr(subscriptions, 'configured', lambda: True)
    monkeypatch.setattr(subscriptions, 'client', lambda: pytest.fail('provider billing call'))
    calls = []
    monkeypatch.setattr('routes.whatsapp_routes._reply', lambda *_: calls.append('reply') or 'Test answer')
    identity(client)
    grant = {'plan_id': 'scale', 'reason': 'Owner development workspace'}
    assert client.post('/billing/complimentary-plan', json=grant).status_code == 200

    def status():
        return client.get('/admin/api/integrations?tenant=EXAMPLE').get_json()['whatsapp']

    def receive(event):
        payload = _cloud_payload()
        payload['entry'][0]['changes'][0]['value']['messages'][0]['id'] = event
        assert cloud_post(client, payload).status_code == 200

    assert status()['subscription_enabled'] is True
    assert not subscriptions.whatsapp_enabled('OTHER')
    receive('wamid.active')
    receive('wamid.active')
    assert calls == ['reply']
    assert client.post('/billing/whatsapp', json={'enabled': False}).status_code == 200
    assert subscriptions.plan_state('EXAMPLE')['whatsapp_paused']
    assert status()['subscription_enabled'] is False
    receive('wamid.paused')
    assert calls == ['reply']
    assert client.post('/billing/whatsapp', json={'enabled': True}).status_code == 200
    receive('wamid.resumed')
    assert calls == ['reply', 'reply']
    assert client.post('/billing/complimentary-plan', json={**grant, 'enabled': False}).status_code == 200
    assert status()['subscription_enabled'] is False
    receive('wamid.revoked')
    assert calls == ['reply', 'reply']
    monkeypatch.setattr(subscriptions, 'configured', lambda: False)
    assert not subscriptions.whatsapp_enabled('EXAMPLE')
