"""Optional WhatsApp endpoints. Unconfigured integrations fail closed."""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
from dataclasses import replace

from flask import Blueprint, Response, abort, jsonify, request
from twilio.request_validator import RequestValidator
from twilio.twiml.messaging_response import MessagingResponse

from connectors.whatsapp import parse_inbound, send_reply
from connectors.whatsapp_audio import AudioMediaError, download_audio
from routes import get_container
from service import webhook_inbox
from service.ai_disclosure import message_reply
from service.analytics_db import log_error, log_message, set_lead_session, upsert_lead
from service.whatsapp_configuration import has_secret, provider_enabled, recipient_routes, recipient_tenant, setup_urls, twilio_token

bp = Blueprint("whatsapp", __name__, url_prefix="/whatsapp")

_UNUSABLE_AUDIO = {
    "audio_too_large", "empty_audio", "unsupported_audio_type", "unsupported_audio",
    "invalid_audio", "no_speech_detected", "transcript_too_long",
    "audio_duration_unverified", "ai_allowance_paused",
    "audio_decoder_unavailable", "audio_decode_failed", "audio_decode_timeout",
}
_SAFE_MEDIA_ID = re.compile(r"[A-Za-z0-9_-]{1,128}\Z", re.ASCII)


def _validate_event(event, source):
    """Validate the complete batch before agent, analytics or audio side effects."""
    if not isinstance(event, dict):
        abort(400, description="invalid_webhook_payload")
    sender = event.get("from")
    text = event.get("text")
    raw = event.get("raw")
    metadata = event.get("metadata")
    if (not isinstance(sender, str) or not isinstance(text, str)
            or not isinstance(raw, dict) or not isinstance(metadata, dict)):
        abort(400, description="invalid_webhook_payload")
    sender = sender.removeprefix("whatsapp:").lstrip("+")
    if not sender.isascii() or not sender.isdigit() or len(sender) > 20:
        abort(400, description="invalid_webhook_payload")
    message_id = raw.get("id") if source == "cloud" else raw.get("MessageSid")
    if (not isinstance(message_id, str) or not message_id or len(message_id) > 200
            or not message_id.isascii() or any(ord(character) < 32 for character in message_id)):
        abort(400, description="message_id_required")
    audio = event.get("audio")
    if audio is not None and not isinstance(audio, dict):
        abort(400, description="invalid_webhook_payload")
    if audio and not text:
        if source == "cloud":
            media_id = audio.get("id")
            if not isinstance(media_id, str) or not _SAFE_MEDIA_ID.fullmatch(media_id):
                abort(400, description="invalid_webhook_payload")
        elif not isinstance(audio.get("url"), str) or not audio["url"] or len(audio["url"]) > 2048:
            abort(400, description="invalid_webhook_payload")
        mime = audio.get("mime_type")
        if mime is not None and (not isinstance(mime, str) or len(mime) > 100):
            abort(400, description="invalid_webhook_payload")
    elif not text.strip() or len(text) > 4000:
        abort(400, description="invalid_webhook_payload")
    return text, sender


def _verify():
    settings = get_container().settings
    if request.mimetype == "application/x-www-form-urlencoded":
        if not provider_enabled(settings, "twilio"):
            abort(503, description="whatsapp_provider_disabled")
        token = twilio_token(settings)
        if not token or not recipient_routes(settings, "twilio")[0]:
            abort(503, description="whatsapp_not_configured")
        url = settings.BASE_URL.rstrip("/") + request.full_path.rstrip("?")
        if not RequestValidator(token).validate(url, request.form, request.headers.get("X-Twilio-Signature", "")):
            abort(403)
        return "twilio"
    if not provider_enabled(settings, "meta"):
        abort(503, description="whatsapp_provider_disabled")
    if not has_secret(settings.WHATSAPP_APP_SECRET):
        abort(503, description="whatsapp_not_configured")
    expected = "sha256=" + hmac.new(settings.WHATSAPP_APP_SECRET.encode(), request.get_data(), hashlib.sha256).hexdigest()
    supplied = request.headers.get("X-Hub-Signature-256", "")
    if not hmac.compare_digest(expected.encode(), supplied.encode()):
        abort(403)
    return "cloud"


