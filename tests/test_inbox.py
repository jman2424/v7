"""Unified inbox: every channel in one order, evidence without invention, and role, tenant and retention limits."""
from datetime import datetime, timedelta, timezone
import time

import pytest

from service import analytics_db, business_operations as operations, inbox
from service.channel_activity import record, record_call
from service.tenant_service import TenantService
from tests.test_business_channel_providers import CALL, configured as _configured, phone
from tests.test_owner_console import sign_in

configured = _configured
NOW = datetime.now(timezone.utc)
CALLER, WRITER = '+447700900002', 'visitor@example.net'


def said(tenant, channel, session, text, minutes, kind='msg_in', intent=''):
    analytics_db._ensure_ready()
    with analytics_db._conn() as db:
        db.execute('INSERT INTO events(ts_utc,tenant,event_type,channel,session_id,lead_id,intent,text) VALUES(?,?,?,?,?,?,?,?)',
                   ((NOW - timedelta(minutes=minutes)).isoformat(), tenant, kind, channel, session, session, intent, text))


def turn(tenant, channel, conversation, text, minutes, *, state='completed', reply='', provider='', error='', number=1, **payload):
    """One saved phone turn or email, exactly as the queue stores it."""
    job, _ = operations.enqueue(tenant, channel, f'{conversation}:{number}', conversation,
                                CALLER if channel == 'phone' else WRITER, {'recipient': 'x', 'text': text, **payload}, daily_limit=1000)
    stamp = time.time() - minutes * 60
    with operations.connection(tenant) as db:
        db.execute('UPDATE business_operations SET state=?,reply=?,provider_id=?,error_code=?,created=?,updated=? WHERE id=?',
                   (state, reply, provider, error, stamp, stamp, job['id']))
        db.commit()
    return job['id']


def listed(client, **query):
    response = client.get('/admin/api/inbox', query_string={'tenant': 'EXAMPLE', 'period': 'all', **query})
    assert response.status_code == 200 and 'no-store' in response.headers['Cache-Control']
    return response.get_json()


def opened(client, thread, **query):
    return client.get('/admin/api/inbox/' + thread['ref'], query_string={'tenant': 'EXAMPLE', **query})


@pytest.fixture
def busy_day(app):
    said('EXAMPLE', 'web', 'visitor-1', 'Do you deliver?', 50)
    said('EXAMPLE', 'web', 'visitor-1', 'Yes, on weekdays.', 49, 'msg_out')
    said('EXAMPLE', 'whatsapp', 'wa:447700900123', 'Is the blue one in stock?', 30)
    turn('EXAMPLE', 'phone', 'phone:' + CALL, 'What time do you open?', 20, reply='We open at nine.', phone_reply_verified=True)
    turn('EXAMPLE', 'email', 'thread-1', 'Can I have a quote?', 10, state='needs_review', reply='Draft quote', subject='Quote')


def test_all_channels_share_one_latest_first_list(client, busy_day):
    sign_in(client)
    data = listed(client)
    assert [row['channel'] for row in data['threads']] == ['email', 'phone', 'whatsapp', 'web']
    email, call, wa, web = data['threads']
    assert (email['contact'], email['title'], email['status'], email['attention']) == (WRITER, 'Quote', 'review', True)
    assert email['preview_from'] == 'draft'
    assert (call['contact'], call['preview'], call['has_transcript']) == (CALLER, 'We open at nine.', True)
    assert (wa['status'], wa['preview']) == ('waiting', 'Is the blue one in stock?')
    assert (web['status'], web['count'], web['title']) == ('replied', 2, 'Do you deliver?')
    assert data['next_offset'] is None and data['channels'] == ['web', 'whatsapp', 'phone', 'email']
    # New activity moves an older conversation to the top.
    said('EXAMPLE', 'web', 'visitor-1', 'Thanks', 0)
    assert listed(client)['threads'][0]['channel'] == 'web'
    # Private identifiers never reach the browser.
    raw = client.get('/admin/api/inbox?tenant=EXAMPLE&period=all').text
    assert all(value not in raw for value in (CALL, 'visitor-1', 'thread-1', 'wa:447700900123'))


