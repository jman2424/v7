"""Business-owned channel preferences beneath explicit platform grants.

Addresses and numbers are bound by verified accounts or the platform, never by inbound
messages or a tenant-editable environment-variable name.
"""
from __future__ import annotations

import copy
import json
import os
import re

CHANNELS = ('email', 'phone')
FILENAME = 'business_channels.json'
GRANTS_FILE = 'business_channel_grants.json'
DEFAULTS = {channel: {'enabled': False, 'mode': 'review', 'daily_limit': 50,
                      'retention_days': 30, 'privacy_confirmed': False, 'language': 'en-GB'} for channel in CHANNELS}
DEFAULTS['email'].update(provider_cleanup='keep', cleanup_confirmed=False)
# Optional number a caller is passed to when they ask for a person.
MAX_CALL_TURNS = 30
DEFAULTS['phone'].update(turn_limit=12, handover_number='', backup_number='', auto_transfer=False, voice='natural',
                         draco=None)  # None until the owner picks a voice: keep the operator's choice.
# UK English alternatives to the standard voice. Each costs the same as it or less.
LOW_COST_VOICES = {
    'emma': 'Polly.Emma-Neural',
    'brian': 'Polly.Brian-Neural',
    'arthur': 'Polly.Arthur-Neural',
    'google_woman': 'Google.en-GB-Neural2-N',
    'google_man': 'Google.en-GB-Neural2-O',
    'budget_woman': 'Google.en-GB-Standard-N',
    'budget_man': 'Google.en-GB-Standard-O',
}
VOICES = ('natural', 'standard', *LOW_COST_VOICES)
LANGUAGES = ('en-GB', 'en-US', 'fr-FR', 'es-ES', 'de-DE')
PHONE = re.compile(r'\+[1-9][0-9]{7,14}\Z')
UUID = re.compile(r'[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}\Z')
_LOCAL = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789!#$%&'*+/=?^_`{|}~.-")
_HOST = frozenset('abcdefghijklmnopqrstuvwxyz0123456789-')
MAX_EMAIL_LENGTH = 254


def address(value: object) -> str:
    """Bound input before scanning; all checks are linear, with no backtracking."""
    if not isinstance(value, str) or len(value) > MAX_EMAIL_LENGTH:
        raise ValueError('invalid_channel_address')
    if value.count('@') != 1:
        raise ValueError('invalid_channel_address')
    local, domain = value.split('@')
    labels = domain.lower().split('.')
    if (not 1 <= len(local) <= 64 or local.startswith('.') or local.endswith('.') or '..' in local
            or any(char not in _LOCAL for char in local) or len(labels) < 2
            or not 2 <= len(labels[-1]) <= 63 or not labels[-1].isascii() or not labels[-1].isalpha()
            or any(not 1 <= len(label) <= 63 or label.startswith('-') or label.endswith('-')
                   or any(char not in _HOST for char in label) for label in labels)):
        raise ValueError('invalid_channel_address')
    return value.lower()


def validate(value):
    if not isinstance(value, dict) or set(value) - set(CHANNELS):
        raise ValueError('invalid_channel_settings')
    result = copy.deepcopy(DEFAULTS)
    for channel, raw in value.items():
        if not isinstance(raw, dict) or set(raw) - (set(DEFAULTS[channel]) | {'language'}):
            raise ValueError('invalid_channel_settings')
        row = result[channel]
        row.update(raw)
        if (type(row['enabled']) is not bool or type(row['privacy_confirmed']) is not bool
                or not isinstance(row['mode'], str) or row['mode'] not in {'review', 'automatic'}
                or type(row['daily_limit']) is not int or not 1 <= row['daily_limit'] <= 1000
                or type(row['retention_days']) is not int or not 1 <= row['retention_days'] <= 90
                or not isinstance(row.get('language'), str) or row['language'] not in LANGUAGES):
            raise ValueError('invalid_channel_settings')
        row['language'] = row.get('language', 'en-GB')
        if channel == 'email':
            if (not isinstance(row['provider_cleanup'], str) or row['provider_cleanup'] not in {'keep', 'trash_handled'}
                    or type(row['cleanup_confirmed']) is not bool):
                raise ValueError('invalid_channel_settings')
            if row['provider_cleanup'] != 'keep' and not row['cleanup_confirmed']:
                raise ValueError('email_cleanup_confirmation_required')
        if channel == 'phone':
            if type(row['turn_limit']) is not int or not 2 <= row['turn_limit'] <= MAX_CALL_TURNS:
                raise ValueError('invalid_channel_settings')
            if not isinstance(row['voice'], str) or row['voice'] not in VOICES:
                raise ValueError('invalid_channel_settings')
            if row['draco'] is not None and type(row['draco']) is not bool:
                raise ValueError('invalid_channel_settings')
            number = row['handover_number']
            backup = row['backup_number']
            if (type(row['auto_transfer']) is not bool or not isinstance(backup, str)
                    or (backup and (not number or not PHONE.fullmatch(backup) or backup == number or backup in bindings('phone')))
                    or (row['auto_transfer'] and not number)):
                raise ValueError('invalid_channel_settings')
            # A routed assistant number would hand a call back to the assistant.
            if (not isinstance(number, str) or number and (not PHONE.fullmatch(number) or number in bindings('phone'))):
                raise ValueError('invalid_channel_settings')
        if row['enabled'] and not row['privacy_confirmed']:
            raise ValueError('channel_privacy_confirmation_required')
    return result


