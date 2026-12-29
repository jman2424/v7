"""Phone requests let the provider reuse the unchanging instructions without loosening any check."""
import json
from types import SimpleNamespace

import httpx
import pytest
from openai import BadRequestError

from service import grounded_conversation, openai_completion
from service.agent_response_schema import known_identifiers_only

KNOWLEDGE = {'faq:hours': {'question': 'When are you open?', 'answer': 'We open Monday to Friday 8am to 6pm.'},
             'product:kettle': {'name': 'Kettle', 'description': 'A quiet kettle.'}}
AGENT = {'intent': 'answer', 'stage': 'assist', 'next_action': 'await_customer_question', 'offering_ids': [],
         'selected_offering_id': None, 'selection_update': 'keep', 'selection_evidence': None,
         'requirements': [], 'requirements_update': None}


def _ask(monkeypatch, payload, *, question='What time do you open?', knowledge=None, channel='phone'):
    seen = []

    def complete(_client, **kwargs):
        seen.append(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(payload)))])

    monkeypatch.setattr(grounded_conversation, 'tracked_completion', complete)
    reply = grounded_conversation.answer(object(), 'gpt-6-luna', question, knowledge or KNOWLEDGE, [], 'friendly',
                                         response_channel=channel)
    return reply, seen


def _payload(**changes):
    return {'kind': 'answer', 'sources': ['faq:hours'], 'statement_ids': [], 'navigation': [],
            'requested_action': None, 'agent': AGENT, 'answer': 'We open Monday to Friday 8am to 6pm.', **changes}


def test_different_phone_questions_send_an_identical_start(monkeypatch):
    first = _ask(monkeypatch, _payload())[1][0]
    second = _ask(monkeypatch, _payload(sources=['faq:other']), question='Do you sell kettles?',
                  knowledge={'faq:other': {'answer': 'Yes.'}, 'product:pan': {'name': 'Pan'}})[1][0]
    for field in ('response_format', 'reusable_prefix'):
        assert first[field] == second[field]
    assert first['messages'][0]['content'].startswith(first['reusable_prefix'])
    assert 'kettle' not in first['reusable_prefix'].casefold()
    assert 'reusable_prefix' not in _ask(monkeypatch, _payload(), channel='web')[1][0]


def test_unknown_identifiers_are_dropped_but_an_unsupported_answer_is_still_refused(monkeypatch):
    invented = _payload(sources=['faq:hours', 'faq:made-up'], navigation=['nowhere'], statement_ids=['policy:none'],
                        agent={**AGENT, 'offering_ids': ['product:none', 'faq:hours'],
                               'selected_offering_id': 'product:none', 'selection_update': 'select'})
    assert '8am' in _ask(monkeypatch, invented)[0]
    reply, seen = _ask(monkeypatch, _payload(sources=['faq:made-up']))
    assert reply is None and len(seen) == 2  # One existing correction attempt, then no answer.
    assert _ask(monkeypatch, _payload(answer='Kettles cost £12.', sources=['product:kettle', 'faq:made-up']))[0] is None


def test_clearing_a_choice_still_clears_it():
    agent = {**AGENT, 'selected_offering_id': 'product:none', 'selection_update': 'clear'}
    kept = known_identifiers_only(_payload(agent=agent), KNOWLEDGE, [], {})['agent']
    assert kept['selected_offering_id'] is None and kept['selection_update'] == 'clear'


OPTIONS = {'model': 'gpt-6-luna', 'max_tokens': 360, 'reusable_prefix': 'Rules.',
           'messages': [{'role': 'system', 'content': 'Rules. Correct it.'}, {'role': 'user', 'content': 'Hi'}]}


def _client(refuse):
    calls = []

    def create(**kwargs):
        calls.append(kwargs)
        if refuse(kwargs):
            raise BadRequestError('no', response=httpx.Response(400, request=httpx.Request('POST', 'https://x.test')),
                                  body=None)
        return {'output': []}
    return SimpleNamespace(responses=SimpleNamespace(create=create)), calls


def test_only_the_unchanging_instructions_are_marked_for_reuse(monkeypatch):
    monkeypatch.setattr(openai_completion, '_prefix_reuse', True)
    client, calls = _client(lambda _request: False)
    openai_completion.create(client, OPTIONS)
    first, customer = calls[0]['input']
    assert [part['text'] for part in first['content']] == ['Rules.', ' Correct it.']
    assert ['prompt_cache_breakpoint' in part for part in first['content']] == [True, False]
    assert customer == {'role': 'user', 'content': 'Hi'}
    assert calls[0]['extra_body'] == {'prompt_cache_options': {'mode': 'explicit', 'ttl': '30m'}}
    assert OPTIONS['reusable_prefix'] == 'Rules.'


def test_a_provider_that_refuses_reuse_still_answers(monkeypatch):
    monkeypatch.setattr(openai_completion, '_prefix_reuse', True)
    client, calls = _client(lambda request: 'extra_body' in request)
    openai_completion.create(client, OPTIONS)
    openai_completion.create(client, OPTIONS)
    assert ['extra_body' in call for call in calls] == [True, False, False]
    assert calls[1]['input'][0] == {'role': 'system', 'content': 'Rules. Correct it.'}


def test_an_ordinary_bad_request_is_reported_and_does_not_disable_reuse(monkeypatch):
    monkeypatch.setattr(openai_completion, '_prefix_reuse', True)
    client, _calls = _client(lambda _request: True)
    with pytest.raises(BadRequestError):
        openai_completion.create(client, OPTIONS)
    assert openai_completion._prefix_reuse is True


def test_chat_models_never_receive_the_internal_option():
    sent = {}
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **k: sent.update(k))))
    openai_completion.create(client, {**OPTIONS, 'model': 'gpt-4o-mini'})
    assert 'reusable_prefix' not in sent
