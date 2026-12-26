"""Admin API routes for staff takeover: hold a customer chat, reply in it and hand it back to the AI."""
from __future__ import annotations

from dataclasses import replace
import logging
import time
from typing import Any

from flask import Blueprint, abort, current_app, jsonify, request

from routes import get_container
from routes.tenancy import is_platform_operator
from service import staff_takeover as takeover
from service.security import has_permission, management_user, require_permission

logger = logging.getLogger('ADMIN.TAKEOVER')
PERMISSION = 'conversations.reply'
_STATUS = {
    'takeover_not_in_plan': 403, 'conversation_not_found': 404, 'takeover_not_ready': 503,
    'reply_must_be_text': 400, 'takeover_channel_unsupported': 400,
}


def _failure(error: takeover.TakeoverError):
    return jsonify(error=error.code, holder=error.holder or None), _STATUS.get(error.code, 409)


def _query(tenant: str, sql: str, args: tuple[Any, ...]) -> list[dict[str, Any]]:
    """Read saved messages. ``tenant`` is always the first bound value of ``sql``."""
    from service import session_store
    from service.analytics_db import _conn, _ensure_ready
    _ensure_ready()
    if session_store._using_postgres():
        from psycopg.rows import dict_row
        with session_store.postgres_connection(tenant) as db, db.cursor(row_factory=dict_row) as cursor:
            return [dict(row) for row in cursor.execute(
                sql.replace('?', '%s').replace('{events}', 'v7_private.events'), args).fetchall()]
    with _conn() as db:
        return [dict(row) for row in db.execute(sql.replace('{events}', 'events'), args).fetchall()]


def _reference(tenant: str, channel: str, session_id: str) -> str:
    from service.analytics_db import _norm_tenant
    from service.conversation_views import conversation_ref
    return conversation_ref(_norm_tenant(tenant), channel, session_id, current_app.secret_key or '')


