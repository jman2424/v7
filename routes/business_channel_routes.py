"""Signed provider intake. No inbound field can grant a role or select a tenant."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import hmac
import json
import math
import os
import re
from threading import BoundedSemaphore
import time
from time import monotonic

from flask import Blueprint, Response, abort, current_app, g, jsonify, request
from itsdangerous import BadSignature, URLSafeTimedSerializer
from twilio.request_validator import RequestValidator
from twilio.twiml.voice_response import VoiceResponse

from connectors import business_email, phone_draco
from service.channel_activity import key as activity_trace_key, record, record_call, receipt
from service.request_trace import current_request_id, trace_event
from routes import get_container
from service import business_channels as channels, business_operations as operations, channel_worker
from service.phone_courtesy import courtesy, response as courtesy_response
from service.ai_disclosure import PHONE_COURTESY, draco_text, phone_copy, phone_pronunciation, phone_prompt, standard_phone_sentences

bp = Blueprint('business_channels', __name__, url_prefix='/channels')
_SID = re.compile(r'CA[a-fA-F0-9]{32}\Z')
_MAX_CALL_POLLS = 20
_MAX_INLINE_WAIT_MS = 4500
_POLL_WAIT_SECONDS = 5.0
_ACK_AFTER_SECONDS = 2.6
# Stay inside Twilio's 15-second response limit even after a held model poll.
_WEBHOOK_AUDIO_SECONDS = 10.5
_AUDIO_WAIT_SECONDS = 3.0
_PROMPT_SECONDS = 4.0
# Held callbacks occupy web threads. Leave at least half for other channels.
_WAIT_SLOTS = BoundedSemaphore(max(1, int(os.getenv('WEB_THREADS', '8')) // 2))


def _phone_inline_wait_seconds() -> float:
    """Bounded in-request wait before Twilio <Pause><Redirect> polling.

    Defaults to 3600ms in production so fast grounded turns answer in a single
    webhook without filler speech or a redirect round-trip, and 0ms during unit
    tests unless V7_PHONE_INLINE_WAIT_MS is set.
    """
    raw = os.getenv('V7_PHONE_INLINE_WAIT_MS')
    if raw is None:
        default_ms = 0 if current_app.testing else 3600
    else:
        try:
            default_ms = int(raw.strip())
        except ValueError:
            default_ms = 0
    clamped = max(0, min(_MAX_INLINE_WAIT_MS, default_ms))
    return clamped / 1000.0


def _wake_phone(tenant):
    """Prioritize the active calling tenant while tolerating zero-arg test stubs."""
    try:
        channel_worker.wake(tenant=tenant, lane='phone')
    except TypeError:
        channel_worker.wake()


def _wait_for_reply(call, job, seconds):
    """Hold this callback until the reply is ready. Returns (latest job, whether it waited)."""
    if seconds <= 0 or job['state'] not in {'queued', 'processing'} or not _WAIT_SLOTS.acquire(blocking=False):
        _wake_phone(call.tenant)
        return job, False
    waiter = None
    try:
        waiter = channel_worker.register_job_waiter(job['id'])
        _wake_phone(call.tenant)
        if waiter is None:
            return job, False
        # Re-read once after registering so a job that completed before
        # register_job_waiter never pays a lost-wakeup timeout.
        job = operations.get(call.tenant, job['id']) or job
        if job['state'] not in {'queued', 'processing'}:
            return job, True
        deadline = monotonic() + seconds
        while True:
            left = deadline - monotonic()
            slice_seconds = max(0.0, min(0.12, left))
            signalled = waiter.wait(timeout=slice_seconds)
            # A worker in another process cannot signal our local event, so the
            # durable result is checked on every slice.
            job = operations.get(call.tenant, job['id']) or job
            if signalled or job['state'] not in {'queued', 'processing'} or left <= 0.12:
                return job, True
    finally:
        if waiter is not None:
            channel_worker.release_job_waiter(job['id'], waiter)
        _WAIT_SLOTS.release()


# Twilio's generative voices are the most lifelike. They cost more per character
# than the neural ones, so a business can choose the 'standard' voice instead.
_NATURAL_VOICES = {
    'en-gb': 'Polly.Amy-Generative',
    'en-us': 'Polly.Joanna-Generative',
    'en-au': 'Polly.Olivia-Generative',
    'en': 'Polly.Amy-Generative',
    'fr': 'Polly.Lea-Generative',
    'es': 'Polly.Lucia-Generative',
    'de': 'Polly.Vicki-Generative',
}
# Twilio Amazon Polly Neural voices for natural telephony speech per language.
_NEURAL_VOICES = {
    'en-gb': 'Polly.Amy-Neural',
    'en-us': 'Polly.Joanna-Neural',
    'en-au': 'Polly.Olivia-Neural',
    'en': 'Polly.Amy-Neural',
    'fr': 'Polly.Lea-Neural',
    'es': 'Polly.Lucia-Neural',
    'de': 'Polly.Vicki-Neural',
    'ar': 'Polly.Hala-Neural',
}

# Instant spoken shortcuts (avoid LLM round-trips for clear farewells or transfer requests).
_SPOKEN_SEPARATORS = re.compile(r'[\s,!.]+')
_GOODBYE_LEAD_INS = frozenset({
    'ok', 'okay', 'no', 'nope', 'nah', 'all good', 'thank', 'thanks', 'thank you', 'thanks you',
    'cheers', 'great', 'perfect', 'lovely', 'brilliant', 'alright', 'right',
})
_GOODBYE_MAX_WORDS = 6
_SPOKEN_GOODBYE = re.compile(
    r"(?:good ?bye|bye(?: bye| now| for now)?|see you(?: later| soon)?|take care|have a (?:good|nice|great|lovely) (?:day|evening|one)|"
    r"that'?s (?:all|everything)|nothing else|"
    r"no more questions|end (?:the )?call|hang up|au revoir|adi[oó]s|auf wiederh[oö]ren)"
    r"(?: ?(?:thanks?(?: you)?|bye))?",
    re.I,
)
_SPOKEN_HANDOVER = re.compile(
    r"(?:(?:please|can i|could i|can you|could you|i(?:'d| would) like to|i want to|i need to)\s+)?"
    r"(?:please\s+)?(?:(?:speak|talk|connect(?: me)?|put me through|transfer(?: me)?)\s+(?:to\s+)?)?"
    r"(?:a |an |the )?(?:human(?: agent)?|real person|person|someone|somebody|team|staff|agent|"
    r"representative|operator|manager|customer service|customer support)(?:,? please)?[.?!]*",
    re.I,
)
_SPOKEN_HANDOVER_NEGATED = re.compile(
    r"\b(?:don'?t|do not|no need|not|rather not|without)\b.{0,24}\b(?:human|person|someone|somebody|team|staff|manager|transfer)\b",
    re.I,
)
_SPOKEN_HANDOVER_DIRECT = re.compile(
    r"\b(?:(?:speak|talk|connect(?: me)?|put me through|transfer(?: me)?)\s+(?:to|with)\s+"
    r"(?:a |an |the |your )?(?:human(?: agent)?|real person|live person|person|someone|somebody|"
    r"team|manager|staff|operator|representative|reception(?:ist)?|office|desk|owner|advisor))\b",
    re.I,
)
_SPOKEN_HANDOVER_CAPABILITY = re.compile(
    r"^(?:do you|does (?:it|v7|this)|can (?:a |an |your )?(?:human|person|staff|team|receptionist))\b",
    re.I,
)


def _wants_real_person(text: str) -> bool:
    """True when the caller is explicitly asking to speak with a real person now."""
    clean = ' '.join((text or '').strip().split())
    if not clean or _SPOKEN_HANDOVER_NEGATED.search(clean) or _SPOKEN_HANDOVER_CAPABILITY.search(clean):
        return False
    if _SPOKEN_HANDOVER.fullmatch(clean):
        return True
    return len(clean.split()) <= 16 and bool(_SPOKEN_HANDOVER_DIRECT.search(clean))
_ASK_TO_WAIT = re.compile(
    r"(?:please )?(?:(?:hold on|hang on|wait)(?: (?:a|one) (?:second|moment|minute))?|"
    r"(?:(?:give me|just) )?(?:a|one) (?:second|moment|minute)|let me think)(?: please)?"
)
_CHECK_LINE = re.compile(r"(?:(?:hi|hello|hey) )?(?:are you (?:still )?there|can you hear me)|hello")
_REPEAT = re.compile(
    r"(?:(?:sorry|please) )?(?:(?:can|could|would) you )?(?:please )?"
    r"(?:repeat (?:that|it|your last answer)|say (?:that|it) again|one more time)(?: please)?"
)


def _is_spoken_goodbye(text):
    """Step over polite lead-ins once, then match only the short farewell that is left."""
    words = _SPOKEN_SEPARATORS.sub(' ', text).strip().split(' ')
    start = 0
    while start < len(words):
        if len(words) - start <= _GOODBYE_MAX_WORDS and _SPOKEN_GOODBYE.fullmatch(' '.join(words[start:])):
            return True
        if ' '.join(words[start:start + 2]).lower() in _GOODBYE_LEAD_INS:
            start += 2
        elif words[start].lower() in _GOODBYE_LEAD_INS:
            start += 1
        else:
            return False
    return False


def _voice_for(language, style='standard'):
    low = language.strip().lower() if isinstance(language, str) and language else 'en-gb'
    if low == 'en-gb' and style in channels.LOW_COST_VOICES:
        return channels.LOW_COST_VOICES[style]
    for voices in (_NATURAL_VOICES, _NEURAL_VOICES) if style == 'natural' else (_NEURAL_VOICES,):
        voice = voices.get(low) or voices.get(low.split('-', 1)[0])
        if voice:
            return voice
    return 'Polly.Amy-Neural'


def _play(target, clips):
    base = get_container().settings.BASE_URL.rstrip('/')
    for clip in clips:
        target.play(f'{base}/channels/phone/audio?clip={clip}')


def _voice_clips(text, language, *, operation=None, disclosure=None, event='prompt', can_poll=False, waiting_for=None,
                 reusable=False):
    tenant = g.get('phone_tenant')
    if not phone_draco.enabled(tenant, language) or g.get('phone_speech_failed'):
        return None
    limit = _AUDIO_WAIT_SECONDS if operation else _PROMPT_SECONDS
    deadline = min(g.phone_audio_deadline, monotonic() + limit)
    if can_poll and operation:
        deadline = min(deadline, g.get('phone_ack_due', deadline))
    clips = None
    try:
        clips = phone_draco.playback(operation, text, language, tenant, standard_phone_sentences(language),
                                     deadline=deadline, disclosure=disclosure, reusable=reusable)
    except phone_draco.AudioPending:
        if can_poll:
            raise
    except Exception:
        trace_event('phone', 'failed', 'error', source='twilio', reason='speech_unavailable')
    if waiting_for is not None and waiting_for.finished():
        # Omit the waiting message. The signed redirect will recheck the
        # current mode and caller before playing the newly available answer.
        return []
    if not clips:
        g.phone_speech_failed = True
        record_call(tenant, operation or g.phone_sid + ':' + event, 'speech_fallback')
    trace_event('phone', 'sent', 'draco_playback' if clips else 'fallback_playback', source='twilio',
                trace_id=activity_trace_key(tenant, 'phone', operation or g.phone_sid))
    return clips


def _say(target, text, language, *, operation=None, can_poll=False, event='notice', waiting_for=None, reusable=False):
    clips = _voice_clips(draco_text(text, language), language, operation=operation, can_poll=can_poll,
                         event=event, waiting_for=waiting_for, reusable=reusable)
    if clips is not None:
        _play(target, clips)
    else:
        _fallback_say(target, text, language)


def _fallback_say(target, text, language, *, disclosure=False):
    text = phone_pronunciation(text, language)
    style = g.get('phone_voice', 'standard')
    voice = _voice_for(language, style)
    if voice.startswith('Polly.') and style != 'natural' and language.startswith('en'):
        target.say(language=language, voice=voice).prosody(text, rate='110%' if disclosure else '120%')
    else:
        # Generative and Google voices keep their own pace. Speeding up generative ones sounds robotic.
        target.say(text, language=language, voice=voice)


@dataclass(frozen=True)
class _PhoneCall:
    tenant: str
    recipient: str
    sid: str
    source: str

    def proof(self, **state):
        return _phone_signer().dumps({
            'tenant': self.tenant, 'recipient': self.recipient, 'call': self.sid, **state,
        })


def _phone_signer():
    return URLSafeTimedSerializer(current_app.secret_key, salt='v7-phone-turn-v1')


def _ignored_email(reason):
    current_app.logger.info('email_intake outcome=ignored reason=%s request_id=%s', reason, current_request_id())
    trace_event('email', 'skipped', 'ignored', reason=reason)
    return jsonify(ok=True, ignored=True)


@bp.post('/email/webhook')
def email_webhook():
    from service import owner_connections
    linked_tenant, proof = None, None
    if 'link' in request.args:
        try:
            linked_tenant, proof = owner_connections.incoming_email(request.args['link'])
        except ValueError:
            abort(403)
    secret = proof['secret'] if proof else os.getenv('V7_EMAIL_WEBHOOK_SECRET', '')
    if not secret or not (proof or channels.resend_key()):
        abort(503)
    raw = request.get_data()
    if not business_email.verify(raw, request.headers, secret):
        trace_event('email', 'verified', 'rejected', source='resend', reason='signature_rejected', level=30)
        abort(403)
    try:
        event = json.loads(raw)
    except (ValueError, UnicodeError):
        abort(400)
    if not isinstance(event, dict):
        abort(400)
    data = event.get('data')
    if proof and event.get('type') != 'email.received':
        return _ignored_email('unsupported_event_type')
    if event.get('type') in ('email.delivered', 'email.bounced', 'email.failed',
                             'email.complained', 'email.suppressed', 'email.sent') and isinstance(data, dict):
        try:
            sender = business_email._mailbox(data.get('from'))
        except business_email.EmailTransportError:
            return _ignored_email('invalid_sender')
        routes = channels.bindings('email')
        owners = {routes[a] for a, value in channels.email_senders().items() if value == sender and a in routes}
        if len(owners) == 1 and not owner_connections.indexed(next(iter(owners)), 'email'):
            receipt(owners.pop(), 'email', data.get('email_id'), event['type'].split('.')[1])
            trace_event('email', 'delivered', 'receipt_recorded', source='resend', status=event['type'].split('.')[1])
        return jsonify(ok=True)
    if event.get('type') not in {'email.received', 'inbox.email.received'}:
        return _ignored_email('unsupported_event_type')
    data = event.get('data')
    if (not isinstance(data, dict) or not isinstance(data.get('email_id'), str)
            or not channels.UUID.fullmatch(data['email_id'])):
        abort(400)
    metadata, extras = data, {}
    inbox_recipient = None
    if event['type'] == 'inbox.email.received':
        if any(not isinstance(data.get(key), str) or not channels.UUID.fullmatch(data[key])
               for key in ('inbox_id', 'thread_id')):
            abort(400)
        inbox_recipient = channels.inbox_bindings().get(data['inbox_id'])
        metadata = data.get('email')
        thread = data.get('thread')
        if not inbox_recipient:
            return _ignored_email('mailbox_not_connected')
        if not isinstance(metadata, dict) or metadata.get('id') != data['email_id']:
            return _ignored_email('email_metadata_unavailable')
        if metadata.get('direction') != 'inbound':
            return _ignored_email('not_inbound')
        if isinstance(thread, dict) and thread.get('folder') == 'spam':
            return _ignored_email('spam_folder')
        extras = {'inbox_id': data['inbox_id'], 'thread_id': data['thread_id']}
    try:
        sender, recipients = business_email.envelope(metadata)
    except business_email.EmailTransportError:
        abort(400)
    routes = channels.bindings('email')
    matched = [(recipient, routes[recipient]) for recipient in recipients if recipient in routes]
    # A multi-tenant email cannot inherit one tenant's context by list order.
    if len(matched) != 1:
        return _ignored_email('ambiguous_recipient' if matched else 'unknown_recipient')
    recipient, tenant = matched[0]
    if proof:
        if linked_tenant != tenant or proof['recipient'] != recipient:
            return _ignored_email('mailbox_route_mismatch')
        extras['provider_connection'] = proof['generation']
    elif owner_connections.indexed(tenant, 'email'):
        return _ignored_email('mailbox_route_mismatch')
    if (inbox_recipient and inbox_recipient != recipient
            or not inbox_recipient and recipient in channels.inbox_bindings().values()):
        # Subscribe to the Inbox event for configured inboxes, never both
        # delivery products for one address, even if provider IDs differ.
        return _ignored_email('mailbox_route_mismatch')
    container = get_container()
    if not container.storage.tenant_exists(tenant):
        return _ignored_email('workspace_not_found')
    if not channels.active(container.storage, tenant, 'email'):
        record(tenant, 'email', data['email_id'], 'verified','routed','blocked',reason='channel_disabled',account=recipient)
        return _ignored_email('email_channel_disabled')
    if inbox_recipient and isinstance(data.get('thread'), dict) and data['thread'].get('folder') == 'trash':
        if not operations.previously_trashed(tenant, data['inbox_id'], data['thread_id']):
            return _ignored_email('trashed_thread')
        extras['restore_thread'] = True
    config = channels.settings(container.storage, tenant)['email']
    sending_address = channels.email_senders().get(recipient)
    if not sending_address:
        abort(503)
    conversation_key = (f"{data['inbox_id']}:{data['thread_id']}:{sender}"
                        if inbox_recipient else data['email_id'])
    try:
        job, created = operations.enqueue(tenant, 'email', data['email_id'],
            'email:'+hashlib.sha256((tenant+'\0'+conversation_key).encode()).hexdigest(), sender,
            {'email_id': data['email_id'], 'recipient': recipient, 'sending_address': sending_address,
             'mode_at_intake': config['mode'], 'origin_request_id': current_request_id(), **extras},
            daily_limit=config['daily_limit'])
    except ValueError as exc:
        if str(exc) in {'channel_daily_limit', 'channel_sender_limit'}:
            trace_event('email', 'skipped', 'blocked', source='resend', reason=str(exc))
            return jsonify(ok=True, limited=True)
        abort(400)
    record(tenant, 'email', job['id'], *(['received','verified','routed','queued'] if created else ['duplicate']),
           account=recipient)
    trace_id = activity_trace_key(tenant, 'email', job['id'])
    trace_event('email', 'routed' if created else 'skipped', 'queued' if created else 'duplicate',
                source='resend', trace_id=trace_id, reason='' if created else 'duplicate_event')
    current_app.logger.info('email_intake outcome=%s request_id=%s trace_id=%s',
                            'queued' if created else 'duplicate_event', current_request_id(), trace_id)
    channel_worker.wake()
    return jsonify(ok=True, queued=created, reference=job['id'])


def _phone_context():
    g.phone_audio_deadline = monotonic() + _WEBHOOK_AUDIO_SECONDS
    g.phone_speech_failed = False
    container = get_container()
    token, account = os.getenv('V7_PHONE_AUTH_TOKEN', ''), os.getenv('V7_PHONE_ACCOUNT_SID', '')
    bindings = channels.bindings('phone')
    if request.mimetype == 'application/x-www-form-urlencoded':
        from service import owner_connections
        target = request.form.get('To', '')
        owner = bindings.get(target)
        try:
            linked = owner_connections.credentials(owner, 'phone', target) if owner else None
        except ValueError:
            abort(403)
        if linked:
            token, account = linked['token'], linked['account']
    if not token or not account or not bindings:
        abort(503)
    if request.mimetype != 'application/x-www-form-urlencoded':
        abort(415)
    if any(len(request.form.getlist(key)) != 1 for key in request.form):
        abort(400)
    url = container.settings.BASE_URL.rstrip('/') + request.full_path.rstrip('?')
    if not RequestValidator(token).validate(url, request.form, request.headers.get('X-Twilio-Signature', '')):
        trace_event('phone', 'verified', 'rejected', source='twilio', reason='signature_rejected', level=30)
        abort(403)
    if not hmac.compare_digest(account, request.form.get('AccountSid', '')):
        trace_event('phone', 'verified', 'rejected', source='twilio', reason='account_sid_mismatch', level=30)
        abort(403)
    if request.form.get('Direction') != 'inbound':
        trace_event('phone', 'verified', 'rejected', source='twilio', reason='non_inbound_direction', level=30)
        abort(403)
    called, call = request.form.get('To', ''), request.form.get('CallSid', '')
    tenant = bindings.get(called)
    if not tenant or not _SID.fullmatch(call) or not container.storage.tenant_exists(tenant):
        trace_event('phone', 'routed', 'rejected', source='twilio', reason='recipient_unassigned', level=30)
        abort(403)
    source = request.form.get('From', '')
    if not channels.PHONE.fullmatch(source):
        source = 'anonymous'
    from service.tenant_access import activation, unavailable_notice
    from service.service_controls import blocked
    if not activation(tenant)['active'] or blocked(tenant, 'phone'):
        trace_event('phone', 'skipped', 'blocked', source='twilio', reason='workspace_unavailable')
        record_call(tenant, call, 'ended_unavailable')
        # A verified call to an unpaid or paused business hears how to reach it; no AI runs.
        response = VoiceResponse()
        _fallback_say(response, unavailable_notice(container.for_tenant(tenant).business_profile), 'en-GB')
        response.hangup()
        abort(_xml(response))
    config = channels.settings(container.storage, tenant)['phone']
    if not channels.active(container.storage, tenant, 'phone', current=config):
        trace_event('phone', 'skipped', 'blocked', source='twilio', reason='channel_disabled')
        abort(503)
    g.phone_settings = config
    g.phone_voice = g.phone_settings['voice']
    phone_draco.choose(tenant, config['draco'])
    g.phone_sid, g.phone_tenant = call, tenant
    return container, _PhoneCall(tenant, called, call, source)


def _xml(response):
    return Response(str(response), content_type='application/xml; charset=utf-8')


def _gather(response, call, turn, language, prompt, *, call_mode, silence=0, handoff=False, unclear=0,
            callback=None, repairs=0, thanked=False, hold=False, previous=None, playback=None, disclosure=None, can_poll=False,
            reusable=False):
    proof = call.proof(turn=turn, call_mode=call_mode, silence=silence, handoff=handoff, unclear=unclear,
                       repairs=repairs,
                       **({'previous': previous} if previous else {}),
                       **({'thanked': True} if thanked else {}),
                       **({'callback':callback} if callback else {}))
    hints = None
    if language == 'en-GB' and call_mode == 'automatic' and not handoff:
        hints = 'monthly pricing,per month,opening hours,customer service'
        if call.tenant == getattr(get_container().settings, 'PLATFORM_MARKETING_TENANT', ''):
            hints += ',Vertex Seven,V Seven,WhatsApp,missed calls,quid a month,staff accounts,AI credits,email sending limit,Instagram'
    # Twilio does not support speechTimeout="auto" with a speech model (error 13335).
    # Answer quickly after a question; leave room for pauses in numbers and messages.
    pause = 3 if handoff or call_mode == 'review' else 2 if callback or unclear or hold or silence else 1
    # The telephone model covers English, French and Spanish, not German.
    model = ({'speech_model': 'default'} if language.startswith('de')
             else {'speech_model': 'phone_call', 'enhanced': True})
    spoken = draco_text(prompt, language) if previous else phone_pronunciation(prompt, language)
    clips = _voice_clips(spoken, language, operation=playback, disclosure=disclosure,
                         event='prompt:' + str(turn), can_poll=can_poll, reusable=reusable)
    if disclosure:
        # The notice must finish before interruptible playback starts.
        if clips and len(clips) == 2:
            _play(response, clips[:1])
            clips = clips[1:]
        else:
            clips = None
            _fallback_say(response, disclosure, language, disclosure=True)
    gather = response.gather(input='speech dtmf', action='/channels/phone/turn?token='+proof,
                             method='POST', language=language, **model,
                             hints=hints, speech_timeout=str(pause), timeout=20 if hold else 12 if silence else 8,
                             num_digits=1, action_on_empty_result=True)
    if clips:
        _play(gather, clips)
    else:
        _fallback_say(gather, prompt, language)
    # Empty input also posts to the signed action. Only that handler decides when to close.


@bp.get('/phone/audio')
def phone_audio():
    ids = request.args.getlist('clip')
    audio = phone_draco.read_clip(ids[0]) if len(ids) == 1 else None
    if audio is None:
        abort(404)
    return Response(audio, content_type='audio/mpeg', headers={
        'Cache-Control': 'private, no-store',
        'X-Content-Type-Options': 'nosniff',
    })


@bp.post('/phone/incoming')
def phone_incoming():
    container, call = _phone_context()
    config = g.phone_settings
    record_call(call.tenant, call.sid, 'started')
    trace_event('phone', 'received', 'opening_prompt', source='twilio',
                trace_id=activity_trace_key(call.tenant, 'phone', call.sid))
    response = VoiceResponse()
    language = config['language']
    prompt = phone_copy(language, 'message' if config['mode'] == 'review' else 'question',
                        handover=bool(_primary_transfer_number(config, call)[0]))
    _gather(response, call, 1, language, prompt, call_mode=config['mode'],
            disclosure=phone_copy(language, config['mode']))
    return _xml(response)


@bp.post('/phone/status')
def phone_status():
    from service.phone_quality import provider_status
    _, call = _phone_context()
    provider_status(call.tenant, call.sid, request.form.get('CallStatus'))
    return Response(status=204)


def _proof(call):
    tokens = request.args.getlist('token')
    if len(tokens) != 1:
        abort(403)
    try:
        proof = _phone_signer().loads(tokens[0], max_age=1800)
    except BadSignature:
        abort(403)
    # Existing signed continuations remain valid during a rolling release.
    if (not isinstance(proof, dict) or proof.get('tenant') != call.tenant or proof.get('call') != call.sid
            or proof.get('recipient', call.recipient) != call.recipient):
        abort(403)
    return proof


def _record_end(reason):
    record_call(g.phone_tenant, g.phone_sid, 'ended_' + reason)
    trace_event('phone', 'sent', 'call_ended', source='twilio', reason=reason,
                trace_id=activity_trace_key(g.phone_tenant, 'phone', g.phone_sid))


def _end_call(response, language, key, *, reason=None):
    _record_end(reason or key)
    _say(response, phone_copy(language, key), language)
    response.hangup()
    return _xml(response)


def _offers_callback(container, call):
    from service import agent_modules
    try:
        return agent_modules.effective_actions(container.storage, call.tenant)['callback']['enabled']
    except Exception:
        # An unavailable optional action must not disconnect a caller in review recovery.
        return False


def _reply_to_phone_job(response, call, job, turn, config, *, polls=0, waited=False, acknowledged=False):
    language, mode = config['language'], config['mode']
    if not job or job['state'] == 'expired':
        return _end_call(response, language, 'unavailable')

    payload = job['payload']
    automatic_intake = payload.get('mode_at_intake') == 'automatic'
    pending = job['state'] in {'queued', 'processing'}
    mode_changed = automatic_intake and mode == 'review'
    remaining = operations.PHONE_REPLY_WINDOW - (time.time() - job['created'])
    timed_out = pending and automatic_intake and (polls >= _MAX_CALL_POLLS or remaining <= 0)
    def review_notice():
        record(call.tenant, 'phone', job['id'], 'needs_review', call_milestone=(call.sid, 'deferred'),
               reason=reason if mode_changed or timed_out else job['error_code'])
        if automatic_intake and mode == 'automatic' and turn < config['turn_limit']:
            next_step = phone_copy(language, 'anything_else')
            if language == 'en-GB' and _offers_callback(get_container(), call):
                next_step = PHONE_COURTESY['callback_offer']
            _gather(response, call, turn+1, language, phone_copy(language, 'followup')+' '+next_step,
                    call_mode='automatic')
            return _xml(response)
        return _end_call(response, language, 'followup')

    if mode_changed or timed_out:
        reason = 'call_review_mode_changed' if mode_changed else 'call_reply_timed_out'
        if operations.expire_call_turn(call.tenant, job['id'], reason=reason):
            if timed_out and _automatic_transfer(config, call):
                return _hand_over(response, call, turn, config, mode, after_question=True)
            return review_notice()
        # Generation or a manual review may have won the race with deferral.
        job = operations.get(call.tenant, job['id'])
        if not job or job['state'] == 'expired':
            return _end_call(response, language, 'unavailable')
        payload = job['payload']
        pending = job['state'] in {'queued', 'processing'}

    if (job['state'] == 'completed' and job['reply'] and not job['error_code']
            and mode == 'automatic' and automatic_intake and payload.get('phone_reply_verified') is True):
        can_poll = polls < _MAX_CALL_POLLS and remaining > 0
        if can_poll and not acknowledged:
            # Count time already spent waiting for the answer. Don't add a
            # second full wait for speech before the caller hears anything.
            age = max(0, operations.PHONE_REPLY_WINDOW - remaining)
            g.phone_ack_due = monotonic() + max(0.20, _ACK_AFTER_SECONDS - age)
        # Only wording the business already publishes may keep its speech for the next caller.
        reusable = payload.get('phone_public_reply') is True
        try:
            if turn < config['turn_limit']:
                prompt = phone_prompt(job['reply'], turn, config)
                _gather(response, call, turn+1, language, prompt, call_mode='automatic',
                        previous=job['id'], playback=job['id'], can_poll=can_poll, reusable=reusable)
            else:
                _say(response, job['reply'], language, operation=job['id'], can_poll=can_poll, reusable=reusable)
        except phone_draco.AudioPending as pending_audio:
            # Do not mark this as played or re-run inference. The signed poll
            # rechecks current mode and supersession before serving the clip.
            trace_event('phone', 'processed', 'speech_pending', source='twilio',
                        trace_id=activity_trace_key(call.tenant, 'phone', job['id']))
            if not acknowledged:
                _say(response, phone_copy(language, 'checking'), language, event='checking:' + str(turn),
                     waiting_for=pending_audio)
            token = call.proof(job=job['id'], turn=turn, poll=polls+1, acknowledged=True)
            response.redirect('/channels/phone/poll?token='+token, method='POST')
            return _xml(response)
        record(call.tenant, 'phone', job['id'], 'answer_ready', 'playback_requested', started=job['created'],
               timings={'answer_ready': (job['created'], job['updated'])},
               call_milestone=(call.sid, 'answered'))
        trace_event('phone', 'sent', 'playback_requested', source='twilio',
                    trace_id=activity_trace_key(call.tenant, 'phone', job['id']),
                    elapsed_ms=(time.time() - job['created']) * 1000)
        if turn < config['turn_limit']:
            return _xml(response)
        return _end_call(response, language, 'end', reason='turn_limit')

    if pending and automatic_intake and mode == 'automatic' and not timed_out:
        if not acknowledged and operations.PHONE_REPLY_WINDOW - remaining >= _ACK_AFTER_SECONDS:
            # Use the same voice for the wait cue, once per turn.
            _say(response, phone_copy(language, 'checking'), language, event='checking:' + str(turn))
            acknowledged = True
        elif not waited:
            # The next callback holds until the reply is ready. Only pause when none could wait.
            response.pause(length=min(1 if polls < 3 else 2, max(1, math.ceil(remaining))))
        token = call.proof(job=job['id'], turn=turn, poll=polls+1, acknowledged=acknowledged)
        response.redirect('/channels/phone/poll?token='+token, method='POST')
        return _xml(response)

    if not automatic_intake and (pending or job['state'] == 'needs_review'):
        record_call(call.tenant, call.sid, 'message_saved')
        if mode == 'automatic' and payload.get('resume_after_unclear') is True and turn < config['turn_limit']:
            _gather(response, call, turn+1, language,
                    phone_copy(language, 'saved')+' '+phone_copy(language, 'try_again'), call_mode=mode)
            return _xml(response)
        return _end_call(response, language, 'saved')
    if job['state'] == 'needs_review':
        if (automatic_intake and _automatic_transfer(config, call)
                and job['error_code'] in {'call_followup_required', 'call_reply_timed_out', 'channel_processing_failed',
                                          'channel_invalid_answer', 'channel_unapproved_link', 'channel_answer_too_long'}):
            return _hand_over(response, call, turn, config, mode, after_question=True)
        return review_notice()
    return _end_call(response, language, 'unavailable')


def _repeat_reply(call, turn, language, previous):
    """Repeat only the verified answer immediately preceding this signed turn."""
    if not previous or turn < 2:
        return None
    job = operations.get(call.tenant, previous)
    if (not job or job['state'] != 'completed' or job['error_code'] or job['channel'] != 'phone'
            or job['conversation_id'] != 'phone:'+call.sid or job['source_address'] != call.source):
        return None
    payload = job['payload']
    if (payload.get('recipient') != call.recipient or payload.get('call') != call.sid
            or payload.get('turn') != turn-1 or payload.get('language') != language
            or payload.get('mode_at_intake') != 'automatic' or payload.get('phone_reply_verified') is not True
            or operations.phone_turn_superseded(call.tenant, job)):
        return None
    return job['reply']


@bp.post('/phone/turn')
def phone_turn():
    turn_started = time.time()
    container, call = _phone_context()
    routed = time.time()
    proof = _proof(call)
    turn, text = proof.get('turn'), request.form.get('SpeechResult', '').strip()
    silence, handoff = proof.get('silence', 0), proof.get('handoff', False)
    unclear = proof.get('unclear', 0)
    repairs = proof.get('repairs', 0)
    confidence = request.form.get('Confidence', '')
    # Optional provider signal, never proof of identity or business correctness.
    # Missing scores are supported; malformed/non-finite scores fail closed.
    score = None
    if confidence:
        try:
            if len(confidence) > 24:
                raise ValueError
            score = float(confidence)
            if not math.isfinite(score) or not 0 <= score <= 1:
                raise ValueError
        except ValueError:
            abort(400)
    digits = request.form.get('Digits', '')
    if (type(turn) is not int or not 1 <= turn <= channels.MAX_CALL_TURNS or len(text) > 4000 or '\x00' in text
            or type(silence) is not int or not 0 <= silence <= 2 or type(handoff) is not bool
            or type(repairs) is not int or not 0 <= repairs <= 2
            or type(unclear) is not int or not 0 <= unclear <= 2
            or digits and text):
        abort(400)
    config = g.phone_settings
    # A legacy turn proof cannot establish that the caller heard the automatic-mode notice.
    call_mode = proof.get('call_mode', 'review')
    if call_mode not in ('automatic', 'review'):
        abort(400)
    response = VoiceResponse()
    language = config['language']
    if turn > config['turn_limit']:
        return _end_call(response, language, 'end', reason='turn_limit')
    if digits == '9':
        return _end_call(response, language, 'goodbye')
    offer = bool(_primary_transfer_number(config, call)[0]) and not handoff
    automatic = not handoff and call_mode == config['mode'] == 'automatic'
    if digits == '0' and offer:
        return _hand_over(response, call, turn, config, call_mode)
    if digits == '0' and not handoff:
        _ring_dashboard(call, summary='Caller pressed 0 to speak with a real person.', dial_state='dashboard_only',
                        reference=call.sid)
        _gather(response, call, turn, language, phone_copy(language, 'message'), call_mode=call_mode, handoff=True)
        return _xml(response)
    if automatic and language == 'en-GB' and not digits and text:
        from service import phone_callback, agent_modules
        ref = proof.get('callback')
        if ref or phone_callback.is_request(text):
            try:
                if agent_modules.effective_actions(container.storage, call.tenant)['callback']['enabled']:
                    next_step = phone_callback.step(container, call, turn, text, ref, config,
                                                    not text or (score is not None and score < 0.8))
                    if not next_step:
                        return Response(status=204)
                    callback, prompt, used_turn = next_step
                    if callback:
                        _gather(response, call, turn, language, prompt, call_mode=call_mode, callback=callback)
                    elif turn + used_turn <= config['turn_limit']:
                        _gather(response, call, turn + used_turn, language,
                                prompt+' '+phone_copy(language, 'anything_else'), call_mode=call_mode)
                    else:
                        _say(response, prompt, language)
                        return _end_call(response, language, 'end', reason='turn_limit')
                    return _xml(response)
                if ref:
                    return _end_call(response, language, 'unavailable')
            except Exception:
                trace_event('phone','failed','error',source='twilio',reason='callback_unavailable')
                if repairs < 2 and turn < config['turn_limit']:
                    # A partial write may already own this operation key. Never retry a lost confirmation.
                    _gather(response, call, turn + 1, language,
                            "I couldn't confirm that callback. Press zero for the team, or ask another question.",
                            call_mode=call_mode, repairs=repairs + 1)
                    return _xml(response)
                return _end_call(response, language, 'unavailable')
    if not text or digits:
        record(call.tenant,'phone',call.sid+':silence:'+str(turn),'verified','empty_speech',account=call.recipient)
        if silence == 0 or (silence == 1 and automatic and (turn > 1 or repairs)):
            key = 'retry' if not silence else 'still_there'
            _gather(response, call, turn, language, phone_copy(language, key, handover=offer),
                    call_mode=call_mode, silence=silence+1, handoff=handoff, unclear=unclear,
                    callback=proof.get('callback'), repairs=repairs, previous=proof.get('previous'))
            return _xml(response)
        return _end_call(response, language, 'silent' if turn == 1 else 'end', reason='silence')
    low_confidence = score is not None and score < (0.65 if language == 'en-GB' else 0.5)
    goodbye = not handoff and call_mode == 'automatic' and _is_spoken_goodbye(text)
    if goodbye and score is not None and score < 0.8:
        low_confidence = True
    if low_confidence and unclear < (2 if automatic else 1):
        record(call.tenant, 'phone', call.sid + ':unclear:' + str(turn), 'clarification_requested')
        _gather(response, call, turn, language, phone_copy(language, 'try_again' if unclear else 'unclear', handover=offer),
                call_mode=call_mode, handoff=handoff, unclear=unclear+1, repairs=repairs, previous=proof.get('previous'))
        return _xml(response)
    if not handoff and call_mode == 'automatic' and not low_confidence:
        if goodbye:
            return _end_call(response, language, 'goodbye')
        if automatic and language.startswith('en') and repairs < 2:
            words = _SPOKEN_SEPARATORS.sub(' ', text.casefold().rstrip('?')).strip()
            hold = bool(_ASK_TO_WAIT.fullmatch(words))
            prompt, thanked = None, proof.get('thanked') is True
            kind = courtesy(text)
            if hold:
                prompt = PHONE_COURTESY['hold']
            elif _CHECK_LINE.fullmatch(words) and (words != 'hello' or turn > 1 or repairs):
                prompt = PHONE_COURTESY['present']
            elif kind == 'repeat' or _REPEAT.fullmatch(words):
                prompt = _repeat_reply(call, turn, language, proof.get('previous'))
                if not prompt:
                    prompt = PHONE_COURTESY['nothing_to_repeat']
            elif kind:
                last = _repeat_reply(call, turn, language, proof.get('previous'))
                line = courtesy_response(
                    kind, asks=not thanked and bool(last and last.rstrip().endswith('?')), thanked=thanked,
                    # V7 asks "Anything else?" after its first answer and after every fixed notice.
                    asked=turn > 1 and (thanked or not last or turn == 2 or turn == config['turn_limit']))
                if line == 'goodbye':
                    if score is None or score >= 0.8:
                        return _end_call(response, language, 'goodbye')
                    line = 'no_problem'  # Never hang up on a guess.
                if line:
                    prompt, thanked = PHONE_COURTESY[line], True
            if prompt:
                _gather(response, call, turn, language, prompt, call_mode=call_mode, repairs=repairs+1,
                        unclear=unclear, hold=hold, thanked=thanked, previous=proof.get('previous'))
                return _xml(response)
        # A support question or a negated phrase must not trigger a transfer.
        if (score is None or score >= 0.8) and _wants_real_person(text):
            if offer:
                return _hand_over(response, call, turn, config, call_mode, caller_note=text)
            _ring_dashboard(call, summary=text[:160], dial_state='dashboard_only', reference=call.sid)
            _gather(response, call, turn, language, phone_copy(language, 'message'), call_mode=call_mode, handoff=True)
            return _xml(response)
    def public_faq():
        try:
            return container.for_tenant(call.tenant).handler.h_v7.request_copy()._optional_faq_rows()
        except Exception:
            # Optional fast path. Leave normal worker validation in charge if unavailable.
            return []

    review = 'review' in (call_mode, config['mode']) or handoff or low_confidence
    try:
        job, created = operations.enqueue(call.tenant, 'phone', call.sid+':'+str(turn), 'phone:'+call.sid, call.source,
            {'recipient': call.recipient, 'call': call.sid, 'turn': turn, 'text': text,
             'language': language,
             'mode_at_intake': 'review' if review else 'automatic',
             'transcript_needs_review': low_confidence,
             **({'resume_after_unclear': True} if low_confidence and automatic else {}),
             'origin_request_id': current_request_id()}, allow_public_answer=True, load_faq=public_faq,
            daily_limit=config['daily_limit'], turn_limit=config['turn_limit'])
    except ValueError as exc:
        code = str(exc)
        if code in {'channel_daily_limit', 'channel_sender_limit', 'call_turn_limit'}:
            return _end_call(response, language, 'limit')
        if code == 'operation_event_conflict':
            abort(403)
        if code == 'operation_too_large':
            return _end_call(response, language, 'unavailable')
        raise
    if not created and (operations.phone_turn_superseded(call.tenant, job) or (
            job['payload'].get('mode_at_intake') == 'automatic' and job['payload'].get('text') != text)):
        return Response(status=204)
    public_answer = created and job['state'] == 'completed'
    record(call.tenant, 'phone', job['id'],
           *(['received','verified','routed','public_answer' if public_answer else 'queued'] if created else ['duplicate']),
           account=call.recipient, started=turn_started,
           timings={'verified': (None,routed), 'routed':(turn_started,routed),
                    'received':(None,turn_started)})
    trace_event('phone', 'routed' if created else 'skipped',
                'public_answer' if public_answer else ('queued' if created else 'duplicate'),
                source='twilio', trace_id=activity_trace_key(call.tenant, 'phone', job['id']),
                elapsed_ms=(time.time() - turn_started) * 1000)
    waited = False
    if job['state'] in {'queued', 'processing'}:
        inline_wait = _phone_inline_wait_seconds() if (not review and config['mode'] == 'automatic') else 0.0
        job, waited = _wait_for_reply(call, job, inline_wait)
        if waited:
            config = channels.settings(container.storage, call.tenant)['phone']
    if waited and operations.phone_turn_superseded(call.tenant, job):
        return Response(status=204)
    if job['payload'].get('resume_after_unclear') and _automatic_transfer(config, call):
        return _hand_over(response, call, turn, config, call_mode, after_question=True)
    return _reply_to_phone_job(response, call, job, turn, config, waited=waited)


def _valid_transfer_number(number, call, *, exclude=()):
    return bool(number and number not in (call.source, call.recipient, *exclude)
                and number not in channels.bindings('phone'))


def _primary_transfer_number(config, call):
    """Return (phone_number, is_backup) picking handover_number first, then backup_number."""
    primary = config.get('handover_number', '')
    if _valid_transfer_number(primary, call):
        return primary, False
    backup = config.get('backup_number', '')
    if _valid_transfer_number(backup, call):
        return backup, True
    return '', False


def _ring_dashboard(call, *, summary='', dial_state='dashboard_only', reference=''):
    try:
        from service import live_ring
        live_ring.ring(
            call.tenant,
            channel='phone',
            caller=call.source,
            summary=summary or 'Caller asked to speak with a real person.',
            dial_state=dial_state,
            action_section='phone_review',
            reference=reference or call.sid,
        )
    except Exception:
        pass


def _automatic_transfer(config, call):
    return config['mode'] == 'automatic' and bool(config.get('auto_transfer')) and bool(_primary_transfer_number(config, call)[0])


def _hand_over(response, call, turn, config, call_mode, *, after_question=False, caller_note=''):
    """Pass the caller to the business's own number (or backup); ring the dashboard immediately."""
    language = config['language']
    target_number, is_backup = _primary_transfer_number(config, call)
    try:
        # Recorded like any call turn, so the daily and per-call limits apply
        # and the owner sees that a caller asked for a person.
        handover, created = operations.enqueue(call.tenant, 'phone', call.sid+':handover', 'phone:'+call.sid, call.source,
            {'recipient': call.recipient, 'call': call.sid, 'turn': turn, 'text': '',
             'language': language, 'mode_at_intake': 'review', 'handover': True},
            daily_limit=config['daily_limit'], turn_limit=config['turn_limit'])
    except ValueError as exc:
        code = str(exc)
        if code in {'channel_daily_limit', 'channel_sender_limit', 'call_turn_limit'}:
            return _end_call(response, language, 'limit')
        if code == 'operation_event_conflict':
            abort(403)
        raise
    if not created and handover['payload'].get('dashboard'):
        return Response(status=204)
    _wake_phone(call.tenant)
    record(call.tenant,'phone',handover['id'],'verified','routed','handoff',account=call.recipient)
    _ring_dashboard(
        call,
        summary=(caller_note[:160] if caller_note else 'Caller asked to speak with a real person.'),
        dial_state='ringing_backup' if is_backup else ('ringing_team' if target_number else 'dashboard_only'),
        reference=handover['id'],
    )
    if not target_number:
        _gather(response, call, turn, language, phone_copy(language, 'message'), call_mode=call_mode, handoff=True)
        return _xml(response)
    _say(response, phone_copy(language, 'connecting', handover=True), language)
    # A failed automatic transfer needs a fresh message key. The original question
    # already owns this turn, and replay protection would discard the message.
    message_turn = min(turn + 1, config['turn_limit']) if after_question else turn
    return _dial_team(response, call, message_turn, call_mode, target_number, backup=is_backup, operation=handover['id'])


