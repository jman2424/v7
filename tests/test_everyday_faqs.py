"""Everyday Vertex Seven questions: one saved answer on every surface, for the platform tenant only."""
import re

import pytest

from service import platform_offer_knowledge, subscriptions
from service.public_faq_content import EVERYDAY_FAQS, everyday_answer, public_faq


@pytest.mark.parametrize(('question', 'key'), [
    ('How do I pay?', 'payment_methods'),
    ('do you take cash?', 'payment_methods'),
    ('Hi, can I pay by card please', 'payment_methods'),
    ('can i get a refund', 'refunds'),
    ('What\u2019s your refund policy?', 'refunds'),
    ('Where can I find my invoices?', 'invoices'),
    ('is there any parking?', 'premises'),
    ('Can I visit your office?', 'premises'),
])
def test_short_everyday_questions_get_their_saved_answer(question, key):
    assert everyday_answer(question) == EVERYDAY_FAQS[key][1]


@pytest.mark.parametrize('question', [
    'Can I get a refund, and how much is Business?',
    'How do customers pay me through the chat?',
    'Can the assistant tell my customers about parking?',
    'I was charged twice, can I get a refund',
])
def test_longer_or_different_questions_are_left_alone(question):
    assert everyday_answer(question) is None


def test_setup_time_is_answered_without_paid_ai():
    assert everyday_answer('How long does setup take?').startswith('Allow 2 to 4 hours')


def test_answers_reach_the_faq_page_and_only_the_platform_assistant(client, monkeypatch):
    monkeypatch.setattr(subscriptions, 'internal_business', lambda tenant: tenant == 'VERTEX')
    headings = {section['heading'] for section in public_faq()['sections']}
    assert {question for question, _ in EVERYDAY_FAQS.values()} <= headings
    with client.application.app_context():
        context = platform_offer_knowledge.public_plan_context('VERTEX')
        assert context['everyday_questions'] == {key: answer for key, (_, answer) in EVERYDAY_FAQS.items()}
        assert platform_offer_knowledge.public_plan_context('EXAMPLE') is None


@pytest.mark.parametrize('platform', [True, False])
def test_backup_replies_use_them_for_the_platform_only(client, monkeypatch, platform):
    monkeypatch.setattr(subscriptions, 'internal_business', lambda tenant: platform)
    reply = client.post('/chat_api', json={'message': 'Is there any parking?'}).get_json()['reply']
    assert (EVERYDAY_FAQS['premises'][1] in reply) is platform


def test_homepage_stays_short(client):
    """The owner asked for far less text; details belong on the pages it links to."""
    main = client.get('/').text.split('<main', 1)[1].split('</main>', 1)[0]
    words = re.sub(r'<[^>]+>', ' ', main).split()
    assert len(words) < 520
