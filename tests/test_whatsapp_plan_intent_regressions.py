"""Synthetic WhatsApp and shared-knowledge regression tests for plan-view, apply-intent, and Business follow-up turns."""
from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
import re
import shutil
import time
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree

import pytest
from twilio.request_validator import RequestValidator

from connectors import whatsapp
from service import plan_catalog, platform_offer_knowledge, subscriptions
from tests.test_whatsapp_webhook import _cloud_payload, cloud_post

ORIGIN = "https://vertex-seven.com"
APPLY_URL = ORIGIN + "/console/?apply=1"
APPROVED_PLAN_VIEW_URLS = (ORIGIN + "/#pricing", ORIGIN + "/pricing")
_URL_RE = re.compile(r"https?://[^\s<>)\]]+")
_RETAIL_OR_RESTART_MARKERS = (
    "butcher",
    "poultry",
    "lamb",
    "chicken",
    "beef",
    "what are you looking for",
    "good options i found",
    "examplebutchers",
)


def _money_tokens(pence: int) -> tuple[str, ...]:
    amount = Decimal(pence) / 100
    plain = f"£{amount:.2f}"
    short = plain.removesuffix(".00")
    return (plain, short) if short != plain else (plain,)


def _extract_urls(text: str) -> list[str]:
    return [url.rstrip(".,;:!?") for url in _URL_RE.findall(text or "")]


def _assert_no_application_or_checkout_link(text: str, actions: list[dict] | None = None) -> None:
    lower = (text or "").lower()
    assert APPLY_URL.lower() not in lower, text
    assert "apply=1" not in lower, text
    assert "/console/subscription" not in lower, text
    for action in actions or []:
        url = str(action.get("url") or "").lower()
        assert "apply=1" not in url, actions
        assert "/console/subscription" not in url, actions


def _assert_no_retail_or_restart_leak(text: str) -> None:
    lower = (text or "").lower()
    for marker in _RETAIL_OR_RESTART_MARKERS:
        assert marker not in lower, f"Unexpected fallback/restart leak ({marker!r}) in: {text!r}"


def _assert_current_plans_described(text: str, *, require_differences: bool = False) -> None:
    lower = (text or "").lower()
    _assert_no_retail_or_restart_leak(text)
    for plan in plan_catalog.public_plans():
        if not plan["purchasable"]:
            continue
        assert plan["name"] in text, (plan["name"], text)
        assert any(token in text for token in _money_tokens(plan["monthly_pence"])), (plan["name"], text)
    if require_differences:
        assert "website chat" in lower, text
        assert "whatsapp" in lower, text
        assert "phone" in lower, text
        assert "staff" in lower and "location" in lower, text
    # Legacy unenforced message/conversation quotas must never be invented.
    for legacy in ("300 website", "500 whatsapp", "1000 website", "2000 whatsapp", "3000 website", "5000 whatsapp"):
        assert legacy not in lower, text


def _assert_business_details(text: str, *, include_features: bool = True) -> None:
    business = plan_catalog.get_plan("business")
    lower = (text or "").lower()
    _assert_no_retail_or_restart_leak(text)
    assert "Business" in text, text
    assert any(token in text for token in _money_tokens(business["monthly_pence"])), text
    assert "month" in lower, text
    if include_features:
        assert "website chat" in lower, text
        assert "email" in lower, text
        assert "whatsapp" in lower, text
        assert str(business["locations"]) in text and str(business["staff_accounts"]) in text, text
    for invented in ("2000 whatsapp", "1000 website", "£49", "unlimited whatsapp"):
        assert invented not in lower, text


