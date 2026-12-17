"""Signed synthetic channel timing probes and safety regressions."""
import hashlib
import hmac
import json
import pytest
import statistics
import time
from xml.etree import ElementTree as ET

from service import business_operations as operations, channel_worker, subscriptions
from tests.test_business_channel_providers import configured as _configured, phone

from tests.test_business_channel_providers import intake, received, signature, fake_answer
from tests.test_whatsapp_configuration import configure
from tests.conftest import set_test_identity
from service import channel_activity as activity
from connectors import business_email

configured = _configured


def test_public_intro(client, app, configured, monkeypatch):
    monkeypatch.setattr(subscriptions, 'internal_business', lambda tenant: tenant == 'EXAMPLE')
    samples = []
    for index in range(12):
        call = {'CallSid': f'CA{index:032x}'}
        opening = ET.fromstring(phone(client, app, **call).data)
        start = time.perf_counter()
        response = phone(client, app, opening.find('Gather').get('action'), **call,
                         SpeechResult=['What is V7?', 'What does Vertex Seven do?'][index % 2])
        result = ET.fromstring(response.data)
        if result.find('Redirect') is not None:
            channel_worker.process_one(configured, 'EXAMPLE')
            result = ET.fromstring(phone(client, app, result.findtext('Redirect'), **call).data)
        samples.append(round(1000 * (time.perf_counter()-start), 1))
    print('turn ms', statistics.median(samples), max(samples), 'opening words', len(opening.findtext('Say/prosody').split()))
    assert all(j['state'] == 'completed' for j in operations.listing('EXAMPLE'))
    assert 'Vertex Seven' in result.findtext('Gather/Say/prosody')
    assert result.find('Gather') is not None
    assert len(opening.findtext('Say/prosody').split()) <= 9
    assert all('playback_requested' in stages(t) for t in activity.listing('EXAMPLE'))
    again = phone(client, app, opening.find('Gather').get('action'), **call, SpeechResult='What does Vertex Seven do?')
    assert 'Vertex Seven' in again.text
    assert len(operations.listing('EXAMPLE')) == 12
    assert len(activity.listing('EXAMPLE', status='duplicate')) == 1
    phone(client, app, result.find('Gather').get('action'), **call, SpeechResult='What is V7? Book me in.')
    assert operations.listing('EXAMPLE')[0]['state'] == 'queued'


def stages(trace):
    return [s['stage'] for s in trace['steps']]


def test_hold_and_owner_only_timeline(client, app, configured, monkeypatch):
    monkeypatch.setattr(subscriptions, 'internal_business', lambda tenant: False)
    fake_answer(monkeypatch, configured, verified=False)
    action = ET.fromstring(phone(client, app).data).find('Gather').get('action')
    poll = ET.fromstring(phone(client, app, action, SpeechResult='What is V7?').data).findtext('Redirect')
    assert poll and channel_worker.process_one(configured, 'EXAMPLE')
    result = ET.fromstring(phone(client, app, poll).data)
    assert result.find('Gather') is not None
    activity.record('OTHER','phone','private','received')
    url = '/admin/api/business-operations?view=activity&channel=phone&tenant='
    with client.session_transaction() as state:
        set_test_identity(client,state,{'id':'owner','role':'business_owner','tenant':'EXAMPLE'})
    assert client.get(url+'OTHER').status_code == 403
    res = client.get(url+'EXAMPLE&status=needs_review')
    trace, = res.json['traces']
    assert res.headers['Cache-Control']=='no-store'
    assert 'drafted' in stages(trace) and 'playback_requested' not in stages(trace)
    assert not any(item in res.text for item in ['447700','What is','private','OTHER','SpeechResult'])
    assert client.get(url+'EXAMPLE&day=2020-01-01').json['traces'] == []


def test_signed_email_receipt_is_scoped(client, configured, monkeypatch):
    intake(client)
    intake(client)
    monkeypatch.setattr(business_email,'receive',lambda _: received())
    fake_answer(monkeypatch, configured)
    monkeypatch.setattr(business_email,'send_reply',lambda *_:'opaque-id')
    for _ in range(2):
        assert channel_worker.process_one(configured,'EXAMPLE')
    for address in ['other','business','business']:
        body=json.dumps({'type':'email.delivered','data':{'from':address+'@example.com','email_id':'opaque-id'}}).encode()
        assert client.post('/channels/email/webhook',data=body,headers=signature(body)).status_code==200
        if address=='other':
            assert not activity.listing('EXAMPLE',status='delivered')
    trace,=activity.listing('EXAMPLE')
    assert stages(trace).count('delivered')==1
    assert {'accepted','duplicate','drafted','approved'} <= set(stages(trace))
    assert '@' not in str(trace) and 'opaque-id' not in str(trace)


