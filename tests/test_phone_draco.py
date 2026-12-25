"""Draco is scoped to the opted-in UK tenant and preserves Twilio fallback."""
from xml.etree import ElementTree

import pytest
import requests

from connectors import phone_draco
from service import business_operations, channel_worker
from service.ai_disclosure import phone_copy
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
    monkeypatch.delenv("V7_DRACO_DAILY_CHARS", raising=False)
    monkeypatch.setattr(phone_draco, "_paused_until", 0.0)
    monkeypatch.setattr(phone_draco, "_failures", 0)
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
    assert [node.tag for node in xml] == ["Play", "Gather"]
    assert xml.find(".//Say") is None
    assert {item["text"] for item in draco} == {phone_copy("en-GB", "automatic"), phone_copy("en-GB", "question")}
    plays = [node.text for node in xml.findall(".//Play")]
    play = plays[0]
    assert play and "/channels/phone/audio?clip=" in play
    assert len(draco) == len(plays) == 2 and all(item["speaker"] == "draco" for item in draco)
    assert all(item["text"] not in play for item in draco)
    audio = client.get("/channels/phone/audio?clip=" + play.split("clip=")[1])
    assert audio.status_code == 200 and audio.data == _AUDIO
    assert audio.mimetype == "audio/mpeg" and "no-store" in audio.headers["Cache-Control"]


def test_provider_timeout_falls_back_to_existing_voice(client, app, configured, draco, monkeypatch):
    def timeout(*args, **kwargs):
        raise requests.Timeout

    monkeypatch.setattr(phone_draco.requests, "post", timeout)
    response = phone(client, app)
    xml = ElementTree.fromstring(response.data)
    assert xml.find(".//Play") is None
    assert xml.findtext("Say/prosody") == phone_copy("en-GB", "automatic")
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
    clip = phone_draco.speak("Hello", "en-GB", "EXAMPLE")[0]
    assert clip and phone_draco.read_clip(clip) == _AUDIO
    monkeypatch.setattr(phone_draco.time, "time", lambda: now + 100)
    assert client.get("/channels/phone/audio?clip=" + clip).status_code == 404


def test_standard_greeting_is_reused_without_a_provider_call(client, app, configured, draco):
    first = ElementTree.fromstring(phone(client, app).data)
    made = len(draco)
    second = ElementTree.fromstring(phone(client, app).data)
    assert made and len(draco) == made
    assert len(second.findall("Gather/Play")) == len(first.findall("Gather/Play"))
    assert second.findtext("Gather/Play") != first.findtext("Gather/Play")


def test_replies_are_never_kept_for_reuse(draco):
    standard = frozenset({"Anything else?"})
    reply = "Your order for Sam is ready. Anything else?"
    assert len(phone_draco.speak(reply, "en-GB", "EXAMPLE", standard)) == 2
    with phone_draco.closing(phone_draco._db()) as db:
        assert db.execute("SELECT id FROM phrases").fetchall() == [(phone_draco._phrase_id("Anything else?"),)]


def test_long_reply_parts_are_made_together_in_order(draco, monkeypatch):
    gate = phone_draco.threading.Barrier(2, timeout=2)

    def synthesise(text, *_args):
        gate.wait()  # Only passes when both parts run at the same time.
        return b"ID3" + text.encode().ljust(100)

    monkeypatch.setattr(phone_draco, "_synthesise", synthesise)
    reply = " ".join(f"Sentence number {n} says something useful about the £{n}.50 delivery options today."
                     for n in range(1, 7))
    clips = phone_draco.speak(reply, "en-GB", "EXAMPLE")
    spoken = b" ".join(phone_draco.read_clip(clip)[3:].strip() for clip in clips).decode()
    assert len(clips) == 2 and spoken == reply


def test_one_failed_part_uses_a_single_voice_for_the_whole_reply(draco, monkeypatch):
    def synthesise(text, *_args):
        if "second" in text:
            raise phone_draco._Rejected("provider_timeout")
        return _AUDIO

    monkeypatch.setattr(phone_draco, "_synthesise", synthesise)
    reply = "The first part is " + "long " * 20 + "here. The second part fails."
    assert phone_draco.speak(reply, "en-GB", "EXAMPLE") is None


def test_repeated_failures_stop_adding_delay_but_saved_phrases_still_play(draco, monkeypatch):
    standard = frozenset({"Anything else?"})
    assert phone_draco.speak("Anything else?", "en-GB", "EXAMPLE", standard)
    calls = []

    def failing(text, *_args):
        calls.append(text)
        raise phone_draco._Rejected("provider_timeout")

    monkeypatch.setattr(phone_draco, "_synthesise", failing)
    for _ in range(4):
        assert phone_draco.speak("We open at nine.", "en-GB", "EXAMPLE", standard) is None
    assert len(calls) == 2
    assert phone_draco.speak("Anything else?", "en-GB", "EXAMPLE", standard)


