"""One tenant-scoped inbox over saved website, WhatsApp, phone and email conversations. Read only."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime, timezone
import json
import time
from typing import Any

from service import business_operations as operations
from service.channel_activity import WINDOW, key as activity_key
from service.conversation_views import conversation_message, conversation_ref

# Phone and email wording belongs to the owner; the caller decides who may read it.
PRIVATE_CHANNELS = ('phone', 'email')
MAX_OFFSET = 2000
THREAD_MESSAGES = 200
SEARCHED_OPERATIONS = 5000
# A caller is prompted every few seconds, so a longer silence is not evidence of a live call.
LIVE_SECONDS = 180
TRANSFER_SECONDS = 16 * 60
CALL_SECONDS = 45 * 60
_ATTENTION = ('needs_review', 'failed', 'uncertain')
_WORKING = ('queued', 'processing', 'approved', 'sending', 'executing')
_EVENTS = "('msg_in','msg_out','navigation_click')"


def _events(tenant: str, sql: str, args: Iterable[Any]) -> list[dict[str, Any]]:
    from service import session_store
    from service.analytics_db import _conn, _ensure_ready
    _ensure_ready()
    if session_store._using_postgres():
        from psycopg.rows import dict_row
        with session_store.postgres_connection(tenant) as db, db.cursor(row_factory=dict_row) as cursor:
            statement = sql.replace('?', '%s').replace('{schema}', 'v7_private.')
            return [dict(row) for row in cursor.execute(statement, tuple(args)).fetchall()]
    with _conn() as db:
        return [dict(row) for row in db.execute(sql.replace('{schema}', ''), tuple(args)).fetchall()]


def search_filters(terms: list[str], tenant: str, *, contacts: bool) -> tuple[list[str], list[Any]]:
    """One predicate per search word over saved messages ``m``, optionally matching the customer's contact."""
    filters: list[str] = []
    args: list[Any] = []
    for term in terms:
        predicate = "LOWER(COALESCE(m.text,'') || ' ' || m.channel || ' ' || CAST(m.ts_utc AS TEXT)) LIKE ? ESCAPE '!'"
        args.append(term)
        if contacts:
            # Build the matching identifier sets once per term, including on SQLite.
            # A correlated lookup would scan every tenant contact for each message.
            matched = ("FROM {schema}leads WHERE tenant=? AND "
                       "LOWER(COALESCE(name,'') || ' ' || COALESCE(phone,'')) LIKE ? ESCAPE '!'")
            predicate += (f" OR m.lead_id IN (SELECT lead_id {matched} AND lead_id NOT IN ('','unknown'))"
                          f" OR m.session_id IN (SELECT last_session_id {matched} "
                          "AND last_session_id NOT IN ('','unknown'))")
            args.extend([tenant, term, tenant, term])
        filters.append('(' + predicate + ')')
    return filters, args


def _iso(stamp: float) -> str:
    return datetime.fromtimestamp(stamp, timezone.utc).isoformat()


def _stamp(value: str) -> float:
    try:
        parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except ValueError:
        return 0.0
    return (parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)).timestamp()


def _brief(value: Any) -> str:
    return ' '.join(str(value or '').split())[:240]