def test_filters_search_and_paging(client, busy_day):
    sign_in(client)
    for channel in ('web', 'whatsapp', 'phone', 'email'):
        assert [row['channel'] for row in listed(client, channel=channel)['threads']] == [channel]
    assert [row['channel'] for row in listed(client, status='attention')['threads']] == ['email', 'whatsapp']
    assert [row['channel'] for row in listed(client, q='open nine')['threads']] == ['phone']
    assert [row['channel'] for row in listed(client, q='nine')['threads']] == ['phone']
    assert [row['channel'] for row in listed(client, q='deliver')['threads']] == ['web']
    # Internal payload keys are not customer words.
    assert listed(client, q='recipient')['threads'] == []
    assert [row['channel'] for row in client.get('/admin/api/inbox?tenant=EXAMPLE&minutes=25').get_json()['threads']] == ['email', 'phone']
    for bad in ({'channel': 'fax'}, {'status': 'other'}, {'offset': '-1'}, {'offset': 'x'}):
        assert client.get('/admin/api/inbox', query_string={'tenant': 'EXAMPLE', **bad}).status_code == 400
    for index in range(40):
        said('EXAMPLE', 'web', f'extra-{index}', f'Question {index}', 100 + index)
    first = listed(client)
    rest = listed(client, offset=first['next_offset'])
    refs = [row['ref'] for row in first['threads'] + rest['threads']]
    assert len(refs) == len(set(refs)) == 44 and rest['next_offset'] is None


def test_thread_keeps_words_replies_and_drafts_apart(client, app, busy_day):
    played = turn('EXAMPLE', 'phone', 'phone:' + CALL, 'And Sunday?', 5, number=2, reply='Closed on Sunday.', phone_reply_verified=True)
    turn('EXAMPLE', 'phone', 'phone:' + CALL, 'mumble', 4, number=3, state='needs_review', reply='A guess', transcript_needs_review=True)
    with app.app_context():
        record('EXAMPLE', 'phone', played, 'playback_requested')
    sign_in(client)
    call = next(row for row in listed(client)['threads'] if row['channel'] == 'phone')
    detail = opened(client, call).get_json()
    assert [(m['event_type'], m['state']) for m in detail['messages']] == [
        ('msg_in', ''), ('msg_out', 'answer_ready'), ('msg_in', ''), ('msg_out', 'playback_requested'),
        ('msg_in', 'unclear'), ('draft', 'draft'), ('activity', 'held_needs_review')]
    assert call['status'] == 'review'
    assert CALL not in opened(client, call).text


@pytest.mark.parametrize('stage,expected', [(None, 'sent'), ('delivered', 'delivered'), ('bounced', 'bounced')])
def test_email_reply_state_needs_provider_evidence(client, app, stage, expected):
    job = turn('EXAMPLE', 'email', 'mail', 'Hello', 5, reply='Hi there', provider='provider-1')
    if stage:
        with app.app_context():
            record('EXAMPLE', 'email', job, stage)
    sign_in(client)
    row, = listed(client)['threads']
    assert row['status'] == expected
    assert opened(client, row).get_json()['messages'][-1]['state'] == expected


def test_an_acknowledgement_or_closed_draft_is_not_shown_as_a_sent_reply(client, app):
    turn('EXAMPLE', 'email', 'receipt', 'Quote please', 5, reply='Unsent draft', provider='receipt-1', error='email_receipt_sent')
    sign_in(client)
    row, = listed(client)['threads']
    message = opened(client, row).get_json()['messages'][-1]
    assert row['status'] == 'closed' and (message['event_type'], message['state']) == ('draft', 'draft')


def test_activity_without_words_is_a_call_without_a_transcript(client, app, configured):
    """The reported day: a call with playback, review and empty-speech activity but nothing readable."""
    response = phone(client, app)
    assert response.status_code == 200
    with app.app_context():
        for sid, ending in (('CA' + '7' * 32, 'ended_silence'), ('CA' + '8' * 32, 'provider_completed')):
            record_call('EXAMPLE', sid, 'started')
            record_call('EXAMPLE', sid, ending)
            record('EXAMPLE', 'phone', sid + ':silence:1', 'verified', 'empty_speech')
        record('EXAMPLE', 'phone', 'f' * 32, 'playback_requested')
        record('EXAMPLE', 'phone', 'e' * 32, 'needs_review')
    sign_in(client)
    rows = listed(client)['threads']
    assert sorted(row['status'] for row in rows) == ['in_progress', 'no_speech', 'no_transcript']
    for row in rows:
        assert not row['has_transcript'] and row['preview'] == '' and row['count'] == 0
        detail = opened(client, row).get_json()
        assert detail['messages'] == [] and detail['has_transcript'] is False and detail['status'] == row['status']
    # Words are the only thing that can be searched or need a reply.
    assert listed(client, q='playback')['threads'] == [] and listed(client, status='attention')['threads'] == []


