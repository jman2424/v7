"""Draco recovers from brief provider faults, and repeat questions skip speech generation."""
import json
import threading
from xml.etree import ElementTree

import pytest
import requests

from connectors import phone_draco
from service import business_channels, channel_activity, channel_worker, tenant_access
from service.ai_disclosure import phone_copy
from tests.test_business_channel_providers import phone
from tests.test_phone_draco import _Provider, configured as _configured, draco as _draco

configured, draco = _configured, _draco


class _Refused(_Provider):
    headers = {"Content-Type": "application/json"}

    def __init__(self, status, code):
        self.status_code, self.code = status, code

    def iter_content(self, chunk_size):
        yield json.dumps({"errors": [{"code": self.code, "message": "private provider text"}]}).encode()


def _first_fails(monkeypatch, fault):
    calls = []

    def post(_url, **kwargs):
        calls.append(kwargs["json"]["text"])
        if len(calls) == 1:
            if isinstance(fault, Exception):
                raise fault
            return fault
        return _Provider()

    monkeypatch.setattr(phone_draco.requests, "post", post)
    return calls


@pytest.mark.parametrize("fault", [requests.ConnectionError(), _Refused(429, 3040), _Refused(503, 0)])
def test_one_brief_fault_keeps_the_draco_voice(draco, monkeypatch, fault):
    calls = _first_fails(monkeypatch, fault)
    assert phone_draco.speak("We open at nine.", "en-GB", "EXAMPLE")
    assert len(calls) == 2 and phone_draco._paused_until == 0


@pytest.mark.parametrize("fault", [requests.Timeout(), _Refused(429, 3036), _Refused(429, 0), _Refused(401, 10000)])
def test_timeouts_and_real_refusals_are_not_repeated(draco, monkeypatch, fault):
    calls = _first_fails(monkeypatch, fault)
    assert phone_draco.speak("We open at nine.", "en-GB", "EXAMPLE") is None
    assert len(calls) == 1
    assert bool(phone_draco._paused_until) is not isinstance(fault, requests.Timeout)


def test_retry_after_a_dropped_connection_respects_the_daily_limit(draco, monkeypatch):
    calls = _first_fails(monkeypatch, requests.ConnectionError())
    monkeypatch.setenv("V7_DRACO_DAILY_CHARS", str(len("We open at nine.")))
    assert phone_draco.speak("We open at nine.", "en-GB", "EXAMPLE") is None
    assert len(calls) == 1


def test_a_busy_moment_waits_for_a_turn_instead_of_switching_voice(draco, monkeypatch):
    monkeypatch.setattr(phone_draco, "_SLOTS", threading.BoundedSemaphore(1))
    phone_draco._SLOTS.acquire()
    timer = threading.Timer(0.2, phone_draco._SLOTS.release)
    timer.start()
    assert phone_draco.speak("We open at nine.", "en-GB", "EXAMPLE")
    timer.join()


def test_reusable_speech_survives_a_release_but_caller_clips_do_not(draco, monkeypatch, tmp_path):
    monkeypatch.setenv("V7_DATA_DIR", str(tmp_path / "disk"))
    before, after = tmp_path / "before", tmp_path / "after"
    before.mkdir()
    after.mkdir()
    monkeypatch.setattr(phone_draco.tempfile, "gettempdir", lambda: str(before))
    clip = phone_draco.speak("Thank you.", "en-GB", "EXAMPLE", {"Thank you."})[0]
    phone_draco.speak("Your order for Sam is ready.", "en-GB", "EXAMPLE")
    monkeypatch.setattr(phone_draco.tempfile, "gettempdir", lambda: str(after))
    made = len(draco)
    assert phone_draco.speak("Thank you.", "en-GB", "EXAMPLE", {"Thank you."}) and len(draco) == made
    assert phone_draco.read_clip(clip) is None
    assert phone_draco.speak("Your order for Sam is ready.", "en-GB", "EXAMPLE") and len(draco) == made + 1


def test_an_unusable_data_disk_never_silences_draco(draco, monkeypatch, tmp_path):
    blocked = tmp_path / "file"
    blocked.write_text("x")
    monkeypatch.setenv("V7_DATA_DIR", str(blocked))
    assert phone_draco.speak("Thank you.", "en-GB", "EXAMPLE", {"Thank you."})


def test_oldest_reusable_speech_makes_room(draco, monkeypatch):
    monkeypatch.setattr(phone_draco, "_MAX_PHRASES", 2)
    for text in ("One.", "Two.", "Three."):
        assert phone_draco.speak(text, "en-GB", "EXAMPLE", {text})
    assert set(phone_draco._saved_phrases(["One.", "Two.", "Three."])) == {"Two.", "Three."}


def _ask(client, app, question):
    action = ElementTree.fromstring(phone(client, app).data).find("Gather").get("action")
    reply = ElementTree.fromstring(phone(client, app, action, SpeechResult=question).data)
    assert reply.find("Gather/Play") is not None and reply.find(".//Say") is None


@pytest.mark.parametrize(("question", "kept"), [("How much per month?", True), ("Three plus four", False)])
def test_only_published_answers_are_spoken_again_without_the_provider(
        client, app, configured, draco, monkeypatch, question, kept):
    from service import session_store, subscriptions
    monkeypatch.setattr(subscriptions, "internal_business", lambda _tenant: True)
    _ask(client, app, question)
    made = len(draco)
    with session_store.connection() as db:  # The same question arrives on a later call.
        db.execute("DELETE FROM business_operations")
    with phone_draco.closing(phone_draco._db()) as db, db:
        db.execute("DELETE FROM prepared")
    _ask(client, app, question)
    assert (len(draco) == made) is kept


def test_opening_is_ready_before_the_first_call(client, app, configured, draco):
    with app.app_context():
        channel_worker._warm_phone_voice(configured)
    made = len(draco)
    assert {phone_copy("en-GB", "automatic"), phone_copy("en-GB", "checking")} <= {row["text"] for row in draco}
    assert ElementTree.fromstring(phone(client, app).data).find("Play") is not None
    with app.app_context():
        channel_worker._warm_phone_voice(configured)
    assert len(draco) == made


def test_one_access_check_reads_activation_once_and_the_next_reads_again(app, configured, monkeypatch):
    reads = []
    real = tenant_access._compute_activation
    monkeypatch.setattr(tenant_access, "_compute_activation", lambda tenant: reads.append(tenant) or real(tenant))
    with app.app_context():
        assert business_channels.active(configured.storage, "EXAMPLE", "phone")
        assert reads == ["EXAMPLE"]
        monkeypatch.setattr(tenant_access, "_compute_activation", lambda tenant: {"active": False, "status": "x"})
        assert not business_channels.active(configured.storage, "EXAMPLE", "phone")


def test_background_activity_is_saved_and_failures_release_their_place(app, monkeypatch):
    monkeypatch.setenv("V7_ASYNC_TELEMETRY", "true")
    monkeypatch.setattr(channel_activity, "_WAITING", threading.BoundedSemaphore(1))
    with app.app_context():
        channel_activity.record_call("EXAMPLE", "CA" + "c" * 32, "started")
        channel_activity._WRITER.submit(int).result(5)
        with channel_activity.connection("EXAMPLE") as db:
            assert db.execute("SELECT 1 FROM channel_activity WHERE stage='call.started'").fetchone()

        def broken(*_args):
            raise RuntimeError
        monkeypatch.setattr(channel_activity, "_write", broken)
        channel_activity.record_call("EXAMPLE", "CA" + "d" * 32, "started")
        channel_activity._WRITER.submit(int).result(5)
        assert channel_activity._WAITING.acquire(blocking=False)


