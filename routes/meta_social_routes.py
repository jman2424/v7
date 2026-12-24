"""Allowlisted, opt-in Instagram and Messenger pilot for a single tenant per channel."""
import hashlib
import hmac
import json
import logging
import os
import re
import time

import requests
from flask import Blueprint, abort, request

from routes import get_tenant_container
from service import webhook_inbox
from service.channel_intelligence import whatsapp_text
from service.tenant_access import activation

bp = Blueprint("meta_social", __name__)
_CHANNELS = {"instagram": ("instagram", "graph.instagram.com", 1000),
             "messenger": ("page", "graph.facebook.com", 2000)}
_ID = re.compile(r"[0-9]{1,32}")
_MAX_BODY = 256 * 1024
_LOG = logging.getLogger(__name__)


def _config(channel):
    if channel not in _CHANNELS:
        abort(404)
    prefix = "V7_" + channel.upper() + "_PILOT_"
    if os.getenv(prefix + "ENABLED") != "1":
        abort(404)
    config = {name: os.getenv(prefix + name, "").strip() for name in
              ("APP_SECRET", "VERIFY_TOKEN", "ACCESS_TOKEN", "TENANT", "ACCOUNT_ID", "TESTERS", "GRAPH_VERSION")}
    if not config["APP_SECRET"] or not config["VERIFY_TOKEN"]:
        abort(503)
    if not config["TESTERS"]:
        return config
    if (not all(config.values()) or not _ID.fullmatch(config["ACCOUNT_ID"])
            or not all(_ID.fullmatch(x) for x in config["TESTERS"].split(","))
            or not re.fullmatch(r"v[0-9]{1,2}[.]0", config["GRAPH_VERSION"])):
        abort(503)
    return config


def _items(value, key):
    items = value.get(key) if isinstance(value, dict) else None
    return items if isinstance(items, list) else []


def _id(value):
    return value.get("id") if isinstance(value, dict) else None


def _fresh(stamp):
    return 0 <= time.time() * 1000 - stamp < 86400000


def _process(channel, config, event):
    if not isinstance(event, dict):
        return
    sender, recipient = _id(event.get("sender")), _id(event.get("recipient"))
    stamp, message = event.get("timestamp"), event.get("message")
    if (recipient != config["ACCOUNT_ID"] or not isinstance(sender, str)
            or sender not in config["TESTERS"].split(",") or sender == recipient
            or type(stamp) is not int or not _fresh(stamp) or not isinstance(message, dict)
            or any(message.get(flag) for flag in ("is_echo", "is_deleted", "is_unsupported", "attachments"))):
        return
    mid, content = message.get("mid"), message.get("text")
    if not isinstance(mid, str) or not 0 < len(mid) <= 512:
        return
    if not isinstance(content, str) or not 0 < len(content.strip()) <= 4000:
        return
    tenant = config["TENANT"]
    if not activation(tenant)["active"]:
        return
    key = tenant, channel, hashlib.sha256((config["ACCOUNT_ID"] + ":" + mid).encode()).hexdigest()
    binding = hashlib.sha256(json.dumps([sender, recipient, stamp, content]).encode()).hexdigest()
    state, _, lease = webhook_inbox.reserve_delivery(*key, binding)
    if state == "busy":
        abort(503)
    if state != "new":
        return
    data = {"binding": binding}
    try:
        container = get_tenant_container(tenant)
        if container.settings.BUSINESS_KEY != tenant:
            raise ValueError("Tenant mismatch")
        result = container.handler.handle(
            content.strip(), tenant=tenant, session_id=f"{channel}:{recipient}:{sender}",
            channel=channel, metadata={"source": "meta_pilot"},
        )
        if not isinstance(result, dict) or result.get("intent") == "system_error":
            raise ValueError("Unavailable response")
        reply = whatsapp_text(result, container.storage, tenant, question=content.strip())
    except Exception:
        _LOG.warning("meta_social pilot_generation_failed channel=%s", channel)
        webhook_inbox.checkpoint(*key, lease, "failed", data)
        abort(503)
    _, host, limit = _CHANNELS[channel]
    if not reply or len(reply.encode("utf-16-le")) // 2 > limit or not _fresh(stamp):
        webhook_inbox.checkpoint(*key, lease, "done", data)
        return
    webhook_inbox.checkpoint(*key, lease, "dispatching", data)
    payload = {"recipient": {"id": sender}, "message": {"text": reply}}
    if channel == "messenger":
        payload["messaging_type"] = "RESPONSE"
    try:
        response = requests.post(
            f"https://{host}/{config['GRAPH_VERSION']}/{recipient}/messages",
            headers={"Authorization": "Bearer " + config["ACCESS_TOKEN"]},
            json=payload, timeout=(2, 5), allow_redirects=False,
        )
        if not 200 <= response.status_code < 300 or not response.json().get("message_id"):
            raise ValueError("Provider did not acknowledge delivery")
    except (requests.RequestException, ValueError, AttributeError):
        webhook_inbox.checkpoint(*key, lease, "uncertain", data, dispatched=True)
        _LOG.warning("meta_social pilot_dispatch_unconfirmed channel=%s", channel)
        return
    webhook_inbox.checkpoint(*key, lease, "done", data, dispatched=True)


@bp.route("/webhook/meta/social/<channel>", methods=["GET", "POST"])
def webhook(channel):
    config = _config(channel)
    if request.method == "GET":
        token = request.args.get("hub.verify_token", "")
        if (request.args.get("hub.mode") != "subscribe"
                or not hmac.compare_digest(token.encode(), config["VERIFY_TOKEN"].encode())):
            abort(403)
        return request.args.get("hub.challenge", ""), 200, {"Content-Type": "text/plain"}
    if request.content_length is not None and request.content_length > _MAX_BODY:
        abort(413)
    body = request.stream.read(_MAX_BODY + 1)
    if len(body) > _MAX_BODY:
        abort(413)
    signature = "sha256=" + hmac.new(config["APP_SECRET"].encode(), body, "sha256").hexdigest()
    if not hmac.compare_digest(signature.encode(), request.headers.get("X-Hub-Signature-256", "").encode()):
        abort(403)
    if not config["TESTERS"]:
        return "", 200
    try:
        event = json.loads(body)
    except (ValueError, RecursionError):
        abort(400)
    if isinstance(event, dict) and event.get("object") == _CHANNELS[channel][0]:
        for entry in _items(event, "entry"):
            if _id(entry) == config["ACCOUNT_ID"]:
                for message in _items(entry, "messaging"):
                    _process(channel, config, message)
    return "", 200
