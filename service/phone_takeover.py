"""Verify an inbound Twilio leg and redirect only the selected call to a trusted endpoint."""
import os
import re
import secrets
import time

from flask import current_app
from itsdangerous import BadSignature, URLSafeTimedSerializer
from twilio.jwt.access_token import AccessToken
from twilio.jwt.access_token.grants import VoiceGrant
from twilio.twiml.voice_response import VoiceResponse

from service import business_channels as channels, business_operations as operations, inbox, owner_connections
from service.channel_activity import key, record
from service.conversation_views import conversation_ref
from service.phone_quality import _client


# Safe to show: none of these carries caller, account or provider detail.
REASONS = {'inactive', 'disabled', 'device_unavailable', 'expired_device', 'wrong_device', 'unsafe_destination',
           'no_message_capacity', 'already_transferred', 'line_changed', 'call_turn_limit', 'channel_daily_limit'}


def credentials(tenant, number):
    if channels.bindings('phone').get(number) != tenant:
        raise ValueError('line_changed')
    linked = owner_connections.credentials(tenant, 'phone', number)
    if linked:
        return linked['account'], linked['token']
    return os.environ['V7_PHONE_ACCOUNT_SID'], os.environ['V7_PHONE_AUTH_TOKEN']


def browser_key(account):
    # An incoming-only JWT must be signed for the same account that owns the call.
    import json
    pair = json.loads(os.getenv('V7_VOICE_KEYS_JSON') or '{}').get(account, {})
    if re.fullmatch('SK[0-9a-fA-F]{32}', pair.get('sid', '')) and pair.get('secret'):
        return pair
    return None


def modes(tenant, config):
    available = []
    if config.get('handover_number'):
        available.append('number')
    for number, owner in channels.bindings('phone').items():
        if owner == tenant and browser_key(credentials(tenant, number)[0]):
            available.append('browser')
            break
    return available


def _signer():
    return URLSafeTimedSerializer(current_app.secret_key, salt='voice-incoming-device')


def _selected(tenant, ref):
    from service.analytics_db import _norm_tenant
    secret = current_app.secret_key
    scoped = _norm_tenant(tenant)
    live = {c['ref'] for c in inbox.active_calls(tenant, secret) if not c['with_team']}
    if not live:
        raise ValueError('inactive')
    for number, owner in channels.bindings('phone').items():
        if owner != tenant:
            continue
        account, token = credentials(tenant, number)
        client = _client(account, token)
        for leg in client.calls.list(to=number, status='in-progress', limit=50):
            if (leg.account_sid != account or leg.to != number or leg.direction != 'inbound'
                    or leg.status != 'in-progress' or leg.parent_call_sid):
                continue
            # A call is listed under a new reference once its first words are saved,
            # so the one chosen moments ago may no longer be the one that is live.
            names = {conversation_ref(scoped, 'phone', 'phone:' + leg.sid, secret),
                     conversation_ref(scoped, 'call', key(tenant, 'phone', leg.sid), secret)}
            if ref in names and names & live:
                return client, leg
    raise ValueError('inactive')


def takeover(tenant, user, ref, mode, ticket, storage):
    from routes.business_channel_routes import _PhoneCall
    from service.ai_disclosure import phone_copy
    from service.service_controls import blocked
    from service.tenant_access import activation
    if mode not in ('prepare', 'browser', 'number'):
        raise ValueError('invalid_mode')
    client, leg = _selected(tenant, ref)
    config = channels.settings(storage, tenant)['phone']
    if (not activation(tenant)['active'] or blocked(tenant, 'phone')
            or not channels.active(storage, tenant, 'phone', current=config)
            or credentials(tenant, leg.to)[0] != leg.account_sid):
        raise ValueError('disabled')
    source = leg._from if channels.PHONE.fullmatch(leg._from or '') else 'anonymous'
    call = _PhoneCall(tenant, leg.to, leg.sid, source)
    if mode in ('prepare', 'browser'):
        pair = browser_key(leg.account_sid)
        if not pair:
            raise ValueError('device_unavailable')
        scope = [tenant, user, ref, key(tenant, 'phone', leg.sid)]
        if mode == 'prepare':
            identity = 'v7_' + secrets.token_hex(16)
            jwt = AccessToken(leg.account_sid, pair['sid'], pair['secret'], identity=identity, ttl=180)
            jwt.add_grant(VoiceGrant(incoming_allow=True))
            return {'token': jwt.to_jwt(), 'ticket': _signer().dumps([scope, identity])}
        try:
            bound, target = _signer().loads(ticket, max_age=90)
        except BadSignature:
            raise ValueError('expired_device') from None
        if bound != scope:
            raise ValueError('wrong_device')
    elif mode == 'number':
        target = config.get('handover_number')
        if not target or target in (source, leg.to) or target in channels.bindings('phone'):
            raise ValueError('unsafe_destination')
    # The caller-initiated path uses the identical event key. Only one request can win.
    with operations.connection(tenant) as db:
        count = db.execute("SELECT COUNT(*) AS n FROM business_operations WHERE tenant=? AND channel='phone' "
                           "AND conversation_id=?", (tenant, 'phone:' + leg.sid)).fetchone()['n']
    turn = count + 1
    if turn >= config['turn_limit']:
        raise ValueError('no_message_capacity')
    job, created = operations.enqueue(tenant, 'phone', leg.sid + ':handover', 'phone:' + leg.sid, source,
        {'recipient': leg.to, 'call': leg.sid, 'turn': turn, 'language': config['language'], 'text': '',
         'mode_at_intake': 'review', 'handover': True, 'dashboard': mode},
        daily_limit=config['daily_limit'], turn_limit=config['turn_limit'])
    if not created:
        raise ValueError('already_transferred')
    response = VoiceResponse()
    response.say(phone_copy(config['language'], 'connecting', handover=True), language=config['language'])
    proof = call.proof(turn=turn, call_mode='review', handover=True, operation=job['id'], backup=False)
    action = current_app.container.settings.BASE_URL.rstrip('/') + '/channels/phone/handover?token=' + proof
    dial = response.dial(action=action, method='POST', timeout=20, time_limit=900, answer_on_bridge=True)
    if mode == 'browser':
        dial.client(target)
    else:
        dial.number(target)
    record(tenant, 'phone', job['id'], 'takeover_requested')
    # A network timeout has an uncertain outcome. Never issue another redirect.
    try:
        client.calls(leg.sid).update(twiml=str(response))
    except Exception:
        return {'operation': job['id'], 'state': 'unconfirmed'}
    return {'operation': job['id'], 'state': 'requested'}


def status(tenant, operation):
    job = operations.get(tenant, operation)
    if not job or job['channel'] != 'phone' or not job['payload'].get('dashboard') or time.time()-job['created'] > 1000:
        raise ValueError('not_found')
    payload = job['payload']
    account, token = credentials(tenant, payload['recipient'])
    children = _client(account, token).calls.list(parent_call_sid=payload['call'], limit=2)
    if len(children) == 1:
        leg = children[0]
        if leg.parent_call_sid == payload['call'] and leg.account_sid == account:
            return {'state': {'in-progress': 'answered', 'completed': 'ended', 'ringing': 'ringing',
                              'busy': 'missed', 'canceled': 'missed', 'no-answer': 'missed',
                              'failed': 'missed'}.get(leg.status, 'unconfirmed')}
    return {'state': 'unconfirmed'}
