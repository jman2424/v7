"""Everyday questions get sensible answers when no AI answer is available."""
from datetime import date, datetime, timezone

import pytest

from handlers import plain_requests
from handlers.v7_catalog_helpers import post_filter_items
from retrieval.catalog_store import _partial_match
from service import business_day
from service.message_handler import MessageHandler


@pytest.fixture
def ask(app):
    def send(*messages, session='backup-replies'):
        with app.app_context():
            for message in messages:
                result = app.container.handler.handle(message, tenant='EXAMPLE', session_id=session, channel='web')
        return result
    return send


@pytest.mark.parametrize('message', ['are you a robot', 'Are you human?', 'am I talking to a real person', 'is this a bot?'])
def test_v7_always_says_it_is_an_ai(ask, message):
    assert "I'm an AI assistant for EXAMPLE Halal Butchers, not a person." in ask(message)['reply']


def test_contact_details_left_unprompted_are_saved_for_the_team(app, ask):
    result = ask('my number is 07700900123, please call me')
    assert result['intent'] == 'handoff_contact_captured'
    assert any(lead['phone'] == '+447700900123' for lead in app.container.crm.list_leads(tenant='EXAMPLE'))


@pytest.mark.parametrize('message,contact', [
    ('07700 900123', True), ('email me at ada@example.net', True), ('+44 20 7946 0000 thanks', True),
    ('do you know who 07700900123 is', False), ('order 0123456789012', False), ('£0.99', False), ('call me', False),
])
def test_only_a_message_that_just_gives_details_counts_as_contact(message, contact):
    assert plain_requests.leaves_contact(message) is contact


@pytest.mark.parametrize('message', ['this is broken im angry', 'where is my order', 'my parcel never arrived',
                                     'my order is late', "my delivery hasn't come"])
def test_problems_go_to_the_team_instead_of_a_product_list(ask, message):
    result = ask(message)
    assert result['intent'] == 'human_handoff' and '£' not in result['reply']


@pytest.mark.parametrize('message', ['do you repair broken phones', 'how much is delivery', 'can i order chicken',
                                     'is my order minimum £25'])
def test_ordinary_questions_are_not_treated_as_problems(message):
    assert not plain_requests.reports_problem(message)


def test_a_budget_is_never_exceeded_silently(ask):
    result = ask('chicken under £5')
    assert "couldn't find chicken within that budget" in result['reply'] and '£5.79' in result['reply']
    within = ask('anything under £5', session='budget-two')
    assert within['ui']['catalog_items'] and all(row['price'] <= 5 for row in within['ui']['catalog_items'])


def test_cheapest_and_most_expensive_rank_the_whole_catalogue(app, ask):
    prices = [row['price'] for row in app.container.catalog.list_all_items()]
    assert ask('cheapest thing')['ui']['catalog_items'][0]['price'] == min(prices)
    assert ask('most expensive', session='dear')['ui']['catalog_items'][0]['price'] == max(prices)
    rows = [{'price': None}, {'price': 2}, {'price': 9}]
    assert post_filter_items(rows, {'sort': 'price_desc'})[-1] == {'price': None}


def test_the_product_a_customer_rules_out_is_not_offered(ask):
    names = [row['name'] for row in ask('i dont want chicken, show me beef')['ui']['catalog_items']]
    assert any('Beef' in name for name in names) and not any('Chicken' in name for name in names)


def test_a_product_the_business_does_not_list_is_said_plainly(ask):
    assert "couldn't find iphones in our catalogue" in ask('do you sell iphones')['reply']


def test_follow_ups_use_the_list_or_ask_which_product(ask):
    assert ask('show me lamb', 'the second one')['intent'] == 'price_check'
    assert ask('is it in stock')['intent'] == 'price_check'
    unclear = ask('show me beef', 'whats the price', session='unclear')
    assert unclear['reply'].startswith('Which product do you mean?')


def test_address_and_contact_questions_use_the_business_details(ask):
    assert '12 Commercial Road' in ask('where are you')['reply']
    assert 'support@examplebutchers.co.uk' in ask('whats your email', session='email')['reply']
    assert '+44 20 7946 0000' in ask('hello', "what's your number", session='number')['reply']


@pytest.mark.parametrize('message', ['ok', 'no', 'XL', '10mm'])
def test_short_answers_are_read_during_a_conversation(message):
    assert MessageHandler._guard_input(None, message, sess={'conversation_history': [{'role': 'user'}]}) is None


@pytest.mark.parametrize('a,b,match', [('thing', 'in', False), ('07700900123', '1', False), ('chick', 'chicken', True),
                                       ('tv', 'tvs', True), ('me', 'medium', False)])
def test_word_scraps_do_not_match_products(a, b, match):
    assert _partial_match(a, b) is match


def test_offers_and_notices_change_at_uk_midnight():
    summer = datetime(2026, 7, 1, 23, 30, tzinfo=timezone.utc)
    assert business_day.business_today(summer) == date(2026, 7, 2)
    assert business_day.business_today(summer.replace(month=12)) == date(2026, 12, 1)