@bp.get("/webhook")
def webhook_verify():
    settings = get_container().settings
    if not provider_enabled(settings, "meta"):
        abort(503, description="whatsapp_provider_disabled")
    expected = settings.WHATSAPP_VERIFY_TOKEN
    if not has_secret(expected):
        abort(503, description="whatsapp_not_configured")
    supplied = request.args.get("hub.verify_token", "")
    if request.args.get("hub.mode") != "subscribe" or not hmac.compare_digest(expected.encode(), supplied.encode()):
        abort(403)
    return request.args.get("hub.challenge", ""), 200, {"Content-Type": "text/plain"}


def _reply(c, event, source):
    text, sender = _validate_event(event, source)
    tenant = c.settings.BUSINESS_KEY
    sid = "wa:" + sender
    voice = bool(event.get("audio")) and not text
    if voice:
        from service.speech_transcription import SpeechTranscriptionError, transcribe_audio
        try:
            audio_bytes, mime_type = download_audio(event, settings=c.settings)
            text = transcribe_audio(audio_bytes, mime_type, tenant=tenant, channel="whatsapp")
        except (AudioMediaError, SpeechTranscriptionError) as error:
            if str(error) not in _UNUSABLE_AUDIO:
                raise
            # Retrying the same unusable recording cannot repair it. Return a
            # cached text response without passing invented text to the agent.
            log_error(tenant=tenant, channel="whatsapp", session_id=sid,
                      error_code="wa_audio_rejected", error_type=type(error).__name__)
            return message_reply("I couldn't read that voice message. Please send your question as text "
                                 "or try a shorter recording.")
    if not isinstance(text, str) or not text.strip() or len(text) > 4000:
        abort(400)
    raw = event.get("raw", {})
    mid = raw.get("id") or raw.get("MessageSid") or ""
    logging.getLogger("WA.Webhook").info("WA inbound source=%s tenant=%s message_len=%s", source, tenant, len(text))
    upsert_lead(tenant=tenant, lead_id=sid, phone="+" + sender)
    set_lead_session(tenant=tenant, lead_id=sid, session_id=sid)
    log_message(tenant=tenant, channel="whatsapp", direction="inbound", session_id=sid,
                text=text, lead_id=sid, message_id=mid)
    try:
        metadata = {"source": source, "wa_id": sender}
        if voice:
            metadata["input_method"] = "voice"
        if source == "cloud":
            metadata["phone_number_id"] = event.get("metadata", {}).get("phone_number_id")
        result = c.handler.handle(text, tenant=tenant, session_id=sid, channel="whatsapp",
                                  metadata=metadata)
        reply = result.get("reply") if isinstance(result, dict) else None
        if not isinstance(reply, str) or not reply.strip() or result.get("intent") == "system_error":
            raise ValueError("Invalid agent response")
    except Exception as error:
        log_error(tenant=tenant, channel="whatsapp", session_id=sid,
                  error_code="wa_handler_failure", error_type=type(error).__name__)
        abort(503, description="agent_unavailable")
    from service.product_metrics import matched_products
    from service.offer_metrics import shown_offers
    from service.channel_intelligence import append_message_links, needs_team
    from service.conversion_actions import team_support_url
    if needs_team(result):
        url = team_support_url(c.storage, tenant)
        if url:
            targets = [{'id': 'team', 'label': 'Contact the team', 'url': url}]
            reply = append_message_links(reply, targets, ['team'])
            if url not in reply:
                reply = append_message_links('This request needs the business team.', targets, ['team'])
    reply = message_reply(reply)
    log_message(tenant=tenant, channel="whatsapp", direction="outbound", session_id=sid,
                text=reply, intent=str(result.get("intent", "unknown")), lead_id=sid,
                fallback=any(result.get(key) is True for key in ('fallback','is_fallback','did_fallback')) or result.get('intent') in {'system_no_results','system_clarify','unknown','fallback','default','clarify','needs_clarification','no_match','system_fallback'},
                products=matched_products(result),
                offers=shown_offers(result),
                message_id=mid + ":out" if mid else "")
    return reply


