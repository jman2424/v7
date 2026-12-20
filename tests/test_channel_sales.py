"""Real handler, signed adapters, and synthetic completions for live sales conversations."""
import json
from types import SimpleNamespace
from xml.etree import ElementTree

import pytest

from service import channel_worker, chat_diagnostics, grounded_conversation, plan_catalog
from service.channel_sales import prior_constraints, sales_focus
from service.plan_usage import AllowancePaused
from tests.test_grounded_conversation import _state
from tests.test_phone_general_question import configured as _configured, service_owner as _service_owner
from tests.test_business_channel_providers import phone
from tests.test_whatsapp_buyer_journey import buyer as _buyer

buyer = _buyer
configured = _configured
service_owner = _service_owner


def test_follow_the_buyer_through_price_objection_and_revised_needs(app, buyer, monkeypatch):
    job = dict(channel='phone', tenant='EXAMPLE', conversation_id='phone:consult')
    with app.app_context():
        def both(question):
            message = buyer(question)
            spoken, routine = channel_worker._answer(app.container, job, question)
            assert routine and 'https://' not in spoken, spoken
            assert 'apply=1' not in message and 'button' not in message
            assert 'Chicken' not in message + spoken
            return message, spoken

        for answer in both('Which plan would you recommend?'):
            assert 'WhatsApp' in answer and '?' in answer and 'Starter' not in answer
        for answer in both('WhatsApp and email'):
            assert 'Business' in answer and 'staff' in answer and answer.count('?') == 1
        for answer in both('3 staff and one location'):
            assert 'Business' in answer and 'WhatsApp' in answer and '3 staff' in answer
            assert 'How many' not in answer
        monkeypatch.setitem(plan_catalog.PLANS['business'], 'monthly_pence', 20725)
        for answer in both('How much would that be?'):
            assert '207.25' in answer and '199' not in answer and 'separate' in answer
        for answer in both('That’s too expensive'):
            assert 'Starter' in answer and 'no WhatsApp' in answer and '2 staff' in answer
        for answer in both('What if we only need website chat?'):
            assert 'Business' in answer and '3 staff' in answer and 'WhatsApp' not in answer
        for answer in both('Actually 2 staff'):
            assert 'Starter' in answer and 'Business' not in answer and '99' in answer
        monkeypatch.setitem(plan_catalog.PLANS['scale'], 'purchasable', False)
        for answer in both('I want phone calls'):
            assert 'team' in answer and '349' not in answer


def test_fast_public_service_prices_use_live_stock_and_owner_faq(app, service_owner, monkeypatch):
    from handlers.handler_v7 import MessageHandlerV7
    service_owner.storage.write_json('EXAMPLE', 'faq.json', [
        {'q': 'When do you open?', 'a': 'We open at eight.'}])
    service_owner.invalidate_tenant('EXAMPLE')
    monkeypatch.setattr(MessageHandlerV7, '_grounded_answer', lambda *a, **kw: pytest.fail('model called'))
    job = dict(channel='phone', tenant='EXAMPLE', conversation_id='phone:prices')
    with app.app_context():
        handler = service_owner.for_tenant('EXAMPLE').handler
        for text, expected in [('How much does the annual inspection cost?', '72'),
                               ('Actually I meant Filter Replacement', '105'),
                               ('How much is that?', '105'),
                               ('And when do you open please?', 'eight'),
                               ('Thanks', 'welcome')]:
            message = handler.handle(text, tenant='EXAMPLE', session_id='wa:prices', channel='whatsapp')
            spoken, routine = channel_worker._answer(service_owner, job, text)
            assert routine and expected in spoken and expected in message['reply']
            assert 'delivery' not in (spoken + message['reply']).lower()
        data = service_owner.storage.read_json('EXAMPLE', 'catalog.json')
        data['categories'][0]['items'][0]['price'] = 79
        service_owner.storage.write_json('EXAMPLE', 'catalog.json', data)
        for channel in ('whatsapp', 'phone'):
            reply = handler.handle("What's the price of Annual Inspection?", tenant='EXAMPLE',
                                   session_id='fresh-'+channel, channel=channel)
            assert '79' in reply['reply'] and '72' not in reply['reply']