@pytest.fixture
def platform_env(app, client, monkeypatch):
    """Isolated platform marketing environment with mocked WhatsApp sends and no paid APIs."""
    from service.tenant_access import register

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "configured-token")
    monkeypatch.setenv("TWILIO_WHATSAPP_NUMBER", "whatsapp:+447700900999")
    root = app.container
    tenant = "EXAMPLE"
    root.settings = replace(
        root.settings,
        BASE_URL=ORIGIN,
        PLATFORM_MARKETING_TENANT=tenant,
        WHATSAPP_APP_SECRET="configured-secret",
        WHATSAPP_TOKEN="test-token",
        WHATSAPP_PHONE_ID="phone-id",
    )
    register(tenant)
    with app.app_context():
        subscriptions.grant_complimentary_scale(tenant)
        assert subscriptions.internal_business(tenant)
    root.invalidate_tenant(tenant)

    sent: list[dict] = []

    def fake_meta_post(url, **kwargs):
        assert url.endswith("/messages")
        sent.append(kwargs["json"])
        return SimpleNamespace(status_code=200, json=lambda: {"messages": [{"id": f"out-{len(sent)}"}]})

    monkeypatch.setattr(whatsapp.requests, "post", fake_meta_post)

    def wa_turn(text: str, *, sender: str = "447700900123", recipient: str = "phone-id", mid: str | None = None) -> str:
        payload = _cloud_payload(recipient)
        msg = payload["entry"][0]["changes"][0]["value"]["messages"][0]
        msg.update(id=mid or f"wamid.plan-reg-{len(sent)}", text={"body": text})
        msg["from"] = sender
        before = len(sent)
        response = cloud_post(client, payload)
        assert response.status_code == 200
        assert len(sent) == before + 1 and sent[-1]["to"] == sender
        body = sent[-1]["text"]["body"]
        assert body.strip()
        assert body.partition("\n\n")[0].endswith(" · AI-assisted reply")
        return body

    def twilio_turn(text: str, *, sender: str = "447700900199", sid: str | None = None) -> str:
        form = {
            "Body": text,
            "From": f"whatsapp:+{sender}",
            "To": "whatsapp:+447700900999",
            "MessageSid": sid or f"SMplanreg{len(sent) + 1}",
        }
        signature = RequestValidator("configured-token").compute_signature(ORIGIN + "/whatsapp/webhook", form)
        response = client.post("/whatsapp/webhook", data=form, headers={"X-Twilio-Signature": signature})
        assert response.status_code == 200
        message = ElementTree.fromstring(response.data).find("Message")
        assert message is not None and message.text
        assert message.text.partition("\n\n")[0].endswith(" · AI-assisted reply")
        return message.text

    def web_turn(text: str, *, token: str | None = None, tenant_key: str = tenant) -> dict:
        payload = {"tenant": tenant_key, "message": text}
        if token:
            payload["conversation_token"] = token
        response = client.post("/chat_api", json=payload)
        assert response.status_code == 200, response.get_data(as_text=True)
        return response.get_json()

    def plan_view_url() -> str:
        with app.app_context():
            destinations = platform_offer_knowledge.public_destinations(tenant, [])
        plans_dest = next(row for row in destinations if row["id"] == "platform_plans")
        assert plans_dest["url"] in APPROVED_PLAN_VIEW_URLS
        assert plans_dest["url"] != APPLY_URL
        return plans_dest["url"]

    return SimpleNamespace(
        app=app,
        client=client,
        tenant=tenant,
        sent=sent,
        wa_turn=wa_turn,
        twilio_turn=twilio_turn,
        web_turn=web_turn,
        plan_view_url=plan_view_url,
    )


# ---------------------------------------------------------------------------
# 1. Verified repository/public route destination distinctions (passing control)
# ---------------------------------------------------------------------------


