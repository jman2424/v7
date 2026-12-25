"""Best-effort owner emails for sales events. Failures never raise to callers."""
from __future__ import annotations

import hashlib
import logging
from html import escape
from urllib.parse import urlencode

_LOG = logging.getLogger(__name__)
_FILENAME = "owner_notifications.json"
_MAX_SENT = 500
_SUBJECTS = {
    "new_lead": "New customer lead",
    "quote": "New quote request",
    "callback": "New callback request",
    "consultation": "New consultation request",
    "human": "A customer asked for a person",
    "billing_pause": "AI replies are paused",
    "low_credit": "AI credit is running low",
}


def notify(tenant: str, kind: str, reference: str, summary: str) -> None:
    """Email active owners about one sales or billing event. Never raise."""
    try:
        _notify(tenant, kind, reference, summary)
    except Exception as exc:
        _LOG.warning("Owner notification failed kind=%s error_type=%s", kind, type(exc).__name__)


def _notify(tenant: str, kind: str, reference: str, summary: str) -> None:
    if kind not in _SUBJECTS or not tenant or not reference:
        return
    from flask import current_app, has_app_context
    from service.account_service import AccountService
    from service import registration_mail
    from retrieval.storage import Storage

    if not has_app_context() or not registration_mail.configured():
        return
    storage = getattr(current_app, "container").storage
    event_key = kind + ":" + reference
    if not _claim(storage, tenant, event_key):
        return
    recipients = sorted({
        account["email"] for account in AccountService(storage).list_accounts(tenant)
        if account.get("active") and "business_owner" in (account.get("roles") or [])
        and isinstance(account.get("email"), str)
    })
    if not recipients:
        from service.payment_recovery import owner_email
        email = owner_email(tenant)
        recipients = [email] if email else []
    if not recipients:
        return
    subject = _SUBJECTS[kind]
    path = "/console/pipeline" if kind in {"new_lead", "quote", "callback", "consultation"} else "/console/conversations" if kind == "human" else "/console/budget"
    url = getattr(current_app, "container").settings.BASE_URL.rstrip("/") + path + "?" + urlencode({"tenant": tenant})
    text = (
        f"{summary}\n\nOpen your workspace: {url}\n\n"
        "Vertex Seven\nSign in securely; we will never ask for card details by email."
    )
    html = (
        "<!doctype html><html lang=\"en\"><body style=\"font-family:Arial,sans-serif;color:#18392f\">"
        "<main style=\"max-width:560px;margin:24px auto\"><p><strong>Vertex Seven</strong></p>"
        f"<h1 style=\"font-size:22px\">{escape(subject)}</h1>"
        f"<p style=\"line-height:1.6\">{escape(summary)}</p>"
        f"<p><a href=\"{escape(url, quote=True)}\">Open your workspace</a></p>"
        "<p>Sign in securely; we will never ask for card details by email.</p>"
        "</main></body></html>"
    )
    for email in recipients:
        key = hashlib.sha256(f"{tenant}:{event_key}:{email}".encode()).hexdigest()
        registration_mail.send_transactional(
            email, subject, text, html, idempotency_key="v7-owner-" + key
        )


def _claim(storage, tenant: str, event_key: str) -> bool:
    try:
        current = storage.read_json(tenant, _FILENAME)
    except FileNotFoundError:
        current = {}
    sent = current.get("sent") if isinstance(current, dict) else None
    if not isinstance(sent, list):
        sent = []
    if event_key in sent:
        return False
    sent = [item for item in sent if isinstance(item, str)][-(_MAX_SENT - 1):] + [event_key]
    storage.write_json(tenant, _FILENAME, {"sent": sent}, snapshot=False)
    return True