def test_slow_provider_is_abandoned_at_the_deadline(draco, monkeypatch):
    release = phone_draco.threading.Event()
    monkeypatch.setattr(phone_draco, "_TOTAL_SECONDS", 0.1)
    monkeypatch.setattr(phone_draco, "_synthesise", lambda *_args: release.wait(3) and _AUDIO)
    started = phone_draco.time.monotonic()
    assert phone_draco.speak("We open at nine.", "en-GB", "EXAMPLE") is None
    release.set()
    assert phone_draco.time.monotonic() - started < 1


@pytest.mark.parametrize(("value", "expected"), [("", 3000), ("9000", 9000), ("-1", 3000), ("lots", 3000)])
def test_daily_character_limit_is_configurable(monkeypatch, value, expected):
    monkeypatch.setenv("V7_DRACO_DAILY_CHARS", value)
    assert phone_draco._daily_limit() == expected


def test_signed_call_keeps_draco_when_provider_only_accepts_two_requests(
    client, app, configured, draco, monkeypatch
):
    from routes import business_channel_routes

    reply = " ".join(f"Sentence number {n} says something useful about the £{n}.50 delivery options today."
                     for n in range(1, 7))
    original_copy = business_channel_routes.phone_copy
    monkeypatch.setattr(
        business_channel_routes, "phone_copy",
        lambda language, key, **kwargs: reply if key == "question" else original_copy(language, key, **kwargs),
    )
    provider_calls = []
    lock = phone_draco.threading.Lock()
    gate = phone_draco.threading.Barrier(2, timeout=2)

    def bounded_provider(part, *_args):
        with lock:
            provider_calls.append(part)
            if len(provider_calls) > 2:
                raise phone_draco._Rejected("provider_timeout")
        gate.wait()
        return b"ID3" + part.encode()

    monkeypatch.setattr(phone_draco, "_synthesise", bounded_provider)
    response = phone(client, app)
    assert response.status_code == 200
    xml = ElementTree.fromstring(response.data)
    assert xml.find("Gather/Say") is None
    assert [node.tag for node in xml] == ["Play", "Gather"]
    plays = [node.text for node in xml.findall(".//Play")]
    assert len(plays) == len(provider_calls) == 2
    heard = []
    for play in plays:
        assert play
        clip = client.get("/channels/phone/audio?clip=" + play.split("clip=")[1])
        assert clip.status_code == 200
        heard.append(clip.data[3:].decode())
    assert heard == [phone_copy("en-GB", "automatic"), reply]


def test_signed_delayed_speech_resumes_same_job_without_switching_voice(client, app, configured, draco, monkeypatch):
    """Reproduce the observed 2.5 second timeout and then take another question."""
    from routes import business_channel_routes as routes
    from service import phone_quality

    original = phone_draco._synthesise
    syntheses = []
    release = phone_draco.threading.Event()
    started = phone_draco.threading.Event()

    def simulate(text, account, token, deadline):
        if text == "3.":
            syntheses.append(text)
            started.set()
            assert deadline - phone_draco.time.monotonic() > 3
            assert release.wait(6)
        return original(text, account, token, deadline)

    monkeypatch.setattr(phone_draco, "_synthesise", simulate)
    monkeypatch.setattr(routes, "_AUDIO_WAIT_SECONDS", 0.2)
    action = ElementTree.fromstring(phone(client, app).data).find("Gather").get("action")
    try:
        first = ElementTree.fromstring(phone(client, app, action, SpeechResult="1 plus 2").data)
        assert started.is_set()
        assert [node.tag for node in first] == ["Play", "Redirect"]
        assert any(item["text"] == phone_copy("en-GB", "checking") for item in draco)
        assert phone_quality.report("EXAMPLE")["answers"] == 0
        second = ElementTree.fromstring(phone(client, app, first.findtext("Redirect")).data)
        assert [node.tag for node in second] == ["Redirect"]
        assert phone_quality.report("EXAMPLE")["fallbacks"] == 0
    finally:
        release.set()
    monkeypatch.setattr(routes, "_AUDIO_WAIT_SECONDS", 3)
    spoken = ElementTree.fromstring(phone(client, app, second.findtext("Redirect")).data)
    assert spoken.find("Gather/Play") is not None and spoken.find(".//Say") is None
    assert syntheses == ["3."] and len(business_operations.listing("EXAMPLE")) == 1
    next_turn = phone(client, app, spoken.find("Gather").get("action"), SpeechResult="2 plus 4")
    followup = ElementTree.fromstring(next_turn.data)
    assert followup.find("Gather/Play") is not None and followup.find(".//Say") is None
    goodbye = ElementTree.fromstring(phone(client, app, followup.find("Gather").get("action"), Digits="9").data)
    assert [node.tag for node in goodbye] == ["Play", "Hangup"]
    assert any(item["text"] == phone_copy("en-GB", "goodbye") for item in draco)
    report = phone_quality.report("EXAMPLE")
    assert report["answers"] == 2 and report["fallbacks"] == 0


