"""Durable tenant-scoped inbox, draft approval and confirmed action outcomes."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import re
import secrets
import sqlite3
import time

from service import session_store

_ID = re.compile(r'[a-f0-9]{32}\Z')
PHONE_REPLY_WINDOW = 22
_COLUMNS = ('id', 'tenant', 'channel', 'event_key', 'conversation_id', 'source_address', 'payload',
            'state', 'reply', 'provider_id', 'error_code', 'lease', 'lease_until', 'created', 'updated', 'version')
_SCHEMA = '''CREATE TABLE IF NOT EXISTS business_operations (
    id TEXT PRIMARY KEY, tenant TEXT NOT NULL, channel TEXT NOT NULL, event_key TEXT NOT NULL,
    conversation_id TEXT NOT NULL, source_address TEXT NOT NULL, payload TEXT NOT NULL,
    state TEXT NOT NULL, reply TEXT NOT NULL DEFAULT '', provider_id TEXT NOT NULL DEFAULT '',
    error_code TEXT NOT NULL DEFAULT '', lease TEXT NOT NULL DEFAULT '', lease_until REAL NOT NULL DEFAULT 0,
    created REAL NOT NULL, updated REAL NOT NULL, version INTEGER NOT NULL DEFAULT 1,
    UNIQUE(tenant,channel,event_key))'''


@contextmanager
def connection(tenant, *, write=False):
    if not isinstance(tenant, str) or not session_store._TENANT_KEY.fullmatch(tenant):
        raise ValueError('invalid_operation_tenant')
    if session_store._using_postgres():
        from psycopg.rows import dict_row
        from service.subscriptions import _PostgresBillingCursor
        with session_store.postgres_connection(tenant) as db:
            with db.cursor(row_factory=dict_row) as cursor:
                if write:
                    lock = int.from_bytes(hashlib.sha256(('operations:'+tenant).encode()).digest()[:8], 'big', signed=True)
                    cursor.execute('SELECT pg_advisory_xact_lock(%s)', (lock,))
                yield _PostgresBillingCursor(cursor)
    else:
        with session_store.connection() as db:
            db.row_factory = sqlite3.Row
            db.execute(_SCHEMA)
            db.execute("""CREATE TABLE IF NOT EXISTS channel_address_rules (tenant TEXT NOT NULL, channel TEXT NOT NULL, contact TEXT NOT NULL, reason TEXT NOT NULL, stamp DOUBLE PRECISION NOT NULL,
 PRIMARY KEY(tenant,channel,contact))""")
            db.execute("""CREATE TABLE IF NOT EXISTS channel_feedback (tenant TEXT NOT NULL, channel TEXT NOT NULL, receipt TEXT NOT NULL, status TEXT NOT NULL, stamp DOUBLE PRECISION NOT NULL,
 contact TEXT NOT NULL DEFAULT '', PRIMARY KEY(tenant,channel,receipt,status))""")
            db.execute("CREATE INDEX IF NOT EXISTS channel_feedback_time ON channel_feedback(tenant,stamp)")
            db.execute("""CREATE TABLE IF NOT EXISTS channel_activity (
 tenant TEXT NOT NULL, trace TEXT NOT NULL, channel TEXT NOT NULL, account TEXT NOT NULL,
 stage TEXT NOT NULL, reason TEXT NOT NULL, receipt TEXT NOT NULL,
 stamp DOUBLE PRECISION NOT NULL, elapsed INTEGER,
 PRIMARY KEY(tenant,trace,stage)
)""")
            db.execute("CREATE INDEX IF NOT EXISTS activity_stamp ON channel_activity(tenant,stamp)")
            db.execute("CREATE INDEX IF NOT EXISTS activity_receipt ON channel_activity(tenant,receipt)")
            db.execute('CREATE INDEX IF NOT EXISTS business_operation_due ON business_operations(tenant,state,created)')
            db.execute('CREATE INDEX IF NOT EXISTS business_operation_conversation ON business_operations(tenant,conversation_id,created)')
            db.commit()
            if write:
                db.execute('BEGIN IMMEDIATE')
            yield db


def _decode(row):
    if row is None:
        return None
    result = dict(row)
    result['payload'] = json.loads(result['payload'])
    return result


def get(tenant, operation_id):
    if not isinstance(operation_id, str) or not _ID.fullmatch(operation_id):
        raise ValueError('invalid_operation_id')
    with connection(tenant) as db:
        return _decode(db.execute('SELECT * FROM business_operations WHERE tenant=? AND id=?',
                                  (tenant, operation_id)).fetchone())


def enqueue(tenant, channel, event_key, conversation_id, source_address, payload, *, daily_limit=50,
            allow_public_answer=False, turn_limit=12, load_faq=None):
    from service.business_channels import MAX_CALL_TURNS
    if type(turn_limit) is not int or not 2 <= turn_limit <= MAX_CALL_TURNS:
        raise ValueError('invalid_operation')
    if (channel not in {'email', 'phone', 'workflow'} or not isinstance(event_key, str)
            or not 1 <= len(event_key) <= 200 or not event_key.isascii()
            or not isinstance(conversation_id, str) or not 1 <= len(conversation_id) <= 200
            or not isinstance(source_address, str) or len(source_address) > 254
            or not isinstance(payload, dict) or type(daily_limit) is not int or not 1 <= daily_limit <= 1000):
        raise ValueError('invalid_operation')
    reply = ''
    if (allow_public_answer and channel == 'phone' and payload.get('mode_at_intake') == 'automatic'
            and not payload.get('transcript_needs_review') and payload.get('language','').startswith('en')):
        from service import subscriptions
        from service.phone_general_question import instant_turn
        previous = {}
        if payload.get('turn', 1) > 1:
            prior = hashlib.sha256(f"phone\0{payload['call']}:{payload['turn']-1}".encode()).hexdigest()
            with connection(tenant) as db:
                row = db.execute("SELECT payload,reply FROM business_operations WHERE tenant=? AND channel='phone' "
                                 "AND event_key=? AND conversation_id=? AND source_address=? "
                                 "AND state='completed' AND error_code=''",
                                 (tenant, prior, conversation_id, source_address)).fetchone()
            if row:
                saved = json.loads(row['payload'])
                if saved.get('phone_reply_verified') is True and saved.get('recipient') == payload.get('recipient'):
                    if subscriptions.internal_business(tenant):
                        previous = saved
                    if saved.get('asked_for_detail') or (row['reply'] or '').rstrip().endswith('?'):
                        payload = {**payload, 'already_asked': True}
                        if saved.get('asked_price'):
                            payload['clarifying_price'] = True
        reply, payload = instant_turn(tenant, payload, previous, load_faq=load_faq)
    encoded = json.dumps(payload, allow_nan=False, separators=(',', ':'))
    if len(encoded.encode()) > 20000:
        raise ValueError('operation_too_large')
    now, identifier = time.time(), secrets.token_hex(16)
    # The deduplication key need not retain provider message/call identifiers.
    event_key = hashlib.sha256((channel+'\0'+event_key).encode()).hexdigest()
    with connection(tenant, write=True) as db:
        existing = db.execute('SELECT * FROM business_operations WHERE tenant=? AND channel=? AND event_key=?',
                              (tenant, channel, event_key)).fetchone()
        if existing:
            stored = _decode(existing)
            if stored['state'] == 'expired':
                return stored, False
            if (stored['source_address'] != source_address or stored['conversation_id'] != conversation_id
                    or stored['payload'].get('recipient') != payload.get('recipient')):
                raise ValueError('operation_event_conflict')
            return stored, False
        count = db.execute('SELECT COUNT(*) AS n FROM business_operations WHERE tenant=? AND channel=? AND created>=?',
                           (tenant, channel, now-now%86400)).fetchone()['n']
        if count >= daily_limit:
            raise ValueError('channel_daily_limit')
        # Provider delivery proves no sender identity. This is only an abuse cap,
        # never permission to disclose private account/customer records.
        burst = db.execute('SELECT COUNT(*) AS n FROM business_operations WHERE tenant=? AND channel=? AND source_address=? AND created>?',
                           (tenant, channel, source_address, now-3600)).fetchone()['n']
        if burst >= (10 if channel == 'email' else 36):
            raise ValueError('channel_sender_limit')
        if channel == 'phone' and db.execute('SELECT COUNT(*) AS n FROM business_operations WHERE tenant=? AND conversation_id=?',
                                             (tenant, conversation_id)).fetchone()['n'] >= turn_limit:
            raise ValueError('call_turn_limit')
        db.execute('INSERT INTO business_operations(id,tenant,channel,event_key,conversation_id,source_address,payload,state,reply,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                   (identifier, tenant, channel, event_key, conversation_id, source_address, encoded, 'completed' if reply else 'queued', reply, now, now))
        # Read the saved row here: a second transaction only made the caller wait.
        saved = _decode(db.execute('SELECT * FROM business_operations WHERE tenant=? AND id=?',
                                   (tenant, identifier)).fetchone())
    return saved, True


def phone_turn_superseded(tenant, job):
    """A retried poll must not replay an answer after another turn or transfer."""
    # Continuations are sequential. A later turn requires the immediate successor.
    call = job['payload']['call']
    turn = job['payload']['turn']
    successor = hashlib.sha256(f'phone\0{call}:{turn+1}'.encode()).hexdigest()
    handover = hashlib.sha256(f'phone\0{call}:handover'.encode()).hexdigest()
    with connection(tenant) as db:
        rows = db.execute('''SELECT event_key,payload FROM business_operations
                          WHERE tenant=? AND channel='phone' AND conversation_id=? AND event_key IN (?,?)''',
                          (tenant,job['conversation_id'],successor,handover)).fetchall()
    for row in rows:
        if row['event_key'] == successor:
            return True
        transfer = json.loads(row['payload'])
        if transfer.get('dashboard'):
            # A dashboard redirect replaces every outstanding AI reply. The
            # caller's subsequent review-only message still needs a receipt.
            if job['payload'].get('mode_at_intake') == 'automatic':
                return True
        elif transfer.get('turn') == turn:
            return True
    return False


def channel_counts(tenant, minutes):
    """Count retained inbound emails and distinct calls with activity in the window."""
    with connection(tenant) as db:
        rows = db.execute(
            """SELECT channel, COUNT(DISTINCT conversation_id) AS total,
                      COUNT(DISTINCT CASE WHEN state='needs_review' THEN conversation_id END) AS pending
               FROM business_operations WHERE tenant=? AND created>=? AND conversation_id<>'' AND channel IN ('email','phone')
               GROUP BY channel""", (tenant, time.time() - minutes * 60))
        counts = {'email': 0, 'phone': 0}
        counts.update(email_pending=0, phone_pending=0)
        for row in rows.fetchall():
            counts[row['channel']] = row['total']
            counts[row['channel'] + '_pending'] = row['pending']
        return counts


def recent_buyer_questions(job):
    """Use only completed inbound turns in this sender's bound inbox thread."""
    if not job.get('payload', {}).get('inbox_id'):
        return []
    with connection(job['tenant']) as db:
        rows = db.execute("""SELECT payload FROM business_operations
                             WHERE tenant=? AND channel='email' AND conversation_id=? AND source_address=?
                             AND state='completed' AND created<? ORDER BY created DESC LIMIT 3""",
                          (job['tenant'], job['conversation_id'], job['source_address'], job['created'])).fetchall()
    return [json.loads(row['payload']).get('text', '') for row in reversed(rows)]


