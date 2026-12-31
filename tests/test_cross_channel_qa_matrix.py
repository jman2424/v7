"""Held-out synthetic cross-channel QA matrix benchmarking widget and owner-approved data against phone, WhatsApp, and email."""
from __future__ import annotations

import base64
from dataclasses import replace
import hashlib
import hmac
import json
import re
import time
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree as ET

import pytest
from twilio.request_validator import RequestValidator

from connectors import business_email, whatsapp
from service import (
    analytics_db,
    business_channels as channels,
    business_operations as operations,
    channel_worker,
    plan_catalog,
    platform_offer_knowledge,
    subscriptions,
)
from service.ai_disclosure import EMAIL_NOTICE
from service.tenant_access import register
from tests.test_whatsapp_webhook import _cloud_payload, cloud_post

ORIGIN = "https://vertex-seven.com"
APPLY_URL = ORIGIN + "/console/?apply=1"
APPROVED_PLAN_VIEW_URLS = (ORIGIN + "/#pricing", ORIGIN + "/pricing")
EMAIL_WEBHOOK_SECRET = "whsec_" + base64.b64encode(b"synthetic-cross-channel-qa-key").decode()
TWILIO_ACCOUNT_SID = "AC" + "3" * 32
TWILIO_PHONE_TOKEN = "synthetic-phone-token"
_URL_RE = re.compile(r"https?://[^\s<>)\]]+")


def _extract_urls(text: str) -> list[str]:
    return [url.rstrip(".,;:!?") for url in _URL_RE.findall(text or "")]


def _phone_spoken_text(xml_bytes: bytes) -> str:
    tree = ET.fromstring(xml_bytes)
    gather = tree.find("Gather")
    if gather is not None:
        return " ".join(part.strip() for part in gather.itertext() if part and part.strip())
    return " ".join(part.strip() for part in tree.itertext() if part and part.strip())