def test_worker_draco_waits_past_old_cutoff(client, app, configured, draco, monkeypatch):
    from tests.test_business_channel_providers import fake_answer
    from service import subscriptions

    fake_answer(monkeypatch, configured)
    monkeypatch.setattr(subscriptions, "internal_business", lambda tenant: False)
    monkeypatch.setenv("V7_PHONE_INLINE_WAIT_MS", "0")
    original = phone_draco.requests.post
    attempts = []

    def slow(url, **kwargs):
        if "starting price" in kwargs["json"]["text"]:
            attempts.append(kwargs["json"]["text"])
            assert kwargs["timeout"][1] > 2.5
            phone_draco.time.sleep(2.65)
        return original(url, **kwargs)

    monkeypatch.setattr(phone_draco.requests, "post", slow)
    opening = ElementTree.fromstring(phone(client, app).data)
    pending = ElementTree.fromstring(phone(client, app, opening.find("Gather").get("action"),
                                           SpeechResult="Tell me about these options.").data)
    with app.app_context():
        assert channel_worker.process_one(configured, "EXAMPLE", lane="phone")
    reply = ElementTree.fromstring(phone(client, app, pending.findtext("Redirect")).data)
    if reply.find("Redirect") is not None:
        reply = ElementTree.fromstring(phone(client, app, reply.findtext("Redirect")).data)
    assert len(attempts) == 1 and "100 pounds" in attempts[0]
    assert reply.find("Gather/Play") is not None and reply.find(".//Say") is None
    assert phone_draco._failures == 0 and phone_draco._paused_until == 0


def test_partial_opening_failure_still_identifies_the_ai(client, app, configured, draco, monkeypatch):
    def synth(text, *_args):
        if text == phone_copy("en-GB", "question"):
            raise phone_draco._Rejected("provider_timeout")
        return _AUDIO

    monkeypatch.setattr(phone_draco, "_synthesise", synth)
    response = ElementTree.fromstring(phone(client, app).data)
    assert [node.tag for node in response] == ["Say", "Gather"]
    assert response.findtext("Say/prosody") == phone_copy("en-GB", "automatic")
    assert response.findtext("Gather/Say/prosody") == phone_copy("en-GB", "question")
    assert response.find(".//Play") is None


def test_budgeted_long_reply_uses_at_most_two_cold_requests(draco):
    reply = " ".join(["Here is the current published information about opening times."] * 12 + ["Anything else?"])
    assert len(reply) > 650
    clips = phone_draco.speak(reply, "en-GB", "EXAMPLE", {"Anything else?"})
    assert clips and len(clips) == len(draco) == 2
    with phone_draco.closing(phone_draco._db()) as db:
        assert not db.execute("SELECT id FROM phrases").fetchall()


def test_signed_audio_poll_respects_mode_change(client, app, configured, draco, monkeypatch):
    from routes import business_channel_routes as routes
    from tests.test_phone_speed_and_voice import save_phone

    action = ElementTree.fromstring(phone(client, app).data).find("Gather").get("action")
    original = phone_draco.playback
    attempted = []

    def still_preparing(operation, *args, **kwargs):
        if operation:
            attempted.append(operation)
            raise phone_draco.AudioPending
        return original(operation, *args, **kwargs)

    monkeypatch.setattr(routes.phone_draco, "playback", still_preparing)
    waiting = ElementTree.fromstring(phone(client, app, action, SpeechResult="10 plus 6").data)
    poll = waiting.findtext("Redirect")
    assert poll and len(attempted) == 1
    save_phone(configured, mode="review")
    final = phone(client, app, poll)
    assert final.status_code == 200 and len(attempted) == 1
    assert all(item["text"] != "16." for item in draco)
    assert not ElementTree.fromstring(final.data).findtext("Redirect")


