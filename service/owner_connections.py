"""Verified owner connections. Only public routing references enter the cross-tenant index."""
from __future__ import annotations

import os
import secrets

from flask import current_app

from connectors import owner_channels as providers
from connectors.owner_channels import SetupError
from service import business_channels as channels, business_email_setup, channel_routes, sync_store
from service.business_management import revision
from service.whatsapp_configuration import provider_enabled, public_origin

VAULT = 'channel_credentials.json'
KINDS = {'phone': 'phone', 'whatsapp': 'whatsapp_twilio', 'email': 'email'}


def _read(storage, tenant, name):
    try:
        return storage.read_json(tenant, name)
    except FileNotFoundError:
        return None


def indexed(tenant, channel):
    return next((doc.get('_owner', {}).get(channel) for key, doc in channel_routes._stored()
                 if key == tenant), None)


def credentials(tenant, channel, recipient, *, storage=None):
    """Never fall back to platform credentials for an owner-connected recipient."""
    ref = indexed(tenant, channel)
    if not ref:
        return None
    if recipient != ref['recipient']:
        raise SetupError('connection_changed')
    storage = storage or current_app.container.storage
    vault = _read(storage, tenant, VAULT) or {}
    value = sync_store.unseal(tenant, vault.get(channel))
    if (value.get('id') != ref['id'] or value.get('channel') != channel
            or value.get('recipient') != recipient or not value.get('token')):
        raise SetupError('connection_changed')
    return value


def incoming_email(identifier):
    if not identifier or len(identifier) != 32:
        raise SetupError('connection_changed')
    matches = [(key, doc['_owner']['email']) for key, doc in channel_routes._stored()
               if doc.get('_owner', {}).get('email', {}).get('id') == identifier]
    if len(matches) != 1:
        raise SetupError('connection_changed')
    tenant, ref = matches[0]
    secret = credentials(tenant, 'email', ref['recipient'])
    if not secret:
        raise SetupError('connection_changed')
    return tenant, secret


def _blocked(container, tenant, channel):
    from service import agent_modules, service_controls, subscriptions, tenant_access
    if not public_origin(container.settings):
        return 'https_required'
    if not tenant_access.activation(tenant)['active'] or service_controls.blocked(tenant, channel):
        return 'workspace_paused'
    if channel == 'whatsapp':
        if not subscriptions.whatsapp_enabled(tenant):
            return 'channel_not_in_plan'
        if not provider_enabled(container.settings, 'twilio'):
            return 'provider_disabled'
        return ''
    policy = agent_modules.decisions(container.storage, tenant, (channel,))[channel]
    if policy['reason'] == 'plan_not_allowed':
        return 'channel_not_in_plan'
    if not policy['allowed']:
        return 'channel_restricted'
    # An explicit platform restriction always wins. An unconfigured workspace
    # on an eligible plan can use its own verified provider without a ticket.
    grants = _read(container.storage, tenant, channels.GRANTS_FILE)
    if not policy['managed'] and grants is not None and not channels.validate_grants(grants)[channel]:
        return 'channel_restricted'
    if os.getenv('V7_CHANNEL_WORKER') != 'true':
        return 'worker_unavailable'
    return ''


def _assigned(container, tenant, channel, doc):
    if doc[KINDS[channel]]:
        return True
    if channel == 'whatsapp':
        from service.whatsapp_configuration import operator_routes
        routes = operator_routes('twilio')
    else:
        routes = channels.operator_bindings(channel)
    return tenant in routes.values()


def summary(container, tenant, channel):
    if channel not in KINDS:
        raise SetupError('invalid_channel')
    raw = _read(container.storage, tenant, channel_routes.FILENAME)
    doc = channel_routes.stored_document(raw)
    ref = doc.get('_owner', {}).get(channel)
    blocked = _blocked(container, tenant, channel)
    if ref:
        try:
            if not credentials(tenant, channel, ref['recipient'], storage=container.storage):
                blocked = 'connection_changed'
        except (ValueError, RuntimeError):
            blocked = 'connection_changed'
    if not ref and _assigned(container, tenant, channel, doc):
        blocked = 'managed_route'
    origin = public_origin(container.settings)
    url = origin + {'phone': '/channels/phone/incoming', 'whatsapp': '/whatsapp/webhook',
                    'email': '/channels/email/webhook'}[channel] if origin else ''
    enabled = channel != 'whatsapp' and channels.settings(container.storage, tenant)[channel]['enabled']
    if not ref and enabled:
        blocked = 'disable_first'
    other = 'phone' if channel == 'whatsapp' else 'whatsapp'
    reuse = doc.get('_owner', {}).get(other, {}).get('recipient', '') if channel != 'email' else ''
    return {'channel': channel, 'revision': revision(raw), 'blocked': blocked, 'enabled': enabled, 'reuse': reuse,
            'connected': bool(ref), 'recipient': ref['recipient'] if ref else '',
            'endpoint': url, 'status_url': (origin + '/channels/phone/status' if channel == 'phone'
                                          else origin + '/whatsapp/status' if channel == 'whatsapp' else '')}


