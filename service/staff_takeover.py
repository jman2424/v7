"""Staff takeover of web chat and WhatsApp: who holds a conversation, AI silence and staff replies."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
import json
import logging
import time
from typing import Any

from service import session_store
from service.business_operations import connection
from service.channel_activity import key as activity_key

CHANNELS = ('web', 'whatsapp')
# The AI returns by itself once staff have done nothing in a conversation for this long.
IDLE_SECONDS = 30 * 60
# Meta (and Twilio, which passes Meta's rule on) allows free-form replies only this
# long after the customer's last message.
WHATSAPP_WINDOW = 24 * 3600
# A web visitor's conversation token lasts a day, so an older chat cannot be answered.
ACTIVE_SECONDS = 24 * 3600
KEEP_SECONDS = 2 * 86400
MAX_TEXT = {'web': 4000, 'whatsapp': 1400}
ALL = '*'
INTENT = 'staff_reply'
HANDLING = 'team_handling'
WEB_NOTICE = 'Your message has been sent to the team. A person will reply here.'
WEB_RETURNED = 'The team stepped in on this chat. Send your message again to carry on with the AI assistant.'

_LOG = logging.getLogger(__name__)
_migrated = False


class TakeoverError(ValueError):
    """A refused action. ``holder`` names the colleague who has the conversation, if any."""

    def __init__(self, code: str, holder: str = ''):
        super().__init__(code)
        self.code, self.holder = code, holder


@dataclass(frozen=True)
class Hold:
    """The state of one conversation at one moment."""

    held: bool = False
    scope: str = ''  # 'chat' for this conversation, 'all' for a whole-business takeover
    holder: str = ''
    name: str = ''
    started: float = 0
    expires: float = 0
    # Counts of claims so far. An AI reply that began before a claim must not be sent.
    marker: tuple[int, int] = (0, 0)


@contextmanager
def _database(tenant: str, *, write: bool = False) -> Iterator[Any]:
    """The tenant-scoped transaction, or None before the PostgreSQL migration is applied."""
    global _migrated
    with connection(tenant, write=write) as db:
        if session_store._using_postgres():
            if not _migrated:
                row = db.execute("SELECT to_regclass('v7_private.staff_takeovers') IS NOT NULL AS ready").fetchone()
                _migrated = bool(row['ready'])
            yield db if _migrated else None
            return
        db.execute('''CREATE TABLE IF NOT EXISTS staff_takeovers (
            tenant TEXT NOT NULL, channel TEXT NOT NULL, session_id TEXT NOT NULL,
            mode TEXT NOT NULL DEFAULT '', holder TEXT NOT NULL DEFAULT '', holder_name TEXT NOT NULL DEFAULT '',
            claims INTEGER NOT NULL DEFAULT 0, started DOUBLE PRECISION NOT NULL DEFAULT 0,
            active DOUBLE PRECISION NOT NULL DEFAULT 0, ended DOUBLE PRECISION NOT NULL DEFAULT 0,
            inbound DOUBLE PRECISION NOT NULL DEFAULT 0, seen DOUBLE PRECISION NOT NULL DEFAULT 0,
            route TEXT NOT NULL DEFAULT '', PRIMARY KEY(tenant,channel,session_id))''')
        db.execute('''CREATE TABLE IF NOT EXISTS staff_messages (
            tenant TEXT NOT NULL, channel TEXT NOT NULL, session_id TEXT NOT NULL, seq INTEGER NOT NULL,
            request_id TEXT NOT NULL, actor TEXT NOT NULL, body TEXT NOT NULL, state TEXT NOT NULL,
            created DOUBLE PRECISION NOT NULL, PRIMARY KEY(tenant,channel,session_id,seq),
            UNIQUE(tenant,request_id))''')
        yield db


def included(tenant: str) -> bool:
    """Business and Scale include takeover. A business with no active plan does not."""
    from service import subscriptions
    from service.plan_catalog import PLANS
    if subscriptions.internal_business(tenant):
        return True
    state = subscriptions.plan_state(tenant)
    return bool(state and PLANS.get(state['active_plan'] or '', {}).get('staff_takeover'))


def _row(db: Any, tenant: str, channel: str, session_id: str) -> dict[str, Any]:
    row = db.execute('SELECT * FROM staff_takeovers WHERE tenant=? AND channel=? AND session_id=?',
                     (tenant, channel, session_id)).fetchone()
    return dict(row) if row else {}


def _state(chat: dict[str, Any], everyone: dict[str, Any], now: float) -> Hold:
    marker = (chat.get('claims', 0), everyone.get('claims', 0))
    if chat.get('mode') == 'human' and now < chat['active'] + IDLE_SECONDS:
        return Hold(True, 'chat', chat['holder'], chat['holder_name'], chat['started'],
                    chat['active'] + IDLE_SECONDS, marker)
    if everyone.get('mode') == 'human' and now < everyone['active'] + IDLE_SECONDS:
        # One chat can be handed back while the rest stay with the team.
        if not (chat.get('mode') == 'ai' and chat['ended'] >= everyone['started']):
            return Hold(True, 'all', everyone['holder'], everyone['holder_name'], everyone['started'],
                        everyone['active'] + IDLE_SECONDS, marker)
    return Hold(marker=marker)


def _read(db: Any, tenant: str, channel: str, session_id: str, now: float) -> Hold:
    rows = {row['channel']: dict(row) for row in db.execute(
        'SELECT * FROM staff_takeovers WHERE tenant=? AND ((channel=? AND session_id=?) OR (channel=? AND session_id=?))',
        (tenant, channel, session_id, ALL, ALL)).fetchall()}
    return _state(rows.get(channel, {}), rows.get(ALL, {}), now)


def snapshot(tenant: str, channel: str, session_id: str) -> Hold:
    """Read before the AI starts. A failed read raises: the AI must not talk over a person."""
    if channel not in CHANNELS:
        return Hold()
    with _database(tenant) as db:
        return _read(db, tenant, channel, session_id, time.time()) if db else Hold()


def interrupted(tenant: str, channel: str, session_id: str, before: Hold) -> bool:
    """True when a person has, or has had, this chat since ``before``: drop the AI's reply."""
    now = snapshot(tenant, channel, session_id)
    return now.held or now.marker != before.marker