def _message_threads(tenant: str, secret: str | bytes, *, since: float | None, channel: str, terms: list[str],
                     contacts: bool, attention: bool, limit: int) -> list[dict[str, Any]]:
    filters, found = search_filters(terms, tenant, contacts=contacts)
    match = 'MAX(CASE WHEN ' + ' AND '.join(filters) + ' THEN m.id END)' if filters else 'NULL'
    received = "MAX(CASE WHEN m.event_type='msg_in' THEN m.id END)"
    answered = "COALESCE(MAX(CASE WHEN m.event_type='msg_out' THEN m.id END),0)"
    having, args = [], [*found, tenant]
    scope = ''
    if channel:
        scope = ' AND LOWER(channel)=?'
        args.append(channel)
    if since is not None:
        having.append('MAX(m.ts_utc)>=?')
        args.append(datetime.fromtimestamp(since, timezone.utc).replace(microsecond=0).isoformat())
    if filters:
        having.append(match + ' IS NOT NULL')
        args.extend(found)
    if attention:
        having.append(f'{received}>{answered}')
    # Records without a session are never presented as one customer.
    rows = _events(tenant, (
        f"SELECT m.channel,m.thread,MAX(m.session_id) AS session_id,MAX(m.ts_utc) AS latest,COUNT(*) AS total,"
        f"MAX(m.id) AS last_id,MIN(CASE WHEN m.event_type='msg_in' THEN m.id END) AS first_id,"
        f"MAX(m.lead_id) AS lead_id,{received} AS received,{answered} AS answered,{match} AS match_id "
        "FROM (SELECT id,ts_utc,channel,event_type,text,lead_id,session_id,"
        "CASE WHEN COALESCE(session_id,'') IN ('','unknown') THEN 'record:' || CAST(id AS TEXT) "
        "ELSE session_id END AS thread FROM {schema}events WHERE tenant=?"
        f"{scope} AND event_type IN {_EVENTS}) m GROUP BY m.channel,m.thread"
        + (' HAVING ' + ' AND '.join(having) if having else '')
        + ' ORDER BY MAX(m.ts_utc) DESC,m.thread LIMIT ?'), [*args, limit])
    threads = []
    for row in rows:
        single = row['thread'].startswith('record:') and row['session_id'] in (None, '', 'unknown')
        threads.append({
            'ref': conversation_ref(tenant, 'record', row['last_id'], secret) if single
            else conversation_ref(tenant, row['channel'], row['session_id'], secret),
            'channel': row['channel'], 'stamp': _stamp(row['latest']), 'count': row['total'],
            'attention': bool(row['received'] and row['received'] > row['answered']),
            '_row': row})
    return threads


def _describe_messages(tenant: str, threads: list[dict[str, Any]], *, contacts: bool) -> None:
    rows = [thread['_row'] for thread in threads]
    ids = sorted({value for row in rows for value in (row['last_id'], row['first_id'], row['match_id']) if value})
    if not ids:
        return
    marks = ','.join('?' * len(ids))
    saved = {row['id']: row for row in _events(
        tenant, f'SELECT id,event_type,intent,text FROM {{schema}}events WHERE tenant=? AND id IN ({marks})', [tenant, *ids])}
    names: dict[str, str] = {}
    leads = sorted({row['lead_id'] for row in rows if row['lead_id'] not in (None, '', 'unknown')})
    if contacts and leads:
        marks = ','.join('?' * len(leads))
        names = {row['lead_id']: row['name'] or row['phone'] or '' for row in _events(
            tenant, f'SELECT lead_id,name,phone FROM {{schema}}leads WHERE tenant=? AND lead_id IN ({marks})',
            [tenant, *leads])}
    for thread in threads:
        row = thread.pop('_row')
        latest = saved.get(row['match_id'] or row['last_id'], {})
        last = saved.get(row['last_id'], {})
        opening = _brief(saved.get(row['first_id'], {}).get('text'))
        staff = last.get('intent') == 'staff_reply'
        thread.update(
            contact=names.get(row['lead_id'], ''), title=opening, preview=_brief(latest.get('text')),
            preview_from=_speaker(latest.get('event_type'), latest.get('intent') == 'staff_reply'),
            status='waiting' if thread['attention'] else ('team_replied' if staff else 'replied') if row['answered'] else 'activity')


def _speaker(event_type: Any, staff: bool = False) -> str:
    if event_type == 'navigation_click':
        return 'activity'
    return 'customer' if event_type == 'msg_in' else 'team' if staff else 'assistant'


# Retention bookkeeping changes ``updated`` without any customer or team activity.
_ACTIVITY = ("MAX(CASE WHEN state='retaining' OR substr(error_code,1,10)='retention_' THEN created ELSE updated END)")
_KEPT = "tenant=? AND channel IN ('email','phone') AND state<>'expired' AND conversation_id NOT IN ('','platform-support')"


def _stages(db: Any, tenant: str, traces: Iterable[str]) -> dict[str, set[str]]:
    wanted = sorted(set(traces))
    found: dict[str, set[str]] = defaultdict(set)
    for start in range(0, len(wanted), 400):
        part = wanted[start:start + 400]
        for row in db.execute('SELECT trace,stage FROM channel_activity WHERE tenant=? AND trace IN ('
                              + ','.join('?' * len(part)) + ')', (tenant, *part)).fetchall():
            found[row['trace']].add(row['stage'])
    return found


def _call_trace(tenant: str, conversation: str) -> str:
    return activity_key(tenant, 'phone', conversation.removeprefix('phone:'))


