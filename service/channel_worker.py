"""Durable customer-message jobs, driven in-process or by an explicit worker.

The queue survives restarts. Leases protect concurrent app instances. An
interrupted generation/send goes to review instead of silently repeating spend.
"""
from __future__ import annotations

import atexit
from collections import deque
from functools import lru_cache, partial
import os
import secrets
from threading import Event, Lock, Thread
import time
import re

from connectors import business_email
from service import business_channels as channels, business_operations as operations
from service.ai_disclosure import phone_copy
from service.channel_activity import key as activity_trace_key
from service.channel_intelligence import navigation_targets, needs_team, render_queued_reply
from service.request_trace import trace_event

_lock, _stop = Lock(), Event()
_wake_events = {lane: Event() for lane in ('phone', 'background')}
# Callers wait in silence, so simultaneous calls must not queue behind each other.
# Leases in operations.claim() stop two threads taking the same job.
_LANE_THREADS = {'phone': 3, 'background': 2}
# New work calls wake(), so this only finds expired leases, scheduled retries and
# work queued by another process. Each check costs several database round trips.
_IDLE_SECONDS = 15
_last_checks: dict[str, float] = {}
_threads = {}
_retention_thread = None
_pid = None
_tenant_offsets = {'all': 0, 'phone': 0, 'background': 0}
_priority_tenants: dict[str, deque[str]] = {'all': deque(maxlen=64), 'phone': deque(maxlen=64), 'background': deque(maxlen=64)}
_job_waiters: dict[str, set[Event]] = {}
_MAX_JOB_WAITERS = 256


def register_job_waiter(job_id: str) -> Event | None:
    """Give each callback its own signal, including concurrent provider retries."""
    with _lock:
        if sum(map(len, _job_waiters.values())) >= _MAX_JOB_WAITERS:
            return None  # Only this request falls back to polling.
        signal = Event()
        _job_waiters.setdefault(job_id, set()).add(signal)
        return signal


def notify_job_done(job_id: str) -> None:
    """Wake all callbacks for this job after its result is committed."""
    with _lock:
        signals = _job_waiters.pop(job_id, ())
    for signal in signals:
        signal.set()


def release_job_waiter(job_id: str, signal: Event) -> None:
    """A timed-out retry must not detach another caller from the worker."""
    with _lock:
        signals = _job_waiters.get(job_id)
        if signals:
            signals.discard(signal)
            if not signals:
                del _job_waiters[job_id]


def wake(tenant: str | None = None, lane: str | None = None):
    if tenant:
        targets = (lane,) if lane in _priority_tenants else tuple(_priority_tenants)
        with _lock:
            for key in targets:
                if tenant not in _priority_tenants[key]:
                    _priority_tenants[key].append(tenant)
    if lane in _wake_events:
        _wake_events[lane].set()
    else:
        for signal in _wake_events.values():
            signal.set()


def _wait_for_work(lane, signal):
    """Return when woken, or when no thread in this lane has checked recently."""
    while not _stop.is_set():
        with _lock:
            now = time.monotonic()
            remaining = _last_checks.get(lane, 0) + _IDLE_SECONDS - now
            if remaining <= 0:
                _last_checks[lane] = now  # One thread checks on behalf of the lane.
                return
        if signal.wait(remaining):
            return


def _shutdown():
    _stop.set()
    wake()


def _public_buyer_email(runtime, job, text):
    """Compose only published facts. Mixed or private requests keep the usual review path."""
    from service import business_applications, subscriptions
    from service.buyer_scope import short_buyer_answer
    from service.platform_offer_knowledge import _money, public_plans

    if not subscriptions.internal_business(job['tenant']):
        return None
    payload = job.get('payload', {})
    body = payload.get('text') or text
    subject = payload.get('subject', '')
    if re.search(r'\b(?:account|refund\w*|invoice\w*|chargeback|cancel\w*|password|card|my|our|payment|'
                 r'order|dispute|change|switch|remove|stop|book|quote|approve|upgrade|downgrade)\b',
                 subject + ' ' + body, re.I):
        return None
    if subject and not re.match(r'^\s*re:', subject, re.I):
        # A new subject may carry an independent request. Don't skip it for a canned answer.
        if (subject.casefold().strip(' ?.') not in body.casefold()
                and not re.fullmatch(r'(?:plans?|pricing|memberships?|subscriptions?|enquiry|question|'
                                     r'new enquiry|setup assistance|\(no subject\))', subject.strip(), re.I)):
            return None
    # Do not let the old thread subject replace a correction in the latest body.
    parts = [s.strip() for s in re.split(r'[?\n]+|\band\s+(?=where\b|how\b|what\b)', body, flags=re.I) if s.strip()]
    if not 1 <= len(parts) <= 4:
        return None
    prior = list(job['test_history']) if 'test_history' in job else operations.recent_buyer_questions(job)
    plans = public_plans()
    sections, links = [], []
    for part in parts:
        from service.usage_policy import platform_policy, resolve
        usage = resolve(part, prior, platform_policy())
        match = (usage, '') if usage else short_buyer_answer(part, plans, prior, _money)
        if not match:
            return None
        answer, target = match
        if target:
            if target not in {'platform_apply', 'platform_plans'}:
                return None
            if target == 'platform_apply' and not business_applications.settings(public=True)['intake_enabled']:
                answer = 'Applications are closed right now. Please contact the team about availability.'
            else:
                targets = navigation_targets(runtime.handler.h_v7.request_copy(), job['tenant'])
                url = next((row['url'] for row in targets if row['id'] == target and row.get('enabled', True)), None)
                if not url and target == 'platform_apply':
                    return None
                if url:
                    links.append(url)
        sections.append(answer)
        prior.append(part)
    return '\n\n'.join(dict.fromkeys(sections + links))


