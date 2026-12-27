"""Admin API routes for the unified inbox and the state of live phone calls."""
from __future__ import annotations

import logging
import re
import sqlite3
import time
from typing import Any

from flask import Blueprint, abort, current_app, jsonify, request

from routes import get_container
from routes.tenancy import is_platform_operator
from service import inbox
from service.security import has_permission, require_permission

logger = logging.getLogger('ADMIN.INBOX')
CHANNELS = ('', 'web', 'whatsapp', 'phone', 'email')
_REFERENCE = re.compile(r'[a-f0-9]{32}\Z')


def register_inbox_routes(bp: Blueprint, *, tenant_fn, int_arg_fn) -> None:
    """Attach the inbox and live-call endpoints onto admin_api."""

    def reader() -> tuple[str, bool, bool]:
        """Phone and email keep the rule of the approvals queue: the owner or operator, with customer access."""
        user = require_permission('conversations.read')
        contacts = has_permission(user, 'customers.read')
        owner = is_platform_operator() or 'business_owner' in user['roles']
        return tenant_fn(), owner and contacts, contacts

    def answer(payload: dict[str, Any], status: int = 200):
        response = jsonify(payload)
        response.headers['Cache-Control'] = 'private, no-store'
        return response, status

    def unavailable(error: Exception):
        logger.error('INBOX stage=read outcome=failed error_type=%s', type(error).__name__)
        return answer({'error': 'inbox_unavailable'}, 503)

    @bp.get('/inbox')
    def api_inbox():
        """Recent conversations on every channel this person may read, newest activity first."""
        from service.analytics_db import search_terms
        tenant, private, contacts = reader()
        channel = request.args.get('channel', '').strip().lower()
        view = request.args.get('status', '')
        if channel not in CHANNELS or view not in ('', 'attention'):
            abort(400, description='invalid_query_parameter')
        if channel in inbox.PRIVATE_CHANNELS and not private:
            abort(403)
        minutes = 0 if request.args.get('period') == 'all' else int_arg_fn('minutes', 43200, maximum=43200)
        try:
            found = inbox.threads(
                tenant, current_app.secret_key or '', private=private, contacts=contacts, channel=channel,
                since=time.time() - minutes * 60 if minutes else None, attention=view == 'attention',
                terms=search_terms(request.args.get('q', '')[:150]),
                offset=int_arg_fn('offset', 0, minimum=0, maximum=inbox.MAX_OFFSET))
        except (RuntimeError, sqlite3.Error) as error:
            return unavailable(error)
        return answer({**found, 'channels': [name for name in CHANNELS[1:] if private or name not in inbox.PRIVATE_CHANNELS]})

    @bp.get('/inbox/<ref>')
    def api_inbox_thread(ref):
        """One conversation, or the recorded reason a call has no readable transcript."""
        tenant, private, _ = reader()
        if not _REFERENCE.fullmatch(ref):
            abort(404)
        before = int_arg_fn('before', 0, minimum=0, maximum=2**53 - 1)
        try:
            found = inbox.thread(tenant, current_app.secret_key or '', ref, private=private, before=before or None)
        except (RuntimeError, sqlite3.Error) as error:
            return unavailable(error)
        return answer(found) if found else answer({'error': 'conversation_not_found'}, 404)

    @bp.get('/inbox/message/<int:number>')
    def api_inbox_message(number):
        """The conversation that holds one numbered message, for links from workspace search."""
        tenant, private, _ = reader()
        ref = inbox.reference_for_message(tenant, current_app.secret_key or '', number, private=private)
        return answer({'ref': ref}) if ref else answer({'error': 'conversation_not_found'}, 404)

    @bp.get('/phone-calls/active')
    def api_active_phone_calls():
        """Live-call evidence for people who may reply to customers. It carries no caller details."""
        from service import business_channels
        require_permission('conversations.reply')
        tenant, private, _ = reader()
        storage = get_container().storage
        try:
            config = business_channels.settings(storage, tenant)['phone']
            routed = tenant in business_channels.bindings('phone').values()
            enabled = routed and business_channels.active(storage, tenant, 'phone', current=config)
            calls = inbox.active_calls(tenant, current_app.secret_key or '')
        except (RuntimeError, ValueError, sqlite3.Error) as error:
            return unavailable(error)
        from service import phone_takeover
        try:
            modes = phone_takeover.modes(tenant, config) if private and enabled else []
        except (ValueError, KeyError, TypeError, AttributeError):
            modes = ['number'] if private and enabled and config.get('handover_number') else []
        return answer({
            'phone': 'on' if enabled else 'off',
            'calls': [call if private else {**call, 'ref': None} for call in calls],
            'takeover': {'available': True, 'modes': modes} if modes else {'available': False, 'reason': 'not_supported'},
            'team_number': bool(config.get('handover_number'))})



    @bp.post('/phone-calls/<ref>/takeover')
    @bp.get('/phone-calls/<ref>/status')
    def api_phone_takeover(ref):
        from service import phone_takeover
        user = require_permission('conversations.reply')
        tenant, private, _ = reader()
        if not private:
            abort(403)
        if not _REFERENCE.fullmatch(ref):
            abort(404)
        body = request.get_json(silent=True) if request.method == 'POST' else {}
        if not isinstance(body, dict) or set(body) - {'mode', 'ticket'} or not isinstance(body.get('ticket', ''), str):
            abort(400)
        try:
            if request.method != 'POST':
                return answer(phone_takeover.status(tenant, ref))
            return answer(phone_takeover.takeover(tenant, user['id'], ref, body.get('mode'),
                                                  body.get('ticket', ''), get_container().storage))
        except ValueError as error:
            reason = str(error) if str(error) in phone_takeover.REASONS else 'unavailable'
            logger.warning('PHONE_TAKEOVER outcome=refused reason=%s', reason)
            return answer({'error': 'takeover_unavailable', 'reason': reason}, 409)
        except Exception as error:
            return unavailable(error)