def validate_grants(value):
    if (not isinstance(value, dict) or set(value) != set(CHANNELS)
            or any(type(value[channel]) is not bool for channel in CHANNELS)):
        raise ValueError('invalid_channel_grants')
    return value.copy()


def _read(storage, tenant, filename, default):
    try:
        return storage.read_json(tenant, filename)
    except FileNotFoundError:
        return copy.deepcopy(default)


def settings(storage, tenant):
    return validate(_read(storage, tenant, FILENAME, {}))


def grants(storage, tenant):
    from service.agent_modules import document, validate as module_config
    policy = document(storage, tenant)
    if policy is not None:
        try:
            config = module_config(policy)
        except ValueError:
            return {channel: False for channel in CHANNELS}
        return {channel: config['modules'][channel]['granted'] for channel in CHANNELS}
    try:
        return validate_grants(storage.read_json(tenant, GRANTS_FILE))
    except FileNotFoundError:
        from service.owner_connections import indexed
        return {name: bool(indexed(tenant, name)) for name in CHANNELS}


def bindings(channel):
    """Operator routes plus platform-assigned ones; a double claim routes nowhere."""
    from service import channel_routes
    return channel_routes.merge(operator_bindings(channel), channel)


def operator_bindings(channel):
    """Routes set in protected server settings by the operator."""
    name = {'email': 'V7_EMAIL_ROUTES_JSON', 'phone': 'V7_PHONE_ROUTES_JSON'}[channel]
    try:
        value = json.loads(os.getenv(name, '{}'))
        from retrieval.storage import Storage
        if not isinstance(value, dict) or len(value) > 1000:
            raise ValueError
        result = {}
        for recipient, tenant in value.items():
            normalized = address(recipient) if channel == 'email' else recipient
            if channel == 'phone' and (not isinstance(recipient, str) or not PHONE.fullmatch(recipient)):
                raise ValueError
            key = Storage.validate_tenant_key(tenant)
            if normalized in result:
                raise ValueError
            result[normalized] = key
        return result
    except (ValueError, TypeError, RecursionError):
        return {}  # Malformed global routing cannot select a default tenant.


def active(storage, tenant, channel, *, current=None):
    from flask import has_request_context
    from service.tenant_access import one_decision
    if has_request_context():  # Customer requests already share one reading.
        return _active(storage, tenant, channel, current)
    with one_decision():
        return _active(storage, tenant, channel, current)


def _active(storage, tenant, channel, current):
    from service.tenant_access import activation
    from service.agent_modules import decisions
    from service.channel_controls import enabled
    if channel not in CHANNELS or not enabled(storage, tenant, channel):
        return False
    decision = decisions(storage, tenant, (channel,))[channel]
    if not decision['allowed']:
        return False
    # A migrated decision already checked the authoritative module grant and
    # owner switch. Read the old grant file only for unmigrated businesses.
    if not decision['managed'] and not grants(storage, tenant)[channel]:
        return False
    from service.service_controls import blocked
    config = settings(storage, tenant)[channel] if current is None else current
    return config['enabled'] and activation(tenant)['active'] and not blocked(tenant, channel)


def configured_tenants():
    """Worker authority comes from operator-owned routes, never an admin cookie."""
    return sorted({tenant for channel in CHANNELS for tenant in bindings(channel).values()})


def inbox_bindings():
    """An inbox ID must be explicitly bound to an already routed address."""
    try:
        value = json.loads(os.getenv('V7_EMAIL_INBOX_ROUTES_JSON', '{}'))
        if not isinstance(value, dict) or len(value) > 1000:
            return {}
        routes, result = bindings('email'), {}
        for identifier, recipient in value.items():
            recipient = address(recipient)
            if not UUID.fullmatch(identifier) or recipient not in routes:
                return {}
            result[identifier] = recipient
        from service import channel_routes
        # An operator-verified forwarding address may replace the public address
        # of the same mailbox. Conflicting claims disable that inbox.
        claims = {}
        for identifier, tenant, recipient, sender in channel_routes.stored_inboxes():
            claims.setdefault(identifier, set()).add((tenant, recipient, sender))
        for identifier, owners in claims.items():
            if len(owners) == 1:
                tenant, recipient, sender = next(iter(owners))
                prior = result.get(identifier)
                if (routes.get(recipient) == tenant and
                        (prior is None or prior == recipient or
                         (prior == sender and routes.get(prior) == tenant))):
                    result[identifier] = recipient
                    continue
            result.pop(identifier, None)
        return result
    except (ValueError, TypeError, RecursionError):
        return {}