def _operation_threads(tenant: str, secret: str | bytes, *, since: float | None, channel: str, terms: list[str],
                       attention: bool, limit: int) -> list[dict[str, Any]]:
    from service.analytics_db import _norm_tenant
    having: list[str] = []
    args: list[Any] = [tenant]
    query = (f'SELECT channel,conversation_id,{_ACTIVITY} AS latest,COUNT(*) AS total,'
             f"SUM(CASE WHEN state IN {_ATTENTION} THEN 1 ELSE 0 END) AS held "
             f'FROM business_operations WHERE {_KEPT}')
    if channel:
        query += ' AND channel=?'
        args.append(channel)
    query += ' GROUP BY channel,conversation_id'
    if since is not None:
        having.append(_ACTIVITY + '>=?')
        args.append(since)
    if attention:
        having.append(f"SUM(CASE WHEN state IN {_ATTENTION} THEN 1 ELSE 0 END)>0")
    if having:
        query += ' HAVING ' + ' AND '.join(having)
    query += ' ORDER BY latest DESC,conversation_id'
    with operations.connection(tenant) as db:
        matched: dict[tuple[str, str], str] = {}
        if terms:
            matched = _matching(db, tenant, terms)
        else:
            query += ' LIMIT ?'
            args.append(limit)
        rows = [dict(row) for row in db.execute(query, tuple(args)).fetchall()]
    if terms:
        rows = [row for row in rows if (row['channel'], row['conversation_id']) in matched][:limit]
    return [{'ref': conversation_ref(_norm_tenant(tenant), row['channel'], row['conversation_id'], secret),
             'channel': row['channel'], 'stamp': row['latest'], 'count': row['total'], 'attention': bool(row['held']),
             '_conversation': row['conversation_id'],
             '_match': matched.get((row['channel'], row['conversation_id']), '')} for row in rows]


def _matching(db: Any, tenant: str, terms: list[str]) -> dict[tuple[str, str], str]:
    """Search the readable fields only: the stored payload also holds internal routing values."""
    words = [term[1:-1].replace('!%', '%').replace('!_', '_').replace('!!', '!') for term in terms]
    found: dict[tuple[str, str], str] = {}
    for row in db.execute(f'SELECT channel,conversation_id,source_address,payload,reply,created FROM business_operations '
                          f'WHERE {_KEPT} ORDER BY created DESC LIMIT ?', (tenant, SEARCHED_OPERATIONS)).fetchall():
        payload = json.loads(row['payload'])
        texts = [str(payload.get('text') or ''), row['reply'] or '', str(payload.get('subject') or '')]
        readable = ' '.join([*texts, row['source_address'], row['channel'], _iso(row['created'])]).lower()
        if all(word in readable for word in words):
            shown = next((text for text in texts if any(word in text.lower() for word in words)), '')
            found.setdefault((row['channel'], row['conversation_id']), shown)
    return found


def _describe_operations(tenant: str, threads: list[dict[str, Any]]) -> None:
    if not threads:
        return
    conversations = [thread['_conversation'] for thread in threads]
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    with operations.connection(tenant) as db:
        for row in db.execute(f'SELECT * FROM business_operations WHERE {_KEPT} AND conversation_id IN ('
                              + ','.join('?' * len(conversations)) + ') ORDER BY created,id',
                              (tenant, *conversations)).fetchall():
            job = {**dict(row), 'payload': json.loads(row['payload'])}
            grouped[job['channel'], job['conversation_id']].append(job)
        stages = _stages(db, tenant, [activity_key(tenant, job['channel'], job['id'])
                                      for jobs in grouped.values() for job in jobs])
    for thread in threads:
        jobs = grouped.get((thread['channel'], thread.pop('_conversation')), [])
        matched = thread.pop('_match')
        entries = [entry for job in jobs for entry in _entries(tenant, job, stages)]
        spoken = [entry for entry in entries if entry['text']]
        source = next((job['source_address'] for job in jobs), '')
        subject = next((_brief(job['payload'].get('subject')) for job in jobs if job['payload'].get('subject')), '')
        latest = spoken[-1] if spoken else None
        thread.update(
            contact='' if source == 'anonymous' else source, title=subject,
            preview=_brief(matched or (latest['text'] if latest else '')),
            preview_from='match' if matched else latest['speaker'] if latest else '',
            status=_operation_status(thread['channel'], jobs, entries),
            has_transcript=bool(spoken))