def _prune(db: Any, tenant: str, now: float) -> None:
    old = now - KEEP_SECONDS
    db.execute('DELETE FROM staff_takeovers WHERE tenant=? AND channel<>? AND inbound<? AND active<? AND ended<? AND seen<?',
               (tenant, ALL, old, old, old, old))
    db.execute('DELETE FROM staff_messages WHERE tenant=? AND created<?', (tenant, old))


def _claim(db: Any, tenant: str, channel: str, session_id: str, user: dict[str, Any], now: float) -> None:
    db.execute('''INSERT INTO staff_takeovers(tenant,channel,session_id,mode,holder,holder_name,claims,started,active)
                  VALUES(?,?,?,'human',?,?,1,?,?) ON CONFLICT(tenant,channel,session_id) DO UPDATE SET
                  mode='human',holder=excluded.holder,holder_name=excluded.holder_name,
                  claims=staff_takeovers.claims+1,started=excluded.started,active=excluded.active''',
               (tenant, channel, session_id, user['id'], str(user.get('email') or 'Team member'), now, now))


def _require(db: Any) -> None:
    if db is None:
        raise TakeoverError('takeover_not_ready')


def claim(tenant: str, channel: str, session_id: str, user: dict[str, Any], *, override: bool = False) -> Hold:
    """First claim wins. ``override`` lets an owner take a chat from a colleague."""
    if channel not in CHANNELS:
        raise TakeoverError('takeover_channel_unsupported')
    return _take(tenant, channel, session_id, 'chat', user, override)


def claim_all(tenant: str, user: dict[str, Any], *, override: bool = False) -> Hold:
    """Hold every web and WhatsApp chat of one business, including new ones."""
    return _take(tenant, ALL, ALL, 'all', user, override)


def _take(tenant, channel, session_id, scope, user, override):
    now = time.time()
    with _database(tenant, write=True) as db:
        _require(db)
        _prune(db, tenant, now)
        current = _read(db, tenant, channel, session_id, now)
        if current.held and current.scope == scope and current.holder != user['id'] and not override:
            raise TakeoverError('takeover_held', current.name)
        if not (current.held and current.scope == scope and current.holder == user['id']):
            _claim(db, tenant, channel, session_id, user, now)
        else:
            _touch(db, tenant, channel, session_id, now)
        return _read(db, tenant, channel, session_id, now)


def _touch(db: Any, tenant: str, channel: str, session_id: str, now: float) -> None:
    db.execute("UPDATE staff_takeovers SET active=? WHERE tenant=? AND channel=? AND session_id=? AND mode='human'",
               (now, tenant, channel, session_id))


def release(tenant: str, channel: str, session_id: str, user: dict[str, Any], *, owner: bool = False) -> Hold:
    """Give one chat back to the AI at once. Repeating it is harmless."""
    now = time.time()
    with _database(tenant, write=True) as db:
        _require(db)
        current = _read(db, tenant, channel, session_id, now)
        if not current.held:
            return current
        if current.holder != user['id'] and not owner:
            raise TakeoverError('takeover_held', current.name)
        db.execute('''INSERT INTO staff_takeovers(tenant,channel,session_id,mode,ended) VALUES(?,?,?,'ai',?)
                      ON CONFLICT(tenant,channel,session_id) DO UPDATE SET mode='ai',ended=excluded.ended''',
                   (tenant, channel, session_id, now))
        return _read(db, tenant, channel, session_id, now)