def email_thread_hold(job):
    """Keep a conversation with its reviewer and bound unattended reply loops."""
    with connection(job['tenant']) as db:
        rows = db.execute("""SELECT state,payload FROM business_operations WHERE tenant=? AND channel='email'
                          AND conversation_id=? AND id<>? ORDER BY updated DESC,id DESC""",
                          (job['tenant'], job['conversation_id'], job['id'])).fetchall()
    if any(row['state'] in ('needs_review', 'uncertain') for row in rows):
        return 'email_human_followup'
    count = 0
    for row in rows:
        if row['state'] != 'completed':
            continue
        approval = json.loads(row['payload']).get('reply_approval')
        if approval == 'owner':
            break
        if approval == 'automatic':
            count += 1
            if count >= 3:
                return 'email_thread_limit'
    return ''


def claim(tenant, *, lane='all'):
    if lane not in {'all', 'phone', 'background'}:
        raise ValueError('invalid_operation_lane')
    now, lease = time.time(), secrets.token_hex(16)
    with connection(tenant, write=True) as db:
        # A crash after starting a send is ambiguous. Never silently send again.
        db.execute("UPDATE business_operations SET state='uncertain',error_code='send_interrupted',lease='',lease_until=0,version=version+1 WHERE tenant=? AND state='sending' AND lease_until<?", (tenant, now))
        db.execute("UPDATE business_operations SET state='needs_review',error_code='generation_interrupted',lease='',lease_until=0,version=version+1 WHERE tenant=? AND state='processing' AND lease_until<?", (tenant, now))
        db.execute("UPDATE business_operations SET state='uncertain',error_code='action_interrupted',lease='',lease_until=0,version=version+1 WHERE tenant=? AND state='executing' AND lease_until<?", (tenant, now))
        row = db.execute(
            """SELECT * FROM business_operations WHERE tenant=? AND state IN ('queued','approved') AND lease_until<=?
               AND (? = 'all' OR (? = 'phone' AND channel='phone')
                    OR (? = 'background' AND channel<>'phone'))
               AND (channel<>'email' OR NOT EXISTS (
                   SELECT 1 FROM business_operations prior WHERE prior.tenant=business_operations.tenant
                   AND prior.channel='email' AND prior.conversation_id=business_operations.conversation_id
                   AND prior.id<>business_operations.id AND (prior.state IN ('processing','sending')
                       OR (prior.state='approved' AND business_operations.state='queued')
                       OR (prior.state=business_operations.state AND (prior.created<business_operations.created
                           OR (prior.created=business_operations.created AND prior.id<business_operations.id))))))
               ORDER BY created,id LIMIT 1""",
            (tenant, now, lane, lane, lane)).fetchone()
        if row is None:
            return None
        state = 'sending' if row['state'] == 'approved' else 'processing'
        db.execute('UPDATE business_operations SET state=?,lease=?,lease_until=?,updated=?,version=version+1 WHERE tenant=? AND id=? AND version=?',
                   (state, lease, now+90, now, tenant, row['id'], row['version']))
        result = dict(row)
        result.update(state=state, lease=lease, lease_until=now+90, version=row['version']+1)
        return _decode(result)


