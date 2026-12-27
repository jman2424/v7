"""Pre-migration architecture protection suite for critical customer journeys.

All tests use offline synthetic fixtures and signed webhooks — never real
customer data or external provider network calls.
"""
from __future__ import annotations

from dataclasses import replace
import hashlib
import hmac
import json
import logging
from pathlib import Path
import shutil
from xml.etree import ElementTree as ET

from twilio.request_validator import RequestValidator

from app import create_app
from service import business_channels as channels
from service import business_operations as operations
from service import channel_worker, plan_catalog, subscriptions
from service.request_trace import TRACE_LOGGER_NAME, safe_token, trace_event
from tests.conftest import set_test_identity
from tests.test_business_channel_providers import configured as _phone_configured, phone
from tests.test_whatsapp_configuration import configure as configure_meta


configured = _phone_configured


def _meta_post(client, payload, *, secret="synthetic-meta-secret"):
    body = json.dumps(payload).encode()
    sig = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return client.post(
        "/whatsapp/webhook",
        data=body,
        content_type="application/json",
        headers={"X-Hub-Signature-256": "sha256=" + sig},
    )


def _meta_text_payload(*, msg_id: str, sender: str, text: str, phone_id: str = "12345"):
    return {
        "entry": [{
            "changes": [{
                "value": {
                    "metadata": {"phone_number_id": phone_id},
                    "messages": [{
                        "id": msg_id,
                        "type": "text",
                        "from": sender,
                        "text": {"body": text},
                    }],
                },
            }],
        }],
    }


def _parse_traces(caplog):
    records = []
    for rec in caplog.records:
        if rec.name == TRACE_LOGGER_NAME and rec.getMessage().startswith("TRACE "):
            records.append(json.loads(rec.getMessage().removeprefix("TRACE ")))
    return records


def test_unlisted_whatsapp_sender_replies_once_with_correlated_redacted_traces(client, app, monkeypatch, caplog):
    """First WhatsApp message from a brand-new unlisted sender gets one reply and full trace without PII."""
    configure_meta(app)
    sends = []
    monkeypatch.setattr("routes.whatsapp_routes.send_reply", lambda event, reply, **kw: (sends.append(reply), "wamid.out.1")[1])
    monkeypatch.setattr(
        app.container.for_tenant("EXAMPLE").handler,
        "handle",
        lambda text, **kw: {"reply": "We open Monday to Friday, 9am to 5pm.", "intent": "faq"},
    )
    sender = "447700912345"
    secret_body = "Unique customer question about boiler service at 42 High Street"
    with caplog.at_level(logging.INFO):
        first = _meta_post(client, _meta_text_payload(msg_id="wamid.unlisted.1", sender=sender, text=secret_body))
        retry = _meta_post(client, _meta_text_payload(msg_id="wamid.unlisted.1", sender=sender, text=secret_body))
        receipt = _meta_post(client, {
            "entry": [{"changes": [{"value": {
                "metadata": {"phone_number_id": "12345"},
                "statuses": [{"id": "wamid.out.1", "status": "delivered"}],
            }}]}]
        })

    assert first.status_code == 200 and retry.status_code == 200 and receipt.status_code == 200
    assert len(sends) == 1
    first_rid = first.headers["X-Request-ID"]
    retry_rid = retry.headers["X-Request-ID"]
    traces = _parse_traces(caplog)
    first_stages = [t["stage"] for t in traces if t["request_id"] == first_rid]
    assert first_stages == ["verified", "routed", "processed", "sent"]
    first_trace_ids = {t["trace_id"] for t in traces if t["request_id"] == first_rid and "trace_id" in t}
    assert len(first_trace_ids) == 1
    retry_traces = [t for t in traces if t["request_id"] == retry_rid and t["stage"] == "skipped"]
    assert retry_traces and retry_traces[0]["reason"] == "already_processed"
    assert any(t["stage"] == "delivered" and t.get("status") == "delivered" for t in traces)

    # Redaction invariant: no sender number, token, or customer message text anywhere in trace logs.
    raw_trace_text = "\n".join(rec.getMessage() for rec in caplog.records if rec.name == TRACE_LOGGER_NAME)
    for forbidden in (sender, secret_body, "synthetic-meta-secret", "synthetic-meta-token", "42 High Street"):
        assert forbidden not in raw_trace_text


