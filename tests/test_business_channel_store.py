"""Durable queues preserve tenant isolation, decisions, leases and spend limits."""
import time

import pytest

from service import business_operations as operations, business_channels as channels


@pytest.fixture
def database(tmp_path, monkeypatch):
    monkeypatch.setenv('V7_STORAGE_BACKEND', 'sqlite')
    monkeypatch.setenv('SECURITY_DB_PATH', str(tmp_path/'operations.db'))


def enqueue(tenant='ALPHA', key='message-1', channel='email', source='customer@example.com', **kwargs):
    return operations.enqueue(tenant, channel, key, 'conversation-'+key, source,
                              {'recipient': 'business@example.com', 'text': 'Synthetic question'}, **kwargs)


def test_queue_is_idempotent_and_tenant_scoped(database):
    first, created = enqueue()
    assert created
    duplicate, created = enqueue()
    assert not created and duplicate['id'] == first['id']
    other, _ = enqueue('BETA')
    assert other['id'] != first['id']
    assert operations.get('BETA', first['id']) is None
    assert len(operations.listing('ALPHA')) == 1
    with pytest.raises(ValueError, match='operation_event_conflict'):
        enqueue(source='different@example.com')


def test_claims_are_exclusive_and_stale_workers_cannot_finish(database):
    first, _ = enqueue()
    claimed = operations.claim('ALPHA')
    assert claimed['id'] == first['id'] and claimed['state'] == 'processing'
    assert operations.claim('ALPHA') is None
    assert not operations.finish('ALPHA', first['id'], 'wrong-lease', 'completed', reply='Wrong worker')
    assert operations.finish('ALPHA', first['id'], claimed['lease'], 'needs_review', reply='A verified draft')
    assert operations.get('ALPHA', first['id'])['reply'] == 'A verified draft'


def test_approval_requires_matching_version_and_cannot_change_envelope(database):
    first, _ = enqueue()
    claimed = operations.claim('ALPHA')
    operations.finish('ALPHA', first['id'], claimed['lease'], 'needs_review', reply='A draft')
    row = operations.get('ALPHA', first['id'])
    with pytest.raises(ValueError, match='operation_changed'):
        operations.decide('ALPHA', first['id'], row['version']-1, 'approve', reply='Stale edit')
    approved = operations.decide('ALPHA', first['id'], row['version'], 'approve', reply='Approved reply')
    assert approved['state'] == 'approved' and approved['source_address'] == 'customer@example.com'
    assert operations.claim('ALPHA')['state'] == 'sending'


def test_interrupted_send_is_uncertain_and_not_repeated(database):
    first, _ = enqueue()
    claim = operations.claim('ALPHA')
    operations.finish('ALPHA', first['id'], claim['lease'], 'approved', reply='Reply')
    operations.claim('ALPHA')
    with operations.connection('ALPHA', write=True) as db:
        db.execute('UPDATE business_operations SET lease_until=? WHERE tenant=? AND id=?', (time.time()-1, 'ALPHA', first['id']))
    assert operations.claim('ALPHA') is None
    assert operations.get('ALPHA', first['id'])['state'] == 'uncertain'


def test_limits_survive_worker_runs_and_new_conversation_ids(database):
    for index in range(2):
        enqueue(key='m'+str(index), daily_limit=2)
    with pytest.raises(ValueError, match='channel_daily_limit'):
        enqueue(key='new-conversation', daily_limit=2)
    assert len(operations.listing('ALPHA')) == 2


def test_modes_grants_and_routes_fail_closed(monkeypatch):
    assert not channels.validate({})['email']['enabled']
    with pytest.raises(ValueError):
        channels.validate({'email': {'enabled': True}})
    with pytest.raises(ValueError):
        channels.validate({'email': {'enabled': True, 'privacy_confirmed': True, 'api_key': 'not-allowed'}})
    with pytest.raises(ValueError):
        channels.validate_grants({'email': True, 'phone': 'true'})
    monkeypatch.setenv('V7_EMAIL_ROUTES_JSON', '{"support@example.com":"ALPHA"}')
    assert channels.bindings('email') == {'support@example.com': 'ALPHA'}
    monkeypatch.setenv('V7_EMAIL_ROUTES_JSON', '{"support@example.com":"../BETA"}')
    assert channels.bindings('email') == {}


def test_phone_review_cannot_be_approved_as_an_email_send(database):
    first, _ = enqueue(channel='phone')
    claim = operations.claim('ALPHA')
    operations.finish('ALPHA', first['id'], claim['lease'], 'needs_review')
    with pytest.raises(ValueError, match='operation_requires_manual_followup'):
        operations.decide('ALPHA', first['id'], operations.get('ALPHA', first['id'])['version'], 'approve', reply='Send this')


def test_retention_removes_content_but_delayed_deliveries_cannot_resend(database):
    first,_=enqueue()
    with operations.connection('ALPHA',write=True) as db:
        db.execute('UPDATE business_operations SET created=? WHERE tenant=? AND id=?',(time.time()-2*86400,'ALPHA',first['id']))
    assert operations.purge('ALPHA','email',1)==1
    assert not operations.listing('ALPHA')
    duplicate,created=enqueue()
    assert not created and duplicate['id']==first['id']
    assert duplicate['payload']=={} and duplicate['source_address']==duplicate['conversation_id']==duplicate['reply']==''
    assert 'message-1' not in duplicate['event_key']
    assert operations.claim('ALPHA') is None


@pytest.mark.parametrize('value', ['!'*20000, 'a@'+'a.'*130+'com', 'a@-bad.example', 'a@bad-.example',
    'a..b@example.com', 'a@example.123', 'a@b@c.example', 'a@ÃƒÆ’Ã‚Â©xample.com', '.a@example.com', 'a.@example.com'])