def _operation_status(channel: str, jobs: list[dict[str, Any]], entries: list[dict[str, Any]]) -> str:
    states = [job['state'] for job in jobs]
    for state, name in (('needs_review', 'review'), ('failed', 'failed'), ('uncertain', 'uncertain')):
        if state in states:
            return name
    if any(state in _WORKING for state in states):
        return 'working'
    if channel == 'phone' and not any(entry['text'] for entry in entries):
        return 'no_transcript'
    replies = [entry for entry in entries if entry['event_type'] == 'msg_out']
    return replies[-1]['state'] if replies else 'closed'


def _entries(tenant: str, job: dict[str, Any], stages: dict[str, set[str]]) -> list[dict[str, Any]]:
    """What one saved phone turn or email proves: words received, and a reply only as far as it is evidenced."""
    payload, channel = job['payload'], job['channel']
    seen = stages.get(activity_key(tenant, channel, job['id']), set())
    base = {'ts_utc': _iso(job['created']), 'text': '', 'state': '', 'speaker': 'activity', 'event_type': 'activity'}
    result: list[dict[str, Any]] = []
    text = str(payload.get('text') or '').strip()
    if payload.get('handover') is True:
        connected = seen & {'team_connected', 'backup_connected'}
        missed = seen & {'team_unanswered', 'backup_unanswered'}
        result.append({**base, 'key': job['id'] + ':handover',
                       'state': 'transfer_connected' if connected else 'transfer_missed' if missed else 'transfer_requested'})
    else:
        result.append({**base, 'key': job['id'] + ':in', 'event_type': 'msg_in', 'speaker': 'customer', 'text': text,
                       'state': 'unclear' if payload.get('transcript_needs_review') is True else '' if text else 'text_missing'})
    reply = str(job['reply'] or '').strip()
    if reply:
        done = job['state'] == 'completed'
        # An acknowledgement keeps its own provider reference beside the unsent draft.
        sent = done and bool(job['provider_id']) and job['error_code'] != 'email_receipt_sent'
        if channel == 'phone':
            state = ('playback_requested' if 'playback_requested' in seen
                     else 'answer_ready' if done and payload.get('phone_reply_verified') is True else '')
        else:
            state = next((name for name in ('complained', 'bounced', 'failed', 'delivered') if name in seen),
                         'sent') if sent else 'uncertain' if job['state'] == 'uncertain' else ''
        staff = channel == 'email' and payload.get('reply_approval') == 'owner'
        result.append({**base, 'key': job['id'] + ':out', 'ts_utc': _iso(max(job['created'], job['updated'])), 'text': reply,
                       'event_type': 'msg_out' if state else 'draft', 'state': state or ('sending' if job['state'] in _WORKING else 'draft'),
                       'speaker': 'team' if staff and state else 'assistant' if state else 'draft'})
    if job['state'] in _ATTENTION:
        result.append({**base, 'key': job['id'] + ':state', 'ts_utc': _iso(max(job['created'], job['updated'])),
                       'state': 'held_' + job['state']})
    return result


def _calls(tenant: str, since: float) -> dict[str, dict[str, Any]]:
    """Whole calls by private trace. Activity never carries words, so none are inferred from it."""
    calls: dict[str, dict[str, Any]] = {}
    with operations.connection(tenant) as db:
        rows = db.execute("SELECT trace,stage,stamp FROM channel_activity WHERE tenant=? AND channel='phone' "
                          "AND stamp>=? AND substr(stage,1,5)='call.' ORDER BY stamp", (tenant, since)).fetchall()
        for row in rows:
            call = calls.setdefault(row['trace'], {'started': None, 'latest': 0.0, 'stages': set(), 'conversation': ''})
            if row['stage'] == 'call.started':
                call['started'] = row['stamp']
            call['latest'] = max(call['latest'], row['stamp'])
            call['stages'].add(row['stage'].removeprefix('call.'))
        for row in db.execute(f'SELECT conversation_id,MAX(updated) AS latest FROM business_operations WHERE {_KEPT} '
                              "AND channel='phone' GROUP BY conversation_id", (tenant,)).fetchall():
            saved = calls.get(_call_trace(tenant, row['conversation_id']))
            if saved:
                saved['conversation'] = row['conversation_id']
                saved['latest'] = max(saved['latest'], row['latest'])
        transfers = {row['conversation_id'] for row in db.execute(
            "SELECT conversation_id,payload FROM business_operations WHERE tenant=? AND channel='phone' AND created>=?",
            (tenant, time.time() - CALL_SECONDS)).fetchall() if json.loads(row['payload']).get('handover') is True}
    for call in calls.values():
        call['transfer'] = bool(call['conversation']) and call['conversation'] in transfers
    return {trace: call for trace, call in calls.items() if call['started'] is not None}


