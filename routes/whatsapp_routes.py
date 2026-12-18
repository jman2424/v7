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
from werkzeug.exceptions import BadRequest

from connectors.whatsapp import parse_inbound, send_reply
from connectors.whatsapp_audio import AudioMediaError, download_audio
from routes import get_container
from service import webhook_inbox
from service.ai_disclosure import message_reply
from service.analytics_db import log_error, log_message, set_lead_session, upsert_lead
from service.channel_activity import key as activity_trace_key
from service.request_trace import current_request_id, trace_event
from service.whatsapp_configuration import has_secret, provider_enabled, recipient_routes, recipient_tenant, twilio_token

bp = Blueprint("whatsapp", __name__, url_prefix="/whatsapp")
_TRACE = logging.getLogger("WA.Webhook")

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
            _TRACE.warning("WA stage=authentication source=twilio outcome=signature_rejected request_id=%s", current_request_id())
            trace_event("whatsapp", "verified", "rejected", source="twilio", reason="signature_rejected", level=logging.WARNING)
            abort(403)
        return "twilio"
    if not provider_enabled(settings, "meta"):
        abort(503, description="whatsapp_provider_disabled")
    if not has_secret(settings.WHATSAPP_APP_SECRET):
        abort(503, description="whatsapp_not_configured")
    expected = "sha256=" + hmac.new(settings.WHATSAPP_APP_SECRET.encode(), request.get_data(), hashlib.sha256).hexdigest()
    supplied = request.headers.get("X-Hub-Signature-256", "")
    if not hmac.compare_digest(expected.encode(), supplied.encode()):
        _TRACE.warning("WA stage=authentication source=cloud outcome=signature_rejected request_id=%s", current_request_id())
        trace_event("whatsapp", "verified", "rejected", source="cloud", reason="signature_rejected", level=logging.WARNING)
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
    import time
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
    saved_at = time.monotonic()
    upsert_lead(tenant=tenant, lead_id=sid, phone="+" + sender)
    set_lead_session(tenant=tenant, lead_id=sid, session_id=sid)
    log_message(tenant=tenant, channel="whatsapp", direction="inbound", session_id=sid,
                text=text, lead_id=sid, message_id=mid)
    generated_at = time.monotonic()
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
    from service.channel_intelligence import needs_team, whatsapp_text
    if needs_team(result):
        from service.channel_activity import record
        record(tenant, 'whatsapp', mid, 'handoff')
    facts = result.get('facts')
    if isinstance(facts, dict) and facts.get('source') == 'platform_contact_handoff':
        # The widget has an action tray. WhatsApp receives approved links inline.
        if re.search(r'^.+: https?://\S+$', reply, re.MULTILINE):
            reply = re.sub(r'using the [^\n,]+ button below', 'using the link below', reply)
        else:
            reply = re.sub(r' using the [^\n,]+ button below, or email ', ' by emailing ', reply)
        if re.search(r'\b(?:callback|(?:call|ring|phone)\s+(?:me|us))\b', text, re.I):
            reply = "I haven't booked a call. To request a callback, include your number and a good time to call.\n\n" + reply
        result = {**result, 'reply': reply}
    reply = whatsapp_text(result, c.storage, tenant)
    drafted_at = time.monotonic()
    log_message(tenant=tenant, channel="whatsapp", direction="outbound", session_id=sid,
                text=reply, intent=str(result.get("intent", "unknown")), lead_id=sid,
                fallback=any(result.get(key) is True for key in ('fallback','is_fallback','did_fallback')) or result.get('intent') in {'system_no_results','system_clarify','unknown','fallback','default','clarify','needs_clarification','no_match','system_fallback'},
                products=matched_products(result),
                offers=shown_offers(result),
                message_id=mid + ":out" if mid else "")
    facts = result.get('facts') or {}
    origin = facts.get('source') if isinstance(facts, dict) else None
    category = origin if origin in ('current_platform_plans', 'approved_navigation') else 'assistant'
    intent = result.get('intent')
    _TRACE.info("WA stage=draft_saved source=%s intent=%s action=%s trace_id=%s inbound_ms=%d generation_ms=%d save_ms=%d",
                category, intent if intent in ('faq','grounded_answer','store_info','greeting') else 'other',
                'link' if 'https://' in reply else 'none', activity_trace_key(tenant, 'whatsapp', mid),
                (generated_at-saved_at)*1000, (drafted_at-generated_at)*1000, (time.monotonic()-drafted_at)*1000)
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
    import time
    from functools import partial
    from service.channel_activity import record
    started = time.time()
    raw = event.get('raw', {})
    identifier = raw.get('id') if source == 'cloud' else raw.get('MessageSid')
    trace_id = activity_trace_key(c.settings.BUSINESS_KEY, 'whatsapp', identifier)
    note = partial(record, c.settings.BUSINESS_KEY, 'whatsapp', identifier,
                   account=event.get('metadata', {}).get('phone_number_id') or source)
    note('received','verified','routed')
    trace_event("whatsapp", "routed", "matched", source=source, trace_id=trace_id)
    from service.channel_controls import enabled

    def connected():
        return enabled(c.storage, c.settings.BUSINESS_KEY, 'whatsapp')

    from service.subscriptions import whatsapp_enabled
    from service.tenant_access import activation
    from service.service_controls import blocked
    if not activation(c.settings.BUSINESS_KEY)['active'] or blocked(c.settings.BUSINESS_KEY, 'whatsapp'):
        _TRACE.info("WA stage=access source=%s outcome=workspace_unavailable request_id=%s trace_id=%s", source, current_request_id(), trace_id)
        trace_event("whatsapp", "skipped", "blocked", source=source, trace_id=trace_id, reason="workspace_unavailable")
        note('blocked', reason='workspace_unavailable')
        return _unavailable(c, event, source) if identifier and connected() else ''
    if not whatsapp_enabled(c.settings.BUSINESS_KEY):
        _TRACE.info("WA stage=access source=%s outcome=channel_not_entitled request_id=%s trace_id=%s", source, current_request_id(), trace_id)
        trace_event("whatsapp", "skipped", "blocked", source=source, trace_id=trace_id, reason="channel_not_entitled")
        note('blocked', reason='channel_not_entitled')
        return ''
    if not connected():
        note('blocked', reason='channel_disabled')
        return ''
    raw = event.get("raw", {})
    message_id = raw.get("id") if source == "cloud" else raw.get("MessageSid")
    if not isinstance(message_id, str) or not message_id or len(message_id) > 200:
        abort(400, description="message_id_required")
    key = (c.settings.BUSINESS_KEY, source, message_id)
    state, cached_reply = webhook_inbox.claim(*key)
    if state == "done":
        _TRACE.info("WA stage=deduplication source=%s outcome=already_processed request_id=%s trace_id=%s", source, current_request_id(), trace_id)
        trace_event("whatsapp", "skipped", "duplicate", source=source, trace_id=trace_id, reason="already_processed")
        note('duplicate')
        # A completed turn already contains the disclosure and the name used at send time.
        if (cached_reply or '').partition('\n\n')[0].endswith(' · AI-assisted reply'):
            return cached_reply
        return message_reply(cached_reply)
    if state == "busy":
        _TRACE.info("WA stage=deduplication source=%s outcome=still_processing request_id=%s trace_id=%s", source, current_request_id(), trace_id)
        trace_event("whatsapp", "skipped", "duplicate", source=source, trace_id=trace_id, reason="still_processing")
        note('duplicate')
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
            if not connected():
                webhook_inbox.finish(*key, '')
                note('blocked', reason='channel_disabled')
                return ''
            provider = send_reply(event, saved["reply"], settings=replace(c.settings, WHATSAPP_PHONE_ID=phone_id))
            note('accepted', provider=provider, started=started)
            trace_event("whatsapp", "sent", "accepted", source=source, trace_id=trace_id,
                        reason="retry_reused_reply", elapsed_ms=(time.time() - started) * 1000)
            webhook_inbox.finish(*key, saved["reply"])
            return saved["reply"]
        from service import customer_message_limits as message_limits
        if not message_limits.allow(c.settings.BUSINESS_KEY, 'whatsapp',
                                    [(message_limits.subject('whatsapp', sender), 1)]):
            _TRACE.info("WA stage=allowance source=%s outcome=customer_daily_limit request_id=%s trace_id=%s", source, current_request_id(), trace_id)
            trace_event("whatsapp", "skipped", "blocked", source=source, trace_id=trace_id, reason="customer_daily_limit")
            note('blocked', reason='customer_daily_limit')
            # Over the business's daily limit: no AI and no plan allowance used.
            # The customer is told once a day; later messages get no reply.
            from service.tenant_access import notice_due
            notice = (message_limits.limit_reached_notice(c.business_profile)
                      if notice_due(c.settings.BUSINESS_KEY, 'message-limit:' + sender) else '')
            reply = message_reply(notice) if notice else ""
        else:
            from service.plan_usage import use_resource
            if not use_resource(c.settings.BUSINESS_KEY, "whatsapp_messages", source + ":" + message_id):
                _TRACE.info("WA stage=allowance source=%s outcome=workspace_message_limit request_id=%s trace_id=%s", source, current_request_id(), trace_id)
                trace_event("whatsapp", "skipped", "blocked", source=source, trace_id=trace_id, reason="workspace_message_limit")
                note('blocked', reason='workspace_message_limit')
                webhook_inbox.finish(*key, "")
                return ""
            reply = _reply(c, event, source)
            note('drafted', started=started)
            trace_event("whatsapp", "processed", "generated", source=source, trace_id=trace_id,
                        elapsed_ms=(time.time() - started) * 1000)
            started = time.time()
            _TRACE.info("WA stage=reply source=%s outcome=generated request_id=%s trace_id=%s", source, current_request_id(), trace_id)
        if not connected():
            webhook_inbox.finish(*key, '')
            note('blocked', reason='channel_disabled')
            return ''
        if source == "cloud" and reply:
            pending = json.dumps({"binding": binding, "reply": reply})
            _TRACE.info("WA stage=send_attempt source=cloud trace_id=%s", trace_id)
            provider = send_reply(event, reply, settings=replace(c.settings, WHATSAPP_PHONE_ID=phone_id))
            note('accepted', provider=provider, started=started)
            trace_event("whatsapp", "sent", "accepted", source=source, trace_id=trace_id,
                        elapsed_ms=(time.time() - started) * 1000)
        elif source == "twilio" and reply:
            trace_event("whatsapp", "sent", "twiml_returned", source=source, trace_id=trace_id,
                        elapsed_ms=(time.time() - started) * 1000)
        webhook_inbox.finish(*key, reply)
        return reply
    except Exception as error:
        fail_reason = 'provider_send' if pending else 'generation_failed'
        note('attempt_failed', reason=fail_reason, started=started)
        _TRACE.warning("WA stage=processing source=%s outcome=failed reason=%s request_id=%s trace_id=%s",
                       source, fail_reason, current_request_id(), trace_id)
        trace_event("whatsapp", "failed", "error", source=source, trace_id=trace_id,
                    reason=fail_reason, elapsed_ms=(time.time() - started) * 1000, level=logging.WARNING)
        webhook_inbox.finish(*key, pending, failed=True)
        log_error(tenant=c.settings.BUSINESS_KEY, channel="whatsapp", session_id="provider",
                  error_code="wa_processing_failure", error_type=type(error).__name__)
        abort(503, description="whatsapp_processing_failed")


