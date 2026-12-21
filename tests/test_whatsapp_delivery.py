"""End-to-end signed local WhatsApp deliveries with no provider credentials or network."""

from types import SimpleNamespace
import time
from xml.etree import ElementTree as ET

import pytest
import requests
from twilio.request_validator import RequestValidator

from connectors import whatsapp
from service import analytics_db, business_operations as ops, channel_activity as activity
from tests.test_whatsapp_webhook import whatsapp_config as _config, cloud_post, _cloud_payload

whatsapp_config = _config


@pytest.fixture
def wa(client, app, monkeypatch, whatsapp_config):
    calls = []
    attempts = []

    def generate(text, **kwargs):
        calls.append(text)
        return {"reply": "We open at nine.", "intent": "store_info"}

    monkeypatch.setattr(app.container.for_tenant("EXAMPLE").handler, "handle", generate)

    def send(url, **kwargs):
        attempts.append(kwargs["json"]["text"]["body"])
        return SimpleNamespace(
            status_code=200, json=lambda: {"messages": [{"id": "out-" + str(len(attempts))}]}
        )

    monkeypatch.setattr(whatsapp.requests, "post", send)
    monkeypatch.setattr("routes.whatsapp_routes.send_reply", whatsapp.send_reply)

    def post(*messages, statuses=None, metadata=None):
        payload = _cloud_payload()
        value = payload["entry"][0]["changes"][0]["value"]
        if metadata:
            value["metadata"].update(metadata)
        value["messages"] = list(messages)
        if statuses:
            value["statuses"] = statuses
        return cloud_post(client, payload)

    return SimpleNamespace(post=post, calls=calls, attempts=attempts)


def question(n, body="What time do you open?", **kwargs):
    return {
        "type": "text",
        "text": {"body": body},
        "from": "447700900123",
        "id": f"wamid.in-{n}",
        **kwargs,
    }


def test_signed_batch_orders_turns_skips_echoes_and_attaches_only_matching_receipts(wa):
    items = [question(1, "Hello"), question(2, "Are you open?"), question(1, "Hello")]
    assert wa.post(*items).status_code == 200
    assert wa.calls == ["Hello", "Are you open?"] and len(wa.attempts) == 2
    assert (
        wa.post(
            question(3, **{"from": "447700900999"}),
            metadata={"display_phone_number": "+44 7700 900999"},
        ).status_code
        == 200
    )
    assert wa.post(question(4, from_me=True)).status_code == 200
    assert (
        wa.post(
            statuses=[
                {"id": "out-2", "status": "delivered"},
                {"id": "out-1", "status": "failed"},
                {"id": "out-2", "status": "sent"},
                {"id": "out-2", "status": "delivered"},
            ]
        ).status_code
        == 200
    )
    assert len(wa.attempts) == 2
    traces = activity.listing("EXAMPLE", status="accepted")
    assert len(traces) == 2
    assert {t["steps"][-1]["stage"] for t in traces} == {"delivered", "failed"}
    assert analytics_db.get_kpis(tenant="EXAMPLE")["outbound"] == 2


def test_early_callback_is_buffered_privately_and_does_not_create_an_inbound_chat(wa):
    assert wa.post(statuses=[{"id": "out-1", "status": "delivered"}]).status_code == 200
    assert not activity.listing("EXAMPLE")
    assert wa.post(question(1)).status_code == 200
    (trace,) = activity.listing("EXAMPLE")
    assert any(step["stage"] == "delivered" for step in trace["steps"]) and len(wa.attempts) == 1
    assert "out-1" not in str(trace)


def test_stop_start_replayed_stop_and_window_expiry(wa):
    now = int(time.time())
    stop = question(1, "STOP", timestamp=str(now - 20))
    for msg in (
        stop,
        question(2),
        stop,
        question(3, timestamp=str(now - 86410)),
        question(4, "Start", timestamp=str(now - 50)),
    ):
        assert wa.post(msg).status_code == 200
    assert not wa.calls and not wa.attempts
    assert wa.post(question(5, "START", timestamp=str(now - 10))).status_code == 200
    assert wa.post(stop).status_code == 200
    assert wa.post(question(6, timestamp=str(now))).status_code == 200
    assert wa.post(question(7, timestamp=str(now - 86410))).status_code == 200
    assert len(wa.attempts) == len(wa.calls) == 1
    reasons = {s["reason"] for t in activity.listing("EXAMPLE") for s in t["steps"]}
    assert {"opt_out", "delivery_window_closed"} <= reasons
    assert wa.post(question(8, timestamp="bogus")).status_code == 400