def _email_faq_body(runtime, payload, text):
    """Separate a topic label from an exact FAQ. Keep independent requests intact."""
    from service.faq_integrity import exact_routine_answer

    body = payload.get('text') or ''
    if not body or body == text:
        return text
    subject = re.sub(r'^(?:re:\s*)+', '', (payload.get('subject') or '').strip(), flags=re.I)
    # Only descriptive labels can be set aside. Other subjects stay in the
    # combined enquiry, including questions, actions and review-sensitive topics.
    if not re.fullmatch(r'[\w -]{1,80}', subject):
        return text
    words = set(re.findall(r'\w+', subject.casefold()))
    topic = set(re.findall(r'\w+', body.casefold()))
    if words - topic - {'duration', 'time', 'timing', 'times', 'hours', 'information',
                        'info', 'details', 'question', 'enquiry', 'inquiry', 'about', 'quick'}:
        return text
    v7 = getattr(runtime.handler, 'h_v7', None)
    refresh = getattr(v7, 'request_copy', None)
    rows = getattr(refresh() if callable(refresh) else v7, '_optional_faq_rows', None)
    return body if callable(rows) and exact_routine_answer(body, rows) else text


def _matches_public_phone_faq(result, text, public_runtime):
    """Accept a legacy FAQ only when the current public question and answer both match."""
    if (not isinstance(result, dict) or result.get('intent') != 'faq' or result.get('agent')
            or result.get('_phone_needs_human') or result.get('_validated_channel_answer')):
        return False
    from service.faq_integrity import question_key, safe_public_faqs
    faq_rows = getattr(public_runtime(), '_optional_faq_rows', None)
    if not callable(faq_rows):
        return False
    key = question_key(text)
    return any(question_key(row.get('q') or row.get('question')) == key
               and (row.get('a') or row.get('answer')) == result.get('reply')
               for row in safe_public_faqs(faq_rows()))


def _is_current_platform_plan_answer(result):
    """Accept only the deterministic live plan-catalogue answer as verified for phone."""
    return (isinstance(result, dict) and result.get('intent') == 'faq'
            and isinstance(result.get('facts'), dict)
            and result['facts'].get('source') == 'current_platform_plans'
            and not result.get('_phone_needs_human')
            and not (result.get('agent') or {}).get('requested_action'))


def _is_verified_local_phone_answer(result):
    """Promote deterministic local-business answers built strictly from saved tenant facts."""
    if _is_current_platform_plan_answer(result):
        return True
    if (not isinstance(result, dict) or result.get('_phone_needs_human')
            or result.get('_validated_channel_answer') is True
            or (result.get('agent') or {}).get('requested_action')):
        return False
    reply = result.get('reply')
    if not isinstance(reply, str) or not reply.strip():
        return False
    facts = result.get('facts') if isinstance(result.get('facts'), dict) else {}
    source = facts.get('source') if isinstance(facts, dict) else None
    if source in {'owner_faq', 'phone_public_info', 'phone_service_price', 'channel_catalogue_price',
                  'current_platform_plans', 'tenant_public_reply', 'approved_navigation',
                  'vehicle_model_question'}:
        return True
    if (result.get('intent') in {'store_info', 'price_check', 'check_delivery', 'browse_category', 'search_product'}
            and not result.get('agent') and source != 'unconfirmed_service'):
        return True
    return False