def test_approved_public_routes_distinguish_plan_view_from_application_and_checkout(platform_env):
    """Repository routes and public destinations must keep plan viewing separate from applying/checkout."""
    registered_rules = {rule.rule for rule in platform_env.app.url_map.iter_rules()}
    assert {"/", "/pricing", "/ai-usage-pricing", "/contact", "/console/"} <= registered_rules

    home = platform_env.client.get("/")
    pricing = platform_env.client.get("/pricing")
    assert home.status_code == 200 and 'id="pricing"' in home.text
    assert pricing.status_code == 200

    for plan in plan_catalog.public_plans():
        price_str = f"£{plan['monthly_pence'] // 100}"
        assert plan["name"] in home.text and price_str in home.text
        assert plan["name"] in pricing.text and price_str in pricing.text

    with platform_env.app.app_context():
        destinations = {row["id"]: row for row in platform_offer_knowledge.public_destinations("EXAMPLE", [])}

    assert destinations["platform_plans"]["url"] in APPROVED_PLAN_VIEW_URLS
    assert destinations["platform_apply"]["url"] == APPLY_URL
    assert destinations["platform_subscription"]["url"] == ORIGIN + "/console/subscription"
    assert destinations["platform_plan_business"]["url"] == ORIGIN + "/console/subscription?plan=business"
    assert len({
        destinations["platform_plans"]["url"],
        destinations["platform_apply"]["url"],
        destinations["platform_subscription"]["url"],
        destinations["platform_plan_business"]["url"],
    }) == 4


# ---------------------------------------------------------------------------
# 2. Symptom 1: Asks to see/compare plans or for differences/prices
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "question",
    [
        "Send me the link to compare plans",
        "Can I get a link to compare your plans?",
    ],
)
def test_plan_compare_link_control_renders_plan_view_url_on_whatsapp_and_web(platform_env, question):
    """Control: explicit compare-plans link requests already return current details and the plan-view URL."""
    plan_url = platform_env.plan_view_url()

    wa_reply = platform_env.wa_turn(question, sender="447700910001")
    _assert_current_plans_described(wa_reply, require_differences=True)
    assert _extract_urls(wa_reply) == [plan_url]
    _assert_no_application_or_checkout_link(wa_reply)
    assert "button below" not in wa_reply.lower()

    web_reply = platform_env.web_turn(question)
    _assert_current_plans_described(web_reply["reply"], require_differences=True)
    assert any(a.get("url") == plan_url for a in web_reply.get("actions", []))
    _assert_no_application_or_checkout_link(web_reply["reply"], web_reply.get("actions"))


def test_twilio_whatsapp_rendering_control_separates_compare_and_apply_urls(platform_env):
    """Control: Twilio TwiML rendering also separates verified plan-view vs apply destinations."""
    plan_url = platform_env.plan_view_url()

    compare_reply = platform_env.twilio_turn("Send me the link to compare plans", sid="SMcompare1")
    _assert_current_plans_described(compare_reply, require_differences=True)
    assert _extract_urls(compare_reply) == [plan_url]
    _assert_no_application_or_checkout_link(compare_reply)

    apply_reply = platform_env.twilio_turn("I want to apply for Business", sid="SMapply1")
    assert _extract_urls(apply_reply) == [APPLY_URL]
    assert "approv" in apply_reply.lower()


@pytest.mark.parametrize(
    "question",
    [
        "Can you send me a link to see your plans?",
        "What's the link for your plans?",
        "Link to see plans",
    ],
)
def test_plan_view_link_requests_never_route_to_application_form(platform_env, question):
    """Regression: asking for a link to see plans must return current plan details and plan-view URL, never /console/?apply=1."""
    plan_url = platform_env.plan_view_url()

    wa_reply = platform_env.wa_turn(question, sender="447700910011")
    _assert_no_application_or_checkout_link(wa_reply)
    _assert_current_plans_described(wa_reply)
    assert _extract_urls(wa_reply) == [plan_url]

    web_reply = platform_env.web_turn(question)
    _assert_no_application_or_checkout_link(web_reply["reply"], web_reply.get("actions"))
    _assert_current_plans_described(web_reply["reply"])
    assert any(a.get("url") == plan_url for a in web_reply.get("actions", []))