def retry_email(job):
    """Requeue only a definitely unsuccessful step with the same immutable draft."""
    sending = job['state']=='sending'
    counter = 'send_retries' if sending else 'fetch_retries'
    attempts = job['payload'].get(counter,0)
    if attempts>=2:
        return False
    now=time.time()
    encoded=_encoded_payload({**job['payload'],counter:attempts+1})
    with connection(job['tenant'],write=True) as db:
        return db.execute("""UPDATE business_operations SET state=?,payload=?,lease='',lease_until=?,
            updated=?,version=version+1,error_code='retry_scheduled'
            WHERE tenant=? AND channel='email' AND id=? AND lease=? AND lease_until>? AND state=?""",
            ('approved' if sending else 'queued',encoded,now+(15,90)[attempts],now,
             job['tenant'],job['id'],job['lease'],now,job['state'])).rowcount==1


def finish(tenant, operation_id, lease, state, *, reply='', provider_id='', error_code='', payload=None):
    if state not in {'needs_review', 'approved', 'completed', 'failed', 'uncertain', 'rejected'}:
        raise ValueError('invalid_operation_state')
    if (not isinstance(reply, str) or len(reply) > 6000 or not isinstance(provider_id, str) or len(provider_id) > 200
            or not isinstance(error_code, str) or error_code and not re.fullmatch(r'[a-z_]{1,80}', error_code)):
        raise ValueError('invalid_operation_outcome')
    encoded = _encoded_payload(payload) if payload is not None else None
    with connection(tenant, write=True) as db:
        result = db.execute(
            """UPDATE business_operations SET state=?,reply=?,provider_id=?,error_code=?,
               payload=COALESCE(?,payload),lease='',lease_until=0,updated=?,version=version+1
               WHERE tenant=? AND id=? AND lease=? AND lease_until>?""",
            (state, reply, provider_id, error_code, encoded, time.time(), tenant, operation_id, lease, time.time()))
        saved = result.rowcount == 1
        if saved and provider_id:
            from service.channel_delivery import bind_email
            bind_email(db,tenant,operation_id,provider_id)
        return saved