def _is_private_account_request(text: str, *, public_direction: bool = False) -> bool:
    """True only for account-specific actions/records, never general how-to or policy questions."""
    from service.phone_general_question import is_general_policy_question

    if is_general_policy_question(text):
        return False
    low = ' '.join(text.casefold().replace('’', "'").split())
    # General how-to / capability / policy questions are safe to answer from saved facts.
    if re.match(r"^(?:how (?:do|can|would) (?:i|we)|can (?:i|we)|is it possible to|"
                r"what(?:'s| is) (?:the|your) (?:process|policy|way) (?:for|to))\s+"
                r"(?:book|schedule|arrange|request|get|pay|cancel|upgrade|downgrade|sign up|subscribe)\b", low):
        if not re.search(r"\b(?:my (?:last|existing|current|monthly|annual)|for me|for us|"
                         r"(?:book|schedule|reserve) (?:it|that|this)|card details|payment details|invoice)\b", low):
            return False
    bespoke_quote = (not public_direction and re.search(r'\bquotes?\b', low)
                     and bool(re.search(r'\b(?:give me|send me|bespoke|custom|for my|exact quote|prepare a quote)\b', low)))
    return bool(bespoke_quote or re.search(
        r"\b(?:refund(?:s| me| my)?|chargebacks?|invoices?|bespoke|payment details|card details|"
        r"(?:my|our) (?:(?:existing|current|last|monthly|annual|yearly|next) )*"
        r"(?:charges?|bill|billing|pricing|price|subscription|plan|payments?|account|order)|"
        r"(?:cancel|upgrade|downgrade|switch) (?:my|our|the|this|it)|"
        r"i want to (?:cancel|refund|upgrade|downgrade)|"
        r"sign (?:me|us) up|subscribe (?:me|us)|"
        r"(?:book|reserve|schedule) (?:it|that|this|one|now|me|us|my|our|an appointment|for me|for us)\b|"
        r"(?:change|update|switch|pay) (?:me|us|my|our)\b|"
        r"(?:am i|are we) (?:paying|charged)|(?:do i|do we) (?:pay|owe))\b",
        low,
    ))