@pytest.mark.parametrize(
    "question",
    [
        "Where can I see your plans?",
        "Send me the link to view plans",
    ],
)
def test_where_to_see_or_view_plans_answers_with_plan_details_and_plan_view_url(platform_env, question):
    """Regression: asking where to see/view plans must answer with approved plan details and verified plan-view URL."""
    plan_url = platform_env.plan_view_url()

    wa_reply = platform_env.wa_turn(question, sender="447700910021")
    _assert_no_application_or_checkout_link(wa_reply)
    _assert_current_plans_described(wa_reply)
    assert _extract_urls(wa_reply) == [plan_url]

    web_reply = platform_env.web_turn(question)
    _assert_no_application_or_checkout_link(web_reply["reply"], web_reply.get("actions"))
    _assert_current_plans_described(web_reply["reply"])
    assert any(a.get("url") == plan_url for a in web_reply.get("actions", []))


@pytest.mark.parametrize(
    "question",
    [
        "Compare your plans",
        "Where can I compare plans?",
        "Where can I see the plan differences and prices?",
        "What are the differences between your plans and prices?",
    ],
)
def test_compare_and_differences_requests_include_current_details_and_plan_view_url(platform_env, monkeypatch, question):
    """Regression: compare/differences/prices turns must render live catalog details and the verified plan-view URL."""
    monkeypatch.setitem(plan_catalog.PLANS["business"], "monthly_pence", 21500)
    plan_url = platform_env.plan_view_url()

    wa_reply = platform_env.wa_turn(question, sender="447700910031")
    _assert_no_application_or_checkout_link(wa_reply)
    _assert_current_plans_described(wa_reply, require_differences=True)
    assert _extract_urls(wa_reply) == [plan_url]

    web_reply = platform_env.web_turn(question)
    _assert_no_application_or_checkout_link(web_reply["reply"], web_reply.get("actions"))
    _assert_current_plans_described(web_reply["reply"], require_differences=True)
    assert any(a.get("url") == plan_url for a in web_reply.get("actions", []))


# ---------------------------------------------------------------------------
# 3. Symptom 2: Explicit application intent & paid/checkout-intent cases
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "question",
    [
        "I want to apply for Business",
        "Can I apply for Starter?",
        "Can I apply for Scale?",
        "How do I apply for Business?",
        "Where do I apply for Business?",
    ],
)
def test_explicit_apply_for_eligible_named_plan_preserves_application_action_control(platform_env, question):
    """Control: explicit apply requests for eligible named plans keep the verified application action."""
    wa_reply = platform_env.wa_turn(question, sender="447700920001")
    assert _extract_urls(wa_reply) == [APPLY_URL]
    assert "approv" in wa_reply.lower()
    _assert_no_retail_or_restart_leak(wa_reply)

    web_reply = platform_env.web_turn(question)
    assert [a["url"] for a in web_reply.get("actions", [])] == [APPLY_URL]
    assert "approv" in web_reply["reply"].lower()


@pytest.mark.parametrize(
    "question",
    [
        "I'd like to apply for Business",
        "I'd like to apply for the Business plan",
    ],
)
def test_contraction_apply_for_eligible_named_plan_preserves_application_action(platform_env, question):
    """Regression: natural contraction 'I'd like to apply for Business' must preserve the verified application action."""
    wa_reply = platform_env.wa_turn(question, sender="447700920011")
    _assert_no_retail_or_restart_leak(wa_reply)
    assert _extract_urls(wa_reply) == [APPLY_URL]
    assert "approv" in wa_reply.lower()

    web_reply = platform_env.web_turn(question)
    _assert_no_retail_or_restart_leak(web_reply["reply"])
    assert [a["url"] for a in web_reply.get("actions", [])] == [APPLY_URL]
    assert "approv" in web_reply["reply"].lower()


