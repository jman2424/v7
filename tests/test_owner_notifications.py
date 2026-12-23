"""Owner sales emails stay best-effort and never break the customer path."""
from service import owner_notifications, registration_mail
from service.analytics_db import upsert_lead_session
from service.crm_service import CRMService


def test_notify_is_silent_when_mail_is_not_configured(app, monkeypatch):
    monkeypatch.setattr(registration_mail, "configured", lambda: False)
    with app.app_context():
        owner_notifications.notify("EXAMPLE", "quote", "ref-1", "A quote request arrived.")


def test_notify_sends_once_to_the_business_owner(app, monkeypatch):
    sent = []
    monkeypatch.setattr(registration_mail, "configured", lambda: True)
    monkeypatch.setattr(
        registration_mail, "send_transactional",
        lambda email, subject, text, html, idempotency_key: sent.append((email, subject, idempotency_key)),
    )
    monkeypatch.setattr(
        "service.account_service.AccountService.list_accounts",
        lambda self, tenant: [{"email": "owner@example.test", "active": True, "roles": ["business_owner"]}],
    )
    with app.app_context():
        owner_notifications.notify("EXAMPLE", "callback", "ref-2", "A callback request arrived.")
        owner_notifications.notify("EXAMPLE", "callback", "ref-2", "A callback request arrived.")
    assert len(sent) == 1
    assert sent[0][0] == "owner@example.test"
    assert sent[0][1] == "New callback request"


def test_failed_owner_email_does_not_raise(app, monkeypatch):
    monkeypatch.setattr(registration_mail, "configured", lambda: True)
    monkeypatch.setattr(
        "service.account_service.AccountService.list_accounts",
        lambda self, tenant: [{"email": "owner@example.test", "active": True, "roles": ["business_owner"]}],
    )

    def boom(*_args, **_kwargs):
        raise RuntimeError("mail down")

    monkeypatch.setattr(registration_mail, "send_transactional", boom)
    with app.app_context():
        owner_notifications.notify("EXAMPLE", "human", "lead-1", "A customer asked for a person.")


def test_new_crm_lead_is_marked_created(app):
    crm = CRMService()
    first = crm.upsert_lead("EXAMPLE", name="Ada", phone="07000000000", channel="web", session_id="s1")
    second = crm.upsert_lead("EXAMPLE", name="Ada", phone="07000000000", channel="web", session_id="s1")
    assert first["created"] is True
    assert second["created"] is False
    upsert_lead_session(tenant="EXAMPLE", lead_id="web:s1", session_id="s1", name="Ada")