def _answer(container, job, text, *, phone_preview=False):
    tenant, channel = job['tenant'], job['channel']
    runtime = container.for_tenant(tenant)
    if channel == 'email':
        published = _public_buyer_email(runtime, job, text)
        if published:
            return published, True
        text = _email_faq_body(runtime, job.get('payload', {}), text)
    preview = phone_preview or 'test_history' in job
    origin_rid = (job.get('payload') or {}).get('origin_request_id')
    rid = origin_rid if isinstance(origin_rid, str) and len(origin_rid) == 24 else secrets.token_hex(12)
    metadata = {'request_id': rid, 'source': 'console_test' if preview else 'business_channel',
                'preview_channel': channel if preview else None}
    if channel == 'phone' and not preview and 'created' in job:
        if (job.get('payload') or {}).get('clarifying_price'):
            metadata['clarifying_price'] = True
        metadata['phone_created'] = job['created']
        metadata['phone_prior'] = (job.get('payload') or {}).get('phone_prior', {})
    result = runtime.handler.handle(text, tenant=tenant, session_id=job['conversation_id'],
                                    channel='test' if preview else channel, metadata=metadata)

    @lru_cache(maxsize=1)
    def public_runtime():
        # Per-turn snapshot shared by FAQ validation and navigation only.
        original = getattr(runtime.handler, 'h_v7', None)
        refresh = getattr(original, 'request_copy', None)
        return refresh() if callable(refresh) else original

    def targets():
        return navigation_targets(public_runtime(), tenant)

    if channel == 'phone' and _matches_public_phone_faq(result, text, public_runtime):
        result = {**result, '_validated_channel_answer': True}
        if 'payload' in job:
            job['payload']['phone_public_reply'] = True  # The owner's published wording, exactly.
    elif channel == 'phone' and _is_verified_local_phone_answer(result):
        result = {**result, '_validated_channel_answer': True}
        if _is_current_platform_plan_answer(result) and 'payload' in job:
            job['payload']['phone_public_reply'] = True
        if ((result.get('facts') or {}).get('source') == 'current_platform_plans'
                and 'phone_prior' in metadata and 'payload' in job):
            from service.phone_general_question import plan_scope
            # Only process_one's completed, verified reply commits this context.
            job['payload']['phone_scope'] = plan_scope(result['reply'], metadata['phone_prior'])

    public_direction = False
    if (channel == 'phone' and isinstance(result, dict) and result.get('_validated_channel_answer') is True
            and (result.get('facts') or {}).get('source') == 'phone_public_page'):
        from service.phone_general_question import public_page
        page = public_page(text, public_runtime().website_destinations)
        if (page and page[0] == result['reply'] and page[1]['id'] == result['facts'].get('destination')
                and page[1] in targets()):
            public_direction = True
            result = {**result, 'agent': {**(result.get('agent') or {}), 'navigation_ids': [page[1]['id']]}}
        else:
            result = {**result, '_validated_channel_answer': False}

    language = job.get('payload', {}).get('language')
    prompt = phone_copy(language, 'website_pages') if channel == 'phone' else None
    answer, routine = render_queued_reply(result, channel, targets, phone_page_prompt=prompt, language=language)
    if channel == 'phone':
        # A verified generic FAQ is not authority to discuss an individual account.
        sensitive = _is_private_account_request(text, public_direction=public_direction)
        # Only a fixed public prompt may replace an unverified answer.
        # Keep explicit staff requests and protected actions on their normal path.
        agent = result.get('agent') or {}
        unknown = result.get('intent') in ('unknown', 'out_of_scope')
        if (not preview and 'created' in job and isinstance(result.get('intent'), str)
                and not sensitive and not result.get('_phone_needs_human')
                and (unknown or (not routine and not needs_team(result)))
                and not agent.get('requested_action') and agent.get('next_action') != 'request_handoff'
                and not result.get('actions') and not re.search(
                    r'\b(?:human|person|staff|team|agent|operator|manager|callback|call me|complaint|emergency)\b',
                    text, re.I)):
            from service.business_perspective import opening
            job['clarification'] = opening(getattr(public_runtime(), 'sales_context', None)) or (
                "Could you say which product or service you mean and what you'd like to know?")
        return answer, (routine and not sensitive and not result.get('_phone_needs_human')
                        and len(answer) <= 1400 and not needs_team(result))
    if job.get('payload', {}).get('inbox_id'):
        from service.faq_integrity import question_key
        greeting = question_key(job['payload'].get('text') or '').rstrip('!.')
        subject = question_key(job['payload'].get('subject') or '').rstrip('!.')
        greetings = {'hi', 'hello', 'hey', 'good morning', 'good afternoon'}
        if greeting in greetings and subject in greetings | {'', 'no subject', '(no subject)'}:
            return 'Hello! How can we help you?', True
    if result.get('_email_needs_human') or needs_team(result) or result.get('intent') in {'quote', 'book'}:
        return answer, False
    if job.get('payload', {}).get('inbox_id'):
        # Inbox does not attest to sender identity. Only send verbatim public
        # business facts. Never send conversation history or free-form prose.
        if routine and result.get('_validated_channel_answer') and result.get('_public_catalogue_email'):
            return answer, True
        if routine and result.get('_validated_channel_answer') and result.get('_published_email_facts'):
            return render_queued_reply({'reply':result['_published_email_facts'], '_validated_channel_answer':True}, channel, targets)
        from service.faq_integrity import question_key
        body = job['payload'].get('text') or ''
        key = question_key(body)
        cited_key = question_key(result.get('_email_faq_question') or '') if routine else ''
        directory_questions = {'opening hours', 'business hours', 'what are your opening hours',
                               'what are your business hours', 'what time do you open',
                               'what time do you close', 'what is your phone number',
                               'what is your email address', 'what are your contact details'}
        v7 = runtime.handler.h_v7
        if key in directory_questions and callable(getattr(v7, 'directory_answer', None)):
            public = v7.directory_answer(body)
            if public and (routine or (result.get('intent') == 'store_info' and not result.get('agent'))):
                return render_queued_reply({'reply': public, '_validated_channel_answer': True}, channel, targets)
        if routine or (result.get('intent') == 'faq' and not result.get('agent')):
            faq_rows = getattr(v7, '_optional_faq_rows', None)
            for row in faq_rows() if callable(faq_rows) else ():
                public = row.get('a') or row.get('answer')
                if isinstance(public, str) and public.strip() and (
                        question_key(row.get('q') or row.get('question') or '') in {key, cited_key}
                        or (routine and public.strip() == answer.strip())):
                    from service.grounded_statements import brief_email_overview
                    short = brief_email_overview(text, [{'question':row.get('q') or row.get('question'), 'answer':public}])
                    return render_queued_reply({'reply': short or public, '_validated_channel_answer': True}, channel, targets)
        return answer, False
    return answer, routine


