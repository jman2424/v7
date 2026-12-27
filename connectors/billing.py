"""Stripe requests and signed webhook verification."""

from __future__ import annotations
import hmac
import hashlib
import json
import os
import time
import math
from dataclasses import dataclass
from typing import Any, Dict, Optional
import urllib.parse
import urllib.request
import urllib.error
import re


class StripePaymentError(ValueError):
    """Safe 402 reference for canonical reconciliation; never retains the body."""
    def __init__(self, payment_intent_id=None):
        super().__init__('stripe_payment_confirmation_failed')
        self.payment_intent_id = payment_intent_id


JsonDict = Dict[str, Any]


@dataclass
class BillingClient:
    provider: str
    api_key: str
    webhook_secret: Optional[str] = None

    @classmethod
    def from_env(cls) -> "BillingClient":
        provider = (os.getenv("BILLING_PROVIDER") or "stripe").strip().lower()
        if provider != "stripe":
            # Unsupported configurations must never inherit Stripe credentials.
            return cls(provider=provider, api_key="")
        return cls(
            provider="stripe",
            api_key=os.getenv("STRIPE_API_KEY", ""),
            webhook_secret=os.getenv("STRIPE_WEBHOOK_SECRET"),
        )

    def verify_webhook(self, headers: Dict[str, str], body: bytes) -> bool:
        """
        Provider-specific signature verification.
        """
        if self.provider == "stripe":
            sig = headers.get("Stripe-Signature") or ""
            return self._verify_stripe(sig, body)
        return False

    def stripe_request(self, method: str, path: str, data: Optional[JsonDict] = None, *, idempotency_key: str = "") -> JsonDict:
        """Direct Stripe API calls with bounded waits and explicit API shape."""
        if self.provider != 'stripe' or not self.api_key or not path.startswith('/v1/'):
            raise ValueError('stripe_not_configured')
        # Credentials are sent only to Stripe, never to a caller-controlled origin.
        headers = {'Authorization': 'Bearer '+self.api_key, 'Stripe-Version': '2025-06-30.basil',
                   'Content-Type':'application/x-www-form-urlencoded'}
        if idempotency_key:
            headers['Idempotency-Key'] = idempotency_key
        encoded = urllib.parse.urlencode(data or {}).encode() if method == 'POST' else None
        if method == 'GET' and data:
            path += ('&' if '?' in path else '?') + urllib.parse.urlencode(data)
        req = urllib.request.Request('https://api.stripe.com'+path, data=encoded, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=15) as response:
                result = json.loads(response.read(2_000_000))
        except urllib.error.HTTPError as exc:
            if exc.code == 402 and method == 'POST' and path == '/v1/payment_intents':
                identifier = None
                try:
                    payload = json.loads(exc.read(65536))
                    intent = payload.get('error',{}).get('payment_intent',{})
                    candidate = intent.get('id') if isinstance(intent,dict) else intent
                    if isinstance(candidate,str) and re.fullmatch(r'pi_[A-Za-z0-9_]{1,200}',candidate):
                        identifier = candidate
                except (ValueError,AttributeError,TypeError):
                    pass
                raise StripePaymentError(identifier) from None
            raise ValueError('stripe_request_failed') from None
        except (OSError, ValueError) as exc:
            raise ValueError('stripe_request_failed') from exc
        if not isinstance(result, dict):
            raise ValueError('stripe_response_invalid')
        return result

    def _verify_stripe(self, signature_header: str, body: bytes) -> bool:
        """
        Stripe signature: t=timestamp, v1=HMAC_SHA256(secret, "{t}.{payload}")
        Fail closed without a secret, and accept any valid v1 during key rotation.
        """
        secret = self.webhook_secret
        if not secret:
            return False
        try:
            parts = [item.strip().split("=", 1) for item in signature_header.split(",")]
            ts = next((value for key, value in parts if key == 't'), '')
            signatures = [value for key, value in parts if key == 'v1']
            if not ts or not signatures:
                return False
            signed = f"{ts}.{body.decode('utf-8')}".encode("utf-8")
            digest = hmac.new(secret.encode("utf-8"), signed, hashlib.sha256).hexdigest()
            # optional: reject stale timestamps (e.g., >5 minutes)
            if not math.isfinite(float(ts)) or abs(time.time() - float(ts)) > 300:
                return False
            return any(hmac.compare_digest(digest, value) for value in signatures)
        except Exception:
            return False