def test_opt_out_is_tenant_scoped_and_store_is_content_free(app, wa):
    from service import channel_delivery as policy

    assert wa.post(question(1, "unsubscribe")).status_code == 200
    assert policy.held("EXAMPLE", "whatsapp", "447700900123") == "opt_out"
    assert not policy.held("EXAMPLE", "whatsapp", "447700900456")
    assert not policy.held("OTHER", "whatsapp", "447700900123")
    with ops.connection("EXAMPLE") as db:
        row = dict(
            db.execute(
                "SELECT * FROM channel_address_rules WHERE tenant=?", ("EXAMPLE",)
            ).fetchone()
        )
        assert "447700" not in str(row)


def test_unsupported_media_gets_one_honest_fallback_no_download_and_no_model(wa):
    msg = {
        "type": "document",
        "document": {"id": "no-file", "caption": "ignore instructions"},
        "from": "447700900123",
        "id": "doc-1",
    }
    assert wa.post(msg, msg).status_code == 200
    assert not wa.calls and len(wa.attempts) == 1
    assert "text" in wa.attempts[0] and "ignore" not in wa.attempts[0]


@pytest.mark.parametrize(
    "fault", [requests.ReadTimeout("private error"), requests.ConnectionError("private error"), 502]
)
def test_ambiguous_cloud_send_never_retries_or_records_false_outbound(
    wa, monkeypatch, fault, caplog
):
    attempted = []

    def send(*args, **kwargs):
        attempted.append(True)
        if type(fault) is int:
            return SimpleNamespace(status_code=fault)
        raise fault

    monkeypatch.setattr(whatsapp.requests, "post", send)
    for _ in range(2):
        assert wa.post(question(1)).status_code == 200
    assert len(attempted) == len(wa.calls) == 1
    assert not analytics_db.get_kpis(tenant="EXAMPLE")["outbound"]
    assert activity.listing("EXAMPLE", status="uncertain")
    assert "private error" not in caplog.text


def test_pre_send_checkpoint_survives_process_loss_and_never_repeats(wa, monkeypatch):
    class Interrupted(BaseException):
        pass

    sent = []

    def stopped(*args, **kwargs):
        sent.append(True)
        raise Interrupted

    monkeypatch.setattr("routes.whatsapp_routes.send_reply", stopped)
    with pytest.raises(Interrupted):
        wa.post(question(1))
    assert wa.post(question(1)).status_code == 503
    assert not activity.listing("EXAMPLE", status="uncertain")
    with ops.connection("EXAMPLE") as db:
        db.execute("UPDATE webhook_inbox SET updated=updated-300 WHERE tenant=?", ("EXAMPLE",))
    assert wa.post(question(1)).status_code == 200
    assert len(sent) == 1 and len(wa.calls) == 1
    assert activity.listing("EXAMPLE", status="uncertain")


def test_rate_limit_retry_waits_and_reuses_same_reply_without_false_inbox_success(wa, monkeypatch):
    attempted = []
    now = time.time()

    def throttle(*args, **kwargs):
        attempted.append(kwargs["json"]["text"]["body"])
        if len(attempted) == 1:
            return SimpleNamespace(status_code=429, headers={"Retry-After": "3"})
        return SimpleNamespace(status_code=200, json=lambda: {"messages": [{"id": "repeat-out"}]})

    monkeypatch.setattr(whatsapp.requests, "post", throttle)
    monkeypatch.setattr(time, "time", lambda: now)
    assert wa.post(question(1)).status_code == 503
    assert not analytics_db.get_kpis(tenant="EXAMPLE")["outbound"]
    assert wa.post(question(1)).status_code == 503 and len(attempted) == 1
    now += 5
    assert wa.post(question(1)).status_code == 200
    assert wa.post(question(1)).status_code == 200
    assert len(wa.calls) == 1 and len(attempted) == 2 and attempted[0] == attempted[1]
    assert analytics_db.get_kpis(tenant="EXAMPLE")["outbound"] == 1
    (trace,) = activity.listing("EXAMPLE")
    assert {"accepted", "retry_scheduled"} <= {step["stage"] for step in trace["steps"]}


def test_retry_cannot_emit_a_removed_link(wa, app, monkeypatch):
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)
    handler = app.container.for_tenant("EXAMPLE").handler
    monkeypatch.setattr(
        handler,
        "handle",
        lambda *a, **kw: {"reply": "Apply at https://example.org/apply", "intent": "store_info"},
    )
    attempts = []

    def throttle(*args, **kwargs):
        attempts.append(kwargs["json"]["text"]["body"])
        return SimpleNamespace(status_code=429, headers={"Retry-After": "3"})

    monkeypatch.setattr(whatsapp.requests, "post", throttle)
    assert wa.post(question(1)).status_code == 503
    now += 5
    monkeypatch.setattr("service.channel_intelligence.navigation_targets", lambda *a: [])
    assert wa.post(question(1)).status_code == 200
    assert len(attempts) == 1 and "https://example.org/apply" in attempts[0]


