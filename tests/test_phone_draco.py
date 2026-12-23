"""Draco is scoped to the opted-in UK tenant and preserves Twilio fallback."""
from xml.etree import ElementTree

import pytest
import requests

from connectors import phone_draco
from tests.test_business_channel_providers import phone
from tests.test_phone_general_question import configured as _configured

configured = _configured
_AUDIO = b"ID3" + b"x" * 250


class _Provider:
    status_code = 200
    headers = {"Content-Type": "audio/mpeg"}

    def __enter__(self):
        return self

    def __exit__(self, *_error):
        return False

    def iter_content(self, chunk_size):
        assert chunk_size == 8192
        yield _AUDIO


@pytest.fixture
def draco(monkeypatch, tmp_path):
    monkeypatch.setattr(phone_draco.tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setenv("V7_DRACO_TENANT", "EXAMPLE")
    monkeypatch.setenv("V7_DRACO_CF_ACCOUNT", "a" * 32)
    monkeypatch.setenv("V7_DRACO_CF_TOKEN", "dummy-token")
    sent = []

    def post(url, **kwargs):
        sent.append(kwargs["json"])
        assert url.endswith("/ai/run/@cf/deepgram/aura-2-en")
        assert kwargs["allow_redirects"] is False
        return _Provider()

    monkeypatch.setattr(phone_draco.requests, "post", post)
    return sent


def test_signed_call_plays_draco_and_keeps_disclosure(client, app, configured, draco):
    response = phone(client, app)
    xml = ElementTree.fromstring(response.data)
    assert xml.find("Say") is not None  # Required identification still precedes Gather.
    assert xml.find("Gather/Say") is None
    play = xml.findtext("Gather/Play")
    assert play and "/channels/phone/audio?clip=" in play
    assert len(draco) == 1 and draco[0]["speaker"] == "draco"
    assert draco[0]["text"] not in play
    audio = client.get("/channels/phone/audio?clip=" + play.split("clip=")[1])
    assert audio.status_code == 200 and audio.data == _AUDIO
    assert audio.mimetype == "audio/mpeg" and "no-store" in audio.headers["Cache-Control"]


def test_provider_timeout_falls_back_to_existing_voice(client, app, configured, draco, monkeypatch):
    def timeout(*args, **kwargs):
        raise requests.Timeout

    monkeypatch.setattr(phone_draco.requests, "post", timeout)
    response = phone(client, app)
    xml = ElementTree.fromstring(response.data)
    assert xml.find("Gather/Play") is None
    assert xml.find("Gather/Say") is not None


def test_tenant_language_and_quota_gates(draco, monkeypatch):
    assert phone_draco.speak("Hello", "en-GB", "OTHER") is None
    assert phone_draco.speak("Bonjour", "fr-FR", "EXAMPLE") is None
    assert not draco
    monkeypatch.setattr(phone_draco, "_DAILY_CHAR_LIMIT", 4)
    assert phone_draco.speak("Hello", "en-GB", "EXAMPLE") is None
    assert not draco


def test_media_rejects_unknown_duplicate_and_expired(client, draco, monkeypatch):
    assert client.get("/channels/phone/audio").status_code == 404
    assert client.get("/channels/phone/audio?clip=x&clip=y").status_code == 400
    now = phone_draco.time.time()
    clip = phone_draco.speak("Hello", "en-GB", "EXAMPLE")
    assert clip and phone_draco.read_clip(clip) == _AUDIO
    monkeypatch.setattr(phone_draco.time, "time", lambda: now + 100)
    assert client.get("/channels/phone/audio?clip=" + clip).status_code == 404
