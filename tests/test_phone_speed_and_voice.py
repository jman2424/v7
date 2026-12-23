"""Caller-facing speed and voice: natural speech, end-of-turn timing and held callbacks."""
from threading import BoundedSemaphore, Event, Thread
import time
from types import SimpleNamespace
from xml.etree import ElementTree as ET

import pytest

from connectors import whatsapp
from routes import business_channel_routes as routes
from service import business_channels as channels, channel_worker, subscriptions
from tests.test_business_channel_providers import configured as _configured, fake_answer, phone

configured = _configured


def save_phone(container, **changes):
    saved = channels.settings(container.storage, 'EXAMPLE')
    saved['phone'].update(changes)
    container.storage.write_json('EXAMPLE', channels.FILENAME, channels.validate(saved))


def gather(response):
    assert response.status_code == 200
    return ET.fromstring(response.data).find('Gather')


@pytest.mark.parametrize('language,voice', [
    ('en-GB', 'Polly.Amy-Generative'), ('en-US', 'Polly.Joanna-Generative'), ('fr-FR', 'Polly.Lea-Generative'),
    ('es-ES', 'Polly.Lucia-Generative'), ('de-DE', 'Polly.Vicki-Generative')])
def test_natural_voice_is_the_default_and_is_never_sped_up(client, app, configured, language, voice):
    assert channels.DEFAULTS['phone']['voice'] == 'natural'
    save_phone(configured, voice='natural', language=language)
    root = ET.fromstring(phone(client, app).data)
    spoken = list(root.iter('Say'))
    assert spoken and {say.get('voice') for say in spoken} == {voice}
    assert root.find('.//prosody') is None
    assert 'V7' not in ''.join(root.itertext())


def test_standard_voice_remains_available_and_unknown_voices_are_rejected(client, app, configured):
    save_phone(configured, voice='standard')
    assert ET.fromstring(phone(client, app).data).find('Say').get('voice') == 'Polly.Amy-Neural'
    for value in ('robot', None, ['natural']):
        with pytest.raises(ValueError, match='invalid_channel_settings'):
            channels.validate({'phone': {'voice': value}})


def test_listening_timing_is_supported_by_twilio_and_fits_the_question(client, app, configured):
    opening = gather(phone(client, app))
    assert opening.get('speechTimeout') == '1'  # A question is answered after one second of quiet.
    message = gather(phone(client, app, opening.get('action'), Digits='0'))
    assert message.get('speechTimeout') == '3'  # A caller leaving contact details may pause.
    save_phone(configured, language='de-DE')
    german = gather(phone(client, app))
    assert german.get('speechModel') == 'default' and german.get('enhanced') is None
    assert german.get('speechTimeout') == '1'


def test_slow_answer_is_spoken_as_soon_as_it_is_ready(client, app, configured, monkeypatch):
    """The follow-up callback holds and returns on completion instead of sleeping in 1-2 second steps."""
    monkeypatch.setenv('V7_PHONE_INLINE_WAIT_MS', '40')
    monkeypatch.setattr(subscriptions, 'internal_business', lambda tenant: False)
    fake_answer(monkeypatch, configured, verified=True)
    waiting = ET.fromstring(phone(client, app, gather(phone(client, app)).get('action'),
                                  SpeechResult='When do you open?', Confidence='0.95').data)
    assert waiting.find('Pause') is None
    original = channel_worker.wake
    done = Event()

    def wake():
        original()
        if not done.is_set():
            done.set()
            Thread(target=lambda: (time.sleep(0.2), channel_worker.process_one(configured, 'EXAMPLE'))).start()

    monkeypatch.setattr(channel_worker, 'wake', wake)
    started = time.perf_counter()
    answer = phone(client, app, waiting.findtext('Redirect'))
    elapsed = time.perf_counter() - started
    assert 'starting price' in answer.text and ET.fromstring(answer.data).find('Redirect') is None
    assert elapsed < 2
    assert not channel_worker._job_waiters


def test_held_calls_cannot_use_every_web_thread(client, app, configured, monkeypatch):
    monkeypatch.setenv('V7_PHONE_INLINE_WAIT_MS', '1500')
    monkeypatch.setattr(subscriptions, 'internal_business', lambda tenant: False)
    slots = BoundedSemaphore(1)
    slots.acquire()
    monkeypatch.setattr(routes, '_WAIT_SLOTS', slots)
    action = gather(phone(client, app)).get('action')
    started = time.perf_counter()
    response = ET.fromstring(phone(client, app, action, SpeechResult='When do you open?', Confidence='0.95').data)
    assert time.perf_counter() - started < 1.4
    assert response.find('Pause') is not None and response.find('Redirect') is not None