def test_paid_and_approved_checkout_intent_cases_preserved_control(platform_env):
    """Control: unapproved buy/pay turns direct to apply-first, while approved customers retain plan checkout."""
    for question in ("Can I pay for Business today?", "I want to buy Business"):
        wa_reply = platform_env.wa_turn(question, sender="447700920021")
        assert _extract_urls(wa_reply) == [APPLY_URL]
        assert "approv" in wa_reply.lower()
        assert "/console/subscription" not in wa_reply.lower()

        web_reply = platform_env.web_turn(question)
        assert [a["url"] for a in web_reply.get("actions", [])] == [APPLY_URL]
        assert "approv" in web_reply["reply"].lower()

    approved_q = "My business is already approved. How do I subscribe to Business?"
    expected_checkout = ORIGIN + "/console/subscription?plan=business"

    wa_approved = platform_env.wa_turn(approved_q, sender="447700920022")
    assert _extract_urls(wa_approved) == [expected_checkout]
    assert "Business" in wa_approved and "Subscription" in wa_approved

    web_approved = platform_env.web_turn(approved_q)
    assert [a["url"] for a in web_approved.get("actions", [])] == [expected_checkout]
    assert "Business" in web_approved["reply"]


# ---------------------------------------------------------------------------
# 4. Symptom 3: Follow-up "what about Business?" retains context
# ---------------------------------------------------------------------------


def test_followup_what_about_business_after_plan_inclusions_retains_context(platform_env, monkeypatch):
    """Regression: 'what about Business?' after Starter inclusions must retain plan context and live Business details."""
    monkeypatch.setitem(plan_catalog.PLANS["business"], "monthly_pence", 21500)

    sender = "447700930001"
    wa_first = platform_env.wa_turn("What does Starter include?", sender=sender)
    assert "Starter" in wa_first and "£99" in wa_first

    wa_followup = platform_env.wa_turn("what about Business?", sender=sender)
    _assert_business_details(wa_followup, include_features=True)
    _assert_no_application_or_checkout_link(wa_followup)

    web_first = platform_env.web_turn("What does Starter include?")
    web_followup = platform_env.web_turn("what about Business?", token=web_first["conversation_token"])
    _assert_business_details(web_followup["reply"], include_features=True)
    _assert_no_application_or_checkout_link(web_followup["reply"], web_followup.get("actions"))


@pytest.mark.parametrize("followup_prompt", ["what about Business?", "and Business?"])
def test_followup_what_about_business_after_plan_price_retains_context(platform_env, followup_prompt):
    """Regression: follow-up asking about Business after Starter price must retain pricing context without restarting."""
    sender = "447700930011"
    wa_first = platform_env.wa_turn("How much is Starter?", sender=sender)
    assert "Starter" in wa_first and "£99" in wa_first

    wa_followup = platform_env.wa_turn(followup_prompt, sender=sender)
    _assert_business_details(wa_followup, include_features=False)
    assert "£99" not in wa_followup
    _assert_no_application_or_checkout_link(wa_followup)

    web_first = platform_env.web_turn("How much is Starter?")
    web_followup = platform_env.web_turn(followup_prompt, token=web_first["conversation_token"])
    _assert_business_details(web_followup["reply"], include_features=False)
    assert "£99" not in web_followup["reply"]
    _assert_no_application_or_checkout_link(web_followup["reply"], web_followup.get("actions"))


def test_followup_what_about_business_with_empty_store_about_does_not_restart_or_leak_directory(platform_env):
    """Regression: even with empty store_info.about, 'what about Business?' must not fall into store directory info."""
    storage = platform_env.app.container.storage
    profile = storage.read_json("EXAMPLE", "store_info.json")
    profile["about"] = ""
    storage.write_json("EXAMPLE", "store_info.json", profile)
    platform_env.app.container.invalidate_tenant("EXAMPLE")

    sender = "447700930021"
    platform_env.wa_turn("What are the differences between the plans?", sender=sender)
    wa_followup = platform_env.wa_turn("what about Business?", sender=sender)
    _assert_business_details(wa_followup, include_features=True)
    assert "+44 20 7946" not in wa_followup
    _assert_no_application_or_checkout_link(wa_followup)

    web_first = platform_env.web_turn("What are the differences between the plans?")
    web_followup = platform_env.web_turn("what about Business?", token=web_first["conversation_token"])
    _assert_business_details(web_followup["reply"], include_features=True)
    assert "+44 20 7946" not in web_followup["reply"]
    _assert_no_application_or_checkout_link(web_followup["reply"], web_followup.get("actions"))