def test_whatsapp_reply_and_dedup_survive_redeploy(tmp_path, monkeypatch):
    """After a fresh app restart (redeploy), retries do not duplicate and new messages still reply."""
    data_dir = tmp_path / "data"
    (data_dir / "EXAMPLE").mkdir(parents=True)
    for name, value in (
        ("business_profile.json", {"business_name": "Example Co", "phone": "+441234567890", "email": "hi@example.test"}),
        ("catalog.json", []),
        ("faqs.json", []),
    ):
        (data_dir / "EXAMPLE" / name).write_text(json.dumps(value), encoding="utf-8")

    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("SECRET_KEY", "redeploy-test-secret-0123456789abcdef")
    monkeypatch.setenv("V7_DATA_DIR", str(data_dir))
    monkeypatch.setenv("ANALYTICS_DB_PATH", str(tmp_path / "analytics.db"))
    monkeypatch.setenv("SECURITY_DB_PATH", str(tmp_path / "security.db"))
    monkeypatch.setenv("CRM_SNAPSHOT_PATH", str(tmp_path / "crm.json"))
    monkeypatch.setenv("WHATSAPP_APP_SECRET", "redeploy-meta-secret")
    monkeypatch.setenv("WHATSAPP_TOKEN", "redeploy-meta-token")
    monkeypatch.setenv("WHATSAPP_PHONE_ID", "98765")
    monkeypatch.setenv("WHATSAPP_PROVIDER_MODE", "meta")
    monkeypatch.setenv("BUSINESS_KEY", "EXAMPLE")

    sent_ids = []
    monkeypatch.setattr("routes.whatsapp_routes.send_reply", lambda event, reply, **kw: (sent_ids.append(event["raw"]["id"]), "wamid.out")[1])

    # Instance 1 (before redeploy)
    app1 = create_app({"TESTING": True})
    monkeypatch.setattr(app1.container.for_tenant("EXAMPLE").handler, "handle", lambda *a, **kw: {"reply": "Before redeploy reply", "intent": "faq"})
    res1 = _meta_post(app1.test_client(), _meta_text_payload(msg_id="wamid.before.1", sender="447700900001", text="Hi", phone_id="98765"), secret="redeploy-meta-secret")
    assert res1.status_code == 200
    assert sent_ids == ["wamid.before.1"]

    # Instance 2 (fresh process after redeploy, same durable DB)
    app2 = create_app({"TESTING": True})
    monkeypatch.setattr(app2.container.for_tenant("EXAMPLE").handler, "handle", lambda *a, **kw: {"reply": "After redeploy reply", "intent": "faq"})
    c2 = app2.test_client()
    # Replay of pre-redeploy message must NOT send a duplicate reply.
    dup = _meta_post(c2, _meta_text_payload(msg_id="wamid.before.1", sender="447700900001", text="Hi", phone_id="98765"), secret="redeploy-meta-secret")
    assert dup.status_code == 200
    assert sent_ids == ["wamid.before.1"]
    # Brand-new message after redeploy MUST reply normally.
    fresh = _meta_post(c2, _meta_text_payload(msg_id="wamid.after.2", sender="447700900002", text="Hello again", phone_id="98765"), secret="redeploy-meta-secret")
    assert fresh.status_code == 200
    assert sent_ids == ["wamid.before.1", "wamid.after.2"]