@pytest.mark.parametrize('extra',[{'headers':{'List-Unsubscribe':'anything'}},{'subject':'Out of office: back later'},
                                  {'headers':{'Return-Path':'<>'}},{'headers':{'X-Autoreply':'yes'}}])
def test_loop_markers(extra):
    assert business_email.content(received(**extra),expected_sender='visitor@example.net',
                                  expected_recipient='business@example.com')['automated']


def test_meta_sample_and_receipts(client,app):
    configure(app)
    def post(**extra):
        value={'metadata':{'phone_number_id':'12345'},**extra}
        body=json.dumps({'entry':[{'changes':[{'value':value}]}]}).encode()
        sig=hmac.new(b'synthetic-meta-secret',body,hashlib.sha256).hexdigest()
        return client.post('/whatsapp/webhook',data=body,content_type='application/json',
                           headers={'X-Hub-Signature-256':'sha256='+sig})
    assert post(messages=[{'from':'16315551234','id':'wamid.ID','type':'text','text':{'body':'test'}}]).status_code==200
    trace,=activity.listing('EXAMPLE')
    assert stages(trace)==['verified','sample_test']
    for tenant in ['EXAMPLE','OTHER']:
        activity.record(tenant,'whatsapp','input','accepted',provider='wamid.out')
    assert post(statuses=[{'id':'wamid.out','status':'delivered'}]).status_code==200
    assert activity.listing('EXAMPLE', status='delivered')
    assert not activity.listing('OTHER', status='delivered')



def test_widget_origin_and_reply(client):
    body={'tenant':'EXAMPLE','message':'Hello'}
    assert client.post('/chat_api',json=body,headers={'Origin':'https://wrong.invalid'}).status_code==403
    rejected,=activity.listing('EXAMPLE','web')
    assert rejected['steps'][-1]['reason']=='origin_rejected'
    response=client.post('/chat_api',json=body)
    assert response.status_code==200
    assert activity.listing('EXAMPLE','web',status='response_returned')
    assert 'Hello' not in str(activity.listing('EXAMPLE','web'))


def test_retry_keeps_thread_and_key(monkeypatch):
    attempts=[]
    def post(method,path,**kwargs):
        attempts.append(kwargs)
        if len(attempts)==1:
            raise business_email.EmailTransportError('email_provider_unavailable')
        return {'id':'receipt'}
    monkeypatch.setattr(business_email,'_once',post)
    clean=business_email.content(received(headers={'References':'<prior@example.net> invalid'}),
                                 expected_sender='visitor@example.net',expected_recipient='business@example.com')
    job={'id':'job','source_address':'visitor@example.net','payload':{**clean,'recipient':'business@example.com'}}
    assert business_email.send_reply(job,'Hello')=='receipt'
    first,second=attempts
    assert first==second and first['idempotency_key']=='v7-reply-job'
    assert first['data']['headers']['References']=='<prior@example.net> <synthetic@example.net>'


def test_optout_stops_before_model(client,configured,monkeypatch):
    intake(client)
    monkeypatch.setattr(business_email,'receive',lambda _:received(text='Please unsubscribe me'))
    calls=fake_answer(monkeypatch,configured)
    assert channel_worker.process_one(configured,'EXAMPLE')
    assert not calls and operations.listing('EXAMPLE')[0]['state']=='needs_review'


def test_retention_and_duplicate_stages(app):
    activity.record('EXAMPLE','web','event','received','routed')
    activity.record('EXAMPLE','web','event','received','routed')
    trace,=activity.listing('EXAMPLE')
    assert stages(trace)==['received','routed']
    with operations.connection('EXAMPLE',write=True) as db:
        db.execute('UPDATE channel_activity SET stamp=0 WHERE tenant=?',('EXAMPLE',))
    assert not activity.listing('EXAMPLE')
    activity.purge('EXAMPLE')
    with operations.connection('EXAMPLE') as db:
        assert not db.execute('SELECT 1 FROM channel_activity WHERE tenant=?',('EXAMPLE',)).fetchone()


def test_receipt_and_team_reply_are_separate(app):
    for stage, provider in [('receipt_accepted','ack'),('accepted','team')]:
        activity.record('EXAMPLE','email','same-job',stage,provider=provider)
    activity.receipt('EXAMPLE','email','ack','delivered')
    assert not activity.listing('EXAMPLE',status='delivered')
    activity.receipt('EXAMPLE','email','team','bounced')
    trace, = activity.listing('EXAMPLE')
    assert stages(trace)==['receipt_accepted','accepted','receipt_delivered','bounced']