@bp.post("/webhook")
def webhook_receive():
    source = _verify()
    _TRACE.info("WA stage=authentication source=%s outcome=accepted request_id=%s", source, current_request_id())
    trace_event("whatsapp", "verified", "accepted", source=source)
    root = get_container()
    def recipient_container(recipient):
        tenant = recipient_tenant(root.settings, recipient, "twilio" if source == "twilio" else "meta")
        if not tenant:
            _TRACE.warning("WA stage=routing source=%s outcome=recipient_unassigned request_id=%s", source, current_request_id())
            trace_event("whatsapp", "routed", "rejected", source=source, reason="recipient_unassigned", level=logging.WARNING)
            abort(403)
        try:
            container = root.for_tenant(tenant)
        except (FileNotFoundError, ValueError):
            _TRACE.warning("WA stage=routing source=%s outcome=workspace_not_configured request_id=%s", source, current_request_id())
            trace_event("whatsapp", "routed", "failed", source=source, reason="workspace_not_configured", level=logging.WARNING)
            abort(503, description="whatsapp_tenant_not_configured")
        _TRACE.info("WA stage=routing source=%s outcome=matched request_id=%s", source, current_request_id())
        return container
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
                response.message(reply)
        return Response(str(response), mimetype="application/xml")

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        _TRACE.warning("WA stage=parse source=cloud outcome=invalid_json")
        abort(400)
    try:
        events = parse_inbound(payload)
    except (TypeError, AttributeError, KeyError, ValueError):
        _TRACE.warning("WA stage=parse source=cloud outcome=invalid_payload")
        abort(400, description="invalid_webhook_payload")
    _TRACE.info("WA stage=parse source=cloud outcome=parsed message_events=%d", len(events))
    from service.channel_activity import receipt, record
    for entry in payload.get('entry', []):
        for change in entry.get('changes', []):
            value = change.get('value') or {}
            if not isinstance(value, dict) or not isinstance(value.get('metadata'), dict):
                continue
            phone_id = value['metadata'].get('phone_number_id')
            statuses = value.get('statuses')
            if isinstance(phone_id, str) and isinstance(statuses, list) and statuses:
                tenant = recipient_tenant(root.settings, phone_id, 'meta')
                for item in statuses[:100]:
                    if tenant and isinstance(item, dict):
                        receipt(tenant, 'whatsapp', item.get('id'), item.get('status'))
                        trace_event("whatsapp", "delivered", "receipt_recorded", source="cloud",
                                    status=str(item.get('status') or ''))
    inbound = []
    for event in events:
        phone_id = event.get('metadata', {}).get('phone_number_id')
        if (event.get('from') == '16315551234' and
                (phone_id == '123456123' or event.get('raw', {}).get('id') == 'wamid.ID')):
            _TRACE.info('WA stage=parse source=cloud outcome=sample_test')
            tenant = recipient_tenant(root.settings, phone_id, 'meta')
            if tenant:
                record(tenant, 'whatsapp', 'sample:'+str(phone_id), 'verified','sample_test',account=phone_id)
            continue
        inbound.append(event)
    events = inbound
    if events and not root.settings.WHATSAPP_TOKEN:
        _TRACE.warning("WA stage=access source=cloud outcome=send_not_configured")
        abort(503, description="whatsapp_not_configured")
    prepared_events = []
    for event in events:
        try:
            _validate_event(event, source)
        except BadRequest:
            _TRACE.warning("WA stage=validation source=cloud outcome=invalid_message")
            raise
        c = recipient_container(event.get("metadata", {}).get("phone_number_id"))
        prepared_events.append((c, event))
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
    _verify()
    return Response(status=204)