def test_mode_changed_while_waiting_is_never_answered_automatically(client, app, configured, monkeypatch):
    monkeypatch.setenv('V7_PHONE_INLINE_WAIT_MS', '5')
    monkeypatch.setattr(subscriptions, 'internal_business', lambda tenant: False)
    fake_answer(monkeypatch, configured, verified=True)
    waiting = ET.fromstring(phone(client, app, gather(phone(client, app)).get('action'),
                                  SpeechResult='When do you open?', Confidence='0.95').data)

    def finish_then_change_mode():
        channel_worker.process_one(configured, 'EXAMPLE')
        save_phone(configured, mode='review')

    monkeypatch.setattr(channel_worker, 'wake', finish_then_change_mode)
    answer = phone(client, app, waiting.findtext('Redirect'))
    assert answer.status_code == 200 and 'starting price' not in answer.text


def test_two_calls_are_answered_at_the_same_time_and_backlogs_do_not_idle(app, monkeypatch):
    monkeypatch.setenv('V7_CHANNEL_WORKER', 'true')
    monkeypatch.setattr(app, 'testing', False)
    monkeypatch.setattr(channel_worker, '_threads', {})
    monkeypatch.setattr(channel_worker, '_stop', Event())
    monkeypatch.setattr(channel_worker, '_wake_events', {lane: Event() for lane in ('phone', 'background')})
    monkeypatch.setattr(channel_worker, '_retention_thread', None)
    monkeypatch.setattr(channel_worker, 'run_retention', lambda container: 0)
    both, active, passes = Event(), set(), []

    def pending(container, *, lane):
        if lane == 'background':
            passes.append(time.monotonic())
            return 1 if len(passes) < 4 else 0
        active.add(__import__('threading').get_ident())
        if len(active) >= 2:
            both.set()
        both.wait(2)
        return 0

    monkeypatch.setattr(channel_worker, 'run_pending', pending)
    channel_worker.start(app)
    threads = list(channel_worker._threads.values())
    try:
        assert both.wait(2)
        limit = time.monotonic() + 2
        while len(passes) < 4 and time.monotonic() < limit:
            time.sleep(0.01)
        assert len(passes) >= 4 and passes[3] - passes[0] < 1
    finally:
        channel_worker._shutdown()
        for thread in threads:
            thread.join(5)
    assert not any(thread.is_alive() for thread in threads)


def _event(**changes):
    return {'source': 'cloud', 'from': '447700900123', 'raw': {'id': 'wamid.in-1'},
            'metadata': {'phone_number_id': '12345'}, **changes}


def _settings(**changes):
    return SimpleNamespace(**{'WHATSAPP_TOKEN': 'synthetic', 'WHATSAPP_PHONE_ID': '12345', 'WHATSAPP_API_URL': '', **changes})


def test_whatsapp_shows_typing_without_delaying_or_breaking_the_reply(monkeypatch):
    sent, posted, release = [], Event(), Event()

    def post(url, **kwargs):
        sent.append((url, kwargs['json']))
        posted.set()
        release.wait(2)
        raise whatsapp.requests.ConnectionError('synthetic')

    monkeypatch.setattr(whatsapp.requests, 'post', post)
    slots = BoundedSemaphore(1)
    monkeypatch.setattr(whatsapp, '_typing_slots', slots)
    started = time.perf_counter()
    whatsapp.show_typing(_event(), settings=_settings())
    whatsapp.show_typing(_event(), settings=_settings())  # No free slot: skipped, never queued.
    assert time.perf_counter() - started < 0.5
    assert posted.wait(2)
    release.set()
    assert slots.acquire(timeout=2)
    assert sent == [('https://graph.facebook.com/v21.0/12345/messages',
                     {'messaging_product': 'whatsapp', 'status': 'read', 'message_id': 'wamid.in-1',
                      'typing_indicator': {'type': 'text'}})]


@pytest.mark.parametrize('event,settings', [
    (_event(source='twilio'), _settings()), (_event(raw={}), _settings()), (_event(), _settings(WHATSAPP_TOKEN='')),
    (_event(metadata={'phone_number_id': '../x'}), _settings()),
    (_event(), _settings(WHATSAPP_API_URL='http://graph.facebook.com/v21.0'))])
def test_typing_never_sends_a_token_to_an_invalid_target(monkeypatch, event, settings):
    monkeypatch.setattr(whatsapp, 'Thread', lambda **kwargs: pytest.fail('must not send'))
    whatsapp.show_typing(event, settings=settings)


@pytest.mark.parametrize(('spoken', 'expected'), [
    ('No thanks, goodbye!', True),
    ("Okay, that's all. Thank you.", True),
    ('  bye\t bye  ', True),
    ('Thank you, what are your prices?', False),
    ('Can I say goodbye to delivery fees?', False),
])
def test_spoken_goodbye_phrases(spoken, expected):
    from routes.business_channel_routes import _is_spoken_goodbye

    assert _is_spoken_goodbye(spoken) is expected


@pytest.mark.parametrize('hostile', ['bye' + '\t' * 50_000 + 'x', 'thank you ' * 5_000 + 'x', 'all good ' * 5_000 + 'x'],
                         ids=['tabs', 'thanks', 'all-good'])
def test_spoken_goodbye_stays_fast_on_hostile_input(hostile):
    from routes.business_channel_routes import _is_spoken_goodbye

    started = time.perf_counter()
    assert _is_spoken_goodbye(hostile) is False
    assert time.perf_counter() - started < 1
