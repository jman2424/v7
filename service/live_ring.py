"""Tenant-scoped live ringing notifications when a customer wants a real person.

Works across Phone, Website chat and WhatsApp. Uses the tenant's SQLite or
PostgreSQL database (with RLS), falling back cleanly to a bounded in-process
store before the PostgreSQL migration is applied so live alerts never block
a call or chat.
"""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
import logging
import re
import secrets
from threading import Lock
import time
from typing import Any

from service import session_store
from service.business_operations import connection

_LOG = logging.getLogger(__name__)
_CHANNELS = frozenset({'phone', 'web', 'whatsapp'})
_DIAL_STATES = frozenset({'ringing_team', 'ringing_backup', 'dashboard_only', 'connected', 'missed'})
_STATUSES = frozenset({'ringing', 'answered', 'dismissed'})
_ALERT_ID = re.compile(r'[a-f0-9]{32}\Z')

TTL_SECONDS = 300  # 5 minutes active ring window
MAX_PER_TENANT = 10

_migrated = False
_mem_lock = Lock()
_mem_alerts: dict[str, list[dict[str, Any]]] = {}


def _clean_text(value: object, limit: int) -> str:
    if not isinstance(value, str):
        return ''
    text = ' '.join(value.replace('\x00', '').split())
    return text[:limit]


def _mask_caller(channel: str, caller: str) -> str:
    text = _clean_text(caller, 64)
    if not text or text == 'anonymous':
        return 'Website visitor' if channel == 'web' else 'Caller'
    if channel == 'phone' and len(text) > 6 and text.startswith('+'):
        return text[:4] + '••••' + text[-3:]
    if channel == 'whatsapp' and len(text) > 6:
        digits = text.removeprefix('wa:').lstrip('+')
        if len(digits) > 6:
            return '+' + digits[:3] + '••••' + digits[-3:]
    return text


@contextmanager
def _database(tenant: str, *, write: bool = False) -> Iterator[Any]:
    global _migrated
    with connection(tenant, write=write) as db:
        if session_store._using_postgres():
            if not _migrated:
                row = db.execute("SELECT to_regclass('v7_private.live_ring_alerts') IS NOT NULL AS ready").fetchone()
                _migrated = bool(row['ready'])
            yield db if _migrated else None
            return
        db.execute('''CREATE TABLE IF NOT EXISTS live_ring_alerts (
            tenant TEXT NOT NULL,
            id TEXT NOT NULL,
            channel TEXT NOT NULL,
            caller TEXT NOT NULL DEFAULT '',
            summary TEXT NOT NULL DEFAULT '',
            dial_state TEXT NOT NULL DEFAULT 'dashboard_only',
            action_section TEXT NOT NULL DEFAULT 'conversations',
            reference TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'ringing',
            created DOUBLE PRECISION NOT NULL,
            expires DOUBLE PRECISION NOT NULL,
            PRIMARY KEY (tenant, id)
        )''')
        yield db


def _mem_prune(tenant: str, now: float) -> list[dict[str, Any]]:
    rows = [row for row in _mem_alerts.get(tenant, []) if row['expires'] > now]
    if rows:
        _mem_alerts[tenant] = rows[-MAX_PER_TENANT:]
    else:
        _mem_alerts.pop(tenant, None)
    return _mem_alerts.get(tenant, [])


def ring(
    tenant: str,
    *,
    channel: str,
    caller: str = '',
    summary: str = '',
    dial_state: str = 'dashboard_only',
    action_section: str = 'conversations',
    reference: str = '',
) -> dict[str, Any]:
    """Record an active live-ring notification for one tenant."""
    if channel not in _CHANNELS:
        raise ValueError('invalid_ring_channel')
    if dial_state not in _DIAL_STATES:
        dial_state = 'dashboard_only'
    now = time.time()
    alert = {
        'id': secrets.token_hex(16),
        'tenant': tenant,
        'channel': channel,
        'caller': _mask_caller(channel, caller),
        'summary': _clean_text(summary, 200) or 'Customer asked to speak with a real person.',
        'dial_state': dial_state,
        'action_section': _clean_text(action_section, 48) or 'conversations',
        'reference': _clean_text(reference, 64),
        'status': 'ringing',
        'created': now,
        'expires': now + TTL_SECONDS,
    }
    try:
        with _database(tenant, write=True) as db:
            if db is not None:
                db.execute('DELETE FROM live_ring_alerts WHERE tenant=? AND expires<=?', (tenant, now))
                # Deduplicate rapid retries on the same reference while ringing.
                if alert['reference']:
                    existing = db.execute(
                        "SELECT id FROM live_ring_alerts WHERE tenant=? AND reference=? AND status='ringing' AND expires>?",
                        (tenant, alert['reference'], now),
                    ).fetchone()
                    if existing:
                        db.execute(
                            'UPDATE live_ring_alerts SET dial_state=?, summary=?, expires=? WHERE tenant=? AND id=?',
                            (alert['dial_state'], alert['summary'], alert['expires'], tenant, existing['id']),
                        )
                        return {**alert, 'id': existing['id']}
                db.execute(
                    'INSERT INTO live_ring_alerts (tenant,id,channel,caller,summary,dial_state,'
                    'action_section,reference,status,created,expires) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                    (
                        tenant, alert['id'], alert['channel'], alert['caller'], alert['summary'],
                        alert['dial_state'], alert['action_section'], alert['reference'],
                        alert['status'], alert['created'], alert['expires'],
                    ),
                )
                return alert
    except Exception as exc:
        _LOG.warning('live_ring_store_fallback error_type=%s', type(exc).__name__)
    with _mem_lock:
        rows = _mem_prune(tenant, now)
        if alert['reference']:
            for row in rows:
                if row['reference'] == alert['reference'] and row['status'] == 'ringing':
                    row['dial_state'] = alert['dial_state']
                    row['summary'] = alert['summary']
                    row['expires'] = alert['expires']
                    return dict(row)
        rows.append(alert)
        _mem_alerts[tenant] = rows[-MAX_PER_TENANT:]
    return dict(alert)