def process_one(container, tenant, *, lane='all'):
    from service import channel_delivery as delivery
    job = operations.claim(tenant, lane=lane)
    if job is None:
        return False
    identifier, lease, channel = job['id'], job['lease'], job['channel']
    from service.channel_activity import record
    sending = job['state'] == 'sending'
    started = time.time()
    record(tenant, channel, identifier, 'sending' if sending else 'processing', started=job['updated'])
    timings = {}

    def finish(workspace, operation, token, state, **kwargs):
        if operations.finish(workspace, operation, token, state, **kwargs):
            # The durable answer is ready. Don't make the caller wait for analytics.
            notify_job_done(operation)
            if channel == 'phone' and state == 'completed' and (kwargs.get('payload') or {}).get('phone_reply_verified'):
                from connectors import phone_draco
                from service.ai_disclosure import draco_text, phone_prompt, standard_phone_sentences
                turn = kwargs['payload'].get('turn')
                language = latest['language']
                phone_draco.choose(workspace, latest['draco'])
                if (type(turn) is int and turn < latest['turn_limit']
                        and phone_draco.enabled(workspace, language)):
                    prompt = phone_prompt(kwargs['reply'], turn, latest)
                    phone_draco.prepare(operation, draco_text(prompt, language), language, workspace,
                                        standard_phone_sentences(language),
                                        kwargs['payload'].get('phone_public_reply') is True)
            stages = list(timings)
            if kwargs.get('provider_id'):
                stages.append('receipt_accepted' if kwargs.get('error_code') == 'email_receipt_sent' else 'accepted')
            if state != 'completed' or not kwargs.get('provider_id'):
                stages.append(state)
            record(workspace, channel, operation, *stages, provider=kwargs.get('provider_id'),
                   reason=kwargs.get('error_code'), started=started, timings=timings)
            origin_rid = (job.get('payload') or {}).get('origin_request_id') or ''
            stage_name = 'sent' if kwargs.get('provider_id') else ('failed' if state in {'failed', 'uncertain'} else 'processed')
            trace_event(channel if channel in {'phone', 'email'} else 'worker', stage_name, state,
                        request_id=origin_rid, trace_id=activity_trace_key(workspace, channel, operation),
                        reason=kwargs.get('error_code') or '', elapsed_ms=(time.time() - started) * 1000)

    try:
        if channel == 'workflow':
            finish(tenant, identifier, lease, 'needs_review', error_code='manual_business_action')
            return True
        if not channels.active(container.storage, tenant, channel):
            finish(tenant, identifier, lease, 'needs_review', reply=job['reply'], error_code='channel_disabled')
            return True
        current = channels.settings(container.storage, tenant)[channel]
        payload = job['payload']
        if channels.bindings(channel).get(payload['recipient']) != tenant:
            finish(tenant, identifier, lease, 'needs_review', reply=job['reply'], error_code='channel_route_changed')
            return True
        provider_options = {}
        if channel == 'email':
            from service import owner_connections
            verified = owner_connections.credentials(tenant, 'email', payload['recipient'], storage=container.storage)
            if payload.get('provider_connection') != (verified['generation'] if verified else None):
                finish(tenant, identifier, lease, 'needs_review', reply=job['reply'], error_code='channel_route_changed')
                return True
            if verified:
                provider_options['api_key'] = verified['token']
        if channel == 'email' and payload.get('inbox_id') and channels.inbox_bindings().get(payload['inbox_id']) != payload['recipient']:
            finish(tenant, identifier, lease, 'needs_review', reply=job['reply'], error_code='channel_route_changed')
            return True
        if channel == 'email' and channels.email_senders().get(payload['recipient']) != payload.get('sending_address', payload['recipient']):
            finish(tenant, identifier, lease, 'needs_review', reply=job['reply'], error_code='channel_sender_changed')
            return True
        if job['state'] == 'sending':
            # All sends use an immutable approved draft and one stable provider
            # idempotency key. Expired/ambiguous sends cannot be auto-retried.
            if channel != 'email' or time.time()-payload.get('approved_at', job['created']) > 23*3600:
                finish(tenant, identifier, lease, 'uncertain', reply=job['reply'], error_code='send_window_expired')
                return True
            if delivery.held(tenant, 'email', job['source_address']):
                finish(tenant, identifier, lease, 'needs_review', reply=job['reply'], error_code='reply_suppressed')
                return True
            approval = payload.get('reply_approval')
            if approval != 'owner' and (approval == 'automatic' or payload.get('mode_at_intake') == 'automatic'):
                eligible = (payload.get('public_inbox_reply') is True and payload.get('reply_in_thread') is True
                            if payload.get('inbox_id') else payload.get('sender_domain_authenticated'))
                if (current['mode'] != 'automatic' or not eligible or payload.get('attachments')
                        or operations.email_thread_hold(job)):
                    finish(tenant, identifier, lease, 'needs_review', reply=job['reply'],
                                      error_code='reply_review_required')
                    return True
            if approval == 'automatic_receipt':
                # The receipt and the eventual human reply are distinct provider operations.
                receipt = 'Thank you for your message. Your enquiry has been passed to the team for review.'
                provider_id = business_email.send_reply({**job, 'id':'receipt-'+identifier}, receipt, **provider_options)
                finish(tenant, identifier, lease, 'needs_review', reply=job['reply'],
                                  payload={**payload, 'receipt_sent':True}, provider_id=provider_id,
                                  error_code='email_receipt_sent')
                return True
            provider_id = business_email.send_reply(job, job['reply'], **provider_options)
            finish(tenant, identifier, lease, 'completed', reply=job['reply'], provider_id=provider_id)
            return True
        if channel == 'phone' and (current['mode'] == 'review' or payload.get('mode_at_intake') == 'review'):
            finish(tenant, identifier, lease, 'needs_review', error_code=(
                'call_handed_over' if payload.get('handover') is True else
                'call_transcript_unclear' if payload.get('transcript_needs_review') is True else 'call_message_received'))
            return True
        if channel == 'phone' and time.time() - job['created'] >= operations.PHONE_REPLY_WINDOW:
            finish(tenant, identifier, lease, 'needs_review', error_code='call_reply_timed_out')
            return True
        if channel == 'email':
            if payload.get('restore_thread'):
                business_email.restore_thread(payload['inbox_id'], payload['thread_id'])
            message = (business_email.receive_inbox(payload['inbox_id'], payload['thread_id'], payload['email_id'])
                       if payload.get('inbox_id') else business_email.receive(payload['email_id'], **provider_options))
            clean = business_email.content(message, expected_sender=job['source_address'],
                                           expected_recipient=payload['recipient'], routed_recipients=channels.bindings('email'))
            if payload.get('inbox_id'):
                # Resend thread replies follow Reply-To. Use the thread endpoint
                # only when it targets the sender already bound at intake.
                targets = message.get('reply_to') or []
                clean['reply_in_thread'] = not targets or targets == [job['source_address']]
                clean['single_recipient'] = (len(message.get('to') or []) == 1 and not message.get('cc')
                                             and not message.get('bcc'))
                if job['source_address'] == payload.get('sending_address'):
                    clean['automated'] = True
            payload = {**payload, **clean}
            # No raw headers, HTML, attachments, download URLs or credentials.
            if not operations.save_payload(tenant, identifier, lease, payload):
                return True
            job['payload'] = payload
            if clean['automated']:
                finish(tenant, identifier, lease, 'rejected', error_code='automated_email_skipped')
                return True
            text = business_email.question_text(clean)
            if delivery.email_opt_out(clean['subject'], text):
                delivery.preference(tenant, 'email', job['source_address'])
                finish(tenant, identifier, lease, 'needs_review', error_code='opt_out')
                return True
            if re.search(r'\b(?:unsubscribe|opt[- ]?out|stop (?:emailing|contacting)|remove me from)\b',
                         clean['subject']+' '+text, re.I):
                finish(tenant, identifier, lease, 'needs_review', error_code='email_human_followup')
                return True
            if delivery.held(tenant, 'email', job['source_address']):
                finish(tenant, identifier, lease, 'needs_review', error_code='reply_suppressed')
                return True
        else:
            text = payload['text']
        generation_started = time.time()
        answer, routine = _answer(container, job, text)
        timings['drafted'] = (generation_started, time.time())
        # Recheck grants/mode/routing after inference. A concurrent owner/operator
        # change must take effect before a reply is sent or spoken.
        enabled = channels.active(container.storage, tenant, channel)
        latest = channels.settings(container.storage, tenant)[channel]
        if (channel == 'phone' and job.get('clarification')
                and not payload.get('already_asked') and latest['language'].startswith('en')
                and 0 < payload.get('turn', 0) < latest['turn_limit']):
            if re.search(r'\b(?:price|pricing|cost|charge|how much|free|fee|fees)\b', text, re.I):
                payload['asked_price'] = True
                answer = "I can't verify that price. Which service or option should I check?"
            elif re.search(r"\b(?:do you|can you|are you) (?:service|offer|install|repair|provide)\b", text, re.I):
                answer = "I can't confirm availability. Is there a specific service name I can check?"
            else:
                answer = job['clarification']
            payload['asked_for_detail'] = True
            payload.pop('phone_public_reply', None)
            routine = True
        automatic = (enabled and current['mode'] == latest['mode'] == payload.get('mode_at_intake') == 'automatic'
                     and routine and channels.bindings(channel).get(payload['recipient']) == tenant)
        if channel == 'email':
            from service.reply_formatting import readable_reply
            answer = readable_reply(answer)
            eligible = (payload.get('single_recipient') and payload.get('reply_in_thread')
                        if payload.get('inbox_id') else payload['sender_domain_authenticated'])
            hold = operations.email_thread_hold(job)
            can_send = (enabled and current['mode'] == latest['mode'] == payload.get('mode_at_intake') == 'automatic'
                        and channels.bindings(channel).get(payload['recipient']) == tenant
                        and eligible and not payload['attachments'] and not hold)
            receipt = can_send and not routine and bool(payload.get('inbox_id'))
            automatic = can_send and (routine or receipt)
            reason = hold or ('email_human_followup' if not routine else 'reply_review_required')
            state = 'approved' if automatic else 'needs_review'
            finish(tenant, identifier, lease, state, reply=answer,
                              error_code='' if automatic else reason,
                              payload={**payload, 'reply_approval': 'automatic_receipt' if receipt else 'automatic',
                                       'public_inbox_reply': bool(payload.get('inbox_id'))} if automatic else None)
        else:
            timed_out = time.time() - job['created'] >= operations.PHONE_REPLY_WINDOW
            payload.pop('phone_prior', None)
            state = 'completed' if automatic and not timed_out and len(answer) <= 1400 else 'needs_review'
            error = 'call_reply_timed_out' if timed_out else 'call_followup_required'
            finish(tenant, identifier, lease, state, reply=answer,
                              error_code='' if state == 'completed' else error,
                              payload={**payload, 'phone_reply_verified': True} if state == 'completed' else None)
    except business_email.EmailTransportError as exc:
        if (channel == 'email' and not exc.uncertain and exc.code == 'email_provider_unavailable'
                and operations.retry_email(job)):
            record(tenant, channel, identifier, 'retry_scheduled')
            return True
        finish(tenant, identifier, lease, 'uncertain' if exc.uncertain else 'needs_review',
                          reply=job['reply'], error_code=exc.code)
    except Exception as exc:
        # Never record provider exception bodies, caller text or credentials.
        from service.chat_diagnostics import emit
        emit('chat_optional_failure', phase='business_channel', error_type=type(exc).__name__)
        # A database error after provider acceptance must never turn an
        # ambiguous send back into an editable/resendable draft.
        safe_codes = {'channel_invalid_answer': 'channel_invalid_answer',
                      'channel_unapproved_link': 'channel_unapproved_link',
                      'channel_invalid_agent': 'channel_invalid_agent',
                      'channel_answer_too_long': 'channel_answer_too_long'}
        code = safe_codes.get(str(exc), 'channel_processing_failed') if type(exc) is ValueError else 'channel_processing_failed'
        finish(tenant, identifier, lease, 'uncertain' if sending else 'needs_review',
                          reply=job['reply'], error_code=code)
    return True


