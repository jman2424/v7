"""Synthetic buyer paths across the dispatcher, signed Meta adapter and phone worker."""
import pytest

from evals.agent_eval import check_turn
from service.channel_worker import _answer
from tests.test_whatsapp_buyer_journey import APPLY, ORIGIN, buyer as _buyer

buyer = _buyer


@pytest.mark.parametrize('selection, detail', [
    ('What about Business?', 'What does it include?'),
    ('Business please', 'What are the features?'),
    ('And the Business plan?', 'Which benefits does that cover?'),
])
def test_plan_focus(app, buyer, selection, detail):
    with app.app_context():
        root = app.container
        job = dict(tenant='EXAMPLE', channel='phone', conversation_id='phone-focus')

        def ask(question):
            spoken, routine = _answer(root, job, question)
            message = buyer(question)
            assert routine and 'https://' not in spoken, spoken
            return message, spoken

        web = root.for_tenant('EXAMPLE').handler.handle(
            'Compare the plans', tenant='EXAMPLE', session_id='web-focus', channel='web')
        assert web['facts']['destination'] == 'platform_plans'
        assert 'Starter' in web['reply'] and 'Business' in web['reply']
        compare, voice = ask('Compare the plans')
        assert ORIGIN + '/#pricing' in compare and APPLY not in compare
        assert 'Starter' in voice and 'Business' in voice
        for question in (selection, detail):
            for answer in ask(question):
                expected = {'answer_contains_all': ['Business', '199', 'WhatsApp'],
                            'answer_excludes': ['Starter', 'apply=1']}
                checks = check_turn(answer, {}, [], expected,
                                    {'knowledge': {}, 'destinations': [], 'allowed_actions': []})
                assert all(checks[key] for key in expected), answer
        for question in ('Where can I get it?', 'Send the link again'):
            message, spoken = ask(question)
            assert message.count(APPLY) == 1 and 'approv' in spoken.lower()
        compare, voice = ask('Actually compare plans first')
        assert '#pricing' in compare and APPLY not in compare and 'Starter' in voice
        for answer in ask('And Starter?'):
            assert 'Starter' in answer and 'Business' not in answer
        for answer in ask('How much is setup?'):
            assert '100' in answer and 'Business' not in answer
        for answer in ask('What does Business include?'):
            assert 'Business' in answer and 'Starter' not in answer


@pytest.mark.parametrize('prior', [
    ['Business please'],
    ['Compare plans', 'Business please', 'How much is setup?'],
    ['Compare plans', 'Business please', 'Do you sell shoes?'],
    ['Compare plans', 'Business please', 'What does each include?'],
])
def test_no_selection_across_topic_boundaries(prior):
    from service.buyer_scope import _plan_selection

    assert not _plan_selection(prior, {'starter', 'business', 'scale'})