def update_dial_state(
    tenant: str,
    reference_or_id: str,
    dial_state: str,
    *,
    status: str | None = None,
) -> bool:
    """Update a phone handover alert as Twilio moves from primary -> backup -> connected/missed."""
    if not reference_or_id or dial_state not in _DIAL_STATES:
        return False
    if status is not None and status not in _STATUSES:
        return False
    now = time.time()
    try:
        with _database(tenant, write=True) as db:
            if db is not None:
                if status:
                    cur = db.execute(
                        'UPDATE live_ring_alerts SET dial_state=?, status=? '
                        'WHERE tenant=? AND (id=? OR reference=?) AND expires>?',
                        (dial_state, status, tenant, reference_or_id, reference_or_id, now),
                    )
                else:
                    cur = db.execute(
                        'UPDATE live_ring_alerts SET dial_state=? '
                        'WHERE tenant=? AND (id=? OR reference=?) AND expires>?',
                        (dial_state, tenant, reference_or_id, reference_or_id, now),
                    )
                return bool(cur.rowcount)
    except Exception as exc:
        _LOG.warning('live_ring_update_fallback error_type=%s', type(exc).__name__)
    with _mem_lock:
        for row in _mem_prune(tenant, now):
            if row['id'] == reference_or_id or row['reference'] == reference_or_id:
                row['dial_state'] = dial_state
                if status:
                    row['status'] = status
                return True
    return False


def active(tenant: str) -> list[dict[str, Any]]:
    """Return active ringing alerts for one tenant, newest first."""
    now = time.time()
    try:
        with _database(tenant, write=False) as db:
            if db is not None:
                rows = db.execute(
                    "SELECT id,channel,caller,summary,dial_state,action_section,reference,status,created,expires "
                    "FROM live_ring_alerts WHERE tenant=? AND status='ringing' AND expires>? "
                    "ORDER BY created DESC LIMIT ?",
                    (tenant, now, MAX_PER_TENANT),
                ).fetchall()
                return [dict(row) for row in rows]
    except Exception as exc:
        _LOG.warning('live_ring_read_fallback error_type=%s', type(exc).__name__)
    with _mem_lock:
        rows = [
            {k: row[k] for k in ('id', 'channel', 'caller', 'summary', 'dial_state',
                                 'action_section', 'reference', 'status', 'created', 'expires')}
            for row in _mem_prune(tenant, now)
            if row['status'] == 'ringing'
        ]
    rows.sort(key=lambda item: item['created'], reverse=True)
    return rows[:MAX_PER_TENANT]


def acknowledge(tenant: str, alert_id: str, status: str = 'answered') -> dict[str, Any] | None:
    """Stop ringing for one tenant alert when staff answers or dismisses it."""
    if not _ALERT_ID.fullmatch(alert_id) or status not in {'answered', 'dismissed'}:
        raise ValueError('invalid_ring_ack')
    now = time.time()
    try:
        with _database(tenant, write=True) as db:
            if db is not None:
                row = db.execute(
                    'SELECT id,channel,caller,summary,dial_state,action_section,reference,status,created,expires '
                    'FROM live_ring_alerts WHERE tenant=? AND id=?',
                    (tenant, alert_id),
                ).fetchone()
                if not row:
                    return None
                db.execute(
                    'UPDATE live_ring_alerts SET status=? WHERE tenant=? AND id=?',
                    (status, tenant, alert_id),
                )
                return {**dict(row), 'status': status}
    except Exception as exc:
        _LOG.warning('live_ring_ack_fallback error_type=%s', type(exc).__name__)
    with _mem_lock:
        for row in _mem_prune(tenant, now):
            if row['id'] == alert_id:
                row['status'] = status
                return {k: row[k] for k in ('id', 'channel', 'caller', 'summary', 'dial_state',
                                            'action_section', 'reference', 'status', 'created', 'expires')}
    return None


def clear(tenant: str) -> None:
    """Clear stored live-ring alerts for one tenant (used in tests and tenant resets)."""
    try:
        with _database(tenant, write=True) as db:
            if db is not None:
                db.execute('DELETE FROM live_ring_alerts WHERE tenant=?', (tenant,))
    except Exception:
        pass
    with _mem_lock:
        _mem_alerts.pop(tenant, None)
