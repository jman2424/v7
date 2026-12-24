"""Signed phone budget, recovery and tenant-scoped call quality journeys."""
from contextlib import nullcontext
from types import SimpleNamespace
from xml.etree import ElementTree

import pytest

from connectors import phone_draco
from service import analytics_db, business_channels, business_operations, phone_quality
from service.ai_disclosure import draco_text
from tests.test_business_channel_providers import (
    ACCOUNT, CALL, configured as _configured, fake_answer, owner, phone,
)
from tests.test_phone_draco import draco as _draco
from tests.test_phone_speed_and_voice import gather, save_phone

configured = _configured
draco = _draco
QUALITY = '/admin/api/business-operations?tenant=EXAMPLE&view=phone_quality'


def test_configured_limit_exceeds_twelve_with_a_final_warning(client, app, configured):
    assert business_channels.validate({})['phone']['turn_limit'] == 12
    for bad in [True, None, 0, 1, 31, 7.5, '22']:
        with pytest.raises(ValueError):
            business_channels.validate({'phone': {'turn_limit': bad}})
    save_phone(configured, turn_limit=14)
    response = phone(client, app)
    for index in range(1, 15):
        response = phone(client, app, gather(response).get('action'), SpeechResult=f'{index} plus 1')
        xml = ElementTree.fromstring(response.data)
        assert str(index + 1) + '.' in ''.join(xml.itertext())
        assert ('last question' in response.text) == (index == 13)
        assert (xml.find('Hangup') is not None) == (index == 14)
    with pytest.raises(ValueError, match='call_turn_limit'):
        business_operations.enqueue('EXAMPLE', 'phone', CALL+':15', 'phone:'+CALL, '+447700900002',
                                    {'recipient': '+447700900001'}, turn_limit=14)
    assert phone_quality.report('EXAMPLE')['endings'] == {'turn_limit': 1}


def test_signed_status_and_quality_are_redacted_deduplicated_and_owner_only(client, app, configured):
    response = phone(client, app)
    for _ in range(2):
        turn = phone(client, app, gather(response).get('action'), SpeechResult='one plus one')
    assert 'Goodbye' in phone(client, app, gather(turn).get('action'), Digits='9').text
    path = '/channels/phone/status'
    assert client.post(path, data={'To': '+447700900001'}).status_code == 403
    for _ in range(2):
        assert phone(client, app, path, CallStatus='completed').status_code == 204
    phone(client, app, CallSid='CA'+'3'*32)
    phone(client, app, path, CallSid='CA'+'3'*32, CallStatus='failed')
    phone(client, app, CallSid='CA'+'4'*32)
    phone(client, app, path, CallSid='CA'+'5'*32, CallStatus='completed')
    assert client.get(QUALITY).status_code in (401, 403)
    owner(client)
    assert client.get(QUALITY.replace('EXAMPLE', 'OTHER')).status_code == 403
    result = client.get(QUALITY)
    assert result.status_code == 200 and 'no-store' in result.headers['Cache-Control']
    data = result.json
    assert data['calls'] == 3 and data['answered'] == data['answers'] == 1
    assert data['unknown'] == data['provider_only'] == data['provider_failed'] == 1
    assert data['completed'] == 1 and data['receipts'] == 2
    assert data['endings'] == {'goodbye': 1}
    assert data['median_ms'] >= 0 and data['won'] is None
    assert all(value not in result.text for value in (CALL, '447700', 'plus one'))
    assert phone_quality.report('OTHER')['calls'] == 0
    from service.channel_activity import listing
    trace, = listing('EXAMPLE', 'phone')
    assert 'playback_requested' in {step['stage'] for step in trace['steps']}
    assert not any(step['stage'].startswith('call.') for step in trace['steps'])


def test_report_uses_valid_placeholders_for_production_postgres(monkeypatch):
    from service.subscriptions import _PostgresBillingCursor

    def execute(sql, params):
        assert '%' not in sql.replace('%s', '')
        assert sql.count('%s') == len(params) and params[0] == 'EXAMPLE'
        return SimpleNamespace(fetchall=lambda: [])

    cursor = _PostgresBillingCursor(SimpleNamespace(execute=execute))
    monkeypatch.setattr(business_operations, 'connection', lambda tenant: nullcontext(cursor))
    assert phone_quality.report('EXAMPLE')['calls'] == 0


def test_only_verified_worker_answers_prepared_before_poll(client, app, configured, monkeypatch):
    from service import channel_worker, subscriptions

    monkeypatch.setenv('V7_PHONE_INLINE_WAIT_MS', '0')
    monkeypatch.setattr(subscriptions, 'internal_business', lambda tenant: False)
    prepared = []
    for verified, digit in [(False, '1'), (True, '2')]:
        fake_answer(monkeypatch, configured, verified=verified)
        action = gather(phone(client, app, CallSid='CA' + digit * 32)).get('action')
        result = phone(client, app, action, CallSid='CA' + digit * 32, SpeechResult='Please explain your options.')
        assert ElementTree.fromstring(result.data).find('Redirect') is not None
        with monkeypatch.context() as patch:
            patch.setenv('V7_DRACO_TENANT', 'EXAMPLE')
            patch.setattr(phone_draco, 'prepare', lambda *args: prepared.append(args))
            with app.app_context():
                assert channel_worker.process_one(configured, 'EXAMPLE', lane='phone')
        assert len(prepared) == int(verified)
    assert '100 pounds' in prepared[0][1] and prepared[0][3] == 'EXAMPLE'


