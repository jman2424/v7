"""A verified general policy question is answered on the phone; account-specific wording still goes to the team."""
import pytest
from xml.etree import ElementTree as ET

from service import channel_worker, phone_general_question as general
from tests.test_business_channel_providers import configured as _configured, fake_answer, phone
from tests.test_voice_turns import gather

configured = _configured


@pytest.mark.parametrize('text', ['Do you do free quotes?', 'What is your refund policy?', "What's the cancellation policy",
                                  'And do you offer refunds please?', 'Sorry, does the shop provide estimates'])
def test_general_policy_questions_are_recognised(text):
    assert general.is_general_policy_question(text)


@pytest.mark.parametrize('text', [
    'Refund my last payment', 'Can you give me a bespoke monthly quote?', 'Do you do free quotes? Give me one',
    'What is my refund policy?', 'Do you offer refunds on my invoice', 'I want to cancel', 'Update my payment details',
])
def test_account_specific_wording_is_not_general(text):
    assert not general.is_general_policy_question(text)


def _turn(client, app, configured, text, sid):
    call = {'CallSid': 'CA' + sid * 32}
    path = gather(phone(client, app, **call)).get('action')
    response = phone(client, app, path, **call, SpeechResult=text, Confidence='0.95')
    redirect = ET.fromstring(response.data).findtext('Redirect')
    if redirect:
        assert channel_worker.process_one(configured, 'EXAMPLE')
        response = phone(client, app, redirect, **call)
    return response.text


@pytest.mark.parametrize('text', ['Do you do free quotes?', 'What is your refund policy?'])
def test_verified_general_question_is_answered_not_held_for_the_team(client, app, configured, monkeypatch, text):
    fake_answer(monkeypatch, configured, verified=True)
    body = _turn(client, app, configured, text, 'c')
    assert 'starting price' in body and 'saved for the team' not in body


def test_control_account_request_is_still_held_for_the_team(client, app, configured, monkeypatch):
    fake_answer(monkeypatch, configured, verified=True)
    body = _turn(client, app, configured, 'Refund my last payment', 'd')
    assert 'saved for the team' in body and 'starting price' not in body


def test_control_ordinary_followup_is_unchanged(client, app, configured, monkeypatch):
    fake_answer(monkeypatch, configured, verified=True)
    body = _turn(client, app, configured, 'No sorry, I meant Sunday', 'e')
    assert 'starting price' in body and 'saved for the team' not in body
