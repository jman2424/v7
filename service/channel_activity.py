"""Tenant-scoped delivery evidence. Never pass content to the stage or reason fields."""
import hashlib
import hmac
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from flask import current_app, has_app_context

from service.business_operations import connection

WINDOW = 14 * 86400
REASONS = set("""
call_reply_timed_out call_review_mode_changed call_followup_required call_message_received call_handed_over channel_disabled channel_route_changed channel_sender_changed
call_transcript_unclear channel_processing_failed channel_invalid_answer channel_unapproved_link
email_human_followup automated_email_skipped email_thread_limit email_receipt_sent
reply_review_required email_provider_rejected email_provider_unavailable email_envelope_mismatch
workspace_unavailable channel_not_entitled customer_daily_limit workspace_message_limit
opt_out opted_in reply_suppressed delivery_window_closed delivery_layout_invalid retry_scheduled provider_unknown
provider_send origin_rejected invalid_session allowance_paused generation_failed
""".split())


# One writer keeps milestones in order. Its thread starts on first use, after any fork,
# and the interpreter finishes queued writes before it exits.
_WRITER = ThreadPoolExecutor(max_workers=1, thread_name_prefix='v7-activity')
_WAITING = threading.BoundedSemaphore(200)


def _in_background():
    return os.getenv('V7_ASYNC_TELEMETRY', 'true' if os.getenv('RENDER') == 'true' else 'false') == 'true'


def key(tenant, channel, value):
    return hashlib.sha256(f'{tenant}:{channel}:{value}'.encode()).hexdigest()[:24] if value else ''


def record_call(tenant, identifier, outcome):
    """Keep whole-call outcomes out of the per-question delivery timeline."""
    record(tenant, 'phone', identifier, 'call.' + outcome)


def record(tenant, channel, identifier, *stages, timings=None, account='', provider='', reason='', started=None,
           call_milestone=None):
    """Batch milestones in one transaction. Omit durations when unmeasured."""
    if channel not in ('phone', 'email', 'whatsapp', 'web') or not identifier or not stages:
        return
    stamp = time.time()
    trace = key(tenant, channel, identifier)
    try:
        if account and has_app_context():
            account = hmac.new(str(current_app.secret_key).encode(), str(account).encode(), 'sha256').hexdigest()
        rows = []
        for index, stage in enumerate(stages):
            last = index == len(stages)-1
            elapsed = max(0, round((stamp-started)*1000)) if last and started else None
            at = stamp
            if timings and stage in timings:
                begin, at = timings[stage]
                elapsed = max(0, round((at-begin)*1000)) if begin is not None else None
            rows.extend((tenant, trace, channel, key(tenant, channel, account), stage,
                         (reason if reason in REASONS else 'check_activity') if last and reason else '',
                         key(tenant, channel, provider) if stage in ('accepted','receipt_accepted') else '', at+index/1000000, elapsed))
        if channel == 'phone' and call_milestone:
            sid, milestone = call_milestone
            rows.extend((tenant, key(tenant, channel, sid), channel, '', 'call.' + milestone, '', '', stamp, None))
        if channel == 'phone' and not provider and _in_background() and _WAITING.acquire(blocking=False):
            # A caller must not wait in silence for bookkeeping. Every row already has its own time.
            try:
                _WRITER.submit(_write_waiting, tenant, channel, stages, provider, rows, stamp)
                return
            except RuntimeError:
                _WAITING.release()  # Shutting down: save it now instead.
        _write(tenant, channel, stages, provider, rows, stamp)
    except Exception:
        logging.getLogger(__name__).warning('channel_activity_write_unavailable')


def _write_waiting(*args):
    try:
        _write(*args)
    except Exception:
        logging.getLogger(__name__).warning('channel_activity_write_unavailable')
    finally:
        _WAITING.release()