def test_internal_workspace_whatsapp_access_does_not_bypass_paid_plan_rules(client, app, monkeypatch, caplog):
    """Internal marketing tenant works without paid contract; Starter customer tenant is still blocked."""
    app.container.settings = replace(
        app.container.settings,
        PLATFORM_MARKETING_TENANT="EXAMPLE",
        WHATSAPP_APP_SECRET="synthetic-meta-secret",
        WHATSAPP_TOKEN="synthetic-meta-token",
        WHATSAPP_PROVIDER_MODE="meta",
        WHATSAPP_META_TENANT_MAP={"11111": "EXAMPLE", "22222": "STARTERCO"},
    )
    # Grant complimentary Scale to the internal workspace (no Stripe contract),
    # while STARTERCO has an active paid Starter plan (website-only, no WhatsApp).
    subscriptions.grant_complimentary_scale("EXAMPLE")
    business_root = Path(app.container.storage.business_root)
    shutil.copytree(business_root / "EXAMPLE", business_root / "STARTERCO", dirs_exist_ok=True)
    with subscriptions.connection("STARTERCO") as db:
        db.execute("INSERT OR REPLACE INTO billing_plan_state(tenant,selected_plan,active_plan,setup_plan,whatsapp_paused) VALUES ('STARTERCO','starter','starter',NULL,0)")
        db.execute("INSERT OR REPLACE INTO billing_contracts(tenant,kind,ref,status,next_due) VALUES ('STARTERCO','platform','ref-starter','active',9999999999)")

    monkeypatch.setattr("service.tenant_access.activation", lambda t: {"status": "platform_internal" if t == "EXAMPLE" else "active", "active": True})
    sends = []
    monkeypatch.setattr("routes.whatsapp_routes.send_reply", lambda event, reply, **kw: (sends.append((event["metadata"]["phone_number_id"], reply)), "wamid.out")[1])
    monkeypatch.setattr(app.container.for_tenant("EXAMPLE").handler, "handle", lambda *a, **kw: {"reply": "Welcome to Vertex Seven.", "intent": "faq"})

    with caplog.at_level(logging.INFO):
        ok_internal = _meta_post(client, _meta_text_payload(msg_id="wamid.int.1", sender="447700900111", text="Hi", phone_id="11111"))
        blocked_starter = _meta_post(client, _meta_text_payload(msg_id="wamid.str.1", sender="447700900222", text="Hi", phone_id="22222"))

    assert ok_internal.status_code == 200 and blocked_starter.status_code == 200
    assert [pid for pid, _ in sends] == ["11111"]
    traces = _parse_traces(caplog)
    starter_skip = [t for t in traces if t["request_id"] == blocked_starter.headers["X-Request-ID"] and t["stage"] == "skipped"]
    assert starter_skip and starter_skip[0]["reason"] == "channel_not_entitled"


def test_application_first_signup_link_and_catalogue_pricing_truth(app, monkeypatch):
    """New buyers asking to sign up or check pricing get verified plan prices and the /console/?apply=1 link."""
    from service.platform_offer_knowledge import automatic_buyer_response, public_plan_context

    monkeypatch.setattr(subscriptions, "internal_business", lambda tenant: tenant == "EXAMPLE")
    with app.app_context():
        ctx = public_plan_context("EXAMPLE")
        reply, dest_id = automatic_buyer_response(
            "I am a 2-person plumber who only needs website chat. Which plan fits and how much is month one?",
            ctx,
        )
        assert "Starter" in reply
        assert "£99" in reply and "£109" in reply
        assert dest_id == "platform_apply"


def test_meta_whatsapp_remains_separate_from_twilio_voice(client, app, configured, monkeypatch):
    """Setting WHATSAPP_PROVIDER_MODE=meta rejects Twilio WhatsApp while Meta WhatsApp and Twilio Voice both work."""
    configure_meta(app)
    app.container.settings = replace(app.container.settings, WHATSAPP_PROVIDER_MODE="meta")
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "twilio-wa-token")
    monkeypatch.setenv("TWILIO_WHATSAPP_NUMBER", "whatsapp:+447700900999")
    monkeypatch.setattr("routes.whatsapp_routes.send_reply", lambda *a, **kw: "wamid.ok")
    monkeypatch.setattr(app.container.for_tenant("EXAMPLE").handler, "handle", lambda *a, **kw: {"reply": "Meta reply", "intent": "faq"})

    # 1. Twilio WhatsApp rejected cleanly when mode is Meta-only.
    form = {"Body": "Hi", "From": "whatsapp:+447700900123", "To": "whatsapp:+447700900999", "MessageSid": "SMsep1"}
    sig = RequestValidator("twilio-wa-token").compute_signature(app.container.settings.BASE_URL + "/whatsapp/webhook", form)
    wa_twilio = client.post("/whatsapp/webhook", data=form, headers={"X-Twilio-Signature": sig})
    assert wa_twilio.status_code == 503

    # 2. Meta WhatsApp still succeeds.
    wa_meta = _meta_post(client, _meta_text_payload(msg_id="wamid.sep.1", sender="447700900123", text="Hi"))
    assert wa_meta.status_code == 200

    # 3. Twilio Voice still opens independently using V7_PHONE_AUTH_TOKEN.
    voice_open = phone(client, app)
    assert voice_open.status_code == 200
    assert ET.fromstring(voice_open.data).find("Gather") is not None