def _write_northside_business(business_root: Path) -> None:
    """Seed an isolated synthetic service tenant with owner-approved public business data."""
    src = business_root / "EXAMPLE"
    dst = business_root / "NORTHSIDE"
    dst.mkdir(parents=True, exist_ok=True)
    for item in src.glob("*.json"):
        dst.joinpath(item.name).write_text(item.read_text(encoding="utf-8"), encoding="utf-8")

    (dst / "store_info.json").write_text(
        json.dumps(
            {
                "name": "Northside Plumbing",
                "about": "Boiler servicing, emergency repairs, and heating checks in North London.",
                "email": "help@northsideplumbing.example",
                "phone": "+44 20 7946 0199",
                "website": "https://northsideplumbing.example",
                "hours": "Monday to Saturday, 8am to 6pm",
            }
        ),
        encoding="utf-8",
    )
    (dst / "catalog.json").write_text(
        json.dumps(
            {
                "currency": "GBP",
                "categories": [
                    {
                        "id": "services",
                        "name": "Services",
                        "items": [
                            {
                                "sku": "boiler-service",
                                "name": "Annual Boiler Service",
                                "price": 85,
                                "in_stock": True,
                                "unit": "visit",
                                "description": "Full safety check and certificate for domestic gas boilers.",
                            },
                            {
                                "sku": "radiator-flush",
                                "name": "Radiator Power Flush",
                                "price": 320,
                                "in_stock": True,
                                "unit": "visit",
                                "description": "Clears sludge from up to 8 radiators.",
                            },
                        ],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    (dst / "faq.json").write_text(
        json.dumps(
            [
                {"q": "What are your opening hours?", "a": "We are open Monday to Saturday from 8am to 6pm."},
                {"q": "How long is a boiler service?", "a": "A standard boiler service takes 45 minutes."},
                {"q": "How much is an annual boiler service?", "a": "An annual boiler service is £85 per visit."},
            ]
        ),
        encoding="utf-8",
    )
    (dst / "branches.json").write_text("[]", encoding="utf-8")
    (dst / "delivery.json").write_text(json.dumps({"rules": [], "notes": ""}), encoding="utf-8")
    (dst / "offers.json").write_text("[]", encoding="utf-8")
    (dst / "website_destinations.json").write_text(
        json.dumps(
            [
                {
                    "id": "book_visit",
                    "label": "Book a visit",
                    "url": "https://northsideplumbing.example/book",
                    "purpose": "Book a boiler service or heating appointment.",
                    "enabled": True,
                },
                {
                    "id": "quote_form",
                    "label": "Request a quote",
                    "url": "https://northsideplumbing.example/quote",
                    "purpose": "Request a quote for heating or radiator work.",
                    "enabled": True,
                },
            ]
        ),
        encoding="utf-8",
    )
    (dst / "sales_actions.json").write_text(
        json.dumps(
            {
                "consultation": {"enabled": False, "slots": []},
                "quote": {"enabled": False},
                "callback": {"enabled": True},
            }
        ),
        encoding="utf-8",
    )
    branding = json.loads((dst / "branding.json").read_text(encoding="utf-8"))
    branding.setdefault("widget", {})["allowed_origins"] = ["https://northsideplumbing.example"]
    (dst / "branding.json").write_text(json.dumps(branding), encoding="utf-8")


@pytest.fixture
def qa_env(app, client, monkeypatch):
    """Real Flask entrypoints for Widget, WhatsApp, Phone, and Email with mocked providers and no paid APIs."""
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("V7_EMAIL_INBOX_ROUTES_JSON", raising=False)
    monkeypatch.delenv("V7_EMAIL_SENDERS_JSON", raising=False)
    monkeypatch.setenv("V7_CHANNEL_RESEND_API_KEY", "re_synthetic_not_a_real_key")
    monkeypatch.setenv("V7_EMAIL_WEBHOOK_SECRET", EMAIL_WEBHOOK_SECRET)
    monkeypatch.setenv(
        "V7_EMAIL_ROUTES_JSON",
        json.dumps({"help@northsideplumbing.example": "NORTHSIDE", "sales@vertex-seven.example": "EXAMPLE"}),
    )
    monkeypatch.setenv(
        "V7_PHONE_ROUTES_JSON",
        json.dumps({"+447700900001": "EXAMPLE", "+447700900011": "NORTHSIDE"}),
    )
    monkeypatch.setenv("V7_PHONE_AUTH_TOKEN", TWILIO_PHONE_TOKEN)
    monkeypatch.setenv("V7_PHONE_ACCOUNT_SID", TWILIO_ACCOUNT_SID)
    monkeypatch.setenv("V7_CHANNEL_WORKER", "true")

    root = app.container
    business_root = Path(root.storage.business_root)
    _write_northside_business(business_root)
    root.storage.write_json(
        "EXAMPLE",
        "sales_actions.json",
        {"consultation": {"enabled": False, "slots": []}, "quote": {"enabled": False}, "callback": {"enabled": True}},
    )

    root.settings = replace(
        root.settings,
        BASE_URL=ORIGIN,
        PLATFORM_MARKETING_TENANT="EXAMPLE",
        WHATSAPP_APP_SECRET="configured-secret",
        WHATSAPP_TOKEN="test-token",
        WHATSAPP_PHONE_ID="phone-id",
        WHATSAPP_META_TENANT_MAP={"phone-id": "EXAMPLE", "north-id": "NORTHSIDE"},
    )

    register("EXAMPLE")
    for tenant in ("EXAMPLE", "NORTHSIDE"):
        root.storage.write_json(tenant, channels.GRANTS_FILE, {"email": True, "phone": True})
        root.storage.write_json(
            tenant,
            channels.FILENAME,
            channels.validate(
                {key: {"enabled": True, "privacy_confirmed": True, "mode": "automatic"} for key in channels.CHANNELS}
            ),
        )

    with app.app_context():
        subscriptions.grant_complimentary_scale("EXAMPLE")
        with subscriptions.connection("NORTHSIDE") as db:
            db.execute("INSERT INTO billing_plan_state(tenant,selected_plan,active_plan) VALUES ('NORTHSIDE','scale','scale')")
            db.execute(
                "INSERT INTO billing_contracts(tenant,kind,ref,status,next_due) VALUES ('NORTHSIDE','platform','fixture','active',?)",
                (int(time.time() + 3600),),
            )
    for tenant in ("EXAMPLE", "NORTHSIDE"):
        root.invalidate_tenant(tenant)

    sent_wa: list[dict] = []
    call_counter = {"n": 1}
    email_counter = {"n": 1}

    def fake_wa_post(url, **kwargs):
        assert url.endswith("/messages")
        sent_wa.append(kwargs["json"])
        return SimpleNamespace(status_code=200, json=lambda: {"messages": [{"id": f"wa-out-{len(sent_wa)}"}]})

    monkeypatch.setattr(whatsapp.requests, "post", fake_wa_post)

    def web_conversation(tenant: str, turns: list[str]) -> list[dict]:
        token = None
        results: list[dict] = []
        headers = {"Origin": "https://northsideplumbing.example"} if tenant == "NORTHSIDE" else {}
        for message in turns:
            payload = {"tenant": tenant, "message": message}
            if token:
                payload["conversation_token"] = token
            response = client.post("/chat_api", json=payload, headers=headers)
            assert response.status_code == 200, (tenant, message, response.get_data(as_text=True))
            data = response.get_json()
            token = data.get("conversation_token")
            results.append(data)
        return results

    def wa_conversation(tenant: str, turns: list[str], *, sender: str = "447700910001") -> list[str]:
        recipient = "north-id" if tenant == "NORTHSIDE" else "phone-id"
        replies: list[str] = []
        for idx, message in enumerate(turns):
            payload = _cloud_payload(recipient)
            msg = payload["entry"][0]["changes"][0]["value"]["messages"][0]
            msg.update(id=f"wamid.qa.{tenant}.{sender}.{len(sent_wa)}.{idx}", text={"body": message})
            msg["from"] = sender
            before = len(sent_wa)
            response = cloud_post(client, payload)
            assert response.status_code == 200, (tenant, message, response.get_data(as_text=True))
            assert len(sent_wa) == before + 1 and sent_wa[-1]["to"] == sender
            body = sent_wa[-1]["text"]["body"]
            assert body.partition("\n\n")[0].endswith(" · AI-assisted reply")
            replies.append(body)
        return replies

    def _phone_post(path: str, call_sid: str, to_number: str, **values):
        data = {
            "AccountSid": TWILIO_ACCOUNT_SID,
            "CallSid": call_sid,
            "To": to_number,
            "From": "+447700900002",
            "Direction": "inbound",
            **values,
        }
        signature = RequestValidator(TWILIO_PHONE_TOKEN).compute_signature(ORIGIN + path, data)
        return client.post(path, data=data, headers={"X-Twilio-Signature": signature})

    def phone_conversation(tenant: str, turns: list[str]) -> list[str]:
        to_number = "+447700900011" if tenant == "NORTHSIDE" else "+447700900001"
        call_sid = f"CA{call_counter['n']:032x}"
        call_counter["n"] += 1
        response = _phone_post("/channels/phone/incoming", call_sid, to_number)
        assert response.status_code == 200
        spoken_turns: list[str] = []
        for utterance in turns:
            gather = ET.fromstring(response.data).find("Gather")
            assert gather is not None, f"Call ended early before utterance {utterance!r}: {response.text}"
            response = _phone_post(gather.attrib["action"], call_sid, to_number, SpeechResult=utterance, Confidence="0.95")
            assert response.status_code == 200
            redirect = ET.fromstring(response.data).findtext("Redirect")
            if redirect:
                with app.app_context():
                    while channel_worker.process_one(root, tenant):
                        pass
                response = _phone_post(redirect, call_sid, to_number)
                assert response.status_code == 200
            spoken = _phone_spoken_text(response.data)
            assert "https://" not in spoken and "http://" not in spoken, spoken
            spoken_turns.append(spoken)
        return spoken_turns

    def email_probe(tenant: str, *, subject: str, body: str) -> dict:
        to_addr = "help@northsideplumbing.example" if tenant == "NORTHSIDE" else "sales@vertex-seven.example"
        email_id = f"00000000-0000-4000-8000-{email_counter['n']:012d}"
        email_counter["n"] += 1
        outbound: list[dict] = []

        def fake_email_request(method, path, **kwargs):
            if method == "GET":
                return {
                    "id": email_id,
                    "from": "visitor@example.net",
                    "to": [to_addr],
                    "subject": subject,
                    "text": body,
                    "message_id": f"<{email_id}@example.net>",
                    "authentication": {"dmarc": "pass"},
                }
            outbound.append(kwargs["data"])
            return {"id": f"email-out-{email_counter['n']}"}

        monkeypatch.setattr(business_email, "_request", fake_email_request)
        raw = json.dumps(
            {
                "type": "email.received",
                "data": {"email_id": email_id, "from": "Visitor <visitor@example.net>", "to": [to_addr]},
            }
        ).encode()
        ts = str(int(time.time()))
        digest = hmac.new(
            base64.b64decode(EMAIL_WEBHOOK_SECRET[6:]),
            f"msg_{email_id}.{ts}.".encode() + raw,
            hashlib.sha256,
        ).digest()
        headers = {
            "svix-id": f"msg_{email_id}",
            "svix-timestamp": ts,
            "svix-signature": "v1," + base64.b64encode(digest).decode(),
        }
        intake_resp = client.post("/channels/email/webhook", data=raw, content_type="application/json", headers=headers)
        assert intake_resp.status_code == 200, intake_resp.get_data(as_text=True)
        op_id = intake_resp.get_json()["reference"]
        with app.app_context():
            while channel_worker.process_one(root, tenant):
                pass
            operation = operations.get(tenant, op_id)
        return {
            "state": operation["state"],
            "error_code": operation.get("error_code") or "",
            "reply": operation.get("reply") or "",
            "sent_text": outbound[-1]["text"] if outbound else "",
        }

    def plan_view_url() -> str:
        with app.app_context():
            destinations = platform_offer_knowledge.public_destinations("EXAMPLE", [])
        target = next(row for row in destinations if row["id"] == "platform_plans")
        assert target["url"] in APPROVED_PLAN_VIEW_URLS
        return target["url"]

    return SimpleNamespace(
        app=app,
        root=root,
        web_conversation=web_conversation,
        wa_conversation=wa_conversation,
        phone_conversation=phone_conversation,
        email_probe=email_probe,
        plan_view_url=plan_view_url,
    )


# ---------------------------------------------------------------------------
# 1. Direct link versus answer-only
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "expected_fact"),
    [
        ("What are your opening hours?", "Monday to Saturday from 8am to 6pm"),
        ("How long is a boiler service?", "45 minutes"),
    ],
)
def test_owner_answer_only_faq_parity_control(qa_env, question, expected_fact):
    """Control: verbatim owner-approved FAQ turns match across widget, WhatsApp, and phone without unsolicited links."""
    web_turn = qa_env.web_conversation("NORTHSIDE", [question])[0]
    wa_turn = qa_env.wa_conversation("NORTHSIDE", [question], sender="447700910101")[0]
    phone_turn = qa_env.phone_conversation("NORTHSIDE", [question])[0]

    assert expected_fact in web_turn["reply"]
    assert web_turn.get("actions", []) == []
    assert expected_fact in wa_turn and _extract_urls(wa_turn) == []
    assert expected_fact in phone_turn
    assert "saved for the team" not in phone_turn.lower()


@pytest.mark.parametrize(
    ("question", "expected_url", "expected_label"),
    [
        ("Where can I book?", "https://northsideplumbing.example/book", "Book a visit"),
        ("Send me a quote link", "https://northsideplumbing.example/quote", "Request a quote"),
    ],
)
def test_owner_direct_link_parity_across_widget_whatsapp_and_phone(qa_env, question, expected_url, expected_label):
    """Cross-channel parity: owner-approved destinations must resolve on WhatsApp, widget actions, and phone page naming."""
    wa_reply = qa_env.wa_conversation("NORTHSIDE", [question], sender="447700910111")[0]
    assert _extract_urls(wa_reply) == [expected_url]

    web_reply = qa_env.web_conversation("NORTHSIDE", [question])[0]
    assert any(action.get("url") == expected_url for action in web_reply.get("actions", [])), web_reply

    phone_reply = qa_env.phone_conversation("NORTHSIDE", [question])[0]
    assert expected_label.lower() in phone_reply.lower(), phone_reply
    assert "saved for the team" not in phone_reply.lower(), phone_reply


def test_platform_answer_only_pricing_parity_on_phone(qa_env):
    """Cross-channel parity: 'What are the subscription prices?' must answer on phone as well as widget and WhatsApp."""
    price_q = "What are the subscription prices?"
    web_price = qa_env.web_conversation("EXAMPLE", [price_q])[0]
    wa_price = qa_env.wa_conversation("EXAMPLE", [price_q], sender="447700910121")[0]
    phone_price = qa_env.phone_conversation("EXAMPLE", [price_q])[0]

    for plan in plan_catalog.public_plans():
        if not plan["purchasable"]:
            continue
        pounds = str(plan["monthly_pence"] // 100)
        assert plan["name"] in web_price["reply"] and f"£{pounds}" in web_price["reply"]
        assert plan["name"] in wa_price and f"£{pounds}" in wa_price
        assert plan["name"] in phone_price and pounds in phone_price, phone_price
    assert _extract_urls(wa_price) == []
    assert "saved for the team" not in phone_price.lower(), phone_price


def test_platform_direct_plan_link_never_routes_to_application_form(qa_env):
    """Cross-channel parity: asking for a link to see plans must emit plan details + plan-view URL, never /console/?apply=1."""
    plan_url = qa_env.plan_view_url()
    link_q = "Can you send me a link to see your plans?"
    web_link = qa_env.web_conversation("EXAMPLE", [link_q])[0]
    wa_link = qa_env.wa_conversation("EXAMPLE", [link_q], sender="447700910122")[0]

    assert APPLY_URL not in wa_link and "apply=1" not in wa_link.lower(), wa_link
    assert _extract_urls(wa_link) == [plan_url], wa_link
    assert all(plan["name"] in wa_link for plan in plan_catalog.public_plans() if plan["purchasable"]), wa_link
    assert not any("apply=1" in str(a.get("url") or "").lower() for a in web_link.get("actions", [])), web_link
    assert any(a.get("url") == plan_url for a in web_link.get("actions", [])), web_link


# ---------------------------------------------------------------------------
# 2. Follow-ups (multi-turn context retention)
# ---------------------------------------------------------------------------


def test_platform_followup_included_in_each_parity_control(qa_env):
    """Control: multi-turn plan-inclusion follow-up retains context across widget, WhatsApp, and phone."""
    turns = ["monthly subscriptions", "what is included in each"]
    web_turns = qa_env.web_conversation("EXAMPLE", turns)
    wa_turns = qa_env.wa_conversation("EXAMPLE", turns, sender="447700910201")
    phone_turns = qa_env.phone_conversation("EXAMPLE", turns)

    assert "Starter" in web_turns[0]["reply"] and "Business" in web_turns[0]["reply"]
    assert "Starter" in wa_turns[0] and _extract_urls(wa_turns[0]) == []
    assert "Starter" in phone_turns[0] and "99 pounds" in phone_turns[0]

    for reply in (web_turns[1]["reply"], wa_turns[1], phone_turns[1]):
        lower = reply.lower()
        assert "website chat" in lower and "whatsapp" in lower and "phone" in lower, reply
    assert _extract_urls(wa_turns[1]) == []


def test_platform_followup_what_about_business_parity(qa_env):
    """Cross-channel parity: 'what about Business?' after Starter inclusions must retain plan context on all 3 channels."""
    turns = ["What does Starter include?", "what about Business?"]
    web_turns = qa_env.web_conversation("EXAMPLE", turns)
    wa_turns = qa_env.wa_conversation("EXAMPLE", turns, sender="447700910211")
    phone_turns = qa_env.phone_conversation("EXAMPLE", turns)

    for label, reply in (("widget", web_turns[1]["reply"]), ("whatsapp", wa_turns[1]), ("phone", phone_turns[1])):
        lower = reply.lower()
        assert "business" in lower and "199" in lower, (label, reply)
        assert "whatsapp" in lower and "email" in lower, (label, reply)
        assert "butcher" not in lower and "saved for the team" not in lower, (label, reply)


def test_owner_service_price_and_followup_parity(qa_env):
    """Cross-channel parity: owner-approved service price and follow-up must work on phone as well as widget and WhatsApp."""
    turns = ["How much is an annual boiler service?", "What about Radiator Power Flush?"]
    web_turns = qa_env.web_conversation("NORTHSIDE", turns)
    wa_turns = qa_env.wa_conversation("NORTHSIDE", turns, sender="447700910221")
    phone_turns = qa_env.phone_conversation("NORTHSIDE", turns)

    assert "85" in web_turns[0]["reply"] and "320" in web_turns[1]["reply"]
    assert "85" in wa_turns[0] and "320" in wa_turns[1]
    assert "85" in phone_turns[0] and "saved for the team" not in phone_turns[0].lower(), phone_turns[0]
    assert "320" in phone_turns[1] and "saved for the team" not in phone_turns[1].lower(), phone_turns[1]


# ---------------------------------------------------------------------------
# 3. Corrections (latest user correction overrides earlier turn)
# ---------------------------------------------------------------------------


def test_platform_setup_then_monthly_correction_parity(qa_env):
    """Cross-channel parity: setup-fee question then 'No, monthly' correction must answer both turns on all 3 channels."""
    turns = ["How much is the setup fee?", "No, monthly"]
    web_turns = qa_env.web_conversation("EXAMPLE", turns)
    wa_turns = qa_env.wa_conversation("EXAMPLE", turns, sender="447700910301")
    phone_turns = qa_env.phone_conversation("EXAMPLE", turns)

    assert "£100" in web_turns[0]["reply"] and "£100" in wa_turns[0]
    assert "100" in phone_turns[0] and "saved for the team" not in phone_turns[0].lower(), phone_turns[0]

    for label, reply in (("widget", web_turns[1]["reply"]), ("whatsapp", wa_turns[1]), ("phone", phone_turns[1])):
        assert "Starter" in reply and "Business" in reply and "Scale" in reply, (label, reply)
        assert "100" not in reply, (label, reply)


def test_platform_named_plan_correction_parity(qa_env):
    """Cross-channel parity: correcting 'Starter' to 'Scale' must work across widget, WhatsApp, and phone."""
    turns = ["How much is Starter?", "Actually I meant Scale"]
    web_turns = qa_env.web_conversation("EXAMPLE", turns)
    wa_turns = qa_env.wa_conversation("EXAMPLE", turns, sender="447700910311")
    phone_turns = qa_env.phone_conversation("EXAMPLE", turns)

    assert "99" in web_turns[0]["reply"] and "349" in web_turns[1]["reply"] and "99" not in web_turns[1]["reply"]
    assert "99" in wa_turns[0] and "349" in wa_turns[1] and "99" not in wa_turns[1]
    assert "99" in phone_turns[0] and "saved for the team" not in phone_turns[0].lower(), phone_turns[0]
    assert "349" in phone_turns[1] and "99" not in phone_turns[1], phone_turns[1]


def test_owner_service_correction_parity(qa_env):
    """Cross-channel parity: correcting one owner-approved service to another must drop the old price on all 3 channels."""
    turns = ["How much is an annual boiler service?", "Actually I meant Radiator Power Flush"]
    web_turns = qa_env.web_conversation("NORTHSIDE", turns)
    wa_turns = qa_env.wa_conversation("NORTHSIDE", turns, sender="447700910321")
    phone_turns = qa_env.phone_conversation("NORTHSIDE", turns)

    assert "85" in web_turns[0]["reply"] and "320" in web_turns[1]["reply"] and "85" not in web_turns[1]["reply"]
    assert "85" in wa_turns[0] and "320" in wa_turns[1] and "85" not in wa_turns[1]
    assert "320" in phone_turns[1] and "85" not in phone_turns[1], phone_turns[1]


# ---------------------------------------------------------------------------
# 4. Missing facts (honest boundary, no fabrication or misrouted promotions)
# ---------------------------------------------------------------------------


def test_missing_fact_offer_verb_not_misclassified_as_promotions(qa_env):
    """Missing fact: asking whether a business 'offers' an unlisted service must not reply 'no current offers configured'."""
    question = "Do you service oil boilers or offer Sunday appointments?"
    web_reply = qa_env.web_conversation("NORTHSIDE", [question])[0]["reply"]
    wa_reply = qa_env.wa_conversation("NORTHSIDE", [question], sender="447700910401")[0]
    phone_reply = qa_env.phone_conversation("NORTHSIDE", [question])[0]

    # Phone asks for detail without fabricating Sunday/oil-boiler availability.
    assert "confirm availability" in phone_reply.lower() and "?" in phone_reply
    assert "saved for the team" not in phone_reply.lower()
    assert "oil" not in phone_reply.lower() and "sunday" not in phone_reply.lower()

    # Widget and WhatsApp must not treat the verb 'offer' as a discounts/promotions query.
    for label, reply in (("widget", web_reply), ("whatsapp", wa_reply)):
        lower = reply.lower()
        assert "no current offers configured" not in lower, (label, reply)
        assert "yes, we" not in lower, (label, reply)


def test_missing_fact_unlisted_service_does_not_pitch_unrelated_catalog(qa_env):
    """Missing fact: asking for an unlisted service must acknowledge absence instead of pitching unrelated items as a match."""
    question = "Do you service commercial heat pumps?"
    web_reply = qa_env.web_conversation("NORTHSIDE", [question])[0]["reply"]
    wa_reply = qa_env.wa_conversation("NORTHSIDE", [question], sender="447700910411")[0]
    phone_reply = qa_env.phone_conversation("NORTHSIDE", [question])[0]

    assert "confirm availability" in phone_reply.lower() and "?" in phone_reply
    assert "saved for the team" not in phone_reply.lower()
    for label, reply in (("widget", web_reply), ("whatsapp", wa_reply)):
        lower = reply.lower()
        assert "wider selection from across the store" not in lower, (label, reply)
        assert any(
            phrase in lower for phrase in ("don't have", "don’t have", "couldn't find", "couldn’t find", "not listed", "contact", "team")
        ), (label, reply)


# ---------------------------------------------------------------------------
# 5. Callback capture (confirmed capture, correction, and natural phrasing)
# ---------------------------------------------------------------------------


def test_explicit_callback_capture_with_correction_control(qa_env):
    """Control: explicit callback request captures details on widget, WhatsApp, and phone (with readback correction)."""
    # Widget offers structured callback action form.
    web_cb = qa_env.web_conversation("NORTHSIDE", ["Please call me back"])[0]
    assert any(action.get("type") == "callback" for action in web_cb.get("actions", [])), web_cb

    # WhatsApp captures handoff details and persists lead.
    wa_turns = qa_env.wa_conversation(
        "NORTHSIDE",
        ["Please call me back", "My name is Sameer, 07700900455"],
        sender="447700910501",
    )
    assert "phone number or email" in wa_turns[0].lower()
    assert "recorded those contact details" in wa_turns[1].lower()
    wa_leads = analytics_db.get_leads(tenant="NORTHSIDE", lead_id="wa:447700910501")
    assert len(wa_leads) == 1 and wa_leads[0]["name"] == "Sameer" and wa_leads[0]["phone"] == "+447700900455"

    # Phone runs confirmed readback with mid-flow name correction before saving lead.
    phone_turns = qa_env.phone_conversation(
        "NORTHSIDE",
        ["Please call me back", "my name is Samir", "no, my name is Sameer", "my number is 07700 900455", "yes"],
    )
    assert "say yes" in phone_turns[0].lower()
    assert "samir" in phone_turns[1].lower()
    assert "sameer" in phone_turns[2].lower()
    assert "4 5 5" in phone_turns[3]
    assert "callback request saved" in phone_turns[4].lower()

    cb_jobs = [job for job in operations.listing("NORTHSIDE") if job["payload"].get("confirmed_callback")]
    assert len(cb_jobs) == 1
    phone_leads = analytics_db.get_leads(tenant="NORTHSIDE", lead_id="phone:callback:" + cb_jobs[0]["id"])
    assert len(phone_leads) == 1 and phone_leads[0]["name"] == "Sameer" and phone_leads[0]["phone"] == "07700900455"


def test_natural_callback_request_parity_on_phone(qa_env):
    """Cross-channel parity: natural callback phrasing must trigger confirmed phone callback capture like widget and WhatsApp."""
    question = "Can someone call me back?"

    web_cb = qa_env.web_conversation("NORTHSIDE", [question])[0]
    assert any(action.get("type") == "callback" for action in web_cb.get("actions", [])), web_cb

    wa_cb = qa_env.wa_conversation(
        "NORTHSIDE",
        [question, "My name is Sameer, 07700900455"],
        sender="447700910511",
    )
    assert "recorded those contact details" in wa_cb[1].lower()

    phone_cb = qa_env.phone_conversation("NORTHSIDE", [question])[0]
    assert "say yes" in phone_cb.lower() or "what uk number" in phone_cb.lower(), phone_cb


def test_whatsapp_callback_reply_never_leaks_web_button_copy(qa_env):
    """WhatsApp delivery parity: callback/contact replies must not refer to a website 'button below'."""
    wa_plat = qa_env.wa_conversation("EXAMPLE", ["Can someone call me back?"], sender="447700910512")[0]
    assert "button below" not in wa_plat.lower(), wa_plat


# ---------------------------------------------------------------------------
# 6. Email parity probes
# ---------------------------------------------------------------------------


def test_email_parity_probe_verified_facts_control(qa_env):
    """Control: signed Resend intake auto-delivers verified owner FAQ (blank subject) and platform pricing with AI notice."""
    owner_email = qa_env.email_probe("NORTHSIDE", subject="", body="How long is a boiler service?")
    assert owner_email["state"] == "completed", owner_email
    assert "45 minutes" in owner_email["sent_text"] and EMAIL_NOTICE in owner_email["sent_text"]

    platform_email = qa_env.email_probe("EXAMPLE", subject="Pricing", body="What are the subscription prices?")
    assert platform_email["state"] == "completed", platform_email
    assert "Starter £79" in platform_email["sent_text"] and "Business £179" in platform_email["sent_text"]
    assert EMAIL_NOTICE in platform_email["sent_text"]


def test_email_parity_probe_plan_view_never_autosends_application_form(qa_env):
    """Email parity: asking to see plans by email must never automatically send /console/?apply=1."""
    plan_url = qa_env.plan_view_url()
    plan_email = qa_env.email_probe("EXAMPLE", subject="Plans", body="Can you send me a link to see your plans?")
    combined = plan_email["reply"] + "\n" + plan_email["sent_text"]
    assert APPLY_URL not in combined and "apply=1" not in combined.lower(), plan_email
    assert all(plan["name"] in combined for plan in plan_catalog.public_plans() if plan["purchasable"]), plan_email
    if plan_email["sent_text"]:
        assert plan_url in plan_email["sent_text"], plan_email


def test_email_parity_probe_subject_line_preserves_exact_owner_faq(qa_env):
    """Email parity: a normal subject line must not prevent an exact owner-approved FAQ from matching."""
    faq_email = qa_env.email_probe("NORTHSIDE", subject="Service duration", body="How long is a boiler service?")
    assert "45 minutes" in faq_email["reply"], faq_email
    assert "wider selection" not in faq_email["reply"].lower(), faq_email
    assert faq_email["state"] == "completed", faq_email


def test_public_identity_across_all_four_channels(qa_env):
    question = "Which company do you work for?"
    tenant = "NORTHSIDE"
    email = qa_env.email_probe(tenant, subject="", body=question)
    replies = [qa_env.web_conversation(tenant, [question])[0]["reply"],
               qa_env.wa_conversation(tenant, [question])[0],
               qa_env.phone_conversation(tenant, [question])[0],
               email["sent_text"]]
    for reply in replies:
        assert "Northside Plumbing" in reply and "AI" in reply, reply
    other = qa_env.web_conversation("EXAMPLE", [question])[0]["reply"]
    assert "Northside Plumbing" not in other