def _live(call: dict[str, Any], now: float) -> bool:
    if any(stage.startswith(('ended_', 'provider_')) for stage in call['stages']):
        return False
    quiet = TRANSFER_SECONDS if call['transfer'] else LIVE_SECONDS
    return now - call['started'] < CALL_SECONDS and now - call['latest'] < quiet


def _silent_status(call: dict[str, Any], now: float) -> str:
    if _live(call, now):
        return 'in_progress'
    return 'no_speech' if 'ended_silence' in call['stages'] else 'no_transcript'


def _silent_calls(tenant: str, secret: str | bytes, *, since: float | None) -> list[dict[str, Any]]:
    """Recent calls with no saved words, so they are visible without pretending to be readable."""
    from service.analytics_db import _norm_tenant
    now = time.time()
    return [{'ref': conversation_ref(_norm_tenant(tenant), 'call', trace, secret), 'channel': 'phone', 'stamp': call['latest'],
             'count': 0, 'attention': False, 'contact': '', 'title': '', 'preview': '', 'preview_from': '',
             'status': _silent_status(call, now), 'has_transcript': False}
            for trace, call in _calls(tenant, max(since or 0, now - WINDOW)).items() if not call['conversation']]


def threads(tenant: str, secret: str | bytes, *, private: bool, contacts: bool, since: float | None = None,
            channel: str = '', terms: list[str] | None = None, attention: bool = False,
            offset: int = 0, limit: int = 30) -> dict[str, Any]:
    """Conversations by latest activity. ``private`` adds phone and email for people allowed to read them."""
    from service.analytics_db import _norm_tenant
    terms = terms or []
    scoped = _norm_tenant(tenant)
    wanted = offset + limit + 1
    found: list[dict[str, Any]] = []
    if private and channel in ('', *PRIVATE_CHANNELS):
        found += _operation_threads(tenant, secret, since=since, channel=channel, terms=terms, attention=attention, limit=wanted)
        if channel != 'email' and not terms and not attention:
            found += _silent_calls(tenant, secret, since=since)
    known = {thread['ref'] for thread in found}
    if private or channel not in PRIVATE_CHANNELS:
        messages = _message_threads(scoped, secret, since=since, channel=channel, terms=terms,
                                    contacts=contacts, attention=attention, limit=wanted)
        found += [thread for thread in messages if thread['ref'] not in known
                  and (private or thread['channel'] not in PRIVATE_CHANNELS)]
    found.sort(key=lambda thread: (-thread['stamp'], thread['ref']))
    page = found[offset:offset + limit]
    _describe_messages(scoped, [thread for thread in page if '_row' in thread], contacts=contacts)
    _describe_operations(tenant, [thread for thread in page if '_conversation' in thread])
    for thread in page:
        thread['latest_utc'] = _iso(thread.pop('stamp'))
        thread.setdefault('has_transcript', True)
    return {'threads': page, 'next_offset': offset + limit if len(found) > offset + limit and offset + limit <= MAX_OFFSET else None}


_NUMBERED = ("WITH tenant_messages AS (SELECT ROW_NUMBER() OVER (ORDER BY id) AS id,id AS event,ts_utc,channel,event_type,"
             "intent,text,session_id FROM {schema}events WHERE tenant=? AND event_type IN " + _EVENTS + ") "
             "SELECT m.id,m.event,m.ts_utc,m.channel,m.event_type,m.intent,m.text,m.session_id FROM tenant_messages m WHERE ")


def _saved_messages(tenant: str, secret: str | bytes, ref: str, clause: str, args: list[Any],
                    before: int | None, limit: int) -> dict[str, Any]:
    if before is not None:
        clause += ' AND m.id<?'
        args = [*args, before]
    rows = _events(tenant, _NUMBERED + clause + ' ORDER BY m.id DESC LIMIT ?', [tenant, *args, limit + 1])
    messages = []
    for row in reversed(rows[:limit]):
        row.pop('event')
        message = conversation_message(row, tenant, secret)
        messages.append({**message, 'key': str(message['id']), 'state': '',
                         'speaker': _speaker(message['event_type'], message['from_staff'])})
    return {'ref': ref, 'channel': messages[-1]['channel'] if messages else '', 'messages': messages,
            'has_transcript': bool(messages), 'next_before': rows[limit - 1]['id'] if len(rows) > limit else None}


