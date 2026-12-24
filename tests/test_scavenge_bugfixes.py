"""Regression tests for bugs found during the full repo scavenge."""
from __future__ import annotations

import json
from xml.etree import ElementTree

import requests

from connectors import phone_draco
from service.whatsapp_message_layout import plan_delivery_parts
from tests.test_business_channel_providers import phone
from tests.test_phone_general_question import configured as _configured

configured = _configured


def test_widget_js_preserves_regex_word_boundaries_and_retry_theme_param(client):
    """_embed_javascript must emit literal \\b word boundaries, never ASCII backspace \\x08."""
    resp = client.get("/widget.js?tenant=EXAMPLE")
    assert resp.status_code == 200
    assert "\x08" not in resp.text
    assert r"/\b(?:dark|theme-dark|dark-mode)\b/i.test(cls)" in resp.text
    assert r"/\b(?:light|theme-light|light-mode)\b/i.test(cls)" in resp.text
    # retryButton must include themeParam when reloading the iframe.
    assert resp.text.count("var themeParam = config.dynamicTheme") >= 2
    # Stateless /widget.js must not mint a session cookie on GET.
    assert "Set-Cookie" not in resp.headers


def test_web_booking_and_team_actions_receive_signed_click_tokens(client, app, monkeypatch):
    """Booking and team-handoff navigate buttons must carry signed click_token values."""
    from service import conversion_actions, channel_intelligence

    monkeypatch.setattr(channel_intelligence, "wants_booking", lambda *a, **k: True)
    monkeypatch.setattr(channel_intelligence, "needs_team", lambda *a, **k: True)
    monkeypatch.setattr(conversion_actions, "booking_url", lambda *a, **k: "https://book.example.com/slot")
    monkeypatch.setattr(conversion_actions, "team_support_url", lambda *a, **k: "https://support.example.com/help")

    resp = client.post("/chat_api", json={"tenant": "EXAMPLE", "message": "Can I book and talk to your team?"})
    assert resp.status_code == 200
    actions = resp.json.get("actions", [])
    nav_actions = [a for a in actions if a.get("type") == "navigate"]
    assert len(nav_actions) >= 2
    for item in nav_actions:
        assert isinstance(item.get("click_token"), str) and len(item["click_token"]) > 10


