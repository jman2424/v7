"""Signed Twilio status callbacks are recorded on the existing receipt store."""
from twilio.request_validator import RequestValidator

from service import channel_activity as activity
from tests.test_whatsapp_webhook import whatsapp_config as _config

whatsapp_config = _config


def _status(client, app, form):
    url = app.container.settings.BASE_URL + "/whatsapp/status"
    signature = RequestValidator("configured-token").compute_signature(url, form)
    return client.post("/whatsapp/status", data=form, headers={"X-Twilio-Signature": signature})


def test_twilio_failed_status_is_visible_to_the_owner(client, app):
    form = {
        "MessageSid": "SMfailed1",
        "MessageStatus": "failed",
        "From": "whatsapp:+447700900999",
        "To": "whatsapp:+447700900123",
    }
    assert _status(client, app, form).status_code == 204
    traces = activity.listing("EXAMPLE", status="failed")
    assert traces
    assert any(step["stage"] == "failed" for step in traces[0]["steps"])


def test_unsigned_twilio_status_is_rejected(client, app):
    response = client.post("/whatsapp/status", data={
        "MessageSid": "SMfailed2", "MessageStatus": "delivered",
        "From": "whatsapp:+447700900999", "To": "whatsapp:+447700900123",
    })
    assert response.status_code == 403