def test_transfer_shows_its_recorded_outcome_only(client, app):
    job = turn('EXAMPLE', 'phone', 'phone:' + CALL, '', 5, state='needs_review', handover=True)
    sign_in(client)
    row, = listed(client)['threads']
    assert opened(client, row).get_json()['messages'][0]['state'] == 'transfer_requested'
    with app.app_context():
        record('EXAMPLE', 'phone', job, 'team_unanswered')
    assert opened(client, row).get_json()['messages'][0]['state'] == 'transfer_missed'


def test_phone_and_email_stay_with_the_owner(client, busy_day):
    assert client.get('/admin/api/inbox?tenant=EXAMPLE').status_code == 401
    sign_in(client)
    private = [row for row in listed(client)['threads'] if row['channel'] in ('phone', 'email')]
    # Customer access alone does not make a colleague the owner.
    sign_in(client, 'business_staff', permissions=['conversations.read', 'customers.read'])
    data = listed(client)
    assert [row['channel'] for row in data['threads']] == ['whatsapp', 'web'] and data['channels'] == ['web', 'whatsapp']
    assert listed(client, q='nine')['threads'] == []
    for channel in ('phone', 'email'):
        assert client.get(f'/admin/api/inbox?tenant=EXAMPLE&channel={channel}').status_code == 403
    for row in private:
        assert opened(client, row).status_code == 404


def test_conversation_permission_is_required(client, busy_day):
    sign_in(client, 'business_staff', permissions=['analytics.read'])
    for path in ('inbox', 'inbox/' + 'a' * 32, 'inbox/message/1', 'phone-calls/active'):
        assert client.get('/admin/api/' + path + '?tenant=EXAMPLE').status_code == 403


def test_other_businesses_stay_invisible(client, app, busy_day):
    TenantService(app.container.storage).create_tenant('OTHER', 'Other')
    said('OTHER', 'web', 'visitor-1', 'Other business words', 1)
    turn('OTHER', 'phone', 'phone:' + CALL, 'Other caller words', 1)
    with app.app_context():
        record_call('OTHER', 'CA' + '9' * 32, 'started')
        other = inbox.threads('OTHER', app.secret_key, private=True, contacts=True)['threads']
        assert len(other) == 3 and len(inbox.active_calls('OTHER', app.secret_key)) == 1
        assert inbox.active_calls('EXAMPLE', app.secret_key) == []
    sign_in(client)
    assert client.get('/admin/api/inbox?tenant=OTHER').status_code == 403
    assert client.get('/admin/api/phone-calls/active?tenant=OTHER').status_code == 403
    assert 'Other' not in client.get('/admin/api/inbox?tenant=EXAMPLE&period=all').text
    for row in other:
        assert opened(client, row).status_code == 404


def test_expired_words_leave_the_inbox(client, app, busy_day):
    sign_in(client)
    call = next(row for row in listed(client)['threads'] if row['channel'] == 'phone')
    with operations.connection('EXAMPLE') as db:
        db.execute("UPDATE business_operations SET created=? WHERE channel='phone'", (time.time() - 40 * 86400,))
        db.commit()
    assert operations.purge('EXAMPLE', 'phone', 30) == 1
    assert 'phone' not in [row['channel'] for row in listed(client)['threads']]
    assert opened(client, call).status_code == 404