def test_email_parser_rejects_hostile_and_malformed_addresses(value):
    with pytest.raises(ValueError,match='invalid_channel_address'):
        channels.address(value)


@pytest.mark.parametrize('value', ['info@example.com','a+b@example.co.uk',"valid!local@example.com"])
def test_linear_email_parser_accepts_normal_addresses(value):
    assert channels.address(value)==value

def test_home_counts_include_only_current_tenant_and_distinct_calls(database):
    enqueue(key='mail-1')
    enqueue(key='mail-1')
    enqueue(tenant='BETA', key='other-mail')
    for turn in ('1', '2'):
        operations.enqueue('ALPHA', 'phone', turn, 'phone:call-1', 'caller', {})
    old, _ = enqueue(key='old-mail')
    with operations.connection('ALPHA', write=True) as db:
        db.execute('UPDATE business_operations SET created=? WHERE tenant=? AND id=?',
                   (time.time()-8*86400, 'ALPHA', old['id']))
    with operations.connection('ALPHA', write=True) as db:
        db.execute("UPDATE business_operations SET state='needs_review' WHERE tenant=? AND channel='phone'", ('ALPHA',))
    assert operations.channel_counts('ALPHA', 10080) == {'phone': 1, 'email': 1, 'phone_pending': 1, 'email_pending': 0}
    assert operations.channel_counts('BETA', 10080) == {'phone': 0, 'email': 1, 'phone_pending': 0, 'email_pending': 0}


def test_owner_home_report_includes_recorded_channel_counts(client):
    from tests.test_subscriptions import identity
    identity(client, 'business_owner')
    enqueue(tenant='EXAMPLE', key='home-email')
    response = client.get('/admin/api/insights?tenant=EXAMPLE&minutes=10080&home_channels=1')
    assert response.status_code == 200
    assert response.json['home_channel_counts']['email'] == 1
    assert 'web' in response.json['channel_breakdown']
    assert 'whatsapp' in response.json['sessions_by_channel']


def test_owner_takeover_blocks_only_matching_thread_and_rejects_stale_actions(database):
    first, _ = enqueue()
    other, _ = enqueue(key='separate')
    foreign, _ = enqueue(tenant='BETA')
    held = operations.set_thread_review('ALPHA', first['id'], first['version'], True)
    assert operations.email_thread_hold({**first,'id':'next'}) == 'email_human_followup'
    assert not operations.email_thread_hold(other)
    assert not operations.email_thread_hold(foreign)
    with pytest.raises(LookupError):
        operations.set_thread_review('BETA', first['id'], first['version'], False)
    with pytest.raises(ValueError):
        operations.set_thread_review('ALPHA', first['id'], first['version'], False)
    resumed = operations.set_thread_review('ALPHA', held['id'], held['version'], False)
    assert not operations.email_thread_hold(resumed)
    assert 'team_review' not in resumed['payload']


def test_home_summary_avoids_report_queries_and_exposes_only_aggregate_billing(client, monkeypatch):
    from tests.test_subscriptions import identity
    from routes import admin_api_routes
    identity(client, 'business_owner')
    for name in ('get_timeseries', 'get_sessions_timeseries', 'get_common_questions', 'get_errors', 'get_overview_daily'):
        monkeypatch.setattr(admin_api_routes, name, lambda **kw: pytest.fail('full report was requested'))
    response = client.get('/admin/api/insights?tenant=EXAMPLE&summary=home&minutes=10080')
    assert response.status_code == 200
    assert 'common_questions' not in response.json and 'ai_budget' not in response.json
    assert response.json['reconciliation'] == dict(monthly=0, manual=0, automatic=0, disputes=0)
    assert response.json['whatsapp_delivery']['failed'] == 0


def test_owner_review_endpoint_protects_later_messages_and_resumes(client):
    from tests.test_subscriptions import identity
    job, _ = enqueue(tenant='EXAMPLE')
    path = '/admin/api/business-operations/'+job['id']+'/decision?tenant=EXAMPLE'
    data = {'decision': 'take_over', 'version': job['version']}
    identity(client, 'business_staff')
    assert client.post(path, json=data).status_code == 403
    identity(client, 'business_owner')
    held = client.post(path, json=data)
    assert held.status_code == 200 and held.json['operation']['payload']['team_review']
    assert client.post(path, json=data).status_code == 409
    following, _ = operations.enqueue('EXAMPLE', 'email', 'new-event', job['conversation_id'],
                                      'customer@example.com', {'recipient': 'business@example.com'})
    assert following['payload']['team_review']
    assert operations.email_thread_hold(following) == 'email_human_followup'
    result = client.post(path, json={'decision': 'resume', 'version': held.json['operation']['version']})
    assert result.status_code == 200
    assert not operations.email_thread_hold(operations.get('EXAMPLE', following['id']))


def test_owner_review_links_prioritise_pending_in_the_selected_channel(client):
    from tests.test_subscriptions import identity
    identity(client, 'business_owner')
    pending, _ = enqueue(tenant='EXAMPLE', key='for-review')
    job = operations.claim('EXAMPLE')
    operations.finish('EXAMPLE', job['id'], job['lease'], 'needs_review')
    enqueue(tenant='EXAMPLE', key='later-email')
    phone, _ = enqueue(tenant='EXAMPLE', key='later-call', channel='phone')
    enqueue(tenant='OTHER', key='other')
    path = '/admin/api/business-operations?tenant=EXAMPLE&review='
    emails = client.get(path+'email').json['operations']
    assert len(emails) == 2 and emails[0]['id'] == pending['id']
    assert operations.listing('EXAMPLE', limit=1, review='email') == [emails[0]]
    assert client.get(path+'phone').json['operations'] == [phone]
    assert client.get(path+'other').status_code == 400
