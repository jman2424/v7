"""
WhatsApp connector.

Supports:
- Meta WhatsApp Cloud API webhooks (JSON)
- Twilio WhatsApp webhooks (form-encoded)

Provides:
- parse_inbound(payload) -> list[dict]
- send_reply(event, reply, settings) -> None  (Cloud API only)
- send_twilio(sender, recipient, reply, account, settings) -> message SID
"""

from __future__ import annotations

import logging
import os
import re
from threading import BoundedSemaphore, Thread
from typing import Any, Dict, List

import requests

from app.config import Settings
from service.whatsapp_configuration import setup_urls, twilio_token, valid_meta_api_url

logger = logging.getLogger("WhatsAppConnector")
_typing_slots = BoundedSemaphore(4)
_SAFE_PHONE_ID = re.compile(r"[A-Za-z0-9_-]{1,128}\Z", re.ASCII)
_TWILIO_ACCOUNT = re.compile(r"AC[0-9a-fA-F]{32}\Z", re.ASCII)
_TWILIO_ADDRESS = re.compile(r"whatsapp:\+[0-9]{5,20}\Z", re.ASCII)


class DeliveryError(RuntimeError):
    """Distinguish known pre-acceptance failures from ambiguous submissions."""

    def __init__(self, code, *, retry=False, uncertain=False, delay=0):
        super().__init__('WhatsApp provider rejected the send' if not uncertain else 'WhatsApp outcome unknown')
        self.code, self.retry, self.uncertain, self.delay = code, retry, uncertain, delay