def test_won_requires_confirmed_callback_and_owner_stage(client, app, configured):
    configured.storage.write_json('EXAMPLE', 'sales_actions.json', {
        'consultation': {'enabled': False, 'slots': []}, 'quote': {'enabled': False}, 'callback': {'enabled': True}})
    action = gather(phone(client, app)).get('action')
    confirm = phone(client, app, action, SpeechResult='Please call me back', Confidence='0.95')
    assert phone_quality.report('EXAMPLE')['callbacks'] == 0
    for _ in range(2):
        phone(client, app, gather(confirm).get('action'), SpeechResult='yes', Confidence='0.95')
    result = phone_quality.report('EXAMPLE')
    assert result['callbacks'] == 1 and result['won'] == 0
    job = business_operations.listing('EXAMPLE')[0]
    analytics_db.update_lead_status(tenant='EXAMPLE', lead_id='phone:callback:'+job['id'], status='Won')
    assert phone_quality.report('EXAMPLE')['won'] == 1


def test_owner_provider_sample_checks_binding_and_never_enables_insights(client, app, configured, monkeypatch):
    action = gather(phone(client, app)).get('action')
    phone(client, app, action, SpeechResult='1 plus 1')
    with business_operations.connection('EXAMPLE', write=True) as db:
        db.execute("UPDATE business_operations SET created=created-240 WHERE tenant='EXAMPLE'")
    owner(client)
    requested = []
    call = SimpleNamespace(account_sid=ACCOUNT, sid=CALL, price='-0.01', price_unit='USD',
                           to='+447700900001', direction='inbound', status='completed')

    def fetch(sid):
        requested.append(sid)
        return SimpleNamespace(fetch=lambda: call)

    summary = SimpleNamespace(account_sid=ACCOUNT, call_sid=CALL, properties={'disconnected_by': 'caller'})
    service = SimpleNamespace(calls=fetch)
    monkeypatch.setattr(phone_quality, '_client', lambda *_: service)
    monkeypatch.delenv('V7_PHONE_INSIGHTS', raising=False)
    url = QUALITY.replace('phone_quality', 'phone_provider') + '&sid=untrusted'
    assert client.get(url.replace('EXAMPLE', 'OTHER')).status_code == 403
    assert not requested
    result = client.get(url).json
    assert requested == [CALL] and result['prices'] == [{'currency': 'USD', 'count': 1, 'average': '0.0100'}]
    assert not result['insights'] and not result['disconnected']
    monkeypatch.setenv('V7_PHONE_INSIGHTS', 'true')
    service.insights = SimpleNamespace(v1=SimpleNamespace(calls=lambda sid: SimpleNamespace(
        summary=lambda: SimpleNamespace(fetch=lambda: summary))))
    assert client.get(url).json['disconnected'] == {'caller': 1}
    call.to = '+447700900099'
    assert client.get(url).json['checked'] == 0


@pytest.mark.parametrize('attempt', range(5))
def test_prepared_audio_is_verified_job_scoped_and_shared(draco, attempt):
    text = draco_text('V7 costs £21.05. Call 07700900455.', 'en-GB')
    assert text == 'V Seven costs 21 pounds and 5 pence. Call 0 7 7 0 0 9 0 0 4 5 5.'
    phone_draco.prepare('one', text, 'en-GB', 'EXAMPLE', ())
    clips = phone_draco.playback('one', text, 'en-GB', 'EXAMPLE', ())
    assert clips and len(draco) == 1
    assert phone_draco.playback('one', text, 'en-GB', 'EXAMPLE', ()) == clips
    assert phone_draco.playback('one', text, 'en-GB', 'OTHER', ()) is None
    assert phone_draco.playback('two', text, 'en-GB', 'EXAMPLE', ()) != clips
    assert phone_draco.playback('one', 'Different.', 'en-GB', 'EXAMPLE', ()) != clips
    assert len(draco) == 3


def test_failed_speech_keeps_listening(client, app, configured, draco, monkeypatch):
    def broken(*args):
        raise RuntimeError('temporary store failure')
    monkeypatch.setattr(phone_draco, 'playback', broken)
    action = gather(phone(client, app)).get('action')
    response = phone(client, app, action, SpeechResult='one plus one')
    assert '2.' in response.text and gather(response).get('action') and 'Hangup' not in response.text
    assert phone_quality.report('EXAMPLE')['fallbacks'] == 2