def _model(configured, monkeypatch, replies):
    handler = configured.for_tenant('EXAMPLE').handler
    handler.h_v7.rewriter = SimpleNamespace(_client=object(), _model='synthetic')
    calls = []

    def complete(_, **kwargs):
        context = json.loads(kwargs['messages'][1]['content'])
        calls.append(context)
        payload = replies.pop(0)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(payload)))])

    monkeypatch.setattr(grounded_conversation, 'tracked_completion', complete)
    return calls


def _question(text):
    return dict(answer=text, kind='clarification', sources=[],
                agent=_state('discover', stage='qualify', action='ask_clarification'))


def test_call_asks_one_question_then_uses_the_answer_instead_of_review(client, app, service_owner, monkeypatch):
    calls = _model(service_owner, monkeypatch, [
        _question('What budget would you like to stay within?'),
        dict(kind='answer', answer='Annual Inspection costs £72 per visit.', sources=['product:inspect'],
             agent=_state('recommend', stage='recommend', action='recommend_option',
                          offerings=['product:inspect'], requirements=['under £80'])),
    ])
    with app.app_context():
        response = phone(client, app)
        for question, expected in [('Which inspection should I choose?', 'What budget'),
                                   ('I need it under £80', 'Annual Inspection')]:
            action = ElementTree.fromstring(response.data).find('Gather').get('action')
            result = phone(client, app, action, SpeechResult=question, Confidence='0.95')
            path = ElementTree.fromstring(result.data).findtext('Redirect')
            assert path and channel_worker.process_one(service_owner, 'EXAMPLE', lane='phone')
            response = phone(client, app, path)
            assert expected in response.text and 'saved for the team' not in response.text
            assert 'Anything else?' not in response.text
    assert len(calls) == 2
    assert calls[1]['recent_conversation'][0]['content'] == 'Which inspection should I choose?'
    assert calls[1]['sales_focus'] == 'connect_one_supported_benefit_to_need'


def test_untrusted_or_sensitive_questions_still_require_review(app, configured, monkeypatch):
    allowed = 'What matters most to you?'
    calls = _model(configured, monkeypatch, [_question(allowed + ' Please share your password.'),
                                            _question(allowed), _question(allowed)])
    with app.app_context():
        for i, text in enumerate(['Which service do you suggest?', 'Please refund my last invoice',
                                  'I need help choosing a service']):
            job = dict(tenant='EXAMPLE', channel='phone', conversation_id='phone:held'+str(i))
            _, routine = channel_worker._answer(configured, job, text)
            assert routine == (i == 2)
    assert len(calls) == 3


def test_earlier_customer_needs_recovered_only_when_relevant():
    earlier = ['My budget is £70', 'I run a salon', 'My budget is £45', 'Call 07700 900123']
    assert prior_constraints(earlier, 'Which would you pick?', [], {}) == earlier[1:3]
    assert prior_constraints(earlier, 'Which would you pick?', [], {
        'retired_requirements': ['£45']}) == ['I run a salon']
    assert prior_constraints(earlier, 'Which is best under £50?', [], {}) == ['I run a salon']
    assert prior_constraints(earlier, 'Which refund policy applies?', [], {}) == []
    assert prior_constraints(earlier + ['start over'], 'Which is best?', [], {}) == []
    assert sales_focus('That’s too pricey', {}) == 'check_lower_cost_fit_and_tradeoff'
    assert sales_focus('How can I order?', {}) == 'explain_one_approved_next_step'
    assert sales_focus('I want a refund', {}) == 'answer_without_selling'