def _encoded_payload(payload):
    if not isinstance(payload, dict):
        raise ValueError('invalid_operation')
    encoded = json.dumps(payload, allow_nan=False, separators=(',', ':'))
    if len(encoded.encode()) > 20000:
        raise ValueError('operation_too_large')
    return encoded


def save_payload(tenant, operation_id, lease, payload):
    encoded = _encoded_payload(payload)
    with connection(tenant, write=True) as db:
        return db.execute('UPDATE business_operations SET payload=?,updated=? WHERE tenant=? AND id=? AND lease=? AND lease_until>?',
                          (encoded, time.time(), tenant, operation_id, lease, time.time())).rowcount == 1


def expire_call_turn(tenant, operation_id, *, reason='call_reply_timed_out'):
    """Put an unheard call turn in the team's queue and revoke its worker lease."""
    if reason not in {'call_reply_timed_out', 'call_review_mode_changed'}:
        raise ValueError('invalid_call_review_reason')
    with connection(tenant, write=True) as db:
        return db.execute(
            """UPDATE business_operations SET state='needs_review',error_code=?,lease='',lease_until=0,
                      updated=?,version=version+1
                 WHERE tenant=? AND id=? AND channel='phone'
                   AND (state IN ('queued','processing') OR (? AND state='completed' AND error_code=''))""",
            (reason, time.time(), tenant, operation_id, reason == 'call_review_mode_changed'),
        ).rowcount == 1


