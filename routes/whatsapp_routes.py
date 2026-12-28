"""Optional WhatsApp endpoints. Unconfigured integrations fail closed."""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
from dataclasses import dataclass, replace

from flask import Blueprint, Response, abort, g, jsonify, request
from twilio.request_validator import RequestValidator
from twilio.twiml.messaging_response import MessagingResponse
from werkzeug.exceptions import BadRequest

from connectors.whatsapp import parse_inbound, send_reply, show_typing
from connectors.whatsapp_audio import AudioMediaError, download_audio
from routes import get_container
from service import staff_takeover, webhook_inbox
from service.ai_disclosure import message_reply
from service.analytics_db import log_error, log_message, upsert_lead_session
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
_OPT_OUT = {'stop', 'unsubscribe', 'opt out', 'opt-out', 'stop messaging me'}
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
    elif (not text.strip() and not event.get('unsupported')) or len(text) > 4000:
        abort(400, description="invalid_webhook_payload")
    if source == 'cloud' and 'timestamp' in raw:
        import time
        value = str(raw['timestamp'])
        if not re.fullmatch(r'[0-9]{1,11}', value) or int(value) > time.time() + 300:
            abort(400, description='invalid_webhook_payload')
    return text, sender


def _verify():
    settings = get_container().settings
    if request.mimetype == "application/x-www-form-urlencoded":
        if not provider_enabled(settings, "twilio"):
            abort(503, description="whatsapp_provider_disabled")
        from service import owner_connections
        from service.whatsapp_configuration import normalize_recipient
        if any(len(request.form.getlist(key)) != 1 for key in request.form):
            abort(400, description="duplicate_webhook_field")
        token = twilio_token(settings)
        mapping = recipient_routes(settings, "twilio")[0]
        fields = ('From', 'To') if request.endpoint == 'whatsapp.whatsapp_status' else ('To',)
        for field in fields:
            number = normalize_recipient(request.form.get(field), 'twilio')
            owner = mapping.get(number)
            if not owner:
                continue
            try:
                linked = owner_connections.credentials(owner, 'whatsapp', '+' + number)
            except ValueError:
                abort(403)
            if linked:
                if request.form.get('AccountSid') != linked['account']:
                    abort(403)
                token = linked['token']
                g.v7_whatsapp_auth = (linked['account'], token)
            break
        if not token or not mapping:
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


@dataclass(frozen=True)
class _Draft:
    text: str
    audit: dict


def _save_for_team(c, event, source, sent=''):
    """Keep a customer's message for the person handling the chat. No AI or transcription runs."""
    text, sender = _validate_event(event, source)
    tenant, sid = c.settings.BUSINESS_KEY, 'wa:' + sender
    if not text.strip():
        text = ('[Voice message. V7 cannot play it here. Ask the customer to type it.]' if event.get('audio')
                else '[Attachment. V7 cannot show it here. Ask the customer to describe it.]')
    raw = event['raw']
    upsert_lead_session(tenant=tenant, lead_id=sid, phone='+' + sender, session_id=sid)
    log_message(tenant=tenant, channel='whatsapp', direction='inbound', session_id=sid, text=text, lead_id=sid,
                message_id=raw['id'] if source == 'cloud' else raw['MessageSid'])
    if sent:
        # Part of a long AI reply had already left before the person took over.
        log_message(tenant=tenant, channel='whatsapp', direction='outbound', session_id=sid, text=sent, lead_id=sid,
                    message_id=(raw['id'] if source == 'cloud' else raw['MessageSid']) + ':out')
        return
    staff_takeover.forget_exchange(c.handler.memory, 'whatsapp', sid, text)
    staff_takeover.remember(c.handler.memory, 'whatsapp', sid, 'user', text)