def thread(tenant: str, secret: str | bytes, ref: str, *, private: bool, before: int | None = None) -> dict[str, Any] | None:
    """One conversation by its opaque reference, oldest first, or None when this person cannot read it."""
    from service.analytics_db import _norm_tenant
    scoped = _norm_tenant(tenant)
    if private:
        found = _operation_thread(tenant, scoped, secret, ref)
        if found:
            return found
    for row in _events(scoped, f"SELECT channel,session_id,CASE WHEN COALESCE(session_id,'') IN ('','unknown') THEN id END AS single "
                       f"FROM {{schema}}events WHERE tenant=? AND event_type IN {_EVENTS} GROUP BY channel,session_id,single", [scoped]):
        if row['channel'] in PRIVATE_CHANNELS and not private:
            continue
        if row['single'] is not None:
            if conversation_ref(scoped, 'record', row['single'], secret) == ref:
                return _saved_messages(scoped, secret, ref, 'm.event=?', [row['single']], None, 1)
        elif conversation_ref(scoped, row['channel'], row['session_id'], secret) == ref:
            return _saved_messages(scoped, secret, ref, 'm.channel=? AND m.session_id=?',
                                   [row['channel'], row['session_id']], before, THREAD_MESSAGES)
    return None


def _operation_thread(tenant: str, scoped: str, secret: str | bytes, ref: str) -> dict[str, Any] | None:
    with operations.connection(tenant) as db:
        saved = [dict(row) for row in db.execute(
            f'SELECT DISTINCT channel,conversation_id FROM business_operations WHERE {_KEPT}', (tenant,)).fetchall()]
        chosen = next((row for row in saved
                       if conversation_ref(scoped, row['channel'], row['conversation_id'], secret) == ref), None)
        if chosen:
            jobs = [{**dict(row), 'payload': json.loads(row['payload'])} for row in db.execute(
                f'SELECT * FROM business_operations WHERE {_KEPT} AND channel=? AND conversation_id=? ORDER BY created,id',
                (tenant, chosen['channel'], chosen['conversation_id'])).fetchall()]
            stages = _stages(db, tenant, [activity_key(tenant, job['channel'], job['id']) for job in jobs])
    if chosen:
        entries = [entry for job in jobs for entry in _entries(tenant, job, stages)]
        return {'ref': ref, 'channel': chosen['channel'], 'messages': entries, 'next_before': None,
                'has_transcript': any(entry['text'] for entry in entries)}
    now = time.time()
    for trace, call in _calls(tenant, now - WINDOW).items():
        if not call['conversation'] and conversation_ref(scoped, 'call', trace, secret) == ref:
            return {'ref': ref, 'channel': 'phone', 'messages': [], 'has_transcript': False, 'next_before': None,
                    'status': _silent_status(call, now)}
    return None


def reference_for_message(tenant: str, secret: str | bytes, number: int, *, private: bool) -> str | None:
    """The conversation holding one numbered message, for saved search links."""
    from service.analytics_db import _norm_tenant
    scoped = _norm_tenant(tenant)
    for row in _events(scoped, _NUMBERED + 'm.id=?', [scoped, number]):
        if row['channel'] in PRIVATE_CHANNELS and not private:
            return None
        if row['session_id'] in (None, '', 'unknown'):
            return conversation_ref(scoped, 'record', row['event'], secret)
        return conversation_ref(scoped, row['channel'], row['session_id'], secret)
    return None


def active_calls(tenant: str, secret: str | bytes) -> list[dict[str, Any]]:
    """Calls with recent evidence of being open. A provider can end a call without telling V7."""
    from service.analytics_db import _norm_tenant
    now, scoped = time.time(), _norm_tenant(tenant)
    live = [(trace, call) for trace, call in _calls(tenant, now - CALL_SECONDS).items() if _live(call, now)]
    return [{'ref': conversation_ref(scoped, 'phone', call['conversation'], secret) if call['conversation']
             else conversation_ref(scoped, 'call', trace, secret),
             'started_utc': _iso(call['started']), 'with_team': call['transfer']}
            for trace, call in sorted(live, key=lambda item: -item[1]['started'])]