def _unavailable(c, event, source):
    """Tell the customer once a day how to reach the business; no AI is used."""
    from service.tenant_access import notice_due, unavailable_notice
    raw = event.get("raw", {})
    message_id = raw.get("id") if source == "cloud" else raw.get("MessageSid")
    sender = event.get("from") or raw.get("from") or raw.get("From") or ""
    if (not isinstance(message_id, str) or not message_id or len(message_id) > 200
            or not isinstance(sender, str) or not sender):
        return ''
    tenant = c.settings.BUSINESS_KEY
    state, _ = webhook_inbox.claim(tenant, source, message_id)
    if state != "new":
        return ''
    notice = unavailable_notice(c.business_profile) if notice_due(tenant, sender) else ''
    try:
        if notice and source == "cloud":
            phone_id = event.get("metadata", {}).get("phone_number_id")
            send_reply(event, notice, settings=replace(c.settings, WHATSAPP_PHONE_ID=phone_id))
    except Exception as error:
        log_error(tenant=tenant, channel="whatsapp", session_id="provider",
                  error_code="wa_unavailable_notice_failed", error_type=type(error).__name__)
        notice = ''
    webhook_inbox.finish(tenant, source, message_id, '')
    return notice


def _process(c, event, source):
    from service.subscriptions import whatsapp_enabled
    from service.tenant_access import activation
    from service.service_controls import blocked
    if not activation(c.settings.BUSINESS_KEY)['active'] or blocked(c.settings.BUSINESS_KEY, 'whatsapp'):
        return _unavailable(c, event, source)
    if not whatsapp_enabled(c.settings.BUSINESS_KEY):
        return ''
    raw = event.get("raw", {})
    message_id = raw.get("id") if source == "cloud" else raw.get("MessageSid")
    if not isinstance(message_id, str) or not message_id or len(message_id) > 200:
        abort(400, description="message_id_required")
    key = (c.settings.BUSINESS_KEY, source, message_id)
    state, cached_reply = webhook_inbox.claim(*key)
    if state == "done":
        return message_reply(cached_reply)
    if state == "busy":
        abort(503, description="message_processing")
    _, sender = _validate_event(event, source)
    phone_id = event.get("metadata", {}).get("phone_number_id")
    # Bind the pending delivery without storing a second copy of the sender number.
    binding = hashlib.sha256(json.dumps([phone_id, sender, message_id]).encode()).hexdigest()
    pending = cached_reply
    try:
        if pending and source == "cloud":
            saved = json.loads(pending)
            if saved["binding"] != binding:
                raise ValueError("whatsapp_delivery_mismatch")
            send_reply(event, saved["reply"], settings=replace(c.settings, WHATSAPP_PHONE_ID=phone_id))
            webhook_inbox.finish(*key, saved["reply"])
            return saved["reply"]
        from service import customer_message_limits as message_limits
        if not message_limits.allow(c.settings.BUSINESS_KEY, 'whatsapp',
                                    [(message_limits.subject('whatsapp', sender), 1)]):
            # Over the business's daily limit: no AI and no plan allowance used.
            # The customer is told once a day; later messages get no reply.
            from service.tenant_access import notice_due
            notice = (message_limits.limit_reached_notice(c.business_profile)
                      if notice_due(c.settings.BUSINESS_KEY, 'message-limit:' + sender) else '')
            reply = message_reply(notice) if notice else ""
        else:
            from service.plan_usage import use_resource
            if not use_resource(c.settings.BUSINESS_KEY, "whatsapp_messages", source + ":" + message_id):
                webhook_inbox.finish(*key, "")
                return ""
            reply = _reply(c, event, source)
        if source == "cloud" and reply:
            pending = json.dumps({"binding": binding, "reply": reply})
            send_reply(event, reply, settings=replace(c.settings, WHATSAPP_PHONE_ID=phone_id))
        webhook_inbox.finish(*key, reply)
        return reply
    except Exception as error:
        webhook_inbox.finish(*key, pending, failed=True)
        log_error(tenant=c.settings.BUSINESS_KEY, channel="whatsapp", session_id="provider",
                  error_code="wa_processing_failure", error_type=type(error).__name__)
        abort(503, description="whatsapp_processing_failed")


