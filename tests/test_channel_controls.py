from tests.conftest import set_test_identity
from tests.test_business_channel_providers import configured as _configured, intake

from tests.test_whatsapp_buyer_journey import buyer as _buyer
from tests.test_whatsapp_webhook import _cloud_payload, cloud_post

buyer = _buyer
configured = _configured


def owner(client, role='business_owner'):
    with client.session_transaction() as state:
        set_test_identity(client, state, {'id':'tester','roles':[role],'tenant':'EXAMPLE'})


def change(client, channel, mode, **kwargs):
    path = '/admin/api/channel-control/'+channel+'?tenant=EXAMPLE'
    result = client.get(path)
    assert result.status_code == 200, result.data[:160]
    return client.put(path, json={'mode':mode,'revision':result.json['revision'],**kwargs})


def test_pause_shutdown_resume(client, buyer):
    owner(client)
    assert change(client,'web','temporary', email='a@x.com?bcc=other').status_code == 400
    url = '/widget.js?tenant=EXAMPLE'
    etag = client.get(url).headers['ETag']
    assert change(client,'web','temporary',email='public@example.org').status_code==200
    paused = client.get('/chat_ui?tenant=EXAMPLE')
    assert b'mailto:public@example.org' in paused.data
    assert client.post('/chat_api',json={'tenant':'EXAMPLE','message':'hi','conversation_token':'old'}).status_code==403
    assert change(client,'web','shutdown').status_code==400
    assert change(client,'web','shutdown',confirm=True).status_code==200
    assert b'iframe' not in client.get(url,headers={'If-None-Match':etag}).data
    assert client.get('/chat_ui?tenant=EXAMPLE').status_code==204
    assert change(client,'web','enabled').status_code==200
    assert b'iframe' in client.get(url).data
    assert client.post('/chat_api',json={'tenant':'EXAMPLE','message':'monthly subscriptions'}).status_code==200


def test_isolated_disconnect_and_permissions(client, buyer):
    owner(client,'business_staff')
    assert client.get('/admin/api/channel-control/web?tenant=EXAMPLE').status_code==403
    owner(client)
    assert client.get('/admin/api/channel-control/web?tenant=OTHER').status_code==403
    assert change(client,'whatsapp','disconnected',confirm=True).status_code==200
    assert cloud_post(client,_cloud_payload('phone-id')).status_code==200
    assert not buyer.sent
    assert b'iframe' in client.get('/widget.js?tenant=EXAMPLE').data
    assert change(client,'whatsapp','enabled').status_code==200
    assert 'Starter' in buyer('monthly subscriptions')


def preview(client, channel, text, token=None):
    response=client.post('/admin/api/test-agent?tenant=EXAMPLE',json={
        'message':text,'preview':channel,'conversation_token':token})
    assert response.status_code==200, response.data[:180]
    return response.json


def test_owner_preview_scoped_and_linked(client, buyer, monkeypatch):
    from service import business_operations
    owner(client,'business_staff')
    for channel in ('email','phone','whatsapp'):
        assert client.post('/admin/api/test-agent?tenant=EXAMPLE',json={'message':'test','preview':channel}).status_code==403
    owner(client)
    before=business_operations.listing('EXAMPLE')
    for channel in ('email','whatsapp'):
        turn=preview(client,channel,'monthly subscriptions')
        assert 'Starter' in turn['reply'] and turn['preview_only']
        assert turn['version'] and turn['elapsed_ms']>0 and turn['trace']
        token=turn['conversation_token']
        for text in ('where do I buy it?', 'send me the link again'):
            answer=preview(client,channel,text,token)
            assert answer['reply'].count('https://vertex-seven.com/console/?apply=1')==1
            if channel=='email':
                assert 'href="https://vertex-seven.com/console/?apply=1"' in answer['html']
            token=answer['conversation_token']
        assert client.post('/admin/api/test-agent?tenant=EXAMPLE',json={'preview':'phone','conversation_token':token,'message':'0'}).status_code==403
    intro=preview(client,'phone','start')
    assert 'Starter' in preview(client,'phone','monthly subscriptions',intro['conversation_token'])['reply']
    assert not buyer.sent and business_operations.listing('EXAMPLE')==before