def test_transient_failures_recover_and_rate_limits_still_back_off(draco, monkeypatch):
    original = phone_draco._synthesise
    now = phone_draco.time.monotonic()
    monkeypatch.setattr(phone_draco, "time", type("Clock", (), {
        "monotonic": staticmethod(lambda: now), "time": staticmethod(phone_draco.time.time),
    }))

    def timeout(*_args):
        raise phone_draco._Rejected("total_timeout")

    monkeypatch.setattr(phone_draco, "_synthesise", timeout)
    for _ in range(2):
        assert phone_draco.speak("Testing.", "en-GB", "EXAMPLE") is None
    monkeypatch.setattr(phone_draco, "_synthesise", original)
    assert phone_draco.speak("Testing.", "en-GB", "EXAMPLE") is None
    now += 11
    assert phone_draco.speak("Testing.", "en-GB", "EXAMPLE")

    def rate_limited(*_args):
        raise phone_draco._Rejected("provider_http_error", 429)

    monkeypatch.setattr(phone_draco, "_synthesise", rate_limited)
    assert phone_draco.speak("Testing.", "en-GB", "EXAMPLE") is None
    monkeypatch.setattr(phone_draco, "_synthesise", original)
    now += 11
    assert phone_draco.speak("Testing.", "en-GB", "EXAMPLE") is None


def test_speech_breaks_respect_clauses_and_currency():
    sentence = ("With full access to website chat and email you can keep your monthly costs at "
                "199 pounds and 50 pence for the Business plan when you need a trained team "
                "to handle messages and follow up with customers.")
    assert phone_draco._split(sentence, ()) == [sentence]
    clause = sentence.replace(" when you", ", so that you")
    parts = phone_draco._split(clause, ())
    assert len(parts) == 2 and " ".join(parts) == clause
    assert "199 pounds and 50 pence" in parts[0]


def test_phone_prompt_has_only_one_invitation_on_last_question():
    from service.ai_disclosure import phone_prompt
    config = {"language": "en-GB", "turn_limit": 2}
    assert phone_prompt("We're open today.", 1, config) == "We're open today. I have time for one last question."
    assert phone_prompt("Which day?", 1, config) == "I have time for one last question. Which day?"


def test_speech_and_answer_share_first_wait_before_one_cue(client, app, configured, draco, monkeypatch):
    from routes import business_channel_routes as routes

    action = ElementTree.fromstring(phone(client, app).data).find("Gather").get("action")
    original = phone_draco.playback
    budgets = []

    def delayed(operation, *args, **kwargs):
        if operation:
            budgets.append(kwargs["deadline"] - routes.monotonic())
            if len(budgets) < 3:
                raise phone_draco.AudioPending
        return original(operation, *args, **kwargs)

    monkeypatch.setattr(phone_draco, "playback", delayed)
    first = ElementTree.fromstring(phone(client, app, action, SpeechResult="Three plus four").data)
    assert [node.tag for node in first] == ["Play", "Redirect"]
    second = ElementTree.fromstring(phone(client, app, first.findtext("Redirect")).data)
    assert [node.tag for node in second] == ["Redirect"]
    third = ElementTree.fromstring(phone(client, app, second.findtext("Redirect")).data)
    assert third.find("Gather/Play") is not None
    assert 0 < budgets[0] <= routes._ACK_AFTER_SECONDS
    assert routes._ACK_AFTER_SECONDS < budgets[1] <= routes._AUDIO_WAIT_SECONDS
    assert sum(item["text"] == phone_copy("en-GB", "checking") for item in draco) == 1


def test_signed_poll_skips_wait_cue_if_audio_finishes_during_cue(client, app, configured, draco, monkeypatch):
    from routes import business_channel_routes as routes


    action = ElementTree.fromstring(phone(client, app).data).find("Gather").get("action")
    monkeypatch.setattr(routes, "_AUDIO_WAIT_SECONDS", .1)
    held = phone_draco.threading.Event()
    synth = phone_draco._synthesise

    def staggered(text, *args):
        if text == "7.":
            assert held.wait(4)
        if text == phone_copy("en-GB", "checking"):
            held.set()
            end = phone_draco.time.monotonic() + 3
            with phone_draco.closing(phone_draco._db()) as db:
                while not db.execute("SELECT 1 FROM prepared WHERE result IS NOT NULL").fetchone():
                    assert phone_draco.time.monotonic() < end
                    phone_draco.time.sleep(.02)
        return synth(text, *args)

    monkeypatch.setattr(phone_draco, "_synthesise", staggered)
    first = ElementTree.fromstring(phone(client, app, action, SpeechResult="3 plus 4").data)
    assert held.is_set() and [node.tag for node in first] == ["Redirect"]
    second = ElementTree.fromstring(phone(client, app, first.findtext("Redirect")).data)
    assert second.find("Gather/Play") is not None and second.find(".//Say") is None
    assert sum(item["text"] == "7." for item in draco) == 1