def decide(tenant, operation_id, version, decision, *, reply=None):
    if type(version) is not int or decision not in {'approve', 'reject', 'complete'}:
        raise ValueError('invalid_operation_decision')
    with connection(tenant, write=True) as db:
        row = db.execute('SELECT * FROM business_operations WHERE tenant=? AND id=?', (tenant, operation_id)).fetchone()
        if row is None:
            raise LookupError('operation_not_found')
        if row['version'] != version or row['state'] != 'needs_review':
            raise ValueError('operation_changed')
        text = row['reply'] if reply is None else reply
        if not isinstance(text, str) or len(text) > 6000 or '\x00' in text:
            raise ValueError('invalid_operation_reply')
        if decision == 'approve' and (row['channel'] != 'email' or not text.strip()):
            raise ValueError('operation_requires_manual_followup')
        state = {'approve': 'approved', 'reject': 'rejected', 'complete': 'completed'}[decision]
        payload = json.loads(row['payload'])
        payload.pop('phone_reply_verified', None)
        if decision == 'approve':
            payload['reply_approval'] = 'owner'
            payload['approved_at'] = time.time()
        db.execute('UPDATE business_operations SET state=?,reply=?,payload=?,updated=?,version=version+1 WHERE tenant=? AND id=? AND version=?',
                   (state, text.strip(), _encoded_payload(payload), time.time(), tenant, operation_id, version))
    from service.channel_activity import record
    record(tenant, row['channel'], operation_id, 'team_'+decision)
    return get(tenant, operation_id)


def listing(tenant, limit=50, *, review=None):
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('invalid_operation_limit')
    if review not in (None, 'email', 'phone'):
        raise ValueError('invalid_review_channel')
    query = ("SELECT * FROM business_operations WHERE tenant=? AND state!='expired' "
             "AND conversation_id!='platform-support'")
    params: tuple[str | int, ...]
    if review:
        query += " AND channel=? ORDER BY CASE WHEN state='needs_review' THEN 0 ELSE 1 END, created DESC LIMIT ?"
        params = (tenant, review, limit)
    else:
        query += " ORDER BY created DESC LIMIT ?"
        params = (tenant, limit)
    with connection(tenant) as db:
        return [_decode(row) for row in db.execute(query, params).fetchall()]


def support_requests(tenant):
    """Return only platform-support requests, without provider or private metadata."""
    with connection(tenant) as db:
        rows = db.execute("SELECT id,state,reply,created,version,payload FROM business_operations "
                          "WHERE tenant=? AND conversation_id='platform-support' ORDER BY created DESC LIMIT 50",
                          (tenant,)).fetchall()
    return [{**{key: row[key] for key in ('id', 'state', 'reply', 'created', 'version')},
             **{key: json.loads(row['payload']).get(key, '') for key in ('kind', 'message', 'contact')}} for row in rows]