def email_senders():
    """Verified operator-owned senders may differ from a forwarding alias."""
    from service import channel_routes
    try:
        raw = json.loads(os.getenv('V7_EMAIL_SENDERS_JSON', '{}'))
        if not isinstance(raw, dict) or len(raw) > 1000:
            raise ValueError
        operator, result = operator_bindings('email'), {}
        for recipient, sender in raw.items():
            recipient, sender = address(recipient), address(sender)
            if recipient not in operator or recipient in result:
                raise ValueError
            result[recipient] = sender
        ownership = {}
        for recipient, tenant in operator.items():
            sender = result.get(recipient, recipient)
            if sender in ownership and ownership[sender] != tenant:
                raise ValueError
            ownership[sender] = tenant
    except (ValueError, TypeError, RecursionError):
        return {}
    routes = bindings('email')
    senders = {recipient: result.get(recipient, recipient) for recipient in operator if recipient in routes}
    stored = channel_routes.stored_senders()
    for recipient, tenant in routes.items():
        if recipient in senders or recipient not in stored or stored[recipient][0] != tenant:
            continue
        sender = stored[recipient][1]
        # One business's sending identity can never be used by another.
        if ownership.setdefault(sender, tenant) == tenant:
            senders[recipient] = sender
    return senders


def resend_key():
    # Preserve existing account-email settings; these variables are never edited
    # by a business owner or returned in channel setup responses.
    value = os.getenv('V7_CHANNEL_RESEND_API_KEY', '')
    if not value and os.getenv('SMTP_HOST', '').lower() == 'smtp.resend.com':
        value = os.getenv('SMTP_PASSWORD', '')
    return value if value.startswith('re_') else ''


def readiness(container, tenant):
    from service.business_management import revision
    # Derive the version and the preferences from the same document. Older
    # saved settings may omit defaults added by validate().
    try:
        raw = container.storage.read_json(tenant, FILENAME)
    except FileNotFoundError:
        raw = None
        current = validate({})
    else:
        current = validate(raw)
    from connectors import phone_draco
    allowed = grants(container.storage, tenant)
    from service import agent_modules, tenant_access
    from service.ai_disclosure import EMAIL_NOTICE
    policy = agent_modules.decisions(container.storage, tenant, CHANNELS)
    tenant_active = tenant_access.activation(tenant)['active']
    worker_enabled = os.getenv('V7_CHANNEL_WORKER', 'false') == 'true'
    state = {}
    for channel in CHANNELS:
        recipients = [recipient for recipient, key in bindings(channel).items() if key == tenant]
        ready = bool(recipients and (resend_key() and os.getenv('V7_EMAIL_WEBHOOK_SECRET') if channel == 'email'
                                   else os.getenv('V7_PHONE_AUTH_TOKEN') and os.getenv('V7_PHONE_ACCOUNT_SID')))
        from service.owner_connections import indexed
        own = indexed(tenant, channel)
        if own:
            ready = recipients == [own['recipient']]
        state[channel] = {'granted': allowed[channel], 'configured': ready, 'recipients': recipients,
                          'enabled': current[channel]['enabled'], 'mode': current[channel]['mode'],
                          'in_plan': policy[channel]['reason'] != 'plan_not_allowed',
                          'provider_cleanup_available': channel == 'email' and any(
                              recipient in recipients for recipient in inbox_bindings().values())}
        if channel == 'email':
            senders = email_senders()
            state[channel]['sending_addresses'] = sorted({senders[recipient] for recipient in recipients if recipient in senders})
            state[channel]['configured'] = ready and all(recipient in senders for recipient in recipients)
        else:
            state[channel]['draco_available'] = phone_draco.available()
            state[channel]['draco_default'] = phone_draco.selected(tenant, None)  # Used until the owner picks.
        # Configuration preflight only: this does not claim a successful live
        # delivery, queue connection, provider balance, or available AI credit.
        state[channel]['checks'] = {
            'permission': allowed[channel] and policy[channel]['allowed'],
            'routing': bool(state[channel]['configured']),
            'worker': worker_enabled,
            'business_active': tenant_active,
            'privacy': current[channel]['privacy_confirmed'],
        }
    return {'settings': current, 'revision': revision(raw), 'grants': allowed, 'channels': state,
            'worker_enabled': worker_enabled, 'email_notice': EMAIL_NOTICE}