def _reply(c, event, source, ticket=None) -> _Draft | str | None:
    """Return a generated draft with metrics, a plain service notice, or None if a person took over."""
    text, sender = _validate_event(event, source)
    tenant = c.settings.BUSINESS_KEY
    import time
    sid = "wa:" + sender
    voice = bool(event.get("audio")) and not text
    if voice:
        from service.speech_transcription import SpeechTranscriptionError, transcribe_audio
        try:
            auth = getattr(g, 'v7_whatsapp_auth', None) if source == 'twilio' else None
            audio_bytes, mime_type = download_audio(event, settings=c.settings,
                                                    **({'twilio_auth': auth} if auth else {}))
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
    upsert_lead_session(tenant=tenant, lead_id=sid, phone="+" + sender, session_id=sid)
    log_message(tenant=tenant, channel="whatsapp", direction="inbound", session_id=sid,
                text=text, lead_id=sid, message_id=mid)
    generated_at = time.monotonic()
    try:
        metadata = {"source": source, "wa_id": sender}
        if ticket is not None:
            metadata["takeover"] = ticket
        if voice:
            metadata["input_method"] = "voice"
        if source == "cloud":
            metadata["phone_number_id"] = event.get("metadata", {}).get("phone_number_id")
        result = c.handler.handle(text, tenant=tenant, session_id=sid, channel="whatsapp",
                                  metadata=metadata)
        if isinstance(result, dict) and result.get("intent") == staff_takeover.HANDLING:
            return None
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
        if (result.get('intent') in {'human_handoff', 'handoff', 'complaint'}
                or (isinstance(result.get('agent'), dict) and result['agent'].get('next_action') == 'request_handoff')):
            try:
                from service import live_ring
                live_ring.ring(
                    tenant,
                    channel='whatsapp',
                    caller=sid or '',
                    summary=(text or '')[:160],
                    dial_state='dashboard_only',
                    action_section='conversations',
                    reference=sid or mid,
                )
            except Exception:
                pass
    reply = whatsapp_text(result, c.storage, tenant, question=text)
    drafted_at = time.monotonic()
    audit = dict(intent=str(result.get("intent", "unknown")),
                fallback=any(result.get(key) is True for key in ('fallback','is_fallback','did_fallback')) or result.get('intent') in {'system_no_results','system_clarify','unknown','fallback','default','clarify','needs_clarification','no_match','system_fallback'},
                products=matched_products(result),
                offers=shown_offers(result))
    facts = result.get('facts') or {}
    origin = facts.get('source') if isinstance(facts, dict) else None
    category = origin if origin in ('current_platform_plans', 'approved_navigation') else 'assistant'
    intent = result.get('intent')
    _TRACE.info("WA stage=draft_prepared source=%s intent=%s action=%s trace_id=%s inbound_ms=%d generation_ms=%d save_ms=%d",
                category, intent if intent in ('faq','grounded_answer','store_info','greeting') else 'other',
                'link' if 'https://' in reply else 'none', activity_trace_key(tenant, 'whatsapp', mid),
                (generated_at-saved_at)*1000, (drafted_at-generated_at)*1000, (time.monotonic()-drafted_at)*1000)
    return _Draft(reply, audit)


