"""Each business picks its own phone voice: Draco or the ordinary Twilio voices."""
from xml.etree import ElementTree as ET

import pytest

from connectors import phone_draco
from service import business_channels as channels, channel_worker, privacy_settings
from tests.test_business_channel_providers import configured as _configured, phone
from tests.test_phone_draco import draco as _draco
from tests.test_phone_speed_and_voice import save_phone

configured, draco = _configured, _draco


@pytest.fixture(autouse=True)
def fresh_choices(monkeypatch):
    monkeypatch.setattr(phone_draco, '_choices', {})


def heard(client, app):
    root = ET.fromstring(phone(client, app).data)
    return 'draco' if root.find('.//Play') is not None else root.find('.//Say').get('voice')


def test_an_owner_can_turn_draco_on_and_off(client, app, configured, draco, monkeypatch):
    monkeypatch.delenv('V7_DRACO_TENANT')
    assert heard(client, app) == 'Polly.Amy-Neural'
    save_phone(configured, draco=True)
    assert heard(client, app) == 'draco'
    save_phone(configured, draco=False, voice='natural')
    assert heard(client, app) == 'Polly.Amy-Generative'


def test_the_original_draco_business_keeps_it_until_the_owner_picks(client, app, configured, draco):
    assert channels.settings(configured.storage, 'EXAMPLE')['phone']['draco'] is None
    ready = channels.readiness(configured, 'EXAMPLE')
    assert ready['channels']['phone']['draco_default'] is True and ready['settings']['phone']['draco'] is None
    assert heard(client, app) == 'draco'
    save_phone(configured, draco=False)
    assert heard(client, app) == 'Polly.Amy-Neural'


@pytest.mark.parametrize('choice,voice', channels.LOW_COST_VOICES.items())
def test_low_cost_voices_speak_uk_english(client, app, configured, choice, voice):
    save_phone(configured, draco=False, voice=choice)
    root = ET.fromstring(phone(client, app).data)
    assert {say.get('voice') for say in root.iter('Say')} == {voice}
    assert 'Generative' not in voice and 'Chirp' not in voice
    # Only the Polly voices are sped up; Google voices keep their own pace.
    assert (root.find('.//prosody') is not None) == voice.startswith('Polly.')


@pytest.mark.parametrize('language,voice', [('en-US', 'Polly.Joanna-Neural'), ('fr-FR', 'Polly.Lea-Neural')])
def test_a_uk_voice_falls_back_to_the_standard_voice_in_other_languages(client, app, configured, language, voice):
    save_phone(configured, voice='brian', language=language)
    assert {say.get('voice') for say in ET.fromstring(phone(client, app).data).iter('Say')} == {voice}


def test_another_business_and_other_languages_are_unaffected(configured, draco):
    phone_draco.choose('EXAMPLE', True)
    assert phone_draco.enabled('EXAMPLE', 'en-GB') and not phone_draco.enabled('EXAMPLE', 'fr-FR')
    assert not phone_draco.enabled('OTHER', 'en-GB') and phone_draco.speak('Hi.', 'en-GB', 'OTHER') is None


def test_draco_is_offered_and_disclosed_only_when_it_can_be_used(configured, draco, monkeypatch):
    def cloudflare():
        return any('Cloudflare' in row['name'] for row in privacy_settings.processors(configured, 'EXAMPLE'))

    monkeypatch.delenv('V7_DRACO_TENANT')
    assert channels.readiness(configured, 'EXAMPLE')['channels']['phone']['draco_available'] is True
    assert not cloudflare()
    save_phone(configured, draco=True)
    assert cloudflare()
    monkeypatch.delenv('V7_DRACO_CF_TOKEN')
    assert channels.readiness(configured, 'EXAMPLE')['channels']['phone']['draco_available'] is False
    assert not cloudflare()


def test_opening_speech_is_prepared_only_for_businesses_using_draco(configured, draco, monkeypatch):
    monkeypatch.delenv('V7_DRACO_TENANT')
    monkeypatch.setattr(channels, 'active', lambda *args, **kwargs: True)
    warmed = []
    monkeypatch.setattr(phone_draco, 'warm', lambda texts, language, tenant: warmed.append(tenant))
    channel_worker._warm_phone_voice(configured)
    save_phone(configured, draco=True)
    channel_worker._warm_phone_voice(configured)
    assert warmed == ['EXAMPLE']


@pytest.mark.parametrize('value', ['yes', 1, []])
def test_an_invalid_choice_is_rejected(value):
    with pytest.raises(ValueError, match='invalid_channel_settings'):
        channels.validate({'phone': {'draco': value}})


def test_saving_the_settings_page_keeps_or_changes_the_voice(client, configured, draco, monkeypatch):
    from tests.test_business_channel_security import owner
    monkeypatch.delenv('V7_DRACO_TENANT')
    owner(client)
    path = '/admin/api/business-channels?tenant=EXAMPLE'
    settings = client.get(path).json['settings']
    assert settings['phone']['draco'] is None
    unchanged = client.put(path, json={'settings': {'phone': {**settings['phone'], 'turn_limit': 9}}})
    assert unchanged.json['settings']['phone']['draco'] is None  # Saving something else is not a voice choice.
    settings['phone']['draco'] = True
    saved = client.put(path, json={'settings': {'phone': settings['phone']}})
    assert saved.status_code == 200 and saved.json['settings']['phone']['draco'] is True
    # A page opened before this setting existed must not switch the voice back.
    del settings['phone']['draco']
    assert client.put(path, json={'settings': {'phone': settings['phone']}}).json['settings']['phone']['draco'] is True