def test_full_synthetic_journey_see_plans_then_business_followup_then_apply(platform_env):
    """Regression: end-to-end 3-turn synthetic conversation transitions cleanly from plan view -> Business -> apply."""
    plan_url = platform_env.plan_view_url()

    # WhatsApp 3-turn conversation
    sender = "447700930031"
    turn1 = platform_env.wa_turn("Can you send me a link to see your plans?", sender=sender)
    _assert_no_application_or_checkout_link(turn1)
    _assert_current_plans_described(turn1)
    assert _extract_urls(turn1) == [plan_url]

    turn2 = platform_env.wa_turn("what about Business?", sender=sender)
    _assert_business_details(turn2, include_features=True)
    _assert_no_application_or_checkout_link(turn2)

    turn3 = platform_env.wa_turn("I want to apply for Business", sender=sender)
    assert _extract_urls(turn3) == [APPLY_URL]
    assert "approv" in turn3.lower()

    # Web 3-turn conversation over shared knowledge
    w1 = platform_env.web_turn("Can you send me a link to see your plans?")
    _assert_no_application_or_checkout_link(w1["reply"], w1.get("actions"))
    _assert_current_plans_described(w1["reply"])
    assert any(a.get("url") == plan_url for a in w1.get("actions", []))

    w2 = platform_env.web_turn("what about Business?", token=w1["conversation_token"])
    _assert_business_details(w2["reply"], include_features=True)
    _assert_no_application_or_checkout_link(w2["reply"], w2.get("actions"))

    w3 = platform_env.web_turn("I want to apply for Business", token=w2["conversation_token"])
    assert [a["url"] for a in w3.get("actions", [])] == [APPLY_URL]
    assert "approv" in w3["reply"].lower()


# ---------------------------------------------------------------------------
# 5. Shared knowledge guardrails & no inappropriate links
# ---------------------------------------------------------------------------


def test_shared_enforce_platform_reply_guards_plan_view_and_business_followup(platform_env):
    """Regression: shared enforce_platform_reply must prevent wrong apply links and hallucinated Business details."""
    plan_url = platform_env.plan_view_url()
    with platform_env.app.app_context():
        destinations = platform_offer_knowledge.public_destinations("EXAMPLE", [])
        wrong_apply = [{"type": "navigate", "label": "Apply for V7", "url": APPLY_URL}]

        view_reply, view_actions = platform_offer_knowledge.enforce_platform_reply(
            "EXAMPLE",
            "Can you send me a link to see your plans?",
            "Apply here to get started.",
            wrong_apply,
            [],
            destinations,
        )
        _assert_no_application_or_checkout_link(view_reply, view_actions)
        _assert_current_plans_described(view_reply)
        assert any(a.get("url") == plan_url for a in view_actions)

        followup_reply, followup_actions = platform_offer_knowledge.enforce_platform_reply(
            "EXAMPLE",
            "what about Business?",
            "Business costs £49/month with unlimited WhatsApp.",
            wrong_apply,
            [{"role": "user", "content": "What does Starter include?"}],
            destinations,
        )
        _assert_no_application_or_checkout_link(followup_reply, followup_actions)
        _assert_business_details(followup_reply, include_features=True)