def _process(c, event, source):
    import time
    from functools import partial
    from connectors.whatsapp import DeliveryError
    from service import channel_delivery as policy, customer_message_limits as limits
    from service.channel_activity import record
    from service.channel_controls import enabled
    from service.subscriptions import whatsapp_enabled
    from service.tenant_access import activation, notice_due, unavailable_notice
    from service.service_controls import blocked
    from service.plan_usage import use_resource

    started = time.time()
    tenant = c.settings.BUSINESS_KEY

    def available():
        return activation(tenant)['active'] and not blocked(tenant, 'whatsapp')

    def connected():
        return enabled(c.storage, tenant, 'whatsapp')

    if not event and (not available() or not whatsapp_enabled(tenant)):
        return ''
    text, sender = _validate_event(event, source)
    raw = event['raw']
    mid = raw['id'] if source == 'cloud' else raw['MessageSid']
    phone_id = event['metadata'].get('phone_number_id') if source == 'cloud' else raw.get('To')
    stamp = float(raw['timestamp']) if source == 'cloud' and 'timestamp' in raw else started
    trace_id = activity_trace_key(tenant, 'whatsapp', mid)
    note = partial(record, tenant, 'whatsapp', mid, account=phone_id or source)
    note('received', 'verified', 'routed')
    trace_event("whatsapp", "routed", "matched", source=source, trace_id=trace_id)
    binding = hashlib.sha256(json.dumps([phone_id, sender, mid]).encode()).hexdigest()
    key = tenant, source, mid
    state, pending, lease = webhook_inbox.reserve_delivery(*key, binding)
    if state == 'mismatch':
        abort(503, description='whatsapp_delivery_mismatch')
    if state == 'uncertain':
        note('uncertain', reason='provider_unknown')
        return ''
    if state in ('busy', 'done'):
        note('duplicate')
        trace_event('whatsapp', 'skipped', 'duplicate', source=source, trace_id=trace_id,
                    reason='still_processing' if state == 'busy' else 'already_processed')
        if state == 'busy':
            abort(503, description='message_processing')
        if (source == 'twilio' and pending.get('reply') and available() and connected()
                and whatsapp_enabled(tenant) and not policy.held(tenant, 'whatsapp', sender)
                and not staff_takeover.snapshot(tenant, 'whatsapp', 'wa:' + sender).held
                and _current_links(c, pending['reply'])):
            return pending['reply']
        return ''

    check = partial(webhook_inbox.checkpoint, *key, lease)
    base = {'binding': binding}
    def stop(reason):
        check('done', base)
        note('blocked', reason=reason)
        trace_event('whatsapp', 'skipped', 'blocked', source=source, trace_id=trace_id, reason=reason)
        return ''

    sid = 'wa:' + sender
    ticket = staff_takeover.Hold()

    def taken():
        return staff_takeover.interrupted(tenant, 'whatsapp', sid, ticket)

    def for_team(sent=''):
        """Finish without a further AI reply because a person has this chat."""
        _save_for_team(c, event, source, sent)
        check('done', base)
        note('handoff')
        trace_event('whatsapp', 'skipped', 'staff_handling', source=source, trace_id=trace_id)
        return ''

    command = text.strip().lower().rstrip('.!')
    if command in _OPT_OUT or command == 'start':
        resume = command == 'start'
        if resume and started - stamp >= 86400:
            return stop('delivery_window_closed')
        policy.preference(tenant, 'whatsapp', sender, resume=resume, stamp=stamp)
        return stop('opted_in' if resume else 'opt_out')
    if started - stamp >= 86400:
        return stop('delivery_window_closed')
    if policy.held(tenant, 'whatsapp', sender):
        return stop('opt_out')
    if not connected():
        return stop('channel_disabled')
    unavailable = not available()
    if not unavailable and not whatsapp_enabled(tenant):
        return stop('channel_not_entitled')
    # Meta's reply window is counted from here, so staff know how long they have.
    staff_takeover.note_inbound(tenant, sid, stamp, {
        'source': source, 'number': str(phone_id or ''), 'account': str(raw.get('AccountSid') or '') if source == 'twilio' else ''})
    ticket = staff_takeover.snapshot(tenant, 'whatsapp', sid)
    audit = pending.get('audit', {})
    attempt = pending.get('attempt', 0) + 1
    try:
        if unavailable:
            note('blocked', reason='workspace_unavailable')
            if pending.get('reply'):
                return stop('workspace_unavailable')
            reply = unavailable_notice(c.business_profile) if notice_due(tenant, sender) else ''
        elif ticket.held:
            return for_team()
        elif pending.get('reply'):
            reply = pending['reply']
            if not _current_links(c, reply):
                return stop('channel_route_changed')
        elif not limits.allow(tenant, 'whatsapp', [(limits.subject('whatsapp', sender), 1)]):
            note('blocked', reason='customer_daily_limit')
            reply = (message_reply(limits.limit_reached_notice(c.business_profile))
                     if notice_due(tenant, 'message-limit:' + sender) else '')
        elif not use_resource(tenant, 'whatsapp_messages', source + ':' + mid):
            return stop('workspace_message_limit')
        elif event.get('unsupported'):
            reply = message_reply("I can't open that attachment here. Please send your question as text.")
        else:
            if source == 'cloud':
                show_typing(event, settings=replace(c.settings, WHATSAPP_PHONE_ID=phone_id))
            draft = _reply(c, event, source, ticket)
            if draft is None or taken():
                return for_team()
            if isinstance(draft, _Draft):
                reply, audit = draft.text, draft.audit
            else:
                reply, audit = draft, {}
            check('processing', {**base, 'reply': reply, 'audit': audit, 'attempt': attempt})
            _TRACE.info('WA stage=draft_saved source=%s trace_id=%s', source, trace_id)
            note('drafted', started=started)
            trace_event("whatsapp", "processed", "generated", source=source, trace_id=trace_id,
                        elapsed_ms=(time.time() - started) * 1000)
        if not reply:
            check('done', base)
            return ''
        if time.time() - stamp >= 86400:
            return stop('delivery_window_closed')
        if not connected():
            return stop('channel_disabled')
        if not unavailable and (not available() or not whatsapp_enabled(tenant)):
            return stop('channel_not_entitled')
        if policy.held(tenant, 'whatsapp', sender):
            return stop('opt_out')
    except Exception as error:
        check('failed' if attempt < 3 else 'done', {**pending, **base, 'attempt': attempt})
        note('attempt_failed', reason='generation_failed')
        log_error(tenant=tenant, channel='whatsapp', session_id='provider',
                  error_code='wa_processing_failure', error_type=type(error).__name__)
        abort(503, description='whatsapp_processing_failed')

    if source == 'cloud':
        from service.whatsapp_message_layout import plan_delivery_parts

        # Keep a single persistent plan under the inbound binding. Never
        # reformat it during replay, or replay an accepted earlier part.
        parts = pending.get('parts') or plan_delivery_parts(reply)
        cursor = pending.get('next_part', 0)
        if not 0 <= cursor < len(parts) or not parts:
            return stop('delivery_layout_invalid')
        data = {**base, 'attempt': attempt, 'reply': reply, 'audit': audit,
                'parts': parts, 'next_part': cursor}
        check('processing', data)
        for index in range(cursor, len(parts)):
            if time.time() - stamp >= 86400:
                return stop('delivery_window_closed')
            if not connected():
                return stop('channel_disabled')
            if not unavailable and (not available() or not whatsapp_enabled(tenant)):
                return stop('channel_not_entitled')
            if policy.held(tenant, 'whatsapp', sender):
                return stop('opt_out')
            if not unavailable and taken():
                return for_team('\n\n'.join(parts[:index]))
            if len(parts) > 1 and not _current_links(c, reply):
                return stop('channel_route_changed')

            # Once dispatching, only an explicit provider rejection can
            # make this ordinal retryable. A lost acknowledgement stops all
            # subsequent parts to avoid repeating or skipping text.
            check('dispatching', data)
            _TRACE.info("WA stage=send_attempt source=cloud trace_id=%s", trace_id)
            sent_at = time.time()
            try:
                provider = send_reply(event, parts[index], settings=replace(c.settings, WHATSAPP_PHONE_ID=phone_id))
            except Exception as error:
                uncertain = not isinstance(error, DeliveryError) or error.uncertain
                retry = not uncertain and isinstance(error, DeliveryError) and error.retry and attempt < 3
                retry_data = {**data, 'retry_at': time.time() + error.delay} if retry else base
                check('failed' if retry else 'uncertain' if uncertain else 'done', retry_data, dispatched=True)
                note('retry_scheduled' if retry else 'uncertain' if uncertain else 'failed', reason='provider_send')
                trace_event('whatsapp', 'failed', 'error', source=source, trace_id=trace_id, reason='provider_send')
                log_error(tenant=tenant, channel='whatsapp', session_id='provider',
                          error_code='wa_processing_failure', error_type=type(error).__name__)
                if retry:
                    abort(503, description='whatsapp_processing_failed')
                return ''
            # Give each provider receipt its own activity record so delivery
            # of one part cannot be mistaken for delivery of the entire reply.
            part_note = note if index == 0 else partial(
                record, tenant, 'whatsapp', f'{mid}:part:{index + 1}', account=phone_id or source)
            part_note('accepted', provider=provider, started=sent_at)
            data = {**data, 'next_part': index + 1}
            last = index + 1 == len(parts)
            check('done' if last else 'processing', base if last else data, dispatched=True)
            trace_event('whatsapp', 'sent', 'accepted', source=source, trace_id=trace_id,
                        reason='retry_reused_reply' if pending.get('reply') else '',
                        elapsed_ms=(time.time() - sent_at) * 1000)
    else:
        if not unavailable and taken():
            return for_team()
        check('done', {**base, 'reply': reply})
        trace_event('whatsapp', 'sent', 'twiml_returned', source=source, trace_id=trace_id)
    if audit:
        sid = 'wa:' + sender
        try:
            log_message(tenant=tenant, channel='whatsapp', direction='outbound', session_id=sid,
                        text=reply, lead_id=sid, message_id=mid + ':out', **audit)
        except Exception:
            note('inbox_failed')
            _TRACE.warning('WA stage=outbound_log outcome=failed trace_id=%s', trace_id)
    return reply


