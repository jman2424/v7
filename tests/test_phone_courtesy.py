"""Everyday phrases on a call are answered instantly, without a team request or AI."""
import time
from xml.etree import ElementTree as ET

import pytest

from service import business_operations as operations, channel_worker, subscriptions
from service.ai_disclosure import PHONE_COURTESY, phone_copy, standard_phone_sentences
from service.phone_courtesy import courtesy, response
from tests.test_business_channel_providers import configured as _configured, fake_answer, phone
from tests.test_phone_speed_and_voice import gather, save_phone

configured = _configured


@pytest.fixture
def answered(client, app, configured, monkeypatch):
    """Return say(text), after V7 has answered a first question and asked 'Anything else?'."""
    monkeypatch.setattr(subscriptions, 'internal_business', lambda tenant: False)
    calls = fake_answer(monkeypatch, configured, verified=True)
    waiting = ET.fromstring(phone(client, app, gather(phone(client, app)).get('action'),
                                  SpeechResult='How much is it?', Confidence='0.95').data)
    channel_worker.process_one(configured, 'EXAMPLE')
    state = {'last': phone(client, app, waiting.find('Redirect').text)}
    calls.clear()

    def say(text, confidence='0.95'):
        state['last'] = phone(client, app, gather(state['last']).get('action'), SpeechResult=text, Confidence=confidence)
        root = ET.fromstring(state['last'].data)
        assert root.find('Redirect') is None and not calls  # Nothing was queued for the AI or the team.
        return ' '.join(''.join(root.itertext()).split()), root.find('Hangup') is not None
    return say


@pytest.mark.parametrize('text', ['No', 'No, thank you.', "No, that's it.", "I'm good, thanks", 'Okay, that will be all',
                                  'Cheers, bye', 'See you later'])
def test_a_caller_who_is_finished_hears_goodbye(answered, text):
    assert answered(text) == (phone_copy('en-GB', 'goodbye'), True)


def test_thanks_keeps_the_line_open_once_then_closes(answered):
    assert answered('Thank you very much!') == (PHONE_COURTESY['welcome'], False)
    assert answered('No')[1] is True


def test_small_replies_and_repeat_requests_keep_the_conversation(answered):
    assert answered('Sorry?')[0].startswith('The saved starting price')
    assert answered('Great') == (PHONE_COURTESY['okay'], False)


def test_yes_invites_the_question(answered):
    assert answered('Yes') == (PHONE_COURTESY['go_ahead'], False)


def test_an_uncertain_no_never_hangs_up(answered):
    assert answered('No', confidence='0.7') == (PHONE_COURTESY['no_problem'], False)


def test_short_answers_to_the_assistants_own_question_still_reach_it(client, app, configured, monkeypatch):
    monkeypatch.setattr(subscriptions, 'internal_business', lambda tenant: False)
    fake_answer(monkeypatch, configured, verified=True)
    handler = configured.for_tenant('EXAMPLE').handler
    handler.handle = lambda text, **kwargs: {'reply': 'Would you like the smaller one?', 'agent': {'intent': 'question'},
                                             '_validated_channel_answer': True}
    waiting = ET.fromstring(phone(client, app, gather(phone(client, app)).get('action'),
                                  SpeechResult='Which one suits me?', Confidence='0.95').data)
    channel_worker.process_one(configured, 'EXAMPLE')
    asked = gather(phone(client, app, waiting.find('Redirect').text)).get('action')
    phone(client, app, asked, SpeechResult='No', Confidence='0.95')
    assert 'No' in [row['payload'].get('text') for row in operations.listing('EXAMPLE')]


@pytest.mark.parametrize('kind', ['yes', 'no', 'okay'])
def test_the_assistants_own_question_keeps_its_short_answers(kind):
    assert response(kind, asked=True, asks=True, thanked=False) is None


@pytest.mark.parametrize('text', ['No I want the lamb', 'Thanks, what are your prices?', 'Okay how much is delivery',
                                  'What time do you open', 'Yes I need a quote', 'Is this halal', 'No, cancel my order',
                                  pytest.param('thank you ' * 5000, id='very-long')])
def test_real_requests_are_never_mistaken_for_courtesy(text):
    started = time.perf_counter()
    assert courtesy(text) is None
    assert time.perf_counter() - started < 0.5


def test_every_courtesy_line_can_reuse_saved_speech():
    assert set(PHONE_COURTESY.values()) <= standard_phone_sentences('en-GB')
    assert not set(PHONE_COURTESY.values()) & standard_phone_sentences('fr-FR')
