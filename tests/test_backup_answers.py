"""Backup replies stay on the customer's subject, use only saved facts and admit what is unknown."""
import pytest

from handlers import backup_answers, plain_requests


@pytest.fixture
def ask(app):
    def send(*messages, session='backup-answers', channel='web'):
        with app.app_context():
            for message in messages:
                result = app.container.handler.handle(message, tenant='EXAMPLE', session_id=session, channel=channel)
        return result
    return send


@pytest.mark.parametrize('message', [
    'do you take cash', 'is there parking', 'any allergens', 'is your meat fresh', 'where is your meat from',
    'do you price match', 'are you hiring', 'do you do wholesale', 'how should i cook lamb chops',
    'how many people does a whole chicken feed', 'whats your refund policy',
])
def test_an_unknown_answer_is_admitted_with_a_way_to_reach_the_team(ask, message):
    reply = ask(message)['reply']
    assert "I don't have that information" in reply and '+44 20 7946 0000' in reply
    assert '£' not in reply and 'What are you looking for' not in reply


def test_a_business_with_its_own_handover_wording_keeps_it(app):
    class Handler:
        sales_playbook = {'handoff_message': 'Email the front desk.'}
    assert backup_answers.unsure(Handler()) == "Sorry, I don't have that information. Email the front desk."


@pytest.mark.parametrize('message', ['is it halal', 'are you open today'])
def test_saved_answers_still_come_first(ask, message):
    assert "don't have" not in ask(message)['reply']


@pytest.mark.parametrize('message', ['yes', 'no', 'lol'])
def test_a_bare_word_never_picks_a_saved_answer_or_product(ask, message):
    reply = ask(message)['reply']
    assert 'halal' not in reply and '£' not in reply


@pytest.mark.parametrize('message,sku_name', [
    ('how much is chicken breast', 'Chicken Breast Fillets'), ('is chicken breast in stock', 'Chicken Breast Fillets'),
    ('i want to order 2kg of chicken breast', 'Chicken Breast Fillets'),
])
def test_one_clear_match_gets_a_direct_price(ask, message, sku_name):
    result = ask(message)
    assert result['intent'] == 'price_check' and result['reply'].startswith(sku_name)


def test_several_matches_are_still_offered_as_a_choice(ask):
    assert '2)' in ask('how much is lamb')['reply']


def test_follow_ups_use_the_list_just_shown(app, ask):
    prices = {row['name']: row['price'] for row in app.container.catalog.list_all_items()}
    listed = ask('show me chicken', session='a')['facts']['items'][:3]
    cheaper = ask('anything cheaper', session='a')
    assert 'chicken' in cheaper['entities']['product_name'].lower()
    assert prices[cheaper['entities']['product_name']] <= min(row['price'] for row in listed)
    detail = ask('show me chicken', 'tell me more about the first one', session='b')['reply']
    assert detail.startswith(listed[0]['name']) and 'Lamb' not in detail
    assert 'Which one' in ask('show me chicken', 'yes', session='c')['reply']
    best = ask('show me chicken', 'which one is best', session='d')['reply']
    assert 'It depends' in best and 'Lamb' not in best


def test_a_number_still_chooses_from_a_list_and_a_new_search_is_not_mislabelled(ask):
    assert ask('show me lamb', '2', session='e')['intent'] == 'price_check'
    assert 'lamb' not in ask('show me lamb', 'show me chicken', session='f')['reply'].lower()


@pytest.mark.parametrize('message', ['how do i order', 'can i order online', 'add it to my basket'])
def test_ordering_questions_never_claim_an_order_was_taken(ask, message):
    assert "can't take orders or payments in this chat" in ask(message)['reply']


def test_a_problem_is_acknowledged_before_the_handover(ask):
    result = ask('my order arrived late')
    assert result['reply'].startswith("I'm sorry about that.") and result['intent'] == 'human_handoff'
    assert not ask('i want to speak to a human', session='g')['reply'].startswith("I'm sorry")


@pytest.mark.parametrize('text,limit', [
    ('i have £15 what can i get', 15), ('my budget is 20', 20), ('i only have £7.50', 7.5),
    ('i have 2 kids', None), ('i have 15 chairs to clean', None), ('chicken', None),
])
def test_a_stated_budget_is_recognised(text, limit):
    assert plain_requests.budget(text) == limit


def test_a_budget_limits_the_results(ask):
    items = ask('i have £5 what can i get')['facts']['items']
    assert items and all(row['price'] <= 5 for row in items)


@pytest.mark.parametrize('message,start', [('hey how are you', 'Thanks for asking!'), ('thanks bye', 'Take care!')])
def test_small_talk_with_a_greeting_is_still_small_talk(ask, message, start):
    assert ask(message)['reply'].startswith(start)