def _audit(tenant, channel, action, result):
    from flask import request
    from service.audit import AuditService
    from service.security import management_user
    user = management_user()
    AuditService().record(user=user['id'], role=user['roles'][0], ip=request.remote_addr or '',
                          action='business.provider.' + action, target=tenant + '/' + channel,
                          extra={'tenant': tenant, 'result': result})


def change(container, tenant, data):
    if not isinstance(data, dict) or not isinstance(data.get('channel'), str):
        raise SetupError('invalid_connection')
    channel, action = data['channel'], data.get('action')
    required = {'channel', 'action', 'revision', 'confirmed'}
    reuse = action == 'connect' and channel != 'email' and data.get('reuse') is True
    if reuse:
        required |= {'recipient', 'reuse'}
    elif action == 'connect':
        required |= {'recipient', 'token'} if channel == 'email' else {'recipient', 'account', 'token'}
    if (channel not in KINDS or action not in ('connect', 'disconnect') or set(data) != required
            or data.get('confirmed') is not True
            or any(not isinstance(data[k], str) or len(data[k]) > 320 for k in required - {'confirmed', 'reuse'})):
        raise SetupError('invalid_connection')
    state = summary(container, tenant, channel)
    if state['revision'] != data['revision'] or state['connected'] != (action == 'disconnect'):
        raise SetupError('connection_changed')
    if state['enabled']:
        raise SetupError('disable_first')
    storage = container.storage
    kind = KINDS[channel]
    email_before = _read(storage, tenant, business_email_setup.FILENAME) if channel == 'email' else None
    if action == 'connect':
        if state['blocked']:
            raise SetupError(state['blocked'])
        number = data['recipient'].strip()
        if channel == 'email':
            number = channels.address(number)
        elif not channels.PHONE.fullmatch(number):
            raise SetupError('invalid_number')
        item = {'address': number, 'sender': number} if channel == 'email' else number
        proposed = channel_routes.validate({kind: [item]})
        if channel_routes.conflicts(tenant, proposed):
            raise SetupError('route_in_use')
        identifier = secrets.token_hex(16)
        if channel == 'email':
            if number in channels.email_senders().values():
                raise SetupError('route_in_use')
            # Do not register a webhook if this deployment cannot protect its key.
            sync_store.seal(tenant, {'preflight': True})
            # A stable endpoint lets an interrupted save recover the same webhook.
            identifier = revision({'owner_email': tenant, 'address': number})[:32]
            details = providers.resend(number, data['token'].strip(), state['endpoint'] + '?link=' + identifier)
        else:
            if reuse:
                other = 'phone' if channel == 'whatsapp' else 'whatsapp'
                if not state['reuse']:
                    raise SetupError('connection_changed')
                other_auth = credentials(tenant, other, state['reuse'], storage=storage)
                if not other_auth:
                    raise SetupError('connection_changed')
                account, token = other_auth['account'], other_auth['token']
            else:
                account, token = data['account'].strip(), data['token'].strip()
            details = providers.twilio(channel, number, account, token, state['endpoint'])
        sealed = sync_store.seal(tenant, {**details, 'id': identifier, 'channel': channel, 'recipient': number,
                                          'generation': secrets.token_hex(16)})
    # Network calls happen before the write lock. Recheck all mutable state.
    with storage.write_lock(tenant):
        raw = _read(storage, tenant, channel_routes.FILENAME)
        if revision(raw) != data['revision']:
            raise SetupError('connection_changed')
        doc = channel_routes.stored_document(raw)
        vault = _read(storage, tenant, VAULT) or {}
        refs = doc.setdefault('_owner', {})
        if channel != 'whatsapp' and channels.settings(storage, tenant)[channel]['enabled']:
            raise SetupError('disable_first')
        if action == 'connect':
            if (_blocked(container, tenant, channel) or _assigned(container, tenant, channel, doc)
                    or channel_routes.conflicts(tenant, proposed)):
                raise SetupError('connection_changed')
            if channel == 'email' and _read(storage, tenant, business_email_setup.FILENAME) != email_before:
                raise SetupError('connection_changed')
            doc[kind] = [item]
            refs[channel] = {'recipient': number, 'id': identifier}
            vault[channel] = sealed
        else:
            doc[kind] = []
            del refs[channel]
            vault.pop(channel, None)
        _audit(tenant, channel, action, 'prepared')
        # Publish a route last, after its private record exists. Removal also
        # revokes the private record first, including for stale worker caches.
        storage._write_json(tenant, VAULT, vault, snapshot=False)
        if channel == 'email':
            mailbox = business_email_setup.DEFAULTS.copy()
            if action == 'connect':
                mailbox['address'] = number
            storage._write_json(tenant, business_email_setup.FILENAME, mailbox)
        storage._write_json(tenant, channel_routes.FILENAME, doc)
        _audit(tenant, channel, action, 'success')
    channel_routes.invalidate()
    return summary(container, tenant, channel)
