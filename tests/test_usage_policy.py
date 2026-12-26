import pytest

from service import subscriptions
from service.channel_worker import _public_buyer_email
from service.phone_general_question import instant_turn
from service.usage_policy import describe, platform_policy, resolve
from tests.test_whatsapp_buyer_journey import buyer as _buyer

buyer = _buyer


def test_web_and_whatsapp(buyer, app):
    for ask in (buyer, lambda q: app.container.for_tenant("EXAMPLE").handler.handle(
            q, tenant="EXAMPLE", session_id="policy-test", channel="web")["reply"]):
        with app.app_context():
            assert "outgoing" in ask("Is there an email limit?").lower()
            answer = ask("I mean the ones I send from my account")
            assert "separate email-send cap" in answer and "prepaid" in answer
            assert "disabled pilot" in ask("Do you support Instagram?")


def test_fast_phone_and_public_email(monkeypatch):
    monkeypatch.setattr(subscriptions, "internal_business", lambda tenant: tenant == "EXAMPLE")
    text = "How many emails can I send per day?"
    reply, data = instant_turn("EXAMPLE", {"text": text}, {})
    assert "prepaid" in reply and data["phone_reply_verified"]
    job = {"tenant": "EXAMPLE", "payload": {"text": text}, "test_history": []}
    assert _public_buyer_email(None, job, text) == reply
    assert _public_buyer_email(None, dict(job, tenant="OTHER"), text) is None


@pytest.mark.parametrize("text", ["How many emails can I send and refund an invoice?",
                                  "Send emails now", "How many emails did I send?", "Do you support Instagram and orders?"])
def test_non_public(text):
    assert resolve(text, [], platform_policy()) is None


def test_clarification_and_provider_followup():
    policy = platform_policy()
    prior = ["Is there an email limit?"]
    assert "prepaid" in resolve("Are there any email restrictions?", prior, policy)
    assert "provider" in resolve("What about Gmail?", prior, policy)
    assert resolve("Can I send emails?", prior, policy) is None
    assert resolve("I mean the ones I send from my account", [], policy) is None


def test_independent_limits():
    rule = {"unit": "message"}
    assert "confirm" in describe(rule)
    assert "10 per day" in describe(dict(rule, cap="fixed", limit="10 per day"))
    assert "provider" in describe(rule, provider=True)
    assert "provider sets 12" in describe(dict(rule, cap="none", provider_limit="The provider sets 12."))
    assert resolve("How many emails can I send?", [], {}) is None