def parse_inbound(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    Parse inbound WhatsApp webhook payload into a flat list of events.

    Two modes:

    1) Meta Cloud API JSON (payload["entry"]...):
       -> events with source="cloud"

    2) Twilio form-encoded (wrapped in {"raw_form": {...}} by the route):
       -> events with source="twilio"

    Normalised event shape:

    {
      "from": "447...",
      "session_id": "447...",
      "tenant": "<optional tenant key>",
      "text": "hello",
      "raw": <original message dict>,
      "metadata": {...},
      "source": "cloud" | "twilio",
    }
    """
    events: List[Dict[str, Any]] = []
    if not isinstance(payload, dict):
        raise ValueError("Invalid WhatsApp payload")

    # -------- Twilio form-encoded (wrapped as "raw_form") ----------
    if "raw_form" in payload:
        form = payload.get("raw_form") or {}
        if not isinstance(form, dict) or any(not isinstance(value, str) for value in form.values()):
            raise ValueError("Invalid Twilio payload")
        body = (form.get("Body") or "").strip()

        # Twilio WA sends both WaId and From (with "whatsapp:" prefix)
        wa_id = (form.get("WaId") or "").strip()
        if not wa_id:
            frm = (form.get("From") or "").strip()
            if frm.startswith("whatsapp:"):
                frm = frm[len("whatsapp:") :]
            wa_id = frm

        audio = None
        if not body and str(form.get("NumMedia") or "0") == "1":
            media_type = str(form.get("MediaContentType0") or "").split(";", 1)[0].lower()
            if media_type.startswith("audio/"):
                audio = {"url": form.get("MediaUrl0"), "mime_type": media_type,
                         "account_sid": form.get("AccountSid"), "message_sid": form.get("MessageSid")}

        unsupported = not body and not audio and (form.get('NumMedia') or '0') != '0'
        if (body or audio or unsupported) and wa_id:
            events.append(
                {
                    "from": wa_id,
                    "session_id": wa_id,  # 1 session per number
                    "tenant": None,
                    "text": body,
                    "audio": audio,
                    "unsupported": unsupported,
                    "raw": form,
                    "metadata": {
                        "twilio_message_sid": form.get("MessageSid"),
                        "profile_name": form.get("ProfileName"),
                    },
                    "source": "twilio",
                }
            )
        else:
            logger.debug(
                "parse_inbound(Twilio): missing wa_id/body has_from=%s has_wa_id=%s body_len=%s",
                bool(form.get("From")),
                bool(form.get("WaId")),
                len(body),
            )

        return events

    # -------- Meta Cloud API JSON ----------
    entries = payload.get("entry", [])
    if not isinstance(entries, list):
        raise ValueError("Invalid Meta entries")
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("changes", []), list):
            raise ValueError("Invalid Meta entry")
        for change in entry.get("changes", []):
            if not isinstance(change, dict):
                raise ValueError("Invalid Meta change")
            if change.get('field','messages') != 'messages':
                continue
            value = change.get("value", {})
            if not isinstance(value, dict):
                raise ValueError("Invalid Meta value")
            metadata = value.get("metadata", {})
            messages = value.get("messages", [])
            if not isinstance(metadata, dict) or not isinstance(messages, list):
                raise ValueError("Invalid Meta messages")

            for msg in messages:
                if not isinstance(msg, dict) or not isinstance(msg.get("type"), str):
                    raise ValueError("Invalid Meta message")
                if msg.get('from_me') or msg.get('is_echo'):
                    continue
                unsupported = msg['type'] in {'image','document','video','sticker','location','contacts'}
                if not unsupported and msg.get("type") not in {"text", "audio"}:
                    continue

                wa_id = msg.get("from")
                if not isinstance(wa_id, str):
                    raise ValueError("Invalid Meta sender")
                text = ""
                if msg["type"] == "text":
                    text_data = msg.get("text")
                    if not isinstance(text_data, dict) or not isinstance(text_data.get("body"), str):
                        raise ValueError("Invalid Meta text")
                    text = text_data["body"]
                audio = None
                if msg.get("type") == "audio":
                    item = msg.get("audio")
                    if not isinstance(item, dict):
                        raise ValueError("Invalid Meta audio")
                    audio = {"id": item.get("id"), "mime_type": item.get("mime_type"),
                             "phone_number_id": metadata.get("phone_number_id")}

                display = re.sub(r'\D','',str(metadata.get('display_phone_number') or ''))
                if display and wa_id.lstrip('+') == display:
                    continue
                if not wa_id or not (text.strip() or audio or unsupported):
                    raise ValueError("Invalid Meta message fields")

                events.append(
                    {
                        "from": wa_id,
                        "session_id": wa_id,  # 1 session per number
                        "tenant": None,
                        "text": text,
                        "audio": audio,
                        "unsupported": unsupported,
                        "raw": msg,
                        "metadata": {
                            "phone_number_id": metadata.get("phone_number_id"),
                            "display_phone_number": metadata.get(
                                "display_phone_number"
                            ),
                        },
                        "source": "cloud",
                    }
                )

    if not events:
        logger.debug("parse_inbound: no text or audio messages found in payload")

    return events


def show_typing(event: Dict[str, Any], *, settings: Settings) -> None:
    """Mark the message read and show "typing…" while the reply is prepared (Cloud API only).

    Cosmetic and best effort: it runs off the request and never affects the reply.
    WhatsApp hides the indicator when the reply arrives, or after 25 seconds.
    """
    metadata = event.get("metadata") if isinstance(event.get("metadata"), dict) else {}
    raw = event.get("raw") if isinstance(event.get("raw"), dict) else {}
    phone_id = metadata.get("phone_number_id") or settings.WHATSAPP_PHONE_ID
    base_url = settings.WHATSAPP_API_URL or "https://graph.facebook.com/v21.0"
    token, message_id = settings.WHATSAPP_TOKEN, raw.get("id")
    if (event.get("source") != "cloud" or not token or not isinstance(message_id, str) or not message_id
            or not valid_meta_api_url(base_url) or "\\" in base_url
            or any(character.isspace() for character in base_url)
            or not isinstance(phone_id, str) or not _SAFE_PHONE_ID.fullmatch(phone_id)):
        return

    def post():
        try:
            requests.post(f"{base_url.rstrip('/')}/{phone_id}/messages",
                          headers={"Authorization": f"Bearer {token}"}, timeout=4, allow_redirects=False,
                          json={"messaging_product": "whatsapp", "status": "read", "message_id": message_id,
                                "typing_indicator": {"type": "text"}})
        except requests.RequestException:
            logger.info("WA stage=typing_indicator outcome=unavailable")
        finally:
            _typing_slots.release()

    if _typing_slots.acquire(blocking=False):
        try:
            Thread(target=post, name="v7-whatsapp-typing", daemon=True).start()
        except RuntimeError:
            _typing_slots.release()


def send_reply(event: Dict[str, Any], reply: str, *, settings: Settings) -> str | None:
    """
    Send a text reply back via WhatsApp Cloud API.

    Uses:
      settings.WHATSAPP_TOKEN
      settings.WHATSAPP_PHONE_ID
      settings.WHATSAPP_API_URL (optional override)

    Twilio replies are handled in the route via TwiML and **do not** use this.
    """
    # Skip if this is a Twilio event
    if event.get("source") == "twilio":
        logger.debug("send_reply: Twilio event; reply handled via TwiML.")
        return

    wa_id = event.get("from")
    if (not isinstance(wa_id, str) or not wa_id.isascii() or not wa_id.isdigit()
            or len(wa_id) > 20):
        raise ValueError("Invalid WhatsApp recipient")

    token = settings.WHATSAPP_TOKEN
    metadata = event.get("metadata") if isinstance(event.get("metadata"), dict) else {}
    phone_id = metadata.get("phone_number_id") or settings.WHATSAPP_PHONE_ID
    base_url = settings.WHATSAPP_API_URL or "https://graph.facebook.com/v21.0"

    if not token or not phone_id:
        raise RuntimeError("WhatsApp send configuration missing")
    if (not valid_meta_api_url(base_url) or "\\" in base_url
            or any(character.isspace() for character in base_url)
            or not isinstance(phone_id, str) or not _SAFE_PHONE_ID.fullmatch(phone_id)):
        raise RuntimeError("WhatsApp send configuration invalid")

    url = f"{base_url.rstrip('/')}/{phone_id}/messages"

    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }

    payload: Dict[str, Any] = {
        "messaging_product": "whatsapp",
        "to": wa_id,
        "type": "text",
        "text": {"body": reply},
    }

    try:
        resp = requests.post(url, headers=headers, json=payload, timeout=8, allow_redirects=False)
    except requests.ConnectTimeout:
        raise DeliveryError('provider_timeout', retry=True,delay=2) from None
    except requests.RequestException:
        raise DeliveryError('provider_unknown',uncertain=True) from None
    if not 200 <= resp.status_code < 300:
        logger.warning("WA stage=provider_send source=cloud outcome=rejected status=%d", resp.status_code)
        if resp.status_code==429:
            delay = str(getattr(resp,'headers',{}).get('Retry-After',''))
            seconds = int(delay) if delay.isascii() and delay.isdigit() and len(delay)<=5 else 5
            raise DeliveryError('provider_rate_limited',retry=True,delay=max(1,seconds))
        if resp.status_code>=500 or resp.status_code==408:
            raise DeliveryError('provider_unknown',uncertain=True)
        raise DeliveryError('credentials_rejected' if resp.status_code in (401,403) else 'provider_rejected')
    logger.info("WA stage=provider_send source=cloud outcome=accepted status=%d", resp.status_code)
    try:
        reference = resp.json()['messages'][0]['id']
        return reference if isinstance(reference, str) else None
    except (ValueError, TypeError, KeyError, IndexError, AttributeError):
        # An accepted POST must never be resent just because its receipt was missing.
        return None


def send_twilio(sender: str, recipient: str, reply: str, *, account: str, settings: Settings, twilio_auth=None) -> str | None:
    """Send a message outside a webhook response, from the business's own Twilio number.

    AI replies answer the webhook with TwiML. A staff reply is written later, so it
    needs Twilio's Messages API. ``account`` comes from the signed inbound webhook.
    """
    configured = twilio_auth[0] if twilio_auth else os.getenv("TWILIO_ACCOUNT_SID", "")
    if (not _TWILIO_ACCOUNT.fullmatch(account) or (configured and configured != account)
            or not _TWILIO_ADDRESS.fullmatch(sender) or not _TWILIO_ADDRESS.fullmatch(recipient)):
        raise ValueError("Invalid Twilio message route")
    key, secret = os.getenv("TWILIO_API_KEY", ""), os.getenv("TWILIO_API_SECRET", "")
    auth = twilio_auth or ((key, secret) if key and secret else (account, twilio_token(settings)))
    if not auth[1]:
        raise RuntimeError("WhatsApp send configuration missing")
    data = {"From": sender, "To": recipient, "Body": reply}
    callback = setup_urls(settings)["status_callback_url"]
    if callback:
        data["StatusCallback"] = callback
    try:
        resp = requests.post(f"https://api.twilio.com/2010-04-01/Accounts/{account}/Messages.json",
                             auth=auth, data=data, timeout=8, allow_redirects=False)
    except requests.ConnectTimeout:
        raise DeliveryError('provider_timeout') from None
    except requests.RequestException:
        raise DeliveryError('provider_unknown', uncertain=True) from None
    if not 200 <= resp.status_code < 300:
        logger.warning("WA stage=provider_send source=twilio outcome=rejected status=%d", resp.status_code)
        raise DeliveryError('provider_rejected', uncertain=resp.status_code >= 500 or resp.status_code == 408)
    logger.info("WA stage=provider_send source=twilio outcome=accepted status=%d", resp.status_code)
    try:
        reference = resp.json()['sid']
        return reference if isinstance(reference, str) else None
    except (ValueError, TypeError, KeyError):
        return None
