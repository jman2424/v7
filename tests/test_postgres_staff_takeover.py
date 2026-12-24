"""Native PostgreSQL staff takeover: migration grants, row security, races and saved history."""
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from service import session_store, staff_takeover as takeover
from tests.test_postgres_channels import _app

SID = 'wa:447700900123'
ROUTE = {'source': 'cloud', 'number': '10001', 'account': ''}


def user(name):
    return {'id': name, 'email': name + '@example.test'}


def test_native_takeover_reply_window_and_release(pg_runtime):
    tenant = pg_runtime['tenant']
    before = takeover.snapshot(tenant, 'whatsapp', SID)
    takeover.note_inbound(tenant, SID, time.time() - 60, ROUTE)
    takeover.note_inbound(tenant, SID, time.time() - 90000, ROUTE)
    assert takeover.claim(tenant, 'whatsapp', SID, user('amy')).holder == 'amy'
    assert takeover.interrupted(tenant, 'whatsapp', SID, before)
    message, created = takeover.reply(tenant, 'whatsapp', SID, user('amy'), 'Hello', 'request-0001')
    assert created and takeover.reply(tenant, 'whatsapp', SID, user('amy'), 'Hello', 'request-0001')[1] is False
    takeover.settle(message, 'sent')
    details = takeover.details(tenant, 'whatsapp', SID)
    assert details['states'] == {message['seq']: 'sent'} and takeover.route(tenant, SID) == ROUTE
    takeover.release(tenant, 'whatsapp', SID, user('amy'))
    assert not takeover.snapshot(tenant, 'whatsapp', SID).held
    assert takeover.interrupted(tenant, 'whatsapp', SID, before)
    takeover.claim_all(tenant, user('amy'))
    assert takeover.snapshot(tenant, 'web', 'any').scope == 'all'
    takeover.release_all(tenant, user('owner'), owner=True)
    assert not takeover.overview(tenant)[0].held
    takeover.claim(tenant, 'web', 'visit', user('amy'))
    takeover.reply(tenant, 'web', 'visit', user('amy'), 'Hi', 'request-0002')
    hold, messages = takeover.visitor_updates(tenant, 'visit', 0)
    assert hold.held and [row['body'] for row in messages] == ['Hi']
    assert takeover.details(tenant, 'web', 'visit')['seen']
    takeover.erase(tenant, SID)
    assert takeover.route(tenant, SID) == {}


def test_native_simultaneous_claims_have_one_winner(pg_runtime):
    tenant, gate = pg_runtime['tenant'], Barrier(2)

    def attempt(name):
        gate.wait()
        try:
            return takeover.claim(tenant, 'web', 'race', user(name)).holder
        except takeover.TakeoverError as error:
            return error.code

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(attempt, ['amy', 'ben']))
    assert sorted(results)[-1] == 'takeover_held' and len(set(results)) == 2


def test_native_rows_are_private_to_their_business(pg_runtime):
    import psycopg
    tenant, other = pg_runtime['tenant'], pg_runtime['other']
    takeover.claim(tenant, 'web', 'visit', user('amy'))
    takeover.reply(tenant, 'web', 'visit', user('amy'), 'Private', 'request-0001')
    assert not takeover.snapshot(other, 'web', 'visit').held
    with session_store.postgres_connection(other) as db:
        for table in ('staff_takeovers', 'staff_messages'):
            assert db.execute(f'SELECT * FROM v7_private.{table}').fetchall() == []
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with db.transaction():
                db.execute("INSERT INTO v7_private.staff_takeovers(tenant,channel,session_id) VALUES(%s,'web','x')", (tenant,))
    admin = pg_runtime['admin']
    for role in ('anon', 'authenticated', 'service_role'):
        for table in ('staff_takeovers', 'staff_messages'):
            assert not admin.execute('SELECT has_table_privilege(%s,%s,%s)',
                                     (role, 'v7_private.' + table, 'SELECT')).fetchone()[0]


def test_native_console_reads_a_recent_chat(pg_runtime, monkeypatch):
    from routes import admin_takeover_api as api
    from service.analytics_db import log_message
    tenant, other = pg_runtime['tenant'], pg_runtime['other']
    app = _app(pg_runtime, monkeypatch)
    with app.app_context():
        log_message(tenant=tenant, channel='web', direction='inbound', session_id='visit', text='Hello', message_id='m1')
        ref = api._reference(tenant, 'web', 'visit')
        assert api._conversation(tenant, ref) == ('web', 'visit')
        with pytest.raises(takeover.TakeoverError, match='conversation_not_found'):
            api._conversation(other, ref)
