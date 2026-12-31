"""Platform-admin test mail: one fixed message to the signed-in admin only."""
from __future__ import annotations

import secrets

from service.account_service import valid_account_email
from service.rate_limit import RateLimiter

LIMIT = 3
WINDOW_SECONDS = 3600
SUBJECT = 'V7 test email'
TEXT = (
    'This is a test message from V7.\n\n'
    'If you received it, transactional mail is working for this service.\n'
    'No action is required.'
)
HTML = (
    '<!doctype html><html lang="en"><body>'
    '<p>This is a test message from V7.</p>'
    '<p>If you received it, transactional mail is working for this service.</p>'
    '<p>No action is required.</p>'
    '</body></html>'
)

_limiter = RateLimiter(capacity=LIMIT, refill_per_sec=LIMIT / WINDOW_SECONDS)


def reset_limiter() -> None:
    """Clear in-process test-email buckets. Used by tests."""
    _limiter.clear()


def admin_email(user) -> str:
    """Return the signed-in admin's own address, or empty when none is usable."""
    email = user.get('email') if isinstance(user, dict) else None
    if not isinstance(email, str):
        return ''
    email = email.strip()
    if not email or not valid_account_email(email):
        return ''
    return email


def allow(user_id: str) -> bool:
    return _limiter.allow('platform-test-email:' + user_id)


def send(email: str) -> None:
    """Send the fixed test message. The caller must already have chosen the address."""
    from service import registration_mail
    registration_mail.send_transactional(
        email, SUBJECT, TEXT, HTML,
        idempotency_key='v7-test-email-' + secrets.token_urlsafe(16),
    )