def request_support(tenant, contact, kind, message, request_id):
    """Save a manual support task atomically without dispatching AI or an email."""
    if kind not in {'setup', 'billing', 'access', 'demo'} or not isinstance(message, str) or not 10 <= len(message.strip()) <= 2000 or '\x00' in message:
        raise ValueError('invalid_support_request')
    if not isinstance(request_id, str) or not _ID.fullmatch(request_id):
        raise ValueError('invalid_support_request')
    event_key = hashlib.sha256(('support:' + request_id).encode()).hexdigest()
    with connection(tenant, write=True) as db:
        existing = db.execute("SELECT id,payload FROM business_operations WHERE tenant=? AND channel='workflow' AND event_key=?",
                              (tenant, event_key)).fetchone()
        if existing:
            if json.loads(existing['payload']) != {'kind': kind, 'message': message.strip(), 'contact': contact}:
                raise ValueError('invalid_support_request')
            return existing['id']
        recent = db.execute("SELECT COUNT(*) AS n FROM business_operations WHERE tenant=? AND conversation_id='platform-support' AND created>?",
                            (tenant, time.time() - 86400)).fetchone()['n']
        contact_recent = db.execute("SELECT COUNT(*) AS n FROM business_operations WHERE tenant=? AND conversation_id='platform-support' AND source_address=? AND created>?", (tenant, contact, time.time()-86400)).fetchone()['n']
        if recent >= (100 if kind == 'demo' else 5) or contact_recent >= 5:
            raise ValueError('support_daily_limit')
        identifier, now = secrets.token_hex(16), time.time()
        payload = json.dumps({'kind': kind, 'message': message.strip(), 'contact': contact})
        db.execute('INSERT INTO business_operations(id,tenant,channel,event_key,conversation_id,source_address,payload,state,created,updated) '
                   "VALUES(?,?,'workflow',?,'platform-support',?,?,'needs_review',?,?)",
                   (identifier, tenant, event_key, contact, payload, now, now))
    return identifier


def purge_closed_support(tenant):
    """Remove closed platform support content 180 days after its last update."""
    with connection(tenant, write=True) as db:
        return db.execute("DELETE FROM business_operations WHERE tenant=? AND id IN ("
                          "SELECT id FROM business_operations WHERE tenant=? AND conversation_id='platform-support' "
                          "AND state IN ('completed','rejected') AND updated<? ORDER BY updated LIMIT 100)",
                          (tenant, tenant, time.time()-180*86400)).rowcount


def begin_action(tenant, operation_id, version, payload):
    """Freeze an owner-approved action before invoking the existing action tool."""
    if type(version) is not int or not isinstance(payload, dict):
        raise ValueError('invalid_operation_action')
    with connection(tenant, write=True) as db:
        row = db.execute('SELECT * FROM business_operations WHERE tenant=? AND id=?', (tenant, operation_id)).fetchone()
        if row is None:
            raise LookupError('operation_not_found')
        if row['conversation_id'] == 'platform-support':
            raise ValueError('operation_requires_platform_support')
        if row['state'] != 'needs_review' or row['version'] != version:
            raise ValueError('operation_changed')
        job = _decode(row)
        job['payload']['approved_action'] = payload
        encoded = json.dumps(job['payload'], allow_nan=False, separators=(',', ':'))
        if len(encoded.encode()) > 20000:
            raise ValueError('operation_too_large')
        lease, now = secrets.token_hex(16), time.time()
        db.execute("UPDATE business_operations SET payload=?,state='executing',lease=?,lease_until=?,updated=?,version=version+1 WHERE tenant=? AND id=? AND version=?",
                   (encoded, lease, now+90, now, tenant, operation_id, version))
        job.update(lease=lease, state='executing', version=version+1)
        return job


def purge(tenant, channel, retention_days):
    if channel not in {'email', 'phone'} or type(retention_days) is not int or not 1 <= retention_days <= 90:
        raise ValueError('invalid_operation_retention')
    with connection(tenant) as db:
        rows = [_decode(row) for row in db.execute("SELECT * FROM business_operations WHERE tenant=? AND channel=? AND created<? AND state NOT IN ('processing','sending','executing','retaining','expired') ORDER BY created LIMIT 100",
                                                   (tenant, channel, time.time()-retention_days*86400)).fetchall()]
    count = 0
    for row in rows:
        memory = None
        if channel == 'email' and row['conversation_id']:
            from service.conversation_memory import ConversationMemory
            memory = ConversationMemory(None, tenant)
            # Initialise the optional SQLite table before acquiring the queue
            # write transaction. Both stores use the same private database.
            with memory._connection():
                pass
        marker = {key: row['payload'][key] for key in ('cleanup_thread_hash', 'cleanup_attempted', 'cleanup_outcome')
                  if key in row['payload']}
        with connection(tenant, write=True) as db:
            changed = db.execute("UPDATE business_operations SET conversation_id='',source_address='',payload=?,reply='',provider_id='',state='expired',lease='',lease_until=0,version=version+1 WHERE tenant=? AND id=? AND version=?",
                                 (json.dumps(marker), tenant, row['id'], row['version'])).rowcount
            if changed and memory is not None:
                # Atomic with the version-bound queue expiry: a concurrent
                # generation/approval must not lose its model context. Failure
                # rolls back expiry so later maintenance can retry safely.
                db.execute('DELETE FROM conversation_memory WHERE tenant=? AND session_hash=?',
                           (tenant, memory._identity(row['conversation_id'])))
            count += changed
    with connection(tenant, write=True) as db:
        db.execute("DELETE FROM business_operations WHERE tenant=? AND channel=? AND state='expired' AND created<?", (tenant, channel, time.time()-90*86400))
        return count


