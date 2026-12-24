import hashlib
import hmac
import json
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from flask import Flask

from routes import meta_social_routes as social


@pytest.mark.parametrize("channel,object_type,host", [
    ("instagram", "instagram", "graph.instagram.com"),
    ("messenger", "page", "graph.facebook.com"),
])
def test_social_webhook(monkeypatch, channel, object_type, host):
    app = Flask(__name__)
    app.register_blueprint(social.bp)
    client = app.test_client()
    path = "/webhook/meta/social/" + channel
    assert client.get(path).status_code == 404
    for key, value in dict(ENABLED="1", APP_SECRET="test_secret", VERIFY_TOKEN="callback",
                           ACCESS_TOKEN="fake", TENANT="vertex", ACCOUNT_ID="100",
                           TESTERS="200", GRAPH_VERSION="v27.0").items():
        monkeypatch.setenv(f"V7_{channel.upper()}_PILOT_{key}", value)
    assert client.get(path + "?hub.mode=subscribe&hub.verify_token=callback&hub.challenge=123").data == b"123"
    assert client.get(path + "?hub.mode=subscribe&hub.verify_token=bad").status_code == 403
    monkeypatch.setattr(social, "activation", lambda tenant: {"active": tenant == "vertex"})
    handle = Mock(return_value={"reply": "Business prices", "intent": "faq"})
    monkeypatch.setattr(social, "get_tenant_container", lambda tenant: SimpleNamespace(
        handler=SimpleNamespace(handle=handle), settings=SimpleNamespace(BUSINESS_KEY=tenant), storage=None))
    monkeypatch.setattr(social, "whatsapp_text", lambda result, *args, **kwargs: result["reply"])
    seen = {}
    def reserve(*args):
        key = args[:3]
        if key in seen:
            return seen[key], {}, None
        seen[key] = "processing"
        return "new", {}, 1
    def checkpoint(*args, dispatched=False):
        assert seen[args[:3]] == ("dispatching" if dispatched else "processing")
        seen[args[:3]] = args[4]
    monkeypatch.setattr(social.webhook_inbox, "reserve_delivery", reserve)
    monkeypatch.setattr(social.webhook_inbox, "checkpoint", checkpoint)
    post = Mock(return_value=SimpleNamespace(status_code=200, json=lambda: {"message_id": "out"}))
    monkeypatch.setattr(social.requests, "post", post)

    stamp = int(time.time() * 1000)
    def send(sender="200", recipient="100", timestamp=stamp, signed=True, **extras):
        event = {"sender": {"id": sender}, "recipient": {"id": recipient}, "timestamp": timestamp,
                 "message": {"mid": "mid", "text": "How much?", **extras}}
        body = json.dumps({"object": object_type, "entry": [{"id": "100", "messaging": [event]}]}).encode()
        header = "sha256=" + hmac.new(b"test_secret", body, hashlib.sha256).hexdigest() if signed else ""
        return client.post(path, data=body, headers={"X-Hub-Signature-256": header})
    monkeypatch.delenv(f"V7_{channel.upper()}_PILOT_TESTERS")
    assert client.get(path + "?hub.mode=subscribe&hub.verify_token=callback&hub.challenge=123").data == b"123"
    assert send().status_code == 200 and not handle.called
    monkeypatch.setenv(f"V7_{channel.upper()}_PILOT_TESTERS", "200")
    assert send(signed=False).status_code == 403
    assert send(sender="201").status_code == 200
    assert send(recipient="101").status_code == 200
    assert send(timestamp=stamp - 86401000).status_code == 200
    assert send(is_echo=True).status_code == 200
    assert not handle.called and not post.called
    assert send().status_code == send().status_code == 200
    handle.assert_called_once_with("How much?", tenant="vertex", session_id=f"{channel}:100:200",
                                   channel=channel, metadata={"source": "meta_pilot"})
    post.assert_called_once()
    assert post.call_args.args[0] == f"https://{host}/v27.0/100/messages"
    assert post.call_args.kwargs["json"]["recipient"] == {"id": "200"}
    if channel == "instagram":
        assert "messaging_type" not in post.call_args.kwargs["json"]
    else:
        assert post.call_args.kwargs["json"]["messaging_type"] == "RESPONSE"
    post.side_effect = social.requests.Timeout()
    assert send(mid="ambiguous").status_code == send(mid="ambiguous").status_code == 200
    assert post.call_count == 2