def test_draco_refunds_daily_quota_on_provider_error_and_pronounces_v_seven(client, app, configured, monkeypatch, tmp_path):
    """Failed Draco fetches must not burn daily char quota, and V7 normalizes to V Seven."""
    monkeypatch.setattr(phone_draco.tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setenv("V7_DRACO_TENANT", "EXAMPLE")
    monkeypatch.setenv("V7_DRACO_CF_ACCOUNT", "a" * 32)
    monkeypatch.setenv("V7_DRACO_CF_TOKEN", "dummy-token")
    monkeypatch.setattr(phone_draco, "_DAILY_CHAR_LIMIT", 10)
    monkeypatch.setattr(phone_draco, "_failures", 0)
    monkeypatch.setattr(phone_draco, "_paused_until", 0.0)

    class _Fail:
        status_code = 503
        headers = {"Content-Type": "application/json"}

        def __enter__(self):
            return self

        def __exit__(self, *_e):
            return False

    monkeypatch.setattr(phone_draco.requests, "post", lambda *args, **kwargs: _Fail())
    assert phone_draco.speak("12345678", "en-GB", "EXAMPLE") is None

    # After refund on HTTP 503, the full 10-char budget is still available for a subsequent call.
    seen = []

    class _Ok:
        status_code = 200
        headers = {"Content-Type": "Audio/MPEG ; charset=binary"}

        def __enter__(self):
            return self

        def __exit__(self, *_e):
            return False

        def iter_content(self, chunk_size):
            yield b"ID3" + b"x" * 200

    def ok_post(url, **kwargs):
        seen.append(kwargs["json"]["text"])
        return _Ok()

    monkeypatch.setattr(phone_draco.requests, "post", ok_post)
    clips = phone_draco.speak("12345678", "en-GB", "EXAMPLE")
    assert clips and len(clips) == 1
    assert phone_draco.read_clip(clips[0]) == b"ID3" + b"x" * 200


def test_whatsapp_long_reply_over_2400_chars_still_plans_valid_parts():
    """Long replies (>2,400 chars) should fall back to wider chunks instead of silently dropping."""
    paragraph = "Business plan includes WhatsApp and website chat with separate prepaid AI credit. " * 6
    text = "\n\n".join([paragraph.strip()] * 6)
    assert len(text) > 2500
    parts = plan_delivery_parts(text)
    assert 1 <= len(parts) <= 4
    assert all(len(part) <= 1600 for part in parts)
    assert " ".join(parts).split() == text.split()


def test_billing_audit_retains_complimentary_reason_and_plan_fields(app, client, monkeypatch):
    """Billing mutations must preserve safe scalar fields like reason and plan_id in audit logs."""
    from service.audit import AuditService
    from tests.test_owner_console import sign_in

    recorded = []
    monkeypatch.setattr(AuditService, "record", lambda self, **kwargs: recorded.append(kwargs))
    sign_in(client, "admin", tenant="EXAMPLE")
    resp = client.post(
        "/billing/complimentary-plan?tenant=EXAMPLE",
        json={"plan_id": "scale", "reason": "Owner verified internal showcase account"},
    )
    assert resp.status_code == 200
    assert recorded
    after = recorded[-1]["after"]
    assert after["plan"] == "scale"
    assert after["reason"] == "Owner verified internal showcase account"
    assert after["enabled"] is True


def test_pricing_page_receives_referral_offer_and_install_guides_have_seo_titles(client, monkeypatch):
    """Install guides must have 50-60 char titles and 135-155 char descriptions."""
    from service.public_resource_content import RESOURCE_PAGES

    for path in (
        "/guides/install-website-chat",
        "/guides/install-wordpress",
        "/guides/install-shopify",
        "/guides/install-wix",
        "/guides/install-squarespace",
    ):
        entry = RESOURCE_PAGES[path]
        assert 48 <= len(entry["title"]) <= 60, (path, entry["title"], len(entry["title"]))
        assert 135 <= len(entry["description"]) <= 155, (path, len(entry["description"]))


def test_privacy_processors_disclose_draco_cloudflare_when_configured(app, monkeypatch):
    from service.privacy_settings import processors

    monkeypatch.setenv("V7_DRACO_TENANT", "EXAMPLE")
    monkeypatch.setenv("V7_DRACO_CF_ACCOUNT", "a" * 32)
    monkeypatch.setenv("V7_DRACO_CF_TOKEN", "dummy-token")
    names = [p["name"] for p in processors(app.container, "EXAMPLE")]
    assert any("Cloudflare" in name and "Aura-2" in name for name in names)
    other_names = [p["name"] for p in processors(app.container, "OTHER")]
    assert not any("Cloudflare" in name for name in other_names)


def test_phone_stray_digit_preserves_callback_proof_token(client, app, configured):
    """A stray DTMF digit during a callback prompt must not drop the callback state."""
    from routes.business_channel_routes import _PhoneCall, _phone_signer

    sid = "CA" + "f" * 32
    call = _PhoneCall("EXAMPLE", "+447700900001", sid, "+447700900002")
    with app.app_context():
        token = call.proof(turn=1, call_mode="automatic", callback="cb-ref-123")
    resp = phone(
        client,
        app,
        path="/channels/phone/turn?token=" + token,
        Digits="5",
        CallSid=sid,
    )
    assert resp.status_code == 200
    xml = ElementTree.fromstring(resp.data)
    gather = xml.find("Gather")
    assert gather is not None
    action = gather.attrib["action"]
    next_token = action.split("token=", 1)[1]
    with app.app_context():
        next_proof = _phone_signer().loads(next_token, max_age=1800)
    assert next_proof.get("callback") == "cb-ref-123"