def _conversation(tenant: str, ref: str) -> tuple[str, str]:
    """Find a recent web or WhatsApp chat of this business from its public reference."""
    from service.analytics_db import _norm_tenant, _since
    for row in _query(_norm_tenant(tenant), "SELECT DISTINCT channel,session_id FROM {events} WHERE tenant=? "
                      "AND ts_utc>=? AND event_type='msg_in' AND channel IN ('web','whatsapp')",
                      (_norm_tenant(tenant), _since(takeover.ACTIVE_SECONDS // 60))):
        if row['session_id'] and _reference(tenant, row['channel'], row['session_id']) == ref:
            return row['channel'], row['session_id']
    raise takeover.TakeoverError('conversation_not_found')


def _public(hold: takeover.Hold, user: dict[str, Any]) -> dict[str, Any] | None:
    if not hold.held:
        return None
    return {'scope': hold.scope, 'mine': hold.holder == user['id'], 'name': hold.name,
            'seconds_left': max(0, round(hold.expires - time.time()))}


def _deliver(container: Any, message: dict[str, Any]) -> dict[str, Any]:
    """Send one reserved WhatsApp reply. Every rule is checked again just before sending."""
    from connectors.whatsapp import DeliveryError, send_reply, send_twilio
    from service.ai_disclosure import team_message
    from service.channel_activity import record
    from service.channel_controls import enabled
    from service.channel_delivery import held
    from service.service_controls import blocked
    from service.subscriptions import whatsapp_enabled
    from service.whatsapp_configuration import recipient_tenant

    tenant, session_id = message['tenant'], message['session_id']
    customer = session_id.removeprefix('wa:')
    saved = takeover.route(tenant, session_id)
    twilio = saved.get('source') == 'twilio'
    number = saved.get('number', '')
    reason = ''
    if held(tenant, 'whatsapp', customer):
        reason = 'opt_out'
    elif blocked(tenant, 'whatsapp') or not enabled(container.storage, tenant, 'whatsapp'):
        reason = 'channel_disabled'
    elif not whatsapp_enabled(tenant):
        reason = 'channel_not_entitled'
    else:
        owner = recipient_tenant(get_container().settings, number, 'twilio' if twilio else 'meta')
        try:
            if not owner or container.storage.canonical_tenant_key(owner) != tenant:
                reason = 'channel_route_changed'
        except ValueError:
            reason = 'channel_route_changed'
    identifier = takeover.event_id(session_id, message['seq'])
    if reason:
        record(tenant, 'whatsapp', identifier, 'blocked', account=number, reason=reason)
        return {**takeover.settle(message, 'failed'), 'reason': reason}
    name = (container.business_profile or {}).get('name', '') if isinstance(container.business_profile, dict) else ''
    text = team_message(message['body'], name)
    started = time.time()
    try:
        if twilio:
            from service import owner_connections
            from service.whatsapp_configuration import normalize_recipient
            linked = owner_connections.credentials(tenant, 'whatsapp', '+' + normalize_recipient(number, 'twilio'),
                                                   storage=container.storage)
            options = {'twilio_auth': (linked['account'], linked['token'])} if linked else {}
            provider = send_twilio(number, 'whatsapp:+' + customer, text, account=saved.get('account', ''),
                                   settings=container.settings, **options)
        else:
            provider = send_reply({'source': 'cloud', 'from': customer, 'metadata': {'phone_number_id': number}},
                                  text, settings=replace(container.settings, WHATSAPP_PHONE_ID=number))
    except Exception as error:
        # ValueError and RuntimeError are raised before anything is sent.
        uncertain = error.uncertain if isinstance(error, DeliveryError) else not isinstance(
            error, (ValueError, RuntimeError))
        logger.warning('TAKEOVER stage=send outcome=%s error_type=%s', 'uncertain' if uncertain else 'failed',
                       type(error).__name__)
        record(tenant, 'whatsapp', identifier, 'uncertain' if uncertain else 'failed', account=number,
               reason='provider_unknown' if uncertain else 'provider_send')
        return {**takeover.settle(message, 'uncertain' if uncertain else 'failed'), 'reason': 'provider_send'}
    record(tenant, 'whatsapp', identifier, 'accepted', account=number, provider=provider or '', started=started)
    return takeover.settle(message, 'sent')


def register_takeover_routes(bp: Blueprint, *, tenant_fn, audit_fn) -> None:
    """Attach takeover, reply and release endpoints onto admin_api."""

    def scope() -> tuple[str, Any, dict[str, Any], bool]:
        user = require_permission('conversations.read')
        container = get_container().for_tenant(tenant_fn())
        owner = is_platform_operator() or 'business_owner' in user['roles']
        return container.settings.BUSINESS_KEY, container, user, owner

    def writer(*, planned: bool = True) -> tuple[str, Any, dict[str, Any], bool]:
        found = scope()
        require_permission(PERMISSION)
        # Handing a chat back always works, even after a business changes plan.
        if planned and not takeover.included(found[0]):
            raise takeover.TakeoverError('takeover_not_in_plan')
        return found

    def body(*allowed: str) -> dict[str, Any]:
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or not set(data) <= set(allowed):
            abort(400, description='invalid_request')
        return data

    def audited(action: str, tenant: str, ref: str, kind: str, **details: Any) -> None:
        audit_fn('conversation.' + action, f'{tenant}/{ref}', after={'reference': ref, 'kind': kind, **details})

    def answer(payload: dict[str, Any], status: int = 200):
        response = jsonify(payload)
        response.headers['Cache-Control'] = 'no-store'
        return response, status

    @bp.errorhandler(takeover.TakeoverError)
    def refused(error):
        return _failure(error)

    @bp.get('/takeover')
    def api_takeover():
        """Which chats a person is handling, and what this user may do about it."""
        tenant, _, user, owner = scope()
        everyone, chats = takeover.overview(tenant)
        return answer({
            'included': takeover.included(tenant), 'can_reply': has_permission(user, PERMISSION), 'owner': owner,
            'all': _public(everyone, user),
            'chats': {_reference(tenant, channel, session_id): _public(hold, user)
                      for channel, session_id, hold in chats}})

    @bp.get('/takeover/<ref>')
    def api_takeover_chat(ref):
        """The latest messages of one recent chat, with who holds it and how long staff can still reply."""
        from service.analytics_db import _norm_tenant
        tenant, _, user, _ = scope()
        channel, session_id = _conversation(tenant, ref)
        state = takeover.details(tenant, channel, session_id)
        rows = _query(_norm_tenant(tenant), "SELECT id,ts_utc,event_type,intent,text,message_id FROM {events} WHERE tenant=? "
                      "AND channel=? AND session_id=? AND event_type IN ('msg_in','msg_out') ORDER BY id DESC LIMIT 100",
                      (_norm_tenant(tenant), channel, session_id))
        prefix = takeover.event_id(session_id, 0)[:-1]
        messages = []
        for row in reversed(rows):
            sequence = str(row['message_id'] or '').removeprefix(prefix)
            staff = row['intent'] == takeover.INTENT
            messages.append({
                'key': _reference(tenant, 'message', row['id']), 'ts_utc': row['ts_utc'], 'event_type': row['event_type'],
                'text': row['text'], 'from_staff': staff,
                'state': state['states'].get(int(sequence)) if staff and sequence.isdigit() else None})
        window = state['window_ends']
        return answer({'channel': channel, 'hold': _public(state['hold'], user), 'messages': messages,
                       'window_seconds': None if window is None else max(0, round(window - time.time())),
                       'visitor_seen_seconds': None if not state['seen'] else max(0, round(time.time() - state['seen']))})

    @bp.post('/takeover/all')
    def api_takeover_all():
        """Take over, or hand back, every web and WhatsApp chat of this business."""
        data = body('action')
        if data.get('action') not in ('claim', 'release'):
            abort(400, description='invalid_request')
        claiming = data['action'] == 'claim'
        tenant, _, user, owner = writer(planned=claiming)
        if claiming:
            takeover.claim_all(tenant, user, override=owner)
        else:
            takeover.release_all(tenant, user, owner=owner)
        audited('takeover' if claiming else 'release', tenant, 'all', 'all_chats')
        everyone, _ = takeover.overview(tenant)
        return answer({'ok': True, 'all': _public(everyone, user)})

    @bp.post('/takeover/<ref>/claim')
    def api_takeover_claim(ref):
        """Take over one chat. Only an owner who asks to may take it from a colleague."""
        data = body('override')
        tenant, _, user, owner = writer()
        channel, session_id = _conversation(tenant, ref)
        hold = takeover.claim(tenant, channel, session_id, user, override=owner and data.get('override') is True)
        audited('takeover', tenant, ref, channel)
        return answer({'ok': True, 'hold': _public(hold, user)})

    @bp.post('/takeover/<ref>/release')
    def api_takeover_release(ref):
        """Hand one chat back to the AI at once."""
        body()
        tenant, _, user, owner = writer(planned=False)
        channel, session_id = _conversation(tenant, ref)
        hold = takeover.release(tenant, channel, session_id, user, owner=owner)
        audited('release', tenant, ref, channel)
        return answer({'ok': True, 'hold': _public(hold, user)})

    @bp.post('/takeover/<ref>/reply')
    def api_takeover_reply(ref):
        """Reply to the customer in the same chat. Repeating a request never sends twice."""
        data = body('text', 'request_id')
        text, request_id = data.get('text'), data.get('request_id')
        if not isinstance(request_id, str) or not 8 <= len(request_id) <= 80 or not isinstance(text, str):
            abort(400, description='invalid_request')
        tenant, container, user, _ = writer()
        channel, session_id = _conversation(tenant, ref)
        text = text.replace('\r\n', '\n').strip()
        if not 0 < len(text) <= takeover.MAX_TEXT[channel] or '\x00' in text:
            raise takeover.TakeoverError('reply_must_be_text')
        message, created = takeover.reply(tenant, channel, session_id, user, text, request_id)
        if created and channel == 'whatsapp':
            message = _deliver(container, message)
        if created:
            audited('reply', tenant, ref, channel, decision=message['state'])
            _save(container, message)
        return answer({'ok': message['state'] in ('sent', 'sending'), 'state': message['state'],
                       'reason': message.get('reason')})


def _save(container: Any, message: dict[str, Any]) -> None:
    """Keep the reply in the saved conversation and in what the AI knows of it."""
    from service.analytics_db import log_message
    tenant, channel, session_id = message['tenant'], message['channel'], message['session_id']
    try:
        log_message(tenant=tenant, channel=channel, direction='outbound', session_id=session_id,
                    intent=takeover.INTENT, text=message['body'],
                    lead_id=session_id if channel == 'whatsapp' else 'web:' + session_id,
                    message_id=takeover.event_id(session_id, message['seq']))
    except Exception as error:
        logger.error('TAKEOVER stage=history outcome=failed error_type=%s', type(error).__name__)
    if message['state'] != 'failed':
        takeover.remember(getattr(container.handler, 'memory', None), channel, session_id, 'assistant', message['body'])