def run_pending(container, limit=20, *, tenants=None, lane='all'):
    count = 0
    # A bounded share per tenant prevents one busy inbox monopolising a pass.
    tenants = channels.configured_tenants() if tenants is None else list(tenants)
    if not tenants:
        return 0
    process = process_one if lane == 'all' else partial(process_one, lane=lane)
    prioritized: list[str] = []
    with _lock:
        queue = _priority_tenants.get(lane)
        while queue:
            item = queue.popleft()
            if item in tenants and item not in prioritized:
                prioritized.append(item)
    start = _tenant_offsets[lane] % len(tenants)
    rotated = [tenants[(start + index) % len(tenants)] for index in range(len(tenants))]
    ordered = prioritized + [t for t in rotated if t not in prioritized]
    for tenant in ordered:
        try:
            for _ in range(2):
                if count >= limit or not process(container, tenant):
                    break
                count += 1
        except Exception as exc:
            from service.chat_diagnostics import emit
            emit('chat_optional_failure', phase='business_channel_tenant', error_type=type(exc).__name__)
        if count >= limit:
            break
    _tenant_offsets[lane] = (start + 1) % len(tenants)
    return count


def run_retention(container, *, tenants=None, provider_cleanup=True):
    from service.business_email_retention import run as cleanup_email
    count = 0
    for tenant in channels.configured_tenants() if tenants is None else tenants:
        try:
            from service.channel_activity import purge
            purge(tenant)
        except Exception as exc:
            from service.chat_diagnostics import emit
            emit('chat_optional_failure', phase='activity_retention', error_type=type(exc).__name__)
        try:
            if provider_cleanup:
                cleanup_email(container, tenant)
            else:
                operations.recover_cleanup(tenant)
            for channel in channels.CHANNELS:
                config = channels.settings(container.storage, tenant)[channel]
                count += operations.purge(tenant, channel, config['retention_days'])
        except Exception as exc:
            from service.chat_diagnostics import emit
            emit('chat_optional_failure', phase='channel_retention', error_type=type(exc).__name__)
    return count