def _delivery(settings, recipient, provider, message_id, status):
    if status not in ('sent', 'delivered', 'read', 'failed', 'undelivered'):
        return None
    tenant = recipient_tenant(settings, recipient, provider)
    if not tenant:
        abort(403)
    if not isinstance(message_id, str) or not message_id.strip() or len(message_id) > 256:
        abort(400)
    return tenant, (message_id, 'failed' if status == 'undelivered' else status)


def _meta_deliveries(settings, payload):
    # parse_inbound has already validated the envelope. Validate the entire
    # receipt batch before recording anything or dispatching messages.
    deliveries = {}
    for entry in payload.get('entry', []):
        for change in entry.get('changes', []):
            value = change.get('value', {})
            statuses = value.get('statuses', [])
            if not isinstance(statuses, list) or len(statuses) > 1000:
                abort(400)
            recipient = value.get('metadata', {}).get('phone_number_id')
            for row in statuses:
                if not isinstance(row, dict):
                    abort(400)
                item = _delivery(settings, recipient, 'meta', row.get('id'), row.get('status'))
                if item:
                    deliveries.setdefault(item[0], []).append(item[1])
    return deliveries


@bp.post("/webhook")
def webhook_receive():
    source = _verify()
    root = get_container()
    def recipient_container(recipient):
        tenant = recipient_tenant(root.settings, recipient, "twilio" if source == "twilio" else "meta")
        if not tenant:
            abort(403)
        try:
            return root.for_tenant(tenant)
        except (FileNotFoundError, ValueError):
            abort(503, description="whatsapp_tenant_not_configured")
    if source == "twilio":
        c = recipient_container(request.form.get("To"))
        if any(len(request.form.getlist(key)) != 1 for key in request.form):
            abort(400, description="duplicate_webhook_field")
        try:
            events = parse_inbound({"raw_form": request.form.to_dict()})
        except (TypeError, AttributeError, KeyError, ValueError):
            abort(400, description="invalid_webhook_payload")
        for event in events:
            _validate_event(event, source)
        response = MessagingResponse()
        if events:
            reply = _process(c, events[0], source)
            if reply:
                # Twilio may use either attribute for WhatsApp replies. Use
                # the same configured HTTPS destination, never the request Host.
                callback = setup_urls(root.settings)['status_callback_url']
                if callback:
                    response.message(reply, action=callback, status_callback=callback, method='POST')
                else:
                    response.message(reply)
        return Response(str(response), mimetype="application/xml")

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        abort(400)
    try:
        events = parse_inbound(payload)
    except (TypeError, AttributeError, KeyError, ValueError):
        abort(400, description="invalid_webhook_payload")
    if events and not root.settings.WHATSAPP_TOKEN:
        abort(503, description="whatsapp_not_configured")
    prepared_events = []
    for event in events:
        _validate_event(event, source)
        c = recipient_container(event.get("metadata", {}).get("phone_number_id"))
        prepared_events.append((c, event))
    for tenant, batch in _meta_deliveries(root.settings, payload).items():
        webhook_inbox.record_delivery(tenant, 'meta', batch)
    for c, event in prepared_events:
        _process(c, event, source)
    return jsonify(ok=True, events=len(events))


@bp.route("/status", methods=["GET", "POST"])
def whatsapp_status():
    # Preserve callback URL while denying unsigned status submissions.
    if request.method == "GET":
        settings = get_container().settings
        return jsonify(ok=True, integration="whatsapp", configured=bool(
            (provider_enabled(settings, "meta") and has_secret(settings.WHATSAPP_APP_SECRET))
            or (provider_enabled(settings, "twilio") and twilio_token(settings))))
    if _verify() == 'twilio':
        if any(len(request.form.getlist(key)) != 1 for key in request.form):
            abort(400)
        status = _delivery(get_container().settings, request.form.get('From'), 'twilio',
                           request.form.get('MessageSid'), request.form.get('MessageStatus'))
        if status:
            webhook_inbox.record_delivery(status[0], 'twilio', [status[1]])
    return Response(status=204)