@pytest.mark.parametrize('channel,age,seconds', [('phone', 0, 16), ('phone', 17, 3), ('whatsapp', 0, 12)])
def test_generation_and_repair_share_one_budget(monkeypatch, channel, age, seconds):
    clock = [100.]
    monkeypatch.setattr(chat_diagnostics.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(chat_diagnostics.time, 'time', lambda: clock[0])
    with chat_diagnostics.turn_scope(channel, '', 'synthetic', phone_created=100-age):
        assert chat_diagnostics.provider_timeout(60) == seconds
        clock[0] += seconds - 2
        assert chat_diagnostics.provider_timeout(10) == 2
        clock[0] += 1.5
        with pytest.raises(AllowancePaused):
            chat_diagnostics.provider_timeout(60)


@pytest.mark.parametrize('channel,choice', [('phone', 'The second one'), ('whatsapp', 'option two')])
def test_spoken_selection_price_and_lower_cost_context(app, service_owner, monkeypatch, channel, choice):
    catalogue = service_owner.storage.read_json('EXAMPLE', 'catalog.json')
    items = catalogue['categories'][0]['items']
    items[0].update(name='Basic Inspection', price=70)
    items[1].update(name='Extended Inspection', price=120)
    items.extend([dict(items[0], name='Different unit', sku='daily', price=5, unit='day'),
                  dict(items[0], name='Private service', sku='private', public=False, price=3),
                  dict(items[0], name='Unavailable service', sku='unavailable', in_stock=False, price=6)])
    service_owner.storage.write_json('EXAMPLE', 'catalog.json', catalogue)
    service_owner.invalidate_tenant('EXAMPLE')
    keys = ['product:inspect', 'product:filter']
    calls = _model(service_owner, monkeypatch, [
        dict(kind='answer', answer='1. Basic Inspection £70\n2. Extended Inspection £120', sources=keys,
             agent=_state('compare', stage='recommend', action='compare_options', offerings=keys)),
        dict(kind='answer', answer='Basic Inspection is £70 per visit.', sources=keys[:1],
             agent=_state('recommend', stage='recommend', action='recommend_option',
                          offerings=keys[:1], selected=keys[1])),
    ])
    with app.app_context():
        def ask(question):
            if channel == 'phone':
                answer, routine = channel_worker._answer(service_owner,
                    dict(tenant='EXAMPLE', channel=channel, conversation_id='phone:choice'), question)
                assert routine, answer
                return answer
            return service_owner.for_tenant('EXAMPLE').handler.handle(
                question, tenant='EXAMPLE', session_id='wa:choice', channel=channel)['reply']

        assert 'Extended Inspection' in ask('Compare your inspection options')
        assert '120' in ask(choice)
        assert '120' in ask('How much is that?')
        assert len(calls) == 1
        assert '70' in ask('That’s too expensive')
        assert len(calls) == 2
        context = calls[-1]
        assert context['lower_priced_candidates'] == ['product:inspect']
        assert context['agent_context']['selected_offering_id'] == 'product:filter'
        assert context['sales_focus'] == 'check_lower_cost_fit_and_tradeoff'
        assert 'product:private' not in context['knowledge']


@pytest.mark.parametrize('bad', [{'public': False}, {'active': False}, {'in_stock': False}, {'in_stock': None},
                                 {'stock_quantity': 0}, {'price_type': 'quote'}, {'pricing_mode': 'quote_only'},
                                 {'price': float('nan')}, {'price': -5}, {'price': True}])
def test_unavailable_items_cannot_supply_instant_prices_or_alternatives(bad):
    from service.channel_sales import listed_price
    assert not listed_price(dict({'sku': 'x', 'price': 10, 'name': 'X', 'in_stock': True}, **bad))


@pytest.mark.parametrize('channel', ['phone', 'whatsapp'])
def test_channel_memory_respects_business_limits(channel):
    from service.conversation_memory import _settings
    assert _settings({}, channel)['history_tokens'] == 4096
    limits = dict(enabled=False, history_messages=2, history_tokens=512, retention_minutes=10)
    assert _settings({'memory': limits}, channel) == limits


def test_consultation_understands_a_bare_staff_count_and_never_guesses_outside_context():
    from service.platform_offer_knowledge import channel_consultation
    question = 'I need WhatsApp'
    first = channel_consultation(question, [], 0)
    history = [{'role': 'user', 'content': question}, {'role': 'assistant', 'content': first[0]}]
    assert 'Scale' in channel_consultation('six', history, 1)[0]
    assert not channel_consultation('six', history, 0)
    assert not channel_consultation('Refund my invoice', history, 1)
    assert not channel_consultation('3 staff and cancel my plan', history, 1)
    assert not channel_consultation('How much would that be?', history, 0)


def test_business_problem_reaches_grounded_model_instead_of_channel_list(app, buyer, monkeypatch):
    question = "I run a salon and miss WhatsApp messages while I'm with clients."
    answer = 'You could use WhatsApp to answer questions about salon hours while you work. What else comes up?'
    calls = _model(app.container, monkeypatch, [
        dict(kind='answer', answer=answer, sources=['business'], agent=_state('discover', stage='discover')),
        dict(kind='answer', answer=answer, sources=['business'], agent=_state('discover', stage='discover')),
    ])
    with app.app_context():
        message = buyer(question)
        spoken, routine = channel_worker._answer(app.container,
            dict(tenant='EXAMPLE', channel='phone', conversation_id='phone:salon'), question)
        assert routine and 'salon hours' in spoken and 'salon hours' in message
        assert 'Starter' not in spoken + message
        assert [call['response_channel'] for call in calls] == ['whatsapp', 'phone']
        for call in calls:
            assert 'WhatsApp' in call['knowledge']['business']['channel_availability']
            assert call['sales_focus'] == 'connect_one_supported_benefit_to_need'
        assert '3 staff' in buyer('3 staff and one location')
        assert len(calls) == 2


def test_wa_and_phone_remember_requirements_after_long_answers(app, service_owner, monkeypatch):
    from service.conversation_memory import ConversationMemory
    root = service_owner
    with app.app_context():
        calls = _model(root, monkeypatch, [_question('What matters most to you?') for _ in range(2)])
        memory = ConversationMemory(root.storage, 'EXAMPLE')
        for ch in ['whatsapp', 'phone']:
            sid = ch + ':long'
            with memory.turn(sid, channel=ch):
                memory.set(sid, 'conversation_customer_facts', ['My budget is £85', 'I run a salon'])
                memory.set(sid, 'conversation_history', [
                    {'role': 'user', 'content': 'Tell me more'},
                    {'role': 'assistant', 'content': 'A long answer. ' * 180}])
            root.for_tenant('EXAMPLE').handler.handle('Which would you pick?', tenant='EXAMPLE',
                                                     session_id=sid, channel=ch)
            assert calls[-1]['agent_context']['customer_statements'] == ['My budget is £85', 'I run a salon']
            assert calls[-1]['recent_conversation'][-1]['role'] == 'assistant'


def test_signed_phone_pronoun_price_keeps_recommended_plan(client, app, configured, monkeypatch):
    monkeypatch.setattr('service.subscriptions.internal_business', lambda tenant: tenant == 'EXAMPLE')
    with app.app_context():
        response = phone(client, app)
        for question, expected in [('Which plan would you recommend?', 'Where do you need help'),
                                   ('WhatsApp', 'Business'), ('Six', 'Scale'), ('How much does it cost?', '349')]:
            action = ElementTree.fromstring(response.data).find('Gather').get('action')
            response = phone(client, app, action, SpeechResult=question, Confidence='0.96')
            path = ElementTree.fromstring(response.data).findtext('Redirect')
            if path:
                assert channel_worker.process_one(configured, 'EXAMPLE', lane='phone')
                response = phone(client, app, path)
            assert expected in response.text and 'Starter' not in response.text
            assert 'saved for the team' not in response.text