def test_phone_opening_barge_in_pricing_and_non_hangup_fallback_with_trace_correlation(client, app, configured, monkeypatch, caplog):
    """Phone opens with disclosure, answers known pricing interruptibly, clarifies once, and falls back without abrupt hangup."""
    monkeypatch.setattr(subscriptions, "internal_business", lambda tenant: tenant == "EXAMPLE")
    monkeypatch.setattr(
        configured.for_tenant("EXAMPLE").handler,
        "handle",
        lambda *a, **kw: {"reply": "Please check with our team.", "intent": "fallback", "fallback": True},
    )

    with caplog.at_level(logging.INFO):
        # 1. Opening plays notice before Gather.
        open_resp = phone(client, app)
        assert open_resp.status_code == 200
        open_xml = ET.fromstring(open_resp.data)
        assert open_xml[0].tag == "Say"
        gather = open_xml.find("Gather")
        assert gather is not None and gather.get("input") == "speech dtmf"

        # 2. Known pricing question answered directly inside an interruptible Gather.
        price_resp = phone(client, app, gather.get("action"), SpeechResult="What are your monthly prices?", Confidence="0.95")
        assert price_resp.status_code == 200
        price_xml = ET.fromstring(price_resp.data)
        assert price_xml[0].tag == "Gather"
        spoken = price_xml.findtext("Gather/Say/prosody") or ""
        assert "Starter" in spoken and str(plan_catalog.PLANS["starter"]["monthly_pence"] // 100) in spoken

        # 3. Unclear speech clarifies once without hanging up.
        unclear_resp = phone(client, app, price_xml.find("Gather").get("action"), SpeechResult="mumble", Confidence="0.40")
        assert unclear_resp.status_code == 200
        unclear_xml = ET.fromstring(unclear_resp.data)
        assert unclear_xml.find("Gather") is not None

        # 4. Worker fallback asks for detail and keeps caller in Gather (no unexpected hangup).
        turn_resp = phone(client, app, price_xml.find("Gather").get("action"), SpeechResult="Can you build a custom enterprise ERP?", Confidence="0.95")
        turn_rid = turn_resp.headers["X-Request-ID"]
        poll_url = ET.fromstring(turn_resp.data).findtext("Redirect")
        assert poll_url
        assert channel_worker.process_one(configured, "EXAMPLE")
        fallback_resp = phone(client, app, poll_url)
        assert fallback_resp.status_code == 200
        fb_xml = ET.fromstring(fallback_resp.data)
        assert fb_xml.find("Gather") is not None
        assert "which product or service" in fallback_resp.text and "saved for the team" not in fallback_resp.text

    traces = _parse_traces(caplog)
    # Worker trace must correlate back to the originating HTTP turn request_id.
    worker_traces = [t for t in traces if t["request_id"] == turn_rid and t["stage"] == "processed"]
    assert worker_traces, f"Expected worker trace correlated to turn request_id {turn_rid}"
    # No caller speech transcript or phone number leaked in trace logs.
    raw_trace = "\n".join(rec.getMessage() for rec in caplog.records if rec.name == TRACE_LOGGER_NAME)
    assert "custom enterprise ERP" not in raw_trace and "447700" not in raw_trace


def test_widget_embed_auth_tenant_isolation_and_trace_secret_redaction(client, app, caplog):
    """Widget embed sets trace header, auth/tenancy fail closed, and trace_event strips secrets/PII."""
    # Widget bootstrap succeeds with X-Request-ID.
    embed = client.get("/widget.js?tenant=EXAMPLE")
    assert embed.status_code == 200
    assert len(embed.headers.get("X-Request-ID", "")) == 24

    # Sign-in and billing endpoints reject unauthenticated access.
    assert client.get("/billing/subscription").status_code == 401
    assert client.get("/admin/api/business-operations?tenant=EXAMPLE").status_code == 401

    # Authenticated owner of EXAMPLE cannot read OTHER tenant billing or operations.
    with client.session_transaction() as state:
        set_test_identity(client, state, {"id": "owner-iso", "email": "owner@example.test", "roles": ["business_owner"], "tenant": "EXAMPLE"})
    assert client.get("/billing/subscription?tenant=OTHER").status_code == 403
    assert client.get("/admin/api/business-operations?tenant=OTHER").status_code == 403

    # Trace redaction helper strictly rejects tokens, emails, and free-form customer text.
    assert safe_token("sk-live-secret123") == ""
    assert safe_token("whsec_secret123") == ""
    assert safe_token("Bearer abcdef") == ""
    assert safe_token("customer@example.com") == ""
    assert safe_token("Hello my postcode is SW1A 1AA") == ""
    assert safe_token("channel_not_entitled") == "channel_not_entitled"

    with caplog.at_level(logging.INFO):
        rec = trace_event("whatsapp", "failed", "sk-secret", reason="customer@example.com", source="cloud")
    assert rec["outcome"] == "unknown"
    assert "reason" not in rec