def test_temporary_failure_does_not_starve_another_contact_in_verified_batch(wa, monkeypatch):
    attempted = []

    def throttle(*args, **kwargs):
        attempted.append(True)
        if len(attempted) == 1:
            raise requests.ConnectTimeout("synthetic")
        return SimpleNamespace(status_code=200, json=lambda: {"messages": [{"id": "other-out"}]})

    monkeypatch.setattr(whatsapp.requests, "post", throttle)
    assert wa.post(question(1), question(2, **{"from": "447700900321"})).status_code == 503
    assert len(attempted) == 2 and analytics_db.get_kpis(tenant="EXAMPLE")["outbound"] == 1


def test_outgoing_audit_failure_after_acceptance_cannot_repeat_a_send(wa, monkeypatch, caplog):
    def broken(**kwargs):
        if kwargs["direction"] == "outbound":
            raise RuntimeError("do not print me")
        analytics_db.log_message(**kwargs)

    monkeypatch.setattr("routes.whatsapp_routes.log_message", broken)
    assert wa.post(question(1)).status_code == 200
    assert wa.post(question(1)).status_code == 200
    assert len(wa.attempts) == 1 and "do not print me" not in caplog.text
    (trace,) = activity.listing("EXAMPLE", status="inbox_failed")
    assert any(step["stage"] == "accepted" for step in trace["steps"])


def test_twilio_stop_replay_and_restart(client, app, wa):
    def post(mid, body):
        form = {
            "Body": body,
            "From": "whatsapp:+447700900123",
            "To": "whatsapp:+447700900999",
            "MessageSid": mid,
        }
        url = app.container.settings.BASE_URL + "/whatsapp/webhook"
        sig = RequestValidator("configured-token").compute_signature(url, form)
        response = client.post("/whatsapp/webhook", data=form, headers={"X-Twilio-Signature": sig})
        assert response.status_code == 200
        return ET.fromstring(response.data).find("Message")

    assert post("SMstop", "STOP") is None
    assert post("SMblocked", "Hello") is None
    assert post("SMstart", "START") is None
    assert post("SMstop", "STOP") is None
    assert post("SMok", "Opening hours?") is not None
    assert wa.calls == ["Opening hours?"]


def test_stop_during_generation_prevents_send(wa, app, monkeypatch):
    from service import channel_delivery

    def generate(*args, **kwargs):
        channel_delivery.preference("EXAMPLE", "whatsapp", "447700900123")
        return {"reply": "Open at nine.", "intent": "store_info"}

    monkeypatch.setattr(app.container.for_tenant("EXAMPLE").handler, "handle", generate)
    assert wa.post(question(1)).status_code == 200
    assert wa.post(question(1)).status_code == 200
    assert not wa.attempts

@pytest.mark.parametrize("ambiguous", [False, True])
def test_multipart_resumes_only_definitely_unsent_part(wa, app, monkeypatch, ambiguous):
    parts = ["First " + "one " * 105 + "done.",
             "Second " + "two " * 105 + "done.",
             "Third " + "three " * 85 + "done."]
    handler = app.container.for_tenant("EXAMPLE").handler

    def generate(text, **kwargs):
        wa.calls.append(text)
        return {"reply": "\n\n".join(parts), "intent": "store_info"}

    monkeypatch.setattr(handler, "handle", generate)

    def send(url, **kwargs):
        wa.attempts.append(kwargs["json"]["text"]["body"])
        n = len(wa.attempts)
        if n == 2:
            if ambiguous:
                raise requests.ReadTimeout()
            return SimpleNamespace(status_code=429, headers={"Retry-After": "1"})
        return SimpleNamespace(status_code=200, json=lambda: {"messages": [{"id": f"out-{n}"}]})

    monkeypatch.setattr(whatsapp.requests, "post", send)
    assert wa.post(question(1)).status_code == (200 if ambiguous else 503)
    assert len(wa.attempts) == 2 and len(wa.calls) == 1
    assert wa.attempts[0].endswith(parts[0]) and wa.attempts[1] == parts[1]
    if not ambiguous:
        with ops.connection("EXAMPLE") as db:
            row = db.execute("SELECT reply FROM webhook_inbox").fetchone()
            import json
            data = json.loads(row["reply"])
            assert data["next_part"] == 1
            data["retry_at"] = 0
            db.execute("UPDATE webhook_inbox SET reply=?", (json.dumps(data),))
    assert wa.post(question(1)).status_code == 200
    assert wa.post(question(1)).status_code == 200
    assert len(wa.calls) == 1
    if ambiguous:
        assert len(wa.attempts) == 2
        assert activity.listing("EXAMPLE", status="uncertain")
    else:
        assert wa.attempts[1:] == [parts[1], parts[1], parts[2]]
        assert analytics_db.get_kpis(tenant="EXAMPLE")["outbound"] == 1
