"""Tenant-only phone outcomes and optional, read-only Twilio call samples."""
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
import math
from statistics import median
import os
import re
import time

from service import business_channels, business_operations
from service.channel_activity import WINDOW, key, record_call

_FINAL = {'completed', 'failed', 'busy', 'no-answer', 'canceled'}


def provider_status(tenant, sid, status):
    """Accept terminal receipts only for calls already observed on the signed inbound route."""
    if status not in _FINAL:
        return
    with business_operations.connection(tenant) as db:
        started = db.execute(
            "SELECT 1 FROM channel_activity WHERE tenant=? AND channel='phone' "
            "AND trace=? AND stage='call.started' AND stamp>=?",
            (tenant, key(tenant, 'phone', sid), time.time() - WINDOW)).fetchone()
    if started:
        record_call(tenant, sid, 'provider_' + status)


def _wins(tenant, captured):
    if not captured:
        return None
    from service.analytics_db import phone_wins
    try:
        return len(captured.intersection(key(tenant, 'phone', sid) for sid in phone_wins(tenant)))
    except Exception:
        return None


def report(tenant):
    """One opening per call and one latency per answer, regardless of webhook retries."""
    with business_operations.connection(tenant) as db:
        rows = db.execute(
            "SELECT trace,stage,elapsed FROM channel_activity WHERE tenant=? AND channel='phone' "
            "AND stamp>=? AND (stage IN ('playback_requested','answer_ready','drafted','empty_speech',"
            "'clarification_requested','needs_review','public_answer','queued') OR substr(stage,1,5)='call.') ORDER BY stamp",
            (tenant, time.time() - WINDOW)).fetchall()
    events = defaultdict(set)
    # Only durations measured by this service. A request is not a playback receipt.
    phases = defaultdict(list)
    ready = {}
    requested = {}
    times = []
    for row in rows:
        events[row['stage'].removeprefix('call.')].add(row['trace'])
        if row['stage'] == 'playback_requested' and row['elapsed'] is not None:
            times.append(row['elapsed'])
            requested[row['trace']] = row['elapsed']
        elif row['stage'] in ('drafted', 'answer_ready') and row['elapsed'] is not None:
            phases[row['stage']].append(row['elapsed'])
            if row['stage'] == 'answer_ready':
                ready[row['trace']] = row['elapsed']
    for trace in requested.keys() & ready.keys():
        phases['ready_to_request'].append(max(0, requested[trace] - ready[trace]))
    times.sort()
    started = events['started']
    ended, provider = set(), set()
    reasons = {}
    for stage, calls in events.items():
        if stage.startswith('ended_'):
            # A retried action must not create multiple endings for one call.
            if count := len((started & calls) - ended):
                reasons[stage[6:]] = count
            ended.update(calls)
        elif stage.startswith('provider_'):
            provider.update(calls)
    callbacks = started & events['callback_saved']
    return {
        'calls': len(started), 'answered': len(started & events['answered']),
        'transfers': len(started & events['ended_transfer_completed']),
        'messages': len(started & events['message_saved']), 'callbacks': len(callbacks),
        'deferred': len(started & events['deferred']), 'won': _wins(tenant, callbacks),
        'endings': reasons, 'unknown': len(started - ended - provider),
        'completed': len(started & events['provider_completed']),
        'provider_failed': len(started & provider - events['provider_completed']),
        'receipts': len(started & provider), 'provider_only': len(started & provider - ended),
        'turn_events': {stage: len(events[stage]) for stage in (
            'empty_speech', 'clarification_requested', 'public_answer', 'queued', 'needs_review', 'playback_requested')},
        'phase_ms': {stage: {'samples': len(values), 'median': median(values),
                             'p90': sorted(values)[math.ceil(.9 * len(values)) - 1]}
                     for stage, values in phases.items()},
        'answers': len(times), 'fallbacks': len(events['speech_fallback']),
        'median_ms': median(times) if times else None,
        'p90_ms': times[math.ceil(.9 * len(times)) - 1] if times else None,
        'fast': sum(ms <= 1500 for ms in times),
    }


def _sample(tenant):
    # Never accept a caller-supplied SID or tenant in a provider lookup.
    now = time.time()
    with business_operations.connection(tenant) as db:
        calls = db.execute(
            "SELECT conversation_id,MAX(created) AS last_turn FROM business_operations "
            "WHERE tenant=? AND channel='phone' AND created>=? AND state<>'expired' "
            "GROUP BY conversation_id HAVING MAX(created)<? ORDER BY last_turn DESC LIMIT 5",
            (tenant, now - WINDOW, now - 120)).fetchall()
    for row in calls:
        match = re.fullmatch(r'phone:(CA[a-fA-F0-9]{32})', row['conversation_id'])
        if match:
            yield match[1]


def _client(account, token):
    from twilio.http.http_client import TwilioHttpClient
    from twilio.rest import Client
    return Client(account, token, http_client=TwilioHttpClient(timeout=1.5))


def provider_sample(tenant):
    """Owner-initiated sample. Return no identifiers, phone numbers or transcript data."""
    account, token = os.getenv('V7_PHONE_ACCOUNT_SID', ''), os.getenv('V7_PHONE_AUTH_TOKEN', '')
    from service import owner_connections
    ref = owner_connections.indexed(tenant, 'phone')
    if ref:
        linked = owner_connections.credentials(tenant, 'phone', ref['recipient'])
        if not linked:
            raise ValueError('connection_changed')
        account, token = linked['account'], linked['token']
    insights = os.getenv('V7_PHONE_INSIGHTS') == 'true'
    result = {'checked': 0, 'prices': [], 'disconnected': {}, 'insights': insights}
    if not account or not token:
        return result
    routes = business_channels.bindings('phone')
    client = _client(account, token)
    deadline = time.monotonic() + 5
    parties = Counter()
    amounts = defaultdict(list)
    for sid in _sample(tenant):
        if time.monotonic() >= deadline:
            break
        try:
            call = client.calls(sid).fetch()
            if (call.sid != sid or call.account_sid != account or call.direction != 'inbound'
                    or routes.get(call.to) != tenant or call.status not in _FINAL):
                continue
            result['checked'] += 1
            if call.price is not None and re.fullmatch('[A-Z]{3}', call.price_unit or ''):
                amount = abs(Decimal(str(call.price)))
                if amount.is_finite() and amount < 1000000:
                    amounts[call.price_unit].append(amount)
            if insights and time.monotonic() < deadline:
                summary = client.insights.v1.calls(sid).summary().fetch()
                if summary.account_sid == account and summary.call_sid == sid:
                    party = (summary.properties or {}).get('disconnected_by')
                    if party in ('caller', 'callee'):
                        parties[party] += 1
        except (InvalidOperation, ValueError):
            continue
        except Exception:
            # Provider access, incomplete summaries and timeouts cannot affect a live call.
            break
    result['prices'] = [{'currency': unit, 'count': len(costs), 'average': f'{sum(costs)/len(costs):.4f}'}
                        for unit, costs in amounts.items()]
    result['disconnected'] = dict(parties)
    return result