def cleanup_candidates(tenant, days):
    with connection(tenant) as db:
        return [_decode(row) for row in db.execute("SELECT * FROM business_operations WHERE tenant=? AND channel='email' AND created<? AND state IN ('completed','rejected') ORDER BY created LIMIT 100",
                                                  (tenant, time.time()-days*86400)).fetchall()]


def thread_operations(tenant, inbox, thread):
    with connection(tenant) as db:
        rows = [_decode(row) for row in db.execute("SELECT * FROM business_operations WHERE tenant=? AND channel='email' AND payload LIKE ? LIMIT 101",
                                                  (tenant, '%'+thread+'%')).fetchall()]
    return [row for row in rows if row['payload'].get('inbox_id') == inbox and row['payload'].get('thread_id') == thread]


def cleanup_hash(inbox, thread):
    return hashlib.sha256((inbox+'\0'+thread).encode()).hexdigest()


def claim_cleanup(tenant, row):
    payload = {**row['payload'], 'cleanup_source_state': row['state']}
    lease, now = secrets.token_hex(16), time.time()
    with connection(tenant, write=True) as db:
        changed = db.execute("UPDATE business_operations SET state='retaining',payload=?,lease=?,lease_until=?,version=version+1 WHERE tenant=? AND id=? AND version=? AND state IN ('completed','rejected')",
                             (json.dumps(payload), lease, now+90, tenant, row['id'], row['version'])).rowcount
    return {**row, 'payload': payload, 'lease': lease} if changed else None


def cleanup_receipt(tenant, row, outcome):
    if outcome not in {'trashed', 'skipped', 'failed', 'restored'}:
        raise ValueError('invalid_cleanup_outcome')
    payload = {**row['payload'], 'cleanup_outcome': outcome}
    with connection(tenant, write=True) as db:
        return db.execute('UPDATE business_operations SET state=?,payload=?,error_code=?,lease=\'\',lease_until=0,version=version+1 WHERE tenant=? AND id=? AND lease=? AND lease_until>?',
            (payload.pop('cleanup_source_state'), json.dumps(payload), 'retention_'+outcome,
             tenant, row['id'], row['lease'], time.time())).rowcount == 1


def recover_cleanup(tenant):
    with connection(tenant, write=True) as db:
        rows = [_decode(row) for row in db.execute("SELECT * FROM business_operations WHERE tenant=? AND state='retaining' AND lease_until<?", (tenant, time.time())).fetchall()]
        for row in rows:
            payload = {**row['payload'], 'cleanup_outcome': 'failed'}
            db.execute("UPDATE business_operations SET state=?,payload=?,error_code='retention_failed',lease='',lease_until=0,version=version+1 WHERE tenant=? AND id=? AND lease=?",
                       (payload.pop('cleanup_source_state', 'completed'), json.dumps(payload), tenant, row['id'], row['lease']))


def previously_trashed(tenant, inbox, thread):
    marker = cleanup_hash(inbox, thread)
    with connection(tenant) as db:
        rows = db.execute("SELECT payload FROM business_operations WHERE tenant=? AND channel='email' AND (state='retaining' OR error_code IN ('retention_trashed','retention_failed')) AND payload LIKE ? LIMIT 101", (tenant, '%'+marker+'%')).fetchall()
    return any((payload := json.loads(row['payload'])).get('cleanup_thread_hash') == marker
               and payload.get('cleanup_attempted') is True
               and payload.get('cleanup_outcome') in {None, 'trashed', 'failed'} for row in rows)


def cleanup_counts(tenant):
    with connection(tenant) as db:
        return {row['error_code']: row['n'] for row in db.execute(
            "SELECT error_code,COUNT(*) AS n FROM business_operations WHERE tenant=? AND channel='email' AND error_code IN ('retention_trashed','retention_skipped','retention_failed','retention_restored') GROUP BY error_code", (tenant,)).fetchall()}