def release_all(tenant: str, user: dict[str, Any], *, owner: bool = False) -> None:
    """End a whole-business takeover. Staff return their own chats too; an owner returns every chat."""
    now = time.time()
    with _database(tenant, write=True) as db:
        _require(db)
        current = _state({}, _row(db, tenant, ALL, ALL), now)
        if current.held and current.holder != user['id'] and not owner:
            raise TakeoverError('takeover_held', current.name)
        db.execute("UPDATE staff_takeovers SET mode='ai',ended=? WHERE tenant=? AND mode='human' AND (channel=? OR ?=1 OR holder=?)",
                   (now, tenant, ALL, int(owner), user['id']))


def note_inbound(tenant: str, session_id: str, stamp: float, route: dict[str, str]) -> None:
    """Remember when a WhatsApp customer last wrote and which business number they wrote to."""
    with _database(tenant, write=True) as db:
        if db is None:
            return
        _prune(db, tenant, time.time())
        db.execute('''INSERT INTO staff_takeovers(tenant,channel,session_id,inbound,route) VALUES(?,'whatsapp',?,?,?)
                      ON CONFLICT(tenant,channel,session_id) DO UPDATE SET inbound=excluded.inbound,route=excluded.route
                      WHERE staff_takeovers.inbound<=excluded.inbound''',
                   (tenant, session_id, stamp, json.dumps(route)))


def reply(tenant: str, channel: str, session_id: str, user: dict[str, Any], text: str,
          request_id: str) -> tuple[dict[str, Any], bool]:
    """Reserve one staff reply. Returns the message and whether this call created it.

    Web replies are ready for the visitor at once. A WhatsApp reply stays 'sending'
    until the provider answers; the same ``request_id`` is never sent twice.
    """
    if channel not in CHANNELS:
        raise TakeoverError('takeover_channel_unsupported')
    now = time.time()
    with _database(tenant, write=True) as db:
        _require(db)
        known = db.execute('SELECT * FROM staff_messages WHERE tenant=? AND request_id=?',
                           (tenant, request_id)).fetchone()
        if known:
            if (known['channel'], known['session_id'], known['actor'], known['body']) != (
                    channel, session_id, user['id'], text):
                raise TakeoverError('request_conflict')
            return dict(known), False
        current = _read(db, tenant, channel, session_id, now)
        if not current.held:
            raise TakeoverError('takeover_required')
        if current.scope == 'chat' and current.holder != user['id']:
            raise TakeoverError('takeover_held', current.name)
        chat = _row(db, tenant, channel, session_id)
        if channel == 'whatsapp':
            if not chat.get('route') or now >= chat['inbound'] + WHATSAPP_WINDOW:
                raise TakeoverError('whatsapp_window_closed')
        if current.scope == 'all':
            # Whoever answers first keeps the chat, so two people never answer one customer.
            _claim(db, tenant, channel, session_id, user, now)
        _touch(db, tenant, channel, session_id, now)
        everyone = _row(db, tenant, ALL, ALL)
        if _state({}, everyone, now).held:
            _touch(db, tenant, ALL, ALL, now)
        _prune(db, tenant, now)
        last = db.execute('SELECT COALESCE(MAX(seq),0) AS seq FROM staff_messages WHERE tenant=? AND channel=? AND session_id=?',
                          (tenant, channel, session_id)).fetchone()['seq']
        # Numbers follow the clock. Old replies are pruned, and a number must never be
        # reused: it identifies the reply in saved history and in the visitor's open chat.
        message = {'tenant': tenant, 'channel': channel, 'session_id': session_id, 'seq': max(last + 1, int(now)),
                   'request_id': request_id, 'actor': user['id'], 'body': text,
                   'state': 'sent' if channel == 'web' else 'sending', 'created': now}
        db.execute('''INSERT INTO staff_messages(tenant,channel,session_id,seq,request_id,actor,body,state,created)
                      VALUES(?,?,?,?,?,?,?,?,?)''', tuple(message.values()))
    return message, True


def settle(message: dict[str, Any], state: str) -> dict[str, Any]:
    """Record what the provider said about a WhatsApp reply: sent, failed or uncertain."""
    with _database(message['tenant'], write=True) as db:
        db.execute("UPDATE staff_messages SET state=? WHERE tenant=? AND request_id=? AND state='sending'",
                   (state, message['tenant'], message['request_id']))
    return {**message, 'state': state}


def route(tenant: str, session_id: str) -> dict[str, str]:
    with _database(tenant) as db:
        saved = _row(db, tenant, 'whatsapp', session_id).get('route') if db else ''
    return json.loads(saved) if saved else {}