def test_no_inappropriate_links_for_ineligible_plan_disabled_destinations_or_other_tenants_control(
    platform_env, monkeypatch
):
    """Control: ineligible plans, disabled targets, unapproved URLs, and other tenants never emit inappropriate links."""
    plan_url = platform_env.plan_view_url()

    # 1) Unapproved URL and web-button phrasing stripped by WhatsApp finalization.
    handler = platform_env.app.container.for_tenant("EXAMPLE").handler.h_v7
    with platform_env.app.app_context():
        sanitized = handler.finalize_navigation(
            {
                "reply": "Open https://unapproved.example/apply or click the button below.",
                "actions": [{"type": "navigate", "label": "Fake", "url": "https://unapproved.example/apply"}],
            },
            "whatsapp",
        )
        assert "unapproved.example" not in sanitized["reply"]
        assert "https://" not in sanitized["reply"]

    # 2) Ineligible named plan (Scale closed) must never emit an application or checkout link.
    monkeypatch.setitem(plan_catalog.PLANS["scale"], "purchasable", False)
    for question in ("I want to apply for Scale", "Can I apply for Scale?"):
        reply = platform_env.wa_turn(question, sender="447700940001")
        assert "not open" in reply.lower()
        assert _extract_urls(reply) == []

    # 3) Disabled plan-view destination must never leak /#pricing, /pricing, or fall back to /console/?apply=1.
    platform_env.app.container.storage.write_json(
        "EXAMPLE",
        "website_destinations.json",
        [
            {
                "id": "platform_plans",
                "label": "Compare subscription plans",
                "url": plan_url,
                "purpose": "Compare plans",
                "enabled": False,
            }
        ],
    )
    platform_env.app.container.invalidate_tenant("EXAMPLE")
    disabled_plans_reply = platform_env.wa_turn("Send me the link to compare plans", sender="447700940002")
    assert _extract_urls(disabled_plans_reply) == []
    _assert_no_application_or_checkout_link(disabled_plans_reply)

    # 4) Disabled application destination and closed intake must never emit APPLY_URL.
    platform_env.app.container.storage.write_json(
        "EXAMPLE",
        "website_destinations.json",
        [
            {
                "id": "platform_apply",
                "label": "Apply for V7",
                "url": APPLY_URL,
                "purpose": "Apply for V7",
                "enabled": False,
            }
        ],
    )
    platform_env.app.container.invalidate_tenant("EXAMPLE")
    disabled_apply_reply = platform_env.wa_turn("I want to apply for Business", sender="447700940003")
    assert _extract_urls(disabled_apply_reply) == []

    monkeypatch.setattr("service.business_applications.settings", lambda **kwargs: {"intake_enabled": False})
    closed_apply_reply = platform_env.wa_turn("Can I apply for Starter?", sender="447700940004")
    assert "closed" in closed_apply_reply.lower()
    assert _extract_urls(closed_apply_reply) == []

    # 5) Non-platform tenant isolation: never leaks Vertex Seven plan or apply links.
    root = platform_env.app.container
    base = Path(root.storage.business_root)
    shutil.copytree(base / "EXAMPLE", base / "STUDIO")
    root.storage.write_json("STUDIO", "website_destinations.json", [])
    root.settings = replace(
        root.settings,
        WHATSAPP_META_TENANT_MAP={"phone-id": "EXAMPLE", "studio-inbox": "STUDIO"},
    )
    with subscriptions.connection("STUDIO") as db:
        db.execute("INSERT INTO billing_plan_state(tenant,selected_plan,active_plan) VALUES ('STUDIO','business','business')")
        db.execute(
            "INSERT INTO billing_contracts(tenant,kind,ref,status,next_due) VALUES ('STUDIO','platform','fixture','active',?)",
            (int(time.time() + 3600),),
        )
    root.invalidate_tenant("STUDIO")

    for question in ("Can you send me a link to see your plans?", "I want to apply for Business"):
        studio_reply = platform_env.wa_turn(question, sender="447700940005", recipient="studio-inbox")
        assert ORIGIN not in studio_reply
        _assert_no_application_or_checkout_link(studio_reply)