def _current_links(c, reply):
    links = set(re.findall(r'https?://\S+', reply, re.I))
    if not links:
        return True
    from service.channel_intelligence import navigation_targets
    rows = navigation_targets(c.handler.h_v7.request_copy(), c.settings.BUSINESS_KEY)
    from service.conversion_actions import booking_url, team_support_url
    allowed = {row['url'] for row in rows}
    allowed.add(team_support_url(c.storage, c.settings.BUSINESS_KEY))
    allowed.add(booking_url(c.storage, c.settings.BUSINESS_KEY))
    allowed.discard('')
    return links.issubset(allowed)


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
    from werkzeug.exceptions import ServiceUnavailable
    delayed = set()
    for c, event in prepared_events:
        contact = (c.settings.BUSINESS_KEY, event['from'])
        if contact in delayed and event['text'].strip().lower().rstrip('.!') not in _OPT_OUT:
            continue
        try:
            _process(c, event, source)
        except ServiceUnavailable:
            delayed.add(contact)
    if delayed:
        abort(503, description='whatsapp_processing_failed')
    return jsonify(ok=True, events=len(events))


@bp.route("/status", methods=["GET", "POST"])
def whatsapp_status():
    # Preserve callback URL while denying unsigned status submissions.
    if request.method == "GET":
        settings = get_container().settings
        return jsonify(ok=True, integration="whatsapp", configured=bool(
            (provider_enabled(settings, "meta") and has_secret(settings.WHATSAPP_APP_SECRET))
            or (provider_enabled(settings, "twilio") and twilio_token(settings))))
    source = _verify()
    if source == "twilio":
        _record_twilio_status()
    return Response(status=204)


_TWILIO_STATUS = {
    "queued": "sent", "accepted": "sent", "sending": "sent", "sent": "sent",
    "delivered": "delivered", "read": "read",
    "failed": "failed", "undelivered": "failed",
}


def _record_twilio_status():
    """Record a signed Twilio delivery callback on the existing receipt store."""
    if any(len(request.form.getlist(key)) != 1 for key in request.form):
        abort(400)
    sid = request.form.get("MessageSid") or request.form.get("SmsSid")
    raw_status = (request.form.get("MessageStatus") or request.form.get("SmsStatus") or "").strip().lower()
    status = _TWILIO_STATUS.get(raw_status)
    if not isinstance(sid, str) or not sid or not status:
        return
    settings = get_container().settings
    tenant = (recipient_tenant(settings, request.form.get("From"), "twilio")
              or recipient_tenant(settings, request.form.get("To"), "twilio"))
    if not tenant:
        return
    from service.channel_activity import receipt, record
    record(tenant, "whatsapp", sid, "accepted", provider=sid, account=request.form.get("From") or "twilio")
    receipt(tenant, "whatsapp", sid, status)
    trace_event("whatsapp", "delivered", "receipt_recorded", source="twilio", status=status)