def test_saved_search_links_and_earlier_messages(client, app):
    for index in range(205):
        said('EXAMPLE', 'web', 'long', f'Line {index}', 300 - index)
    said('EXAMPLE', 'web', '', 'Legacy one', 2)
    said('EXAMPLE', 'web', '', 'Legacy two', 1)
    sign_in(client)
    rows = listed(client)['threads']
    assert [row['count'] for row in rows] == [1, 1, 205]
    first = opened(client, rows[2]).get_json()
    assert [first['messages'][0]['text'], first['messages'][-1]['text']] == ['Line 5', 'Line 204']
    earlier = opened(client, rows[2], before=first['next_before']).get_json()
    assert [m['text'] for m in earlier['messages']] == [f'Line {i}' for i in range(5)] and earlier['next_before'] is None
    numbered = client.get('/admin/api/conversations?tenant=EXAMPLE&q=Legacy').get_json()['messages'][-1]
    link = client.get(f"/admin/api/inbox/message/{numbered['id']}?tenant=EXAMPLE").get_json()
    assert opened(client, link).get_json()['messages'][0]['text'] == numbered['text'] == 'Legacy one'
    assert client.get('/admin/api/inbox/message/9999?tenant=EXAMPLE').status_code == 404
    assert client.get('/admin/api/inbox/not-a-reference?tenant=EXAMPLE').status_code == 404


def active(client):
    response = client.get('/admin/api/phone-calls/active?tenant=EXAMPLE')
    assert response.status_code == 200
    return response.get_json()


def test_active_call_needs_recent_evidence_and_is_never_offered_for_takeover(client, app, configured, monkeypatch):
    sign_in(client)
    assert active(client)['calls'] == [] and active(client)['phone'] == 'on'
    phone(client, app)
    data = active(client)
    call, = data['calls']
    assert data['takeover'] == {'available': False, 'reason': 'not_supported'} and call['with_team'] is False
    assert opened(client, call).get_json()['status'] == 'in_progress'
    assert CALL not in str(data) and CALLER not in str(data)
    # The provider may never report the end of a call, so silence stops counting as evidence.
    later = time.time() + inbox.LIVE_SECONDS + 1
    with monkeypatch.context() as patch:
        patch.setattr(inbox.time, 'time', lambda: later)
        assert inbox.active_calls('EXAMPLE', app.secret_key) == []
    phone(client, app, '/channels/phone/status', CallStatus='completed')
    assert active(client)['calls'] == []
    # Nothing here can change a call.
    assert client.post('/admin/api/phone-calls/active?tenant=EXAMPLE').status_code == 405


def test_active_call_state_for_staff_and_a_switched_off_channel(client, app, configured, monkeypatch):
    phone(client, app)
    sign_in(client, 'business_staff', permissions=['conversations.read', 'conversations.reply'])
    assert [call['ref'] for call in active(client)['calls']] == [None]
    monkeypatch.setenv('V7_PHONE_ROUTES_JSON', '{}')
    assert active(client)['phone'] == 'off'


def test_reading_requires_reply_permission_for_call_controls(client, app):
    sign_in(client, 'business_staff', permissions=['conversations.read'])
    assert client.get('/admin/api/phone-calls/active?tenant=EXAMPLE').status_code == 403


def test_native_postgres_inbox_uses_the_same_queries(pg_runtime):
    tenant, other = pg_runtime['tenant'], pg_runtime['other']
    for owner in (tenant, other):
        pg_runtime['admin'].execute(
            "INSERT INTO v7_private.events(ts_utc,tenant,event_type,channel,session_id,text) VALUES(%s,%s,'msg_in','web','s',%s)",
            (NOW.isoformat(), owner, owner + ' words'))
    operations.enqueue(tenant, 'phone', 'one', 'phone:' + CALL, CALLER, {'recipient': 'x', 'text': 'Spoken words'})
    record_call(tenant, 'CA' + '7' * 32, 'started')
    options = {'private': True, 'contacts': True}
    rows = inbox.threads(tenant, 'test-secret', **options)['threads']
    assert sorted((row['channel'], row['preview']) for row in rows) == [
        ('phone', ''), ('phone', 'Spoken words'), ('web', tenant + ' words')]
    assert all(inbox.thread(tenant, 'test-secret', row['ref'], private=True) for row in rows)
    assert all(inbox.thread(other, 'test-secret', row['ref'], private=True) is None for row in rows)
    found = inbox.threads(tenant, 'test-secret', terms=['%words%'], since=time.time() - 3600, **options)['threads']
    assert len(found) == 2 and len(inbox.threads(tenant, 'test-secret', attention=True, **options)['threads']) == 1
    assert inbox.reference_for_message(tenant, 'test-secret', 1, private=True)
    assert len(inbox.active_calls(tenant, 'test-secret')) == 1
