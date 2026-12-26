"""Verify customer-owned Twilio routes and Resend domains against fixed provider APIs."""
from __future__ import annotations

import base64
import re
import time

import requests


class SetupError(ValueError):
    """Only these public codes may be returned to the owner console."""


def _api(url, *, account='', token, params=None, create=None):
    headers = {'User-Agent': 'VertexSeven/1.0 channel-setup'}
    if not account:
        headers['Authorization'] = 'Bearer ' + token
    try:
        response = requests.request('POST' if create else 'GET', url, params=params, json=create,
                                    auth=(account, token) if account else None, headers=headers,
                                    allow_redirects=False, timeout=(3, 7))
        if response.status_code in (401, 403):
            raise SetupError('provider_access_denied')
        if response.status_code == 429:
            raise SetupError('provider_rate_limited')
        if not 200 <= response.status_code < 300 or len(response.content) > 2_000_000:
            raise SetupError('provider_unavailable')
        value = response.json()
    except (requests.RequestException, ValueError) as exc:
        if isinstance(exc, SetupError):
            raise
        raise SetupError('provider_unavailable') from None
    if not isinstance(value, dict):
        raise SetupError('provider_unavailable')
    return value


def _rows(body, key):
    rows = body.get(key)
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise SetupError('provider_unavailable')
    return rows


def twilio(channel, recipient, account, token, endpoint):
    """A number must belong to this authenticated account and already point at V7."""
    if not re.fullmatch(r'AC[0-9a-fA-F]{32}', account) or not re.fullmatch(r'[0-9a-fA-F]{32}', token):
        raise SetupError('invalid_twilio_details')
    auth = {'account': account, 'token': token}
    if channel == 'phone':
        body = _api(f'https://api.twilio.com/2010-04-01/Accounts/{account}/IncomingPhoneNumbers.json',
                    params={'PhoneNumber': recipient}, **auth)
        row = next((r for r in _rows(body, 'incoming_phone_numbers') if r.get('account_sid') == account
                    and r.get('phone_number') == recipient), None)
        if not row:
            raise SetupError('number_not_found')
        if not isinstance(row.get('capabilities'), dict) or row['capabilities'].get('voice') is not True:
            raise SetupError('voice_unavailable')
        if (row.get('voice_application_sid') or row.get('trunk_sid') or row.get('voice_url') != endpoint
                or row.get('voice_method') != 'POST'):
            raise SetupError('callback_required')
    else:
        root = 'https://messaging.twilio.com/v2/Channels/Senders'
        body = _api(root, params={'Channel': 'whatsapp', 'PageSize': 100}, **auth)
        target = 'whatsapp:' + recipient
        row = next((r for r in _rows(body, 'senders') if r.get('sender_id') == target), None)
        if not row:
            raise SetupError('number_not_found')
        if 'webhook' not in row and re.fullmatch(r'XE[0-9a-fA-F]{32}', str(row.get('sid'))):
            row = _api(root + '/' + row['sid'], **auth)
        if (row.get('sender_id') != target or row.get('account_sid', account) != account
                or row.get('status') != 'ONLINE'):
            raise SetupError('sender_not_online')
        hook = row.get('webhook')
        if not isinstance(hook, dict) or hook.get('callback_url') != endpoint or hook.get('callback_method') != 'POST':
            raise SetupError('callback_required')
    return auth


def resend(recipient, token, endpoint):
    """Only a verified custom domain with both capabilities can send and receive."""
    if not re.fullmatch(r're_[A-Za-z0-9_-]{12,180}', token):
        raise SetupError('invalid_resend_key')
    root = 'https://api.resend.com'
    domains = _api(root + '/domains', token=token, params={'limit': 100})
    name = recipient.split('@')[1]
    domain = next((d for d in _rows(domains, 'data') if d.get('name') == name), {})
    flags = domain.get('capabilities')
    if (domain.get('status') != 'verified' or not isinstance(flags, dict)
            or any(flags.get(c) != 'enabled' for c in ('sending', 'receiving'))):
        raise SetupError('domain_not_ready')
    # Reuse this workspace's endpoint on retry. No changes to other webhooks.
    hooks = _api(root + '/webhooks', token=token, params={'limit': 100})
    match = next((h for h in _rows(hooks, 'data') if h.get('endpoint') == endpoint), None)
    # Leave room for the next request on accounts with a low per-second limit.
    time.sleep(1)
    if match:
        if not re.fullmatch('[a-fA-F0-9-]{36}', str(match.get('id'))):
            raise SetupError('provider_unavailable')
        hook = _api(root + '/webhooks/' + match['id'], token=token)
        if (hook.get('endpoint') != endpoint or hook.get('status') != 'enabled'
                or not isinstance(hook.get('events'), list) or 'email.received' not in hook['events']):
            raise SetupError('webhook_disabled')
    else:
        if hooks.get('has_more'):
            raise SetupError('provider_page_limit')
        hook = _api(root + '/webhooks', token=token, create={'endpoint': endpoint, 'events': ['email.received']})
    secret = hook.get('signing_secret')
    if not isinstance(secret, str) or not secret.startswith('whsec_'):
        raise SetupError('webhook_disabled')
    try:
        key = base64.b64decode(secret[6:] + '=' * (-len(secret[6:]) % 4), validate=True)
    except ValueError:
        raise SetupError('webhook_disabled') from None
    if len(key) < 16:
        raise SetupError('webhook_disabled')
    return {'token': token, 'secret': secret}