def visitor_updates(tenant: str, session_id: str, after: int) -> tuple[Hold, list[dict[str, Any]]]:
    """What a web visitor's open chat should show: staff replies after ``after`` and who is answering."""
    now = time.time()
    with _database(tenant) as db:
        if db is None:
            return Hold(), []
        state = _read(db, tenant, 'web', session_id, now)
        rows = db.execute("SELECT seq,body FROM staff_messages WHERE tenant=? AND channel='web' AND session_id=? "
                          "AND seq>? ORDER BY seq LIMIT 50", (tenant, session_id, after)).fetchall()
        if state.scope == 'chat':
            db.execute("UPDATE staff_takeovers SET seen=? WHERE tenant=? AND channel='web' AND session_id=? AND seen<?",
                       (now, tenant, session_id, now - 15))
    return state, [dict(row) for row in rows]


def overview(tenant: str) -> tuple[Hold, list[tuple[str, str, Hold]]]:
    """The whole-business hold and every individually held chat."""
    now = time.time()
    with _database(tenant) as db:
        if db is None:
            return Hold(), []
        rows = [dict(row) for row in db.execute(
            'SELECT * FROM staff_takeovers WHERE tenant=? AND mode<>?', (tenant, '')).fetchall()]
    everyone = next((row for row in rows if row['channel'] == ALL), {})
    chats = [(row['channel'], row['session_id'], _state(row, everyone, now)) for row in rows if row['channel'] != ALL]
    return _state({}, everyone, now), chats


def details(tenant: str, channel: str, session_id: str) -> dict[str, Any]:
    """One conversation for the console: hold, reply window and the state of recent staff replies."""
    now = time.time()
    with _database(tenant) as db:
        if db is None:
            raise TakeoverError('takeover_not_ready')
        chat = _row(db, tenant, channel, session_id)
        state = _state(chat, _row(db, tenant, ALL, ALL), now)
        sent = {row['seq']: row['state'] if row['state'] != 'sending' or now - row['created'] < 60 else 'uncertain'
                for row in db.execute('SELECT seq,state,created FROM staff_messages WHERE tenant=? AND channel=? AND session_id=?',
                                      (tenant, channel, session_id)).fetchall()}
        if channel == 'whatsapp' and sent:
            # The provider can accept a message and report a failure moments later.
            traces = {activity_key(tenant, channel, event_id(session_id, seq)): seq for seq in sent}
            for row in db.execute("SELECT trace,stage FROM channel_activity WHERE tenant=? AND channel='whatsapp' "
                                  "AND stage IN ('failed','delivered','read') AND trace IN (" +
                                  ','.join('?' * len(traces)) + ') ORDER BY stamp', (tenant, *traces)).fetchall():
                sent[traces[row['trace']]] = row['stage']
    window = None
    if channel == 'whatsapp':
        window = chat['inbound'] + WHATSAPP_WINDOW if chat.get('route') else 0
    return {'hold': state, 'window_ends': window, 'seen': chat.get('seen') or None, 'states': sent}


def event_id(session_id: str, seq: int) -> str:
    """The message reference of a staff reply in the saved conversation history."""
    return f'{session_id}:staff:{seq}'


def erase(tenant: str, session_id: str) -> None:
    with _database(tenant, write=True) as db:
        if db is None:
            return
        for table in ('staff_messages', 'staff_takeovers'):
            db.execute(f'DELETE FROM {table} WHERE tenant=? AND session_id=?', (tenant, session_id))


def remember(memory: Any, channel: str, session_id: str, role: str, text: str) -> None:
    """Add a turn the AI took no part in, so it has the context when the chat returns to it."""
    _edit_history(memory, channel, session_id, lambda rows: [*rows, {
        'role': role, 'content': (text if role == 'user' else 'Team member: ' + text)[:4000]}])


def forget_exchange(memory: Any, channel: str, session_id: str, text: str) -> None:
    """Remove the AI's saved answer to ``text``, because the customer never received it."""
    def edit(rows):
        if (len(rows) > 1 and rows[-1].get('role') == 'assistant'
                and rows[-2] == {'role': 'user', 'content': text[:4000]}):
            return rows[:-2]
        return rows
    _edit_history(memory, channel, session_id, edit)


def _edit_history(memory, channel, session_id, edit):
    from service.conversation_memory import bounded_history
    try:
        with memory.turn(session_id, channel=channel):
            config = memory.configuration()
            rows = list(memory.get(session_id, 'conversation_history') or [])
            memory.set(session_id, 'conversation_history', bounded_history(edit(rows), config),
                       config['retention_minutes'] * 60)
    except Exception as exc:
        # The saved conversation is complete either way; only the AI's context is shorter.
        _LOG.warning('TAKEOVER stage=memory outcome=failed error_type=%s', type(exc).__name__)