def _write(tenant, channel, stages, provider, rows, stamp):
    with connection(tenant, write=bool(provider)) as db:
        db.execute('DELETE FROM channel_activity WHERE tenant=? AND stamp<?', (tenant, stamp-WINDOW))
        db.execute('INSERT INTO channel_activity(tenant,trace,channel,account,stage,reason,receipt,stamp,elapsed) VALUES '
                   + ','.join(['(?,?,?,?,?,?,?,?,?)']*(len(rows) // 9))+' ON CONFLICT DO NOTHING', tuple(rows))
        if provider and ('accepted' in stages or 'receipt_accepted' in stages):
            token = key(tenant, channel, provider)
            for event in db.execute("""SELECT status,stamp FROM channel_feedback
                    WHERE tenant=? AND channel=? AND receipt=? AND stamp>=? AND status<>'bound'""",
                    (tenant, channel, token, stamp-WINDOW)).fetchall():
                _apply_receipt(db, tenant, channel, token, event['status'], event['stamp'])


def purge(tenant):
    with connection(tenant) as db:
        db.execute('DELETE FROM channel_feedback WHERE tenant=? AND stamp<?', (tenant, time.time()-WINDOW))
        db.execute('DELETE FROM channel_activity WHERE tenant=? AND stamp<?', (tenant, time.time()-WINDOW))


def receipt(tenant, channel, provider, status):
    from service.channel_delivery import remember
    if not isinstance(provider, str) or not 0 < len(provider) <= 200:
        return
    if status not in ('delivered', 'bounced', 'failed', 'read', 'sent', 'complained', 'suppressed'):
        return
    stamp = time.time()
    token = key(tenant, channel, provider)
    with connection(tenant, write=True) as db:
        remember(db, tenant, channel, token, status, stamp)
        _apply_receipt(db, tenant, channel, token, status, stamp)


def _apply_receipt(db, tenant, channel, token, status, stamp):
    # Ignore late progress callbacks once a stronger outcome is known.
    if status in ('sent', 'delivered', 'read'):
        seen = {row['status'] for row in db.execute(
            'SELECT status FROM channel_feedback WHERE tenant=? AND channel=? AND receipt=?',
            (tenant, channel, token)).fetchall()}
        if (seen.intersection({'failed', 'bounced', 'suppressed', 'complained'})
                or (status == 'sent' and seen.intersection({'delivered', 'read'}))
                or (status == 'delivered' and 'read' in seen)):
            return
    db.execute("""INSERT INTO channel_activity(tenant,trace,channel,account,stage,reason,receipt,stamp)
               SELECT tenant,trace,channel,account,
                      CASE WHEN stage='receipt_accepted' THEN 'receipt_' ELSE '' END || ?,'','',?
               FROM channel_activity
               WHERE tenant=? AND channel=? AND receipt=? AND stage IN ('accepted','receipt_accepted') AND stamp>=?
               ON CONFLICT DO NOTHING""",
               (status, stamp, tenant, channel, token, time.time()-WINDOW))


def listing(tenant, channel='', day=None, status=''):
    start = max(time.time()-WINDOW, day or 0)
    end = day+86400 if day else time.time()+1
    with connection(tenant) as db:
        rows = db.execute("""WITH recent AS (
            SELECT trace, MAX(stamp) AS latest FROM channel_activity
            WHERE tenant=? AND stamp>=? AND stamp<? AND (?='' OR channel=?)
                AND substr(stage,1,5)<>'call.'
            GROUP BY trace HAVING (?='' OR MAX(CASE WHEN stage=? THEN 1 ELSE 0 END)=1)
            ORDER BY latest DESC LIMIT 100
        )
        SELECT a.trace,a.channel,a.account,a.stage,a.reason,a.stamp,a.elapsed
        FROM channel_activity a JOIN recent r ON a.trace=r.trace
        WHERE a.tenant=? AND a.stamp>=? AND substr(a.stage,1,5)<>'call.' ORDER BY r.latest DESC,a.stamp""",
        (tenant,start,end,channel,channel,status,status,tenant,time.time()-WINDOW)).fetchall()
        # Legacy/recovered holds have no provider trace. Project only the recorded state,
        # never infer playback, verification or generation from a saved draft.
        holds = []
        if channel in ('', 'phone') and status in ('', 'needs_review'):
            holds = db.execute('''SELECT id,updated FROM business_operations
                       WHERE tenant=? AND channel='phone' AND state='needs_review'
                       AND updated>=? AND updated<? ORDER BY updated DESC LIMIT 100''',
                       (tenant,start,end)).fetchall()
    traces = {}
    for row in rows:
        trace = traces.setdefault(row['trace'],dict(trace=row['trace'], channel=row['channel'], account='', steps=[]))
        trace['account'] = trace['account'] or row['account']
        trace['steps'].append({k:row[k] for k in ('stamp','stage','reason','elapsed')})
    for hold in holds:
        identifier = key(tenant, 'phone', hold['id'])
        trace = traces.setdefault(identifier,dict(trace=identifier, channel='phone', account='', steps=[]))
        if not any(step['stage']=='needs_review' for step in trace['steps']):
            trace['steps'].append(dict(stage='needs_review',stamp=hold['updated'],reason='operation_state',elapsed=None))
    return sorted(traces.values(), key=lambda t:t['steps'][-1]['stamp'], reverse=True)[:100]