def _warm_phone_voice(container):
    """Prepare the opening and common phrases once, so the first caller does not wait for them."""
    from connectors import phone_draco
    try:
        if not phone_draco.available():
            return
        for tenant in sorted(set(channels.bindings('phone').values())):
            _warm_tenant_voice(container, tenant)
    except Exception as exc:
        from service.chat_diagnostics import emit
        emit('chat_optional_failure', phase='phone_voice_warm', error_type=type(exc).__name__)


def _warm_tenant_voice(container, tenant):
    from connectors import phone_draco
    from service.ai_disclosure import PHONE_COURTESY
    try:
        config = channels.settings(container.storage, tenant)['phone']
        if not phone_draco.selected(tenant, config['draco']) or not channels.active(container.storage, tenant, 'phone'):
            return
        phone_draco.choose(tenant, config['draco'])
        language = config['language']
        handover = bool(config.get('handover_number') or config.get('backup_number'))
        opening = 'message' if config['mode'] == 'review' else 'question'
        phone_draco.warm([phone_copy(language, config['mode']), phone_copy(language, opening, handover=handover),
                          *(phone_copy(language, name) for name in ('checking', 'anything_else', 'goodbye')),
                          *(phone_copy(language, name, handover=handover) for name in ('retry', 'unclear')),
                          *(PHONE_COURTESY[name] for name in ('welcome', 'no_problem', 'okay')
                            if language.startswith('en'))],
                         language, tenant)
    except Exception as exc:
        from service.chat_diagnostics import emit
        emit('chat_optional_failure', phase='phone_voice_warm', error_type=type(exc).__name__)