def _dial_team(response, call, turn, call_mode, number, *, backup=False, operation=None):
    proof = call.proof(turn=turn, call_mode=call_mode, handover=True, operation=operation, dialed=hashlib.sha256(number.encode()).hexdigest(), backup=backup)
    # No caller ID is set: the team sees the caller's own number. The transfer
    # rings for 20 seconds and a connected call is capped at 15 minutes.
    dial = response.dial(action='/channels/phone/handover?token='+proof, method='POST',
                         timeout=20, time_limit=900, answer_on_bridge=True)
    dial.number(number)
    return _xml(response)


@bp.post('/phone/handover')
def phone_handover():
    """Signed result of a transfer: end a completed call, try backup number, otherwise take a message."""
    container, call = _phone_context()
    proof = _proof(call)
    turn, call_mode = proof.get('turn'), proof.get('call_mode', 'review')
    if (proof.get('handover') is not True or type(turn) is not int or not 1 <= turn <= channels.MAX_CALL_TURNS
            or call_mode not in ('automatic', 'review')):
        abort(403)
    config = g.phone_settings
    language = config['language']
    response = VoiceResponse()
    operation = proof.get('operation')
    dial_status = request.form.get('DialCallStatus', '')
    if operation:
        outcome = 'connected' if dial_status == 'completed' else 'unanswered'
        record(call.tenant, 'phone', operation, ('backup_' if proof.get('backup') else 'team_') + outcome)
    if dial_status == 'completed':
        if operation:
            try:
                from service import live_ring
                live_ring.update_dial_state(call.tenant, operation, 'connected', status='answered')
            except Exception:
                pass
        _record_end('transfer_completed')
        response.hangup()
        return _xml(response)
    backup = config.get('backup_number', '')
    if (dial_status in {'busy', 'no-answer', 'failed', 'canceled'} and not proof.get('backup')
            and proof.get('dialed') == hashlib.sha256(config['handover_number'].encode()).hexdigest()
            and _valid_transfer_number(backup, call, exclude=(config['handover_number'],))):
        if operation:
            try:
                from service import live_ring
                live_ring.update_dial_state(call.tenant, operation, 'ringing_backup')
            except Exception:
                pass
        if language.startswith('en'):
            _say(response, PHONE_COURTESY['backup_line'], language)
        return _dial_team(response, call, turn, call_mode, backup, backup=True, operation=operation)
    if operation:
        try:
            from service import live_ring
            live_ring.update_dial_state(call.tenant, operation, 'missed')
        except Exception:
            pass
    _say(response, phone_copy(language, 'no_answer', handover=True), language)
    _gather(response, call, turn, language, phone_copy(language, 'message'), call_mode=call_mode, handoff=True)
    return _xml(response)