def test_one_edit_reaches_all_renderers(client, buyer):
    owner(client)
    question='How long is the trial lesson?'
    versions=set()
    for length in ('22 minutes','38 minutes'):
        saved=client.put('/admin/api/faq?tenant=EXAMPLE',json=[{'q':question,'a':'A trial lesson lasts '+length+'.'}])
        assert saved.status_code==200,saved.data[:180]
        assert length in client.post('/chat_api',json={'tenant':'EXAMPLE','message':question}).json['reply']
        assert length in buyer(question)
        token=preview(client,'phone','start')['conversation_token']
        for channel in ('email','whatsapp','phone'):
            result=preview(client,channel,question,token if channel=='phone' else None)
            assert length in result['reply'], (channel,result['reply'])
            versions.add(result['version'])
    assert len(versions)==2


def test_simulated_callback_never_saves(buyer,app,client):
    from service import business_operations,analytics_db
    owner(client)
    app.container.storage.write_json('EXAMPLE','sales_actions.json',{
        'consultation':{'enabled':False,'slots':[]},'quote':{'enabled':False},'callback':{'enabled':True}})
    before=analytics_db.get_leads(tenant='EXAMPLE')
    token=None
    for phrase in ('start','call me back','07700900455','my name is Maya','yes'):
        result=preview(client,'phone',phrase,token)
        token=result['conversation_token']
    assert result['outcome']=='simulated callback' and 'No lead saved' in result['reply']
    assert not business_operations.listing('EXAMPLE')
    assert analytics_db.get_leads(tenant='EXAMPLE')==before


def test_queued_email_held_when_disconnected(client,app,configured):
    from service import business_operations, channel_worker
    root=configured
    event=intake(client)
    assert event.status_code==200 and 'reference' in event.json
    owner(client)
    assert change(client,'email','disconnected',confirm=True).status_code==200
    with app.app_context():
        assert channel_worker.process_one(root,'EXAMPLE')
    job=business_operations.get('EXAMPLE',event.json['reference'])
    assert job['state']=='needs_review' and job['error_code']=='channel_disabled'
    assert change(client,'email','enabled').status_code==200
    assert business_operations.get('EXAMPLE',job['id'])['state']=='needs_review'


def test_phone_preview_answers_bounded_arithmetic_without_worker(client, monkeypatch):
    from service import channel_worker

    owner(client)
    def unexpected(*args, **kwargs):
        raise AssertionError('standalone arithmetic must not reach the worker')

    monkeypatch.setattr(channel_worker, '_answer', unexpected)
    token = preview(client, 'phone', 'start')['conversation_token']
    for phrase, expected in (('What is 17 plus 26?', '43.'), ("What's one plus one?", '2.')):
        result = preview(client, 'phone', phrase, token)
        assert result['reply'].startswith(expected)
        assert result['preview_only'] and result['actions'] == []
        token = result['conversation_token']


def test_phone_simple_calculation_does_not_infer_billing_or_follow_another_request():
    from service.phone_general_question import simple_calculation

    assert simple_calculation('What is 17 plus 26 and how much is my invoice?') == ''
    assert simple_calculation('How much will my next invoice be?') == ''
    assert simple_calculation('What is £17 plus £26?') == ''
    assert simple_calculation('What is 123456 plus 234567?') == ''


def test_channel_status_includes_every_pause_state_in_one_owner_only_read(client, app):
    from service import channel_controls as controls
    storage = app.container.storage
    storage.write_json('EXAMPLE', controls.filename('whatsapp'), {'mode': 'disconnected'})
    assert client.get('/admin/api/business-channels?tenant=EXAMPLE').status_code == 401
    with client.session_transaction() as state:
        state.clear()
    from tests.test_owner_console import sign_in
    sign_in(client)
    response = client.get('/admin/api/business-channels?tenant=EXAMPLE')
    assert response.status_code == 200
    assert response.json['delivery'] == {'web': 'enabled', 'whatsapp': 'disconnected', 'phone': 'enabled', 'email': 'enabled'}