def start(app):
    global _retention_thread, _pid
    if os.getenv('V7_CHANNEL_WORKER', 'false') != 'true' or app.testing:
        return
    with _lock:
        slots = [(lane, index) for lane in _wake_events for index in range(_LANE_THREADS[lane])]
        if (_pid == os.getpid() and all(slot in _threads and _threads[slot].is_alive() for slot in slots)
                and _retention_thread and _retention_thread.is_alive()):
            return
        if _pid != os.getpid():
            _threads.clear()
            atexit.register(_shutdown)
        _pid = os.getpid()
        _stop.clear()
        def loop(lane, signal):
            while not _stop.is_set():
                signal.clear()
                with _lock:
                    _last_checks[lane] = time.monotonic()
                handled = 0
                try:
                    with app.app_context():
                        handled = run_pending(app.container, lane=lane)
                except Exception as exc:
                    app.logger.warning('Business channel worker failed (%s)', type(exc).__name__)
                # Finished work often leaves a next step, such as sending a drafted email.
                if not handled:
                    _wait_for_work(lane, signal)
        for lane, index in slots:
            slot = lane, index
            if slot not in _threads or not _threads[slot].is_alive():
                _threads[slot] = Thread(target=loop, args=(lane, _wake_events[lane]),
                                        name=f'v7-channel-{lane}-{index}', daemon=True)
                _threads[slot].start()
        def retention_loop():
            with app.app_context():
                _warm_phone_voice(app.container)
            while not _stop.is_set():
                try:
                    with app.app_context():
                        run_retention(app.container)
                except Exception as exc:
                    app.logger.warning('Channel retention worker failed (%s)', type(exc).__name__)
                _stop.wait(300)
        if not _retention_thread or not _retention_thread.is_alive():
            _retention_thread = Thread(target=retention_loop, name='v7-channel-retention', daemon=True)
            _retention_thread.start()


if __name__ == '__main__':
    import argparse
    from app import create_app
    parser = argparse.ArgumentParser(description='Run V7 durable channel work or content retention once.')
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument('--once', action='store_true')
    choice.add_argument('--purge-only', action='store_true')
    choice.add_argument('--retention-once', action='store_true')
    parser.add_argument('--tenant', help='Explicit existing tenant for maintenance, including a removed provider route.')
    args = parser.parse_args()
    app = create_app()
    with app.app_context():
        tenants = channels.configured_tenants()
        if args.tenant:
            tenant = app.container.storage.validate_tenant_key(args.tenant)
            if not app.container.storage.tenant_exists(tenant):
                parser.error('Unknown maintenance tenant')
            tenants = [tenant]
        if args.once:
            print('Processed operations:', run_pending(app.container, tenants=tenants))
        else:
            print('Removed message content:', run_retention(app.container, tenants=tenants,
                                                            provider_cleanup=args.retention_once))