@bp.post('/phone/poll')
def phone_poll():
    container, call = _phone_context()
    proof = _proof(call)
    polls, turn = proof.get('poll'), proof.get('turn')
    if (type(polls) is not int or not 0 <= polls <= _MAX_CALL_POLLS
            or type(turn) is not int or not 1 <= turn <= channels.MAX_CALL_TURNS):
        abort(403)
    try:
        job = operations.get(call.tenant, proof.get('job'))
    except ValueError:
        abort(403)
    if not job or job['conversation_id'] != 'phone:'+call.sid or job['channel'] != 'phone':
        abort(403)
    if job['state'] == 'expired':
        config = g.phone_settings
        return _end_call(VoiceResponse(), config['language'], 'unavailable')
    payload = job['payload']
    if (job['source_address'] != call.source or payload.get('recipient') != call.recipient
            or payload.get('call') != call.sid or payload.get('turn') != turn):
        abort(403)
    config = g.phone_settings
    if operations.phone_turn_superseded(call.tenant, job):
        return Response(status=204)
    waited = False
    if config['mode'] == payload.get('mode_at_intake') == 'automatic' and _phone_inline_wait_seconds() > 0:
        # Never hold past the reply window: the caller is then offered a follow-up.
        remaining = operations.PHONE_REPLY_WINDOW - (time.time() - job['created'])
        job, waited = _wait_for_reply(call, job, min(_POLL_WAIT_SECONDS, remaining))
        # Settings can change while waiting. Never speak under a stale mode.
        config = channels.settings(container.storage, call.tenant)['phone']
    return _reply_to_phone_job(VoiceResponse(), call, job, turn, config, polls=polls, waited=waited,
                               acknowledged=proof.get('acknowledged') is True)
